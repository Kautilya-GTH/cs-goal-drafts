import pytest

from src import llm


def test_default_is_mock(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    model = llm.get_llm(None, lambda s, p: "ok")
    assert model.name == "mock" and model.complete("s", "p") == "ok"


def test_env_selects_provider_and_unknown_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    assert llm.get_llm(None, lambda s, p: "").name == "anthropic"
    with pytest.raises(llm.LLMError, match="unknown LLM provider"):
        llm.get_llm("gpt-in-a-box", lambda s, p: "")


@pytest.mark.parametrize("provider,key", [("anthropic", "ANTHROPIC_API_KEY"),
                                          ("openai", "OPENAI_API_KEY")])
def test_real_providers_need_credentials(monkeypatch, provider, key):
    monkeypatch.delenv(key, raising=False)
    with pytest.raises(llm.LLMError, match=key):
        llm.get_llm(provider, lambda s, p: "").complete("s", "p")
