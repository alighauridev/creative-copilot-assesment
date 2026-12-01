"""Pack extracted blocks into retrieval chunks.

Chunks never cross a section or a page, so each one has a single, exact
location to cite. Long blocks are split on sentence boundaries. Brand guides and
briefs are short and rule-dense, so chunks are small (~700 characters): one rule
or a few related ones per chunk.
"""
from __future__ import annotations

import re

MAX_CHARS = 700
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(“])")


def _split(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    out, cur = [], ""
    for s in _SENT.split(text):
        if cur and len(cur) + len(s) + 1 > MAX_CHARS:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def _location(b: dict) -> tuple:
    return (b.get("section"), b.get("page"))


def chunk(blocks: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for b in blocks:
        for piece in _split(b["text"]):
            last = chunks[-1] if chunks else None
            if last and _location(last) == _location(b) and len(last["text"]) + len(piece) + 1 <= MAX_CHARS:
                last["text"] += "\n" + piece
                if b.get("line_end"):
                    last["line_end"] = b["line_end"]
                continue
            chunks.append({"text": piece, "section": b.get("section"), "page": b.get("page"),
                           "line_start": b.get("line_start"), "line_end": b.get("line_end")})
    for i, c in enumerate(chunks):
        c["ord"] = i
    return chunks
