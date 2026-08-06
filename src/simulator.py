"""Python charger simulator."""

from __future__ import annotations

from datetime import datetime

from src.config import (
    CHARGING_STATUSES,
    STATUS_COMPLETE,
    STATUS_CONNECTED,
)
from src.db import execute, query_df
from src.optimizer import allocate_power


def tick(minutes: float = 1.0) -> dict:
    """Advance active sessions by `minutes` of simulated time."""
    allocate_power()

    placeholders = ",".join("?" for _ in CHARGING_STATUSES)
    active = query_df(
        f"""
        SELECT s.id, s.allocated_power_kw, s.soc_pct, s.target_soc_pct, s.energy_kwh,
               v.battery_kwh, s.charger_id, s.status
        FROM sessions s
        JOIN vehicles v ON v.id = s.vehicle_id
        WHERE s.status IN ({placeholders})
          AND s.soc_pct < s.target_soc_pct
        """,
        CHARGING_STATUSES,
    )

    completed = 0
    hours = minutes / 60.0
    for _, row in active.iterrows():
        power = float(row["allocated_power_kw"])
        if power <= 0:
            continue

        delta_kwh = power * hours
        battery = max(float(row["battery_kwh"]), 1.0)
        new_energy = float(row["energy_kwh"]) + delta_kwh
        new_soc = min(
            float(row["target_soc_pct"]),
            float(row["soc_pct"]) + (delta_kwh / battery) * 100.0,
        )
        status = str(row["status"])

        if new_soc >= float(row["target_soc_pct"]) - 0.05:
            status = STATUS_COMPLETE
            completed += 1
            execute(
                "UPDATE sessions SET soc_pct = ?, energy_kwh = ?, status = ?, "
                "allocated_power_kw = 0, ended_at = datetime('now') WHERE id = ?",
                (new_soc, new_energy, status, int(row["id"])),
            )
            execute(
                "UPDATE chargers SET status = 'Available' WHERE id = ?",
                (int(row["charger_id"]),),
            )
        else:
            execute(
                "UPDATE sessions SET soc_pct = ?, energy_kwh = ? WHERE id = ?",
                (new_soc, new_energy, int(row["id"])),
            )

        execute(
            "INSERT INTO meter_readings (session_id, power_kw, soc_pct, energy_kwh) "
            "VALUES (?, ?, ?, ?)",
            (
                int(row["id"]),
                0.0 if status == STATUS_COMPLETE else power,
                new_soc,
                new_energy,
            ),
        )

    # Re-run optimizer after completions free capacity
    allocate_power()

    placeholders = ",".join("?" for _ in CHARGING_STATUSES)
    site_load = query_df(
        f"""
        SELECT COALESCE(SUM(allocated_power_kw), 0) AS load_kw
        FROM sessions
        WHERE status IN ({placeholders})
        """,
        CHARGING_STATUSES,
    )
    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "active_sessions": int(len(active)),
        "completed": completed,
        "site_load_kw": float(site_load.iloc[0]["load_kw"]),
    }


def plug_in(
    charger_id: int,
    vehicle_id: int,
    target_soc: float = 90.0,
    departure_hour: int = 17,
    start_soc: float = 25.0,
) -> int:
    veh = query_df("SELECT tenant_id FROM vehicles WHERE id = ?", (vehicle_id,))
    if veh.empty:
        raise ValueError("Unknown vehicle")
    charger = query_df("SELECT status FROM chargers WHERE id = ?", (charger_id,))
    if charger.empty:
        raise ValueError("Unknown charger")
    if str(charger.iloc[0]["status"]) == "Occupied":
        raise ValueError("Charger already occupied")

    # Vehicle already in an active session?
    busy = query_df(
        """
        SELECT id FROM sessions
        WHERE vehicle_id = ? AND status != ?
        LIMIT 1
        """,
        (vehicle_id, STATUS_COMPLETE),
    )
    if not busy.empty:
        raise ValueError("Vehicle already has an active session")

    tenant_id = int(veh.iloc[0]["tenant_id"])
    sid = execute(
        "INSERT INTO sessions "
        "(charger_id, vehicle_id, tenant_id, status, soc_pct, target_soc_pct, "
        "allocated_power_kw, energy_kwh, departure_hour, started_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, datetime('now'))",
        (
            charger_id,
            vehicle_id,
            tenant_id,
            STATUS_CONNECTED,
            float(start_soc),
            float(target_soc),
            int(departure_hour),
        ),
    )
    execute("UPDATE chargers SET status = 'Occupied' WHERE id = ?", (charger_id,))
    execute(
        "INSERT INTO meter_readings (session_id, power_kw, soc_pct, energy_kwh) "
        "VALUES (?, 0, ?, 0)",
        (sid, float(start_soc)),
    )
    allocate_power()
    return sid


def remote_stop(session_id: int) -> None:
    row = query_df("SELECT charger_id FROM sessions WHERE id = ?", (session_id,))
    if row.empty:
        return
    execute(
        "UPDATE sessions SET status = ?, allocated_power_kw = 0, "
        "ended_at = datetime('now') WHERE id = ?",
        (STATUS_COMPLETE, session_id),
    )
    execute(
        "UPDATE chargers SET status = 'Available' WHERE id = ?",
        (int(row.iloc[0]["charger_id"]),),
    )
    allocate_power()
