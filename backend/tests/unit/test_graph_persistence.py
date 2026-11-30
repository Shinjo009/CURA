"""The inactive graph can persist one turn through the shared repository, and only when asked."""

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.db.models import Message
from app.db.repositories import ConversationRepository
from app.db.session import SessionLocal
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.context_builder import ContextBuilder
from app.providers.registry import build_registry


def test_graph_persists_one_exchange_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    db = SessionLocal()
    try:
        result = invoke_chat_graph(
            "What is diabetes?",
            principal=AuthenticatedPrincipal(subject_id="phase6-persist-user"),
            builder=ContextBuilder(build_registry()),
            db=db,
            persist=True,
        )
        assert result["persisted"] is True
        assert result["graph_status"] == "persisted"
        assert "persist" in result["node_visits"]
        rows = db.query(Message).filter(Message.conversation_id == result["conversation_id"]).all()
        rows = sorted(rows, key=lambda row: (row.created_at or row.id, row.role != "user"))
        roles = [row.role for row in rows]
        assert roles == ["user", "assistant"]
        assert rows[0].content == "What is diabetes?"
        assert rows[1].content == result["answer"]
        again = db.query(Message).filter(Message.conversation_id == result["conversation_id"]).count()
        assert again == 2
    finally:
        db.close()


def test_graph_does_not_write_unless_persistence_is_requested(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    before = SessionLocal()
    try:
        count = before.query(Message).count()
    finally:
        before.close()
    result = invoke_chat_graph("What is diabetes?")
    assert result["persisted"] is False
    assert "persist" not in result["node_visits"]
    after = SessionLocal()
    try:
        assert after.query(Message).count() == count
    finally:
        after.close()
    _ = ConversationRepository
