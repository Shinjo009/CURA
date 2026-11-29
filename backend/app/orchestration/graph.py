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


def _plan_view(prepared) -> dict:
    plan = prepared.plan
    tier = getattr(plan, "answer_model_tier", None)
    return {
        "intent": plan.intent.value,
        "needs_personal_data": bool(plan.needs_personal_data),
        "needs_blood": bool(plan.needs_blood),
        "needs_bio_ai": bool(plan.needs_bio_ai),
        "needs_questionnaire": bool(plan.needs_questionnaire),
        "needs_lifestyle": bool(plan.needs_lifestyle),
        "needs_profile": bool(plan.needs_profile),
        "needs_general": bool(plan.needs_general),
        "needs_user_uploaded": bool(plan.needs_user_uploaded),
        "time_scope": plan.time_scope,
        "requested_metrics": list(plan.requested_metrics or []),
        "topic": plan.topic,
        "answer_model_tier": getattr(tier, "value", None),
        "clarification": plan.intent.value == "ambiguous_clarification" or bool(prepared.semantic.clarification_needed),
        "turn_type": prepared.conv_state.turn_type.value,
        "graph_status": "planned",
        "persisted": False,
    }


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


def route_and_plan(state: ConversationState) -> dict:
    """Same planner as native chat. Stops before retrieval, generation, and persistence."""
    from app.pipeline.turn_plan import build_turn_plan

    prepared = build_turn_plan(state.get("message") or "")
    return {
        **_plan_view(prepared),
        "node_visits": [*(state.get("node_visits") or []), "route_and_plan"],
    }


def _after_safety(state: ConversationState) -> str:
    return "blocked" if state.get("safety_blocked") else "route_and_plan"


def build_chat_graph():
    graph = StateGraph(ConversationState)
    graph.add_node("local_safety", local_safety)
    graph.add_node("blocked", blocked)
    graph.add_node("route_and_plan", route_and_plan)
    graph.set_entry_point("local_safety")
    graph.add_conditional_edges("local_safety", _after_safety, {"blocked": "blocked", "route_and_plan": "route_and_plan"})
    graph.add_edge("blocked", END)
    graph.add_edge("route_and_plan", END)
    return graph.compile(checkpointer=None, store=None)


def invoke_chat_graph(message: str) -> ConversationState:
    if GRAPH_ACTIVE:
        raise RuntimeError("The chat graph is not approved for production yet.")
    _silence_tracing()
    return build_chat_graph().invoke(
        {"message": message, "safety_blocked": False, "persisted": False, "graph_status": "", "node_visits": []},
        config={"callbacks": [], "recursion_limit": 8},
    )
