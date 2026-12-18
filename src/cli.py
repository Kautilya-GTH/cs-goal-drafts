"""Command line.

    python -m src.cli seed      --db out/goals.sqlite [--draft-status Draft|New]
    python -m src.cli close-won --db out/goals.sqlite --opportunity OPP-2001 [--notify]
                                [--allow-no-csm] [--today 2026-03-01] [--llm mock]
    python -m src.cli goals     --db out/goals.sqlite --account ACC-001
    python -m src.cli review    --db out/goals.sqlite --goal 1 [--name ...] [--description ...]
                                [--activate --by csm.priya]
    python -m src.cli report    --db out/goals.sqlite
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from src import review, store
from src.cs_api import DRAFT_STATUSES
from src.llm import PROVIDERS, get_llm
from src.propose import mock_llm
from src.workflow import on_closed_won

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "world.json"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="goals", description="Draft CS goals from closed-won deals")
    sub = p.add_subparsers(dest="cmd", required=True)
    db_default = Path("out/goals.sqlite")
    s = sub.add_parser("seed")
    s.add_argument("--db", type=Path, default=db_default)
    s.add_argument("--fixture", type=Path, default=FIXTURE)
    s.add_argument("--draft-status", choices=DRAFT_STATUSES, default="Draft")
    c = sub.add_parser("close-won", help="close a deal and draft its goals")
    c.add_argument("--db", type=Path, default=db_default)
    c.add_argument("--opportunity", required=True)
    c.add_argument("--notify", action="store_true")
    c.add_argument("--allow-no-csm", action="store_true", help="draft even if no CSM is assigned")
    c.add_argument("--today", type=date.fromisoformat, default=date.today())
    c.add_argument("--llm", choices=PROVIDERS, default=None)
    g = sub.add_parser("goals", help="list goals for an account")
    g.add_argument("--db", type=Path, default=db_default)
    g.add_argument("--account", required=True)
    r = sub.add_parser("review", help="edit and/or activate a draft goal")
    r.add_argument("--db", type=Path, default=db_default)
    r.add_argument("--goal", type=int, required=True)
    r.add_argument("--name")
    r.add_argument("--description")
    r.add_argument("--activate", action="store_true")
    r.add_argument("--by", default="csm")
    r.add_argument("--today", type=date.fromisoformat, default=date.today())
    rp = sub.add_parser("report", help="success criteria")
    rp.add_argument("--db", type=Path, default=db_default)
    args = p.parse_args(argv)

    conn = store.connect(args.db)
    try:
        if args.cmd == "seed":
            store.seed(conn, args.fixture, draft_status=args.draft_status)
            print(f"seeded {args.db} (drafts start as {args.draft_status})")
        elif args.cmd == "close-won":
            store.close_won(conn, args.opportunity)
            res = on_closed_won(conn, args.opportunity, get_llm(args.llm, mock_llm),
                                today=args.today, require_csm=not args.allow_no_csm,
                                notify=args.notify)
            if res.outcome == "skipped_no_csm":
                print("no CSM assigned: skipped (use --allow-no-csm to draft anyway)")
            else:
                print(f"created {res.created} draft goal(s): {list(res.goal_ids)}")
                for note in res.proposal.notes:
                    print(f"  note: {note}")
        elif args.cmd == "goals":
            for gid, name, gtype, tpl, status, due, metrics in conn.execute(
                    "SELECT goal_id, name, goal_type, template_id, status, due_date, metrics_json "
                    "FROM goals WHERE account_id = ? ORDER BY goal_id", (args.account,)):
                extra = f" due {due}" if due else ""
                extra += f" metrics {json.loads(metrics)}" if metrics != "[]" else ""
                print(f"#{gid} [{status}] {name}  ({gtype}, {tpl or 'custom'}){extra}")
        elif args.cmd == "review":
            if args.name or args.description:
                review.edit(conn, args.goal, name=args.name, description=args.description)
            if args.activate:
                review.activate(conn, args.goal, by=args.by, on=args.today.isoformat())
            print(f"goal {args.goal} updated")
        elif args.cmd == "report":
            r = review.report(conn)
            print(f"drafts created: {r.drafts_created}  activated: {r.activated}  "
                  f"still draft: {r.still_draft}")
            avg = "–" if r.avg_edits_before_activation is None else \
                f"{r.avg_edits_before_activation:.1f}"
            print(f"activated with no edits: {r.activated_without_edits}  "
                  f"avg edits before activation: {avg}")
            print(f"services customers with >= 1 goal: {r.services_customers_with_goal}/"
                  f"{r.services_customers} (target met: {r.services_target_met})")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
