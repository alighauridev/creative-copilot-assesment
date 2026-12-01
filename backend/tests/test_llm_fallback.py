"""Transient provider errors (503 overload, 429 rate limit) retry, then move to the fallback model."""
import dataclasses

import pytest

from app import llm


class Flaky:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls.append(self.name)
        if self.name == "primary":
            raise RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand.")
        return f"answer from {self.name}"


@pytest.fixture
def two_models(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, chat_model="primary", fallback_model="backup"))
    monkeypatch.setattr(llm, "chat_model", lambda name=None: Flaky(name, calls))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return calls


def test_overload_retries_then_falls_back(two_models):
    assert llm.invoke_resilient(["hi"], tools=[]) == "answer from backup"
    assert two_models == ["primary", "primary", "backup"]


def test_non_transient_error_is_raised_immediately(two_models, monkeypatch):
    class Broken(Flaky):
        def invoke(self, messages):
            self.calls.append(self.name)
            raise ValueError("400 INVALID_ARGUMENT: bad request")
    monkeypatch.setattr(llm, "chat_model", lambda name=None: Broken(name, two_models))
    with pytest.raises(ValueError):
        llm.invoke_resilient(["hi"])
    assert two_models == ["primary"]
