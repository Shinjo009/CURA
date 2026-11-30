"""The inactive graph generates through the same reasoner as native chat."""

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.llm.models import LLMStructuredOutput
from app.llm.openai_compatible import OpenAICompatibleLLMClient
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.context_builder import ContextBuilder
from app.pipeline.reasoning import ReasoningService
from app.pipeline.turn_context import build_turn_context, prepare_retrieval_plan
from app.pipeline.turn_plan import build_turn_plan
from app.providers.registry import build_registry


def _native(user: str, message: str):
    prepared = build_turn_plan(message)
    plan, _ = prepare_retrieval_plan(prepared.plan, message)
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
    return ReasoningService().run(
        message=message,
        plan=built.plan,
        context=built.context,
        general_only=built.general_answer,
    )


def test_deterministic_answers_match(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    cases = [
        ("demo-user-001", "What is diabetes?"),
        ("eval-user-iron", "What is my iron?"),
        ("eval-user-metabolic", "What is my HbA1c?"),
    ]
    for user, message in cases:
        native = _native(user, message)
        graph = invoke_chat_graph(
            message,
            principal=AuthenticatedPrincipal(subject_id=user),
            builder=ContextBuilder(build_registry()),
        )
        assert graph["persisted"] is False
        assert graph["graph_status"] == "generated"
        assert graph["llm_called"] is native.llm_called
        assert graph["llm_mode"] == native.llm_mode
        assert graph["answer"] == native.answer


def test_recorded_model_request_matches(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", True)
    seen: list[list] = []

    def fake(self, messages):
        seen.append(messages)
        return LLMStructuredOutput(answer="Recorded answer.")

    monkeypatch.setattr(OpenAICompatibleLLMClient, "complete_structured", fake)
    message = "What is diabetes?"
    native = _native("demo-user-001", message)
    graph = invoke_chat_graph(
        message,
        principal=AuthenticatedPrincipal(subject_id="demo-user-001"),
        builder=ContextBuilder(build_registry()),
    )
    assert native.llm_called is True
    assert graph["llm_called"] is True
    assert graph["answer"] == native.answer == "Recorded answer."
    assert len(seen) == 2
    assert seen[0] == seen[1]
