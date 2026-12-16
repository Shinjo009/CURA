from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from app.auth.models import AuthenticatedPrincipal
from app.contracts.common import IntentType, KnowledgeScope
from app.contracts.query import QueryPlan
from app.contracts.starters import StarterQuestion, StarterQuestionSet
from app.core.errors import ProviderUnavailableError
from app.providers.registry import ProviderRegistry

_STARTER_CACHE: dict[str, tuple[str, StarterQuestionSet]] = {}


GENERAL_POOL: list[tuple[str, str]] = [
    ("vitamin_d", "What is Vitamin D and why is it important?"),
    ("hba1c", "What does HbA1c measure?"),
    ("ldl", "What causes high LDL?"),
    ("hdl", "What is the difference between HDL and LDL?"),
    ("blood_pressure", "What causes high blood pressure?"),
    ("thyroid", "How does the thyroid work?"),
    ("insulin", "What is insulin resistance?"),
    ("b12", "Why is Vitamin B12 important?"),
    ("crp", "What does CRP measure?"),
    ("liver", "What is fatty liver?"),
    ("kidney", "What do kidney function tests look at?"),
    ("heart", "What is heart health in general terms?"),
    ("metabolic", "What is metabolic age?"),
]

@dataclass
class HealthSnapshot:
    available: bool = False
    markers: list = field(default_factory=list)
    marker_history: dict[str, int] = field(default_factory=dict)
    bio_risks: list = field(default_factory=list)
    has_nutrition: bool = False
    has_blood: bool = False
    has_bio: bool = False
    has_questionnaire: bool = False
    lifestyle_topics: set[str] = field(default_factory=set)
    latest_report_at: object | None = None
    metabolic_age: float | None = None
    age_years: float | None = None
    recent_topic: str | None = None
    snapshot_version: str | None = None


def collect_snapshot(principal: AuthenticatedPrincipal, registry: ProviderRegistry) -> HealthSnapshot:
    snap = HealthSnapshot(available=True)
    blood_plan = QueryPlan(
        intent=IntentType.latest_result,
        needs_blood=True,
        history=False,
        time_operation="latest_marker",
        knowledge_scope=KnowledgeScope.personal,
    )
    bio_plan = QueryPlan(
        intent=IntentType.bio_ai_score,
        needs_bio_ai=True,
        history=False,
        time_operation="latest_marker",
        knowledge_scope=KnowledgeScope.personal,
    )
    life_plan = QueryPlan(
        intent=IntentType.broad_health_summary,
        needs_lifestyle=True,
        knowledge_scope=KnowledgeScope.personal,
    )
    try:
        reports = registry.blood.query(principal, blood_plan) or []
    except ProviderUnavailableError:
        reports = []
        snap.available = False
    except Exception:
        reports = []
    try:
        bio = registry.bio_ai.query(principal, bio_plan) or []
    except ProviderUnavailableError:
        bio = []
        if not reports:
            snap.available = False
    except Exception:
        bio = []
    try:
        life = registry.lifestyle.query(principal, life_plan)
    except Exception:
        life = None

    ordered = sorted(reports, key=lambda r: (r.report_date, r.report_id))
    if ordered:
        snap.has_blood = True
        latest = ordered[-1]
        snap.markers = [m for m in latest.markers if m.value is not None]
        counts: dict[str, int] = {}
        for report in ordered:
            seen = {m.key for m in report.markers if m.value is not None}
            for key in seen:
                counts[key] = counts.get(key, 0) + 1
        snap.marker_history = counts
    if bio:
        snap.has_bio = True
        latest_bio = sorted(bio, key=lambda r: (r.report_date, r.report_id))[-1]
        snap.bio_risks = list(latest_bio.risks or [])
        snap.metabolic_age = getattr(latest_bio, "metabolic_age", None)
    if life and life.notes:
        blob = " ".join(life.notes).lower()
        if "diet" in blob or "nutrition" in blob:
            snap.has_nutrition = True
            snap.lifestyle_topics.add("diet")
        if "sleep" in blob:
            snap.lifestyle_topics.add("sleep")
        if "activity" in blob or "exercise" in blob:
            snap.lifestyle_topics.add("activity")
    try:
        provider = getattr(registry, "questionnaires", None)
        if provider is not None:
            instances = provider.query(
                principal,
                QueryPlan(
                    intent=IntentType.questionnaire_lookup,
                    needs_questionnaire=True,
                    knowledge_scope=KnowledgeScope.personal,
                ),
            ) or []
            snap.has_questionnaire = any(item.answers for item in instances)
    except Exception:
        snap.has_questionnaire = False
    return snap


