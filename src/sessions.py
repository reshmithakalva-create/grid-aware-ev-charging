"""Session board and registry queries."""

from __future__ import annotations

import pandas as pd

from src.config import ACTIVE_STATUSES, CHARGING_STATUSES, STATUS_COMPLETE
from src.db import query_df


def session_board(active_only: bool = True) -> pd.DataFrame:
    df = query_df(
        """
        SELECT
            s.id AS session_id,
            s.status,
            ROUND(s.soc_pct, 1) AS soc_pct,
            s.target_soc_pct,
            ROUND(s.allocated_power_kw, 1) AS allocated_power_kw,
            ROUND(s.energy_kwh, 2) AS energy_kwh,
            s.departure_hour,
            c.name AS charger,
            c.max_power_kw,
            v.label AS vehicle,
            v.driver_name,
            v.priority_tier,
            v.battery_kwh,
            t.company_name AS tenant
        FROM sessions s
        JOIN chargers c ON c.id = s.charger_id
        JOIN vehicles v ON v.id = s.vehicle_id
        JOIN tenants t ON t.id = s.tenant_id
        ORDER BY s.id DESC
        """
    )
    if active_only and not df.empty:
        df = df[df["status"].isin(ACTIVE_STATUSES)].copy()
    return df


def site_power_snapshot() -> pd.DataFrame:
    placeholders = ",".join("?" for _ in CHARGING_STATUSES)
    return query_df(
        f"""
        SELECT t.company_name AS tenant,
               ROUND(SUM(s.allocated_power_kw), 1) AS power_kw,
               COUNT(*) AS sessions
        FROM sessions s
        JOIN tenants t ON t.id = s.tenant_id
        WHERE s.status IN ({placeholders})
        GROUP BY t.company_name
        ORDER BY power_kw DESC
        """,
        CHARGING_STATUSES,
    )


def meter_series(limit: int = 200) -> pd.DataFrame:
    return query_df(
        """
        SELECT m.ts, ROUND(m.power_kw, 1) AS power_kw, ROUND(m.soc_pct, 1) AS soc_pct,
               c.name AS charger, t.company_name AS tenant
        FROM meter_readings m
        JOIN sessions s ON s.id = m.session_id
        JOIN chargers c ON c.id = s.charger_id
        JOIN tenants t ON t.id = s.tenant_id
        ORDER BY m.id DESC
        LIMIT ?
        """,
        (limit,),
    )


def chargers_df() -> pd.DataFrame:
    return query_df(
        """
        SELECT c.id, c.name, c.max_power_kw, c.status
        FROM chargers c
        ORDER BY c.name
        """
    )


def vehicles_df() -> pd.DataFrame:
    return query_df(
        """
        SELECT v.id, v.label, v.battery_kwh, v.driver_name, v.priority_tier,
               t.company_name AS tenant
        FROM vehicles v
        JOIN tenants t ON t.id = v.tenant_id
        ORDER BY t.company_name, v.label
        """
    )


def tenants_df() -> pd.DataFrame:
    return query_df(
        "SELECT id, company_name, billing_plan, sla_priority FROM tenants ORDER BY company_name"
    )


def free_chargers_df() -> pd.DataFrame:
    return query_df(
        "SELECT id, name, max_power_kw FROM chargers WHERE status = 'Available' ORDER BY name"
    )


def idle_vehicles_df() -> pd.DataFrame:
    return query_df(
        """
        SELECT v.id, v.label || ' (' || t.company_name || ')' AS label
        FROM vehicles v
        JOIN tenants t ON t.id = v.tenant_id
        WHERE v.id NOT IN (
            SELECT vehicle_id FROM sessions WHERE status != ?
        )
        ORDER BY label
        """,
        (STATUS_COMPLETE,),
    )
