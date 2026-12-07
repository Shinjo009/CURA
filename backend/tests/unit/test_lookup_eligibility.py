"""A named biomarker is a lookup only when the stored value answers the whole question."""

from app.contracts.common import IntentType
from app.pipeline.evidence_planner import reconcile_query_plan
from app.pipeline.intent import classify_intent
from app.pipeline.query_planner import build_query_plan
from app.pipeline.semantic_plan import ReasoningGoal, build_semantic_plan
from app.pipeline.task_contract import stamp_answer_spec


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


def test_unrecognised_personal_marker_is_not_a_lookup_by_default():
    intent, topic, _, _ = classify_intent("I have a question about my HbA1c")
    assert intent != IntentType.latest_result
    assert topic == "hba1c"


def test_multi_marker_lookup_keeps_every_named_entity():
    plan = build_query_plan("Show me my iron and B12")
    assert plan.intent == IntentType.latest_result
    assert "iron" in plan.requested_metrics
    assert "vitamin_b12" in plan.requested_metrics


def test_personal_interpretation_is_not_a_lookup():
    message = "What does my LDL mean for my heart?"
    intent, _, _, _ = classify_intent(message)
    assert intent != IntentType.latest_result
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert reconciled.task_contract["goal"] != "lookup"


def test_symptom_with_multiple_findings_keeps_both_entities():
    message = "Could my tiredness be related to my TSH and vitamin D?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert "tsh" in reconciled.requested_metrics
    assert "vitamin_d" in reconciled.requested_metrics
    assert set(reconciled.task_contract.get("card_keys") or []) >= {"tsh", "vitamin_d"}
    assert reconciled.task_contract["goal"] != "lookup"


def test_possible_causes_of_an_abnormal_result_are_not_lookups():
    message = "What could be causing my high triglycerides?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert semantic.primary_goal == ReasoningGoal.causes
    assert reconciled.task_contract["goal"] != "lookup"
    assert "triglycerides" in reconciled.requested_metrics


def test_assessment_and_measurement_relationship_is_not_a_lookup():
    message = "How is my cardiac score related to my LDL?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert reconciled.task_contract["goal"] != "lookup"


def test_further_investigations_request_is_advice_not_lookup():
    message = "My ALT is high, what tests should I get next?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert reconciled.task_contract["goal"] == "advise"
    assert reconciled.task_contract["recommendations_requested"] is True
    assert "alt" in reconciled.requested_metrics


def test_lookup_plus_guidance_keeps_both_goals():
    message = "What is my vitamin D and what should I do about it?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent != IntentType.latest_result
    assert reconciled.task_contract["goal"] == "advise"
    assert "vitamin_d" in reconciled.requested_metrics
    assert ReasoningGoal.action in {semantic.primary_goal, *semantic.secondary_goals}


def test_informal_and_hinglish_personal_questions_are_not_forced_lookups():
    message = "Mera B12 aur iron low hai kya isliye thakan ho rahi hai?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert "vitamin_b12" in reconciled.requested_metrics
    assert "iron" in reconciled.requested_metrics
    assert reconciled.task_contract["goal"] != "lookup"


def test_general_education_that_names_a_marker_stays_general():
    plan = build_query_plan("What is ferritin and why do doctors check it?")
    assert plan.intent == IntentType.general_health_question
    assert not plan.needs_personal_data
    semantic = build_semantic_plan("What is ferritin and why do doctors check it?")
    reconciled, _ = reconcile_query_plan(plan, semantic)
    assert reconciled.intent == IntentType.general_health_question
    assert not reconciled.needs_personal_data


def test_reconciled_contract_controls_prompt_goal():
    message = "Could my tiredness be explained by low B12 or iron, what tests should I get next?"
    plan = build_query_plan(message)
    semantic = build_semantic_plan(message)
    reconciled, _ = reconcile_query_plan(plan, semantic)
    stamped = stamp_answer_spec(reconciled, message, semantic=semantic)
    assert stamped.task_contract["goal"] != "lookup"
    assert "vitamin_b12" in stamped.task_contract["requested_entities"]
    assert "iron" in stamped.task_contract["requested_entities"]
    assert stamped.task_contract["recommendations_requested"] is True


def test_bmi_questions_are_not_missing_blood_lookups():
    assert classify_intent("What is BMI? What shall be my ideal BMI?")[0] == IntentType.general_health_question
    plan = build_query_plan("My height is 185 cm and my age is 20 yrs. what should be my bmi and ideal weight??")
    assert plan.intent == IntentType.general_health_question
    assert not plan.needs_blood
