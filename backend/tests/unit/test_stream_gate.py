"""The graph uses the same token gate as native chat. Public SSE stays on ChatService."""

from app.core.config import settings
from app.pipeline.observability import ProgressEmitter
from app.pipeline.progress_events import stream_token_callback


def test_stream_callback_matches_the_native_gate(monkeypatch):
    seen = []
    emitter = ProgressEmitter(token_callback=seen.append)
    monkeypatch.setattr(settings, "enable_llm", False)
    monkeypatch.setattr(settings, "chat_streaming_mode", "tokens_answer")
    assert stream_token_callback(emitter, "What is cholesterol?") is None
    monkeypatch.setattr(settings, "enable_llm", True)
    assert stream_token_callback(emitter, "What is cholesterol?") is emitter.token_callback
    assert stream_token_callback(emitter, "What dose of statin should I take?") is None
