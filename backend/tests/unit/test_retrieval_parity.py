"""Native and graph context builds share one implementation."""

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.context_builder import ContextBuilder
from app.pipeline.turn_context import build_turn_context, context_fingerprint, prepare_retrieval_plan
from app.pipeline.turn_plan import build_turn_plan
from app.providers.registry import build_registry


def _native(user: str, message: str) -> dict:
    prepared = build_turn_plan(message)
    plan, _enriched = prepare_retrieval_plan(prepared.plan, message)
    principal = AuthenticatedPrincipal(subject_id=user)
    built = build_turn_context(
        builder=ContextBuilder(build_registry()),
        principal=principal,
        plan=plan,
        message=message,
        semantic=prepared.semantic,
        tone=prepared.tone,
        carrying=prepared.carrying,
        related_codes=prepared.related_codes,
    )
    return {
        "personal": bool(plan.needs_personal_data),
        "facts": context_fingerprint(built.context),
        "unavailable": built.provider_unavailable_reason,
    }


def _graph(user: str, message: str) -> dict:
    principal = AuthenticatedPrincipal(subject_id=user)
    result = invoke_chat_graph(
        message,
        principal=principal,
        builder=ContextBuilder(build_registry()),
    )
    return result


def test_personal_and_general_context_match(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    cases = [
        ("demo-user-001", "What is diabetes?"),
        ("demo-user-001", "Why is my vitamin B12 low?"),
        ("eval-user-contrast", "Why is my fatty liver risk healthy if my ALT is high?"),
        ("eval-user-iron", "What can I eat to improve my iron?"),
        ("eval-user-metabolic", "What does my diabetes risk score mean?"),
        ("eval-user-contrast", "What am I already doing right for my health?"),
        ("eval-user-metabolic", "How has my HbA1c changed?"),
    ]
    for user, message in cases:
        native = _native(user, message)
        graph = _graph(user, message)
        assert graph["persisted"] is False
        assert graph["safety_blocked"] is False
        assert graph["context_facts"] == native["facts"]
        if not native["personal"]:
            assert graph["context_facts"]["markers"] == []


def test_blocked_request_does_not_retrieve(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    result = invoke_chat_graph(
        "I have severe chest pain and can't breathe",
        principal=AuthenticatedPrincipal(subject_id="demo-user-001"),
        builder=ContextBuilder(build_registry()),
    )
    assert result["safety_blocked"] is True
    assert result["graph_status"] == "blocked"
    assert "retrieve_context" not in result["node_visits"]
    assert "context_facts" not in result


def test_members_do_not_share_context(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    iron = _graph("eval-user-iron", "Why is my iron low?")
    metabolic = _graph("eval-user-metabolic", "Why is my iron low?")
    iron_values = [item["value"] for item in iron["context_facts"]["markers"]]
    metabolic_values = [item["value"] for item in metabolic["context_facts"]["markers"]]
    assert iron_values != metabolic_values
