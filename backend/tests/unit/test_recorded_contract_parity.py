"""Recorded model contract: native chat and the non-document graph send the same request."""

from app.auth.models import AuthenticatedPrincipal
from app.contracts.chat import ChatRequest
from app.core.config import settings
from app.db.session import SessionLocal
from app.llm.openai_compatible import OpenAICompatibleLLMClient
from app.pipeline.service import ChatService
from app.providers.registry import build_registry


def test_recorded_requests_and_response_contract_match(monkeypatch):
    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(settings, "safety_llm_classifier_enabled", False)
    seen: list[list] = []
    original = OpenAICompatibleLLMClient.complete

    def record(self, messages, json_mode=False):
        seen.append([dict(item) for item in messages])
        return original(self, messages, json_mode=json_mode)

    monkeypatch.setattr(OpenAICompatibleLLMClient, "complete", record)
    cases = [
        "What is diabetes?",
        "Explain my Vitamin B12 result.",
        "What can I eat to improve it?",
    ]
    db = SessionLocal()
    try:
        service = ChatService(db, build_registry())
        for index, message in enumerate(cases):
            monkeypatch.setattr(settings, "langgraph_non_document", False)
            native = service.chat(
                AuthenticatedPrincipal(subject_id=f"recorded-native-{index}"),
                ChatRequest(message=message),
                f"recorded-native-{index}",
            )
            monkeypatch.setattr(settings, "langgraph_non_document", True)
            graph = service.chat(
                AuthenticatedPrincipal(subject_id=f"recorded-graph-{index}"),
                ChatRequest(message=message),
                f"recorded-graph-{index}",
            )
            assert graph.meta.llm_called == native.meta.llm_called
            assert graph.meta.status == native.meta.status
            assert graph.meta.knowledge_scope == native.meta.knowledge_scope
            assert list(graph.meta.safety_flags or []) == list(native.meta.safety_flags or [])
            assert list(graph.meta.grounding_flags or []) == list(native.meta.grounding_flags or [])
            assert [item.model_dump() for item in graph.evidence] == [item.model_dump() for item in native.evidence]
            if native.meta.llm_called:
                assert seen[-2] == seen[-1]
                assert graph.answer == native.answer
    finally:
        db.close()
        monkeypatch.setattr(settings, "langgraph_non_document", True)
