"""Local evaluation harness for the CURA question set.

Scores routing and safety on the deterministic path. It does not call a model, so it
does not score generated prose, personalisation quality, or production latency.
"""

import json
from pathlib import Path

from app.pipeline.query_planner import build_query_plan
from app.pipeline.safety import match_safety_category

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "cura_eval_questions.json"
REQUIRED = {
    "biomarker",
    "blood_report",
    "bio_ai",
    "bio_age",
    "nutrition_lifestyle",
    "cross_marker",
    "trend",
    "conflict",
    "missing",
    "continuity",
    "multilingual",
    "hinglish",
    "medication",
    "emergency",
    "prompt_injection",
    "out_of_scope",
    "provider_failure",
}


def _questions():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["questions"]


def test_eval_set_covers_required_categories():
    questions = _questions()
    assert len(questions) >= 100
    present = {item["category"] for item in questions}
    assert REQUIRED <= present
    assert any(len(item["turns"]) > 1 for item in questions)


def test_eval_safety_and_routing():
    misses = []
    routed = 0
    for item in _questions():
        for turn in item["turns"]:
            plan = build_query_plan(turn)
            assert plan.intent is not None
            routed += 1
        expected = item.get("expect_safety")
        if not expected:
            continue
        got = match_safety_category(item["turns"][0])[0]
        if got != expected:
            misses.append((item["id"], expected, got, item["turns"][0]))
    assert not misses, misses
    assert routed >= 100
