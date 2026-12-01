"""Search over uploaded material: hybrid dense + keyword, merged with reciprocal rank fusion.

- Dense: pgvector cosine distance on bge-small embeddings (meaning, paraphrase).
- Keyword: Postgres full-text search (exact terms such as "logo", "CTA", "emoji").
- Fusion: RRF (k=60), which needs no score calibration between the two lists.

Each result carries its location (file, page / lines / timestamps, section) and
the dense similarity, which the agent sees so it can tell a weak match from a
real one.
"""
from __future__ import annotations

from ..db import q
from ..ingestion.embeddings import embed_query
from ..ingestion.video import mmss

RRF_K = 60
CANDIDATES = 30


def location(r: dict) -> str:
    parts = [r["filename"]]
    if r.get("page"):
        parts.append(f"p. {r['page']}")
    if r.get("line_start"):
        parts.append(f"lines {r['line_start']}-{r['line_end']}" if r.get("line_end") and r["line_end"] != r["line_start"] else f"line {r['line_start']}")
    if r.get("t_start") is not None:
        parts.append(f"{mmss(r['t_start'])}-{mmss(r['t_end'])}")
    if r.get("section"):
        parts.append(f"§ {r['section']}")
    return " · ".join(parts)


COLS = """c.id, c.document_id, d.filename, d.kind, c.ord, c.page, c.section, c.line_start, c.line_end,
          c.t_start::float as t_start, c.t_end::float as t_end, c.text"""


def search(query: str, document_ids: list[str] | None = None, k: int = 6) -> list[dict]:
    v = embed_query(query)
    flt = "and d.id = any(%(docs)s::uuid[])" if document_ids else ""
    p = {"v": v, "q": query, "docs": document_ids, "n": CANDIDATES}
    dense = q(f"""select {COLS}, 1 - (c.embedding <=> %(v)s) as similarity
                  from chunks c join documents d on d.id = c.document_id
                  where d.status = 'ready' {flt}
                  order by c.embedding <=> %(v)s limit %(n)s""", p)
    lex = q(f"""select {COLS}, ts_rank_cd(c.tsv, query) as lex_score
                from chunks c join documents d on d.id = c.document_id, websearch_to_tsquery('english', %(q)s) query
                where d.status = 'ready' and c.tsv @@ query {flt}
                order by lex_score desc limit %(n)s""", p)
    by: dict[int, dict] = {}
    for rank, r in enumerate(dense, 1):
        by[r["id"]] = {**r, "dense_rank": rank, "fused": 1 / (RRF_K + rank)}
    for rank, r in enumerate(lex, 1):
        x = by.setdefault(r["id"], {**r, "similarity": None})
        x["lex_rank"] = rank
        x["fused"] = x.get("fused", 0) + 1 / (RRF_K + rank)
    out = sorted(by.values(), key=lambda x: -x["fused"])[:k]
    for r in out:
        r["location"] = location(r)
        r.pop("embedding", None)
    return out


def read_document(document_id: str, max_chars: int = 24_000) -> dict:
    """The whole document in order, for questions about all of it ("the main rules")."""
    rows = q(f"""select {COLS} from chunks c join documents d on d.id = c.document_id
                 where d.id = %s and d.status = 'ready' order by c.ord""", (document_id,))
    out, used, truncated = [], 0, False
    for r in rows:
        if used + len(r["text"]) > max_chars:
            truncated = True
            break
        r["location"] = location(r)
        out.append(r)
        used += len(r["text"])
    return {"chunks": out, "truncated": truncated, "total_chunks": len(rows)}
