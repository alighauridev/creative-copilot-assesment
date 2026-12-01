r"""The LangGraph agent.

    START -> agent --(tool calls?)--> tools -> agent -> ... -> finalize -> END
                   \--(no tool calls)----------------------^

- agent:    the chat model with the four tools bound. It decides whether a
            question needs the ad data, the uploads, or both, and can call
            several tools in one step (they run in parallel).
- tools:    LangGraph's ToolNode. Tool errors go back to the model as text so
            it can correct its arguments instead of failing the turn.
- finalize: deterministic checks (citations, unverified numbers); no LLM call.

State is checkpointed in Postgres after every node (AsyncPostgresSaver), keyed
by thread_id = conversation id, so a conversation survives a server restart.
A step limit stops tool loops: after MAX_AGENT_STEPS tool rounds the model
must answer with what it has.
"""
from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from ..config import settings
from ..llm import invoke_resilient, text_of
from . import checks, prompts
from .tools import TOOLS


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: int            # tool rounds in the current turn
    turn_start: int       # index of this turn's HumanMessage
    answer: str           # rendered answer of the latest turn
    sources: list[dict]
    checks: dict


def recent(messages: list[AnyMessage], turns: int) -> list[AnyMessage]:
    """The last `turns` user turns, cut at a HumanMessage so tool calls and results stay paired."""
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    return messages[starts[-turns]:] if len(starts) > turns else messages


def make_agent_node(model=None):
    def agent(state: State) -> dict[str, Any]:
        steps = state.get("steps", 0)
        history = recent(state["messages"], settings.history_turns)
        sys = SystemMessage(prompts.system_prompt())
        final = steps >= settings.max_agent_steps
        msgs = [sys, *history, HumanMessage("Tool budget reached. Answer now with the information you already have.")] if final else [sys, *history]
        tools = None if final else TOOLS
        if model is not None:  # tests pass a scripted model
            msg = (model.bind_tools(tools) if tools else model).invoke(msgs)
        else:
            msg = invoke_resilient(msgs, tools=tools)
        return {"messages": [msg], "steps": steps + (1 if getattr(msg, "tool_calls", None) else 0)}
    return agent


def route(state: State) -> str:
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "finalize"


def finalize(state: State) -> dict[str, Any]:
    msgs = state["messages"]
    raw = text_of(msgs[-1]).strip() or "I couldn't produce an answer. Please rephrase the question."
    answer, sources, invalid = checks.render_citations(raw, checks.retrieved_chunks(msgs))
    start = state.get("turn_start", 0)
    turn_msgs = msgs[start:]
    tool_calls = [{"name": tc["name"], "args": tc["args"]} for m in turn_msgs if isinstance(m, AIMessage) for tc in m.tool_calls]
    unverified = checks.unverified_numbers(answer, msgs)
    return {"answer": answer, "sources": sources,
            "checks": {"invalid_citations_removed": invalid, "unverified_numbers": unverified, "tool_calls": tool_calls}}


def build(checkpointer=None, model=None):
    g = StateGraph(State)
    g.add_node("agent", make_agent_node(model))
    g.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
    g.add_node("finalize", finalize)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route, {"tools": "tools", "finalize": "finalize"})
    g.add_edge("tools", "agent")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
