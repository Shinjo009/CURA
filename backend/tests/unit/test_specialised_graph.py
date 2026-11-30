"""Early replies and safety blocks use the shared wording and, when asked, one write."""

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.db.models import Message
from app.db.session import SessionLocal
from app.orchestration.graph import invoke_chat_graph
from app.pipeline.specialised_turns import early_reply


def test_casual_and_clarification_skip_the_model(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    monkeypatch.setattr(settings, "enable_llm", False)
    casual = invoke_chat_graph("hello")
    assert casual["graph_status"] == "specialised"
    assert casual["llm_called"] is False
    assert casual["answer"] == early_reply(kind="casual")
    assert "generate" not in casual["node_visits"]
    clarify = invoke_chat_graph("42")
    assert clarify["llm_called"] is False
    assert clarify["persisted"] is False


def test_safety_block_persists_once(monkeypatch):
    monkeypatch.setattr(settings, "jev_enabled", False)
    db = SessionLocal()
    try:
        result = invoke_chat_graph(
            "I have severe chest pain and can't breathe",
            principal=AuthenticatedPrincipal(subject_id="phase6b-safety-user"),
            db=db,
            persist=True,
        )
        assert result["graph_status"] == "blocked"
        assert result["persisted"] is True
        assert "retrieve_context" not in result["node_visits"]
        rows = db.query(Message).filter(Message.conversation_id == result["conversation_id"]).all()
        assert len(rows) == 2
        assert {row.role for row in rows} == {"user", "assistant"}
    finally:
        db.close()
