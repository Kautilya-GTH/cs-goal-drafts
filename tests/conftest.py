from datetime import date
from pathlib import Path

import pytest

from src import store
from src.llm import LLM
from src.propose import mock_llm

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "world.json"
TODAY = date(2026, 3, 1)
MOCK = LLM("mock", mock_llm)


@pytest.fixture
def conn():
    c = store.connect(":memory:")
    store.seed(c, FIXTURE)
    yield c
    c.close()
