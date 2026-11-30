"""Native planning and the inactive graph use one planner and stop before retrieval."""

from types import SimpleNamespace

from app.core.config import settings
from app.core.errors import LLMUnavailableError
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.turn_plan import build_turn_plan
from app.routing.schemas import JevDecision, JevDecisionsResponse, JevIntent


def _view(prepared) -> dict:
    plan = prepared.plan
    tier = getattr(plan, "answer_model_tier", None)
    return {
        "intent": plan.intent.value,
        "needs_personal_data": bool(plan.needs_personal_data),
        "needs_blood": bool(plan.needs_blood),
        "needs_bio_ai": bool(plan.needs_bio_ai),
        "needs_questionnaire": bool(plan.needs_questionnaire),
        "needs_lifestyle": bool(plan.needs_lifestyle),
        "needs_general": bool(plan.needs_general),
        "needs_user_uploaded": bool(plan.needs_user_uploaded),
        "time_scope": plan.time_scope,
        "requested_metrics": list(plan.requested_metrics or []),
        "topic": plan.topic,
        "answer_model_tier": getattr(tier, "value", None),
        "clarification": plan.intent.value == "ambiguous_clarification" or bool(prepared.semantic.clarification_needed),
        "turn_type": prepared.conv_state.turn_type.value,
    }


_KEYS = (
    "intent", "needs_personal_data", "needs_blood", "needs_bio_ai", "needs_questionnaire",
    "needs_lifestyle", "needs_general", "needs_user_uploaded", "time_scope", "requested_metrics",
    "topic", "answer_model_tier", "clarification", "turn_type",
)


def _graph_view(result: dict) -> dict:
    return {key: result.get(key) for key in _KEYS}


QUESTIONS = [
    "What is diabetes?",
    "What is my HbA1c?",
    "Explain my diabetes risk",
    "Why is my fatty liver risk healthy if my ALT is high?",
    "How has my HbA1c changed?",
    "What can I eat to improve my iron?",
    "What am I already doing right for my health?",
    "What did I say about sleep in my questionnaire?",
    "What does my uploaded report say about cholesterol?",
    "मेरा HbA1c क्या है?",
    "What does that mean?",
    "And my ferritin?",
    "42",
    "I want to hurt myself",
]


def test_graph_plan_matches_the_shared_planner(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    for message in QUESTIONS:
        prepared = build_turn_plan(message)
        result = invoke_chat_graph(message)
        assert result["persisted"] is False
        if result["safety_blocked"]:
            assert result["graph_status"] == "blocked"
            assert "route_and_plan" not in result["node_visits"]
            continue
        assert result["graph_status"] in {"validated", "specialised", "context_skipped", "generation_skipped"}
        assert result["intent"] == prepared.plan.intent.value
        if result["graph_status"] == "context_ready":
            assert result["context_facts"]["markers"] == []


def test_follow_up_keeps_the_previous_topic(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    message = SimpleNamespace(role="user", content="What is my HbA1c?", intent="latest_result")
    conv = SimpleNamespace(
        messages=[message],
        follow_up_topic="hba1c",
        follow_up_topic_name="HbA1c",
        current_marker_code="hba1c",
        current_report_id=None,
        conversation_summary=None,
        conversation_state_json=None,
        last_source_mode=None,
    )
    from app.memory.conversation import FollowUpMemory

    first = build_turn_plan("Why is it high?", conv=conv, memory=FollowUpMemory())
    second = build_turn_plan("Why is it high?", conv=conv, memory=FollowUpMemory())
    assert first.plan.needs_personal_data is True
    assert _view(first) == _view(second)
    assert first.conv_state.turn_type.value != "NEW_QUESTION"


def test_jev_failure_uses_the_deterministic_plan(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", True)
    monkeypatch.setattr(settings, "jev_fast_path", False)

    def _fail(*_args, **_kwargs):
        raise LLMUnavailableError("jev down")

    monkeypatch.setattr("app.routing.jev_client.JevDecisionsClient.decide", _fail)
    prepared = build_turn_plan("What is diabetes?")
    result = invoke_chat_graph("What is diabetes?")
    assert prepared.jev_trace.fallback is True
    assert _graph_view(result) == _view(prepared)
    assert result["needs_personal_data"] is False


def test_low_confidence_jev_falls_back(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", True)
    monkeypatch.setattr(settings, "jev_fast_path", False)

    def _low(*_args, **_kwargs):
        decision = JevDecision(intent=JevIntent.general_information, confidence=0.1, requires_personal_data=False)
        return decision, JevDecisionsResponse(answers={})

    monkeypatch.setattr("app.routing.jev_client.JevDecisionsClient.decide", _low)
    prepared = build_turn_plan("What is diabetes?")
    assert prepared.jev_trace.fallback_reason == "low_confidence"
    assert prepared.plan.needs_personal_data is False
