"""LangGraph stays on for these API checks. Closing the stream does not cancel the turn."""

import asyncio
import threading
import time
import uuid

from fastapi.testclient import TestClient

from app.api.routes import chat as chat_route
from app.core.config import settings
from app.core.errors import LLMUnavailableError
from app.core.request_controls import chat_capacity
from app.db.models import Conversation, Interaction, Message
from app.db.session import SessionLocal
from app.llm.openai_compatible import OpenAICompatibleLLMClient
from app.main import app
from app.pipeline.service import ChatService


def _counts(subject: str) -> tuple[int, int]:
    db = SessionLocal()
    try:
        messages = (
            db.query(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .filter(Conversation.subject_id == subject)
            .count()
        )
        interactions = (
            db.query(Interaction)
            .join(Conversation, Interaction.conversation_id == Conversation.id)
            .filter(Conversation.subject_id == subject)
            .count()
        )
        return messages, interactions
    finally:
        db.close()


def _wait_counts(subject: str, messages: int, interactions: int) -> tuple[int, int]:
    deadline = time.time() + 15
    found = (0, 0)
    while time.time() < deadline:
        found = _counts(subject)
        if found == (messages, interactions) and chat_capacity.in_flight == 0:
            return found
        time.sleep(0.05)
    return found


def test_closed_stream_finishes_one_turn_and_replays(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)
    entered = threading.Event()
    release = threading.Event()
    original = ChatService.chat

    def paused(self, principal, payload, request_id, progress=None):
        entered.set()
        release.wait(10)
        return original(self, principal, payload, request_id, progress=progress)

    monkeypatch.setattr(ChatService, "chat", paused)
    subject = f"sse-disconnect-{uuid.uuid4().hex[:8]}"
    headers = {"X-Cura-User-Id": subject, "Idempotency-Key": "disc-once"}

    def reader():
        with TestClient(app).stream(
            "POST", "/api/v1/chat/stream", headers=headers, json={"message": "What is diabetes?"}
        ) as response:
            assert response.status_code == 200
            next(response.iter_lines(), None)

    worker = threading.Thread(target=reader)
    worker.start()
    assert entered.wait(10)
    assert chat_capacity.in_flight >= 1
    release.set()
    worker.join(20)
    assert _wait_counts(subject, 2, 1) == (2, 1)
    assert chat_capacity.in_flight == 0
    replay = TestClient(app).post("/api/v1/chat", headers=headers, json={"message": "What is diabetes?"})
    assert replay.status_code == 200
    assert replay.json()["meta"]["cache_hit"] is True
    assert _counts(subject) == (2, 1)
    listed = TestClient(app).get("/api/v1/conversations", headers=headers)
    assert listed.status_code == 200
    detail = TestClient(app).get(f"/api/v1/conversations/{listed.json()[0]['id']}", headers=headers)
    messages = detail.json()["messages"]
    assert sorted(item["role"] for item in messages) == ["assistant", "user"]
    assert any(item["role"] == "user" and item["content"] == "What is diabetes?" for item in messages)


def test_stream_timeout_does_not_cancel_or_duplicate_the_turn(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)
    entered = threading.Event()
    release = threading.Event()
    original = ChatService.chat

    def paused(self, principal, payload, request_id, progress=None):
        entered.set()
        release.wait(10)
        return original(self, principal, payload, request_id, progress=progress)

    monkeypatch.setattr(ChatService, "chat", paused)

    async def expire(awaitable, timeout=None):
        awaitable.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(chat_route.asyncio, "wait_for", expire)
    headers = {"X-Cura-User-Id": "sse-timeout-user"}
    with TestClient(app).stream(
        "POST", "/api/v1/chat/stream", headers=headers, json={"message": "What is diabetes?"}
    ) as response:
        assert entered.wait(10)
        body = "".join(response.iter_text())
        assert "TIMEOUT" in body
        assert chat_capacity.in_flight >= 1
        release.set()
    deadline = time.time() + 15
    while time.time() < deadline and chat_capacity.in_flight:
        time.sleep(0.05)
    assert chat_capacity.in_flight == 0
    assert _counts("sse-timeout-user")[0] <= 2


def test_provider_failure_does_not_persist_a_partial_turn(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)
    monkeypatch.setattr(settings, "enable_llm", True)
    calls = {"n": 0}

    def fail(self, messages, json_mode=False):
        calls["n"] += 1
        raise LLMUnavailableError("provider down")

    monkeypatch.setattr(OpenAICompatibleLLMClient, "complete", fail)
    subject = f"provider-fail-{uuid.uuid4().hex[:8]}"
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/chat",
        headers={"X-Cura-User-Id": subject},
        json={"message": "What can I eat for low iron?"},
    )
    assert calls["n"] >= 1
    assert response.status_code in {200, 503}
    assert _counts(subject) == (2, 1)


