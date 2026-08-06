"""Live constrained power allocation via PuLP."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pulp

from src.config import (
    ACTIVE_STATUSES,
    PRIORITY_WEIGHTS,
    STATUS_CHARGING,
    STATUS_QUEUED,
    STATUS_THROTTLED,
    TARIFF_MID,
    TARIFF_OFF_PEAK,
    TARIFF_PEAK,
)
from src.db import execute, query_df


@dataclass
class AllocationResult:
    session_id: int
    allocated_kw: float
    status: str
    reason: str


def current_tariff_usd_per_kwh(hour: int | None = None) -> float:
    hour = datetime.now().hour if hour is None else hour
    if 22 <= hour or hour < 6:
        return TARIFF_OFF_PEAK
    if 16 <= hour < 21:
        return TARIFF_PEAK
    return TARIFF_MID


def get_site_power_cap() -> float:
    df = query_df("SELECT power_cap_kw FROM site_settings WHERE id = 1")
    if df.empty:
        return 150.0
    return float(df.iloc[0]["power_cap_kw"])


def set_site_power_cap(cap_kw: float) -> None:
    execute(
        "UPDATE site_settings SET power_cap_kw = ?, updated_at = datetime('now') WHERE id = 1",
        (float(cap_kw),),
    )
    execute("UPDATE sites SET power_cap_kw = ? WHERE id = 1", (float(cap_kw),))


def _active_demand() -> list[dict]:
    placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
    sql = f"""
        SELECT
            s.id AS session_id,
            s.status,
            s.soc_pct,
            s.target_soc_pct,
            s.departure_hour,
            s.allocated_power_kw,
            c.id AS charger_id,
            c.max_power_kw,
            v.priority_tier,
            v.battery_kwh,
            t.sla_priority,
            t.company_name
        FROM sessions s
        JOIN chargers c ON c.id = s.charger_id
        JOIN vehicles v ON v.id = s.vehicle_id
        JOIN tenants t ON t.id = s.tenant_id
        WHERE s.status IN ({placeholders})
          AND s.soc_pct < s.target_soc_pct
    """
    return query_df(sql, ACTIVE_STATUSES).to_dict(orient="records")


def allocate_power(power_cap_kw: float | None = None) -> list[AllocationResult]:
    """Maximize priority-weighted power under site capacity. Equal-share fallback."""
    rows = _active_demand()
    cap = get_site_power_cap() if power_cap_kw is None else float(power_cap_kw)
    if not rows:
        return []

    tariff = current_tariff_usd_per_kwh()
    tariff_factor = 1.0 / max(tariff, 0.05)

    try:
        return _solve_pulp(rows, cap, tariff_factor)
    except Exception:
        return _fallback_equal_share(rows, cap)


def _solve_pulp(rows: list[dict], cap: float, tariff_factor: float) -> list[AllocationResult]:
    prob = pulp.LpProblem("grid_aware_ev_allocation", pulp.LpMaximize)
    power_vars = {
        r["session_id"]: pulp.LpVariable(
            f"p_{r['session_id']}",
            lowBound=0,
            upBound=float(r["max_power_kw"]),
        )
        for r in rows
    }
    prob += pulp.lpSum(power_vars.values()) <= cap

    obj_terms = []
    for r in rows:
        sid = r["session_id"]
        tier = str(r["priority_tier"]).lower()
        pri = PRIORITY_WEIGHTS.get(tier, 1.0) * float(r["sla_priority"])
        # Hours until departure (wrap past midnight so late-night demos stay sane)
        dep = int(r["departure_hour"])
        now_h = datetime.now().hour
        hours_left = dep - now_h if dep >= now_h else (24 - now_h + dep)
        hours_left = max(1, hours_left)
        urgency = (float(r["target_soc_pct"]) - float(r["soc_pct"])) / hours_left
        weight = pri * (1.0 + 0.05 * urgency) * tariff_factor
        obj_terms.append(weight * power_vars[sid])
    prob += pulp.lpSum(obj_terms)

    status_code = prob.solve(pulp.PULP_CBC_CMD(msg=False))
    if pulp.LpStatus[status_code] != "Optimal":
        raise RuntimeError(f"Solver status: {pulp.LpStatus[status_code]}")

    total = sum(float(pulp.value(v) or 0.0) for v in power_vars.values())
    results: list[AllocationResult] = []
    for r in rows:
        sid = r["session_id"]
        kw = float(pulp.value(power_vars[sid]) or 0.0)
        status, reason = _status_for(kw, float(r["max_power_kw"]), total, cap)
        _persist_allocation(sid, kw, status)
        results.append(AllocationResult(sid, round(kw, 2), status, reason))
    return results


def _fallback_equal_share(rows: list[dict], cap: float) -> list[AllocationResult]:
    n = len(rows)
    share = cap / n if n else 0.0
    results: list[AllocationResult] = []
    running = 0.0
    for r in rows:
        kw = min(share, float(r["max_power_kw"]))
        running += kw
        status, reason = _status_for(kw, float(r["max_power_kw"]), running, cap)
        _persist_allocation(r["session_id"], kw, status)
        results.append(
            AllocationResult(r["session_id"], round(kw, 2), status, f"Fallback: {reason}")
        )
    return results


def _status_for(kw: float, max_kw: float, total: float, cap: float) -> tuple[str, str]:
    if kw <= 0.05:
        return STATUS_QUEUED, "No power under site cap"
    if total >= cap * 0.95 and kw < max_kw * 0.85:
        return STATUS_THROTTLED, "Capped by site limit"
    return STATUS_CHARGING, "Allocated by optimizer"


def _persist_allocation(session_id: int, kw: float, status: str) -> None:
    execute(
        "UPDATE sessions SET allocated_power_kw = ?, status = ? WHERE id = ?",
        (kw, status, session_id),
    )
    if status != STATUS_QUEUED:
        execute(
            "UPDATE chargers SET status = 'Occupied' WHERE id = "
            "(SELECT charger_id FROM sessions WHERE id = ?)",
            (session_id,),
        )
