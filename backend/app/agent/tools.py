"""The agent's tools. The model chooses which to call; each returns text for the
model plus a structured artifact the app uses for citations and checks.

Stored data:     query_ads, aggregate_ads   (numbers computed in SQL)
Uploaded files:  search_uploads, read_document   (chunks tagged [#c<id>] for citation)
"""
from __future__ import annotations

from typing import Literal

from langchain_core.tools import tool

from ..ads import queries
from ..db import q
from ..ads.queries import GroupBy, Metric, Period
from ..retrieval import search as rsearch

AD_COLS = ["ad_id", "ad_name", "campaign", "format", "duration_s", "launched_on", "hook", "hook_words", "cta", "spend", "revenue",
           "impressions", "clicks", "purchases", "roas", "ctr", "cost_per_purchase", "cpc", "conversion_rate"]


def _table(rows: list[dict], cols: list[str]) -> str:
    lines = [" | ".join(cols)]
    for r in rows:
        lines.append(" | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols))
    return "\n".join(lines)


@tool(response_format="content_and_artifact")
def query_ads(rank_by: Metric = "roas", order: Literal["desc", "asc"] = "desc", limit: int = 10, period: Period = "all_time",
              date_from: str | None = None, date_to: str | None = None, campaign: str | None = None,
              format: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None,
              cta_in: list[str] | None = None, cta_not_in: list[str] | None = None):
    """Look up individual ads from the ad performance table, ranked by a metric, with every metric computed from the data.

    Use for questions like "top 5 ads by ROAS last month", "which ads have the highest CTR", or to get metrics for
    specific ads from an earlier answer (pass their ids in ad_ids, e.g. to rank "those five" by cost_per_purchase).

    Args:
        rank_by: metric to sort by. roas = revenue/spend, ctr = clicks/impressions, cost_per_purchase = spend/purchases,
            cpc = spend/clicks, conversion_rate = purchases/clicks, aov = revenue/purchases.
        order: "desc" for highest first (best ROAS/CTR), "asc" for lowest first (e.g. lowest cost per purchase).
        limit: number of ads to return (1-50).
        period: launch-date window, resolved by the server. "last_month" = the previous calendar month.
            Use "custom" with date_from/date_to (YYYY-MM-DD) for other ranges.
        campaign: filter by campaign name (partial match), e.g. "Winter Walks".
        format: "video" or "image".
        ad_ids: restrict to these ad ids, e.g. ["AD-0012", "AD-0030"].
        cta_in: only ads whose CTA is one of these (exact, case-insensitive), e.g. ["Shop now"].
        cta_not_in: only ads whose CTA is NOT one of these. To find ads with a non-approved CTA, pass the approved CTAs
            here and a high limit; the database does the matching, so do not scan a list of ads yourself.
    """
    res = queries.top_ads(rank_by, order, limit, period, date_from, date_to, campaign, format, ad_ids, cta_in, cta_not_in)
    rows = [queries.fmt_row(r) | {"hook_words": len(r["hook"].split())} for r in res["rows"]]
    head = (f"Ads launched in {res['period']}"
            + (f", campaign ~ '{campaign}'" if campaign else "") + (f", format {format}" if format else "")
            + (f", ids {', '.join(ad_ids)}" if ad_ids else "")
            + (f", CTA in {cta_in}" if cta_in else "") + (f", CTA not in {cta_not_in}" if cta_not_in else "")
            + f". {res['matched']} ads matched; showing {len(rows)} ranked by {rank_by} ({res['order']}).")
    if cta_in or cta_not_in:  # make a mistyped CTA visible to the model instead of silently matching nothing
        known = {r["cta"].strip().lower(): r["cta"] for r in q("select distinct cta from ads")}
        unknown = [c for c in (cta_in or []) + (cta_not_in or []) if c.strip().lower() not in known]
        if unknown:
            head += f" Note: {unknown} match no CTA in the data. CTAs in the data: {sorted(known.values())}."
    if not rows:
        return head + " No ads match these filters.", {"kind": "ads", "rows": []}
    return head + "\n" + _table(rows, AD_COLS), {"kind": "ads", "rows": rows, "period": res["period"]}


@tool(response_format="content_and_artifact")
def aggregate_ads(group_by: GroupBy = "campaign", period: Period = "all_time", date_from: str | None = None, date_to: str | None = None,
                  campaign: str | None = None, format: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None):
    """Totals across ads, grouped (by campaign, format, CTA or launch month, or "none" for one overall total).

    Ratios are recomputed from the totals (total revenue / total spend), not averaged. Use for "total spend by campaign",
    "how did video compare with image", "overall ROAS last month".

    Args:
        group_by: "campaign", "format", "cta", "launch_month" or "none".
        period: launch-date window, as in query_ads.
        campaign, format, ad_ids, date_from, date_to: optional filters, as in query_ads.
    """
    res = queries.aggregate(group_by, period, date_from, date_to, campaign, format, ad_ids)
    rows = [queries.fmt_row(r) for r in res["rows"]]
    head = f"Totals for ads launched in {res['period']}, grouped by {group_by}."
    cols = ["group", "ads", "spend", "revenue", "impressions", "clicks", "purchases", "roas", "ctr", "cost_per_purchase", "cpc", "conversion_rate"]
    return head + "\n" + (_table(rows, cols) if rows else "No ads match."), {"kind": "aggregate", "rows": rows}


def _chunks_text(chunks: list[dict], with_similarity: bool = True) -> str:
    out = []
    for c in chunks:
        sim = f" (similarity {c['similarity']:.2f})" if with_similarity and c.get("similarity") is not None else ""
        out.append(f"[#c{c['id']}] {c['location']}{sim}\n{c['text']}")
    return "\n\n".join(out)


def _artifact(chunks: list[dict]) -> dict:
    keep = ("id", "document_id", "filename", "kind", "page", "section", "line_start", "line_end", "t_start", "t_end", "text", "location", "similarity")
    return {"kind": "chunks", "chunks": [{k: (str(c[k]) if k == "document_id" else c.get(k)) for k in keep} for c in chunks]}


@tool(response_format="content_and_artifact")
def search_uploads(query: str, document_id: str | None = None):
    """Search the user's uploaded material (brand guides, briefs, notes, video descriptions) for passages relevant to a query.

    Returns the best passages, each tagged like [#c123] with its location (file, page or lines or timestamps, section).
    Write the query as the topic you are looking for, e.g. "rules for ad hooks" or "discounts promotions pricing".
    A low similarity (below ~0.6) means the material probably does not cover the topic.

    Args:
        query: what to look for.
        document_id: optionally restrict to one uploaded document (ids are listed in the system prompt).
    """
    chunks = rsearch.search(query, [document_id] if document_id else None)
    if not chunks:
        return "No uploaded material matched.", {"kind": "chunks", "chunks": []}
    return _chunks_text(chunks), _artifact(chunks)


@tool(response_format="content_and_artifact")
def read_document(document_id: str):
    """Read a whole uploaded document in order, every passage tagged like [#c123].

    Use when the question is about the document as a whole ("what are the main rules in the brand guide",
    "summarise the brief", "summarise the video") or when you must check items against all of its rules.

    Args:
        document_id: the id of an uploaded document (listed in the system prompt).
    """
    res = rsearch.read_document(document_id)
    if not res["chunks"]:
        return "That document has no readable content or is not ready yet.", {"kind": "chunks", "chunks": []}
    note = f"\n\n(Truncated: showing {len(res['chunks'])} of {res['total_chunks']} passages; use search_uploads for the rest.)" if res["truncated"] else ""
    return _chunks_text(res["chunks"], with_similarity=False) + note, _artifact(res["chunks"])


TOOLS = [query_ads, aggregate_ads, search_uploads, read_document]
