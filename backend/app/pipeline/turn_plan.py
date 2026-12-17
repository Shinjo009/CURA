"""Authoritative planning entry for one turn.

Native chat and the inactive graph both call this. It resolves conversation context,
routes through the existing Jev/deterministic path, and returns one QueryPlan.
It does not retrieve health records, call an answer model, or write messages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.contracts.common import AnswerModelTier, IntentType, KnowledgeScope
from app.pipeline.conversation_state import ConversationStateResolver
from app.pipeline.language import canonicalize_biomarker_terms
from app.pipeline.semantic_plan import build_semantic_plan
from app.pipeline.evidence_planner import reconcile_query_plan
from app.contracts.context_ref import ContextRef
from app.contracts.conversation_state import ConversationState as StoredConversationState
from app.routing.jev_router import resolve_plan
from app.routing.schemas import JevTrace


@dataclass(frozen=True)
class RouteResult:
    plan: object
    jev_trace: JevTrace


class RouteStage:
    """Jev first, deterministic fallback inside resolve_plan."""

    def run(
        self,
        message: str,
        *,
        conversation_summary: str = "",
        previous_user_message: str | None = None,
        previous_intent: str | None = None,
        follow_up_topic: str | None = None,
        follow_up_name: str | None = None,
        prior_personal: bool = False,
        document_ids: list[str] | None = None,
        uploaded_document_count: int = 0,
        prior_source_mode: str | None = None,
        context_ref: ContextRef | None = None,
        conversation_state: StoredConversationState | None = None,
    ) -> RouteResult:
        plan, trace = resolve_plan(
            message,
            conversation_summary=conversation_summary,
            previous_user_message=previous_user_message,
            previous_intent=previous_intent,
            follow_up_topic=follow_up_topic,
            follow_up_name=follow_up_name,
            prior_personal=prior_personal,
            document_ids=document_ids,
            uploaded_document_count=uploaded_document_count,
            prior_source_mode=prior_source_mode,
            context_ref=context_ref,
            conversation_state=conversation_state,
        )
        return RouteResult(plan=plan, jev_trace=trace)


_STYLE_REQUEST = re.compile(
    r"^\s*(?:(?:can|could) you |please |just )?(?:give me |tell me |make it |keep it |say it |explain (?:it|that|this) )?"
    r"(?:the |a )?(?:short(?:er)?|brief|quick|tl;?dr|simple|simpler|plain|summary|in short|in brief|"
    r"in (?:more )?detail|more detail(?:ed)?|detailed|deeper|longer|step by step|like i'?m \d+|"
    r"in simple (?:words|terms|language)|simply|again|differently)"
    r"(?:\s+(?:version|answer|summary|explanation|form))?(?:,?\s+please)?\s*[.!?]*\s*$",
    re.I,
)


@dataclass
class TurnPlan:
    plan: object
    semantic: object
    semantic_changes: list[str]
    conv_state: object
    routing_message: str
    tone: object
    continuing: bool
    style_request: bool
    tier_assessment: object
    jev_trace: object
    carrying: bool
    related_codes: list[str]
    conversation_summary: str
    previous_user_message: str | None
    prior_topic: str | None


_NEXT_TEST = re.compile(r"^\s*(?:and|what about|how about|aur)\s+(?!my\b)([a-z0-9][a-z0-9 -]{1,30}?)\s*\??\s*$", re.I)


def _complete_next_test(message: str, conv, memory) -> str:
    """ "and B12?" after a question about their own vitamin D asks for their own B12, not what B12 is."""
    match = _NEXT_TEST.match(message or "")
    if not match or conv is None or memory is None or not memory.prior_was_personal(conv):
        return message
    from app.pipeline.lab_parameters import match_lab_keys

    return f"How is my {match.group(1)}?" if match_lab_keys(match.group(1)) else message


_GOING_WELL = re.compile(
    r"\b(?:what(?:'s| is)|anything|something|tell me)\b.{0,20}\b(?:going well|good|positive|fine)\b.{0,20}\b(?:in |about |with )?my (?:health|body|results?|reports?)\b",
    re.I,
)


def _review_everything(plan):
    """Good news needs the whole record. Routed as a follow-up it loaded nothing and had no answer."""
    return plan.model_copy(update={
        "intent": IntentType.health_scenario,
        "knowledge_scope": KnowledgeScope.personal,
        "needs_personal_data": True,
        "needs_supershyft": True,
        "needs_general": False,
        "needs_blood": True,
        "needs_bio_ai": True,
        "needs_lifestyle": True,
        "topic": None,
        "requested_metrics": [],
        "answer_model_tier": AnswerModelTier.standard_medical,
        "model_tier": AnswerModelTier.standard_medical,
        "operations": list(dict.fromkeys([*(plan.operations or []), "INTERPRET"])),
        "reasoning_required": True,
    })


# Predicted risks that a normal blood test does not rule out.
_ORGAN_RISKS = {"nafld", "cardiac_health", "type_2_diabetes"}


def _load_named_risk(plan):
    """A question about a body part that resolved to a Bio-AI risk must also load that risk.

    "Is my liver okay?" asked for fatty liver but read only blood tests, so a very high predicted
    risk was left out and normal enzymes sounded like a clean bill of health.
    """
    if plan.needs_bio_ai or not plan.needs_blood or not plan.needs_personal_data:
        return plan
    if not any(code in _ORGAN_RISKS for code in plan.requested_metrics or []):
        return plan
    return plan.model_copy(update={"needs_bio_ai": True})


def build_turn_plan(
    message: str,
    *,
    conv=None,
    memory=None,
    document_ids: list[str] | None = None,
    uploaded_document_count: int = 0,
    context_ref=None,
    prior_source_mode: str | None = None,
) -> TurnPlan:
    from app.pipeline.service import (
        _CONTRAST_OPENER,
        _add_related_markers,
        _carry_conversation_markers,
        _previous_entities,
    )
    from app.pipeline.response_mode import plain_mode
    from app.core.config import settings
    from app.routing.model_tier import assess_answer_complexity, select_answer_tier
    from app.pipeline.conversation_state import _mentioned
    from app.pipeline.tone_signals import detect_tone

    routing_message = canonicalize_biomarker_terms(message)
    tone = detect_tone(message, mentions_topic=bool(_mentioned(message)[0]))
    style_request = bool(_STYLE_REQUEST.match(message or "")) or (
        tone.wants_rewrite and bool(memory.last_user_message(conv) if memory is not None and conv is not None else None)
    )
    if style_request and memory is not None and conv is not None:
        previous_question = memory.last_user_message(conv)
        if previous_question:
            routing_message = canonicalize_biomarker_terms(previous_question)
    routing_message = _complete_next_test(routing_message, conv, memory)
    prior_topic, prior_name = memory.resolve_topic(conv, routing_message) if memory is not None else (None, None)
    conv_state = ConversationStateResolver().resolve(routing_message, conv)
    if conv_state.turn_type.value == "CLARIFICATION" and conv_state.previous_user_question:
        routing_message = canonicalize_biomarker_terms(f"{conv_state.previous_user_question} ({message})")
    continuing = conv_state.turn_type.value not in {"NEW_QUESTION", "TOPIC_SWITCH"}
    if not continuing:
        prior_topic, prior_name = None, None
    elif not prior_topic and conv_state.active_entities:
        prior_topic = conv_state.active_entities[0]
        prior_name = prior_name or prior_topic.replace("_", " ")
    prior_personal = conv_state.turn_type.value != "NEW_QUESTION" and (
        (memory.prior_was_personal(conv) if memory is not None else False)
        or conv_state.prior_personal
        or continuing
    )
    previous_user_message = memory.last_user_message(conv) if memory is not None and continuing else None
    previous_intent = memory.last_user_intent(conv) if memory is not None and continuing else None
    conversation_summary = memory.semantic_summary(conv) if memory is not None else ""
    routed = RouteStage().run(
        routing_message,
        conversation_summary=conversation_summary,
        previous_user_message=previous_user_message,
        previous_intent=previous_intent,
        follow_up_topic=prior_topic,
        follow_up_name=prior_name,
        prior_personal=prior_personal,
        document_ids=document_ids,
        uploaded_document_count=uploaded_document_count,
        prior_source_mode=prior_source_mode if prior_source_mode is not None else getattr(conv, "last_source_mode", None),
        context_ref=context_ref,
        conversation_state=conv_state,
    )
    plan, jev_trace = routed.plan, routed.jev_trace
    decision = jev_trace.decision if jev_trace and not jev_trace.fallback else None
    reuse_fast_semantic = (
        jev_trace is not None
        and jev_trace.fallback_reason == "fast_path"
        and jev_trace.semantic_plan is not None
        and not continuing
        and not document_ids
        and decision is None
    )
    semantic = (
        jev_trace.semantic_plan
        if reuse_fast_semantic
        else build_semantic_plan(
            routing_message,
            conversation_entities=list(conv_state.active_entities or []) if continuing else None,
            prior_personal=prior_personal,
            has_documents=bool(document_ids),
            jev_goal=getattr(decision, "reasoning_goal", None),
            jev_personalization=getattr(decision, "personalization", None),
            jev_temporal=getattr(decision, "temporal_requirement", None),
        )
    )
    plan, semantic_changes = reconcile_query_plan(plan, semantic)
    if continuing and conv_state.active_entities:
        from app.pipeline.intent import BIO_KEYS

        bio_entities = [item for item in conv_state.active_entities if item in BIO_KEYS]
        if bio_entities and re.search(r"\b(my|it|that|this|risk|mean)\b", routing_message or "", re.I):
            plan.needs_bio_ai = True
            plan.knowledge_scope = KnowledgeScope.personal
            plan.needs_general = False
            if not plan.topic or plan.topic not in BIO_KEYS:
                plan.topic = bio_entities[0]
    conversational_lookup = (
        plain_mode()
        and settings.enable_llm
        and settings.plain_lookups_use_model
        and semantic.primary_goal.value == "LOOKUP"
        and bool(semantic.markers or semantic.bio_ai)
        and plan.intent.value in {"latest_result", "bio_ai_score"}
    )
    if (
        (
            (semantic.primary_goal.value not in {"LOOKUP", "GENERAL_EDUCATION"} and semantic.goal_from_cue)
            or conversational_lookup
            or style_request
        )
        and plan.needs_personal_data
        and plan.answer_model_tier in {None, AnswerModelTier.deterministic}
    ):
        plan = plan.model_copy(update={
            "answer_model_tier": AnswerModelTier.standard_medical,
            "model_tier": AnswerModelTier.standard_medical,
            "operations": list(dict.fromkeys([*(plan.operations or []), "INTERPRET"])),
            "reasoning_required": True,
        })
        if conversational_lookup and semantic.markers:
            plan = plan.model_copy(update={
                "display_entities": list(plan.display_entities or semantic.markers),
                "requested_metrics": [],
                "topic": None,
                "selectors": list(dict.fromkeys([*(plan.selectors or []), "ALL"])),
            })
        semantic_changes.append("tier_to_model")
    if semantic.clarification_needed and plan.intent.value == "general_health_question" and not continuing:
        plan = plan.model_copy(update={"intent": IntentType.ambiguous_clarification})
    refers_back = bool(re.search(r"\b(?:that|it|this|those|these|same)\b", message or "", re.I))
    carrying = (continuing or refers_back or bool(_CONTRAST_OPENER.match(message or ""))) and (
        semantic.goal_from_cue and semantic.primary_goal.value not in {"LOOKUP", "GENERAL_EDUCATION"}
    )
    plan = _carry_conversation_markers(plan, conv_state, carrying, _previous_entities(conv) if conv is not None else [])
    plan, related_codes = _add_related_markers(plan, semantic)
    plan = _load_named_risk(plan)
    if not continuing and _GOING_WELL.search(message or ""):
        plan = _review_everything(plan)
    tier_assessment = assess_answer_complexity(
        routing_message,
        semantic,
        plan,
        conversation_markers=list(plan.conversation_entities or []),
        continuing=bool(continuing),
    )
    plan = select_answer_tier(plan, tier_assessment)
    return TurnPlan(
        plan=plan,
        semantic=semantic,
        semantic_changes=semantic_changes,
        conv_state=conv_state,
        routing_message=routing_message,
        tone=tone,
        continuing=continuing,
        style_request=style_request,
        tier_assessment=tier_assessment,
        jev_trace=jev_trace,
        carrying=carrying,
        related_codes=related_codes,
        conversation_summary=conversation_summary,
        previous_user_message=previous_user_message,
        prior_topic=prior_topic,
    )
