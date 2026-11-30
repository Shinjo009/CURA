"""Multi-turn graph persistence uses the same conversation-state writer as native chat."""

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.db.models import Conversation
from app.db.session import SessionLocal
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.context_builder import ContextBuilder
from app.providers.registry import build_registry


def test_topic_switch_persists_the_new_topic(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    db = SessionLocal()
    principal = AuthenticatedPrincipal(subject_id="phase6c-topic-user")
    builder = ContextBuilder(build_registry())
    try:
        first = invoke_chat_graph(
            "What is vitamin B12?",
            principal=principal,
            builder=builder,
            db=db,
            persist=True,
        )
        assert first["persisted"] is True
        second = invoke_chat_graph(
            "What is cholesterol?",
            principal=principal,
            builder=builder,
            db=db,
            persist=True,
            conversation_id=first["conversation_id"],
        )
        row = db.get(Conversation, second["conversation_id"])
        assert row is not None and row.conversation_state_json
        assert "cholesterol" in row.conversation_state_json.lower()
        assert second["needs_personal_data"] is False
    finally:
        db.close()
