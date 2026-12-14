"""Unrecognised personal questions stay on their topic. They are not a whole-report summary."""

from app.contracts.blood import BloodMarker
from app.contracts.common import AnswerDepth, IntentType, KnowledgeScope, MarkerFlag
from app.contracts.context_ref import ContextRef
from app.contracts.health_context import HealthContext
from app.contracts.query import QueryPlan
from app.core.config import settings
from app.pipeline.intent import classify_intent
from app.pipeline.query_planner import build_query_plan
from app.pipeline.reasoning import ReasoningService
from app.pipeline.renderer import DeterministicRenderer


def test_lifestyle_and_recovery_are_not_whole_report_intents():
    for message in (
        "How are my daily habits related to my activity level?",
        "How is my recovery?",
        "Does my sleep line up with how active I am?",
    ):
        intent, topic, _, _ = classify_intent(message)
        assert intent != IntentType.broad_health_summary
        assert topic is None
        plan = build_query_plan(message)
        assert plan.intent != IntentType.broad_health_summary
        assert plan.needs_blood is False
        assert plan.needs_bio_ai is False
        assert plan.needs_questionnaire is True


def test_explicit_report_requests_stay_broad():
    intent, _, _, _ = classify_intent("Summarize my overall health")
    assert intent == IntentType.health_scenario
    plan = build_query_plan("Explain my latest blood report")
    assert plan.intent == IntentType.report_explanation
    assert plan.needs_blood is True


def test_category_context_does_not_replace_a_lifestyle_question():
    ref = ContextRef(
        type="bio_ai_report",
        source="supershyft",
        entry_point="health_area",
        category_id="immunity_inflammation",
    )
    plan = build_query_plan("How is my recovery?", context_ref=ref)
    assert plan.intent != IntentType.bio_ai_explanation
    assert plan.category_id == "immunity_inflammation"
    assert plan.needs_blood is False
    assert plan.needs_bio_ai is False


def _marker() -> BloodMarker:
    return BloodMarker(id="1", key="ldl", name="LDL", value=160, unit="mg/dL", flag=MarkerFlag.high)


def test_renderer_does_not_dump_the_report_for_a_habit_question():
    context = HealthContext(
        intent=IntentType.follow_up,
        answer_depth=AnswerDepth.focused,
        markers=[_marker()],
    )
    text = DeterministicRenderer().render(
        "How are my daily habits related to my activity level?",
        context,
    )
    assert "##" not in text
    assert "Bio-AI" not in text


def test_model_off_does_not_substitute_the_whole_report(monkeypatch):
    monkeypatch.setattr(settings, "enable_llm", False)
    context = HealthContext(
        intent=IntentType.follow_up,
        answer_depth=AnswerDepth.focused,
        knowledge_scope=KnowledgeScope.personal,
        markers=[],
    )
    plan = QueryPlan(
        intent=IntentType.follow_up,
        knowledge_scope=KnowledgeScope.personal,
        raw_message="How is my recovery?",
        needs_questionnaire=True,
        needs_lifestyle=True,
    )
    result = ReasoningService().run(message="How is my recovery?", plan=plan, context=context)
    assert "##" not in result.answer
    assert "LDL" not in result.answer
    assert result.llm_called is False
    assert result.fallback_reason in {"llm_disabled", "missing_data"}
