"""HTTP API (FastAPI).

    POST   /api/uploads                     upload PDF / text / video; processing is queued
    GET    /api/uploads                     list with status
    GET    /api/uploads/{id}                status, error, summary, trace link
    DELETE /api/uploads/{id}
    POST   /api/conversations               start a conversation
    GET    /api/conversations               list, with total cost
    GET    /api/conversations/{id}          turns with answers, sources, checks, cost, trace links
    POST   /api/conversations/{id}/messages ask; the answer streams back as server-sent events
    GET    /api/ads                         the stored ad table with computed metrics
    GET    /api/health
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.trace import Status, StatusCode
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from .. import observability
from ..ads import queries as ad_queries
from ..ads.seed import seed
from ..agent.graph import build
from ..config import settings
from ..db import J, q, q1
from ..ingestion import pipeline
from ..llm import LLMNotConfigured, chat_model, cost_usd, text_of

log = logging.getLogger("api")
STATE: dict = {}
TOOL_LABEL = {"query_ads": "Querying the ad data", "aggregate_ads": "Totalling the ad data",
              "search_uploads": "Searching your uploads", "read_document": "Reading the document"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    n = seed()
    if n:
        log.info("seeded %d ads", n)
    observability.setup("creative-copilot-api")
    pool = AsyncConnectionPool(settings.database_url, min_size=1, max_size=10, open=False,
                               kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
    await pool.open()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    STATE["graph"] = build(saver)
    STATE["locks"] = {}
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(title="Creative Copilot", lifespan=lifespan)


def s(x):
    return json.loads(json.dumps(x, default=str))


# ── Uploads ────────────────────────────────────────────

@app.post("/api/uploads")
async def upload(files: list[UploadFile] = File(...)):
    out = []
    for f in files:
        data = await f.read()
        try:
            out.append(pipeline.create(f.filename or "upload", data))
        except pipeline.UploadRejected as e:
            out.append({"filename": f.filename, "status": "rejected", "error": str(e)})
    return s(out)


DOC_COLS = """id, filename, kind, bytes, status, stage, attempts, error, pages, duration_s, n_chunks, summary, trace_id, cost_usd,
              created_at, updated_at"""


@app.get("/api/uploads")
def list_uploads():
    rows = q(f"select {DOC_COLS} from documents order by created_at desc")
    for r in rows:
        r["trace_url"] = observability.trace_url(r["trace_id"])
    return s(rows)


@app.get("/api/uploads/{doc_id}")
def get_upload(doc_id: uuid.UUID):
    r = q1(f"select {DOC_COLS} from documents where id = %s", (doc_id,))
    if not r:
        raise HTTPException(404, "No such upload")
    r["trace_url"] = observability.trace_url(r["trace_id"])
    return s(r)


@app.delete("/api/uploads/{doc_id}")
def delete_upload(doc_id: uuid.UUID):
    r = q1("delete from documents where id = %s returning storage_path", (doc_id,))
    if not r:
        raise HTTPException(404, "No such upload")
    Path(r["storage_path"]).unlink(missing_ok=True)
    return {"ok": True}


# ── Conversations ──────────────────────────────────────

@app.post("/api/conversations")
def new_conversation():
    return s(q1("insert into conversations default values returning id, title, created_at"))


@app.get("/api/conversations")
def conversations():
    return s(q("""select c.id, c.title, c.created_at, c.updated_at, count(t.id) as turns, coalesce(sum(t.cost_usd), 0) as cost_usd,
                         coalesce(sum(t.input_tokens + t.output_tokens), 0) as tokens
                  from conversations c left join turns t on t.conversation_id = c.id
                  group by c.id order by c.updated_at desc limit 100"""))


@app.get("/api/conversations/{cid}")
def conversation(cid: uuid.UUID):
    c = q1("select id, title, created_at from conversations where id = %s", (cid,))
    if not c:
        raise HTTPException(404, "No such conversation")
    turns = q("select * from turns where conversation_id = %s order by id", (cid,))
    for t in turns:
        t["trace_url"] = observability.trace_url(t["trace_id"])
    return s({**c, "turns": turns, "cost_usd": sum(float(t["cost_usd"]) for t in turns)})


class MessageIn(BaseModel):
    message: str


def _sse(event: str, data) -> dict:
    return {"event": event, "data": json.dumps(data, default=str)}


@app.post("/api/conversations/{cid}/messages")
async def ask(cid: uuid.UUID, body: MessageIn):
    question = body.message.strip()[:4000]
    if not question:
        raise HTTPException(400, "Type a question.")
    if not q1("select 1 from conversations where id = %s", (cid,)):
        raise HTTPException(404, "No such conversation")
    try:
        chat_model()
    except LLMNotConfigured as e:
        raise HTTPException(503, str(e))
    lock = STATE["locks"].setdefault(str(cid), asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, "This conversation is still answering the previous question.")
    q("update conversations set title = coalesce(title, %s), updated_at = now() where id = %s", (question[:80], cid))
    return EventSourceResponse(_turn(str(cid), question, lock))


async def _turn(cid: str, question: str, lock: asyncio.Lock):
    from openinference.instrumentation import using_session

    graph = STATE["graph"]
    tracer = observability.tracer()
    usage = UsageMetadataCallbackHandler()
    config = {"configurable": {"thread_id": cid}, "callbacks": [usage], "run_name": "agent_graph",
              "recursion_limit": 4 * settings.max_agent_steps + 10}
    t0 = time.perf_counter()
    async with lock:
        with using_session(cid), tracer.start_as_current_span("chat_turn", attributes={
            "openinference.span.kind": "CHAIN", "input.value": question, "session.id": cid,
        }) as root:
            trace_id = observability.trace_id_of(root)
            yield _sse("start", {"trace_id": trace_id})
            answer, sources, chk, err, llm_calls = None, [], {}, None, 0
            try:
                prior = await graph.aget_state(config)
                start = len((prior.values or {}).get("messages", []))
                async for mode, data in graph.astream({"messages": [HumanMessage(question)], "steps": 0, "turn_start": start},
                                                      config, stream_mode=["messages", "updates"]):
                    if mode == "messages":
                        chunk, meta = data
                        if meta.get("langgraph_node") == "agent" and isinstance(chunk, AIMessageChunk) and not chunk.tool_call_chunks:
                            text = text_of(chunk)
                            if text:
                                yield _sse("token", {"text": text})
                    elif mode == "updates":
                        for node, upd in (data or {}).items():
                            for m in (upd or {}).get("messages", []) if isinstance(upd, dict) else []:
                                if isinstance(m, AIMessage) and m.tool_calls:
                                    for tc in m.tool_calls:
                                        yield _sse("tool", {"name": tc["name"], "label": TOOL_LABEL.get(tc["name"], tc["name"]), "args": tc["args"], "state": "start"})
                                    yield _sse("reset", {})  # text streamed before a tool call was thinking aloud
                                elif isinstance(m, ToolMessage):
                                    yield _sse("tool", {"name": m.name, "state": "error" if m.status == "error" else "done"})
                final = (await graph.aget_state(config)).values
                answer, sources, chk = final.get("answer"), final.get("sources", []), final.get("checks", {})
                llm_calls = sum(isinstance(m, AIMessage) for m in final.get("messages", [])[start:])
            except Exception as e:  # noqa: BLE001
                log.exception("turn failed")
                err = _friendly(e)
                root.record_exception(e)
                root.set_status(Status(StatusCode.ERROR, err))

            tin = sum(v.get("input_tokens", 0) for v in usage.usage_metadata.values())
            tout = sum(v.get("output_tokens", 0) for v in usage.usage_metadata.values())
            cost = cost_usd(tin, tout)
            latency = round((time.perf_counter() - t0) * 1000)
            row = q1("""insert into turns (conversation_id, question, answer, sources, tool_calls, checks, llm_calls, input_tokens, output_tokens,
                                           cost_usd, latency_ms, trace_id, error)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                     (cid, question, answer, J(sources), J(chk.get("tool_calls", [])), J({k: v for k, v in chk.items() if k != "tool_calls"}),
                      llm_calls, tin, tout, cost, latency, trace_id, err))
            q("update conversations set updated_at = now() where id = %s", (cid,))
            root.set_attribute("output.value", answer or err or "")
            root.set_attribute("llm.token_count.prompt", tin)
            root.set_attribute("llm.token_count.completion", tout)
            root.set_attribute("llm.token_count.total", tin + tout)
            root.set_attribute("cost.usd", cost)
            root.set_attribute("latency_ms", latency)
            root.set_attribute("tools.called", json.dumps([t["name"] for t in chk.get("tool_calls", [])]))
            root.set_attribute("checks.unverified_numbers", json.dumps(chk.get("unverified_numbers", [])))
            root.set_attribute("checks.invalid_citations_removed", chk.get("invalid_citations_removed", 0))
            root.set_attribute("llm.calls", llm_calls)
            if err:
                yield _sse("error", {"message": err, "turn_id": row["id"], "trace_url": observability.trace_url(trace_id)})
                return
            yield _sse("done", s({"turn_id": row["id"], "answer": answer, "sources": sources, "checks": chk, "input_tokens": tin,
                                  "output_tokens": tout, "llm_calls": llm_calls, "cost_usd": cost, "latency_ms": latency, "trace_id": trace_id,
                                  "trace_url": observability.trace_url(trace_id)}))


