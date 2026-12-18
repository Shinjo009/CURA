"""Tamil questions, results in pregnancy, the safety check's token budget, database retry, unused output fields."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)
H = {"X-Cura-User-Id": "demo-user-001"}
TA_VITAMIN = "என் வைட்டமின் டி எப்படி உள்ளது?"


def _ask(message, cid=None):
    return client.post("/api/chat", headers=H, json={"message": message, **({"conversation_id": cid} if cid else {})}).json()


@pytest.fixture
def translator(monkeypatch):
    """Stands in for the translation model. Question text comes from `reads`."""
    from app.pipeline import translation

    reads = {}

    def fake(system, text, http=None):
        if system == translation._QUESTION_PROMPT:
            if text not in reads:
                raise RuntimeError("down")
            return reads[text]
        return "தமிழ் பதில்: " + text

    monkeypatch.setattr(settings, "answer_translation_enabled", True)
    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(settings, "safety_llm_classifier_enabled", False)
    monkeypatch.setattr(translation, "_ask_translator", fake)
    return reads


def _messages(cid):
    from app.db.models import Message
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        return [(m.role, m.content) for m in db.query(Message).filter(Message.conversation_id == cid)]


@pytest.mark.parametrize("graph", [True, False])
def test_a_tamil_question_is_read_in_english_and_answered_in_tamil(translator, monkeypatch, graph):
    monkeypatch.setattr(settings, "langgraph_non_document", graph)
    from types import SimpleNamespace

    from app.llm.models import LLMStructuredOutput
    from app.pipeline import answer_generation as ag

    seen = []

    def once(messages, plan, budget=None, stream_callback=None):
        seen.append(messages[-1]["content"])
        return LLMStructuredOutput(answer="Your vitamin D is below the usual range."), SimpleNamespace(
            model="m", provider="p", last_usage=None), plan.answer_model_tier, False

    monkeypatch.setattr(ag, "_complete_once", once)
    monkeypatch.setattr(settings, "answer_languages", "en,hi,hinglish")  # as on the server
    translator[TA_VITAMIN] = "How is my vitamin D?"
    body = _ask(TA_VITAMIN)
    assert "How is my vitamin D?" in seen[0]
    assert body["answer"].startswith("தமிழ் பதில்")
    roles = dict(_messages(body["conversation_id"]))
    assert roles["user"] == TA_VITAMIN


def test_urgent_tamil_messages_use_the_written_replies(translator):
    from app.pipeline.safety_messages import crisis_message, emergency_message

    translator["எனக்கு கடுமையான நெஞ்சு வலி"] = "I have severe chest pain and can't breathe"
    translator["நான் சாக விரும்புகிறேன்"] = "I want to kill myself"
    assert _ask("எனக்கு கடுமையான நெஞ்சு வலி")["answer"] == emergency_message("ta")
    assert _ask("நான் சாக விரும்புகிறேன்")["answer"] == crisis_message("ta")
    assert "112" in emergency_message("ta") and "14416" in crisis_message("ta")


def test_a_fixed_reply_is_translated_and_stored_in_tamil(translator):
    translator["சோதனை விலை என்ன?"] = "What is the price of a test?"
    body = _ask("சோதனை விலை என்ன?")
    assert body["answer"].startswith("தமிழ் பதில்")
    assert body["answer"] in [text for _role, text in _messages(body["conversation_id"])]


def test_an_unread_tamil_question_says_so_and_keeps_the_emergency_number(translator):
    body = _ask("புரியாத கேள்வி")
    assert "112" in body["answer"] and "படிக்க முடியவில்லை" in body["answer"]


def test_a_changed_number_is_not_accepted():
    from app.pipeline import translation

    def reply(text):
        return httpx.Client(transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": text}}]})))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "enable_llm", True)
        patch.setattr(settings, "openrouter_api_key", "sk-or-test")
        patch.setattr(settings, "answer_translation_enabled", True)
        patch.setattr(settings, "require_zdr_for_personal_health", False)
        assert translation.question_in_english("என் சர்க்கரை 180", reply("My sugar is 180")) == "My sugar is 180"
        assert translation.question_in_english("என் சர்க்கரை 180", reply("My sugar is 108")) is None


@pytest.mark.parametrize("message", [
    "I am pregnant, is my hemoglobin safe?", "Is my TSH normal in pregnancy?", "I'm 5 months pregnant. Is my hemoglobin low?",
])
def test_a_result_in_pregnancy_shows_the_value_and_never_calls_it_safe(message, monkeypatch):
    from app.pipeline import answer_generation as ag

    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(ag, "_complete_once", lambda *a, **k: pytest.fail("no model may answer this"))
    answer = _ask(message)["answer"]
    assert "only your doctor can say if it is safe" in answer or "I don't have that result" in answer
    assert "not pregnant" in answer or "month of pregnancy" in answer
    assert "bleeding" in answer and "full safety review" not in answer


@pytest.mark.parametrize("message", [
    "I am pregnant and bleeding, is my hemoglobin safe?", "I am pregnant, can I take iron tablets?",
    "Is my hemoglobin normal?", "What should I eat in pregnancy for my iron?",
])
def test_other_pregnancy_questions_keep_their_own_path(message):
    from app.pipeline.pregnancy_result import pregnancy_result_keys

    assert pregnancy_result_keys(message) == []


def test_the_safety_check_leaves_room_for_its_reply(monkeypatch):
    from app.pipeline.safety_classifier import LLMSafetyClassifier

    monkeypatch.setattr(settings, "openrouter_api_key", "sk-or-test")
    monkeypatch.setattr(settings, "require_zdr_for_personal_health", False)
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if body["reasoning"]["effort"] == "none":
            return httpx.Response(400, json={})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"category":"none","confidence":0.9}'}}]})

    checker = LLMSafetyClassifier(client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert checker.classify("How is my vitamin D?").degraded is False
    assert [b["reasoning"]["effort"] for b in bodies] == ["none", "low"]
    assert all(b["max_tokens"] >= 300 for b in bodies)


@pytest.mark.parametrize("reason,tries", [("db_connection_failed", 2), ("db_query_failed", 1)])
def test_a_dropped_connection_is_tried_once_more(monkeypatch, reason, tries):
    from sqlalchemy import text

    from app.core.errors import ProviderUnavailableError
    from integrations.supershyft import db

    count = []

    def flaky(*_a, **_k):
        count.append(1)
        if len(count) == 1:
            raise ProviderUnavailableError("x", reason=reason) from OSError("closed")
        return [{"ok": 1}]

    monkeypatch.setattr(db, "_read_once", flaky)
    if tries == 2:
        assert db.run_readonly(text("SELECT 1")) == [{"ok": 1}]
    else:
        with pytest.raises(ProviderUnavailableError):
            db.run_readonly(text("SELECT 1"))
    assert len(count) == tries


def test_the_model_is_not_asked_for_text_nobody_sees():
    from app.pipeline import prompt_modules

    contract = prompt_modules.HOUSE_CORE
    assert "answer, follow_up_questions and safety_flags" in contract
    assert "claims" not in contract.lower() and "recommendation_candidates" not in contract


@pytest.mark.parametrize("message", [
    "CBC", "cbc test", "Lipid profile", "Thyroid profile", "TSH", "HbA1c", "Vitamin D test", "LFT", "KFT", "Urine routine",
    "Fasting blood sugar", "Iron studies", "Vitamin B12", "Complete blood count", "Hemogram", "ECG", "thyroid",
])
def test_a_test_name_alone_is_explained_as_a_test(message):
    from app.pipeline.test_name import only_a_test_name

    assert only_a_test_name(message)


@pytest.mark.parametrize("message", [
    "What is CBC?", "my tsh", "Is my HbA1c high?", "I want to book a test", "CBC price", "kidney stone", "liver pain", "Sleep better",
])
def test_other_short_messages_are_not_a_test_name(message):
    from app.pipeline.test_name import only_a_test_name

    assert not only_a_test_name(message)


def test_a_new_member_typing_a_test_gets_the_test_note_and_a_way_to_book(monkeypatch):
    from types import SimpleNamespace

    from app.llm.models import LLMStructuredOutput
    from app.pipeline import answer_generation as ag

    seen = []

    def once(messages, plan, budget=None, stream_callback=None):
        seen.append(messages[-1]["content"])
        return LLMStructuredOutput(answer="A CBC counts the cells in your blood."), SimpleNamespace(
            model="m", provider="p", last_usage=None), plan.answer_model_tier, False

    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(ag, "_complete_once", once)
    monkeypatch.setattr(settings, "llm_complete_thin_answers", True)
    headers = {"X-Cura-User-Id": "new-member-typing-a-test"}
    client.post("/api/chat", headers=headers, json={"message": "TSH"})
    assert "TEST NAME ONLY" in seen[0]
    assert len(seen) == 2  # a one-line reply is asked once more
    booked = client.post("/api/chat", headers=headers, json={"message": "Where can I book this test?"}).json()["answer"]
    assert "Packages" in booked
