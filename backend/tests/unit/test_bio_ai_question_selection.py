"""Question-aware Bio-AI knowledge and personal evidence selection."""

from types import SimpleNamespace

from app.biomarkers.medical_registry import bio_ai_content, chat_passages
from app.pipeline.evidence_inventory import _select_measurements


def _marker(key):
    return SimpleNamespace(key=key, name=key, value=1, flag="high")


def test_explanation_uses_one_band_and_skips_everyday_steps():
    lines = chat_passages(
        "What does my high blood pressure score mean?",
        ["hypertension"],
        {"hypertension": "moderate"},
    )
    joined = " ".join(lines).lower()
    assert "premise check" not in joined
    assert "everyday steps" not in joined
    assert "150 minutes" not in joined
    assert "reported risk band" in joined
    assert "very high risk" not in joined
    assert "what happens in the body" in joined


def test_factor_question_includes_attribution_limit():
    lines = chat_passages(
        "Why is my high blood pressure risk high?",
        ["hypertension"],
        {"hypertension": "high"},
    )
    joined = " ".join(lines).lower()
    assert "not a confirmed input" in joined or "not a score breakdown" in joined
    assert "everyday steps" not in joined


def test_improvement_question_includes_everyday_steps():
    lines = chat_passages(
        "How can I improve my high blood pressure risk?",
        ["hypertension"],
        {"hypertension": "high"},
    )
    assert any("everyday steps" in line.lower() or "keeping it healthy" in line.lower() for line in lines)


def test_high_cholesterol_name_is_not_a_claimed_result():
    lines = chat_passages(
        "What does high cholesterol mean?",
        ["dyslipidemia"],
        {"dyslipidemia": "Healthy"},
    )
    assert not any("premise check" in line.lower() for line in lines)


def test_metabolic_age_uses_calculated_direction():
    lines = chat_passages(
        "What does my metabolic age say about my health?",
        ["metabolic_age"],
        {"metabolic_age": "lower"},
    )
    joined = " ".join(lines).lower()
    assert "age comparison" in joined
    assert "60% chance" not in joined
    assert "very high" not in joined


def test_hypertension_follow_up_does_not_take_unrelated_labs():
    markers = [_marker(key) for key in ("ldl", "triglycerides", "fasting_blood_glucose", "vitamin_d", "vitamin_b12", "creatinine")]
    chosen = _select_measurements(
        "PERSONAL_RISK_EXPLANATION",
        "Why is my high blood pressure risk high?",
        markers,
    )
    keys = {item.key for item in chosen}
    assert "ldl" not in keys
    assert "vitamin_d" not in keys
    assert "creatinine" in keys or keys <= set(bio_ai_content()["hypertension"]["relevant_biomarkers"])


def test_meaning_question_does_not_attach_the_panel():
    markers = [_marker("ldl"), _marker("creatinine")]
    chosen = _select_measurements(
        "PERSONAL_RISK_EXPLANATION",
        "What does my high blood pressure score mean?",
        markers,
    )
    assert chosen == []


def test_broad_review_keeps_measurements():
    markers = [_marker(key) for key in ("ldl", "vitamin_d", "creatinine")]
    chosen = _select_measurements(
        "PERSONAL_RISK_EXPLANATION",
        "Summarise my report",
        markers,
        broad=True,
    )
    assert len(chosen) == 3
