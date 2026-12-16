"""Deterministic welcome questions. No answer-model call."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass

from app.pipeline.starters import GENERAL_POOL, HealthSnapshot

logger = logging.getLogger("cura.suggestions")

_PREFERRED = ("hba1c", "ldl", "hdl", "triglycerides", "vitamin_d", "tsh", "vitamin_b12", "glucose")
_SENSITIVE = (
    "hiv", "pregnancy", "cancer", "tumor", "tumour", "suicid", "self-harm", "sexual", "std", "sti",
    "abuse", "chest pain", "medication", "dose", "overdose", "panic", "depress",
)
_LIPIDS = {"ldl", "hdl", "triglycerides", "cholesterol", "non_hdl"}
_ELEVATED_BIO = {"increased", "high", "very high", "attention", "raised", "moderate", "moderate risk"}


@dataclass(frozen=True)
class Suggestion:
    id: str
    text: str
    category: str
    context_ref: dict | None = None


def _rotate(items: list[Suggestion], salt: str) -> list[Suggestion]:
    if len(items) < 2:
        return items
    start = int(hashlib.sha256(salt.encode()).hexdigest()[:8], 16) % len(items)
    return items[start:] + items[:start]


def _flag(marker) -> str:
    return str(getattr(marker.flag, "value", marker.flag) or "").lower()


def _sensitive(text: str) -> bool:
    blob = (text or "").lower()
    return any(token in blob for token in _SENSITIVE)


def _distance(marker) -> float:
    value = getattr(marker, "value", None)
    low = getattr(marker, "reference_low", None)
    high = getattr(marker, "reference_high", None)
    try:
        if value is None:
            return 0.0
        if high not in (None, 0) and value > high:
            return (value - high) / abs(high)
        if low not in (None, 0) and value < low:
            return (low - value) / abs(low)
    except (TypeError, ZeroDivisionError):
        return 0.0
    return 0.0


def _ranked_markers(snap: HealthSnapshot):
    markers = [m for m in snap.markers or [] if getattr(m, "key", None) and not _sensitive(f"{m.key} {m.name}")]
    flagged = [m for m in markers if _flag(m) in {"low", "high", "critical"}]
    flagged.sort(key=lambda m: (-_distance(m), _PREFERRED.index(m.key) if m.key in _PREFERRED else 50))
    rest = [m for m in markers if m not in flagged]
    rest.sort(key=lambda m: (_PREFERRED.index(m.key) if m.key in _PREFERRED else 50, m.name or ""))
    return flagged, rest


def _bio_elevated(risk) -> bool:
    """Use the report's own classification. A bare score is not a universal cutoff."""
    status = (risk.status or "").lower()
    if any(token in status for token in ("healthy", "normal", "low risk", "very low")):
        return False
    return any(token in status for token in _ELEVATED_BIO)


_FRIENDLY = {
    "hdl": "HDL",
    "ldl": "LDL",
    "hba1c": "HbA1c",
    "vitamin_b12": "vitamin B12",
    "vitamin_d": "vitamin D",
    "tsh": "TSH",
    "triglycerides": "triglycerides",
    "glucose": "blood sugar",
    "fasting_blood_glucose": "fasting blood sugar",
}


def _display_name(marker) -> str:
    key = getattr(marker, "key", "") or ""
    if key in _FRIENDLY:
        return _FRIENDLY[key]
    raw = (getattr(marker, "name", None) or key or "result").replace("_", " ")
    cleaned = re.sub(r"\bdirect\b", "", raw, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:1].lower() + cleaned[1:] if cleaned else "result"


def _marker_ref(marker, snap: HealthSnapshot | None = None) -> dict:
    ref = {
        "type": "blood_marker",
        "source": "supershyft",
        "marker_key": marker.key,
        "entry_point": "landing",
    }
    version = getattr(snap, "snapshot_version", None)
    if version:
        ref["snapshot_version"] = version
    return ref


def _bio_ref(risk, snap: HealthSnapshot | None = None) -> dict:
    ref = {
        "type": "bio_ai_risk",
        "source": "supershyft",
        "code": risk.code,
        "entry_point": "landing",
    }
    version = getattr(snap, "snapshot_version", None)
    if version:
        ref["snapshot_version"] = version
    return ref


