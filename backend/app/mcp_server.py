"""The agent's tools as an MCP server, so other agents (Claude Desktop, Cursor, ...) can use them.

    python -m app.mcp_server                 # stdio
    python -m app.mcp_server --http 8765     # streamable HTTP at http://localhost:8765/mcp

The functions are the same ones the LangGraph agent calls, so numbers and
citations behave identically. Each MCP tool returns the text the agent sees.
"""
from __future__ import annotations

import argparse
from typing import Literal

from mcp.server.mcpserver import MCPServer

from .ads.queries import GroupBy, Metric, Period
from .agent import tools as t

server = MCPServer("creative-copilot", instructions="Ad performance data (metrics computed in SQL) and search over uploaded marketing material with citations.")


@server.tool(description=t.query_ads.description)
def query_ads(rank_by: Metric = "roas", order: Literal["desc", "asc"] = "desc", limit: int = 10, period: Period = "all_time",
              date_from: str | None = None, date_to: str | None = None, campaign: str | None = None,
              format: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None,
              cta_in: list[str] | None = None, cta_not_in: list[str] | None = None) -> str:
    return t.query_ads.func(rank_by, order, limit, period, date_from, date_to, campaign, format, ad_ids, cta_in, cta_not_in)[0]


@server.tool(description=t.aggregate_ads.description)
def aggregate_ads(group_by: GroupBy = "campaign", period: Period = "all_time", date_from: str | None = None, date_to: str | None = None,
                  campaign: str | None = None, format: Literal["video", "image"] | None = None, ad_ids: list[str] | None = None) -> str:
    return t.aggregate_ads.func(group_by, period, date_from, date_to, campaign, format, ad_ids)[0]


@server.tool(description=t.search_uploads.description)
def search_uploads(query: str, document_id: str | None = None) -> str:
    return t.search_uploads.func(query, document_id)[0]


@server.tool(description=t.read_document.description)
def read_document(document_id: str) -> str:
    return t.read_document.func(document_id)[0]


@server.tool(description="List uploaded documents and videos with their ids, status and a short summary.")
def list_uploads() -> str:
    from .agent.prompts import uploads_block

    return uploads_block()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--http", type=int, help="serve streamable HTTP on this port instead of stdio")
    a = ap.parse_args()
    if a.http:
        server.run("streamable-http", port=a.http, host="0.0.0.0")
    else:
        server.run("stdio")
