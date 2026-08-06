"""Usage-based, tenant-isolated billing."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from src.db import execute, query_df
from src.optimizer import current_tariff_usd_per_kwh


def usage_by_tenant() -> pd.DataFrame:
    return query_df(
        """
        SELECT
            t.id AS tenant_id,
            t.company_name,
            t.billing_plan,
            COALESCE(SUM(s.energy_kwh), 0) AS total_kwh,
            COUNT(s.id) AS session_count
        FROM tenants t
        LEFT JOIN sessions s ON s.tenant_id = t.id AND s.energy_kwh > 0
        GROUP BY t.id, t.company_name, t.billing_plan
        ORDER BY total_kwh DESC
        """
    )


def estimate_cost(kwh: float, hour: int | None = None) -> float:
    return round(float(kwh) * current_tariff_usd_per_kwh(hour), 2)


def generate_invoices(period_label: str | None = None) -> pd.DataFrame:
    period = period_label or datetime.now().strftime("%Y-%m")
    # Replace invoices for this period so repeated clicks don't duplicate rows
    execute("DELETE FROM invoices WHERE period_label = ?", (period,))
    usage = usage_by_tenant()
    rows = []
    for _, r in usage.iterrows():
        kwh = float(r["total_kwh"])
        amount = estimate_cost(kwh)
        execute(
            "INSERT INTO invoices (tenant_id, period_label, total_kwh, amount_usd) "
            "VALUES (?, ?, ?, ?)",
            (int(r["tenant_id"]), period, kwh, amount),
        )
        rows.append(
            {
                "tenant": r["company_name"],
                "period": period,
                "total_kwh": round(kwh, 2),
                "amount_usd": amount,
                "plan": r["billing_plan"],
            }
        )
    return pd.DataFrame(rows)


def invoices_df() -> pd.DataFrame:
    return query_df(
        """
        SELECT i.id, t.company_name AS tenant, i.period_label, i.total_kwh,
               i.amount_usd, i.created_at
        FROM invoices i
        JOIN tenants t ON t.id = i.tenant_id
        ORDER BY i.id DESC
        """
    )


def live_cost_snapshot() -> pd.DataFrame:
    """Approximate running cost from energy already delivered this cycle period."""
    df = usage_by_tenant()
    if df.empty:
        return df
    df = df.copy()
    df["est_amount_usd"] = df["total_kwh"].map(estimate_cost)
    df["tariff_usd_per_kwh"] = current_tariff_usd_per_kwh()
    return df
