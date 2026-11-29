"""Inactive chat graph. Production routes still call ChatService.

The local safety node is the same gate the native path uses. Later nodes are explicit
and do not call ChatService. The graph is not compiled with a checkpointer and tracing
is turned off for every invocation.
"""

from __future__ import annotations

import os

from langgraph.graph import END, StateGraph

from app.orchestration.state import ConversationState
from app.pipeline.safety_gate import local_safety_decision

GRAPH_ACTIVE = False


def _silence_tracing() -> None:
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_CALLBACKS_BACKGROUND"] = "false"


def local_safety(state: ConversationState) -> dict:
    decision, future = local_safety_decision(state.get("message") or "")
    if future is not None:
        future.cancel()
    visits = [*(state.get("node_visits") or []), "local_safety"]
    return {
        "safety_blocked": bool(decision.blocked),
        "safety_category": getattr(decision, "category", None),
        "persisted": False,
        "node_visits": visits,
    }


def blocked(state: ConversationState) -> dict:
    return {"graph_status": "blocked", "persisted": False, "node_visits": [*(state.get("node_visits") or []), "blocked"]}


def not_migrated(state: ConversationState) -> dict:
    """Ordinary turns stop here until retrieval and generation have a verified owner."""
    return {
        "graph_status": "inactive",
        "persisted": False,
        "node_visits": [*(state.get("node_visits") or []), "not_migrated"],
    }


def _after_safety(state: ConversationState) -> str:
    return "blocked" if state.get("safety_blocked") else "not_migrated"


def build_chat_graph():
    graph = StateGraph(ConversationState)
    graph.add_node("local_safety", local_safety)
    graph.add_node("blocked", blocked)
    graph.add_node("not_migrated", not_migrated)
    graph.set_entry_point("local_safety")
    graph.add_conditional_edges("local_safety", _after_safety, {"blocked": "blocked", "not_migrated": "not_migrated"})
    graph.add_edge("blocked", END)
    graph.add_edge("not_migrated", END)
    return graph.compile(checkpointer=None, store=None)


def invoke_chat_graph(message: str) -> ConversationState:
    if GRAPH_ACTIVE:
        raise RuntimeError("The chat graph is not approved for production yet.")
    _silence_tracing()
    return build_chat_graph().invoke(
        {"message": message, "safety_blocked": False, "persisted": False, "graph_status": "", "node_visits": []},
        config={"callbacks": [], "recursion_limit": 8},
    )
