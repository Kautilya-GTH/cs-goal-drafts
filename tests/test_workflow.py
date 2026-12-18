import pytest

from src import review, store
from src.cs_api import APIError, GoalsAPI
from src.workflow import PrerequisiteError, on_closed_won
from tests.conftest import FIXTURE, MOCK, TODAY


def close(conn, opp, **kw):
    store.close_won(conn, opp)
    return on_closed_won(conn, opp, MOCK, today=TODAY, **kw)


def test_creates_drafts_one_request_per_goal(conn):
    res = close(conn, "OPP-2001")
    assert res.outcome == "created" and res.created == 3
    statuses = {s for (s,) in conn.execute("SELECT status FROM goals")}
    assert statuses == {"Draft"}
    reqs = conn.execute("SELECT method, path, status FROM api_requests").fetchall()
    assert reqs == [("POST", "/goals", 201)] * 3


def test_new_status_option(conn):
    store.set_setting(conn, "draft_status", "New")
    close(conn, "OPP-2003")
    assert conn.execute("SELECT DISTINCT status FROM goals").fetchall() == [("New",)]


def test_rerun_is_idempotent(conn):
    close(conn, "OPP-2001")
    again = on_closed_won(conn, "OPP-2001", MOCK, today=TODAY)
    assert again.created == 0 and len(again.goal_ids) == 3
    assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 3


def test_skips_without_csm_unless_allowed(conn):
    assert close(conn, "OPP-2002").outcome == "skipped_no_csm"
    assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 0
    assert close(conn, "OPP-2002", require_csm=False).created == 2


def test_only_closed_won_triggers(conn):
    with pytest.raises(ValueError, match="not Closed Won"):
        on_closed_won(conn, "OPP-2001", MOCK, today=TODAY)


def test_prerequisites_are_enforced():
    c = store.connect(":memory:")
    store.seed(c, FIXTURE, draft_status=None)
    store.close_won(c, "OPP-2001")
    with pytest.raises(PrerequisiteError, match="Draft"):
        on_closed_won(c, "OPP-2001", MOCK, today=TODAY)
    c.execute("DELETE FROM goal_types")
    store.set_setting(c, "draft_status", "Draft")
    with pytest.raises(PrerequisiteError, match="goal types"):
        on_closed_won(c, "OPP-2001", MOCK, today=TODAY)


def test_api_rejects_batches_and_active_status(conn):
    api = GoalsAPI(conn, "2026-03-01")
    with pytest.raises(APIError) as e:
        api.create_goal([{"name": "a"}], idempotency_key="k")
    assert e.value.status == 400
    base = {"account_id": "ACC-001", "name": "n", "description": "d", "goal_type": "GT-ADOPT",
            "source": "CRM"}
    with pytest.raises(APIError, match="must start as"):
        api.create_goal({**base, "status": "Active"}, idempotency_key="k1")
    with pytest.raises(APIError, match="unknown goal type"):
        api.create_goal({**base, "status": "Draft", "goal_type": "GT-X"}, idempotency_key="k2")


def test_notify_sends_reasoning_and_link_to_csm(conn):
    close(conn, "OPP-2001", notify=True)
    recipient, text = conn.execute("SELECT recipient, text FROM outbox").fetchone()
    assert recipient == "csm.priya"
    assert "cs://account/ACC-001/goals" in text and "CALL-801@00:09:05" in text


def test_review_edit_activate_and_report(conn):
    ids = close(conn, "OPP-2001").goal_ids
    close(conn, "OPP-2002", require_csm=False)
    review.activate(conn, ids[0], by="csm.priya", on="2026-03-02")
    review.edit(conn, ids[1], name="Cut dispatch planning to 1 hour a day")
    review.activate(conn, ids[1], by="csm.priya", on="2026-03-02")
    with pytest.raises(ValueError, match="already Active"):
        review.activate(conn, ids[0], by="x", on="2026-03-03")
    with pytest.raises(ValueError, match="only drafts"):
        review.edit(conn, ids[0], name="late change")
    r = review.report(conn)
    assert (r.drafts_created, r.activated, r.still_draft) == (5, 2, 3)
    assert r.activated_without_edits == 1 and r.avg_edits_before_activation == 0.5
    assert r.services_target_met                         # both Services customers have a goal
