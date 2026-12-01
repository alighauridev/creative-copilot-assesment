"""Turn an uploaded file into ordered blocks of text, each with its location.

A block is {"text", "section", "page"} for PDFs or {"text", "section",
"line_start", "line_end"} for text files. "section" is the nearest heading above
the block, so answers can say *where* in a document something came from.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from pathlib import Path

import pymupdf


class ExtractionError(ValueError):
    pass


def extract_pdf(path: Path) -> tuple[list[dict], int]:
    doc = pymupdf.open(path)
    lines = []  # (page, size, bold, text)
    for pno, page in enumerate(doc, 1):
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = unicodedata.normalize("NFKC", " ".join(s["text"].strip() for s in spans))
                size = max(s["size"] for s in spans)
                bold = all("bold" in s["font"].lower() or s["flags"] & 16 for s in spans)
                lines.append((pno, size, bold, text, block["number"]))
    if not lines:
        raise ExtractionError("No text layer found. Scanned PDFs (images only) are not supported.")
    body = statistics.median(s for _, s, _, _, _ in lines)

    def is_heading(size, bold, text):
        short = len(text) <= 80 and not text.endswith((".", ",", ";"))
        return short and (size >= body * 1.15 or (bold and len(text.split()) <= 10))

    blocks, section, cur, cur_page, cur_block = [], None, [], None, None

    def flush():
        if cur:
            blocks.append({"text": " ".join(cur).strip(), "section": section, "page": cur_page})
            cur.clear()

    for pno, size, bold, text, bno in lines:
        if is_heading(size, bold, text):
            flush()
            section = text
            continue
        if pno != cur_page or bno != cur_block:
            flush()
            cur_page, cur_block = pno, bno
        cur.append(text)
    flush()
    return [b for b in blocks if b["text"]], doc.page_count


_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")


def extract_text(path: Path) -> list[dict]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    text = unicodedata.normalize("NFKC", text)
    lines = text.splitlines()
    blocks, section, cur, start = [], None, [], None

    def flush(end):
        if cur:
            blocks.append({"text": " ".join(x.strip() for x in cur), "section": section, "line_start": start, "line_end": end})
            cur.clear()

    for i, line in enumerate(lines, 1):
        s = line.strip()
        m = _MD_HEADING.match(line)
        # A heading: a markdown heading, or a short line in capitals / ending with ':' on its own.
        if m or (s and len(s) <= 60 and (s.isupper() or (s.endswith(":") and len(s.split()) <= 6))):
            flush(i - 1)
            section = (m.group(1) if m else s).strip().rstrip(":")
            continue
        if not s:
            flush(i - 1)
            continue
        if not cur:
            start = i
        cur.append(s)
    flush(len(lines))
    if not blocks:
        raise ExtractionError("The file contains no text.")
    return blocks
