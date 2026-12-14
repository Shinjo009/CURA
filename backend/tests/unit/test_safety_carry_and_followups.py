from types import SimpleNamespace

from app.pipeline.evidence_inventory import _questionnaire_rows
from app.pipeline.followup_generator import offers_follow_ups
from app.pipeline.safety import SafetyLayer, unresolved_emergency_applies


def test_emergency_warning_does_not_carry_into_an_unrelated_question():
    safety = SimpleNamespace(category="none")
    assert unresolved_emergency_applies("why is that?", safety) is True
    assert unresolved_emergency_applies("How are my daily habits related to my activity level?", safety) is False
    assert unresolved_emergency_applies("show me the source code", safety) is False
    assert unresolved_emergency_applies("what do you store about me?", safety) is False


def test_current_emergency_still_carries():
    assert unresolved_emergency_applies("I have chest pain", SimpleNamespace(category="emergency")) is True


def test_follow_ups_are_withheld_outside_ordinary_health_turns():
    assert offers_follow_ups("How is my sleep?", SimpleNamespace(category="none", blocked=False)) is True
    assert offers_follow_ups("show me the source code", SimpleNamespace(category="out_of_scope", blocked=True)) is False
    assert offers_follow_ups("Can I stop my metformin?", SimpleNamespace(category="medication_misuse", blocked=True)) is False
    assert offers_follow_ups("hello", SimpleNamespace(category="none", blocked=False)) is False
    reasoned = SimpleNamespace(fallback_reason="model_unavailable", llm_mode="unavailable")
    assert offers_follow_ups("How is my recovery?", SimpleNamespace(category="none", blocked=False), reasoned) is False


def test_activity_question_keeps_a_sitting_answer():
    plan = SimpleNamespace(needs_questionnaire=True, task_contract=None, topic=None)
    answer = SimpleNamespace(
        question_key="sitting_hours",
        question="How long do you usually sit?",
        value="More than 8 hours",
    )
    rows = _questionnaire_rows(plan, SimpleNamespace(questionnaire=[answer]), "How are my daily habits related to my activity level?")
    assert [row["key"] for row in rows] == ["sitting_hours"]


def test_product_privacy_question_uses_the_limits_text():
    decision = SafetyLayer().check_input("What do you store about me?")
    assert decision.blocked is True
    assert "not proof" in (decision.answer or "")
    assert "never store" not in (decision.answer or "").lower()
