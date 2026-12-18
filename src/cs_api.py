"""A stand-in for the customer-success platform's goals API.

It behaves like the real constraint the workflow has to live with: ONE goal per
create request. The workflow loops over its list and sends them one at a time.
Each request carries an idempotency key, so a re-run never creates duplicates.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

DRAFT_STATUSES = ("Draft", "New")
REQUIRED = ("account_id", "name", "description", "goal_type", "status", "source")


class APIError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status


@dataclass(frozen=True)
class CreateResult:
    goal_id: int
    created: bool          # False when the idempotency key already existed


class GoalsAPI:
    def __init__(self, conn: sqlite3.Connection, now: str):
        self._conn = conn
        self._now = now

    def _log(self, method: str, path: str, status: int) -> None:
        self._conn.execute("INSERT INTO api_requests (method, path, status, at) "
                           "VALUES (?, ?, ?, ?)", (method, path, status, self._now))

    def create_goal(self, payload: dict, idempotency_key: str) -> CreateResult:
        """POST /goals with a single goal object."""
        if isinstance(payload, list):
            self._log("POST", "/goals", 400)
            raise APIError(400, "one goal per request; send goals individually")
        missing = [k for k in REQUIRED if not payload.get(k)]
        if missing:
            self._log("POST", "/goals", 422)
            raise APIError(422, f"missing fields: {missing}")
        if payload["status"] not in DRAFT_STATUSES:
            self._log("POST", "/goals", 422)
            raise APIError(422, f"new goals must start as one of {DRAFT_STATUSES}")
        known = self._conn.execute("SELECT 1 FROM goal_types WHERE type_id = ?",
                                   (payload["goal_type"],)).fetchone()
        if not known:
            self._log("POST", "/goals", 422)
            raise APIError(422, f"unknown goal type {payload['goal_type']!r}")
        existing = self._conn.execute("SELECT goal_id FROM goals WHERE idempotency_key = ?",
                                      (idempotency_key,)).fetchone()
        if existing:
            self._log("POST", "/goals", 200)
            return CreateResult(existing[0], False)
        cur = self._conn.execute(
            "INSERT INTO goals (account_id, name, description, goal_type, template_id, status, "
            "due_date, metrics_json, source, reasoning, created_at, idempotency_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (payload["account_id"], payload["name"], payload["description"],
             payload["goal_type"], payload.get("template_id"), payload["status"],
             payload.get("due_date"), json.dumps(payload.get("metrics", [])),
             payload["source"], payload.get("reasoning", ""), self._now, idempotency_key))
        self._log("POST", "/goals", 201)
        self._conn.commit()
        return CreateResult(cur.lastrowid, True)
