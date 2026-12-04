"""A named biomarker is a lookup only when the stored value answers the whole question."""

from app.contracts.common import IntentType
from app.pipeline.evidence_planner import reconcile_query_plan
from app.pipeline.intent import classify_intent
from app.pipeline.query_planner import build_query_plan
from app.pipeline.semantic_plan import build_semantic_plan


def test_direct_lookups_stay_lookups():
    assert classify_intent("What is my Vitamin D?")[0] == IntentType.latest_result
    assert classify_intent("Show me my iron and B12")[0] == IntentType.latest_result
    plan = build_query_plan("Show me my iron and B12")
    assert plan.intent == IntentType.latest_result
    assert "iron" in plan.requested_metrics
    assert "vitamin_b12" in plan.requested_metrics
    assert plan.task_contract["goal"] == "lookup"


def test_compound_personal_question_is_not_a_single_marker_lookup():
    message = "Could my tiredness be explained by low B12 or iron, what tests should I get next?"
    intent, topic, _, _ = classify_intent(message)
    assert intent == IntentType.blood_marker_explanation
    assert topic == "vitamin_b12"
    plan = build_query_plan(message)
    assert plan.intent == IntentType.blood_marker_explanation
    assert "vitamin_b12" in plan.requested_metrics
    assert "iron" in plan.requested_metrics
    assert plan.task_contract["goal"] != "lookup"
    semantic = build_semantic_plan(message)
    reconciled, changes = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert "vitamin_b12" in reconciled.requested_metrics
    assert "iron" in reconciled.requested_metrics
    assert reconciled.task_contract["goal"] != "lookup"
    assert changes == [] or "lookup_to_explanation" not in changes


def test_router_lookup_is_replaced_when_the_semantic_goal_is_richer():
    message = "Why is my HbA1c high if I already eat carefully?"
    plan = build_query_plan("What is my HbA1c?")
    plan = plan.model_copy(update={"raw_message": message, "intent": IntentType.latest_result})
    semantic = build_semantic_plan(message)
    reconciled, changes = reconcile_query_plan(plan, semantic)
    assert "lookup_to_explanation" in changes
    assert reconciled.intent == IntentType.blood_marker_explanation
    assert reconciled.task_contract["goal"] != "lookup"
    assert "hba1c" in reconciled.requested_metrics


def test_general_education_stays_general():
    plan = build_query_plan("What is vitamin B12?")
    assert plan.intent == IntentType.general_health_question
    assert not plan.needs_personal_data


def test_bmi_questions_are_not_missing_blood_lookups():
    assert classify_intent("What is BMI? What shall be my ideal BMI?")[0] == IntentType.general_health_question
    plan = build_query_plan("My height is 185 cm and my age is 20 yrs. what should be my bmi and ideal weight??")
    assert plan.intent == IntentType.general_health_question
    assert not plan.needs_blood