def candidates_for(snap: HealthSnapshot) -> list[Suggestion]:
    rows: list[Suggestion] = []
    flagged, rest = _ranked_markers(snap)
    topics = set(getattr(snap, "lifestyle_topics", set()) or [])
    by_key = {m.key: m for m in [*flagged, *rest]}

    if flagged:
        marker = flagged[0]
        rows.append(
            Suggestion(
                f"marker.{marker.key}.body",
                f"What does my {_flag(marker)} {_display_name(marker)} mean for my body?",
                "finding",
                _marker_ref(marker, snap),
            )
        )
    elif snap.has_blood:
        rows.append(Suggestion("blood.overview", "What do my latest blood results tell me about my health?", "finding"))

    lipid = next((by_key[key] for key in ("hdl", "ldl", "triglycerides") if key in by_key), None)
    if lipid and (snap.has_nutrition or "diet" in topics):
        rows.append(
            Suggestion(
                f"life.diet.{lipid.key}",
                f"How can my eating habits support healthy {_display_name(lipid)}?",
                "lifestyle",
                _marker_ref(lipid, snap),
            )
        )
    elif snap.has_nutrition or "diet" in topics:
        rows.append(Suggestion("life.nutrition", "How can my eating habits support my current health?", "lifestyle"))

    if "sleep" in topics and ("hba1c" in by_key or "glucose" in by_key or "fasting_blood_glucose" in by_key):
        rows.append(Suggestion("life.sleep.sugar", "How is my sleep related to my blood sugar?", "lifestyle"))
    elif "sleep" in topics:
        rows.append(Suggestion("life.sleep", "How is my sleep related to my overall health?", "lifestyle"))

    if "activity" in topics:
        cardiac = next((r for r in snap.bio_risks or [] if r.code == "cardiac_health"), None)
        if cardiac and not _bio_elevated(cardiac):
            rows.append(
                Suggestion(
                    "life.activity.heart",
                    "Which of my current habits are supporting my heart health?",
                    "lifestyle",
                    _bio_ref(cardiac, snap),
                )
            )
        else:
            rows.append(Suggestion("life.activity", "How are my daily habits related to my activity level?", "lifestyle"))

    lipid_history = [key for key in _LIPIDS if (snap.marker_history or {}).get(key, 0) >= 2]
    if lipid_history:
        rows.append(Suggestion("blood.trend.lipids", "What changes have occurred in my cholesterol results?", "trend"))
    else:
        trend = [key for key, count in (snap.marker_history or {}).items() if count >= 2]
        if trend:
            marker = by_key.get(trend[0])
            name = _display_name(marker) if marker else trend[0].replace("_", " ")
            rows.append(Suggestion(f"blood.trend.{trend[0]}", f"What changes have occurred in my {name} results?", "trend"))

    risks = [r for r in snap.bio_risks or [] if r.code and not _sensitive(f"{r.code} {r.name}")]
    risks.sort(key=lambda r: (0 if _bio_elevated(r) else 1, r.name or r.code))
    oxidative = next((r for r in risks if "oxidative" in (r.code or "") or "oxidative" in (r.name or "").lower()), None)
    if oxidative:
        rows.append(
            Suggestion(
                "bio.oxidative.habits",
                "How are my daily habits related to oxidative stress?",
                "bio_ai",
                _bio_ref(oxidative, snap),
            )
        )
    notable_bio = next((r for r in risks if _bio_elevated(r) and r is not oxidative), None) or (None if oxidative else (risks[0] if risks else None))
    if notable_bio:
        rows.append(
            Suggestion(
                f"bio.{notable_bio.code}.mean",
                f"What does my {notable_bio.name} assessment mean?",
                "bio_ai",
                _bio_ref(notable_bio, snap),
            )
        )
    elif snap.has_bio:
        rows.append(Suggestion("bio.overview", "What do my Bio-AI assessments mean?", "bio_ai"))

    age = getattr(snap, "metabolic_age", None)
    years = getattr(snap, "age_years", None)
    try:
        if age is not None and years is not None and float(age) < float(years):
            rows.append(
                Suggestion("bio.metabolic_age.lower", "Why is my metabolic age lower than my actual age?", "bio_ai")
            )
    except (TypeError, ValueError):
        pass

    topic = getattr(snap, "recent_topic", None)
    if topic and not _sensitive(topic):
        label = topic[5:] if topic.lower().startswith("your ") else topic
        words = label.split()
        if words and not re.match(r"^(give|please|try|keep|pay|consider|focus)\b", label, re.I) and len(words) <= 4:
            rows.append(Suggestion("conversation.continue", f"What else should I know about my {label}?", "continue"))

    if snap.has_questionnaire and not snap.has_blood and not snap.has_bio:
        rows.append(Suggestion("life.habits", "What do my daily habits suggest about my health?", "lifestyle"))

    for key, text in GENERAL_POOL:
        rows.append(Suggestion(f"general.{key}", text, "general_education"))
    return rows


