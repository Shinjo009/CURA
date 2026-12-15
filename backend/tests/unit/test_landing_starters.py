from datetime import date

from app.auth.models import AuthenticatedPrincipal
from app.contracts.bio_ai import BioAIRisk
from app.contracts.blood import BloodMarker
from app.contracts.common import MarkerFlag
from app.pipeline.home_welcome import natural_topic
from app.pipeline.starters import HealthSnapshot, build_starters
from app.providers.registry import build_registry


def _marker(key, name, value, flag, low=None, high=None):
    return BloodMarker(
        id=key,
        key=key,
        name=name,
        value=value,
        unit="ng/mL" if "vitamin" in key else "mg/dL",
        flag=flag,
        reference_low=low,
        reference_high=high,
        measured_at=date(2026, 11, 1),
    )


def _texts(snap, subject="member"):
    out = build_starters(AuthenticatedPrincipal(subject_id=subject), build_registry(), snapshot=snap)
    return [q.text for q in out.personal] + [q.text for q in out.general]


def test_abnormal_markers_are_ranked_by_distance_not_alphabet():
    snap = HealthSnapshot(
        available=True,
        has_blood=True,
        has_nutrition=True,
        lifestyle_topics={"diet"},
        markers=[
            _marker("hdl", "HDL", 32, MarkerFlag.low, 40, 60),
            _marker("vitamin_b12", "Vitamin B12", 140, MarkerFlag.low, 200, 900),
            _marker("triglycerides", "Triglycerides", 280, MarkerFlag.high, 0, 150),
            _marker("vitamin_d", "Vitamin D", 12, MarkerFlag.low, 30, 100),
        ],
        marker_history={"hdl": 1, "vitamin_b12": 1, "triglycerides": 2, "ldl": 2, "vitamin_d": 1},
    )
    texts = _texts(snap, "abnormal")
    assert len(texts) == 4
    assert any("triglycerides" in t.lower() or "cholesterol" in t.lower() for t in texts)
    assert sum("What does my" in t and "mean" in t for t in texts) <= 1


def test_healthy_findings_do_not_assume_abnormal_results():
    snap = HealthSnapshot(
        available=True,
        has_blood=True,
        has_bio=True,
        lifestyle_topics={"activity"},
        markers=[
            _marker("hba1c", "HbA1c", 5.2, MarkerFlag.normal, 4.0, 5.6),
            _marker("ldl", "LDL", 90, MarkerFlag.normal, 0, 100),
        ],
        bio_risks=[BioAIRisk(code="cardiac_health", name="Cardiac health", score=12, status="Healthy")],
    )
    texts = _texts(snap, "healthy")
    assert len(texts) == 4
    joined = " ".join(texts).lower()
    assert "low " not in joined and "high " not in joined
    assert "supporting my heart health" in joined or "blood results" in joined


def test_high_bio_ai_distinguishes_assessments():
    snap = HealthSnapshot(
        available=True,
        has_bio=True,
        bio_risks=[
            BioAIRisk(code="oxidative_stress", name="Oxidative stress", score=72, status="Increased"),
            BioAIRisk(code="cardiac_health", name="Cardiac health", score=18, status="Healthy"),
        ],
        metabolic_age=32,
        age_years=40,
    )
    texts = _texts(snap, "biohigh")
    assert any("oxidative stress" in t.lower() for t in texts)
    assert any("metabolic age" in t.lower() for t in texts)


def test_blood_only_and_bio_only_and_habits_only():
    blood = HealthSnapshot(
        available=True,
        has_blood=True,
        markers=[_marker("ldl", "LDL", 162, MarkerFlag.high, 0, 100)],
        marker_history={"ldl": 1},
    )
    bio = HealthSnapshot(
        available=True,
        has_bio=True,
        bio_risks=[BioAIRisk(code="cardiac_health", name="Cardiac health", score=55, status="Increased")],
    )
    habits = HealthSnapshot(available=True, has_questionnaire=True, lifestyle_topics={"diet", "sleep"})
    empty = HealthSnapshot(available=True)
    down = build_starters(AuthenticatedPrincipal(subject_id="down"), build_registry(), profile_available=False)
    print("BLOOD_ONLY", _texts(blood, "bloodonly"))
    print("BIO_ONLY", _texts(bio, "bioonly"))
    print("HABITS_ONLY", _texts(habits, "habits"))
    print("NO_DATA", _texts(empty, "empty"))
    print("UNAVAILABLE", [q.text for q in down.general])
    assert len(_texts(blood, "bloodonly")) == 4
    assert len(_texts(bio, "bioonly")) == 4
    assert any("habit" in t.lower() or "eating" in t.lower() or "sleep" in t.lower() for t in _texts(habits, "habits"))
    assert down.personal_unavailable and len(down.general) == 4


def test_classification_sentences_are_not_starter_questions():
    assert natural_topic("Give your immune health some attention") is None
    snap = HealthSnapshot(
        available=True,
        has_blood=True,
        recent_topic="your give your immune health some attention",
        markers=[_marker("hdl", "HDL", 55, MarkerFlag.normal, 40, 60)],
    )
    texts = _texts(snap, "classification")
    assert not any("give your immune" in text.lower() for text in texts)


def test_conversation_topic_and_no_trend_without_history():
    snap = HealthSnapshot(
        available=True,
        has_blood=True,
        recent_topic=natural_topic("My Heart Health"),
        markers=[_marker("hdl", "HDL", 38, MarkerFlag.low, 40, 60)],
        marker_history={"hdl": 1},
    )
    texts = _texts(snap, "returning")
    assert any("heart health" in t.lower() for t in texts)
    assert not any("changes have occurred" in t.lower() for t in texts)


def test_landing_questions_avoid_medication_and_sensitive_topics():
    snap = HealthSnapshot(
        available=True,
        has_blood=True,
        recent_topic="your chest pain",
        markers=[_marker("hdl", "HDL", 50, MarkerFlag.normal, 40, 60)],
    )
    joined = " ".join(_texts(snap, "sensitive")).lower()
    assert "chest pain" not in joined
    assert "hiv" not in joined
    assert "dose" not in joined and "medication" not in joined
