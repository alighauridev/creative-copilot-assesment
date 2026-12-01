"""Uploads: accept a file, then process it in the background worker.

    upload  ->  documents row (status queued)  ->  worker claims it
            ->  extract (PDF / text) or analyse (video, Gemini)
            ->  chunk  ->  embed locally  ->  store chunks  ->  summarise (1 LLM call)
            ->  status ready

Each processing run is one trace in Phoenix (root span "process_upload", a child
span per stage, and the LLM calls inside them).
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import time
import uuid
from pathlib import Path

from opentelemetry.trace import Status, StatusCode

from ..config import settings
from ..db import q, q1, tx
from ..llm import cost_usd, invoke_resilient, text_of
from ..observability import trace_id_of, tracer
from . import chunking, embeddings, extract, video

KINDS = {".pdf": "pdf", ".txt": "text", ".md": "text", ".markdown": "text",
         ".mp4": "video", ".mov": "video", ".webm": "video", ".mpeg": "video", ".m4v": "video"}
VIDEO_MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mpeg": "video/mpeg", ".m4v": "video/mp4"}


class UploadRejected(ValueError):
    pass


def create(filename: str, data: bytes) -> dict:
    ext = Path(filename).suffix.lower()
    kind = KINDS.get(ext)
    if not kind:
        raise UploadRejected(f"Unsupported file type {ext or '(none)'}. Upload a PDF, a .txt/.md file, or a video (.mp4, .mov, .webm).")
    if not data:
        raise UploadRejected("The file is empty.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise UploadRejected(f"The file is larger than {settings.max_upload_mb} MB.")
    if kind == "pdf" and not data.startswith(b"%PDF"):
        raise UploadRejected("This does not look like a PDF.")
    sha = hashlib.sha256(data).hexdigest()
    dup = q1("select id, filename, status from documents where sha256 = %s and status <> 'failed'", (sha,))
    if dup:
        return {**dup, "duplicate": True}
    doc_id = uuid.uuid4()
    path = settings.upload_dir / f"{doc_id}{ext}"
    path.write_bytes(data)
    mime = VIDEO_MIME.get(ext) or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    row = q1("""insert into documents (id, filename, kind, mime, bytes, sha256, storage_path) values (%s, %s, %s, %s, %s, %s, %s)
                returning id, filename, kind, status, created_at""", (doc_id, Path(filename).name[:200], kind, mime, len(data), sha, str(path)))
    return {**row, "duplicate": False}


def _stage(doc_id, stage: str):
    q("update documents set stage = %s, heartbeat_at = now(), updated_at = now() where id = %s", (stage, doc_id))


SUMMARY_PROMPT = """Describe this uploaded document for a marketing assistant that must decide when to search it.
In at most two sentences say what kind of document it is (e.g. brand guide, campaign brief, meeting notes) and what it covers.
Then list its main section headings, comma-separated, on a line starting "Sections:".

