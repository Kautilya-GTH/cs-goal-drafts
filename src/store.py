"""SQLite stand-ins for the CRM, call data and the customer-success platform."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY, name TEXT NOT NULL, csm TEXT,
    services_customer INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS opportunities (
    opportunity_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, stage TEXT NOT NULL,
    close_date TEXT, crm_notes TEXT);
CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL, date TEXT NOT NULL,
    lines_json TEXT NOT NULL);
-- Customer-success platform configuration (a prerequisite: must exist before any run).
CREATE TABLE IF NOT EXISTS goal_types (type_id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goal_library (
    template_id TEXT PRIMARY KEY, goal_type TEXT NOT NULL, name TEXT NOT NULL,
    keywords_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Goals as the platform stores them.
CREATE TABLE IF NOT EXISTS goals (
    goal_id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, name TEXT NOT NULL,
    description TEXT NOT NULL, goal_type TEXT NOT NULL, template_id TEXT,
    status TEXT NOT NULL, due_date TEXT, metrics_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL, reasoning TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE, edits INTEGER NOT NULL DEFAULT 0,
    activated_at TEXT, activated_by TEXT);
CREATE TABLE IF NOT EXISTS api_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, method TEXT NOT NULL, path TEXT NOT NULL,
    status INTEGER NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, recipient TEXT NOT NULL, text TEXT NOT NULL,
    at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, opportunity_id TEXT NOT NULL, at TEXT NOT NULL,
    outcome TEXT NOT NULL, goals_created INTEGER NOT NULL, goals_dropped INTEGER NOT NULL,
    llm TEXT NOT NULL);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    return conn


def seed(conn: sqlite3.Connection, fixture: Path, *, draft_status: str | None = "Draft") -> None:
    """Load the synthetic world. Pass draft_status=None to leave the setting undecided."""
    data = json.loads(Path(fixture).read_text(encoding="utf-8"))
    for table in ("accounts", "opportunities", "calls", "goal_types", "goal_library"):
        conn.execute(f"DELETE FROM {table}")
    conn.executemany("INSERT INTO accounts VALUES (?, ?, ?, ?)",
                     [(a["account_id"], a["name"], a["csm"], int(a["services_customer"]))
                      for a in data["accounts"]])
    conn.executemany("INSERT INTO opportunities VALUES (?, ?, ?, ?, ?)",
                     [(o["opportunity_id"], o["account_id"], o["stage"], o["close_date"],
                       o["crm_notes"]) for o in data["opportunities"]])
    conn.executemany("INSERT INTO calls VALUES (?, ?, ?, ?)",
                     [(c["call_id"], c["opportunity_id"], c["date"], json.dumps(c["lines"]))
                      for c in data["calls"]])
    conn.executemany("INSERT INTO goal_types VALUES (?, ?)",
                     [(t["type_id"], t["name"]) for t in data["goal_types"]])
    conn.executemany("INSERT INTO goal_library VALUES (?, ?, ?, ?)",
                     [(g["template_id"], g["goal_type"], g["name"], json.dumps(g["keywords"]))
                      for g in data["goal_library"]])
    if draft_status is not None:
        set_setting(conn, "draft_status", draft_status)
    conn.commit()


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def close_won(conn: sqlite3.Connection, opportunity_id: str) -> None:
    """Simulates the rep closing the deal in the CRM (the event source)."""
    cur = conn.execute("UPDATE opportunities SET stage = 'Closed Won' WHERE opportunity_id = ?",
                       (opportunity_id,))
    if cur.rowcount == 0:
        raise KeyError(f"unknown opportunity {opportunity_id!r}")
    conn.commit()
