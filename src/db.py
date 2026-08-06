"""SQLite persistence layer."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

import pandas as pd

from src.config import DB_PATH

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT NOT NULL UNIQUE,
    billing_plan TEXT NOT NULL DEFAULT 'standard',
    sla_priority REAL NOT NULL DEFAULT 1.0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    power_cap_kw REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS chargers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id INTEGER NOT NULL REFERENCES sites(id),
    name TEXT NOT NULL UNIQUE,
    max_power_kw REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'Available',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    label TEXT NOT NULL,
    battery_kwh REAL NOT NULL,
    driver_name TEXT NOT NULL,
    priority_tier TEXT NOT NULL DEFAULT 'standard',
    UNIQUE(tenant_id, label)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    charger_id INTEGER NOT NULL REFERENCES chargers(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    status TEXT NOT NULL DEFAULT 'Queued',
    soc_pct REAL NOT NULL DEFAULT 20.0,
    target_soc_pct REAL NOT NULL DEFAULT 90.0,
    allocated_power_kw REAL NOT NULL DEFAULT 0.0,
    energy_kwh REAL NOT NULL DEFAULT 0.0,
    departure_hour INTEGER NOT NULL DEFAULT 17,
    started_at TEXT,
    ended_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS meter_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    power_kw REAL NOT NULL,
    soc_pct REAL NOT NULL,
    energy_kwh REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    period_label TEXT NOT NULL,
    total_kwh REAL NOT NULL,
    amount_usd REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS site_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    power_cap_kw REAL NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db_cursor() -> Iterator[sqlite3.Cursor]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_cursor() as cur:
        cur.executescript(SCHEMA)


def query_df(sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> pd.DataFrame:
    conn = get_connection()
    try:
        return pd.read_sql_query(sql, conn, params=params or [])
    finally:
        conn.close()


def execute(sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> int:
    with db_cursor() as cur:
        cur.execute(sql, params or [])
        return int(cur.lastrowid or 0)


def execute_many(sql: str, rows: list[tuple[Any, ...]]) -> None:
    with db_cursor() as cur:
        cur.executemany(sql, rows)


def reset_db() -> None:
    """Clear all tables in-place (avoids Windows file-lock errors vs deleting the DB file)."""
    init_db()
    with db_cursor() as cur:
        cur.executescript(
            """
            PRAGMA foreign_keys = OFF;
            DELETE FROM meter_readings;
            DELETE FROM invoices;
            DELETE FROM sessions;
            DELETE FROM vehicles;
            DELETE FROM chargers;
            DELETE FROM tenants;
            DELETE FROM sites;
            DELETE FROM site_settings;
            DELETE FROM sqlite_sequence;
            PRAGMA foreign_keys = ON;
            """
        )
