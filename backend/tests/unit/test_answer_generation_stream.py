"""Fallback attempts stream only when the earlier attempt emitted nothing."""

from types import SimpleNamespace

from app.contracts.common import AnswerModelTier
from app.core.errors import LLMUnavailableError
from app.pipeline import answer_generation


class _Client:
    def __init__(self, fail: bool, stream: bool):
        self.fail = fail
        self.stream = stream
        self.answer_delta_callback = None
        self._answer_streamed = False
        self.model = "test-model"
        self.provider = "openrouter"

    def complete_structured(self, _messages):
        if self.answer_delta_callback and self.stream:
            self.answer_delta_callback("draft")
            self._answer_streamed = True
        if self.fail:
            raise LLMUnavailableError("provider down")
        return SimpleNamespace(answer="ok")


def test_fallback_streams_when_the_first_attempt_emitted_nothing(monkeypatch):
    clients = [_Client(fail=True, stream=False), _Client(fail=False, stream=True)]
    seen = []

    def factory(**_kwargs):
        seen.append(clients.pop(0))
        return seen[-1]

    monkeypatch.setattr(answer_generation, "get_llm_client", factory)
    monkeypatch.setattr(answer_generation, "fallback_tiers", lambda *_a, **_k: [
        AnswerModelTier.fast_reasoning,
        AnswerModelTier.standard_medical,
    ])
    monkeypatch.setattr(answer_generation, "model_id_for_tier", lambda tier: tier.value)
    monkeypatch.setattr(answer_generation, "safety_net_model", lambda _tried: None)
    monkeypatch.setattr(
        "app.llm.openrouter_policy.openrouter_policy",
        lambda: SimpleNamespace(assert_privacy_for_health=lambda **_k: None),
    )
    plan = SimpleNamespace(
        needs_personal_data=False,
        answer_model_tier=AnswerModelTier.fast_reasoning,
        complexity_score=1,
    )
    chunks = []
    result, client, _tier, used_fallback = answer_generation.complete_structured_answer(
        [], plan, stream_callback=chunks.append
    )
    assert result.answer == "ok"
    assert used_fallback is True
    assert chunks == ["draft"]
    assert seen[0].answer_delta_callback is not None
    assert client is seen[1]


def test_fallback_does_not_stream_after_a_draft_was_emitted(monkeypatch):
    built = [_Client(fail=True, stream=True), _Client(fail=False, stream=True)]
    clients = list(built)

    def factory(**_kwargs):
        return clients.pop(0)

    monkeypatch.setattr(answer_generation, "get_llm_client", factory)
    monkeypatch.setattr(answer_generation, "fallback_tiers", lambda *_a, **_k: [
        AnswerModelTier.fast_reasoning,
        AnswerModelTier.standard_medical,
    ])
    monkeypatch.setattr(answer_generation, "model_id_for_tier", lambda tier: tier.value)
    monkeypatch.setattr(answer_generation, "safety_net_model", lambda _tried: None)
    monkeypatch.setattr(
        "app.llm.openrouter_policy.openrouter_policy",
        lambda: SimpleNamespace(assert_privacy_for_health=lambda **_k: None),
    )
    plan = SimpleNamespace(
        needs_personal_data=False,
        answer_model_tier=AnswerModelTier.fast_reasoning,
        complexity_score=1,
    )
    chunks = []
    answer_generation.complete_structured_answer([], plan, stream_callback=chunks.append)
    assert chunks == ["draft"]
    assert built[1].answer_delta_callback is None
