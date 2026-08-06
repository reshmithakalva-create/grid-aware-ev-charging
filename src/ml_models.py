"""scikit-learn models: SoC completion ETA + site demand forecast."""

from __future__ import annotations

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split

from src.config import ACTIVE_STATUSES, MODELS_DIR
from src.db import query_df


ETA_MODEL_PATH = MODELS_DIR / "soc_eta_gbr.joblib"
DEMAND_MODEL_PATH = MODELS_DIR / "demand_rf.joblib"


def _synthetic_eta_training(n: int = 800, seed: int = 42) -> tuple[pd.DataFrame, pd.Series]:
    rng = np.random.default_rng(seed)
    battery = rng.uniform(40, 250, n)
    soc = rng.uniform(10, 70, n)
    target = rng.uniform(80, 100, n)
    power = rng.uniform(3, 50, n)
    priority = rng.integers(1, 5, n)
    hour = rng.integers(0, 24, n)

    energy_needed = battery * (target - soc) / 100.0
    # Minutes to target, with mild noise / priority bias
    minutes = (energy_needed / np.maximum(power, 0.5)) * 60.0
    minutes = minutes * (1.05 - 0.02 * priority) + rng.normal(0, 4, n)
    minutes = np.clip(minutes, 5, 600)

    X = pd.DataFrame(
        {
            "battery_kwh": battery,
            "soc_pct": soc,
            "target_soc_pct": target,
            "allocated_power_kw": power,
            "priority_score": priority,
            "hour": hour,
        }
    )
    return X, pd.Series(minutes, name="minutes_to_target")


def _synthetic_demand_training(n: int = 600, seed: int = 7) -> tuple[pd.DataFrame, pd.Series]:
    rng = np.random.default_rng(seed)
    hour = rng.integers(0, 24, n)
    dow = rng.integers(0, 7, n)
    active = rng.integers(0, 10, n)
    cap = rng.uniform(80, 200, n)
    tariff = np.where(
        (hour >= 16) & (hour < 21),
        0.32,
        np.where((hour >= 22) | (hour < 6), 0.12, 0.18),
    )
    # Peak mid-day / evening fleet returns
    base = 15 + 8 * np.sin((hour - 8) / 24 * 2 * np.pi) + 4 * (dow < 5)
    load = np.clip(base + active * 9.5 - tariff * 20 + rng.normal(0, 5, n), 0, cap)

    X = pd.DataFrame(
        {
            "hour": hour,
            "day_of_week": dow,
            "active_sessions": active,
            "site_cap_kw": cap,
            "tariff": tariff,
        }
    )
    return X, pd.Series(load, name="site_load_kw")


def train_eta_model(force: bool = False) -> dict:
    if ETA_MODEL_PATH.exists() and not force:
        return {"path": str(ETA_MODEL_PATH), "cached": True}

    X, y = _synthetic_eta_training()
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
    model = GradientBoostingRegressor(random_state=42)
    model.fit(X_train, y_train)
    pred = model.predict(X_test)
    metrics = {
        "mae_minutes": float(mean_absolute_error(y_test, pred)),
        "r2": float(r2_score(y_test, pred)),
        "path": str(ETA_MODEL_PATH),
        "cached": False,
    }
    joblib.dump({"model": model, "features": list(X.columns), "metrics": metrics}, ETA_MODEL_PATH)
    return metrics


def train_demand_model(force: bool = False) -> dict:
    if DEMAND_MODEL_PATH.exists() and not force:
        return {"path": str(DEMAND_MODEL_PATH), "cached": True}

    X, y = _synthetic_demand_training()
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=7)
    model = RandomForestRegressor(n_estimators=120, random_state=7)
    model.fit(X_train, y_train)
    pred = model.predict(X_test)
    metrics = {
        "mae_kw": float(mean_absolute_error(y_test, pred)),
        "r2": float(r2_score(y_test, pred)),
        "path": str(DEMAND_MODEL_PATH),
        "cached": False,
    }
    joblib.dump({"model": model, "features": list(X.columns), "metrics": metrics}, DEMAND_MODEL_PATH)
    return metrics


def ensure_models() -> dict:
    return {
        "eta": train_eta_model(),
        "demand": train_demand_model(),
    }


def _load(path: Path) -> dict:
    if not path.exists():
        ensure_models()
    return joblib.load(path)


def predict_eta_minutes(row: dict) -> float:
    bundle = _load(ETA_MODEL_PATH)
    model = bundle["model"]
    features = bundle["features"]
    priority_map = {"low": 1, "standard": 2, "high": 3, "critical": 4}
    x = pd.DataFrame(
        [
            {
                "battery_kwh": float(row["battery_kwh"]),
                "soc_pct": float(row["soc_pct"]),
                "target_soc_pct": float(row["target_soc_pct"]),
                "allocated_power_kw": max(float(row.get("allocated_power_kw", 0) or 0), 0.5),
                "priority_score": priority_map.get(str(row.get("priority_tier", "standard")).lower(), 2),
                "hour": int(row.get("hour", pd.Timestamp.now().hour)),
            }
        ]
    )[features]
    return float(max(1.0, model.predict(x)[0]))


def annotate_board_with_eta(board: pd.DataFrame) -> pd.DataFrame:
    if board.empty:
        return board
    out = board.copy()
    hour = pd.Timestamp.now().hour
    etas = []
    for _, r in out.iterrows():
        etas.append(
            predict_eta_minutes(
                {
                    "battery_kwh": r["battery_kwh"],
                    "soc_pct": r["soc_pct"],
                    "target_soc_pct": r["target_soc_pct"],
                    "allocated_power_kw": r["allocated_power_kw"],
                    "priority_tier": r["priority_tier"],
                    "hour": hour,
                }
            )
        )
    out["eta_minutes"] = np.round(etas, 1)
    return out


def forecast_site_demand(hours_ahead: int = 12, site_cap_kw: float = 150.0) -> pd.DataFrame:
    bundle = _load(DEMAND_MODEL_PATH)
    model = bundle["model"]
    features = bundle["features"]
    now = pd.Timestamp.now()
    placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
    active = query_df(
        f"SELECT COUNT(*) AS n FROM sessions WHERE status IN ({placeholders})",
        ACTIVE_STATUSES,
    )
    active_n = int(active.iloc[0]["n"]) if not active.empty else 0

    rows = []
    for h in range(hours_ahead):
        ts = now + pd.Timedelta(hours=h)
        hour = int(ts.hour)
        tariff = 0.32 if 16 <= hour < 21 else (0.12 if hour >= 22 or hour < 6 else 0.18)
        x = pd.DataFrame(
            [
                {
                    "hour": hour,
                    "day_of_week": int(ts.dayofweek),
                    "active_sessions": active_n,
                    "site_cap_kw": site_cap_kw,
                    "tariff": tariff,
                }
            ]
        )[features]
        pred = float(model.predict(x)[0])
        rows.append(
            {
                "ts": ts,
                "hour": hour,
                "forecast_load_kw": round(min(pred, site_cap_kw), 2),
                "tariff": tariff,
            }
        )
    return pd.DataFrame(rows)


def model_metrics() -> dict:
    ensure_models()
    eta = joblib.load(ETA_MODEL_PATH).get("metrics", {})
    demand = joblib.load(DEMAND_MODEL_PATH).get("metrics", {})
    return {"eta": eta, "demand": demand}
