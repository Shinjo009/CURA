"""Internal labels must never reach the member, and removing them must not damage the answer."""

import pytest

from app.contracts.health_context import HealthContext
from app.contracts.query import AnswerDepth, IntentType, QueryPlan
from app.pipeline.clinical_postcheck import review_clinical_output


def review(answer: str) -> tuple[str, list[str]]:
    plan = QueryPlan(intent=IntentType.latest_result, raw_message="Which results are out of range?")
    context = HealthContext(intent=IntentType.latest_result, answer_depth=AnswerDepth.simple)
    return review_clinical_output(answer, plan=plan, context=context)


def test_identifier_is_removed_and_list_stays_on_separate_lines():
    answer = (
        "Focus on low iron first.\n\n"
        "- Hemoglobin: **10.5 g/dL** (blood), below reference.\n"
        "- Iron Serum: **19.6 ug/dL** [blood: 10 Dec], below reference."
    )
    out, flags = review(answer)
    assert out == (
        "Focus on low iron first.\n\n"
        "- Hemoglobin: **10.5 g/dL**, below reference.\n"
        "- Iron Serum: **19.6 ug/dL**, below reference."
    )
    assert "internal_identifier_exposed" in flags


def test_identifier_inside_brackets_leaves_no_empty_brackets():
    out, _ = review("Your iron is low (blood-12). Please see a doctor.")
    assert out == "Your iron is low. Please see a doctor."


def test_missing_value_marker_becomes_plain_words():
    out, _ = review("Ferritin: NOT_PRESENT.")
    assert out == "Ferritin: not available."


@pytest.mark.parametrize("label", ['\n\nfollow_up_questions\n- "What next?"', ' follow_up_questions - "What next?"\n- "Why?"'])
def test_response_field_after_the_answer_is_dropped(label):
    out, flags = review("Please see a doctor about your iron." + label)
    assert out == "Please see a doctor about your iron."
    assert "response_field_exposed" in flags


def test_ordinary_answer_is_unchanged():
    answer = "Your blood carries oxygen (and iron helps).\n\n1. Eat dal.\n2. Add lemon."
    assert review(answer) == (answer, [])


def test_text_after_a_mention_inside_a_sentence_is_kept():
    answer = "I put follow_up_questions below. Please call 112 if you have chest pain."
    out, flags = review(answer)
    assert "call 112" in out
    assert "response_field_exposed" not in flags