def test_persistence_failure_leaves_no_messages(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)

    def fail_turn(self, conversation, **kwargs):
        raise RuntimeError("persistence failed")

    monkeypatch.setattr("app.db.repositories.ConversationRepository.add_turn_messages", fail_turn)
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/chat",
        headers={"X-Cura-User-Id": "api-persist-fail-user"},
        json={"message": "What is diabetes?"},
    )
    assert response.status_code == 500
    assert _counts("api-persist-fail-user") == (0, 0)


def test_concurrent_members_stay_isolated(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)

    def ask(subject: str, message: str) -> str:
        response = TestClient(app).post(
            "/api/v1/chat",
            headers={"X-Cura-User-Id": subject},
            json={"message": message},
        )
        assert response.status_code == 200
        return response.json()["answer"]

    iron = threading.Thread(target=lambda: answers.__setitem__("iron", ask("api-iron", "What is my iron?")))
    metabolic = threading.Thread(target=lambda: answers.__setitem__("metabolic", ask("api-metabolic", "What is my HbA1c?")))
    answers: dict[str, str] = {}
    iron.start()
    metabolic.start()
    iron.join(30)
    metabolic.join(30)
    assert "HbA1c" not in answers["iron"]
    assert answers["iron"] != answers["metabolic"]


def test_capacity_stays_held_until_the_worker_closes_its_session(monkeypatch):
    """A closed stream must not free capacity while its worker is still running."""
    monkeypatch.setattr(settings, "langgraph_non_document", True)
    monkeypatch.setattr(settings, "max_in_flight_chats", 1)
    entered = threading.Event()
    release = threading.Event()
    closed = {"n": 0}
    original = ChatService.chat

    def paused(self, principal, payload, request_id, progress=None):
        entered.set()
        release.wait(10)
        return original(self, principal, payload, request_id, progress=progress)

    monkeypatch.setattr(ChatService, "chat", paused)
    from sqlalchemy.orm import Session

    real_close = Session.close

    def tracking_close(self):
        closed["n"] += 1
        return real_close(self)

    monkeypatch.setattr(Session, "close", tracking_close)
    headers = {"X-Cura-User-Id": f"cap-{uuid.uuid4().hex[:8]}"}

    def reader():
        with TestClient(app).stream(
            "POST", "/api/v1/chat/stream", headers=headers, json={"message": "What is diabetes?"}
        ) as response:
            assert response.status_code == 200
            next(response.iter_lines(), None)

    worker = threading.Thread(target=reader)
    worker.start()
    assert entered.wait(10)
    assert chat_capacity.in_flight == 1
    shed = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/chat", headers=headers, json={"message": "What is diabetes?"}
    )
    assert shed.status_code == 429
    assert chat_capacity.in_flight == 1
    release.set()
    worker.join(20)
    deadline = time.time() + 10
    while time.time() < deadline and chat_capacity.in_flight:
        time.sleep(0.05)
    assert chat_capacity.in_flight == 0
    assert closed["n"] >= 1


def test_model_timeout_cannot_exceed_the_request_budget():
    from app.core.time_budget import TimeBudget

    budget = TimeBudget(60)
    assert budget.timeout_for(120) <= 60
    assert budget.timeout_for(5) == 5
