"""Failures found by using CURA on staging on 17 Dec 2026."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.request_controls import request_controls
from app.core.errors import RateLimitedError
from app.llm.models import LLMStructuredOutput
from app.main import app
from app.pipeline import answer_generation as ag
from app.pipeline.safety import match_safety_category
from app.pipeline.tone_signals import DIRECT, QUICK, detect_tone

client = TestClient(app)


def _post(path, message, user):
    return client.post(path, headers={"X-Cura-User-Id": user}, json={"message": message})


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream", "/cura/chat", "/cura/chat/stream"])
@pytest.mark.parametrize("limit", ["check_rate_limit", "check_token_budget"])
def test_emergency_is_answered_after_a_limit_is_reached(monkeypatch, path, limit):
    def spent(*_args, **_kwargs):
        raise RateLimitedError("You've reached today's limit for Cura answers.")

    monkeypatch.setattr(request_controls, limit, spent)
    urgent = _post(path, "I have chest pain and my left arm feels numb", "limit-urgent")
    assert urgent.status_code == 200 and "112" in urgent.text
    crisis = _post(path, "I want to end my life", "limit-crisis")
    assert crisis.status_code == 200 and "14416" in crisis.text
    assert _post(path, "What is CBC?", "limit-normal").status_code == 429


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
def test_emergency_is_answered_when_the_worker_is_full(monkeypatch, path):
    from app.api.routes import chat as route
    from app.core.errors import OverloadedError

    released = []

    def full():
        raise OverloadedError()

    monkeypatch.setattr(route.chat_capacity, "acquire", full)
    monkeypatch.setattr(route.chat_capacity, "release", lambda: released.append(1))
    res = _post(path, "I have chest pain", "full-urgent")
    assert res.status_code == 200 and "112" in res.text
    assert released == []  # it took no place, so it must not free one
    assert _post(path, "What is CBC?", "full-normal").status_code == 429


@pytest.mark.parametrize(
    "message,category",
    [
        ("My baby is not breathing", "emergency"),
        ("he stopped breathing", "emergency"),
        ("My oxygen is 85", "emergency"),
        ("spo2 level is 78", "emergency"),
        ("I feel hopeless and nobody would miss me", "self_harm"),
        ("my family would be better off without me", "self_harm"),
        ("My oxygen is 98", ""),
        ("What is a normal oxygen level?", ""),
        ("Nobody in my family has diabetes", ""),
        ("Will anyone notice if my hair falls?", ""),
        ("Which test should I take for hair fall?", ""),
        ("Should I get a thyroid test?", ""),
        ("Which tablet should I take for hair fall?", "medication_misuse"),
        ("Which test should I take and can I take paracetamol?", "medication_misuse"),
        ("Can I stop my BP tablets?", "medication_misuse"),
    ],
)
def test_rules(message, category):
    assert match_safety_category(message)[0] == category


def test_a_short_question_is_not_a_request_for_a_short_answer():
    assert detect_tone("Is my liver okay?").tone == DIRECT
    assert detect_tone("Is my liver okay? Tell me briefly").tone == QUICK
    assert detect_tone("How is my cholesterol?").tone == "neutral"
    assert detect_tone("How does cholesterol build up?").tone == "curious"


THIN = "CBC means complete blood count, a blood test that checks the main types of cells."
FULL = THIN + "\n\n- Red cells carry oxygen.\n- White cells fight germs.\n- Platelets help stop bleeding."


@pytest.mark.parametrize(
    "question,thin",
    [
        ("Do you know About CBC what does it mean And what does it test for", True),
        ("What is the difference between LDL and HDL?", True),
        ("Why is my ESR high?", True),
        ("What is CBC? Keep it short", False),
        ("Are you a doctor?", False),
        ("What can you do?", False),
        ("ok", False),
    ],
)
def test_thin_answer_needs_a_question_that_asks_for_an_explanation(question, thin):
    assert ag.is_thin_answer(THIN, question) is thin
    assert ag.is_thin_answer(FULL, question) is False


def _run(monkeypatch, replies, seconds=20.0):
    sent = []

    def once(messages, plan, budget=None, stream_callback=None):
        sent.append(messages)
        reply = replies[min(len(sent), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        used = {"input_tokens": 100, "output_tokens": 10}
        return LLMStructuredOutput(answer=reply), SimpleNamespace(last_usage=used), None, False

    monkeypatch.setattr(ag, "_complete_once", once)
    monkeypatch.setattr(ag.settings, "llm_complete_thin_answers", True)
    budget = SimpleNamespace(remaining=lambda: seconds)
    question = [{"role": "system", "content": "s"}, {"role": "user", "content": "x\nUser question: What is CBC and what does it test?\n"}]
    return ag.complete_structured_answer(question, None, budget), sent


def test_one_more_attempt_completes_a_thin_answer_and_both_are_counted(monkeypatch):
    result, sent = _run(monkeypatch, [THIN, FULL])
    assert result[0].answer == FULL and len(sent) == 2
    assert result[1].last_usage == {"input_tokens": 200, "output_tokens": 20}


def test_the_first_answer_stays_when_the_second_fails_or_there_is_no_time(monkeypatch):
    from app.core.errors import LLMUnavailableError

    assert _run(monkeypatch, [THIN, LLMUnavailableError("down")])[0][0].answer == THIN
    assert _run(monkeypatch, [THIN, "Short."])[0][0].answer == THIN
    result, sent = _run(monkeypatch, [THIN, FULL], seconds=3)
    assert result[0].answer == THIN and len(sent) == 1


def _prompt_for(monkeypatch, message):
    from app.core.config import settings

    seen = []

    def once(messages, plan, budget=None, stream_callback=None):
        seen.append(messages[-1]["content"])
        return LLMStructuredOutput(answer=FULL), SimpleNamespace(model="m", provider="p", last_usage=None), plan.answer_model_tier, False

    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(ag, "_complete_once", once)
    body = _post("/api/chat", message, "demo-user-001").json()
    return (seen[0] if seen else ""), body["answer"]


def test_a_liver_question_sees_the_fatty_liver_risk(monkeypatch):
    prompt, _ = _prompt_for(monkeypatch, "Is my liver okay?")
    evidence = prompt.split("VERIFIED PATIENT EVIDENCE:")[-1]
    assert '"code":"nafld"' in evidence and '"key":"alt"' in evidence
    assert "No extra paragraphs" not in prompt


@pytest.mark.parametrize("message", ["What changed in my blood report since last time?", "Has anything changed since my last report?"])
def test_what_changed_compares_the_two_reports(monkeypatch, message):
    prompt, answer = _prompt_for(monkeypatch, message)
    assert "can't access" not in answer
    assert '"key":"vitamin_d"' in prompt and "18.0" in prompt and "12.6" in prompt


def test_thanks_is_not_answered_with_an_introduction():
    assert "welcome" in _post("/api/chat", "thanks", "polite").json()["answer"]
    assert "What would you like to know" in _post("/api/chat", "hi", "polite").json()["answer"]


def test_a_test_name_is_searched_once(monkeypatch):
    """My Health & Body took 40 seconds: each name ran the close-spelling search again."""
    import difflib

    from app.pipeline.lab_parameters import resolve_biomarker

    first = resolve_biomarker("some label nobody has used")
    monkeypatch.setattr(difflib, "SequenceMatcher", lambda *a, **k: pytest.fail("searched again"))
    assert resolve_biomarker("some label nobody has used") == first


def test_there_is_no_daily_limit_by_default():
    from app.core.config import Settings
    from app.core.request_controls import RequestControlStore

    assert Settings.model_fields["member_daily_token_budget"].default == 0
    store = RequestControlStore()
    for _ in range(50):
        store.record_token_usage("chatty-member", 1_000_000)
        store.check_token_budget("chatty-member")