def _friendly(e: Exception) -> str:
    text = str(e)
    if "RESOURCE_EXHAUSTED" in text or "429" in text or "quota" in text.lower():
        return "The model's rate limit or daily quota was reached. Wait a minute and try again, or switch CHAT_MODEL in .env."
    if "503" in text or "UNAVAILABLE" in text or "high demand" in text:
        return "The model provider is overloaded right now (503), and the fallback model was too. Try again in a minute."
    if isinstance(e, LLMNotConfigured):
        return text
    return f"Something went wrong while answering ({type(e).__name__}). The trace has the details."


# ── Stored data ────────────────────────────────────────

@app.get("/api/ads")
def ads():
    res = ad_queries.top_ads("launched_on", "desc", 50)
    return s({"rows": [ad_queries.fmt_row(r) for r in res["rows"]], "definitions": ad_queries.DEFINITIONS})


@app.get("/api/health")
def health():
    return {"ok": True, "llm_provider": settings.llm_provider, "chat_model": settings.chat_model,
            "llm_configured": bool(settings.google_api_key if settings.llm_provider == "gemini" else settings.openai_api_key),
            "phoenix_url": settings.phoenix_public_url}


@app.exception_handler(LLMNotConfigured)
async def not_configured(_, e: LLMNotConfigured):
    return JSONResponse({"detail": str(e)}, status_code=503)


# ── Frontend (built React app), served from the same origin ──

DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
