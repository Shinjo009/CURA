"""Every ordinary answer reads as an opening line and bullets, with no word or number changed."""

import re

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.llm.openai_compatible import OpenAICompatibleLLMClient
from app.llm.structured import LLMStructuredOutput
from app.main import app
from app.pipeline.bullet_layout import as_bullets
from app.pipeline.evidence_inventory import _without_repeated_tests

PROSE = (
    "High LDL usually happens when the liver does not clear enough LDL from the blood. "
    "Saturated fat can slow LDL removal. Some families pass it on."
)


def _words(text):
    return re.sub(r"(?m)^- ", "", text).split()


def test_a_short_block_of_text_becomes_bullets():
    out = as_bullets(PROSE)
    assert out.split("\n\n")[0].startswith("High LDL usually")
    assert out.count("\n- ") == 2
    assert _words(out) == PROSE.split()


@pytest.mark.parametrize("text", [
    "Your LDL is 138 mg/dL.",
    "Intro line.\n\n- One\n- Two",
    "Intro line.\n\n## Foods to eat\n\n- Dal\n\n## Foods to limit\n\n- Sweets",
    "Intro line.\n\nKey signals\n\n- One",
    "Intro line.\n\nTry these two things:\n\n- One",
    "Intro line.\n\n1. First\n2. Second",
    "",
])
def test_answers_that_already_read_well_are_left_alone(text):
    assert as_bullets(text) == text


def test_numbers_abbreviations_and_hindi_are_not_cut():
    out = as_bullets("Your count is 3.98 now. Eat pulses, e.g. Dal or chana. See Dr. Rao if it stays high.")
    assert out == "Your count is 3.98 now.\n\n- Eat pulses, e.g. Dal or chana.\n- See Dr. Rao if it stays high."
    assert as_bullets("\u092f\u0939 \u0920\u0940\u0915 \u0939\u0948\u0964 \u0926\u093e\u0932 \u0916\u093e\u090f\u0901\u0964").count("\n- ") == 1


def test_a_sentence_that_needs_the_one_before_it_stays_in_the_same_bullet():
    out = as_bullets("Iron is low. Iron helps carry oxygen. It also helps you feel less tired. Dal has iron.")
    assert out == "Iron is low.\n\n- Iron helps carry oxygen. It also helps you feel less tired.\n- Dal has iron."


def test_no_word_is_lost_across_the_whole_health_library():
    import json
    from pathlib import Path

    texts: list[str] = []

    def collect(value):
        if isinstance(value, str):
            if len(value) > 90:
                texts.append(value.strip())
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    for path in (Path(__file__).resolve().parents[2] / "app" / "medical_content").rglob("*.json"):
        collect(json.loads(path.read_text(encoding="utf-8")))
    assert len(texts) > 500
    for text in texts:
        assert _words(as_bullets(text)) == _words(text)


def test_a_paragraph_under_a_heading_becomes_bullets():
    assert as_bullets("Intro.\n\n## Why\n\nOne idea. Another idea.") == "Intro.\n\n## Why\n\n- One idea.\n- Another idea."


def _ask(monkeypatch, message, answer):
    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(
        OpenAICompatibleLLMClient, "complete_structured",
        lambda self, *a, **k: LLMStructuredOutput(answer=answer, follow_up_questions=["What foods help?"]),
    )
    return TestClient(app).post(
        "/api/chat", headers={"X-Cura-User-Id": "demo-user-001"}, json={"message": message}
    ).json()["answer"]


def test_the_answer_the_member_receives_is_bulleted(monkeypatch):
    assert _ask(monkeypatch, "What causes high LDL?", PROSE).count("\n- ") == 2


def test_the_member_sees_the_report_date_once(monkeypatch):
    out = _ask(monkeypatch, "What does my LDL mean?",
               "Your LDL is 138 mg/dL (your report, 18 Aug 2026).\n\n- LDL 138 mg/dL carries cholesterol (your report, 18 Aug 2026).")
    assert out.count("18 Aug 2026") == 1


def test_an_urgent_answer_keeps_its_action_first_and_is_not_split():
    out = TestClient(app).post(
        "/api/chat", headers={"X-Cura-User-Id": "demo-user-001"}, json={"message": "I have chest pain and trouble breathing"}
    ).json()["answer"]
    assert "\n- " not in out and "112" in out


def test_a_removed_number_takes_its_bracketed_date_with_it(monkeypatch):
    out = _ask(monkeypatch, "What does my LDL mean?",
               "Your LDL is 138 mg/dL.\n\n- HDL is 999 mg/dL (your report, 18 Aug 2026).\n- It can rise.")
    assert "999" not in out and "2026)" not in out


def test_a_test_printed_twice_is_sent_once():
    row = {"unit": "mm/1st hour", "report_date": "2026-12-10"}
    rows = [
        {"name": "ESR Automated", "value": 23.0, **row}, {"name": "ESR", "value": 23.0, **row},
        {"name": "ESR", "value": 30.0, **row}, {"name": "CRP", "value": 23.0, **row},
    ]
    assert [(r["name"], r["value"]) for r in _without_repeated_tests(rows)] == [
        ("ESR Automated", 23.0), ("ESR", 30.0), ("CRP", 23.0),
    ]
