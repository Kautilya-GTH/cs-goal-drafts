"""Pluggable LLM layer. Offline by default.

    mock       deterministic, rule-based stand-in used by tests and the demo (default)
    anthropic  Claude via the Messages API        needs ANTHROPIC_API_KEY, LLM_MODEL
    openai     Chat Completions API                needs OPENAI_API_KEY, LLM_MODEL
    cortex     Snowflake Cortex COMPLETE()         needs snowflake-connector-python,
               SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD (or other auth), LLM_MODEL

Pick one with the LLM_PROVIDER environment variable or --llm on the CLI.
Every provider returns plain text; callers parse and validate JSON themselves.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

PROVIDERS = ("mock", "anthropic", "openai", "cortex")
TIMEOUT_S = 60


class LLMError(RuntimeError):
    pass


@dataclass
class LLM:
    """A text-in, text-out model call. `fn(system, prompt) -> str`."""

    name: str
    fn: Callable[[str, str], str]

    def complete(self, system: str, prompt: str) -> str:
        return self.fn(system, prompt)


def _env(key: str) -> str:
    value = os.environ.get(key)
    if not value:
        raise LLMError(f"environment variable {key} is required for this provider")
    return value


def _post_json(url: str, headers: dict[str, str], body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 (fixed https URLs)
        return json.loads(resp.read())


def _anthropic(system: str, prompt: str) -> str:
    data = _post_json(
        "https://api.anthropic.com/v1/messages",
        {"x-api-key": _env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"},
        {"model": _env("LLM_MODEL"), "max_tokens": 4096, "system": system,
         "messages": [{"role": "user", "content": prompt}]},
    )
    return "".join(block.get("text", "") for block in data.get("content", []))


def _openai(system: str, prompt: str) -> str:
    data = _post_json(
        "https://api.openai.com/v1/chat/completions",
        {"authorization": f"Bearer {_env('OPENAI_API_KEY')}"},
        {"model": _env("LLM_MODEL"),
         "messages": [{"role": "system", "content": system},
                      {"role": "user", "content": prompt}]},
    )
    return data["choices"][0]["message"]["content"]


def _cortex(system: str, prompt: str) -> str:
    try:
        import snowflake.connector  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise LLMError("pip install snowflake-connector-python to use the cortex provider") from exc
    conn = snowflake.connector.connect(
        account=_env("SNOWFLAKE_ACCOUNT"), user=_env("SNOWFLAKE_USER"),
        password=os.environ.get("SNOWFLAKE_PASSWORD"),
        authenticator=os.environ.get("SNOWFLAKE_AUTHENTICATOR", "snowflake"),
        warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE"), role=os.environ.get("SNOWFLAKE_ROLE"),
    )
    try:
        cur = conn.cursor()
        cur.execute("SELECT SNOWFLAKE.CORTEX.COMPLETE(%s, %s)",
                    (_env("LLM_MODEL"), f"{system}\n\n{prompt}"))
        return cur.fetchone()[0]
    finally:
        conn.close()


def get_llm(provider: str | None, mock: Callable[[str, str], str]) -> LLM:
    """Return the requested provider; `mock` is the project's offline stand-in."""
    name = provider or os.environ.get("LLM_PROVIDER", "mock")
    if name == "mock":
        return LLM("mock", mock)
    if name == "anthropic":
        return LLM(name, _anthropic)
    if name == "openai":
        return LLM(name, _openai)
    if name == "cortex":
        return LLM(name, _cortex)
    raise LLMError(f"unknown LLM provider {name!r}; choose from {PROVIDERS}")


def parse_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (tolerates ```json fences)."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text[text.find("{"): text.rfind("}") + 1]
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise LLMError(f"model did not return valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise LLMError("model returned JSON that is not an object")
    return value