Document "{name}":
{text}"""


def _summarise(name: str, chunks: list[dict]) -> tuple[str, dict]:
    text = "\n".join(f"[{c['section'] or ''}] {c['text']}" for c in chunks)[:12_000]
    msg = invoke_resilient(SUMMARY_PROMPT.format(name=name, text=text))
    u = msg.usage_metadata or {}
    usage = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0)}
    usage["cost_usd"] = cost_usd(usage["input_tokens"], usage["output_tokens"])
    return text_of(msg).strip(), usage


def process(doc: dict):
    """Process one claimed document. Raises on failure; the worker records the error."""
    t = tracer()
    with t.start_as_current_span("process_upload", attributes={
        "openinference.span.kind": "CHAIN", "input.value": doc["filename"], "document.id": str(doc["id"]),
        "document.kind": doc["kind"], "document.bytes": doc["bytes"], "metadata": json.dumps({"document_id": str(doc["id"])}),
    }) as root:
        q("update documents set trace_id = %s where id = %s", (trace_id_of(root), doc["id"]))
        t0, usage_total, pages, duration = time.perf_counter(), {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}, None, None
        path = Path(doc["storage_path"])
        try:
            if doc["kind"] == "video":
                _stage(doc["id"], "analysing video")
                with t.start_as_current_span("analyse_video", attributes={"openinference.span.kind": "LLM", "llm.model_name": settings.video_model}) as sp:
                    analysis, usage = video.analyse(path, doc["mime"])
                    sp.set_attribute("llm.token_count.prompt", usage["input_tokens"])
                    sp.set_attribute("llm.token_count.completion", usage["output_tokens"])
                    sp.set_attribute("output.value", analysis.model_dump_json()[:20_000])
                for k in usage_total:
                    usage_total[k] += usage[k]
                chunks, duration, summary = video.to_chunks(analysis), analysis.duration_s, analysis.summary
            else:
                _stage(doc["id"], "extracting")
                with t.start_as_current_span("extract", attributes={"openinference.span.kind": "CHAIN"}) as sp:
                    if doc["kind"] == "pdf":
                        blocks, pages = extract.extract_pdf(path)
                    else:
                        blocks = extract.extract_text(path)
                    sp.set_attribute("output.value", f"{len(blocks)} blocks" + (f", {pages} pages" if pages else ""))
                _stage(doc["id"], "chunking")
                with t.start_as_current_span("chunk", attributes={"openinference.span.kind": "CHAIN"}) as sp:
                    chunks = chunking.chunk(blocks)
                    sp.set_attribute("output.value", f"{len(chunks)} chunks")
                summary = None

            _stage(doc["id"], "embedding")
            with t.start_as_current_span("embed", attributes={"openinference.span.kind": "EMBEDDING", "embedding.model_name": settings.embed_model}) as sp:
                vecs = embeddings.embed_passages([f"{c['section'] or ''}. {c['text']}" for c in chunks])
                sp.set_attribute("output.value", f"{len(vecs)} vectors x {settings.embed_dim}")

            if summary is None:
                _stage(doc["id"], "summarising")
                try:
                    summary, usage = _summarise(doc["filename"], chunks)
                    for k in usage_total:
                        usage_total[k] += usage[k]
                except Exception as e:  # noqa: BLE001  the summary is a convenience; the passages are what answers use
                    root.add_event("summary_failed", {"error": str(e)[:500]})
                    heads = list(dict.fromkeys(c["section"] for c in chunks if c.get("section")))
                    summary = "Sections: " + ", ".join(heads[:15]) if heads else None

            with t.start_as_current_span("store", attributes={"openinference.span.kind": "CHAIN"}), tx() as c:
                c.execute("delete from chunks where document_id = %s", (doc["id"],))
                c.cursor().executemany(
                    """insert into chunks (document_id, ord, page, section, line_start, line_end, t_start, t_end, text, embedding)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(doc["id"], ch["ord"], ch.get("page"), ch.get("section"), ch.get("line_start"), ch.get("line_end"),
                      ch.get("t_start"), ch.get("t_end"), ch["text"], v) for ch, v in zip(chunks, vecs)])
                c.execute("""update documents set status = 'ready', stage = null, error = null, n_chunks = %s, pages = %s, duration_s = %s,
                             summary = %s, cost_usd = %s, updated_at = now() where id = %s""",
                          (len(chunks), pages, duration, summary, usage_total["cost_usd"], doc["id"]))
            root.set_attribute("output.value", summary or "")
            root.set_attribute("llm.token_count.prompt", usage_total["input_tokens"])
            root.set_attribute("llm.token_count.completion", usage_total["output_tokens"])
            root.set_attribute("cost.usd", usage_total["cost_usd"])
            root.set_attribute("latency_ms", round((time.perf_counter() - t0) * 1000))
        except Exception as e:
            root.record_exception(e)
            root.set_status(Status(StatusCode.ERROR, str(e)))
            raise
