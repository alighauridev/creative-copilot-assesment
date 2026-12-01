"""Video ingestion: Gemini watches the video once and returns a timestamped description.

Approach: upload the file to the Gemini File API and ask for structured JSON
(summary, the opening hook, and consecutive segments with what is said, what is
shown and on-screen text, each with start and end seconds). Each segment
becomes a chunk with t_start/t_end, so answers can cite timestamps exactly like
page numbers. The video is analysed once at upload; chat questions afterwards
only read the stored text, which keeps each chat turn cheap.

Alternative considered: Whisper transcript + sampled frames captioned
separately. More moving parts and two models to host; Gemini reads audio and
frames together natively, which matters for ads where the hook is often
on-screen text rather than speech.
"""
from __future__ import annotations

import time
from pathlib import Path

from pydantic import BaseModel, Field

from ..config import settings
from ..llm import LLMNotConfigured, cost_usd


class Opening(BaseModel):
    t_end: float = Field(description="End of the opening hook in seconds, usually 2-5 s")
    spoken: str = Field(description="Exact words spoken in the opening, or empty")
    on_screen_text: str = Field(description="Exact text shown on screen in the opening, or empty")
    visual: str = Field(description="What is shown in the opening")


class Segment(BaseModel):
    t_start: float
    t_end: float
    label: str = Field(description="A short name for this moment, e.g. 'Product reveal'")
    spoken: str = Field(description="Transcript of speech in this segment, verbatim, or empty")
    on_screen_text: str = Field(description="On-screen text in this segment, verbatim, or empty")
    visual: str = Field(description="What happens visually")
    key_moment: bool = Field(description="True for moments a marketer would call out: hook, product reveal, offer, CTA, logo")


class VideoAnalysis(BaseModel):
    duration_s: float
    summary: str = Field(description="3-5 sentence summary of the video and its message")
    opening: Opening
    segments: list[Segment] = Field(description="Consecutive segments covering the whole video, each 2-10 s long")


PROMPT = """You are analysing a short video ad for a marketing team.
Watch and listen to the whole video. Return:
- the duration in seconds,
- a factual summary,
- the opening hook (the first line spoken or shown, typically the first 2-5 seconds),
- consecutive segments covering the whole video with start/end seconds, verbatim speech and on-screen text, and what is shown.
Only describe what is actually in the video. Do not guess at brand names, prices or claims you cannot see or hear."""


def mmss(t: float | None) -> str:
    t = int(round(t or 0))
    return f"{t // 60}:{t % 60:02d}"


def analyse(path: Path, mime: str) -> tuple[VideoAnalysis, dict]:
    if not settings.google_api_key:
        raise LLMNotConfigured("Video analysis uses Gemini: set GOOGLE_API_KEY in .env.")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.google_api_key)
    f = client.files.upload(file=str(path), config={"mime_type": mime})
    try:
        deadline = time.time() + 300
        while f.state and f.state.name == "PROCESSING":
            if time.time() > deadline:
                raise TimeoutError("Gemini took more than 5 minutes to process the video.")
            time.sleep(2)
            f = client.files.get(name=f.name)
        if f.state and f.state.name == "FAILED":
            raise RuntimeError("Gemini could not process this video.")
        resp = client.models.generate_content(
            model=settings.video_model, contents=[f, PROMPT],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json", response_schema=VideoAnalysis))
    finally:
        try:
            client.files.delete(name=f.name)
        except Exception:  # noqa: BLE001
            pass
    analysis = resp.parsed if isinstance(resp.parsed, VideoAnalysis) else VideoAnalysis.model_validate_json(resp.text)
    u = resp.usage_metadata
    usage = {"input_tokens": u.prompt_token_count or 0, "output_tokens": (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)}
    usage["cost_usd"] = cost_usd(usage["input_tokens"], usage["output_tokens"], video=True)
    return analysis, usage


def to_chunks(a: VideoAnalysis) -> list[dict]:
    def body(spoken, screen, visual):
        parts = []
        if spoken:
            parts.append(f"Spoken: \"{spoken}\"")
        if screen:
            parts.append(f"On screen: \"{screen}\"")
        if visual:
            parts.append(f"Visual: {visual}")
        return "\n".join(parts)

    chunks = [
        {"section": "Summary", "t_start": 0, "t_end": a.duration_s, "text": a.summary},
        {"section": "Opening hook", "t_start": 0, "t_end": a.opening.t_end, "text": body(a.opening.spoken, a.opening.on_screen_text, a.opening.visual)},
    ]
    for s in a.segments:
        label = f"{'Key moment' if s.key_moment else 'Segment'}: {s.label}"
        chunks.append({"section": label, "t_start": s.t_start, "t_end": s.t_end, "text": body(s.spoken, s.on_screen_text, s.visual) or s.label})
    for i, c in enumerate(chunks):
        c["ord"] = i
    return chunks
