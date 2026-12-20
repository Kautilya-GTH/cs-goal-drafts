# Gainsight goal automation

**When a deal closes, draft the customer's success goals so the CSM reviews and activates them instead of writing them from scratch.**

Customers say what they want to achieve during the sales process: onboard a team by a date, replace a manual process, cut time on a task, expand to another site. Those statements rarely become customer success goals without a CSM re-reading calls and notes. This workflow turns them into draft goals in the customer-success platform, mapped to the team's goal types and library templates, with the source line attached, ready for the CSM to edit and activate.

> **About this repo.** I designed and built this workflow. This repo is a public reference implementation of the pattern. It runs on **synthetic data only** and contains no employer code, data, customer names or internal configuration. It makes no claims about production use or results.

## How it works

```
 deal moves to Closed Won ──► preflight: goal types configured? draft status agreed (Draft/New)?
        │                     CSM assigned? (optional check; skip and log if not)
        ▼
 gather   CRM notes + what the customer said on calls (tagged CALL-801@00:03:20)
        ▼
 propose  LLM returns goals: name · description · goal type · library template · due date ·
          metrics · reasoning · source
        ▼
 map      template known      → use it (its goal type wins)
          type known          → custom goal of that type
          neither             → custom goal under "Other"
          due date            → kept only if a real date in the future
          metrics             → kept only with a name and numeric baseline + target
          no real source      → goal dropped
        ▼
 create   CS platform goals API, ONE goal per request (looped), status Draft or New,
          idempotency key per account + goal name, so re-runs never duplicate
        ▼
 review   CSM edits what's wrong, then activates  ·  optional Slack note with reasoning + link
```

| Step | In the real setup | In this repo |
|---|---|---|
| Trigger | Opportunity reaches Closed Won in Salesforce | `close-won` command |
| Insights | Gong transcripts and Salesforce context | `calls` and `opportunities` tables from `fixtures/world.json` |
| Proposal | LLM mapping to Gainsight goal types and the Goals Library | pluggable LLM (offline mock by default) + mapping rules |
| Create | Gainsight API, one goal per request | `GoalsAPI` stand-in that rejects batches and enforces Draft/New |
| Review | CSM opens the customer's goals in Gainsight | `review` command: edit, activate |
| Notify | Slack | local outbox |

## Success criteria, measured

The project's success criteria were *minimal manual effort*, *less time creating goals* and *at least one goal per Services customer*. The `report` command measures proxies for each, from the data:

- **manual effort:** drafts activated with no edits, and average edits before activation
- **coverage:** Services customers with at least one goal, against the target of all of them
- **throughput:** drafts created, activated and still waiting for review

## Quick start

```bash
pip install -e ".[dev]"

python -m src.cli seed --draft-status Draft
python -m src.cli close-won --opportunity OPP-2001 --today 2026-03-01 --notify
python -m src.cli goals --account ACC-001
python -m src.cli close-won --opportunity OPP-2002 --today 2026-03-01        # no CSM: skipped
python -m src.cli close-won --opportunity OPP-2002 --today 2026-03-01 --allow-no-csm
python -m src.cli review --goal 1 --activate --by csm.priya
python -m src.cli review --goal 2 --name "Cut dispatch planning to 1 hour a day" --activate
python -m src.cli report

ruff check . && pytest -q
```

### Example (synthetic)

```
#1 [Draft] Onboard all 40 drivers at the two pilot depots by 2026-04-30  (GT-ADOPT, TPL-ONBOARD-USERS) due 2026-04-30
#2 [Draft] Reduce dispatch planning from 3 hours a day to 1 hour  (GT-EFF, TPL-CUT-TIME) metrics [{'name': 'hours per day', 'baseline': 3.0, 'target': 1.0}]
#3 [Draft] Expand to the next team, the six remaining depots  (GT-GROW, TPL-NEW-TEAM)

drafts created: 5  activated: 2  still draft: 3
activated with no edits: 1  avg edits before activation: 0.5
services customers with >= 1 goal: 2/2 (target met: True)
```

## Using a real model

```bash
export LLM_PROVIDER=anthropic   LLM_MODEL=<model id>   ANTHROPIC_API_KEY=...
# or LLM_PROVIDER=openai (OPENAI_API_KEY) · or LLM_PROVIDER=cortex (pip install -e ".[cortex]")
python -m src.cli close-won --opportunity OPP-2003
```

The mapping and validation rules apply to every provider.

## Project layout

```
fixtures/world.json   synthetic accounts, deals, calls, goal types and goal library
src/store.py          SQLite stand-ins for the CRM, call data and CS platform
src/cs_api.py         goals API stand-in: one goal per request, Draft/New only, idempotent
src/propose.py        context, prompt, offline mock model, mapping and validation
src/workflow.py       prerequisites, trigger, CSM check, create loop, notification
src/review.py         CSM edit/activate and the success-criteria report
src/llm.py            pluggable providers: mock, anthropic, openai, cortex
src/cli.py            seed · close-won · goals · review · report
```

## Tests

26 tests cover template and goal-type mapping, the custom fallback, due-date and metric rules, grounding, de-duplication and the goal cap, malformed replies, one-request-per-goal creation, the Draft/New choice, idempotent re-runs, the CSM check, prerequisites, notifications, the review flow and the success report.

## License

MIT. See [LICENSE](LICENSE).
