"""Tests run against the Postgres from docker compose (localhost:5544).

The LLM is replaced by a scripted fake, so tests are free, fast and deterministic.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

os.environ.setdefault("SEED_ANCHOR_DATE", "2026-11-30")

# Tests get their own database next to the app's, so they never touch real uploads or conversations.
_BASE = os.environ.get("DATABASE_URL", "postgresql://copilot:copilot@localhost:5544/copilot")
os.environ["DATABASE_URL"] = _BASE.rsplit("/", 1)[0] + "/copilot_test"
os.environ.setdefault("UPLOAD_DIR", str(Path(__file__).resolve().parents[2] / "data" / "test-uploads"))


def _create_test_db():
    import psycopg

    with psycopg.connect(_BASE, autocommit=True) as c:
        if not c.execute("select 1 from pg_database where datname = 'copilot_test'").fetchone():
            c.execute("create database copilot_test")


_create_test_db()
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


class ScriptedModel(BaseChatModel):
    """Returns the given messages in order, one per call, and records what it was sent."""
    _script: list = PrivateAttr()
    _seen: list = PrivateAttr(default_factory=list)

    def __init__(self, script):
        super().__init__()
        self._script = list(script)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self._seen.append(messages)
        return ChatResult(generations=[ChatGeneration(message=self._script.pop(0))])

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "scripted"


@pytest.fixture(scope="session", autouse=True)
def seeded_db():
    from app.ads.seed import seed

    seed(reset=True)
    yield
