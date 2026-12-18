"""Closed-won -> draft goals in the customer-success platform -> CSM reviews and activates.

Prerequisites, checked before every run:
  * goal types are configured in the platform
  * the team has decided whether drafts start as "Draft" or "New"
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from src import store
from src.cs_api import DRAFT_STATUSES, GoalsAPI
from src.llm import LLM
from src.propose import Proposal, gather, propose


class PrerequisiteError(RuntimeError):
    pass


@dataclass(frozen=True)
class RunResult:
    opportunity_id: str
    outcome: str                  # created | skipped_no_csm
    goal_ids: tuple[int, ...]
    created: int
    proposal: Proposal | None


def preflight(conn: sqlite3.Connection) -> str:
    """Return the agreed draft status, or raise if the platform isn't ready."""
    if conn.execute("SELECT COUNT(*) FROM goal_types").fetchone()[0] == 0:
        raise PrerequisiteError("no goal types configured in the CS platform")
    status = store.get_setting(conn, "draft_status")
    if status not in DRAFT_STATUSES:
        raise PrerequisiteError(
            f"decide whether drafts start as {DRAFT_STATUSES} (setting 'draft_status')")
    return status


def on_closed_won(
    conn: sqlite3.Connection,
    opportunity_id: str,
    llm: LLM,
    *,
    today: date,
    require_csm: bool = True,
    notify: bool = False,
) -> RunResult:
    status = preflight(conn)
    stage = conn.execute("SELECT stage FROM opportunities WHERE opportunity_id = ?",
                         (opportunity_id,)).fetchone()
    if stage is None or stage[0] != "Closed Won":
        raise ValueError(f"{opportunity_id} is not Closed Won")
    ctx = gather(conn, opportunity_id)
    now = today.isoformat()
    if require_csm and not ctx.csm:
        conn.execute("INSERT INTO runs (opportunity_id, at, outcome, goals_created, "
                     "goals_dropped, llm) VALUES (?, ?, ?, 0, 0, ?)",
                     (opportunity_id, now, "skipped_no_csm", llm.name))
        conn.commit()
        return RunResult(opportunity_id, "skipped_no_csm", (), 0, None)

    proposal = propose(ctx, llm, today)
    api = GoalsAPI(conn, now)
    ids, created = [], 0
    for goal in proposal.goals:                      # the API takes one goal per request
        payload = {"account_id": ctx.account_id, "name": goal.name,
                   "description": goal.description, "goal_type": goal.goal_type,
                   "template_id": goal.template_id, "status": status,
                   "due_date": goal.due_date, "metrics": list(goal.metrics),
                   "reasoning": goal.reasoning, "source": goal.source}
        res = api.create_goal(payload, idempotency_key=f"{ctx.account_id}:{goal.name.lower()}")
        ids.append(res.goal_id)
        created += int(res.created)
    conn.execute("INSERT INTO runs (opportunity_id, at, outcome, goals_created, goals_dropped, "
                 "llm) VALUES (?, ?, 'created', ?, ?, ?)",
                 (opportunity_id, now, created, proposal.dropped, llm.name))
    conn.commit()
    if notify and ctx.csm and created:
        lines = [f"- {g.name}: {g.reasoning or 'see source'} ({g.source})" for g in proposal.goals]
        text = (f"Hi @{ctx.csm}, {created} draft goal(s) are waiting for review on "
                f"{ctx.account_name}: cs://account/{ctx.account_id}/goals\n" + "\n".join(lines))
        conn.execute("INSERT INTO outbox (recipient, text, at) VALUES (?, ?, ?)",
                     (ctx.csm, text, now))
        conn.commit()
    return RunResult(opportunity_id, "created", tuple(ids), created, proposal)
