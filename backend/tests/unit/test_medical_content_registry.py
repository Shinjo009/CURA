from app.biomarkers import medical_registry as library
from app.biomarkers.education_notes import note_for


def test_a_row_without_review_status_is_still_usable():
    assert library.eligible({"display_name": "ALT", "short_description": "An enzyme."})
    assert not library.eligible({"review_status": "rejected"})
    assert not library.eligible(None)


def test_library_loads_once_and_keeps_review_status():
    assert library.CONTENT_VERSION == "2.3"
    assert len(library.relationships()) == 219
    assert len(library.bio_ai_content()) == 12
    rows = library._load("content/biomarker_content.json")
    assert len(rows) == 119
    assert all(row["review_status"] == "pending_clinical_review" for row in rows)


def test_identity_comes_from_the_inventory_not_from_names():
    identities = library._identity_by_content_key()
    assert identities.get("WB-070") == "average_blood_glucose"


def test_confirmed_marker_attaches_without_an_approval_flag():
    note = note_for("cholesterol_total", "within_range")
    assert note is not None and note.what_it_is
    assert note_for("not_a_real_marker", "within_range") is None
    assert library.chat_passages("What is cholesterol?", ["cholesterol_total"])
    fatty = " ".join(library.chat_passages("What does my fatty liver score mean?", ["nafld"], {"nafld": "Healthy"}))
    assert "lower-risk group for fatty liver" in fatty
    assert "score of 60" in fatty


def test_bio_ai_envelope_and_band_mapping():
    rows = library.bio_ai_content()
    assert set(rows) >= {"cardiac_health", "metabolic_age"}
    assert "60 does not mean" in rows["cardiac_health"]["shared_bio_ai_info"]
    assert library.content_risk_band("Very High Risk") == "very_high_risk"
    assert library.content_risk_band("High Risk") == "high_risk"
    assert library.content_risk_band("Increased Risk") == "increased_risk"
    assert library.content_risk_band("Healthy") == "healthy"
    assert library.content_risk_band("not a band") is None
    assert library.metabolic_age_comparison_key("higher") == "above_actual_age"
    assert library.metabolic_age_comparison_key("equal") == "equal_to_actual_age"
    assert library.metabolic_age_comparison_key("lower") == "below_actual_age"
    assert library.metabolic_age_comparison_key(None) is None
    from app.biomarkers.education_notes import risk_explanation

    text = risk_explanation("cardiac_health", "High Risk")
    assert "What is heart health?" in text
    assert "high-risk group" in text
    unknown = risk_explanation("cardiac_health", "unclassified")
    assert "not one of the explained risk bands" in unknown
    missing = risk_explanation("metabolic_age", None)
    assert "metabolic age" in missing.lower()
    assert "risk bands" not in missing
    from app.biomarkers.education_notes import risk_note

    note = risk_note("nafld", "Healthy")
    view = note.bio_ai_expanded
    assert view.definition_question == "What is Fatty Liver?"
    assert view.risk_band_text
    assert view.influencing_factors
    assert view.shared_note
    assert note.why_it_matters == ""
    unknown = risk_note("nafld", "unclassified").bio_ai_expanded
    assert not unknown.risk_band_text
    assert "not one of the explained risk bands" in unknown.risk_band_limitation
    age = risk_note("metabolic_age", "Healthy", metabolic_direction="higher").bio_ai_expanded
    assert age.risk_heading == "What does my metabolic age mean?"
    assert age.risk_band_text
    assert age.shared_note == ""
    blank = risk_note("metabolic_age", None, metabolic_direction=None).bio_ai_expanded
    assert blank.risk_band_text == ""
    assert blank.short_description
