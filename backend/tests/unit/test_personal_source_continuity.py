"""A personal conversation keeps the record when the next question names another finding.

These checks use different biomarkers, assessments and wording from the evaluation examples.
They assert the source and the identity, not the answer text.
"""

from app.contracts.common import IntentType, KnowledgeScope
from app.contracts.conversation_state import ConversationState, TurnType
from app.pipeline.query_planner import build_query_plan


def _bio_state() -> ConversationState:
    return ConversationState(
        turn_type=TurnType.new_question,
        active_source="bio_ai",
        active_entities=["type_2_diabetes"],
        previous_intent="bio_ai_score",
        previous_user_question="What does my diabetes assessment say?",
        prior_personal=True,
    )


def _blood_state() -> ConversationState:
    return ConversationState(
        turn_type=TurnType.new_question,
        active_source="blood_report",
        active_entities=["hba1c"],
        previous_intent="latest_result",
        previous_user_question="What is my HbA1c?",
        prior_personal=True,
    )


def test_absent_marker_stays_a_personal_lookup():
    plan = build_query_plan("Can you pull the actual ferritin figure?", conversation_state=_blood_state())
    assert plan.intent == IntentType.latest_result
    assert plan.topic == "ferritin"
    assert plan.needs_blood
    assert plan.knowledge_scope == KnowledgeScope.personal


def test_reading_without_my_stays_on_the_blood_report():
    plan = build_query_plan("How's the creatinine reading then?", conversation_state=_blood_state())
    assert plan.intent == IntentType.latest_result
    assert plan.topic == "creatinine"
    assert plan.needs_blood
    assert not plan.needs_bio_ai


def test_named_assessment_keeps_the_bio_ai_source():
    plan = build_query_plan("Let's look at fatty liver instead.", conversation_state=_bio_state())
    assert plan.intent == IntentType.bio_ai_score
    assert plan.topic == "nafld"
    assert plan.needs_bio_ai
    assert plan.knowledge_scope == KnowledgeScope.personal


def test_explicit_measurement_still_leaves_the_assessment():
    plan = build_query_plan("What is my systolic blood pressure?", conversation_state=_bio_state())
    assert plan.intent == IntentType.latest_result
    assert plan.needs_blood
    assert not plan.needs_bio_ai


def test_plain_education_does_not_become_a_personal_lookup():
    plan = build_query_plan("What is heart health?", conversation_state=_bio_state())
    assert plan.intent == IntentType.general_health_question
    assert plan.knowledge_scope == KnowledgeScope.general


def test_first_turn_definition_stays_general():
    plan = build_query_plan("What is an LDL number?")
    assert plan.intent == IntentType.general_health_question
    assert not plan.needs_personal_data
