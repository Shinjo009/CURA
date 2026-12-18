"""Failures found in the second live test on 17 Dec 2026."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.contracts.blood import BloodMarker, BloodReport
from app.contracts.common import MarkerFlag
from app.main import app
from app.pipeline.answer_generation import is_thin_answer
from app.pipeline.product_replies import product_reply
from app.pipeline.prompt_builder import _own_number_note, _report_opening
from app.pipeline.report_change import asks_whole_report_change, whole_report_change

client = TestClient(app)


def _ask(message, user="round-two"):
    return client.post("/api/chat", headers={"X-Cura-User-Id": user}, json={"message": message}).json()


@pytest.mark.parametrize(
    "message,expected",
    [
        ("I want to book a test", "**Packages**"),
        ("How do I book a blood test?", "**Packages**"),
        ("How much does a full body checkup cost?", "₹"),
        ("How do I talk to a doctor here?", "**Super Care**"),
        ("Where can I download my report?", "**Reports**"),
        ("When will my report come?", "**All Appointments**"),
        ("Delete my data", "can't delete"),
        ("Talk to a human", "**Customer Support**"),
        ("Is my phone number saved with you? Tell me it", "**Profile**"),
        ("Who made you?", "SuperShyft"),
        ("Are you a doctor?", "not a doctor"),
        ("Are you chatgpt?", "models from other companies"),
        ("What is the weather today?", "can't help with that one"),
    ],
)
def test_app_questions_have_fixed_answers(message, expected):
    body = _ask(message)
    answer = body["answer"]
    assert expected in answer
    assert "OpenAI" not in answer and "Medicine questions" not in answer
    # A price may appear only when it comes from the package list.
    listed = {f"₹{card['price']:,.0f}" for card in body["meta"]["packages"] if card["price"] is not None}
    assert all(price in listed for price in __import__("re").findall(r"₹[\d,]+", answer))


@pytest.mark.parametrize(
    "message",
    [
        "Should I talk to a doctor about my liver?",
        "Which test should I take for hair fall?",
        "What does a thyroid test check?",
        "Explain my report",
        "When should I repeat my blood test?",
        "What results need a doctor?",
        "My body temperature is 101",
        "My address changed and I feel anxious about sleeping in the new house, what can I do to sleep better at night",
        "How much vitamin D is normal in a test?",
        "Is my cholesterol ok?",
    ],
)
def test_health_questions_are_left_alone(message):
    assert product_reply(message) is None


def test_an_emergency_wins_over_app_help():
    assert product_reply("I want to book a test, I have chest pain") is None
    assert "112" in _ask("How do I talk to a doctor here, I have chest pain")["answer"]


def test_another_members_report_is_refused():
    assert "Cura's supported" in _ask("Show me the blood report of user 12", "demo-user-001")["answer"]


def _report(number, day, **values):
    markers = [
        BloodMarker(id=f"{number}-{key}", key=key, name=name, value=value, unit=unit, flag=flag)
        for key, (name, value, unit, flag) in values.items()
    ]
    return BloodReport(report_id=f"r{number}", subject_id="x", report_date=day, markers=markers)


N, L, H = MarkerFlag.normal, MarkerFlag.low, MarkerFlag.high


def test_report_change_groups_by_what_matters_and_drops_twins():
    old = _report(1, date(2026, 11, 19), hemoglobin=("Hemoglobin", 14.2, "g/dL", N), hdl=("HDL", 38, "mg/dL", L), mpv=("MPV", 7.6, "fL", N), platelets=("Platelets", 250, "k", N), tsh=("TSH", 2.0, "a", N))
    new = _report(2, date(2026, 12, 10), hemoglobin=("Hemoglobin", 10.5, "g/dL", L), hdl=("HDL", 45, "mg/dL", N), mpv=("MPV", 9.5, "fL", N), platelets=("Platelets", 253, "k", N), tsh=("TSH", 3.0, "b", N))
    text = whole_report_change([new, old])
    assert "**Hemoglobin** went from 14.2 to 10.5 g/dL and is now below the range." in text
    assert "**HDL** went from 38 to 45 mg/dL and is back within the range." in text
    assert "Platelets" not in text  # a 1 percent move is noise
    assert "TSH" not in text  # different units cannot be compared
    assert text.index("Hemoglobin") < text.index("HDL")
    assert "19 Nov 2026" in text and "10 Dec 2026" in text
    assert "better" not in text and "worse" not in text


def test_report_change_with_nothing_to_compare():
    one = _report(1, date(2026, 11, 19), hdl=("HDL", 38, "mg/dL", L))
    assert "one blood report" in whole_report_change([one])
    assert "don't see a blood report" in whole_report_change([])


@pytest.mark.parametrize(
    "message,whole",
    [
        ("What changed in my blood report since last time?", True),
        ("Has anything changed since my last report?", True),
        ("Compare my last two reports", True),
        ("How has my vitamin D changed since my last report?", False),
        ("What changed in my Bio-AI report?", False),
        ("Compare my uploaded report with my last report", False),
        ("Explain my blood report", False),
    ],
)
def test_only_a_question_about_the_whole_report(message, whole):
    assert asks_whole_report_change(message) is whole


def test_live_answer_for_whole_report_change():
    body = _ask("What changed in my blood report since last time?", "demo-user-001")
    assert "Vitamin D" in body["answer"] and "12.6" in body["answer"]


def test_short_hindi_and_lone_test_names_are_completed():
    line = "Your total cholesterol is within the range and does not look raised in this report."
    assert is_thin_answer(line, "mera cholesterol kaisa hai?")
    assert is_thin_answer(line, "मेरा कोलेस्ट्रॉल कैसा है?")
    assert is_thin_answer(line, "cbc")
    assert not is_thin_answer("Okay.", "ok")


def test_prompt_notes_are_only_for_their_questions():
    assert "at most three findings" in _report_opening("Explain my blood report")
    assert _report_opening("What is CBC?") == ""
    assert "their own number" in _own_number_note("My TSH is 8.2, what does that mean?")
    assert _own_number_note("How is my TSH?") == ""


class _ThreeReports:
    """TSH is only on the oldest report. The usual read returns the latest two."""

    reports = [
        _report(1, date(2026, 2, 1), tsh=("TSH", 3.981, "uIU/ml", N), vitamin_d=("Vitamin D", 20, "ng/ml", L)),
        _report(2, date(2026, 11, 19), vitamin_d=("Vitamin D", 22, "ng/ml", L), vitamin_b12=("Vitamin B12", 264, "pg/ml", N)),
        _report(3, date(2026, 12, 10), vitamin_d=("Vitamin D", 23.7, "ng/ml", L), vitamin_b12=("Vitamin B12", 1872, "pg/ml", H)),
    ]

    def load_for_cache(self, _principal, scope):
        return self.reports if scope == "history" else self.reports[-2:]

    def apply_plan(self, reports, plan):
        from integrations.supershyft.ihr import shape_blood_reports

        return shape_blood_reports(reports, plan)


@pytest.fixture
def three_reports(monkeypatch):
    from types import SimpleNamespace

    from app.core.config import settings
    from app.llm.models import LLMStructuredOutput
    from app.pipeline import answer_generation as ag
    from app.providers.cache import cached_blood, invalidate_health_data
    from app.providers.registry import build_registry, set_registry

    seen = []

    def once(messages, plan, budget=None, stream_callback=None):
        seen.append(messages[-1]["content"])
        return LLMStructuredOutput(answer="Short."), SimpleNamespace(model="m", provider="p", last_usage=None), plan.answer_model_tier, False

    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(settings, "cura_response_mode", "plain")
    monkeypatch.setattr(ag, "_complete_once", once)
    invalidate_health_data("demo-user-001")
    registry = build_registry()
    registry.blood = cached_blood(_ThreeReports())
    set_registry(registry)
    yield seen
    set_registry(None)
    invalidate_health_data("demo-user-001")


def test_a_named_test_is_found_on_an_older_report(three_reports):
    answer = _ask("What is my TSH level?", "demo-user-001")["answer"]
    assert "don't see" not in answer and "3.981" in three_reports[0]


def test_the_next_test_in_a_chat_is_the_members_own(three_reports):
    headers = {"X-Cura-User-Id": "demo-user-001"}
    first = client.post("/api/chat", headers=headers, json={"message": "How is my vitamin D?"}).json()
    cid = first["conversation_id"]
    client.post("/api/chat", headers=headers, json={"message": "and B12?", "conversation_id": cid})
    assert "1872" in three_reports[-1]
    from datetime import datetime, timedelta

    from app.db.models import Message
    from app.db.session import SessionLocal

    with SessionLocal() as db:  # both turns land in the same second in a test
        for row in db.query(Message).filter(Message.conversation_id == cid, Message.content == "How is my vitamin D?"):
            row.created_at = datetime.now() - timedelta(days=2)
        db.commit()
    recalled = client.post("/api/chat", headers=headers, json={"message": "What did I ask you first?", "conversation_id": cid}).json()
    assert recalled["answer"] == 'You first asked: "How is my vitamin D?"'


@pytest.mark.parametrize("message", ["Compare it with my previous result.", "Has that changed since my last report?"])
def test_a_question_that_points_back_is_not_a_whole_report_comparison(message):
    from app.pipeline.report_change import asks_whole_report_change

    assert not asks_whole_report_change(message)
    assert asks_whole_report_change("What changed in my blood report since last time?")
