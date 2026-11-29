from app.contracts.blood import BloodMarker
from app.contracts.common import AnswerDepth, IntentType
from app.contracts.context_ref import ContextRef
from app.contracts.health_context import HealthContext
from app.pipeline.query_planner import _apply_context_ref


def _ctx():
    return HealthContext(intent=IntentType.bio_ai_explanation, answer_depth=list(AnswerDepth)[0], turn_kind="bio_ai_risk")


def test_only_the_explicit_entry_point_makes_an_explanation():
    from app.contracts.query import QueryPlan

    base = QueryPlan(intent=IntentType.general_health_question, raw_message="What does my Type 2 diabetes risk mean?")
    ask = ContextRef(type="bio_ai_risk", source="supershyft", risk_code="type_2_diabetes", entry_point="risk_explainer")
    plan = _apply_context_ref(base, ask)
    assert plan.entry_point == "risk_explainer" and plan.needs_blood is True
    other = _apply_context_ref(base, ContextRef(type="bio_ai_risk", source="supershyft", risk_code="type_2_diabetes"))
    assert other.entry_point is None and other.needs_blood is False


def test_risk_explainer_prompt_is_added_only_for_the_explainer():
    from app.pipeline.prompt_modules import HOUSE_CORE, house_system

    on = house_system(_ctx(), "What does my Type 2 diabetes risk result mean?")
    off_ctx = HealthContext(intent=IntentType.bio_ai_explanation, answer_depth=list(AnswerDepth)[0])
    assert on == HOUSE_CORE.strip()
    assert on == house_system(off_ctx, "What can I do about my Type 2 diabetes risk?")


def test_everyday_names_come_first_and_unknown_risks_keep_the_report_name():
    from app.biomarkers.risk_overview import _display, _registry

    reg = _registry()
    assert _display(reg, "hypertension", "Hypertension") == {"name": "High Blood Pressure", "medical": "Hypertension"}
    assert _display(reg, "nafld", "NAFLD")["name"] == "Fatty Liver"
    assert _display(reg, "hypothyroidism", "x")["name"] == "Underactive Thyroid"
    assert _display(reg, "oxidative_stress", "Oxidative Stress")["explain"]
    assert _display(reg, "brand_new_risk", "Brand New Risk") == {"name": "Brand New Risk"}
    assert reg["_group_of"]["hypothyroidism"] == "thyroid_health"


def test_overview_questions_load_blood_results_and_habits_together():
    from app.contracts.query import QueryPlan

    base = QueryPlan(intent=IntentType.general_health_question, raw_message="What do my blood tests say about my heart health?")
    area = _apply_context_ref(base, ContextRef(type="bio_ai_report", source="supershyft", entry_point="health_area"))
    assert area.needs_blood and area.needs_bio_ai and area.needs_questionnaire and area.entry_point == "health_area"
    plain = _apply_context_ref(base, ContextRef(type="bio_ai_report", source="supershyft"))
    assert plain.needs_blood is False and plain.entry_point is None


def test_overview_context_sees_the_whole_panel_and_gets_the_area_prompt():
    from app.pipeline.prompt_builder import _relevant_markers
    from app.pipeline.prompt_modules import HOUSE_CORE, house_system

    marker = BloodMarker(id="1", key="ldl", name="LDL", value=120, unit="mg/dL", reference_low=0, reference_high=100)
    ctx = HealthContext(intent=IntentType.bio_ai_explanation, answer_depth=list(AnswerDepth)[0], turn_kind="health_area", markers=[marker])
    assert _relevant_markers(ctx) == [marker]
    assert house_system(ctx, "What do my blood tests say about my heart health?") == HOUSE_CORE.strip()
    assert "—" not in HOUSE_CORE and "–" not in HOUSE_CORE


def test_missing_item_note_is_a_sentence_not_a_reason_code():
    from app.pipeline.validator import _missing_sentence

    assert _missing_sentence("Cardiac Health", "no_reports") == "Cardiac Health is not in your reports."
    assert "no_reports" not in _missing_sentence("X", "weird_code")
