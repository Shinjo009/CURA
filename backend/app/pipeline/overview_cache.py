"""Precomputed overview screens. The chat path still builds answers; these keys only hold UI payloads."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time

from app.core.request_controls import request_controls

logger = logging.getLogger("cura.overview_cache")

TTL_SECONDS = 600


def _subject(subject_id: str) -> str:
    return hashlib.sha256(subject_id.encode()).hexdigest()[:24]


def _library() -> str:
    from app.biomarkers.medical_registry import library_revision

    return library_revision()


def overview_key(subject_id: str) -> str:
    return f"user:{_subject(subject_id)}:cura:overview:{_library()}"


def _current_key(subject_id: str) -> str:
    return f"user:{_subject(subject_id)}:cura:overview-current:{_library()}"


def system_key(subject_id: str, system_slug: str) -> str:
    return f"user:{_subject(subject_id)}:cura:system:{system_slug}:{_library()}"


def read_payload(key: str):
    raw = request_controls._get(key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def write_payload(key: str, payload) -> None:
    body = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    request_controls._set(key, body, TTL_SECONDS)


def publish_overview(subject_id: str, payload: dict, started_at: float) -> None:
    """Store one member's overview. A build that started earlier cannot replace a later one."""
    provenance = payload.get("provenance") if isinstance(payload.get("provenance"), dict) else {}
    fingerprint = f"{provenance.get('blood_report_id')}|{provenance.get('bio_ai_report_id')}"
    data_key = f"{overview_key(subject_id)}:{hashlib.sha256(fingerprint.encode()).hexdigest()[:16]}"
    write_payload(data_key, payload)
    raw = request_controls._get(_current_key(subject_id))
    current = json.loads(raw) if raw else None
    if isinstance(current, dict) and float(current.get("started_at") or 0) > started_at:
        logger.info("overview_cache status=stale_write_skipped")
        return
    request_controls._set(
        _current_key(subject_id),
        json.dumps({"data_key": data_key, "started_at": started_at}),
        TTL_SECONDS,
    )


def read_current_overview(subject_id: str):
    raw = request_controls._get(_current_key(subject_id))
    if not raw:
        return None
    try:
        pointer = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(pointer, dict) or not pointer.get("data_key"):
        return None
    return read_payload(pointer["data_key"])


def invalidate_overview(subject_id: str) -> None:
    try:
        request_controls._delete(_current_key(subject_id))
    except Exception:
        logger.warning("overview_cache status=invalidate_failed")


def schedule_overview_precompute(principal, registry) -> None:
    threading.Thread(
        target=_precompute,
        args=(principal, registry),
        name="cura-overview-precompute",
        daemon=True,
    ).start()


def _precompute(principal, registry) -> None:
    from app.db.session import SessionLocal
    from app.pipeline.unified_service import build_category, build_overview

    db = SessionLocal()
    try:
        started = time.time()
        overview = build_overview(principal, registry, db, with_wording=False)
        publish_overview(principal.subject_id, overview.model_dump(mode="json"), started)
        for card in overview.categories or []:
            detail = build_category(principal, registry, card.id, db, allow_model=False)
            if detail is not None:
                write_payload(system_key(principal.subject_id, card.id), detail.model_dump(mode="json"))
    except Exception:
        logger.warning("overview_precompute status=failed", exc_info=True)
    finally:
        db.close()
