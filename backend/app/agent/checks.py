"""Deterministic checks on the final answer, run in the graph's finalize node.

1. Citations: [#c123] tags become numbered references [1], [2] with a source
   list (file, page/lines/timestamps, section, passage). A tag that does not
   match a passage retrieved in this conversation is removed and counted.
   This proves the cited passage was retrieved, not that it supports the
   sentence; that limit is stated in the README.
2. Numbers: every number in the answer is looked for in the tool results and
   the user's messages. Numbers found nowhere are reported as "unverified", so a
   number the model calculated or invented shows up in the UI and the trace.
"""
from __future__ import annotations

import re

from langchain_core.messages import HumanMessage, ToolMessage

from ..llm import text_of

TAG = re.compile(r"\[\s*#c\d+(?:\s*,\s*#?c?\d+)*\s*\]")
TAG_ID = re.compile(r"#?c?(\d+)")
NUM = re.compile(r"(?<![\w-])\d[\d,]*(?:\.\d+)?%?")


def retrieved_chunks(messages) -> dict[int, dict]:
    out = {}
    for m in messages:
        if isinstance(m, ToolMessage) and isinstance(m.artifact, dict) and m.artifact.get("kind") == "chunks":
            for c in m.artifact["chunks"]:
                out[int(c["id"])] = c
    return out


def render_citations(answer: str, chunks: dict[int, dict]) -> tuple[str, list[dict], int]:
    numbers: dict[int, int] = {}
    sources: list[dict] = []
    invalid = 0

    def repl(m: re.Match) -> str:
        nonlocal invalid
        refs = []
        for cid in (int(x) for x in TAG_ID.findall(m.group(0).strip("[]"))):
            if cid not in chunks:
                invalid += 1
                continue
            if cid not in numbers:
                numbers[cid] = len(numbers) + 1
                sources.append({"n": numbers[cid], **chunks[cid]})
            refs.append(f"[{numbers[cid]}]")
        return "".join(dict.fromkeys(refs))

    text = TAG.sub(repl, answer)
    text = re.sub(r"[ \t]+([.,;:])", r"\1", text)
    return text, sources, invalid


def _numbers(s: str) -> set[str]:
    return {n.replace(",", "").rstrip("%").rstrip(".") for n in NUM.findall(s)}


def unverified_numbers(answer: str, messages, turn_start: int = 0) -> list[str]:
    """Numbers in the answer that appear in no tool result and no user message of the conversation."""
    known: set[str] = set()
    for m in messages:
        if isinstance(m, (ToolMessage, HumanMessage)):
            known |= _numbers(text_of(m))
    body = re.sub(r"\[\d+\]", "", answer)                 # citation markers
    body = re.sub(r"AD-\d+", "", body)                    # ad ids
    body = re.sub(r"(?m)^\s*\d+[.)]\s", "", body)         # list numbering
    out = []
    for n in _numbers(body):
        bare = n.split(".")[0]
        if n in known or (len(bare) == 4 and bare.startswith("20")):  # years
            continue
        try:
            if float(n) <= 10 and "." not in n:  # small counts ("five ads", "3 rules") are not data
                continue
        except ValueError:
            continue
        out.append(n)
    return sorted(set(out))
