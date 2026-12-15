"""Authoritative retrieval and context build for one planned turn.

Native chat and the inactive graph both call this. It uses the existing ContextBuilder,
MemberSnapshot path and Medical Knowledge Library. It does not generate an answer or
persist a message.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from app.contracts.common import IntentType, KnowledgeScope
from app.contracts.health_context import HealthContext
from app.core import perf
from app.core.config import settings
from app.core.errors import ProviderUnavailableError
from integrations.supershyft.db import DB_PROVIDER_NOT_CALLED
from app.pipeline.context_merger import ContextMerger
from app.pipeline.questionnaire_topics import should_enrich_with_questionnaire

_MY_LAB_ACTION = re.compile(
    r"\b(?:how (?:can|do|should) i|what (?:can|should) i do to|ways? to|tips? to)\b.*\b(?:lower|reduce|raise|"
    r"increase|improve|boost|fix|bring down|get down|get up)\b.*\bmy\b",
    re.I,
)


@dataclass
class TurnContextResult:
    plan: object
    context: HealthContext | None
    medical_hits: list
    general_answer: bool
    questionnaire_enriched: bool
    rewrite_angle: object | None = None
    provider_unavailable_reason: str | None = None
    optional_personal_unavailable: bool = False
    passages: list = field(default_factory=list)


def prepare_retrieval_plan(plan, message: str):
    """Apply the relevance rules that run after routing and before any provider call."""
    from app.pipeline.general_personalization import enforce_general_only_request
    from app.pipeline.context_builder import _with_pattern_keys
    from app.pipeline.lab_parameters import is_lab_key

    plan = enforce_general_only_request(plan, message)
    if (
        plan.intent == IntentType.general_health_question
        and plan.needs_personal_data
        and _MY_LAB_ACTION.search(message or "")
        and any(is_lab_key(key) for key in plan.requested_metrics or [])
    ):
        plan = plan.model_copy(update={
            "intent": IntentType.blood_marker_explanation,
            "knowledge_scope": KnowledgeScope.personal,
            "needs_blood": True,
        })
    if plan.needs_personal_data and plan.requested_metrics:
        widened = _with_pattern_keys(plan.raw_message or message, list(plan.requested_metrics))
        if widened != list(plan.requested_metrics):
            plan = plan.model_copy(update={"requested_metrics": widened})
    enriched = False
    if plan.knowledge_scope == KnowledgeScope.personal and should_enrich_with_questionnaire(
        message,
        personal=True,
        entities=list(dict.fromkeys([*(plan.requested_metrics or []), *([plan.topic] if plan.topic else [])])),
        domains=list(plan.domains or []),
        overall=plan.intent in {IntentType.health_scenario, IntentType.broad_health_summary}
        or "overall_health" in (plan.domains or []),
    ):
        plan = plan.model_copy(update={"needs_questionnaire": True, "needs_lifestyle": True})
        enriched = True
    return plan, enriched


def build_turn_context(
    *,
    builder,
    principal,
    plan,
    message: str,
    db=None,
    document_ids: list[str] | None = None,
    conversation_report_id: str | None = None,
    conversation_state=None,
    conv=None,
    memory=None,
    semantic=None,
    tone=None,
    carrying: bool = False,
    related_codes: list | None = None,
    progress=None,
    request_id: str | None = None,
    started: float | None = None,
) -> TurnContextResult:
    general_only = (
        plan.knowledge_scope == KnowledgeScope.general
        and not plan.needs_personal_data
        and not plan.needs_supershyft
        and not plan.needs_user_uploaded
        and not plan.needs_cross_source
    )
    general_answer = (
        plan.knowledge_scope == KnowledgeScope.general
        and not plan.needs_user_uploaded
        and not plan.needs_cross_source
    )
    optional_unavailable = False
    if general_only:
        if progress is not None:
            from app.contracts.processing import ProcessingStage

            progress.emit(ProcessingStage.checking_medical_evidence, plan=plan)
        context = HealthContext(
            intent=plan.intent,
            answer_depth=plan.answer_depth,
            knowledge_scope=KnowledgeScope.general,
            data_source="general",
            resolved_topic=plan.topic,
            resolved_topic_name=plan.topic_name,
        )
    elif plan.needs_personal_data:
        try:
            if progress is not None:
                progress.mark("retrieval")
                progress.mark("context")
            with perf.stage("context_build"):
                context = builder.build(
                    principal,
                    plan,
                    db=db,
                    document_ids=document_ids or [],
                    conversation_report_id=conversation_report_id,
                    message=message,
                    conversation_state=conversation_state,
                )
            if progress is not None:
                progress.measure("retrieval")
                progress.measure("context")
                if context.personalization or context.health_story:
                    from app.contracts.processing import ProcessingStage

                    progress.emit(ProcessingStage.personalizing, plan=plan)
        except ProviderUnavailableError as exc:
            reason = getattr(exc, "reason", None) or DB_PROVIDER_NOT_CALLED
            logger_warning(request_id, plan, started, reason)
            if plan.general_personalization:
                context = HealthContext(
                    intent=plan.intent,
                    answer_depth=plan.answer_depth,
                    knowledge_scope=KnowledgeScope.general,
                    data_source="general",
                    resolved_topic=plan.topic,
                    resolved_topic_name=plan.topic_name,
                )
                optional_unavailable = True
            else:
                return TurnContextResult(
                    plan=plan,
                    context=None,
                    medical_hits=[],
                    general_answer=general_answer,
                    questionnaire_enriched=False,
                    provider_unavailable_reason=reason,
                )
    else:
        if progress is not None:
            progress.mark("context")
        with perf.stage("context_build"):
            from app.pipeline.intent import BIO_KEYS

            if plan.topic in BIO_KEYS:
                plan.needs_bio_ai = True
                plan.needs_personal_data = True
            context = builder.build(
                principal,
                plan,
                db=db,
                document_ids=document_ids or [],
                conversation_report_id=conversation_report_id,
                message=message,
                conversation_state=conversation_state,
            )
        if progress is not None:
            progress.measure("context")

    medical_hits: list = []
    report_question = bool(
        (getattr(plan, "needs_blood", False) or getattr(plan, "needs_bio_ai", False))
        and getattr(plan, "needs_personal_data", False)
    )
    use_knowledge = (
        getattr(plan, "medical_evidence_required", False) or general_answer
    ) and (settings.report_use_knowledge_base or not report_question)
    library_scope = bool(report_question and not use_knowledge and getattr(plan, "needs_personal_data", False))
    if library_scope:
        use_knowledge = True
    explainer_only = bool(not use_knowledge and report_question and getattr(plan, "needs_bio_ai", False))
    if explainer_only:
        use_knowledge = True
    if use_knowledge:
        with perf.stage("knowledge_lookup"):
            from app.biomarkers.medical_registry import canonical_key, chat_passages, related_ids
            from app.pipeline.evidence_inventory import requested_marker_keys
            from app.pipeline.lab_parameters import FAMILY_QUERY_KEYS

            keys = list(requested_marker_keys(message))
            organ_function = bool(re.search(
                r"\b(?:what|how) (?:does|do)\b.{0,80}\b(?:do|work|works|function|functions)\b|\binside (?:my|the|your) body\b",
                message or "",
                re.I,
            )) and not re.search(
                r"\b(?:result|results|report|reports|score|scores|level|levels|value|values|reading|readings)\b",
                message or "",
                re.I,
            )
            named_markers = [key for key in keys if key not in FAMILY_QUERY_KEYS]
            organ_only = organ_function and not named_markers
            if organ_only:
                keys = []
            else:
                if organ_function:
                    keys = named_markers
                topic_key = getattr(plan, "topic", None)
                if topic_key and topic_key not in keys and not (organ_function and topic_key not in named_markers):
                    keys.insert(0, topic_key)
            from app.pipeline.age_terms import asks_metabolic_age

            if not organ_only and asks_metabolic_age(message) and "metabolic_age" not in keys:
                keys.insert(0, "metabolic_age")
            if not organ_only:
                keys += [getattr(r, "code", None) for r in (context.bio_ai_risks or []) if getattr(r, "code", None) and not keys][:2]
            if not keys and not organ_only:
                keys = [k for k in [*(context.requested_entity_codes or []), *(context.display_entity_codes or [])] if k][:3]
            if not keys and not organ_only:
                keys = [
                    m.key for m in (context.markers or [])
                    if getattr(m, "flag", None) is not None and str(getattr(m.flag, "value", m.flag)) in {"low", "high"} and m.value is not None
                ][:3]
            food_question = bool(re.search(r"\b(eat|diet|food|foods|nutrition|meal|meals)\b", (message or "").lower()))
            for key in ([] if food_question or organ_only else list(keys)):
                for other in related_ids(key)[:4]:
                    if other not in keys:
                        keys.append(other)
            sides = {}
            for m in context.markers or []:
                flag = str(getattr(m.flag, "value", m.flag))
                if flag in {"low", "high", "normal"} and m.value is not None:
                    sides[canonical_key(m.key) or m.key] = flag
            for risk in context.bio_ai_risks or []:
                code = getattr(risk, "code", None)
                status = getattr(risk, "status", None)
                if code and status:
                    sides[canonical_key(code) or code] = str(status)
            from app.pipeline.age_terms import asks_metabolic_age

            if asks_metabolic_age(message):
                from app.biomarkers.metabolic_age_insight import build_metabolic_age_insight

                insight = build_metabolic_age_insight(
                    actual_age=context.profile_age,
                    metabolic_age=context.metabolic_age,
                    assessed_on=context.bio_report_date,
                )
                if insight is not None:
                    sides["metabolic_age"] = insight.direction
            context.medical_passages = chat_passages(message, keys[:8], sides)
        if principal is not None:
            ContextMerger().merge_into(context, plan, principal.subject_id)
    messages = getattr(conv, "messages", None) or []
    context.recent_user_messages = [
        m.content for m in sorted(messages, key=lambda m: (m.created_at or m.id, m.id))
        if m.role == "user"
    ][-4:]
    context.conversation_turn = conversation_state.turn_type.value if conversation_state else None
    if tone is not None:
        context.user_tone = tone.tone
    rewrite_angle = None
    if tone is not None and tone.wants_rewrite and memory is not None:
        from app.pipeline.tone_signals import pick_angle

        previous_answer = memory.last_assistant_message(conv)
        if previous_answer:
            context.rewrite_previous_answer = re.sub(r"\s+", " ", previous_answer.replace('"', "'")).strip()[:1400]
            rewrite_angle = pick_angle(conversation_state.explanations_tried)
            context.rewrite_angle = rewrite_angle
    if semantic is not None:
        context.semantic_plan = semantic.model_dump(mode="json") | {
            "markers": semantic.markers,
            "bio_ai": semantic.bio_ai,
            "concepts": semantic.concepts,
            "domains": semantic.domains,
            "conversation_markers": [
                k for k in (plan.conversation_entities or []) if k not in set(plan.display_entities or [])
            ] if carrying else [],
            "related_markers": list(related_codes or []),
        }
    passages = list(getattr(context, "medical_passages", None) or [])
    return TurnContextResult(
        plan=plan,
        context=context,
        medical_hits=medical_hits,
        general_answer=general_answer,
        questionnaire_enriched=False,
        rewrite_angle=rewrite_angle,
        optional_personal_unavailable=optional_unavailable,
        passages=passages,
    )


def logger_warning(request_id, plan, started, reason) -> None:
    import logging

    latency_ms = int((time.perf_counter() - started) * 1000) if started else 0
    logging.getLogger("cura.pipeline").warning(
        "supershyft_db operation=health_context status=unavailable "
        "request_id=%s intent=%s latency_ms=%s error=%s reason=%s invoked=true",
        request_id,
        plan.intent.value,
        latency_ms,
        "provider_unavailable",
        reason,
    )


def context_fingerprint(context: HealthContext | None) -> dict:
    """Comparable facts for native and graph parity. Not a second context model."""
    if context is None:
        return {"missing": True}
    markers = []
    for marker in context.markers or []:
        markers.append({
            "key": marker.key,
            "value": marker.value,
            "unit": getattr(marker, "unit", None),
            "flag": str(getattr(getattr(marker, "flag", None), "value", getattr(marker, "flag", None))),
            "report_id": getattr(marker, "report_id", None),
            "date": str(getattr(marker, "report_date", None) or getattr(marker, "observed_at", None) or ""),
        })
    risks = []
    for risk in context.bio_ai_risks or []:
        risks.append({
            "code": getattr(risk, "code", None),
            "score": getattr(risk, "score", None),
            "date": str(getattr(risk, "report_date", None) or ""),
            "report_id": getattr(risk, "report_id", None),
        })
    notes = []
    lifestyle = getattr(context, "lifestyle", None)
    if lifestyle is not None:
        for note in getattr(lifestyle, "notes", None) or []:
            notes.append(str(note))
    passages = []
    for passage in getattr(context, "medical_passages", None) or []:
        if isinstance(passage, dict):
            passages.append(str(passage.get("id") or passage.get("content_id") or passage.get("heading") or ""))
        elif isinstance(passage, str):
            passages.append(passage[:80])
        else:
            passages.append(str(getattr(passage, "content_id", None) or getattr(passage, "id", None) or ""))
    return {
        "scope": getattr(getattr(context, "knowledge_scope", None), "value", None),
        "markers": markers,
        "risks": risks,
        "lifestyle_notes": notes,
        "passages": passages,
        "missing": [getattr(item, "reason", None) for item in (context.missing or [])],
    }
