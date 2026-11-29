"""Rich mode keeps the safety-checked answer, and follow-ups stay on topic."""

from app.contracts.common import AnswerDepth, IntentType, KnowledgeScope
from app.contracts.health_context import HealthContext
from app.contracts.query import QueryPlan
from app.llm.models import LLMStructuredOutput
from app.pipeline.composer import ResponseComposer
from app.pipeline.followup_generator import on_topic
from app.pipeline.prompt_modules import HOUSE_CORE
from app.pipeline.query_planner import build_query_plan
from app.pipeline.service import _topic_follow_ups
from app.contracts.followup import FollowUpSuggestion


def _ctx() -> HealthContext:
    return HealthContext(
        intent=IntentType.latest_result,
        answer_depth=AnswerDepth.simple,
        knowledge_scope=KnowledgeScope.personal,
    )


def test_rich_compose_keeps_every_paragraph():
    approved = "Your CRP is mildly above the report range.\n\nThis can happen with inflammation. It is not a diagnosis."
    text, _, presentation = ResponseComposer().compose(
        approved,
        plan=QueryPlan(intent=IntentType.latest_result, raw_message="What does my CRP mean?", needs_blood=True, topic="crp"),
        context=_ctx(),
        llm_result=LLMStructuredOutput(answer="UNSAFE original that must not be shown."),
    )
    assert text == approved
    assert presentation.summary == approved
    assert presentation.overall_summary is None
    assert "UNSAFE" not in text


def test_crp_follow_ups_drop_hba1c_from_either_source():
    message = "What is CRP?"
    answer = "CRP is a protein that can rise with inflammation."
    mixed = [
        "Can a recent infection temporarily raise my CRP?",
        "Which fruits are suitable for my HbA1c?",
        "Can a recent infection temporarily raise my CRP?",
    ]
    assert on_topic(mixed, message, answer) == ["Can a recent infection temporarily raise my CRP?"]
    kept = _topic_follow_ups(
        [FollowUpSuggestion(text=item, category="suggested") for item in mixed],
        message,
        answer,
    )
    assert [item.text for item in kept] == ["Can a recent infection temporarily raise my CRP?"]


def test_personal_prompt_follow_up_rules_agree():
    assert "Generate up to four" in HOUSE_CORE
    assert "The whole answer is bullets" not in HOUSE_CORE


def test_internal_codes_are_removed_from_prose():
    from app.pipeline.presentation import sanitize_internal_ids

    text = "Oxidative stress is a higher group (bioai.oxidative_stress) on this report."
    assert "bioai." not in sanitize_internal_ids(text)
    assert "Oxidative stress" in sanitize_internal_ids(text)


def test_bracketed_evidence_ids_leave_the_values():
    from app.pipeline.presentation import sanitize_internal_ids

    text = (
        "Your HbA1c is 5.1% on 21 Aug 2026 [blood:hba1c:21 Aug 2026:5.1] "
        "and the diabetes assessment is [bio_ai:type_2_diabetes]. "
        "Activity is recorded [questionnaire:physical_activity_frequency] [curated_knowledge]."
    )
    cleaned = sanitize_internal_ids(text)
    assert "5.1%" in cleaned
    assert "21 Aug 2026" in cleaned
    assert "[blood:" not in cleaned
    assert "[bio_ai:" not in cleaned
    assert "questionnaire:" not in cleaned
    assert "curated_knowledge" not in cleaned


def test_split_evidence_ids_are_removed_when_stream_chunks_are_joined():
    from app.api.routes.chat import _StreamText

    chunks = ["Your HbA1c is 5.1% ", "[bio_ai:type_2", "_diabetes] today."]
    stream = _StreamText()
    joined = "".join(stream.push(chunk) for chunk in chunks) + stream.push("")
    assert "5.1%" in joined
    assert "bio_ai" not in joined
    assert "[" not in joined


def test_broad_health_follow_ups_may_name_findings_from_the_answer():
    from app.pipeline.followup_generator import on_topic

    message = "What am I already doing right for my health?"
    answer = "Your HbA1c is 5.5% and your LDL is high."
    kept = on_topic(
        ["What foods can support my Vitamin D?", "What simple habits could help my LDL?"],
        message,
        answer,
    )
    assert any("LDL" in item or "ldl" in item.lower() for item in kept)


def test_healthy_habit_question_loads_lifestyle():
    from app.pipeline.query_planner import build_query_plan

    plan = build_query_plan("What am I already doing right for my health?")
    assert plan.needs_lifestyle is True


def test_risk_versus_labs_retrieves_both_sources():
    from app.pipeline.query_planner import build_query_plan

    plan = build_query_plan("How can my Fatty Liver risk be healthy if my blood results are outside range?")
    assert plan.needs_blood is True
    assert plan.needs_bio_ai is True


def test_general_question_gets_topic_follow_ups():
    from app.pipeline.followup_generator import general_continuations, on_topic

    chips = general_continuations("What is insulin resistance?")
    assert chips
    assert len(chips) <= 4
    kept = on_topic(chips, "What is insulin resistance?", "Insulin resistance means cells respond less to insulin.")
    assert kept


def test_general_question_does_not_require_personal_data():
    plan = build_query_plan("What is CRP?")
    assert plan.needs_personal_data is False