def _personal_from_snapshot(snap: HealthSnapshot, *, avoid_ids: set[str] | None = None, salt: str = "") -> list[StarterQuestion]:
    from app.pipeline.suggestion_engine import choose_suggestions

    chosen = choose_suggestions(snap, avoid_ids=avoid_ids, salt=salt, limit=4)
    out: list[StarterQuestion] = []
    for item in chosen:
        if item.category == "general_education":
            continue
        out.append(
            StarterQuestion(
                text=item.text,
                knowledge_scope="personal",
                category=item.category,
                context_ref=item.context_ref,
            )
        )
    return out[:4]


def _general_questions(seed: str, avoid: set[str], count: int) -> list[StarterQuestion]:
    digest = hashlib.sha256(seed.encode()).hexdigest()
    start = int(digest[:8], 16) % len(GENERAL_POOL)
    ordered = GENERAL_POOL[start:] + GENERAL_POOL[:start]
    out: list[StarterQuestion] = []
    for key, _en in ordered:
        if key in avoid and len(out) + (count - len(out)) > 0 and any(k not in avoid for k, _ in ordered):
            if key in avoid:
                continue
        text = _en
        out.append(
            StarterQuestion(
                text=text,
                knowledge_scope="general",
                category="general_education",
            )
        )
        if len(out) >= count:
            break
    if len(out) < count:
        for key, _en in ordered:
            text = _en
            if any(q.text == text for q in out):
                continue
            out.append(
                StarterQuestion(text=text, knowledge_scope="general", category="general_education")
            )
            if len(out) >= count:
                break
    return out[:count]


def _snapshot_salt(principal: AuthenticatedPrincipal, snap: HealthSnapshot) -> str:
    parts = [str(principal.subject_id)]
    parts.extend(f"{m.key}:{m.value}:{getattr(m.flag, 'value', m.flag)}" for m in snap.markers)
    parts.extend(f"{r.code}:{r.score}:{r.status}" for r in snap.bio_risks)
    parts.extend(sorted(snap.lifestyle_topics))
    if snap.recent_topic:
        parts.append(snap.recent_topic)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def build_starters(
    principal: AuthenticatedPrincipal,
    registry: ProviderRegistry,
    language: str | None = None,  # ignored; starters are English
    *,
    snapshot: HealthSnapshot | None = None,
    profile_available: bool = True,
    avoid_ids: set[str] | None = None,
) -> StarterQuestionSet:
    if not profile_available:
        generals = _general_questions(str(principal.subject_id) + ":down", set(), 4)
        return StarterQuestionSet(personal=[], general=generals, personal_unavailable=True)

    snap = snapshot if snapshot is not None else collect_snapshot(principal, registry)
    if not snap.available and not snap.has_blood and not snap.has_bio and not snap.has_questionnaire:
        generals = _general_questions(str(principal.subject_id) + ":empty", set(), 4)
        return StarterQuestionSet(personal=[], general=generals, personal_unavailable=True)

    salt = _snapshot_salt(principal, snap)
    snap.snapshot_version = salt
    cache_key = f"{principal.subject_id}:{salt}:{','.join(sorted(avoid_ids or []))}"
    cached = _STARTER_CACHE.get(cache_key)
    if cached is not None:
        return cached[1]
    personal = _personal_from_snapshot(snap, avoid_ids=avoid_ids, salt=salt)
    avoid_keys = {m.key for m in snap.markers}
    extra = max(0, 4 - len(personal))
    generals = _general_questions(str(principal.subject_id) + salt, avoid_keys, extra)
    result = StarterQuestionSet(
        personal=personal,
        general=generals,
        personal_unavailable=len(personal) == 0,
    )
    _STARTER_CACHE[cache_key] = (salt, result)
    if len(_STARTER_CACHE) > 200:
        _STARTER_CACHE.pop(next(iter(_STARTER_CACHE)))
    return result
