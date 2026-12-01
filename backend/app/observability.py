"""Tracing with OpenTelemetry, exported to Arize Phoenix.

- The LangChain instrumentor records every graph node, LLM call (prompt,
  output, token counts, model) and tool call (arguments, result) as spans.
- The Google GenAI instrumentor covers the direct Gemini calls in video ingestion.
- Each chat turn gets a root span carrying the conversation id as the
  OpenInference session id, so Phoenix groups turns by conversation.
- Cost is added to root spans as attributes and stored in Postgres.

If Phoenix is not reachable the app still works; spans are dropped.
"""
from __future__ import annotations

import logging

import httpx
from opentelemetry import trace

from .config import settings

log = logging.getLogger(__name__)
_tracer = None


def setup(service: str):
    global _tracer
    if _tracer is not None:
        return _tracer
    try:
        from openinference.instrumentation.google_genai import GoogleGenAIInstrumentor
        from openinference.instrumentation.langchain import LangChainInstrumentor
        from phoenix.otel import register

        provider = register(project_name=settings.phoenix_project, endpoint=settings.phoenix_endpoint.rstrip("/") + "/v1/traces",
                            batch=True, verbose=False, set_global_tracer_provider=False)  # keep HTTP request spans out
        LangChainInstrumentor().instrument(tracer_provider=provider)
        GoogleGenAIInstrumentor().instrument(tracer_provider=provider)
        _tracer = provider.get_tracer(service)
    except Exception as e:  # noqa: BLE001
        log.warning("tracing disabled: %s", e)
        _tracer = trace.get_tracer(service)
    return _tracer


def tracer():
    return _tracer or setup("creative-copilot")


def trace_id_of(span) -> str | None:
    ctx = span.get_span_context()
    return format(ctx.trace_id, "032x") if ctx and ctx.trace_id else None


_pid: str | None = None


def _project_id() -> str | None:
    """Phoenix creates the project on the first span, so keep asking until it exists, then cache it."""
    global _pid
    if _pid:
        return _pid
    try:
        r = httpx.get(settings.phoenix_endpoint.rstrip("/") + "/v1/projects", timeout=3)
        for p in r.json().get("data", []):
            if p.get("name") == settings.phoenix_project:
                _pid = p["id"]
    except Exception:  # noqa: BLE001
        return None
    return _pid


def trace_url(trace_id: str | None) -> str | None:
    if not trace_id:
        return None
    pid = _project_id()
    base = settings.phoenix_public_url.rstrip("/")
    return f"{base}/projects/{pid}/traces/{trace_id}" if pid else f"{base}/projects"


def session_url(conversation_id: str) -> str | None:
    pid = _project_id()
    base = settings.phoenix_public_url.rstrip("/")
    return f"{base}/projects/{pid}/sessions" if pid else None
