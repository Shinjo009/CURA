"""Native and graph turns share a path and the same conversation-state fields."""

import json

from app.auth.models import AuthenticatedPrincipal
from app.contracts.chat import ChatRequest
from app.core.config import settings
from app.db.models import Conversation, Interaction, Message
from app.db.session import SessionLocal
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.context_builder import ContextBuilder
from app.pipeline.service import ChatService
from app.providers.registry import build_registry

SCRIPTS = {
    "b12": [
        "Why is my Vitamin B12 low?",
        "What can I eat to improve it?",
        "Can you suggest a one-day meal plan?",
    ],
    "diabetes": [
        "What does my diabetes risk score mean?",
        "Which of my habits could be affecting it?",
        "What can I do to lower my risk?",
    ],
    "liver": [
        "What does my fatty liver risk mean?",
        "Why is my ALT high if my risk is low?",
        "Which result should I pay attention to?",
    ],
    "switch": [
        "Why is my Vitamin B12 low?",
        "What about my cholesterol?",
        "What is cholesterol?",
    ],
    "clarify": [
        "42",
        "HbA1c",
    ],
}


def _native(db, principal, builder, messages):
    service = ChatService(db, build_registry())
    service.builder = builder
    conv_id = None
    rows = []
    for text in messages:
        response = service.chat(principal, ChatRequest(message=text, conversation_id=conv_id), f"parity-{text[:12]}")
        conv_id = response.conversation_id
        state = db.get(Conversation, conv_id)
        rows.append((response.answer, response.meta.intent, response.meta.status, state.conversation_state_json if state else None))
    return conv_id, rows


def _graph(db, principal, builder, messages):
    conv_id = None
    rows = []
    for text in messages:
        result = invoke_chat_graph(
            text,
            principal=principal,
            builder=builder,
            db=db,
            persist=True,
            conversation_id=conv_id,
        )
        conv_id = result.get("conversation_id") or conv_id
        state = db.get(Conversation, conv_id) if conv_id else None
        rows.append((result.get("answer"), result.get("intent"), result.get("graph_status"), state.conversation_state_json if state else None))
        assert db.query(Message).filter(Message.conversation_id == conv_id).count() >= 2
    return conv_id, rows


def test_scripted_turns_keep_one_conversation_and_record_state(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    builder = ContextBuilder(build_registry())
    for name, messages in SCRIPTS.items():
        native_db = SessionLocal()
        graph_db = SessionLocal()
        try:
            subject = f"parity-{name}"
            principal = AuthenticatedPrincipal(subject_id=subject)
            native_id, native_rows = _native(native_db, principal, builder, messages)
            graph_id, graph_rows = _graph(graph_db, principal, builder, messages)
            assert native_id
            assert len(native_rows) == len(graph_rows) == len(messages)
            native_state = json.loads(native_rows[-1][3] or "{}")
            graph_state = json.loads(graph_rows[-1][3] or "{}")
            assert [row[0] for row in native_rows] == [row[0] for row in graph_rows]
            for key in (
                "turn_type",
                "active_entities",
                "previous_intent",
                "previous_user_question",
                "expected_reply_type",
                "prior_personal",
                "reply_language",
                "explained_entities",
                "response_depth",
                "conversation_goal",
            ):
                assert key in native_state
                assert key in graph_state
                assert graph_state[key] == native_state[key]
            assert graph_state["previous_user_question"] == messages[-1]
            native_msgs = native_db.query(Message).filter(Message.conversation_id == native_id).count()
            graph_msgs = graph_db.query(Message).filter(Message.conversation_id == graph_id).count()
            assert native_msgs == graph_msgs == len(messages) * 2
            assert native_db.query(Interaction).filter(Interaction.conversation_id == native_id).count() == graph_db.query(Interaction).filter(Interaction.conversation_id == graph_id).count()
            if name == "switch":
                assert graph_state["prior_personal"] is False or "cholesterol" in (graph_state.get("previous_user_question") or "").lower()
        finally:
            native_db.close()
            graph_db.close()


def test_members_do_not_see_each_others_graph_turns(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    db = SessionLocal()
    builder = ContextBuilder(build_registry())
    try:
        one = invoke_chat_graph(
            "What is vitamin B12?",
            principal=AuthenticatedPrincipal(subject_id="parity-member-a"),
            builder=builder,
            db=db,
            persist=True,
        )
        two = invoke_chat_graph(
            "What is cholesterol?",
            principal=AuthenticatedPrincipal(subject_id="parity-member-b"),
            builder=builder,
            db=db,
            persist=True,
        )
        assert one["conversation_id"] != two["conversation_id"]
        first = [row.content for row in db.query(Message).filter(Message.conversation_id == one["conversation_id"]).all()]
        second = [row.content for row in db.query(Message).filter(Message.conversation_id == two["conversation_id"]).all()]
        assert any(text == "What is vitamin B12?" for text in first)
        assert all(text != "What is cholesterol?" for text in first)
        assert any(text == "What is cholesterol?" for text in second)
    finally:
        db.close()
