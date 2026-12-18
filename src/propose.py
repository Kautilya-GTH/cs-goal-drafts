"""Ask an LLM for goal proposals from deal context, then map and validate them.

Mapping rules (applied to whatever the model returns):
  * a known library template wins: the goal takes that template's goal type
  * otherwise a known goal type makes it a custom goal of that type
  * otherwise it becomes a custom goal under the fallback type ("Other")
  * a due date is kept only if it is a real ISO date after today
  * metrics are kept only if each has a name and numeric baseline and target
  * every goal must cite a source it was given; uncited goals are dropped
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from src.llm import LLM, LLMError, parse_json

FALLBACK_TYPE = "GT-OTHER"
MAX_GOALS = 5

SYSTEM = (
    "You draft customer success goals from what a customer said during the sales process. "
    "Use only the material provided. Map each goal to a library template when one fits, "
    "otherwise to a goal type, otherwise propose a custom goal. Add a due date or metrics "
    "only when the customer stated them. Cite the source tag of each goal exactly as given. "
    "Reply with one JSON object only."
)

PROMPT = """Account: {account}
CRM notes: {crm_notes}

Goal types: {types}
Goal library templates: {templates}

What the customer said:
{lines}

Return {{"goals": [{{"name": str, "description": str, "goal_type": str,
"template_id": str|null, "due_date": "YYYY-MM-DD"|null,
"metrics": [{{"name": str, "baseline": number, "target": number}}],
"reasoning": str, "source": str}}]}} with at most {max_goals} goals."""


@dataclass(frozen=True)
class Context:
    opportunity_id: str
    account_id: str
    account_name: str
    csm: str | None
    services_customer: bool
    crm_notes: str
    lines: tuple[tuple[str, str], ...]          # (source tag, text)
    types: dict[str, str]                       # type_id -> name
    templates: dict[str, dict]                  # template_id -> {goal_type, name, keywords}

    @property
    def sources(self) -> frozenset[str]:
        return frozenset(src for src, _ in self.lines) | {"CRM"}


@dataclass(frozen=True)
class Goal:
    name: str
    description: str
    goal_type: str
    template_id: str | None
    due_date: str | None
    metrics: tuple[dict, ...]
    reasoning: str
    source: str


@dataclass(frozen=True)
class Proposal:
    goals: tuple[Goal, ...]
    dropped: int
    notes: tuple[str, ...] = field(default_factory=tuple)


def gather(conn: sqlite3.Connection, opportunity_id: str) -> Context:
    row = conn.execute(
        "SELECT o.account_id, a.name, a.csm, a.services_customer, o.crm_notes "
        "FROM opportunities o JOIN accounts a USING (account_id) WHERE o.opportunity_id = ?",
        (opportunity_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown opportunity {opportunity_id!r}")
    lines = []
    for call_id, lines_json in conn.execute(
            "SELECT call_id, lines_json FROM calls WHERE opportunity_id = ? ORDER BY date, call_id",
            (opportunity_id,)):
        lines += [(f"{call_id}@{ln['t']}", ln["text"]) for ln in json.loads(lines_json)]
    types = dict(conn.execute("SELECT type_id, name FROM goal_types"))
    templates = {tid: {"goal_type": gt, "name": name, "keywords": json.loads(kw)}
                 for tid, gt, name, kw in conn.execute("SELECT * FROM goal_library")}
    return Context(opportunity_id, row[0], row[1], row[2], bool(row[3]), row[4] or "",
                   tuple(lines), types, templates)


def build_prompt(ctx: Context) -> str:
    return PROMPT.format(
        account=ctx.account_name, crm_notes=ctx.crm_notes or "none",
        types=", ".join(f"{k} ({v})" for k, v in sorted(ctx.types.items())),
        templates=", ".join(f"{k} [{v['goal_type']}] {v['name']}"
                            for k, v in sorted(ctx.templates.items())),
        lines="\n".join(f"[{src}] {text}" for src, text in ctx.lines) or "(no calls)",
        max_goals=MAX_GOALS)


# --- Offline stand-in -----------------------------------------------------------------
_GOAL_LINE = re.compile(r"\b(goal|aim|want to|need to|plan to)\b", re.I)
_LINE = re.compile(r"^\[(?P<src>[^\]]+)\] (?P<text>.+)$", re.M)
_TEMPLATE = re.compile(r"^(TPL-[A-Z-]+) \[(GT-[A-Z]+)\] (.+)$")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_FROM_TO = re.compile(r"from (\d+(?:\.\d+)?) (\w+)[^.]*? to (\d+(?:\.\d+)?)", re.I)
_KEYWORDS = {  # PLACEHOLDER keyword hints the mock uses when no template matches
    "GT-ADOPT": ("onboard", "users", "adoption"),
    "GT-EFF": ("reduce", "replace", "faster", "manual"),
    "GT-GROW": ("expand", "next team", "new site"),
}


def mock_llm(system: str, prompt: str) -> str:
    templates = {}
    tpl_line = re.search(r"^Goal library templates: (.+)$", prompt, re.M)
    for part in (tpl_line.group(1).split(", ") if tpl_line else []):
        m = _TEMPLATE.match(part.strip())
        if m:
            templates[m.group(1)] = (m.group(2), m.group(3).lower())
    goals = []
    for m in _LINE.finditer(prompt.split("What the customer said:", 1)[-1]):
        text = m.group("text")
        if not _GOAL_LINE.search(text):
            continue
        low = text.lower()
        template_id = next((tid for tid, (_, name) in templates.items()
                            if any(w in low for w in name.split() if len(w) > 4)), None)
        goal_type = (templates[template_id][0] if template_id else
                     next((t for t, kws in _KEYWORDS.items() if any(k in low for k in kws)),
                          "unknown"))
        metrics = []
        mt = _FROM_TO.search(text)
        if mt:
            metrics.append({"name": f"{mt.group(2)} per day", "baseline": float(mt.group(1)),
                            "target": float(mt.group(3))})
        date_m = _DATE.search(text)
        name = re.sub(r"^(our goal is to|our aim is to|we want to|we need to|we plan to|"
                      r"if the pilot works we plan to)\s+", "", text, flags=re.I).rstrip(".")
        goals.append({"name": name[:1].upper() + name[1:80], "description": text,
                      "goal_type": goal_type, "template_id": template_id,
                      "due_date": date_m.group(1) if date_m else None, "metrics": metrics,
                      "reasoning": "Stated by the customer during the sales process.",
                      "source": m.group("src")})
    return json.dumps({"goals": goals[:MAX_GOALS]})


# --- Mapping and validation --------------------------------------------------------------
def _valid_due_date(value: object, today: date) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed.isoformat() if parsed > today else None


def _clean_metrics(value: object) -> tuple[dict, ...]:
    if not isinstance(value, list):
        return ()
    clean = []
    for m in value:
        if (isinstance(m, dict) and isinstance(m.get("name"), str) and m["name"].strip()
                and all(isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool)
                        for k in ("baseline", "target"))):
            clean.append({"name": m["name"].strip(), "baseline": m["baseline"],
                          "target": m["target"]})
    return tuple(clean)


def map_goals(data: dict, ctx: Context, today: date) -> Proposal:
    raw = data.get("goals")
    if not isinstance(raw, list):
        raise LLMError("reply must contain a 'goals' list")
    goals, dropped, notes, seen = [], 0, [], set()
    for g in raw:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str) or not g["name"].strip():
            raise LLMError("every goal needs a name")
        if str(g.get("source", "")).strip() not in ctx.sources:
            dropped += 1
            continue
        name = g["name"].strip()
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        template_id = g.get("template_id")
        if template_id in ctx.templates:
            goal_type = ctx.templates[template_id]["goal_type"]
        else:
            if template_id:
                notes.append(f"unknown template {template_id!r} ignored for {name!r}")
            template_id = None
            goal_type = g.get("goal_type") if g.get("goal_type") in ctx.types else FALLBACK_TYPE
        due = _valid_due_date(g.get("due_date"), today)
        if g.get("due_date") and due is None:
            notes.append(f"due date {g.get('due_date')!r} dropped for {name!r}")
        goals.append(Goal(name, str(g.get("description") or name).strip(), goal_type,
                          template_id, due, _clean_metrics(g.get("metrics")),
                          str(g.get("reasoning", "")).strip(), str(g["source"]).strip()))
    return Proposal(tuple(goals[:MAX_GOALS]), dropped, tuple(notes))


def propose(ctx: Context, llm: LLM, today: date) -> Proposal:
    return map_goals(parse_json(llm.complete(SYSTEM, build_prompt(ctx))), ctx, today)
