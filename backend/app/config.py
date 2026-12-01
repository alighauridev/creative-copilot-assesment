"""All configuration comes from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name) or default)


@dataclass(frozen=True)
class Settings:
    database_url: str = os.environ.get("DATABASE_URL", "postgresql://copilot:copilot@localhost:5544/copilot")

    # LLM: "gemini" (default, free tier) or "openai". The model name is configurable
    # because free-tier quotas differ a lot between models.
    llm_provider: str = os.environ.get("LLM_PROVIDER", "gemini")
    chat_model: str = os.environ.get("CHAT_MODEL", "gemini-3.5-flash-lite")
    video_model: str = os.environ.get("VIDEO_MODEL", "gemini-3.5-flash-lite")
    fallback_model: str = os.environ.get("FALLBACK_MODEL", "gemini-3.1-flash-lite")  # used when the chat model is overloaded
    google_api_key: str = os.environ.get("GOOGLE_API_KEY", "")
    openai_api_key: str = os.environ.get("OPENAI_API_KEY", "")

    # Price per 1M tokens (USD) for the cost shown in traces and the UI.
    # Defaults are the paid-tier list prices of the default model; the free tier costs $0.
    price_input_per_m: float = _float("PRICE_INPUT_PER_M", 0.30)
    price_output_per_m: float = _float("PRICE_OUTPUT_PER_M", 2.50)
    video_price_input_per_m: float = _float("VIDEO_PRICE_INPUT_PER_M", 0.30)
    video_price_output_per_m: float = _float("VIDEO_PRICE_OUTPUT_PER_M", 2.50)

    # Local embeddings: no API quota, nothing leaves the machine to be embedded.
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_dim: int = 384

    phoenix_endpoint: str = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
    phoenix_public_url: str = os.environ.get("PHOENIX_PUBLIC_URL", "http://localhost:6006")
    phoenix_project: str = os.environ.get("PHOENIX_PROJECT_NAME", "creative-copilot")

    upload_dir: Path = Path(os.environ.get("UPLOAD_DIR", str(ROOT / "data" / "uploads")))
    max_upload_mb: int = int(os.environ.get("MAX_UPLOAD_MB", "100"))

    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.environ.get("APP_TIMEZONE", "Asia/Karachi")))
    max_agent_steps: int = int(os.environ.get("MAX_AGENT_STEPS", "8"))
    history_turns: int = int(os.environ.get("HISTORY_TURNS", "6"))


settings = Settings()
settings.upload_dir.mkdir(parents=True, exist_ok=True)
