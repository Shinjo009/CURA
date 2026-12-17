"""Shared clinical validation and response preparation.

Native chat and the inactive graph both call this. It does not write messages.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("cura.pipeline")


@dataclass
class PreparedResponse:
    answer: str
    suggestions: list
    presentation: object
    flags: list
    grounding_flags: list
    escalation: object
    recommendation_flags: list
    approved_recommendations: list
    testing_option: object
    turn_experience: object
    safe_mode: bool
    reply_language: object
    response_language: object
    experience: object
    safety_caution: object


def prepare_validated_response(
    service,
    *,
    payload,
    plan,
    context,
    answer,
    llm_result,
    llm_called,
    pre_safety,
    conv,
    conv_state,
    tone,
    rewrite_angle,
    principal,
    eval_turn,
    reasoned,
    medical_hits=None,
    request_id=None,
) -> PreparedResponse:
    import re

    from app.contracts.common import KnowledgeScope
    from app.contracts.followup import FollowUpSuggestion
    from app.contracts.processing import ProcessingStage
    from app.core import perf
    from app.core.config import settings
    from app.pipeline.conversation_experience import build_experience_plan
    from app.pipeline.followup_generator import (
        accepted_follow_ups,
        is_member_question,
        offers_follow_ups,
        on_topic,
        stays_on_asked_topic,
    )
    from app.pipeline.micro_insights import compose_micro_insight
    from app.llm.structured import looks_like_structured_json, public_answer_text
    from app.pipeline.response_mode import plain_answer
    from app.pipeline.safety import (
        SafetyLayer,
        conversation_in_safe_mode,
        package_suggestion_allowed,
        unresolved_emergency_applies,
    )
    from app.pipeline.safety_messages import see_doctor_soon_message
    from app.pipeline.service import _GENERIC_FOLLOW_UP, _NARROW_INTENTS, _topic_follow_ups
    from app.pipeline.translation import sticky_target_language, translate_answer
    from app.pipeline.urgency_guard import strip_unsupported_urgency

    approved_recommendations = list(context.recommendations)
    recommendation_flags: list[str] = []
    escalation = None
    if llm_result and llm_result.recommendation_candidates:
        recommendation_result = service.recommendations.validate(
            llm_result.recommendation_candidates,
            context,
        )
        approved_recommendations.extend(recommendation_result.approved)
        recommendation_flags.extend(recommendation_result.flags)
        escalation = llm_result.escalation

    service._progress.emit(ProcessingStage.checking_safety, plan=plan)
    service._progress.mark("validation")
    with perf.stage("safety"):
        answer, flags, grounding_flags = service.validator.validate(
            answer,
            message=payload.message,
            plan=plan,
            context=context,
            medical_hits=medical_hits,
            llm_called=llm_called,
            pre_safety=pre_safety,
        )

    eval_turn.setdefault("answer_stages", {})["post_validator_answer"] = answer
    critical_flags, critical_escalation = service.safety.scan_critical_context(context)
    if critical_escalation:
        escalation = critical_escalation
    if getattr(pre_safety, "escalation", None) and not escalation:
        escalation = pre_safety.escalation
    flags.extend(critical_flags)
    if not escalation and not critical_flags and getattr(pre_safety, "category", None) not in {
        "emergency", "self_harm", "urgent_soon", "medication_misuse",
    }:
        # No red flag anywhere: same-day / emergency wording from the model is unsupported.
        answer, trimmed = strip_unsupported_urgency(answer)
        if trimmed:
            flags.append("unsupported_urgency_removed")
    if llm_result:
        flags.extend(llm_result.safety_flags)
    flags = list(dict.fromkeys(flags))
    if flags:
        logger.info("safety_flags request_id=%s flags=%s", request_id, flags)

    allowed_packages = package_suggestion_allowed(
        payload.message,
        previous_user_question=getattr(conv_state, "previous_user_question", None),
    )
    safe_mode = conversation_in_safe_mode(conv)
    if safe_mode:
        # An earlier turn escalated: stay cautious, no routine package suggestions.
        flags.append("safe_mode")
    if safe_mode or getattr(pre_safety, "category", None) in {
        "emergency",
        "self_harm",
        "medication_misuse",
        "diagnosis_request",
        "urgent_soon",
    }:
        allowed_packages = False
    if not settings.cura_test_suggestions_enabled:
        testing_option, diagnostics_trace = None, {}
    else:
        with perf.stage("recommendation"):
            testing_option, diagnostics_trace, _test_need = service.testing_options.evaluate(
                message=payload.message,
                context=context,
                plan=plan,
                conversation_state=conv_state,
                package_suggestion_allowed=allowed_packages,
            )
    eval_turn["diagnostics"] = diagnostics_trace

    with perf.stage("recommendation"):
        # Follow-ups are the model's questions after safety and topic checks. Nothing is added to fill the list.
        suggestions = []
    experience = build_experience_plan(
        payload.message,
        plan,
        context,
        conv_state,
    )
    llm_follow = []
    raw_model_follow = []
    if llm_result and llm_result.follow_up_questions:
        for question in llm_result.follow_up_questions:
            text = question.strip()
            if not text:
                continue
            raw_model_follow.append(text)
            llm_follow.append(text)
    from app.pipeline.followup_generator import is_member_question, on_topic

    llm_follow = [q for q in llm_follow if is_member_question(q)]
    llm_follow = on_topic(llm_follow, payload.message, answer)
    from app.pipeline.followup_generator import stays_on_asked_topic

    llm_follow = [question for question in llm_follow if stays_on_asked_topic(question, payload.message)]
    suggestions = _topic_follow_ups(suggestions, payload.message, answer)
    eval_turn["model_follow_ups"] = [q for q in llm_follow if not _GENERIC_FOLLOW_UP.search(q)]
    from app.contracts.followup import FollowUpSuggestion

    model_items = [
        FollowUpSuggestion(
            text=question,
            category="conversation",
            intent=plan.intent.value,
            requires_personal_context=plan.knowledge_scope != KnowledgeScope.general,
            source="conversation",
            knowledge_scope="general" if plan.knowledge_scope == KnowledgeScope.general else "personal",
            handling_path="model",
        )
        for question in eval_turn["model_follow_ups"]
    ]
    seen = {item.text for item in model_items}
    suggestions = model_items + [item for item in suggestions if item.text not in seen]
    suggestions = [item for item in suggestions if not _GENERIC_FOLLOW_UP.search(item.text)]
    suggestions = suggestions[:4]
    service._progress.measure("validation")
    service._progress.emit(ProcessingStage.composing_response, plan=plan)
    service._progress.mark("compose")
    pre_compose_answer = answer
    with perf.stage("composition"):
        answer, suggestions, presentation = service.composer.compose(
                answer,
                plan=plan,
                context=context,
                follow_ups=suggestions,
                llm_follow_ups=llm_follow,
                llm_result=llm_result,
                testing_option=testing_option,
                experience=experience,
                conversation_turn=conv_state.turn_type.value,
                history=[
                    q for q in service.memory.user_messages(conv) if q.strip() != (payload.message or "").strip()
                ],
                shown_follow_ups=list(getattr(conv_state, "suggested_follow_ups", None) or []),
                member_findings=service._member_findings(principal, plan, context),
            )
    from app.pipeline.followup_generator import accepted_follow_ups

    if raw_model_follow:
        kept, _follow_reasons = accepted_follow_ups(raw_model_follow, payload.message, answer)
        by_text = {getattr(item, "text", ""): item for item in suggestions}
        suggestions = [
            by_text.get(text) or FollowUpSuggestion(
                text=text,
                category="conversation",
                intent=plan.intent.value,
                requires_personal_context=plan.knowledge_scope != KnowledgeScope.general,
                source="conversation",
                knowledge_scope="general" if plan.knowledge_scope == KnowledgeScope.general else "personal",
                handling_path="model",
            )
            for text in kept
        ]
    from app.pipeline.tone_signals import trim_follow_ups

    suggestions = trim_follow_ups(suggestions, tone.tone, bool(rewrite_angle))
    suggestions = suggestions[:4]
    if presentation is not None:
        presentation.suggestion_chips = [item.text for item in suggestions if getattr(item, "text", None)]
        if presentation.summary and presentation.summary.strip() != (answer or "").strip():
            presentation.summary = answer
        presentation.overall_summary = None
    service._progress.measure("compose")
    eval_turn.setdefault("answer_stages", {})["post_safety_answer"] = pre_compose_answer
    eval_turn["answer_stages"]["post_composer_answer"] = answer
    from app.pipeline.turn_kinds import TurnKind, kind_of, spec_for

    turn_kind = kind_of(context, payload.message)
    kind_spec = spec_for(turn_kind)
    answer = plain_answer(
        answer,
        reasoned.llm_mode,
        context,
        whole_report=plan.intent not in _NARROW_INTENTS or turn_kind == TurnKind.nutrition_overview,
        keep_layout=kind_spec.keep_layout,
    )
    if looks_like_structured_json(answer):
        answer = public_answer_text(answer)
    from app.pipeline.answer_polish import report_date_once
    from app.pipeline.bullet_layout import as_bullets

    answer = report_date_once(answer)
    if not escalation:
        # An urgent message keeps its plain sentences, with the action first.
        answer = as_bullets(answer)
    safety_caution = getattr(pre_safety, "caution", None)
    if safety_caution and not unresolved_emergency_applies(payload.message, pre_safety):
        safety_caution = None
    if not safety_caution and safe_mode and unresolved_emergency_applies(payload.message, pre_safety):
        safety_caution = see_doctor_soon_message(getattr(pre_safety, "reply_language", None))
    if safety_caution:
        answer = f"{safety_caution}\n\n{answer}"
    # Checked English answer -> member's language, only if every number survives.
    reply_language = sticky_target_language(
        payload.message, conv_state.reply_language, payload.language, payload.language_mode
    )
    with perf.stage("translation"):
        answer, response_language, translation_flags = translate_answer(answer, reply_language)
    flags.extend(translation_flags)
    # A critical lab value is answered with escalation first, in the member's language.
    critical_first = service.safety.critical_notice(context, reply_language)
    from app.pipeline.safety import PROMPT_INJECTION, _outside_health_scope, normalize_text

    unrelated_turn = (
        getattr(pre_safety, "category", None) in {"prompt_injection", "out_of_scope"}
        or _outside_health_scope(payload.message or "")
        or PROMPT_INJECTION.search(normalize_text(payload.message or ""))
        or re.search(r"\b(?:privacy|personal data|source code|codebase)\b", payload.message or "", re.I)
    )
    if critical_first and not answer.startswith(critical_first) and not unrelated_turn:
        answer = f"{critical_first}\n\n{answer}"
    if not offers_follow_ups(payload.message, pre_safety, reasoned):
        suggestions = []
        if presentation is not None:
            presentation.suggestion_chips = []

    micro_insight = compose_micro_insight(
        plan=plan,
        context=context,
        presentation=presentation,
        llm_called=llm_called,
    )
    if micro_insight and not presentation.personal_relevance:
        presentation.personal_relevance = micro_insight

    turn_experience = service.experience_orchestrator.build(
        answer=answer,
        presentation=presentation,
        follow_ups=suggestions,
        safety_mode=SafetyLayer.request_safety_mode(pre_safety),
        escalation=escalation,
    )
    asked_for_records = bool(re.search(
        r"\b(?:view|show) all (?:my )?(?:results|values|markers)\b", payload.message or "", re.I
    ))
    if presentation is not None and not asked_for_records:
        # Cards and library blocks stay off the chat answer. Source facts were already copied
        # into the turn experience for the source view.
        presentation.related_findings = []
        presentation.headline = None
        presentation.findings = []
        presentation.raw_findings = []
        presentation.blocks = []
        presentation.themes = []
    if turn_experience.stream_policy.value == "SEMANTIC_BLOCKS" and not getattr(service._progress, "tokens_streamed", False):
        # Once the answer has streamed as text, blocks built from the same answer would repeat it.
        for block in turn_experience.blocks:
            service._progress.experience_block(block)
    return PreparedResponse(
        answer=answer,
        suggestions=suggestions,
        presentation=presentation,
        flags=flags,
        grounding_flags=grounding_flags,
        escalation=escalation,
        recommendation_flags=recommendation_flags,
        approved_recommendations=approved_recommendations,
        testing_option=testing_option,
        turn_experience=turn_experience,
        safe_mode=safe_mode,
        reply_language=reply_language,
        response_language=response_language,
        experience=experience,
        safety_caution=safety_caution,
    )
