"""The Nutrition card's answer is short enough to scan, and the length guide never outranks safety."""

from app.pipeline.prompt_builder import _nutrition_opening

CARD = "Based on my health results and eating habits, how can I eat better?"


def test_the_card_question_gets_a_length_guide():
    note = _nutrition_opening(CARD)
    assert "120 to 150 words" in note
    assert "never shorten or drop a warning" in note
    assert "diet and allergies" in note


def test_other_questions_are_not_shortened():
    for message in ("What can I eat to lower my LDL?", "Explain my complete blood report", "I have chest pain", ""):
        assert _nutrition_opening(message) == ""
