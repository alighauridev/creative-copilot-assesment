import uuid

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph import build, recent
from app.config import settings
from app.db import q, q1
from app.ingestion import chunking, extract, pipeline
from app.retrieval import search

from .conftest import SAMPLES, ScriptedModel


def test_pdf_chunks_keep_page_and_section():
    blocks, pages = extract.extract_pdf(SAMPLES / "kadam-brand-guide.pdf")
    chunks = chunking.chunk(blocks)
    assert pages == 2
    hooks = [c for c in chunks if c["section"] == "3. Writing ad hooks"]
    assert hooks and all(c["page"] == 1 for c in hooks)
    assert any("Ten words or fewer" in c["text"] for c in hooks)
    assert "ﬁ" not in " ".join(c["text"] for c in chunks)  # ligatures normalised


def test_text_chunks_keep_line_numbers():
    chunks = chunking.chunk(extract.extract_text(SAMPLES / "winter-walks-brief.md"))
    budget = next(c for c in chunks if c["section"] == "Budget and targets")
    assert budget["line_start"] < budget["line_end"] and "3.0" in budget["text"]


def test_upload_rejects_unsupported_and_fake_pdfs():
    import pytest

    with pytest.raises(pipeline.UploadRejected):
        pipeline.create("notes.docx", b"PK..")
    with pytest.raises(pipeline.UploadRejected):
        pipeline.create("guide.pdf", b"not a pdf")


def _ingest_guide() -> str:
    """Run the real pipeline on the sample guide, with the summary LLM call stubbed."""
    data = (SAMPLES / "kadam-brand-guide.pdf").read_bytes()
    q("delete from documents where filename = 'kadam-brand-guide.pdf'")
    doc = pipeline.create("kadam-brand-guide.pdf", data)
    row = q1("select * from documents where id = %s", (doc["id"],))
    pipeline._summarise = lambda name, chunks: ("A brand guide.", {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    pipeline.process(row)
    return str(doc["id"])


def test_hybrid_search_finds_the_hook_rules_with_location():
    doc_id = _ingest_guide()
    res = search.search("rules for writing ad hooks", [doc_id])
    assert res and res[0]["section"] == "3. Writing ad hooks"
    assert res[0]["location"].startswith("kadam-brand-guide.pdf · p. 1")


def test_recent_history_cuts_at_a_user_turn():
    msgs = [HumanMessage("1"), AIMessage("a"), HumanMessage("2"), AIMessage("", tool_calls=[{"name": "x", "args": {}, "id": "t"}]),
            ToolMessage("r", tool_call_id="t"), AIMessage("b"), HumanMessage("3")]
    assert recent(msgs, 2)[0].content == "2"


async def test_agent_routes_to_tools_then_answers_and_state_survives_restart():
    """Turn 1 calls query_ads and answers. A new graph with a new checkpointer (a 'restart')
    still has the conversation, and the follow-up turn sees the earlier messages."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    model = ScriptedModel([
        AIMessage("", tool_calls=[{"name": "query_ads", "args": {"rank_by": "ctr", "limit": 5}, "id": "call1"}]),
        AIMessage("The top CTR ad is AD-0007 at 2.91%."),
        AIMessage("Of those five, AD-0021 had the lowest cost per purchase."),
    ])
    thread = {"configurable": {"thread_id": str(uuid.uuid4())}}

    async def new_pool():
        p = AsyncConnectionPool(settings.database_url, open=False, kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        await p.open()
        return p

    pool = await new_pool()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    out = await build(saver, model).ainvoke({"messages": [HumanMessage("Top 5 ads by CTR?")], "steps": 0, "turn_start": 0}, thread)
    assert [type(m).__name__ for m in out["messages"]] == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]
    assert "AD-0007" in out["messages"][2].content           # the tool really ran against the database
    assert out["checks"]["unverified_numbers"] == []           # 2.91% came from the tool
    assert out["checks"]["tool_calls"][0]["name"] == "query_ads"
    await pool.close()

    pool = await new_pool()                                    # "restart": new pool, saver and graph
    graph = build(AsyncPostgresSaver(pool), model)
    before = (await graph.aget_state(thread)).values["messages"]
    assert len(before) == 4
    out = await graph.ainvoke({"messages": [HumanMessage("Of those five, which had the lowest cost per purchase?")], "steps": 0,
                               "turn_start": len(before)}, thread)
    sent = model._seen[-1]
    assert any("Top 5 ads by CTR?" in str(m.content) for m in sent)   # history reached the model
    assert out["answer"].startswith("Of those five")
    await pool.close()
