"""CSM review step and the success-criteria report."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from src.cs_api import DRAFT_STATUSES


def edit(conn: sqlite3.Connection, goal_id: int, *, name: str | None = None,
         description: str | None = None) -> None:
    """CSM corrects a draft. Every edit is counted: fewer edits = a better draft."""
    status = _status(conn, goal_id)
    if status not in DRAFT_STATUSES:
        raise ValueError(f"goal {goal_id} is {status}; only drafts can be edited here")
    if name is None and description is None:
        raise ValueError("nothing to edit")
    conn.execute("UPDATE goals SET name = COALESCE(?, name), "
                 "description = COALESCE(?, description), edits = edits + 1 WHERE goal_id = ?",
                 (name, description, goal_id))
    conn.commit()


def activate(conn: sqlite3.Connection, goal_id: int, *, by: str, on: str) -> None:
    status = _status(conn, goal_id)
    if status not in DRAFT_STATUSES:
        raise ValueError(f"goal {goal_id} is already {status}")
    conn.execute("UPDATE goals SET status = 'Active', activated_at = ?, activated_by = ? "
                 "WHERE goal_id = ?", (on, by, goal_id))
    conn.commit()


def _status(conn: sqlite3.Connection, goal_id: int) -> str:
    row = conn.execute("SELECT status FROM goals WHERE goal_id = ?", (goal_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown goal {goal_id}")
    return row[0]


@dataclass(frozen=True)
class Report:
    drafts_created: int
    activated: int
    still_draft: int
    activated_without_edits: int
    avg_edits_before_activation: float | None
    services_customers: int
    services_customers_with_goal: int

    @property
    def services_target_met(self) -> bool:
        """Success criterion: at least one goal per Services customer."""
        return self.services_customers_with_goal == self.services_customers


def report(conn: sqlite3.Connection) -> Report:
    total, active, no_edit, avg = conn.execute(
        "SELECT COUNT(*), SUM(status = 'Active'), SUM(status = 'Active' AND edits = 0), "
        "AVG(CASE WHEN status = 'Active' THEN edits END) FROM goals").fetchone()
    services, covered = conn.execute(
        "SELECT COUNT(*), SUM(EXISTS (SELECT 1 FROM goals g WHERE g.account_id = a.account_id)) "
        "FROM accounts a WHERE services_customer = 1").fetchone()
    active, no_edit, covered = active or 0, no_edit or 0, covered or 0
    return Report(total, active, total - active, no_edit, avg, services, covered)
