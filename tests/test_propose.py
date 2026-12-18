from datetime import date

import pytest

from src.llm import LLMError
from src.propose import FALLBACK_TYPE, gather, map_goals, propose
from tests.conftest import MOCK, TODAY


def test_mock_maps_to_library_templates_and_custom(conn):
    p = propose(gather(conn, "OPP-2001"), MOCK, TODAY)
    by_tpl = {g.template_id: g for g in p.goals}
    assert set(by_tpl) == {"TPL-ONBOARD-USERS", "TPL-CUT-TIME", "TPL-NEW-TEAM"}
    assert by_tpl["TPL-ONBOARD-USERS"].due_date == "2026-04-30"
    assert by_tpl["TPL-CUT-TIME"].metrics == ({"name": "hours per day", "baseline": 3.0,
                                               "target": 1.0},)
    assert all("coffee" not in g.description for g in p.goals)      # chatter isn't a goal
    custom = propose(gather(conn, "OPP-2002"), MOCK, TODAY).goals[1]
    assert custom.template_id is None and custom.goal_type == FALLBACK_TYPE


def _ctx(conn):
    return gather(conn, "OPP-2001")


def test_template_decides_the_goal_type(conn):
    data = {"goals": [{"name": "Onboard", "goal_type": "GT-GROW",
                       "template_id": "TPL-ONBOARD-USERS", "source": "CALL-801@00:03:20"}]}
    assert map_goals(data, _ctx(conn), TODAY).goals[0].goal_type == "GT-ADOPT"


def test_unknown_template_and_type_fall_back_to_custom_other(conn):
    data = {"goals": [{"name": "X", "goal_type": "GT-NOPE", "template_id": "TPL-NOPE",
                       "source": "CRM"}]}
    p = map_goals(data, _ctx(conn), TODAY)
    assert (p.goals[0].template_id, p.goals[0].goal_type) == (None, FALLBACK_TYPE)
    assert "unknown template 'TPL-NOPE'" in p.notes[0]


@pytest.mark.parametrize("due,kept", [("2026-06-30", "2026-06-30"), ("2026-02-01", None),
                                      ("next spring", None), (None, None)])
def test_due_date_only_when_real_and_future(conn, due, kept):
    data = {"goals": [{"name": "G", "goal_type": "GT-ADOPT", "due_date": due, "source": "CRM"}]}
    assert map_goals(data, _ctx(conn), TODAY).goals[0].due_date == kept


def test_metrics_only_when_they_map_cleanly(conn):
    data = {"goals": [{"name": "G", "goal_type": "GT-EFF", "source": "CRM", "metrics": [
        {"name": "hours", "baseline": 3, "target": 1},
        {"name": "quality", "baseline": "good", "target": "great"},
        {"baseline": 1, "target": 2},
        {"name": "flag", "baseline": True, "target": False}]}]}
    assert map_goals(data, _ctx(conn), TODAY).goals[0].metrics == (
        {"name": "hours", "baseline": 3, "target": 1},)


def test_ungrounded_goals_dropped_duplicates_merged_and_capped(conn):
    goals = [{"name": "Invented", "goal_type": "GT-ADOPT", "source": "CALL-999@1"},
             {"name": "Same", "goal_type": "GT-ADOPT", "source": "CRM"},
             {"name": "same", "goal_type": "GT-ADOPT", "source": "CRM"}]
    goals += [{"name": f"G{i}", "goal_type": "GT-ADOPT", "source": "CRM"} for i in range(10)]
    p = map_goals({"goals": goals}, _ctx(conn), TODAY)
    assert p.dropped == 1
    assert [g.name for g in p.goals][:2] == ["Same", "G0"] and len(p.goals) == 5


@pytest.mark.parametrize("bad", [{}, {"goals": "x"}, {"goals": [{"source": "CRM"}]}])
def test_malformed_replies_rejected(conn, bad):
    with pytest.raises(LLMError):
        map_goals(bad, _ctx(conn), date(2026, 1, 1))
