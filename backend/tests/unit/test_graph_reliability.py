"""Graph turns stay isolated when two members talk at the same time."""

from concurrent.futures import ThreadPoolExecutor

from app.auth.models import AuthenticatedPrincipal
from app.contracts.chat import ChatRequest
from app.core.config import settings
from app.db.models import Interaction, Message
from app.db.session import SessionLocal
from app.pipeline.service import ChatService
from app.providers.registry import build_registry


def test_concurrent_members_do_not_share_answers(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)

    def ask(subject: str, message: str) -> str:
        db = SessionLocal()
        try:
            response = ChatService(db, build_registry()).chat(
                AuthenticatedPrincipal(subject_id=subject),
                ChatRequest(message=message),
                f"conc-{subject}",
            )
            return response.answer
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        iron = pool.submit(ask, "eval-user-iron", "What is my iron?")
        metabolic = pool.submit(ask, "eval-user-metabolic", "What is my HbA1c?")
        iron_answer = iron.result()
        metabolic_answer = metabolic.result()
    assert iron_answer != metabolic_answer
    assert "HbA1c" not in iron_answer
    assert "iron" not in metabolic_answer.lower() or "hba1c" in metabolic_answer.lower()


def test_graph_turn_records_one_evaluation(monkeypatch):
    monkeypatch.setattr(settings, "langgraph_non_document", True)
    db = SessionLocal()
    try:
        response = ChatService(db, build_registry()).chat(
            AuthenticatedPrincipal(subject_id="exactly-once-member"),
            ChatRequest(message="What is diabetes?"),
            "exactly-once",
        )
        messages = db.query(Message).filter(Message.conversation_id == response.conversation_id).count()
        interactions = db.query(Interaction).filter(Interaction.conversation_id == response.conversation_id).count()
    finally:
        db.close()
    assert messages == 2
    assert interactions == 1
