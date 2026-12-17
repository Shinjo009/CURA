import asyncio
import json
import logging
import re

from fastapi import APIRouter, Depends, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.auth.models import AuthenticatedPrincipal
from app.contracts.chat import ChatRequest, ChatResponse, public_chat_response
from app.core.config import settings
from app.core.errors import CuraError, OverloadedError, RateLimitedError
from app.core.metrics import observe_chat
from app.core.request_controls import chat_capacity, request_controls
from app.db.session import SessionLocal, get_db
from app.pipeline.answer_release import validated_answer_chunks
from app.pipeline.observability import ProgressEmitter
from app.pipeline.service import ChatService
from app.providers.registry import get_registry

router = APIRouter()
logger = logging.getLogger(__name__)


_OPEN_REF = re.compile(r"[\[(][^\])]*$")


def _visible_token(text: str) -> str:
    """Drop a complete internal evidence reference if one arrives inside a streamed chunk."""
    from app.pipeline.presentation import sanitize_internal_ids

    return sanitize_internal_ids(text or "", preserve_edges=True)


class _StreamText:
    """Hold an evidence reference that is split across streamed chunks until it closes."""

    def __init__(self) -> None:
        self.held = ""

    def push(self, text: str) -> str:
        self.held += text or ""
        match = _OPEN_REF.search(self.held)
        if match and len(self.held) - match.start() < 160:
            ready, self.held = self.held[: match.start()], self.held[match.start() :]
        else:
            ready, self.held = self.held, ""
        return _visible_token(ready)


def _is_urgent(message: str) -> bool:
    """Rule based, no model call. Someone in danger is answered even when a limit is reached."""
    from app.pipeline.safety import match_safety_category

    return match_safety_category(message)[0] in {"emergency", "self_harm"}


def _check_limits(subject_id: str, message: str) -> None:
    """Request rate and daily budget. Neither may stand between a member and emergency advice.

    The urgent reply is fixed text from the local safety rules, so it spends no model tokens.
    """
    try:
        request_controls.check_rate_limit(subject_id)
        request_controls.check_token_budget(subject_id)
    except RateLimitedError:
        if not _is_urgent(message):
            raise
        logger.warning("limit_skipped_for_urgent_message")


def _acquire_capacity(message: str) -> bool:
    """Returns False when an urgent message is let through a full worker without taking a place."""
    try:
        chat_capacity.acquire()
        return True
    except OverloadedError:
        if not _is_urgent(message):
            raise
        return False


