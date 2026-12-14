"""Loads both reports once from the existing providers and returns the unified views."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.auth.models import AuthenticatedPrincipal
from app.biomarkers.overview import build_body_system_overview
from app.biomarkers.risk_overview import build_risk_overview
from app.biomarkers.unified_overview import build_category_detail, build_unified_overview, gather, prepare
from app.contracts.common import IntentType, KnowledgeScope
from app.contracts.query import QueryPlan
from app.core.config import settings
from app.core.errors import ProviderUnavailableError
from app.health_explanation.category_guidance import category_guidance
from app.health_explanation.category_story import build_story, load_profile
from app.pipeline.unified_wording import model_wording
from app.providers.registry import ProviderRegistry

logger = logging.getLogger("cura.unified")


def _load(principal: AuthenticatedPrincipal, registry: ProviderRegistry):
    blood = bio = None
    try:
        reports = registry.blood.query(principal, QueryPlan(intent=IntentType.latest_result, history=True, knowledge_scope=KnowledgeScope.personal, needs_blood=True)) or []
        blood = build_body_system_overview(reports)
    except ProviderUnavailableError:
        logger.warning("unified blood_unavailable")
    try:
        reports = registry.bio_ai.query(principal, QueryPlan(intent=IntentType.bio_ai_score, needs_bio_ai=True, history=True, knowledge_scope=KnowledgeScope.personal)) or []
        bio = build_risk_overview(reports)
    except ProviderUnavailableError:
        logger.warning("unified bio_unavailable")
    return blood, bio


def _context(principal, registry, db) -> list[str]:
    """Plain lines about the member that may shape advice: diet, habits, conditions, allergies."""
    try:
        from app.pipeline.health_snapshot import build_personal_health_snapshot

        profile = build_personal_health_snapshot(principal, registry, db=db).profile
    except Exception:  # noqa: BLE001 - context is a bonus, never a reason to fail the screen
        return []
    if profile is None:
        return []
    lines: list[str] = []
    for group in (profile.dietary_preferences, profile.lifestyle, profile.relevant_conditions, profile.allergies):
        lines.extend(f.fact for f in group[:3] if f.fact)
    return lines[:10]


def _wording(principal, registry, db, blood, bio):
    if not _can_use_model(principal, db):
        return None
    cards, parts, prov = prepare(blood, bio)
    if not cards:
        return None
    return model_wording(principal.subject_id, cards, parts, prov, _context(principal, registry, db))


def _can_use_model(principal: AuthenticatedPrincipal, db: Session | None) -> bool:
    return settings.enable_llm


def build_overview(principal: AuthenticatedPrincipal, registry: ProviderRegistry, db: Session | None = None, *, with_wording: bool = True):
    blood, bio = _load(principal, registry)
    wording = _wording(principal, registry, db, blood, bio) if with_wording else None
    return build_unified_overview(blood, bio, wording)


def unified_overview(principal: AuthenticatedPrincipal, registry: ProviderRegistry, db: Session | None = None):
    import time

    from app.contracts.unified_health import UnifiedOverview
    from app.pipeline.overview_cache import publish_overview, read_current_overview

    cached = read_current_overview(principal.subject_id)
    if cached:
        return UnifiedOverview.model_validate(cached)
    started = time.time()
    overview = build_overview(principal, registry, db, with_wording=False)
    try:
        publish_overview(principal.subject_id, overview.model_dump(mode="json"), started)
    except Exception:
        logger.warning("overview_cache status=write_failed")
    return overview


def build_category(principal: AuthenticatedPrincipal, registry: ProviderRegistry, category_id: str, db: Session | None = None, *, allow_model: bool | None = None):
    blood, bio = _load(principal, registry)
    detail = build_category_detail(category_id, blood, bio)
    if detail is None:
        return None
    entities = [
        row.cura_key or row.canonical_id for row in (blood.results if blood else [])
        if row.system_id == category_id and (row.cura_key or row.canonical_id)
    ]
    entities.extend(f.id.removeprefix("risk:") for f in detail.findings if f.source_type == "predicted_risk")
    profile = load_profile(principal, registry, entities)
    use_model = settings.enable_llm if allow_model is None else bool(allow_model)
    detail.story = build_story(detail, profile, principal.subject_id, allow_model=use_model)
    detail.guidance = category_guidance(detail, profile, principal.subject_id, allow_model=use_model)
    return detail


def unified_category(principal: AuthenticatedPrincipal, registry: ProviderRegistry, category_id: str, db: Session | None = None):
    from app.contracts.unified_health import CategoryDetail
    from app.pipeline.overview_cache import read_payload, schedule_overview_precompute, system_key

    cached = read_payload(system_key(principal.subject_id, category_id))
    if cached:
        return CategoryDetail.model_validate(cached)
    schedule_overview_precompute(principal, registry)
    return build_category(principal, registry, category_id, db, allow_model=False)


def unified_finding(principal: AuthenticatedPrincipal, registry: ProviderRegistry, finding_id: str):
    blood, bio = _load(principal, registry)
    for parts in gather(blood, bio).values():
        for finding in (*parts.measured, *parts.risks):
            if finding.id == finding_id:
                return finding
    return None
