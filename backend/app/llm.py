"""Chat model factory and cost accounting.

The provider is configuration, not code: Gemini by default (the free tier is
enough), OpenAI as an alternative. Cost is computed from the token counts each
call reports and the per-million prices in config, so the same number appears in
the trace, the turns table and the UI.
"""
from __future__ import annotations

import logging
import time
from functools import lru_cache

from langchain_core.language_models import BaseChatModel

from .config import settings


log = logging.getLogger(__name__)


class LLMNotConfigured(RuntimeError):
    pass


@lru_cache
def chat_model(name: str | None = None) -> BaseChatModel:
    name = name or settings.chat_model
    if settings.llm_provider == "gemini":
        if not settings.google_api_key:
            raise LLMNotConfigured("GOOGLE_API_KEY is not set. Add it to .env (a free key from https://aistudio.google.com/apikey).")
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=name, google_api_key=settings.google_api_key, temperature=0,
                                      max_retries=2, timeout=90)
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise LLMNotConfigured("OPENAI_API_KEY is not set.")
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=name, api_key=settings.openai_api_key, temperature=0, max_retries=2, timeout=90)
    raise LLMNotConfigured(f"Unknown LLM_PROVIDER {settings.llm_provider!r}")


def _transient(e: Exception) -> bool:
    t = str(e)
    return any(k in t for k in ("503", "UNAVAILABLE", "high demand", "overloaded", "500 INTERNAL", "429", "RESOURCE_EXHAUSTED"))


def invoke_resilient(messages, *, tools=None):
    """Call the chat model; on a transient provider error (overload, rate limit) retry once,
    then try FALLBACK_MODEL, which has its own quota. Other errors are raised at once.
    Failed attempts stay visible in the trace as errored LLM spans."""
    names = [settings.chat_model] + ([settings.fallback_model] if settings.fallback_model and settings.fallback_model != settings.chat_model else [])
    last: Exception | None = None
    for name in names:
        for attempt in range(2):
            llm = chat_model(name)
            try:
                return (llm.bind_tools(tools) if tools else llm).invoke(messages)
            except Exception as e:  # noqa: BLE001
                if not _transient(e):
                    raise
                last = e
                log.warning("%s failed (%s), attempt %d", name, str(e)[:80], attempt + 1)
                time.sleep(2 * (attempt + 1))
    raise last  # type: ignore[misc]


def cost_usd(input_tokens: int, output_tokens: int, *, video: bool = False) -> float:
    pi, po = ((settings.video_price_input_per_m, settings.video_price_output_per_m) if video
              else (settings.price_input_per_m, settings.price_output_per_m))
    return round((input_tokens * pi + output_tokens * po) / 1_000_000, 6)


def text_of(message) -> str:
    """Plain text of a message whose content may be a string or a list of content blocks."""
    c = getattr(message, "content", message)
    if isinstance(c, str):
        return c
    out = []
    for part in c or []:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and part.get("type") == "text":
            out.append(part.get("text", ""))
    return "".join(out)
