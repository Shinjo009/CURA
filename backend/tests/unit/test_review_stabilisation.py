"""History payload, feedback targeting, and age terminology."""

from app.pipeline.age_terms import age_prompt_note, asks_metabolic_age
from app.pipeline.home_welcome import natural_topic
from app.pipeline.report_explainer import explain_metabolic_age


def test_bio_age_and_metabolic_age_are_the_same_metric():
    assert asks_metabolic_age("What does my Bio-Age mean?")
    assert asks_metabolic_age("What does my metabolic age mean?")
    assert asks_metabolic_age("What is my biological age?")
    note = age_prompt_note("What does my Bio-Age mean?")
    assert "same metric" in note
    assert "chronological age" in note.lower()
    assert "different measurement" in note
    assert "Do not say that Bio-Age is a different measurement" in note


def test_bio_age_lookup_states_the_difference_without_a_formula():
    text = explain_metabolic_age(32, actual_age=28, actual_age_estimated=True)
    assert "Your Bio-Age is 32" in text
    assert "same Bio-AI estimate" in text
    assert "chronological age for this comparison is 28" in text
    assert "4 years higher" in text
    assert "formula" in text
    assert "date of birth" in text.lower()


def test_health_rank_is_not_invented():
    note = age_prompt_note("What is my Health Rank?")
    assert "not a field" in note


def test_natural_topic_rejects_classification_imperatives():
    assert natural_topic("Give your immune health some attention") is None
    assert natural_topic("My Heart Health") == "your heart health"