def _journey_suggestions(snap: HealthSnapshot, avoid: set[str], limit: int) -> list[Suggestion]:
    """Opening questions from the member's own findings (followup_generator), most important first."""
    if not (snap.has_blood or snap.has_bio):
        return []
    from app.pipeline.followup_generator import build_brief, select_followups, stage_of

    from app.contracts.blood import BloodMarker

    markers = []
    for m in snap.markers or []:
        try:
            markers.append(m if isinstance(m, BloodMarker) else BloodMarker(
                id=str(getattr(m, "id", "") or getattr(m, "key", "")), key=getattr(m, "key", ""),
                name=getattr(m, "name", "") or getattr(m, "key", ""), value=getattr(m, "value", None),
                unit=getattr(m, "unit", None), flag=getattr(m, "flag", "unknown"),
            ))
        except ValueError:
            continue
    brief = build_brief(
        markers=markers,
        risks=list(snap.bio_risks or []),
        history_keys={key for key, count in (snap.marker_history or {}).items() if count >= 2},
    )
    out: list[Suggestion] = []
    for text in select_followups(brief, current_question=None, count=limit + 2):
        sid = "journey." + hashlib.sha256(text.lower().encode()).hexdigest()[:10]
        if sid in avoid:
            continue
        out.append(Suggestion(sid, text, f"journey_{stage_of(text) or 'start'}"))
    return out[:limit]


_RANK = {
    "finding": 100,
    "bio_ai": 80,
    "lifestyle": 70,
    "trend": 60,
    "continue": 40,
    "general_education": 0,
}


def _rank(item: Suggestion) -> int:
    if item.category.startswith("journey"):
        return 20
    return _RANK.get(item.category, 10)


def _allowed(item: Suggestion) -> bool:
    from app.pipeline.safety import match_safety_category, medication_question

    if _sensitive(item.text) or medication_question(item.text):
        return False
    return match_safety_category(item.text)[0] not in {"medication_misuse", "self_harm", "emergency", "prompt_injection"}


def choose_suggestions(
    snap: HealthSnapshot,
    *,
    avoid_ids: set[str] | None = None,
    salt: str = "",
    limit: int = 4,
) -> list[Suggestion]:
    started = time.perf_counter()
    avoid = avoid_ids or set()
    pool = candidates_for(snap)
    fresh = [item for item in pool if item.id not in avoid]
    fallback = not fresh
    source = sorted(fresh or pool, key=lambda item: (-_rank(item), item.id))
    picked: list[Suggestion] = []
    seen: set[str] = set()
    used_categories: set[str] = set()

    def take(item: Suggestion, *, diverse: bool) -> None:
        if len(picked) >= limit or item.id in seen or not _allowed(item):
            return
        if diverse and item.category in used_categories:
            return
        picked.append(item)
        seen.add(item.id)
        used_categories.add(item.category)

    for item in source:
        if item.category == "general_education":
            continue
        take(item, diverse=True)
    for item in source:
        if item.category == "general_education":
            continue
        take(item, diverse=False)
    for item in source:
        take(item, diverse=False)
    elapsed = int((time.perf_counter() - started) * 1000)
    logger.info(
        "suggestion_generated latency_ms=%s candidates=%s selected=%s fallback=%s",
        elapsed,
        len(pool),
        len(picked),
        int(fallback),
    )
    return picked[:limit]


def suggestions_from_json(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [item for item in data if isinstance(item, dict) and item.get("text")]


def recent_suggestion_ids(db, subject_id: str) -> set[str]:
    from sqlalchemy import select

    from app.db.models import Conversation

    rows = db.scalars(
        select(Conversation.suggestions_json)
        .where(Conversation.subject_id == subject_id, Conversation.suggestions_json.is_not(None))
        .order_by(Conversation.created_at.desc())
        .limit(6)
    )
    found: set[str] = set()
    for raw in rows:
        for item in suggestions_from_json(raw):
            if item.get("id"):
                found.add(item["id"])
    return found


def assign_suggestions(conv, principal, registry, db) -> list[dict]:
    """Write a snapshot once. A second call for the same conversation returns the saved set."""
    existing = suggestions_from_json(getattr(conv, "suggestions_json", None))
    if existing:
        return existing
    from app.pipeline.starters import collect_snapshot

    snap = collect_snapshot(principal, registry)
    chosen = choose_suggestions(snap, avoid_ids=recent_suggestion_ids(db, conv.subject_id), salt=conv.id)
    payload = [
        {"id": item.id, "text": item.text, "category": item.category, "context_ref": item.context_ref}
        for item in chosen
    ]
    conv.suggestions_json = json.dumps(payload)
    db.commit()
    return payload