@router.post("/chat", response_model=ChatResponse)
def chat(
    payload: ChatRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ChatResponse:
    request_id = request.headers.get("X-Request-Id") or request.state.request_id
    _check_limits(principal.subject_id, payload.message)
    cached = request_controls.begin_idempotency(principal.subject_id, idempotency_key, payload)
    if cached:
        cached.meta.cache_hit = True
        return _client_view(cached)
    holds_place = _acquire_capacity(payload.message)
    try:
        response = ChatService(db, get_registry()).chat(principal, payload, request_id)
    finally:
        if holds_place:
            chat_capacity.release()
    _record_usage(principal.subject_id, response)
    request_controls.idempotency_store(
        principal.subject_id, idempotency_key, payload, response
    )
    return _client_view(response)


def _record_usage(subject_id: str, response: ChatResponse) -> None:
    meta = response.meta
    observe_chat(meta)
    used = (meta.input_tokens or 0) + (meta.output_tokens or 0) + (meta.jev_input_tokens or 0) + (meta.jev_output_tokens or 0)
    request_controls.record_token_usage(subject_id, used)
    request_controls.record_spend(meta.estimated_cost_usd)


def _client_view(response: ChatResponse) -> ChatResponse:
    return public_chat_response(response) if settings.public_meta_enabled() else response


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> StreamingResponse:
    """Server-sent events. The pipeline runs in one bounded worker-pool thread and its
    progress reaches the client through an asyncio queue, so a stream no longer holds an
    extra raw thread plus a pool thread blocked on a queue (readiness plan 5.3)."""
    request_id = request.headers.get("X-Request-Id") or request.state.request_id
    await run_in_threadpool(_check_limits, principal.subject_id, payload.message)
    cached = await run_in_threadpool(_stream_idempotency, principal, payload, idempotency_key)
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    if cached:

        async def cached_events():
            yield _event("status", {"state": "started", "request_id": request_id, "streaming": settings.chat_streaming_mode})
            yield _event("progress", {"stage": "CHECKING_SAFETY", "message_key": "safety", "family": "personal", "follow_up": False})
            if settings.chat_streaming_mode != "complete_only":
                for chunk in validated_answer_chunks(cached.answer or ""):
                    yield _event("token", {"text": chunk})
            yield _event("complete", cached.model_dump(mode="json"))
            yield _event("answer", cached.model_dump(mode="json"))

        return StreamingResponse(cached_events(), media_type="text/event-stream", headers=headers)

    holds_place = _acquire_capacity(payload.message)
    loop = asyncio.get_running_loop()
    events_q: asyncio.Queue = asyncio.Queue()

    def put(kind: str, data: dict) -> None:
        try:
            loop.call_soon_threadsafe(events_q.put_nowait, (kind, data))
        except RuntimeError:
            # The client closed the stream. The turn still finishes and is saved.
            return

    def worker() -> None:
        session = SessionLocal()
        try:
            # Model tokens stay in this buffer. They are not the member's answer.
            emitter = ProgressEmitter(
                callback=lambda event: put("progress", event.model_dump(mode="json")),
                preview_callback=lambda preview: put("preview", preview.model_dump(mode="json")),
                experience_callback=None,
                token_callback=lambda text: None,
            )
            response = ChatService(session, get_registry()).chat(
                principal, payload, request_id, progress=emitter
            )
            _record_usage(principal.subject_id, response)
            request_controls.idempotency_store(
                principal.subject_id, idempotency_key, payload, response
            )
            view = _client_view(response)
            if settings.chat_streaming_mode != "complete_only":
                for chunk in validated_answer_chunks(view.answer or ""):
                    put("token", {"text": chunk})
            put("complete", view.model_dump(mode="json"))
        except CuraError as exc:
            put("error", {"code": exc.code, "message": exc.message})
        except Exception:
            logger.exception("chat_stream_worker_failed request_id=%s", request_id)
            put("error", {"code": "INTERNAL_ERROR", "message": "Something went wrong. Please try again."})
        finally:
            session.close()
            if holds_place:
                chat_capacity.release()

    # Keep a reference so the task finishes (and releases capacity) even if the client leaves.
    task = asyncio.ensure_future(run_in_threadpool(worker))
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)

    async def events():
        yield _event("status", {"state": "started", "request_id": request_id, "streaming": settings.chat_streaming_mode})
        timeout = max(float(settings.request_timeout_seconds) + 10.0, 30.0)
        while True:
            try:
                kind, payload_data = await asyncio.wait_for(events_q.get(), timeout=timeout)
            except asyncio.TimeoutError:
                yield _event("error", {"code": "TIMEOUT", "message": "The request timed out. Please try again."})
                break
            if kind in {"progress", "preview", "experience_block", "token"}:
                yield _event(kind, payload_data)
            elif kind == "complete":
                yield _event("complete", payload_data)
                yield _event("answer", payload_data)
                break
            elif kind == "error":
                yield _event("error", payload_data)
                break

    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


_RUNNING: set[asyncio.Future] = set()


def _stream_idempotency(principal: AuthenticatedPrincipal, payload: ChatRequest, idempotency_key: str | None):
    cached = request_controls.begin_idempotency(principal.subject_id, idempotency_key, payload)
    if cached:
        cached.meta.cache_hit = True
        return _client_view(cached)
    return None


def _stream_prelude(principal: AuthenticatedPrincipal, payload: ChatRequest, idempotency_key: str | None):
    """Blocking checks (Redis) kept off the event loop."""
    _check_limits(principal.subject_id, payload.message)
    return _stream_idempotency(principal, payload, idempotency_key)


def _event(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


compat_router = APIRouter()


@compat_router.post("/cura/chat", response_model=ChatResponse)
def cura_chat(
    payload: ChatRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ChatResponse:
    return chat(payload, request, principal, db, idempotency_key)


@compat_router.post("/cura/chat/stream")
async def cura_chat_stream(
    payload: ChatRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> StreamingResponse:
    return await chat_stream(payload, request, principal, idempotency_key)
