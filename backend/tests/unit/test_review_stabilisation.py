"""History payload, feedback targeting, and age terminology."""

from app.pipeline.age_terms import age_prompt_note, asks_metabolic_age
from app.pipeline.home_welcome import natural_topic


def test_bio_age_is_the_product_label_for_metabolic_age():
    assert asks_metabolic_age("What does my Bio Age mean?")
    note = age_prompt_note("What does my Bio Age mean?")
    assert "Bio Age" in note
    assert "not biological age" in note
    assert "not documented" in note


def test_biological_age_is_not_replaced_by_metabolic_age():
    note = age_prompt_note("What is my biological age?")
    assert "not a stored measurement" in note
    assert asks_metabolic_age("What is my biological age?") is False


def test_health_rank_is_not_invented():
    note = age_prompt_note("What is my Health Rank?")
    assert "not a field" in note


def test_natural_topic_rejects_classification_imperatives():
    assert natural_topic("Give your immune health some attention") is None
    assert natural_topic("My Heart Health") == "your heart health"
