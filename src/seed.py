"""Seed demo tenants, chargers, vehicles, and an active session board."""

from __future__ import annotations

from src.config import (
    DEFAULT_SITE_POWER_CAP_KW,
    STATUS_CHARGING,
    STATUS_CONNECTED,
    STATUS_QUEUED,
    STATUS_THROTTLED,
)
from src.db import execute, init_db, query_df, reset_db
from src.optimizer import allocate_power


def _seed_data() -> None:
    execute(
        "INSERT INTO sites (name, power_cap_kw) VALUES (?, ?)",
        ("Downtown Depot", DEFAULT_SITE_POWER_CAP_KW),
    )
    execute(
        "INSERT INTO site_settings (id, power_cap_kw) VALUES (1, ?)",
        (DEFAULT_SITE_POWER_CAP_KW,),
    )

    tenant_specs = [
        ("Apex Logistics", "enterprise", 1.4),
        ("CityRide Transit", "standard", 1.1),
        ("GreenCart Delivery", "startup", 1.0),
    ]
    tenant_ids: list[int] = []
    for company, plan, sla in tenant_specs:
        tid = execute(
            "INSERT INTO tenants (company_name, billing_plan, sla_priority) VALUES (?, ?, ?)",
            (company, plan, sla),
        )
        tenant_ids.append(tid)

    site_id = int(query_df("SELECT id FROM sites ORDER BY id DESC LIMIT 1").iloc[0]["id"])
    charger_specs = [
        ("CP-01", 22.0),
        ("CP-02", 22.0),
        ("CP-03", 50.0),
        ("CP-04", 50.0),
        ("CP-05", 11.0),
        ("CP-06", 11.0),
        ("CP-07", 22.0),
        ("CP-08", 50.0),
    ]
    charger_ids: list[int] = []
    for name, max_kw in charger_specs:
        cid = execute(
            "INSERT INTO chargers (site_id, name, max_power_kw, status) VALUES (?, ?, ?, ?)",
            (site_id, name, max_kw, "Available"),
        )
        charger_ids.append(cid)

    vehicle_specs = [
        (0, "Van-A1", 75.0, "Maya Chen", "high"),
        (0, "Van-A2", 75.0, "Omar Reid", "standard"),
        (0, "Truck-A3", 100.0, "Priya Shah", "critical"),
        (1, "Bus-B1", 250.0, "Luis Ortega", "high"),
        (1, "Bus-B2", 250.0, "Nina Park", "standard"),
        (2, "Cart-C1", 40.0, "Sam Okonkwo", "low"),
        (2, "Cart-C2", 40.0, "Elena Rossi", "standard"),
        (2, "Cart-C3", 55.0, "Jordan Lee", "high"),
    ]
    vehicle_ids: list[int] = []
    for t_idx, label, kwh, driver, tier in vehicle_specs:
        vid = execute(
            "INSERT INTO vehicles (tenant_id, label, battery_kwh, driver_name, priority_tier) "
            "VALUES (?, ?, ?, ?, ?)",
            (tenant_ids[t_idx], label, kwh, driver, tier),
        )
        vehicle_ids.append(vid)

    # charger_idx, vehicle_idx, tenant_idx, status, soc, target, departure
    demo = [
        (0, 0, 0, STATUS_CHARGING, 34.0, 90.0, 16),
        (2, 2, 0, STATUS_THROTTLED, 52.0, 95.0, 14),
        (3, 3, 1, STATUS_CONNECTED, 18.0, 85.0, 18),
        (5, 5, 2, STATUS_QUEUED, 22.0, 80.0, 17),
        (6, 7, 2, STATUS_CHARGING, 61.0, 90.0, 15),
    ]
    for c_idx, v_idx, t_idx, status, soc, target, dep in demo:
        sid = execute(
            "INSERT INTO sessions "
            "(charger_id, vehicle_id, tenant_id, status, soc_pct, target_soc_pct, "
            "allocated_power_kw, energy_kwh, departure_hour, started_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, datetime('now'))",
            (
                charger_ids[c_idx],
                vehicle_ids[v_idx],
                tenant_ids[t_idx],
                status,
                soc,
                target,
                dep,
            ),
        )
        execute(
            "UPDATE chargers SET status = 'Occupied' WHERE id = ?",
            (charger_ids[c_idx],),
        )
        execute(
            "INSERT INTO meter_readings (session_id, power_kw, soc_pct, energy_kwh) "
            "VALUES (?, 0, ?, 0)",
            (sid, soc),
        )

    allocate_power()


def seed_if_empty() -> None:
    init_db()
    existing = query_df("SELECT COUNT(*) AS n FROM tenants")
    if int(existing.iloc[0]["n"]) > 0:
        return
    _seed_data()


def reset_demo() -> None:
    """Clear tables and reload fresh demo sessions."""
    reset_db()
    _seed_data()
