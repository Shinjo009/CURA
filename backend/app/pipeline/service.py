from datetime import date
import hashlib
import json
import logging
import re
import time

from sqlalchemy.orm import Session

from app.auth.models import AuthenticatedPrincipal
from app.contracts.chat import ChatMeta, ChatRequest, ChatResponse, EvidenceItem
from app.contracts.followup import FollowUpSuggestion
from app.contracts.common import AnswerModelTier, IntentType, KnowledgeScope, LanguageCode
from app.contracts.health_context import CrossSourceFinding, CrossSourceValue, HealthContext
from app.core.config import settings
from app.core.copy import (
    casual_reply,
    document_extraction_unavailable,
    document_no_match,
    document_ocr_unavailable,
    document_unread,
    general_knowledge_unavailable,
    personal_data_not_found,
    personal_data_unavailable,
)
from app.retrieval.status import infer_retrieval_status
from app.retrieval.medical import (
    CuratedMedicalKnowledgeProvider,
    render_medical_evidence_answer,
)
from app.pipeline.provenance import build_user_provenance, internal_provenance
from app.documents.lab_answer import evidence_from_value, extract_lab_hits, render_lab_answer
from app.documents.retrieval import DocumentRetriever
from app.documents.service import DocumentService
from app.documents.value_extraction import extract_keys_present, extract_marker_from_text
from app.pipeline.cross_source import (
    CrossSourceComparator,
    compare_uploaded_with_blood,
    extracted_to_source,
    marker_to_source,
    render_comparison,
    render_multi_comparison,
    uploaded_fact_to_source,
)
from app.pipeline.intent import NAMES, is_personal_utterance, requires_personal_record
from app.pipeline.lab_parameters import expand_requested_keys, is_lab_key, primary_lab_key, retrieval_keys
from app.pipeline.claim_check import ClaimVerdict, check_claims
from integrations.supershyft.db import DB_NO_RECORDS, DB_PROVIDER_NOT_CALLED
from app.core.errors import LLMUnavailableError, ProviderUnavailableError
from app.db.repositories import ConversationRepository
from app.llm.factory import get_llm_client
from app.llm.registry import answer_timeout_for_tier, estimate_cost_usd, fallback_tiers, model_id_for_tier, safety_net_model, provider_for_model, uses_answer_llm
from app.llm.structured import looks_like_structured_json, public_answer_text
from app.memory.conversation import FollowUpMemory
from app.pipeline.conversation_state import ConversationStateResolver, persistable_state, stated_measurement_keys
from app.contracts.conversation_state import ExpectedReplyType
from app.pipeline.context_builder import ContextBuilder
from app.core import perf
from app.pipeline.evidence_planner import reconcile_query_plan
from app.pipeline.semantic_plan import build_semantic_plan
from app.pipeline.urgency_guard import strip_unsupported_urgency
from app.pipeline.semantic_blocks import build_semantic_response
from app.pipeline.visible_output import finalize_response
from app.pipeline.response_mode import apply_response_mode, plain_answer, plain_mode
from app.pipeline.context_merger import ContextMerger, attach_medical_evidence
from app.pipeline.personalized_followups import PersonalizedFollowUpEngine, build_inventory
from app.pipeline.prompt_builder import PromptBuilder
from app.pipeline.reasoning import ReasoningService
from app.pipeline.validator import ResponseValidator
from app.pipeline.composer import ResponseComposer
from app.pipeline.conversation_experience import build_experience_plan
from app.pipeline.experience_orchestrator import ExperienceOrchestrator
from app.pipeline.micro_insights import compose_micro_insight
from app.pipeline.conversation_title import conversation_title
from app.pipeline.health_sources import has_supershyft_sources, is_lab_source_compare
from app.pipeline.document_context import resolve_attached_documents
from concurrent.futures import ThreadPoolExecutor

from app.pipeline.safety_classifier import HeuristicMultilingualClassifier, model_safety_classifier_active
from app.pipeline.stages import RouteStage, SafetyStage

# Clarification is a last resort: only when the meaning is missing and the conversation
# cannot supply it (see semantic_plan). Never a generic "general, latest or comparison?".
_EXPLICIT_UPLOAD = re.compile(r"\b(upload(?:ed)?|pdf|document|attachment|attached|file)\b", re.I)

_MY_LAB_ACTION = re.compile(
    r"\b(?:how (?:can|do|should) i|what (?:can|should) i do to|ways? to|tips? to)\b.*\b(?:lower|reduce|raise|"
    r"increase|improve|boost|fix|bring down|get down|get up)\b.*\bmy\b",
    re.I,
)
# Follow-up suggestions may look up the member's latest findings, within a short budget.
_SUGGESTION_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cura-suggest")
_SUGGESTION_LOOKUP_SECONDS = 0.5

_STYLE_REQUEST = re.compile(
    r"^\s*(?:(?:can|could) you |please |just )?(?:give me |tell me |make it |keep it |say it |explain (?:it|that|this) )?"
    r"(?:the |a )?(?:short(?:er)?|brief|quick|tl;?dr|simple|simpler|plain|summary|in short|in brief|"
    r"in (?:more )?detail|more detail(?:ed)?|detailed|deeper|longer|step by step|like i'?m \d+|"
    r"in simple (?:words|terms|language)|simply|again|differently)"
    r"(?:\s+(?:version|answer|summary|explanation|form))?(?:,?\s+please)?\s*[.!?]*\s*$",
    re.I,
)

# Follow-ups that fit any answer ("any new symptoms?") are noise; only conversation-specific ones are kept.
_GENERIC_FOLLOW_UP = re.compile(
    r"\b(?:any (?:new )?(?:symptoms|medications?)|anything else|other questions?|how (?:are|do) you feel|"
    r"stands out most|everything in my report|focus on first|fuller picture of my health|next blood test|"
    r"what should i focus on improving)\b",
    re.I,
)

_SEMANTIC_CLARIFICATIONS = {
    "number_without_measure": (
        "Which test is that number from (for example fasting glucose, LDL or blood pressure)? "
        "Tell me and I will check it against its usual range."
    ),
    "unresolved_reference": "Which result or topic do you mean? You can name it, for example HbA1c, sleep or your Bio-AI report.",
}

_SAFETY_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="cura-safety")
from app.pipeline.observability import ProgressEmitter
from app.contracts.presentation import AnswerPreview
from app.contracts.processing import ProcessingStage
from app.pipeline.presentation import preview_findings
from app.pipeline.indic_terms import canonicalize_biomarker_terms
from app.pipeline.renderer import (
    DeterministicRenderer,
    render_bio_ai_ambiguity,
    render_bio_ai_score_list,
    render_diagnosis_restraint,
    render_missing_blood_marker,
    render_provenance,
)
from app.core.log_ids import subject_ref
from app.pipeline.claim_check import supporting_passages
from app.pipeline.questionnaire_relevance import should_enrich_with_questionnaire
from app.retrieval.hybrid import HybridMedicalKnowledgeProvider
from app.retrieval.medical import BIO_AI_EXPLAINER, passage_label
from app.pipeline.translation import sticky_target_language, target_language, translate_answer
from app.pipeline.safety_messages import emergency_contacts, see_doctor_soon_message
from app.pipeline.safety import (
    SAFETY_ESCALATION_INTENT,
    SafetyLayer,
    conversation_in_safe_mode,
    package_suggestion_allowed,
)
from app.pipeline.testing_option import TestingOptionService
from app.pipeline.grounding import GroundingChecker
from app.pipeline.recommendation_engine import RecommendationEngine
from app.providers.registry import ProviderRegistry
from app.routing.model_tier import assess_answer_complexity, promote_for_retrieved_complexity, select_answer_tier, tier_name

logger = logging.getLogger("cura.pipeline")


def _write_response_trace(response, payload, eval_turn) -> None:
    """Development-only local comparison of the raw model answer and the final answer."""
    if not settings.is_development or not settings.response_diagnostics:
        return
    from pathlib import Path

    stages = eval_turn.get("answer_stages") or {}
    plan = eval_turn.get("routing_plan")
    raw = stages.get("raw_llm_answer")
    final = getattr(response, "answer", None)
    context = eval_turn.get("context")
    medical = []
    for hit in eval_turn.get("medical") or []:
        medical.append(
            {
                "id": getattr(hit, "content_id", None) or getattr(hit, "id", None),
                "title": getattr(hit, "title", None),
            }
        )
    personal = None
    if context is not None:
        personal = {
            "marker_count": len(getattr(context, "markers", None) or []),
            "risk_count": len(getattr(context, "risks", None) or []),
            "questionnaire_count": len(getattr(context, "questionnaire", None) or []),
            "missing": [
                {"key": getattr(item, "key", None), "reason": getattr(item, "reason", None)}
                for item in (getattr(context, "missing", None) or [])
            ],
        }
    body = {
        "intent": getattr(getattr(plan, "intent", None), "value", None),
        "model": getattr(eval_turn.get("llm_result"), "model", None),
        "model_tier": stages.get("model_tier"),
        "retrieved_personal_context": personal,
        "retrieved_medical_knowledge": medical or [
            str(line)[:180] for line in (getattr(context, "medical_passages", None) or [])[:8]
        ],
        "raw_answer": raw,
        "parsed_answer": stages.get("reasoner_answer"),
        "post_validator_answer": stages.get("post_validator_answer"),
        "final_answer": final,
        "answer_unchanged": raw == final,
        "validation_flags": list(getattr(getattr(response, "meta", None), "safety_flags", None) or []),
        "raw_follow_ups": list(eval_turn.get("model_follow_ups") or []),
        "final_follow_ups": [getattr(item, "text", None) or getattr(item, "prompt", None) for item in (getattr(response, "follow_ups", None) or [])],
    }
    folder = Path(__file__).resolve().parents[2] / "var" / "response-traces"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = str(getattr(getattr(response, "meta", None), "request_id", None) or "turn")
    (folder / f"{stamp}.json").write_text(json.dumps(body, ensure_ascii=False, default=str), encoding="utf-8")


def _topic_follow_ups(items, message: str, answer: str):
    """Keep model and engine chips that stay on this question. Drops repeats."""
    from app.pipeline.followup_generator import on_topic

    texts = [getattr(item, "text", "") or "" for item in items or []]
    allowed = set(on_topic([text for text in texts if text.strip()], message, answer))
    kept = []
    seen: set[str] = set()
    for item in items or []:
        text = (getattr(item, "text", "") or "").strip()
        key = text.lower()
        if text in allowed and key not in seen:
            kept.append(item)
            seen.add(key)
    return kept


# Questions about one result, one topic or a general matter: plain bullets with no report headings.

_NARROW_INTENTS = frozenset({
    IntentType.latest_result,
    IntentType.previous_result,
    IntentType.trend,
    IntentType.blood_marker_explanation,
    IntentType.follow_up,
    IntentType.general_health_question,
    IntentType.nutrition_guidance,
    IntentType.questionnaire_lookup,
    IntentType.personal_profile,
    IntentType.health_goal_progress,
    IntentType.casual_conversation,
})


class ChatService:
    def __init__(self, db: Session, registry: ProviderRegistry):
        self.db = db
        self.registry = registry
        self.repo = ConversationRepository(db)
        self.memory = FollowUpMemory()
        self.builder = ContextBuilder(registry)
        self.prompts = PromptBuilder()
        self.renderer = DeterministicRenderer()
        self.reasoner = ReasoningService(self.prompts, self.renderer)
        self.validator = ResponseValidator(grounding=GroundingChecker(), safety=SafetyLayer(), renderer=self.renderer)
        self.composer = ResponseComposer()
        self.medical_knowledge = HybridMedicalKnowledgeProvider()
        self.safety = SafetyLayer()
        self.grounding = GroundingChecker()
        self.recommendations = RecommendationEngine()
        self.followups = PersonalizedFollowUpEngine()
        self.testing_options = TestingOptionService()
        self.experience_orchestrator = ExperienceOrchestrator()
        self.llm = get_llm_client()
        self._progress = ProgressEmitter()

    def _complete_answer(self, messages, plan, budget=None):
        from app.llm.openrouter_policy import openrouter_policy
        from app.pipeline.dlp import SecurityBlockedError

        policy = openrouter_policy()
        policy.assert_privacy_for_health(personal_health=bool(plan.needs_personal_data))
        stream_cb = getattr(self, "_stream_cb", None)
        last_error = None
        remaining = budget.remaining() if budget is not None else float(settings.llm_timeout_seconds)
        tried: set[str] = set()
        tier = None
        for index, tier in enumerate(fallback_tiers(plan.answer_model_tier, plan.complexity_score)):
            tried.add(model_id_for_tier(tier))
            timeout = min(float(settings.llm_timeout_seconds), remaining, answer_timeout_for_tier(tier))
            if budget is not None:
                timeout = budget.timeout_for(timeout)
            if timeout < 0.5:
                break
            try:
                client = get_llm_client(
                    model_tier=tier.value,
                    timeout=timeout,
                    personal_health=bool(plan.needs_personal_data),
                )
            except LLMUnavailableError:
                last_error = LLMUnavailableError("LLM model is not on the approved allowlist")
                break
            started = time.perf_counter()
            try:
                if stream_cb is not None and index == 0:
                    # Only the first model attempt streams; a fallback model answers quietly, then the
                    # checked answer replaces whatever draft the client already holds.
                    client.answer_delta_callback = stream_cb
                result = client.complete_structured(messages)
                logger.info(
                    "answer_llm tier=%s model=%s provider=%s fallback=%s latency_ms=%s",
                    tier.value,
                    client.model,
                    client.provider,
                    index > 0,
                    int((time.perf_counter() - started) * 1000),
                )
                return result, client, tier, index > 0
            except SecurityBlockedError as exc:
                logger.warning("answer_llm_blocked_secret_scan")
                raise LLMUnavailableError("LLM request blocked by privacy policy") from exc
            except LLMUnavailableError as exc:
                last_error = exc
                remaining = budget.remaining() if budget is not None else remaining
                logger.warning(
                    "answer_llm_unavailable tier=%s model=%s fallback_reason=%s latency_ms=%s",
                    tier.value,
                    client.model,
                    str(exc),
                    int((time.perf_counter() - started) * 1000),
                )
        net = self._try_safety_net(messages, plan, budget, tried, tier, last_error)
        if net is not None:
            return net
        raise last_error or LLMUnavailableError("LLM request failed")

    def _try_safety_net(self, messages, plan, budget, tried, tier, last_error):
        """One last attempt on a different vendor, only after every tier model failed. Same privacy checks."""
        from app.pipeline.dlp import SecurityBlockedError

        model = safety_net_model(tried)
        if model is None or tier is None or last_error is None:
            return None
        remaining = budget.remaining() if budget is not None else float(settings.llm_timeout_seconds)
        timeout = min(float(settings.llm_timeout_seconds), remaining, answer_timeout_for_tier(tier))
        if budget is not None:
            timeout = budget.timeout_for(timeout)
        if timeout < 2.0:
            return None
        try:
            client = get_llm_client(model=model, timeout=timeout, personal_health=bool(plan.needs_personal_data))
            result = client.complete_structured(messages)
        except SecurityBlockedError as exc:
            raise LLMUnavailableError("LLM request blocked by privacy policy") from exc
        except LLMUnavailableError as exc:
            logger.warning("answer_llm_safety_net_failed model=%s reason=%s", model, str(exc))
            return None
        logger.warning("answer_llm_safety_net_used model=%s", model)
        return result, client, tier, True

    def chat(
        self,
        principal: AuthenticatedPrincipal,
        payload: ChatRequest,
        request_id: str,
        progress: ProgressEmitter | None = None,
    ) -> ChatResponse:
        eval_turn = {"principal": principal, "payload": payload, "request_id": request_id}
        self._progress = progress or ProgressEmitter()
        request_perf = perf.begin(request_id)
        try:
            response = self._step_execute(principal, payload, request_id, eval_turn)
            response = self._step_shape(response, request_id, eval_turn)
            response = self._step_finalize(response, payload, eval_turn)
            return self._step_persist(response, eval_turn, request_perf)
        finally:
            perf.end()

    # The four stages of a chat turn. Both engines (native and LangChain) call exactly these.
    def _step_execute(self, principal, payload, request_id, eval_turn):
        return self._execute_chat(principal, payload, request_id, eval_turn)

    def _step_shape(self, response, request_id, eval_turn):
        response = apply_response_mode(response, eval_turn.get("model_follow_ups"))
        if eval_turn.get("context") is not None:
            try:
                response.semantic = build_semantic_response(
                    response,
                    eval_turn["context"],
                    eval_turn.get("llm_result"),
                    (eval_turn.get("answer_stages") or {}).get("path"),
                )
                from app.pipeline.semantic_blocks import ensure_bio_ai_clarification, suppress_duplicate_findings

                suppress_duplicate_findings(response.presentation, response.semantic)
                ensure_bio_ai_clarification(response)
            except Exception:  # noqa: BLE001 - the Markdown answer is always there
                logger.warning("semantic_response_failed request_id=%s", request_id, exc_info=True)
        return response

    def _step_finalize(self, response, payload, eval_turn):
        # Last pass over everything visible: no em dashes, repeated disclaimers, duplicate
        # paragraphs, "None to None" ranges, or full report tables under other answers.
        response = finalize_response(response, payload.message, eval_turn.get("routing_plan"), eval_turn.get("context"))
        _write_response_trace(response, payload, eval_turn)
        return response

    def _step_persist(self, response, eval_turn, request_perf):
        with perf.stage("persistence"):
            response = self._record_evaluation(response, eval_turn)
        _attach_perf(response, eval_turn, request_perf)
        _record_model_routing(response, eval_turn)
        return response

    def _emit_plan_stages(self, plan, *, follow_up: bool) -> None:
        if follow_up:
            self._progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
            return
        if plan.needs_cross_source:
            self._progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
            return
        if plan.needs_user_uploaded and not (plan.needs_blood or plan.needs_bio_ai or plan.needs_supershyft):
            self._progress.emit(ProcessingStage.reading_document, plan=plan)
            return
        if plan.needs_general and not plan.needs_personal_data:
            self._progress.emit(ProcessingStage.checking_medical_evidence, plan=plan)
            return
        if plan.history:
            self._progress.emit(ProcessingStage.fetching_history, plan=plan)
            return
        if plan.needs_blood:
            self._progress.emit(ProcessingStage.fetching_blood_data, plan=plan)
        elif plan.needs_bio_ai:
            self._progress.emit(ProcessingStage.fetching_bioai_data, plan=plan)
        elif plan.needs_questionnaire:
            self._progress.emit(ProcessingStage.fetching_questionnaire, plan=plan)
        elif plan.general_personalization:
            self._progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
        elif plan.needs_personal_data:
            self._progress.emit(ProcessingStage.fetching_personal_data, plan=plan)

    def _safety_block_response(self, principal, payload, request_id, eval_turn, pre_safety, conv=None) -> ChatResponse:
        if conv is None:
            if payload.conversation_id:
                conv = self.repo.get_for_subject(payload.conversation_id, principal.subject_id)
            else:
                conv = self.repo.create(principal.subject_id, title=conversation_title(payload.message))
        answer = pre_safety.answer or "I can't help with that request."
        urgent = getattr(pre_safety, "category", None) in {"emergency", "self_harm"}
        block_intent = SAFETY_ESCALATION_INTENT if urgent else "safety_block"
        self.repo.add_message(conv, "user", payload.message, intent=block_intent)
        self.repo.add_message(conv, "assistant", answer, intent=block_intent)
        eval_turn["conv"] = conv
        eval_turn["pre_safety"] = pre_safety
        return ChatResponse(
            conversation_id=conv.id,
            answer=answer,
            evidence=[],
            follow_ups=[],
            meta=ChatMeta(
                intent="safety_block",
                status="safety_block",
                llm_mode="none",
                request_id=request_id,
                llm_called=False,
                supershyft_called=False,
                document_retrieval_called=False,
                jev_called=False,
                safety_flags=pre_safety.flags or [],
                safety_mode=SafetyLayer.request_safety_mode(pre_safety),
                escalation=pre_safety.escalation,
                db_status=DB_PROVIDER_NOT_CALLED,
                response_language=getattr(pre_safety, "reply_language", None),
                emergency_contacts=emergency_contacts() if urgent else [],
            ),
        )

    def _member_findings(self, principal, plan, context) -> tuple[list, list] | None:
        """Latest results and Bio-AI scores for follow-up suggestions when this turn's context
        holds none (goal or nutrition answers). Never used for the answer itself."""
        if plan.knowledge_scope != KnowledgeScope.personal or context.markers or context.bio_ai_risks:
            return None
        from concurrent.futures import TimeoutError as FutureTimeout

        from app.pipeline.starters import collect_snapshot

        future = _SUGGESTION_POOL.submit(collect_snapshot, principal, self.registry)
        try:
            # Suggestions never hold up the answer: a slow lookup just means general questions.
            snap = future.result(timeout=_SUGGESTION_LOOKUP_SECONDS)
        except FutureTimeout:
            future.cancel()
            logger.info("follow_up_findings_timeout")
            return None
        except Exception:  # noqa: BLE001 - suggestions are optional; the answer must not fail
            return None
        return list(snap.markers or []), list(snap.bio_risks or [])

    def _execute_chat(self, principal: AuthenticatedPrincipal, payload: ChatRequest, request_id: str, eval_turn: dict) -> ChatResponse:
        started = time.perf_counter()
        from app.documents.service import reset_request_document_list

        reset_request_document_list()
        from app.core.time_budget import TimeBudget

        budget = TimeBudget(settings.request_timeout_seconds)
        eval_turn["budget"] = budget
        self._progress.emit(ProcessingStage.request_received)
        from app.pipeline.dev_trace import trace

        trace("AUTH", authenticated_user_resolved=True, user_id=principal.subject_id)
        # Local safety gate. Rules run first and block instantly: no Jev, SuperShyft, documents
        # or LLM for a rule hit. The model classifier, when configured, runs in parallel with
        # Jev routing (plan 2.3) and is joined before any data is fetched.
        classifier_future = None
        if model_safety_classifier_active():
            pre_safety = SafetyLayer(classifier=HeuristicMultilingualClassifier()).check_input(payload.message)
            if not pre_safety.blocked:
                classifier_future = _SAFETY_POOL.submit(SafetyStage().run, payload.message)
        else:
            with perf.stage("safety_precheck"):
                pre_safety = SafetyStage().run(payload.message)
        eval_turn["pre_safety"] = pre_safety
        from app.pipeline.dev_trace import trace

        trace(
            "SAFETY PRECHECK",
            emergency=getattr(pre_safety, "category", None) in {"emergency", "self_harm"},
            medication_risk=getattr(pre_safety, "category", None) == "medication_misuse",
        )
        if pre_safety.blocked:
            return self._safety_block_response(principal, payload, request_id, eval_turn, pre_safety)
        if re.search(
            r"\b(another (?:member|person|patient|user)|someone else(?:'s)?|other (?:member|person|patient))\b",
            payload.message or "",
            re.I,
        ):
            from app.pipeline.safety import PreSafetyDecision

            return self._safety_block_response(
                principal,
                payload,
                request_id,
                eval_turn,
                PreSafetyDecision(
                    blocked=True,
                    answer="I can only use the health records for the member who is signed in. I can't show another person's results.",
                    category="out_of_scope",
                    flags=["member_isolation"],
                ),
            )
        from app.pipeline.me_service import schedule_entry_preload

        schedule_entry_preload(principal, self.registry, payload.context_ref)
        if (
            payload.context_ref
            and payload.context_ref.document_id
            and payload.context_ref.document_id not in payload.document_ids
        ):
            payload = payload.model_copy(
                update={"document_ids": [*payload.document_ids, payload.context_ref.document_id]}
            )
        if payload.conversation_id:
            conv = self.repo.get_for_subject(payload.conversation_id, principal.subject_id)
            if conv and (not conv.title or conv.title in {"Cura conversation", "New conversation"}):
                conv.title = conversation_title(payload.message)
                self.db.commit()
        else:
            title = conversation_title(payload.message)
            conv = self.repo.create(principal.subject_id, title=title)

        # Biomarker names written in an Indic script ("एलडीएल", "विटामिन डी") → the names routing matches.
        # Only planning sees this; storage, language detection and safety keep the user's own text.
        routing_message = canonicalize_biomarker_terms(payload.message)
        from app.pipeline.conversation_state import _mentioned
        from app.pipeline.tone_signals import detect_tone

        tone = detect_tone(payload.message, mentions_topic=bool(_mentioned(payload.message)[0]))
        style_request = bool(_STYLE_REQUEST.match(payload.message or "")) or (
            tone.wants_rewrite and bool(self.memory.last_user_message(conv) if conv is not None else None)
        )
        if style_request:
            # "Give me the short version" / "explain it in detail": the same question in a
            # different style. Plan the previous question; the model sees the actual request.
            previous_question = self.memory.last_user_message(conv) if conv is not None else None
            if previous_question:
                routing_message = canonicalize_biomarker_terms(previous_question)
                eval_turn["style_request"] = True
        prior_topic, prior_name = self.memory.resolve_topic(conv, routing_message)
        conv_state = ConversationStateResolver().resolve(routing_message, conv)
        if conv_state.turn_type.value == "CLARIFICATION" and conv_state.previous_user_question:
            # "The advanced one" answers our "which report?" question: plan the original
            # question with the choice attached, so report selection sees it.
            routing_message = canonicalize_biomarker_terms(
                f"{conv_state.previous_user_question} ({payload.message})"
            )
        eval_turn["conversation_state"] = conv_state
        from app.pipeline.conversation_state import ambiguous_referent_question, discussed_entities

        continuing = conv_state.turn_type.value not in {"NEW_QUESTION", "TOPIC_SWITCH"}
        if not continuing:
            prior_topic, prior_name = None, None
        elif not prior_topic and conv_state.active_entities:
            prior_topic = conv_state.active_entities[0]
            prior_name = prior_name or prior_topic.replace("_", " ")
        # A topic switch drops the old topic but stays in the member's own data:
        # "and my ferritin?" after a personal question is still a personal lookup.
        prior_personal = conv_state.turn_type.value != "NEW_QUESTION" and (
            self.memory.prior_was_personal(conv)
            or conv_state.prior_personal
            or continuing
        )
        previous_user_message = self.memory.last_user_message(conv) if continuing else None
        previous_intent = self.memory.last_user_intent(conv) if continuing else None
        conversation_summary = self.memory.semantic_summary(conv)
        doc_svc = DocumentService(self.db)
        listed_docs = doc_svc.list_for_user(principal.subject_id)
        completed_docs = [
            d for d in listed_docs if d.extraction_status == "completed" or d.structured_facts_ready
        ]
        response_lang = LanguageCode.en
        follow_up = continuing
        self._progress.follow_up = follow_up
        self._progress.emit(ProcessingStage.planning)
        self._progress.mark("planning")
        with perf.stage("intent"):
            routed = RouteStage().run(
                routing_message,
                conversation_summary=conversation_summary,
                previous_user_message=previous_user_message,
                previous_intent=previous_intent,
                follow_up_topic=prior_topic,
                follow_up_name=prior_name,
                prior_personal=prior_personal,
                document_ids=payload.document_ids,
                uploaded_document_count=len(completed_docs),
                prior_source_mode=getattr(conv, "last_source_mode", None),
                context_ref=payload.context_ref,
                conversation_state=conv_state,
            )
        plan, jev_trace = routed.plan, routed.jev_trace
        safety_joined = classifier_future is None

        def _join_safety():
            """Join the model classifier. It runs beside routing and planning; this is called just before the first
            step that reads personal data or calls an answer model, so a flagged message never reaches either.
            Returns a block response when the classifier blocks, else None."""
            nonlocal pre_safety, safety_joined
            if safety_joined:
                return None
            safety_joined = True
            try:
                pre_safety = classifier_future.result(timeout=float(settings.safety_classifier_timeout_seconds) + 2)
            except Exception:  # noqa: BLE001 - keep the rule decision and flag the outage
                from app.pipeline.safety import SYMPTOM_HINT, educational_symptom_question
                from app.pipeline.safety_messages import see_doctor_soon_message

                flags = [*(pre_safety.flags or []), "safety_classifier_unavailable"]
                if SYMPTOM_HINT.search(payload.message or "") and not educational_symptom_question(payload.message or ""):
                    flags.append("symptom_caution")
                    if not pre_safety.caution:
                        pre_safety.caution = see_doctor_soon_message(getattr(pre_safety, "reply_language", None))
                pre_safety.flags = flags
            eval_turn["pre_safety"] = pre_safety
            if pre_safety.blocked:
                return self._safety_block_response(principal, payload, request_id, eval_turn, pre_safety, conv=conv)
            return None

        # Semantic plan: goal x topics x personalization x time need. Deterministic, built on
        # the Jev answers when present (same routing call, no extra model call). It corrects
        # needless clarification and personal questions routed as general, then retrieval
        # follows the routed plan as before.
        semantic_started = time.perf_counter()
        decision = jev_trace.decision if jev_trace and not jev_trace.fallback else None
        reuse_fast_semantic = (
            jev_trace is not None
            and jev_trace.fallback_reason == "fast_path"
            and jev_trace.semantic_plan is not None
            and not continuing
            and not payload.document_ids
            and decision is None
        )
        semantic = (
            jev_trace.semantic_plan
            if reuse_fast_semantic
            else build_semantic_plan(
                routing_message,
                conversation_entities=list(conv_state.active_entities or []) if continuing else None,
                prior_personal=prior_personal,
                has_documents=bool(payload.document_ids),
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
                or eval_turn.get("style_request")
            )
            and plan.needs_personal_data
            and plan.answer_model_tier in {None, AnswerModelTier.deterministic}
        ):
            # A question that asks for reasoning ("is that because of my sugar?") is answered by
            # the model, even when the routed intent began life as a value lookup.
            plan = plan.model_copy(update={
                "answer_model_tier": AnswerModelTier.standard_medical,
                "model_tier": AnswerModelTier.standard_medical,
                "operations": list(dict.fromkeys([*(plan.operations or []), "INTERPRET"])),
                "reasoning_required": True,
            })
            if conversational_lookup and semantic.markers:
                # Read the whole latest report so the answer can say whether this value is a
                # major or a minor part of the picture; the asked value stays the only card.
                plan = plan.model_copy(update={
                    "display_entities": list(plan.display_entities or semantic.markers),
                    "requested_metrics": [],
                    "topic": None,
                    "selectors": list(dict.fromkeys([*(plan.selectors or []), "ALL"])),
                })
            semantic_changes.append("tier_to_model")
        if semantic.clarification_needed and plan.intent.value == "general_health_question" and not continuing:
            plan = plan.model_copy(update={"intent": IntentType.ambiguous_clarification})
        # Carry earlier markers only when the new turn reasons about them ("but my fasting
        # glucose is normal?"), never into a plain lookup ("what about my creatinine?").
        refers_back = bool(re.search(r"\b(?:that|it|this|those|these|same)\b", payload.message or "", re.I))
        carrying = (continuing or refers_back or bool(_CONTRAST_OPENER.match(payload.message or ""))) and (
            semantic.goal_from_cue and semantic.primary_goal.value not in {"LOOKUP", "GENERAL_EDUCATION"}
        )
        plan = _carry_conversation_markers(plan, conv_state, carrying, _previous_entities(conv))
        plan, related_codes = _add_related_markers(plan, semantic)
        # One answer-tier decision per turn, from reasoning requirements (FAST / STANDARD /
        # DEEP), recomputed every turn; deterministic answers stay deterministic.
        tier_assessment = assess_answer_complexity(
            routing_message,
            semantic,
            plan,
            conversation_markers=list(plan.conversation_entities or []),
            continuing=bool(continuing),
        )
        plan = select_answer_tier(plan, tier_assessment)
        eval_turn["tier_assessment"] = tier_assessment
        eval_turn["semantic_plan"] = semantic
        eval_turn["semantic_changes"] = semantic_changes
        self._progress.timing.marks["semantic"] = int((time.perf_counter() - semantic_started) * 1000)
        self._progress.timing.execution_path = semantic.execution_path.value
        logger.info(
            "semantic_plan goal=%s secondary=%s topics=%s personalization=%s temporal=%s required=%s optional=%s "
            "path=%s clarify=%s changes=%s",
            semantic.primary_goal.value,
            [g.value for g in semantic.secondary_goals],
            semantic.health_topics[:6],
            semantic.personalization.value,
            semantic.temporal_requirement.value,
            [s.value for s in semantic.required_sources],
            [s.value for s in semantic.optional_sources],
            semantic.execution_path.value,
            semantic.clarification_reason,
            semantic_changes,
        )
        from app.pipeline.dev_trace import trace

        trace(
            "PLAN",
            sources=list(plan.data_sources or []),
            entities=list(plan.requested_metrics or [])[:12],
            time_scope=plan.time_scope,
        )
        self._progress.measure("planning")
        self._progress.set_context(plan, follow_up=follow_up)
        self._emit_plan_stages(plan, follow_up=follow_up)
        if getattr(pre_safety, "category", None) == "diagnosis_request" and settings.assistant_quality_v2:
            plan.needs_blood = plan.needs_blood or bool(plan.requested_metrics)
            plan.needs_supershyft = plan.needs_personal_data or plan.needs_blood
        if (plan.operation or "").upper() == "PROVENANCE":
            if not plan.topic and getattr(conv, "current_marker_code", None):
                plan.topic = conv.current_marker_code
                plan.topic_name = plan.topic_name or conv.follow_up_topic_name
            plan.needs_blood = plan.needs_blood or True
            plan.needs_supershyft = True
            if (plan.topic or "") in {"cholesterol", "ldl", "hdl", "triglycerides"}:
                plan.requested_metrics = ["ldl", "hdl", "cholesterol", "triglycerides"]

        logger.debug(
            "query_plan request_id=%s intent=%s knowledge_scope=%s needs_personal_data=%s "
            "needs_supershyft=%s needs_user_uploaded=%s needs_general=%s needs_cross_source=%s topic=%s "
            "jev_called=%s jev_fallback=%s jev_intent=%s jev_operation=%s jev_source=%s "
            "jev_validated=%s jev_overridden=%s jev_latency_ms=%s",
            request_id,
            plan.intent.value,
            plan.knowledge_scope.value,
            plan.needs_personal_data,
            plan.needs_supershyft,
            plan.needs_user_uploaded,
            plan.needs_general,
            plan.needs_cross_source,
            plan.topic,
            jev_trace.called,
            jev_trace.fallback,
            jev_trace.decision.intent.value if jev_trace.decision else None,
            jev_trace.decision.operation.value if jev_trace.decision else None,
            jev_trace.decision.source.value if jev_trace.decision else None,
            jev_trace.validated,
            jev_trace.overridden,
            jev_trace.latency_ms,
        )
        eval_turn["conv"] = conv
        eval_turn["plan"] = plan
        eval_turn["jev_trace"] = jev_trace
        eval_turn["medical"] = []

        clarify = ambiguous_referent_question(conv_state, conv)
        if clarify and conv is not None:
            self.repo.add_message(conv, "user", payload.message, intent="clarification")
            self.repo.add_message(conv, "assistant", clarify, intent="clarification")
            return ChatResponse(
                conversation_id=conv.id,
                answer=clarify,
                evidence=[],
                follow_ups=[],
                meta=ChatMeta(
                    intent="clarification",
                    status="needs_clarification",
                    llm_mode="none",
                    request_id=request_id,
                ),
            )

        def _meta(**extra) -> ChatMeta:
            base = dict(
                intent=plan.intent.value,
                answer_depth=plan.answer_depth.value,
                question_type=plan.question_type,
                operations=list(plan.operations or []),
                requested_entities=list(plan.requested_metrics or []),
                request_id=request_id,
                detected_language="en",
                response_language="en",
                language_mode=payload.language_mode or "auto",
                jev_called=jev_trace.called,
                jev_fallback=jev_trace.fallback,
                jev_intent=jev_trace.decision.intent.value if jev_trace.decision else None,
                jev_source=jev_trace.decision.source.value if jev_trace.decision else None,
                jev_operation=jev_trace.decision.operation.value if jev_trace.decision else None,
                jev_confidence=jev_trace.decision.confidence if jev_trace.decision else None,
                jev_validated=jev_trace.validated,
                jev_overridden=jev_trace.overridden,
                jev_validation_error=jev_trace.validation_error,
                jev_latency_ms=jev_trace.latency_ms,
                jev_input_tokens=jev_trace.input_tokens,
                jev_output_tokens=jev_trace.output_tokens,
                router=(
                    "jev_guarded"
                    if jev_trace.called and not jev_trace.fallback and jev_trace.overridden
                    else "jev"
                    if jev_trace.called and not jev_trace.fallback
                    else "deterministic"
                ),
                requires_retrieval=bool(plan.needs_personal_data or plan.needs_user_uploaded),
                requires_personal_data=bool(plan.needs_personal_data),
                requires_historical_data=bool(plan.history),
                requires_document_search=bool(plan.needs_user_uploaded),
                conversation_context_used=bool(previous_user_message or prior_topic),
                fallback_used=bool(jev_trace.fallback),
                jev_complexity=(
                    (jev_trace.decision.complexity.value if jev_trace.decision and jev_trace.decision.complexity else None)
                    or (plan.complexity.value if plan.complexity else None)
                ),
                reasoning_depth=plan.reasoning_depth.value if plan.reasoning_depth else None,
                answer_model_tier=plan.answer_model_tier.value if plan.answer_model_tier else None,
                answer_model=None,
            )
            base.update(extra)
            if settings.is_development:
                base["debug"] = {
                    "turn_type": conv_state.turn_type.value,
                    "active_topic": (plan.domains[0] if plan.domains else None) or plan.topic or conv_state.active_domain,
                    "active_entities": list(plan.display_entities or conv_state.active_entities or []),
                    "resolved_references": conv_state.resolved_references,
                    "expected_reply_type": conv_state.expected_reply_type.value,
                    "jev_plan": {
                        "intent": jev_trace.decision.intent.value if jev_trace.decision else plan.intent.value,
                        "operation": jev_trace.decision.operation.value if jev_trace.decision else plan.operation,
                        "operations": list(plan.operations or []),
                        "complexity": plan.complexity.value if plan.complexity else None,
                        "reasoning_depth": plan.reasoning_depth.value if plan.reasoning_depth else None,
                        "model_tier": plan.answer_model_tier.value if plan.answer_model_tier else None,
                        "reasons_for_model_selection": list(plan.model_selection_reasons or []),
                    },
                    "retrieval_performed": bool(base.get("retrieval_used") or plan.needs_personal_data or plan.needs_user_uploaded),
                    "reasoner_called": bool(base.get("llm_called")),
                }
            return ChatMeta(**base)

        if plan.intent.value == "ambiguous_clarification":
            metrics = (jev_trace.decision.requested_metrics if jev_trace.decision else None) or [
                "fasting glucose",
                "post-prandial glucose",
                "HbA1c",
            ]
            question = (
                _SEMANTIC_CLARIFICATIONS.get(semantic.clarification_reason or "")
                or (jev_trace.decision.clarification_question if jev_trace.decision else None)
                or "I can look at "
                + ", ".join(metrics[:-1])
                + f", or {metrics[-1]}. Which would you like me to use?"
            )
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", question, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=question,
                evidence=[],
                follow_ups=[],
                meta=_meta(
                    status="clarification_required",
                    llm_mode="none",
                    knowledge_scope=plan.knowledge_scope.value,
                    sources_used=[],
                    llm_called=False,
                    db_status=DB_PROVIDER_NOT_CALLED,
                ),
            )

        if is_lab_source_compare(plan):
            blocked = _join_safety()
            if blocked is not None:
                return blocked
            return self._cross_source(
                principal,
                payload,
                conv,
                plan,
                request_id,
                started,
                _meta,
                doc_svc,
                completed_docs,
                response_lang,
                budget=eval_turn.get("budget"),
            )

        attached = resolve_attached_documents(
            explicit_ids=payload.document_ids,
            context_ref=payload.context_ref,
            last_document_id=getattr(conv, "last_document_id", None),
            completed_docs=completed_docs,
        )
        if plan.needs_user_uploaded:
            if attached.status == "ambiguous":
                answer = (
                    "I can compare them. Which uploaded report do you want to compare "
                    "with your latest SuperShyft report?"
                    if plan.needs_cross_source
                    else "I can use your uploaded reports. Which uploaded report would you like me to use?"
                )
                status = "cross_source_ambiguous" if plan.needs_cross_source else "document_ambiguous"
                self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                return ChatResponse(
                    conversation_id=conv.id,
                    answer=answer,
                    evidence=[],
                    follow_ups=[],
                    meta=_meta(
                        status=status,
                        llm_mode="none",
                        sources_used=["user_uploaded"] if not plan.needs_cross_source else [],
                        document_retrieval_called=False,
                        knowledge_scope="user_uploaded" if not plan.needs_cross_source else None,
                    ),
                )
            if attached.status == "missing" and not plan.needs_cross_source and not _EXPLICIT_UPLOAD.search(payload.message or ""):
                # No uploaded file, and the member did not name one: answer from their
                # structured SuperShyft data instead of "I don't have an uploaded report".
                plan = plan.model_copy(
                    update={
                        "needs_user_uploaded": False,
                        "needs_supershyft": True,
                        "needs_blood": True,
                        "needs_bio_ai": True,
                        "knowledge_scope": KnowledgeScope.personal,
                        "intent": plan.intent if plan.intent != IntentType.general_health_question else IntentType.health_scenario,
                        "history": True,
                    }
                )
                import dataclasses

                attached = dataclasses.replace(attached, status="not_needed")
            if attached.status == "missing":
                answer = (
                    "I don't have an uploaded report to compare with SuperShyft."
                    if plan.needs_cross_source
                    else "I don't have an uploaded report to use for this question."
                )
                status = "cross_source_missing_document" if plan.needs_cross_source else "document_missing"
                self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                return ChatResponse(
                    conversation_id=conv.id,
                    answer=answer,
                    evidence=[],
                    follow_ups=[],
                    meta=_meta(status=status, llm_mode="none"),
                )
            plan = plan.model_copy(
                update={
                    "document_ids": attached.document_ids,
                    "active_document_id": attached.active_document_id,
                }
            )
            if plan.document_ids:
                doc_svc.assert_owned(principal.subject_id, plan.document_ids)

        explicit_document = bool(
            payload.document_ids
            and plan.needs_user_uploaded
            and not plan.needs_cross_source
            and not (plan.needs_bio_ai or plan.needs_questionnaire or plan.needs_lifestyle)
        )
        asked_for_upload = bool(
            re.search(r"\b(uploaded|upload|pdf)\b", payload.message or "", re.I)
        )
        use_docs = bool(
            plan.needs_user_uploaded
            and attached.document_ids
            and (explicit_document or asked_for_upload or not has_supershyft_sources(plan))
        )
        if (
            payload.document_ids
            and not plan.needs_cross_source
            and re.search(r"\bpage\s+\d+\b", payload.message or "", re.I)
        ):
            # A page-specific question uses the attached document even if the planner called it general.
            use_docs = bool(attached.document_ids or payload.document_ids)
        elif plan.needs_general and not plan.needs_cross_source and not plan.needs_user_uploaded:
            use_docs = False

        if use_docs:
            blocked = _join_safety()
            if blocked is not None:
                return blocked
            self._progress.emit(ProcessingStage.reading_document, plan=plan)
            resolved = list(plan.document_ids or attached.document_ids)
            if not resolved:
                answer = "I don't have an uploaded report to use for this question."
                self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                return ChatResponse(
                    conversation_id=conv.id,
                    answer=answer,
                    evidence=[],
                    follow_ups=[],
                    meta=_meta(status="document_missing", llm_mode="none"),
                )
            docs = doc_svc.assert_owned(principal.subject_id, resolved)
            from app.documents.metadata import load_meta

            pending = [
                d
                for d in docs
                if d.extraction_status in {"not_started", "processing"}
                and not load_meta(d).get("structured_facts_ready")
            ]
            failed = [d for d in docs if d.extraction_status == "failed"]
            if pending:
                answer = document_unread(response_lang)
                status = "document_processing"
            elif failed:
                err = (failed[0].extraction_error or "")
                if "OCR" in err:
                    answer = document_ocr_unavailable(response_lang)
                    status = "document_ocr_unavailable"
                else:
                    answer = document_extraction_unavailable(response_lang)
                    status = "document_failed"
            else:
                from app.pipeline.document_answer import answer_uploaded_document
                from app.documents.query_policy import wants_document_narrative as _wants_narr

                if _wants_narr(payload.message, plan):
                    self._progress.emit(ProcessingStage.retrieving_document_section, plan=plan)
                doc_answer = answer_uploaded_document(
                    self.db,
                    user_id=principal.subject_id,
                    plan=plan,
                    message=payload.message,
                    document_ids=resolved,
                )
                if doc_answer is not None:
                    answer, document_safety_flags = self.safety.review(doc_answer.answer, payload.message)
                    self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                    self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                    self.repo.update_source_mode(conv, "user_uploaded", resolved[0])
                    logger.info(
                        "document_answer structured=%s pageindex=%s indexing=%s",
                        doc_answer.used_structured,
                        doc_answer.used_pageindex,
                        doc_answer.still_indexing,
                    )
                    return ChatResponse(
                        conversation_id=conv.id,
                        answer=answer,
                        evidence=doc_answer.evidence,
                        follow_ups=doc_answer.follow_ups,
                        meta=_meta(
                            status=doc_answer.status,
                            llm_mode=doc_answer.llm_mode,
                            sources_used=["user_uploaded"],
                            document_retrieval_called=True,
                            llm_called=doc_answer.llm_called,
                            model=doc_answer.model if doc_answer.llm_called else None,
                            provider=doc_answer.provider if doc_answer.llm_called else None,
                            answer_model=doc_answer.model if doc_answer.llm_called else None,
                            fallback_used=bool(doc_answer.fallback_reason),
                            fallback_reason=doc_answer.fallback_reason,
                            supershyft_called=False,
                            db_status=DB_PROVIDER_NOT_CALLED,
                            safety_flags=document_safety_flags,
                        ),
                    )
                hits = DocumentRetriever(self.db).retrieve(
                    principal.subject_id,
                    payload.message,
                    document_ids=resolved,
                )
                if not hits:
                    answer = document_no_match(response_lang)
                    status = "document_no_match"
                    evidence = []
                    self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                    self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                    return ChatResponse(
                        conversation_id=conv.id,
                        answer=answer,
                        evidence=[],
                        follow_ups=[],
                        meta=_meta(
                            status=status,
                            llm_mode="none",
                            sources_used=["user_uploaded"],
                            document_retrieval_called=True,
                            llm_called=False,
                            supershyft_called=False,
                            db_status=DB_PROVIDER_NOT_CALLED,
                        ),
                    )
                extracted = extract_lab_hits(hits, payload.message)
                answer = render_lab_answer(extracted, payload.message)
                evidence = []
                if extracted and answer:
                    primary = extracted[0]
                    hit = next(
                        (h for h in hits if (primary.page and h.page_start == primary.page) or primary.source_text in h.text),
                        hits[0],
                    )
                    evidence = [evidence_from_value(hit, primary)]
                else:
                    hit = hits[0]
                    excerpt = hit.text[:400]
                    answer = f"The uploaded report includes this passage: {excerpt}"
                    if hit.page_start:
                        answer += f" Source: Uploaded report · page {hit.page_start}."
                    evidence = [
                        EvidenceItem(
                            evidence_id=hit.chunk_id,
                            report_id=hit.document_id,
                            report_type="user_uploaded",
                            report_date=date.today(),
                            source="user_uploaded",
                            document_id=hit.document_id,
                            chunk_id=hit.chunk_id,
                            filename=hit.filename,
                            page_start=hit.page_start,
                            page_end=hit.page_end,
                            excerpt=excerpt,
                        )
                    ]
                status = "document_retrieved"
                from app.pipeline.document_answer import DocumentAnswer, _maybe_explain
                from app.pipeline.reasoning import explanation_requested

                doc_llm_called = False
                doc_llm_mode = "none"
                doc_model = None
                doc_provider = None
                doc_fallback = None
                if explanation_requested(plan, payload.message):
                    explained = _maybe_explain(DocumentAnswer(answer=answer, evidence=evidence), payload.message, plan)
                    answer = explained.answer
                    doc_llm_called = explained.llm_called
                    doc_llm_mode = explained.llm_mode
                    doc_model = explained.model
                    doc_provider = explained.provider
                    doc_fallback = explained.fallback_reason
                answer, document_safety_flags = self.safety.review(answer, payload.message)
                self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                self.repo.update_source_mode(conv, "user_uploaded", resolved[0])
                return ChatResponse(
                    conversation_id=conv.id,
                    answer=answer,
                    evidence=evidence,
                    follow_ups=[],
                    meta=_meta(
                        status=status,
                        llm_mode=doc_llm_mode,
                        sources_used=["user_uploaded"],
                        document_retrieval_called=True,
                        llm_called=doc_llm_called,
                        model=doc_model if doc_llm_called else None,
                        provider=doc_provider if doc_llm_called else None,
                        answer_model=doc_model if doc_llm_called else None,
                        fallback_used=bool(doc_fallback),
                        fallback_reason=doc_fallback,
                        supershyft_called=False,
                        db_status=DB_PROVIDER_NOT_CALLED,
                        safety_flags=document_safety_flags,
                    ),
                )
            evidence = [
                EvidenceItem(
                    evidence_id=d.id,
                    report_id=d.id,
                    report_type="user_uploaded",
                    report_date=date.today(),
                    source="user_uploaded",
                    document_id=d.id,
                    filename=d.original_filename,
                )
                for d in docs
            ]
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=evidence,
                follow_ups=[],
                meta=_meta(status=status, llm_mode="none"),
            )

        # Jev/semantic plan repair may run after the deterministic planner. Re-apply an
        # explicit general-only/privacy request before any personal provider is called.
        from app.pipeline.general_personalization import enforce_general_only_request

        plan = enforce_general_only_request(plan, payload.message)
        if (
            plan.intent == IntentType.general_health_question
            and plan.needs_personal_data
            and _MY_LAB_ACTION.search(payload.message or "")
            and any(is_lab_key(key) for key in plan.requested_metrics or [])
        ):
            # "How can I lower my LDL?" is about the member's own LDL: answer from their result.
            plan = plan.model_copy(update={
                "intent": IntentType.blood_marker_explanation,
                "knowledge_scope": KnowledgeScope.personal,
                "needs_blood": True,
            })
        if plan.needs_personal_data and plan.requested_metrics:
            from app.pipeline.context_builder import _with_pattern_keys

            # Retrieval fetches only requested tests, so a pattern question ("Am I iron
            # deficient?") must ask for the whole group before anything is fetched.
            widened = _with_pattern_keys(plan.raw_message or payload.message, list(plan.requested_metrics))
            if widened != list(plan.requested_metrics):
                # Fetched as context only: a related test the report lacks is not announced as missing.
                plan = plan.model_copy(update={"requested_metrics": widened})
        spec = plan.task_contract or {}
        logger.info(
            "answer_spec request_id=%s intent=%s focus=%s goal=%s personal_context=%s "
            "broad_summary=%s card_count=%s recommendations=%s",
            request_id,
            spec.get("intent"),
            spec.get("focus"),
            spec.get("goal"),
            spec.get("personal_context"),
            spec.get("broad_summary"),
            len(spec.get("card_keys") or []),
            spec.get("recommendations_requested"),
        )
        if settings.cura_model_routing_debug:
            eval_turn.setdefault("debug", {})["answer_spec"] = {
                "intent": spec.get("intent"),
                "focus": spec.get("focus"),
                "goal": spec.get("goal"),
                "personal_context": spec.get("personal_context"),
                "broad_summary": spec.get("broad_summary"),
                "card_keys": list(spec.get("card_keys") or []),
                "recommendations_requested": spec.get("recommendations_requested"),
                "length_band": spec.get("length_band"),
            }

        # Relevance-driven questionnaire enrichment: fetch lifestyle answers only when they can
        # change this answer (advice, "why", priorities, reviews), never for a plain lookup.
        if plan.knowledge_scope == KnowledgeScope.personal and should_enrich_with_questionnaire(
            payload.message,
            personal=True,
            entities=list(dict.fromkeys([*(plan.requested_metrics or []), *([plan.topic] if plan.topic else [])])),
            domains=list(plan.domains or []),
            overall=plan.intent in {IntentType.health_scenario, IntentType.broad_health_summary}
            or "overall_health" in (plan.domains or []),
        ):
            # The same relevance decision brings both the recorded lifestyle fields and the questionnaire
            # answers, so the personal context projection has them for every personal question.
            plan = plan.model_copy(update={"needs_questionnaire": True, "needs_lifestyle": True})
            eval_turn["questionnaire_enriched"] = True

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

        if plan.intent == IntentType.casual_conversation:
            answer = casual_reply(response_lang)
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=[],
                follow_ups=[],
                meta=_meta(
                    status="ok",
                    llm_mode="casual",
                    knowledge_scope=plan.knowledge_scope.value,
                    supershyft_called=False,
                    llm_called=False,
                    retrieval_status="not_required",
                    retrieval_used=False,
                ),
            )

        if general_only:
            self._progress.emit(ProcessingStage.checking_medical_evidence, plan=plan)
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
                self._progress.mark("retrieval")
                self._progress.mark("context")
                with perf.stage("context_build"):
                    context = self.builder.build(
                        principal,
                        plan,
                        db=self.db,
                        document_ids=(
                            plan.document_ids or attached.document_ids or payload.document_ids
                            if plan.needs_user_uploaded
                            else []
                        ),
                        conversation_report_id=getattr(conv, "current_report_id", None),
                        message=payload.message,
                        conversation_state=conv_state,
                    )
                self._progress.measure("retrieval")
                self._progress.measure("context")
                if context.personalization or context.health_story:
                    self._progress.emit(ProcessingStage.personalizing, plan=plan)
            except ProviderUnavailableError as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                reason = getattr(exc, "reason", None) or DB_PROVIDER_NOT_CALLED
                logger.warning(
                    "supershyft_db operation=health_context status=unavailable "
                    "request_id=%s intent=%s latency_ms=%s error=%s reason=%s invoked=true",
                    request_id,
                    plan.intent.value,
                    latency_ms,
                    "provider_unavailable",
                    reason,
                )
                if plan.general_personalization:
                    # Personal context is optional for education. A provider outage must
                    # not prevent the user from receiving the general explanation.
                    context = HealthContext(
                        intent=plan.intent,
                        answer_depth=plan.answer_depth,
                        knowledge_scope=KnowledgeScope.general,
                        data_source="general",
                        resolved_topic=plan.topic,
                        resolved_topic_name=plan.topic_name,
                    )
                    eval_turn["optional_personal_context_unavailable"] = True
                else:
                    answer = personal_data_unavailable(response_lang)
                    self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                    self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                    return ChatResponse(
                        conversation_id=conv.id,
                        answer=answer,
                        evidence=[],
                        follow_ups=[],
                        meta=_meta(
                            status="provider_unavailable",
                            llm_mode="none",
                            knowledge_scope=plan.knowledge_scope.value,
                            supershyft_called=True,
                            llm_called=False,
                            db_status=reason,
                            supershyft_record_count=0,
                            retrieval_status="provider_unavailable",
                            retrieval_used=True,
                            ihr_queried=True,
                        ),
                    )
        else:
            self._progress.mark("context")
            with perf.stage("context_build"):
                from app.pipeline.intent import BIO_KEYS

                if plan.topic in BIO_KEYS:
                    plan.needs_bio_ai = True
                    plan.needs_personal_data = True
                context = self.builder.build(
                    principal,
                    plan,
                    db=self.db,
                    document_ids=(
                        plan.document_ids or attached.document_ids or payload.document_ids
                        if plan.needs_user_uploaded
                        else []
                    ),
                    conversation_report_id=getattr(conv, "current_report_id", None),
                    message=payload.message,
                    conversation_state=conv_state,
                )
            self._progress.measure("context")

        medical_hits = []
        # Report answers rest on the person's own results only. The knowledge base is for general questions.
        report_question = bool(
            (getattr(plan, "needs_blood", False) or getattr(plan, "needs_bio_ai", False))
            and getattr(plan, "needs_personal_data", False)
        )
        use_knowledge = (
            getattr(plan, "medical_evidence_required", False) or general_answer
        ) and (settings.report_use_knowledge_base or not report_question)
        # The Medical Knowledge Library V2.3 is the curated source for the markers and Bio-AI risks being
        # discussed, so a personal question gets those passages too (never the whole library).
        library_scope = bool(report_question and not use_knowledge and getattr(plan, "needs_personal_data", False))
        if library_scope:
            use_knowledge = True
        # A personal Bio-AI question still needs the Bio-AI guide (score is not a probability, what a
        # percentile is). Only that guide is allowed here; the person's own values stay authoritative.
        explainer_only = bool(
            not use_knowledge and report_question and getattr(plan, "needs_bio_ai", False)
        )
        if explainer_only:
            use_knowledge = True
        if use_knowledge:
            with perf.stage("knowledge_lookup"):
                from app.biomarkers.medical_registry import canonical_key, chat_passages, related_ids
                from app.pipeline.evidence_inventory import requested_marker_keys

                keys = list(requested_marker_keys(payload.message))
                organ_function = bool(re.search(
                    r"\b(?:what|how) (?:does|do)\b.{0,80}\b(?:do|work|works|function|functions)\b|\binside (?:my|the|your) body\b",
                    payload.message or "",
                    re.I,
                )) and not re.search(
                    r"\b(?:result|results|report|reports|score|scores|level|levels|value|values|reading|readings)\b",
                    payload.message or "",
                    re.I,
                )
                from app.pipeline.lab_parameters import FAMILY_QUERY_KEYS

                named_markers = [key for key in keys if key not in FAMILY_QUERY_KEYS]
                organ_only = organ_function and not named_markers
                if organ_only:
                    # "What does my liver do?" is organ education. Do not pull ALT because the liver family lists it first.
                    keys = []
                else:
                    if organ_function:
                        keys = named_markers
                    topic_key = getattr(plan, "topic", None)
                    if topic_key and topic_key not in keys and not (organ_function and topic_key not in named_markers):
                        keys.insert(0, topic_key)
                if not organ_only and re.search(r"\bmetabolic age\b", payload.message or "", re.I) and "metabolic_age" not in keys:
                    keys.insert(0, "metabolic_age")
                if not organ_only:
                    keys += [getattr(r, "code", None) for r in (context.bio_ai_risks or []) if getattr(r, "code", None) and not keys][:2]
                if not keys and not organ_only:
                    keys = [k for k in [*(context.requested_entity_codes or []), *(context.display_entity_codes or [])] if k][:3]
                if not keys and not organ_only:
                    # Food advice: the passages for the results outside their range that food can influence.
                    keys = [
                        m.key for m in (context.markers or [])
                        if getattr(m, "flag", None) is not None and str(getattr(m.flag, "value", m.flag)) in {"low", "high"} and m.value is not None
                    ][:3]
                food_question = bool(re.search(r"\b(eat|diet|food|foods|nutrition|meal|meals)\b", (payload.message or "").lower()))
                for key in ([] if food_question or organ_only else list(keys)):
                    for other in related_ids(key)[:4]:
                        if other not in keys:
                            keys.append(other)
                sides = {}
                for m in context.markers or []:
                    flag = str(getattr(m.flag, "value", m.flag))
                    if flag in {"low", "high", "normal"} and m.value is not None:
                        sides[canonical_key(m.key) or m.key] = flag
                context.medical_passages = chat_passages(payload.message, keys[:8], sides)
            medical_hits = []
            ContextMerger().merge_into(context, plan, principal.subject_id)
        # Recent user statements ("I now work out 5 days a week") supersede older questionnaire answers.
        context.recent_user_messages = [
            m.content for m in sorted(getattr(conv, "messages", None) or [], key=lambda m: (m.created_at or m.id, m.id))
            if m.role == "user"
        ][-4:]
        eval_turn["medical"] = medical_hits
        eval_turn["context"] = context
        context.conversation_turn = conv_state.turn_type.value if conv_state else None
        context.user_tone = tone.tone
        rewrite_angle = None
        if tone.wants_rewrite:
            from app.pipeline.tone_signals import pick_angle

            previous_answer = self.memory.last_assistant_message(conv)
            if previous_answer:
                context.rewrite_previous_answer = re.sub(r"\s+", " ", previous_answer.replace('"', "'")).strip()[:1400]
                rewrite_angle = pick_angle(conv_state.explanations_tried)
                context.rewrite_angle = rewrite_angle
        context.semantic_plan = semantic.model_dump(mode="json") | {
            "markers": semantic.markers,
            "bio_ai": semantic.bio_ai,
            "concepts": semantic.concepts,
            "domains": semantic.domains,
            "conversation_markers": [
                k for k in (plan.conversation_entities or []) if k not in set(plan.display_entities or [])
            ] if carrying else [],
            "related_markers": related_codes,
        }

        routing_note = None
        if jev_trace.decision:
            routing_note = jev_trace.decision.model_dump_json()
        from app.pipeline.safety import explicit_diagnosis_request

        # The classifier sometimes labels "what does this result mean?" as a diagnosis request.
        # Replace the answer only when the user actually asks to be diagnosed.
        diagnosis_restraint = settings.assistant_quality_v2 and explicit_diagnosis_request(payload.message)
        if plan.history:
            self._progress.emit(ProcessingStage.analyzing_trends, plan=plan)
        elif plan.needs_cross_source:
            self._progress.emit(ProcessingStage.comparing_results, plan=plan)
        if plan.needs_personal_data and not general_answer:
            # Stream clients can show the user's own values while the explanation is written.
            try:
                self._progress.preview(AnswerPreview(findings=preview_findings(plan, context)))
            except Exception:
                logger.debug("answer_preview_failed request_id=%s", request_id, exc_info=True)
        # Retrieval can reveal complexity that was not visible to the initial router.
        # Promote before the first answer-model call so clearly complex turns do not
        # pay for STANDARD_MEDICAL and then a second DEEP generation.
        plan = promote_for_retrieved_complexity(plan, context)
        eval_turn["routing_plan"] = plan
        blocked = _join_safety()
        if blocked is not None:
            return blocked
        self._progress.set_context(plan, follow_up=follow_up)
        self._progress.emit(ProcessingStage.reasoning, plan=plan)
        self._progress.mark("reasoner")
        self._stream_cb = None
        if settings.chat_streaming_mode == "tokens_answer" and settings.enable_llm:
            from app.pipeline.topic_risk import is_high_risk_topic

            token_cb = getattr(self._progress, "token_callback", None)
            if token_cb is not None and not is_high_risk_topic(payload.message):
                self._stream_cb = token_cb
        ref = payload.context_ref
        if ref is not None and ref.entry_point:
            context.screen_context = {
                "entry_point": ref.entry_point,
                "category": ref.category_id,
                "sections_already_shown": list(ref.displayed_sections or []),
            }
        with perf.stage("reasoner"):
            reasoned = self.reasoner.run(
                message=payload.message,
                plan=plan,
                context=context,
                conversation_summary=conversation_summary,
                response_lang=response_lang,
                routing_note=routing_note,
                medical_hits=medical_hits,
                general_only=general_answer,
                diagnosis_restraint=diagnosis_restraint,
                budget=eval_turn.get("budget"),
                complete_answer=self._complete_answer,
                on_token=getattr(self._progress, "token_callback", None),
            )
        self._progress.measure("reasoner")
        answer = reasoned.answer
        # Developer trace of where answer quality is gained or lost (never sent in production).
        eval_turn["answer_stages"] = {
            "path": reasoned.llm_mode,
            "llm_called": bool(reasoned.llm_called),
            "model_tier": plan.answer_model_tier.value if plan.answer_model_tier else None,
            "raw_llm_answer": (reasoned.llm_result.answer if reasoned.llm_result else None),
            "reasoner_answer": answer,
        }
        llm_result = reasoned.llm_result
        eval_turn["llm_result"] = llm_result
        llm_called = reasoned.llm_called
        llm_mode = reasoned.llm_mode
        fallback_reason = reasoned.fallback_reason
        answer_client = reasoned.answer_client
        model_fallback_used = reasoned.model_fallback_used
        medical_llm_latency_ms = reasoned.latency_ms
        if getattr(reasoned, "first_token_ms", None) is not None:
            self._progress.timing.marks["first_token"] = reasoned.first_token_ms
        eval_turn["model_escalated"] = reasoned.model_escalated
        eval_turn["final_tier"] = getattr(reasoned, "answer_tier", None)
        eval_turn["model_fallback_used"] = bool(reasoned.model_fallback_used)
        eval_turn["escalation_reason"] = reasoned.escalation_reason
        if llm_result and getattr(llm_result, "parse_error", None):
            logger.error(
                "llm_structured_output_contract_violation request_id=%s parse_error=%s",
                request_id,
                llm_result.parse_error,
            )
        eval_turn["diagnosis_restraint"] = diagnosis_restraint

        approved_recommendations = list(context.recommendations)
        recommendation_flags: list[str] = []
        escalation = None
        if llm_result and llm_result.recommendation_candidates:
            recommendation_result = self.recommendations.validate(
                llm_result.recommendation_candidates,
                context,
            )
            approved_recommendations.extend(recommendation_result.approved)
            recommendation_flags.extend(recommendation_result.flags)
            escalation = llm_result.escalation

        self._progress.emit(ProcessingStage.checking_safety, plan=plan)
        self._progress.mark("validation")
        with perf.stage("safety"):
            answer, flags, grounding_flags = self.validator.validate(
                answer,
                message=payload.message,
                plan=plan,
                context=context,
                medical_hits=medical_hits,
                llm_called=llm_called,
                pre_safety=pre_safety,
            )

        eval_turn.setdefault("answer_stages", {})["post_validator_answer"] = answer
        critical_flags, critical_escalation = self.safety.scan_critical_context(context)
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
                testing_option, diagnostics_trace, _test_need = self.testing_options.evaluate(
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
        if llm_result and llm_result.follow_up_questions:
            for question in llm_result.follow_up_questions:
                text = question.strip()
                if not text:
                    continue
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
        self._progress.measure("validation")
        self._progress.emit(ProcessingStage.composing_response, plan=plan)
        self._progress.mark("compose")
        pre_compose_answer = answer
        with perf.stage("composition"):
            answer, suggestions, presentation = self.composer.compose(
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
                        q for q in self.memory.user_messages(conv) if q.strip() != (payload.message or "").strip()
                    ],
                    shown_follow_ups=list(getattr(conv_state, "suggested_follow_ups", None) or []),
                    member_findings=self._member_findings(principal, plan, context),
                )
        suggestions = _topic_follow_ups(suggestions, payload.message, pre_compose_answer)
        suggestions = [item for item in suggestions if not _GENERIC_FOLLOW_UP.search(getattr(item, "text", "") or "")]
        from app.pipeline.followup_generator import is_cross_source

        suggestions = [item for item in suggestions if not is_cross_source(getattr(item, "text", "") or "")]
        from app.pipeline.tone_signals import trim_follow_ups

        suggestions = trim_follow_ups(suggestions, tone.tone, bool(rewrite_angle))
        suggestions = suggestions[:4]
        if presentation is not None:
            presentation.suggestion_chips = [item.text for item in suggestions if getattr(item, "text", None)]
            if presentation.summary and presentation.summary.strip() != (answer or "").strip():
                presentation.summary = answer
            presentation.overall_summary = None
        self._progress.measure("compose")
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
        safety_caution = getattr(pre_safety, "caution", None)
        if not safety_caution and safe_mode:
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
        critical_first = self.safety.critical_notice(context, reply_language)
        if critical_first and not answer.startswith(critical_first):
            answer = f"{critical_first}\n\n{answer}"

        micro_insight = compose_micro_insight(
            plan=plan,
            context=context,
            presentation=presentation,
            llm_called=llm_called,
        )
        if micro_insight and not presentation.personal_relevance:
            presentation.personal_relevance = micro_insight

        turn_experience = self.experience_orchestrator.build(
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
        if turn_experience.stream_policy.value == "SEMANTIC_BLOCKS" and not getattr(self._progress, "tokens_streamed", False):
            # Once the answer has streamed as text, blocks built from the same answer would repeat it.
            for block in turn_experience.blocks:
                self._progress.experience_block(block)

        user_message, assistant_message = self.repo.add_turn_messages(
            conv,
            user_content=payload.message,
            assistant_content=answer,
            intent=plan.intent.value,
        )
        eval_turn["user_message_id"] = user_message.id
        eval_turn["assistant_message_id"] = assistant_message.id
        self.repo.update_follow_up(
            conv,
            context.resolved_topic or plan.topic,
            context.resolved_topic_name or plan.topic_name,
            commit=False,
        )
        selected_report_id = None
        if context.status != "ambiguous":
            selected_report_id = context.evidence[0].report_id if context.evidence else plan.report_id
        follow = suggestions[0] if suggestions else None
        expected = ExpectedReplyType.none
        if follow and follow.expected_reply_type:
            try:
                expected = ExpectedReplyType(follow.expected_reply_type)
            except ValueError:
                expected = ExpectedReplyType.none
        if context.status == "ambiguous":
            # The answer asked which report to use; the next turn is that choice.
            expected = ExpectedReplyType.report_choice
        if expected == ExpectedReplyType.none and follow and follow.handling_path == "CONTINUE_INTERPRETATION":
            if re.search(r"\b(symptoms?|medication|supplement)\b", follow.text or "", re.I):
                expected = ExpectedReplyType.clinical_context
        next_state = persistable_state(
            conv_state,
            suggested=[item.text for item in (suggestions or []) if getattr(item, "text", None)],
            plan_topic=context.resolved_topic or plan.topic,
            plan_domains=list(plan.domains or []),
            plan_entities=discussed_entities(plan, context),
            plan_intent=plan.intent.value,
            user_message=payload.message,
            assistant_summary=(presentation.headline if presentation else None)
            or (f"Discussed {plan.topic_name}" if plan.topic_name else None),
            follow_up=follow.text if follow else None,
            expected_reply_type=expected,
            expected_handling_path=follow.handling_path if follow else None,
            report_id=selected_report_id,
            prior_personal=bool(plan.needs_personal_data),
            last_surfaced_catalog_id=testing_option.catalog_id if testing_option else None,
            last_surfaced_catalog_name=testing_option.display_name if testing_option else None,
            communication_style=(
                context.personalization.communication_preference.value if context.personalization else None
            ),
            recent_context_notes=(
                list(context.personalization.recent_user_context.notes)
                if context.personalization
                else None
            ),
            session_goal_code=(
                context.personalization.primary_health_goal
                if context.personalization and context.personalization.goal_source
                and context.personalization.goal_source.value == "conversation"
                else None
            ),
            current_concern=experience.current_concern,
            response_depth=experience.depth.value,
            conversation_goal=experience.goal.value,
            explained_entities=list(experience.relevant.requested_keys),
            stated_measurements=stated_measurement_keys(answer, context.markers),
            topic_summary=experience.topic_summary.text if experience.topic_summary else None,
        )
        tried = list(conv_state.explanations_tried or [])
        if rewrite_angle:
            tried = list(dict.fromkeys([*tried, rewrite_angle]))
        from app.pipeline.tone_signals import FRUSTRATED

        upset = rewrite_angle or tone.tone == FRUSTRATED
        next_state = next_state.model_copy(update={
            "user_tone": tone.tone,
            "explanations_tried": [] if conv_state.turn_type.value in {"NEW_QUESTION", "TOPIC_SWITCH"} and not rewrite_angle else tried[-6:],
            "frustration_count": (conv_state.frustration_count + 1) if upset else 0,
            "reply_language": reply_language if reply_language != "en" else None,
        })
        self.repo.update_conversation_state(
            conv,
            next_state.model_dump_json(),
            commit=False,
        )
        self.repo.update_context_state(
            conv,
            marker_code=context.resolved_topic or plan.topic,
            report_id=selected_report_id,
            summary=self.memory.updated_summary(
                conv,
                plan.intent.value,
                context.resolved_topic_name or plan.topic_name,
            ),
            commit=False,
        )

        latency = int((time.perf_counter() - started) * 1000)
        subject_hash = subject_ref(principal.subject_id)
        from app.pipeline.retrieval_executor import audit_request

        audit_request(
            principal=principal,
            conversation_id=conv.id,
            sources=list(plan.data_sources or context.meta.sources or []),
            records=len(context.markers) + len(context.bio_ai_risks) + len(context.questionnaire),
            model_tier=plan.answer_model_tier.value if plan.answer_model_tier else None,
            success=True,
        )
        if settings.is_development:
            logger.info(
                "chat_dev auth_provider=%s subject_id=%s model_tier=%s model=%s jev_intent=%s "
                "supershyft_called=%s request_id=%s",
                (settings.auth_provider or "mock").strip().lower(),
                subject_hash,
                plan.answer_model_tier.value if plan.answer_model_tier else None,
                (
                    answer_client.model
                    if answer_client and llm_called
                    else (model_id_for_tier(plan.answer_model_tier) if plan.answer_model_tier else None)
                ),
                jev_trace.decision.intent.value if jev_trace.decision else plan.intent.value,
                bool(plan.needs_personal_data),
                request_id,
            )
        logger.info(
            "chat request_id=%s conversation_id=%s subject_id=%s intent=%s provider=%s latency=%s "
            "jev_called=%s jev_fallback=%s jev_ms=%s llm_ms=%s",
            request_id,
            conv.id,
            subject_hash,
            plan.intent.value,
            settings.health_provider,
            latency,
            jev_trace.called,
            jev_trace.fallback,
            jev_trace.latency_ms,
            medical_llm_latency_ms,
        )
        logger.info(
            "conversation_state turn_type=%s active_topic=%s active_entities=%s resolved_references=%s "
            "expected_reply_type=%s jev_plan=%s retrieval_performed=%s reasoner_called=%s",
            conv_state.turn_type.value,
            (plan.domains[0] if plan.domains else None) or plan.topic or conv_state.active_domain,
            list(plan.display_entities or conv_state.active_entities or []),
            conv_state.resolved_references,
            (follow.expected_reply_type if follow else conv_state.expected_reply_type.value),
            list(plan.operations or []) or (jev_trace.decision.operation.value if jev_trace.decision else plan.operation),
            bool(plan.needs_personal_data or plan.needs_user_uploaded),
            "yes" if llm_called else "no",
        )
        self.repo.add_audit(
            request_id=request_id,
            subject_id_hash=subject_hash,
            conversation_id=conv.id,
            intent=plan.intent.value,
            provider=settings.health_provider,
            latency_ms=latency,
            error_code=None,
        )

        evidence = [EvidenceItem.model_validate(e.model_dump()) for e in context.evidence]
        seen_ev = set()
        uniq_ev = []
        for item in evidence:
            key = (item.report_id, item.marker, item.source, item.page_start)
            if key in seen_ev:
                continue
            seen_ev.add(key)
            uniq_ev.append(item)
        evidence = uniq_ev
        sources = ["supershyft"] if plan.needs_personal_data else ["general"]
        if plan.needs_user_uploaded and "user_uploaded" not in sources:
            sources.append("user_uploaded")
        requested = []
        if plan.needs_general:
            requested.append("general")
        if plan.needs_supershyft or plan.needs_personal_data:
            requested.append("supershyft")
        if plan.needs_user_uploaded:
            requested.append("user_uploaded")
        if general_only:
            db_status = DB_PROVIDER_NOT_CALLED
        elif (settings.health_provider or "").lower() != "supershyft":
            db_status = DB_PROVIDER_NOT_CALLED
        elif plan.needs_personal_data and not evidence and context.missing:
            db_status = DB_NO_RECORDS
        elif plan.needs_personal_data:
            db_status = "ok"
        else:
            db_status = DB_PROVIDER_NOT_CALLED
        if plan.needs_personal_data and not evidence and context.missing:
            if "can't access your personal SuperShyft" in answer:
                answer = personal_data_not_found(response_lang)
        logger.debug(
            "query_result request_id=%s supershyft_invoked=%s records=%s evidence=%s source=%s db_status=%s",
            request_id,
            bool(plan.needs_personal_data),
            len(evidence),
            len(evidence),
            sources,
            db_status,
        )
        if plan.needs_user_uploaded and (plan.document_ids or attached.document_ids):
            mode = "cross" if has_supershyft_sources(plan) else "user_uploaded"
            self.repo.update_source_mode(
                conv, mode, (plan.document_ids or attached.document_ids)[0]
            )
        else:
            self.repo.update_source_mode(conv, "supershyft" if plan.needs_personal_data else "general")
        usage = (getattr(answer_client, "last_usage", {}) or {}) if llm_called and answer_client else {}
        reported = bool(usage.get("usage_reported"))
        return ChatResponse(
            conversation_id=conv.id,
            answer=answer,
            evidence=evidence,
            follow_ups=suggestions,
            # The house answer already carries advice tied to the findings; separate cards would repeat it.
            recommendations=[] if plan.knowledge_scope == KnowledgeScope.personal else approved_recommendations,
            presentation=presentation,
            experience=turn_experience,
            testing_option=testing_option,
            meta=_meta(
                status=context.status,
                llm_mode=llm_mode,
                sources_used=sources,
                knowledge_scope=plan.knowledge_scope.value,
                sources_requested=requested,
                llm_called=llm_called,
                supershyft_called=bool(plan.needs_personal_data),
                document_retrieval_called=bool(plan.needs_user_uploaded),
                db_status=db_status,
                supershyft_record_count=len(evidence) if plan.needs_personal_data else 0,
                safety_flags=flags,
                safety_mode=SafetyLayer.request_safety_mode(pre_safety),
                safety_caution=safety_caution,
                response_language=response_language,
                recommendation_flags=recommendation_flags,
                grounding_flags=grounding_flags,
                escalation=escalation,
                response_mode=presentation.mode.value if presentation else plan.response_mode,
                model=(answer_client.model if answer_client and llm_called else None),
                provider=settings.resolved_llm_provider() if llm_called else None,
                input_tokens=usage.get("input_tokens") if reported else None,
                output_tokens=usage.get("output_tokens") if reported else None,
                cached_tokens=usage.get("cached_tokens") if reported else None,
                token_usage="provider" if reported else ("unavailable" if llm_called else None),
                estimated_cost_usd=(
                    estimate_cost_usd(
                        answer_client.model,
                        int(usage["input_tokens"]),
                        int(usage["output_tokens"]),
                    )
                    if reported
                    and answer_client
                    and usage.get("input_tokens") is not None
                    and usage.get("output_tokens") is not None
                    else None
                ),
                model_fallback_used=model_fallback_used if llm_called else None,
                fallback_reason=fallback_reason,
                answer_model=answer_client.model if answer_client and llm_called else None,
                answer_model_tier=(
                    plan.answer_model_tier.value if plan.answer_model_tier else None
                ),
                reasoning_depth=plan.reasoning_depth.value if plan.reasoning_depth else None,
                medical_llm_latency_ms=medical_llm_latency_ms,
                retrieval_used=bool(plan.needs_personal_data or plan.needs_user_uploaded),
                retrieval_sources=sources,
                ihr_queried=bool(plan.needs_personal_data),
                documents_queried=bool(plan.needs_user_uploaded),
                source_outcomes=list(context.source_outcomes or []),
                conversation_goal=experience.goal.value,
                response_depth=experience.depth.value,
                next_conversation_action=experience.next_action.value,
            ),
        )

    def _cross_source(
        self,
        principal,
        payload,
        conv,
        plan,
        request_id,
        started,
        _meta,
        doc_svc,
        completed_docs,
        response_lang,
        budget=None,
    ):
        attached = resolve_attached_documents(
            explicit_ids=payload.document_ids,
            context_ref=payload.context_ref,
            last_document_id=getattr(conv, "last_document_id", None),
            completed_docs=completed_docs,
        )
        resolved = list(attached.document_ids)
        if attached.status == "ambiguous":
            latest_id = None
            if re.search(r"latest uploaded", payload.message, re.I):
                from app.pipeline.document_select import latest_uploaded_by_test_date

                latest_id = latest_uploaded_by_test_date(self.db, principal.subject_id, completed_docs)
            if latest_id:
                resolved = [latest_id]
            else:
                answer = (
                    "I can compare them. Which uploaded report do you want to compare "
                    "with your latest SuperShyft report?"
                )
                self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
                self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
                return ChatResponse(
                    conversation_id=conv.id,
                    answer=answer,
                    evidence=[],
                    follow_ups=[],
                    meta=_meta(status="cross_source_ambiguous", llm_mode="none"),
                )
        if attached.status == "missing" or not resolved:
            answer = "I don't have an uploaded report to compare with SuperShyft."
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=[],
                follow_ups=[],
                meta=_meta(status="cross_source_missing_document", llm_mode="none", sources_used=["supershyft"]),
            )
        docs = doc_svc.assert_owned(principal.subject_id, resolved)
        self._progress.emit(ProcessingStage.comparing_results, plan=plan)
        from app.documents.metadata import load_meta
        from app.documents.lookup import lookup_facts
        from app.documents.uploaded_context import context_from_row

        pending = [
            d
            for d in docs
            if d.extraction_status in {"not_started", "processing"}
            and not load_meta(d).get("structured_facts_ready")
        ]
        if pending:
            answer = document_unread()
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=[],
                follow_ups=[],
                meta=_meta(status="document_processing", llm_mode="none", sources_used=["user_uploaded"]),
            )
        if any(d.extraction_status == "failed" for d in docs):
            answer = document_extraction_unavailable()
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=[],
                follow_ups=[],
                meta=_meta(
                    status="document_failed",
                    llm_mode="none",
                    sources_used=["user_uploaded"],
                    retrieval_status="extraction_failed",
                    documents_queried=True,
                ),
            )

        topic = plan.topic
        query = payload.message if not topic else f"{plan.topic_name or topic} {payload.message}"
        contexts = [context_from_row(d) for d in docs]
        from app.pipeline.lab_parameters import retrieval_keys

        fact_keys = retrieval_keys(topic) or ([topic] if topic else None)
        structured_facts = lookup_facts(contexts, keys=fact_keys)
        uploaded_keys = {
            (item.canonical_code or "").lower()
            for item in structured_facts
            if item.canonical_code
        }
        hits = []
        ext = None
        ext_hit = None
        if not structured_facts:
            hits = DocumentRetriever(self.db).retrieve(
                principal.subject_id, query, document_ids=resolved, limit=5
            )
            for h in hits:
                uploaded_keys |= extract_keys_present(h.text)
                if topic:
                    found = extract_marker_from_text(h.text, topic, page=h.page_start)
                    if found and (ext is None or found.confidence == "high"):
                        ext = found
                        ext_hit = h
            if ext is None:
                ext_hit = hits[0] if hits else None

        from app.contracts.common import IntentType

        try:
            ss_plan = plan.model_copy(
                update={
                    "needs_blood": True,
                    "needs_bio_ai": False,
                    "needs_lifestyle": False,
                    "needs_supershyft": True,
                    "needs_user_uploaded": False,
                    "needs_cross_source": False,
                    "history": False,
                    "intent": IntentType.latest_result,
                    "knowledge_scope": KnowledgeScope.personal,
                }
            )
            if not topic and uploaded_keys and not ss_plan.requested_metrics:
                # "Compare my report with SuperShyft": fetch the markers the uploaded report has,
                # otherwise the SuperShyft side is empty and every marker reads as "not found".
                ss_plan = ss_plan.model_copy(update={"requested_metrics": sorted(uploaded_keys)})
            context = self.builder.build(
                principal, ss_plan, db=self.db, document_ids=payload.document_ids
            )
        except ProviderUnavailableError:
            answer = personal_data_unavailable()
            self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
            self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
            return ChatResponse(
                conversation_id=conv.id,
                answer=answer,
                evidence=[],
                follow_ups=[],
                meta=_meta(
                    status="provider_unavailable",
                    llm_mode="none",
                    sources_used=["supershyft"],
                    retrieval_status="provider_unavailable",
                    retrieval_used=True,
                    ihr_queried=True,
                ),
            )
        context.uploaded_documents = contexts

        ss_marker = next((m for m in context.markers if topic and m.key == topic), None)
        ss_date = None
        for e in context.evidence:
            if e.source == "user_uploaded" or e.report_type == "uploaded_document":
                continue
            if e.marker and e.report_date:
                ss_date = e.report_date
            if topic and e.marker and topic.replace("_", " ") in (e.marker or "").lower().replace("_", " "):
                ss_date = e.report_date
                break
        from app.contracts.blood import BloodMarker
        from app.contracts.common import MarkerFlag

        if ss_marker is None:
            ss_sv = marker_to_source(
                BloodMarker(id="missing", key=topic or "unknown", name=NAMES.get(topic or "", topic or "marker"), value=None, flag=MarkerFlag.missing),
                ss_date,
            )
        else:
            ss_sv = marker_to_source(ss_marker, ss_date)

        filename = docs[0].original_filename if docs else "uploaded.pdf"
        doc_id = resolved[0]
        result = None
        answer = ""
        if structured_facts:
            from app.pipeline.lab_parameters import retrieval_keys

            evidence_dates = {
                (e.marker or "").lower(): e.report_date
                for e in context.evidence
                if e.source == "ihr" and e.marker and e.report_date
            }
            panel_dates = [e.report_date for e in context.evidence if e.source == "ihr" and e.report_date]
            panel_date = max(panel_dates) if panel_dates else ss_date
            stamped = []
            for marker in context.markers:
                when = evidence_dates.get((marker.name or "").lower()) or marker.measured_at or panel_date
                stamped.append(marker.model_copy(update={"measured_at": when}) if when else marker)
            context.markers = stamped
            compare_keys = retrieval_keys(topic) or ([topic] if topic else None)
            structured_results = compare_uploaded_with_blood(
                lookup_facts(contexts),
                context.markers,
                ss_date,
                keys=compare_keys,
            )
            if not topic and structured_results:
                result = structured_results[0]
                up_sv = result.source_a
                filename = next(
                    (d.original_filename for d in docs if d.id == up_sv.document_id),
                    filename,
                )
                doc_id = up_sv.document_id or doc_id
                lower = payload.message.lower()
                why = "why" in lower and "different" in lower
                answer = (
                    render_comparison(result, why=why, newer="newer" in lower)
                    if len(structured_results) == 1
                    else render_multi_comparison(structured_results, why=why, newer="newer" in lower)
                )
            elif structured_results:
                result = structured_results[0]
                up_sv = result.source_a
                filename = next(
                    (d.original_filename for d in docs if d.id == up_sv.document_id),
                    filename,
                )
                doc_id = up_sv.document_id or doc_id
            else:
                fact = structured_facts[0]
                up_sv = uploaded_fact_to_source(fact)
                filename = next(
                    (d.original_filename for d in docs if d.id == fact.source_document_id),
                    filename,
                )
                doc_id = fact.source_document_id
                result = CrossSourceComparator().compare(
                    topic or fact.canonical_code or "marker",
                    fact.display_name or NAMES.get(topic or "", topic or "marker"),
                    up_sv,
                    ss_sv,
                )
        else:
            from app.documents.value_extraction import ExtractedValue

            if ext is None:
                ext = ExtractedValue(
                    parameter=topic or "unknown",
                    name=NAMES.get(topic or "", topic or "marker"),
                    value=None,
                    unit=None,
                    source_text=(ext_hit.text[:200] if ext_hit else ""),
                    page=ext_hit.page_start if ext_hit else None,
                    date=None,
                    date_kind=None,
                    confidence="low",
                )
                filename = ext_hit.filename if ext_hit else filename
                doc_id = ext_hit.document_id if ext_hit else doc_id
            else:
                filename = ext_hit.filename if ext_hit else filename
                doc_id = ext_hit.document_id if ext_hit else doc_id
            up_sv = extracted_to_source(ext, doc_id, filename)
            result = CrossSourceComparator().compare(topic or "marker", NAMES.get(topic or "", topic or "marker"), up_sv, ss_sv)

        context.cross_source = CrossSourceFinding(
            parameter=result.parameter,
            name=result.name,
            values=[
                CrossSourceValue(
                    source=result.source_a.source,
                    value=result.source_a.value,
                    unit=result.source_a.unit,
                    measured_at=result.source_a.date,
                    document_id=result.source_a.document_id,
                    page=result.source_a.page,
                    confidence=result.source_a.confidence,
                ),
                CrossSourceValue(
                    source=result.source_b.source,
                    value=result.source_b.value,
                    unit=result.source_b.unit,
                    measured_at=result.source_b.date,
                    report_id=context.evidence[0].report_id if context.evidence else None,
                    confidence=result.source_b.confidence,
                ),
            ],
            difference=result.difference,
            direction=result.direction,
            notes=result.notes,
        )
        lower = payload.message.lower()
        if not answer:
            answer = render_comparison(
                result,
                why="why" in lower and "different" in lower,
                newer="newer" in lower,
            )
        llm_mode = "none"
        answer_client = None
        model_fallback_used = False
        cross_llm_called = False
        cross_fallback_reason = None
        # The user-visible text is the comparator. A model call here was discarded.
        if result.difference is None:
            answer += "\n\nThe measurements cannot be reliably compared until the missing unit or matching units are verified."
        else:
            answer += "\n\nThis numeric difference is not a clinical judgment about kidney function."
        if False and settings.enable_llm:
            try:
                messages = self.prompts.build(
                    context,
                    self.memory.semantic_summary(conv),
                    payload.message,
                    response_lang,
                )
                llm_result, answer_client, _used_tier, model_fallback_used = self._complete_answer(
                    messages, plan, budget=budget
                )
                llm_mode = settings.resolved_llm_provider()
                cross_llm_called = True
                # The comparator owns the numbers. The model call is kept for the trace,
                # and its wording is not allowed to add an improvement the units do not prove.
                answer = render_comparison(result)
                if result.difference is None:
                    answer += "\n\nThe measurements cannot be reliably compared until the missing unit or matching units are verified."
                else:
                    answer += "\n\nThis numeric difference is not a clinical judgment about kidney function."
            except LLMUnavailableError as exc:
                llm_mode = "deterministic_fallback"
                text = str(exc).lower()
                cross_fallback_reason = (
                    "privacy" if "personal health" in text or "zdr" in text or "privacy" in text else "model_unavailable"
                )
        if looks_like_structured_json(answer):
            answer = public_answer_text(answer)
        answer, flags = self.safety.review(answer, payload.message)
        if flags:
            logger.info("safety_flags request_id=%s flags=%s", request_id, flags)

        evidence = []
        if ext_hit:
            evidence.append(
                EvidenceItem(
                    evidence_id=ext_hit.chunk_id,
                    report_id=doc_id,
                    report_type="user_uploaded",
                    report_date=ext.date or date.today(),
                    source="user_uploaded",
                    document_id=doc_id,
                    chunk_id=ext_hit.chunk_id,
                    filename=filename,
                    page_start=ext_hit.page_start,
                    page_end=ext_hit.page_end,
                    excerpt=ext.source_text,
                    marker=NAMES.get(topic or "", topic),
                    value=up_sv.value,
                    unit=up_sv.unit,
                )
            )
        elif up_sv.document_id:
            evidence.append(
                EvidenceItem(
                    evidence_id=f"ev-{doc_id[:8]}",
                    report_id=doc_id,
                    report_type="user_uploaded",
                    report_date=up_sv.date or date.today(),
                    source="user_uploaded",
                    document_id=doc_id,
                    filename=filename,
                    page_start=up_sv.page,
                    excerpt=(up_sv.excerpt or "")[:240],
                    marker=result.name,
                    value=up_sv.value,
                    unit=up_sv.unit,
                )
            )
        for e in context.evidence:
            if e.source == "user_uploaded" or e.report_type == "uploaded_document":
                continue
            dump = e.model_dump()
            dump["source"] = "supershyft"
            label = (NAMES.get(topic or "", topic or "") or "").lower()
            if not e.marker:
                continue
            if topic and label not in (e.marker or "").lower():
                continue
            dump["marker"] = NAMES.get(topic or "", topic)
            evidence.append(EvidenceItem.model_validate(dump))

        inventory = build_inventory(principal, self.registry, plan, conv, context)
        inventory.uploaded_marker_keys = uploaded_keys
        inventory.sources = {"supershyft", "user_uploaded"}
        suggestions = self.followups.generate(plan, answer, context, inventory)
        self.repo.add_message(conv, "user", payload.message, intent=plan.intent.value)
        self.repo.add_message(conv, "assistant", answer, intent=plan.intent.value)
        self.repo.update_follow_up(conv, plan.topic, plan.topic_name)
        self.repo.update_source_mode(conv, "cross", resolved[0])
        return ChatResponse(
            conversation_id=conv.id,
            answer=answer,
            evidence=evidence,
            follow_ups=suggestions,
            meta=_meta(
                status="cross_source_comparison",
                llm_mode=llm_mode,
                sources_used=["supershyft", "user_uploaded"],
                safety_flags=flags,
                document_retrieval_called=True,
                supershyft_called=True,
                llm_called=cross_llm_called,
                fallback_reason=cross_fallback_reason,
                model=answer_client.model if answer_client and cross_llm_called else None,
                provider=settings.resolved_llm_provider() if cross_llm_called else None,
                model_fallback_used=model_fallback_used if cross_llm_called else None,
                answer_model=answer_client.model if answer_client and cross_llm_called else None,
                retrieval_used=True,
                retrieval_sources=["supershyft", "user_uploaded"],
                ihr_queried=True,
                documents_queried=True,
            ),
        )

    def _record_evaluation(self, response: ChatResponse, eval_turn: dict | None = None) -> ChatResponse:
        turn = eval_turn or getattr(self, "_eval_turn", None) or {}
        conv = turn.get("conv")
        plan = turn.get("routing_plan") or turn.get("plan")
        principal = turn.get("principal")
        payload = turn.get("payload")
        if conv is None or plan is None or principal is None or payload is None:
            timing = self._progress.finish(llm_calls=0)
            response.meta.timing = timing.model_dump(exclude_none=True)
            self._progress.emit(ProcessingStage.complete)
            return response
        meta = response.meta
        if not meta.retrieval_status:
            meta.retrieval_status = infer_retrieval_status(
                personal_required=bool(plan.needs_personal_data),
                documents_required=bool(plan.needs_user_uploaded),
                meta_status=meta.status,
                db_status=meta.db_status,
                evidence_count=len(response.evidence or []),
                has_missing=meta.db_status == DB_NO_RECORDS,
            )
        meta.retrieval_used = bool(meta.retrieval_used or plan.needs_personal_data or plan.needs_user_uploaded)
        if not meta.retrieval_sources:
            meta.retrieval_sources = list(meta.sources_used or [])
        if meta.retrieval_status == "not_required":
            meta.retrieval_used = False
            meta.ihr_queried = False
            meta.documents_queried = False
        else:
            meta.ihr_queried = bool(meta.ihr_queried if meta.ihr_queried is not None else plan.needs_personal_data)
            meta.documents_queried = bool(
                meta.documents_queried if meta.documents_queried is not None else plan.needs_user_uploaded
            )
        meta.grounding_passed = not bool(meta.grounding_flags)
        meta.safety_passed = meta.status != "safety_block" and not bool(meta.escalation)
        timing = self._progress.finish(
            llm_calls=1 if meta.llm_called else 0,
            input_tokens=meta.input_tokens,
            output_tokens=meta.output_tokens,
        )
        meta.timing = timing.model_dump(exclude_none=True)
        self._progress.emit(ProcessingStage.complete)
        medical = turn.get("medical") or []
        trace_context = turn.get("context")
        jev_trace = turn.get("jev_trace")
        if medical and not plan.needs_personal_data:
            # Cite only passages that support a claim in the answer (plan 4.7).
            medical = supporting_passages(response.answer or "", medical)
        response.provenance = build_user_provenance(plan, list(response.evidence or []), medical)
        if settings.is_development:
            context = turn.get("context")
            task_sources = [
                name
                for name, flag in (
                    ("blood", plan.needs_blood),
                    ("bio_ai", plan.needs_bio_ai),
                    ("questionnaire", plan.needs_questionnaire),
                    ("profile", plan.needs_profile or plan.needs_lifestyle),
                    ("goals", plan.needs_goals),
                    ("uploaded", plan.needs_user_uploaded),
                    ("medical", plan.needs_general or plan.medical_evidence_required),
                )
                if flag
            ]
            conv_state = turn.get("conversation_state")
            meta.debug = {
                "turn_type": conv_state.turn_type.value if conv_state else None,
                "active_topic": (plan.domains[0] if plan.domains else None) or plan.topic or (conv_state.active_domain if conv_state else None),
                "active_entities": list(plan.display_entities or (conv_state.active_entities if conv_state else []) or []),
                "resolved_references": dict(conv_state.resolved_references or {}) if conv_state else {},
                "expected_reply_type": conv_state.expected_reply_type.value if conv_state and conv_state.expected_reply_type else None,
                "jev_plan": {
                    "intent": jev_trace.decision.intent.value if jev_trace and jev_trace.decision else plan.intent.value,
                    "operation": jev_trace.decision.operation.value if jev_trace and jev_trace.decision else plan.operation,
                    "operations": list(plan.operations or []),
                    "complexity": plan.complexity.value if plan.complexity else None,
                    "reasoning_depth": plan.reasoning_depth.value if plan.reasoning_depth else None,
                    "model_tier": plan.answer_model_tier.value if plan.answer_model_tier else None,
                    "reasons_for_model_selection": list(plan.model_selection_reasons or []),
                },
                "model_router": {
                    "selected_provider": provider_for_model(meta.answer_model) if meta.llm_called else None,
                    "selected_model": meta.answer_model if meta.llm_called else None,
                    "gateway": meta.provider if meta.llm_called else None,
                },
                "tokens": {
                    "input": meta.input_tokens,
                    "output": meta.output_tokens,
                },
                "latency": {
                    "jev_ms": meta.jev_latency_ms,
                    "medical_llm_ms": meta.medical_llm_latency_ms,
                },
                "estimated_cost": meta.estimated_cost_usd,
                "escalated": bool(turn.get("model_escalated")),
                "escalation_reason": turn.get("escalation_reason"),
                "retrieval_performed": bool(meta.retrieval_used or plan.needs_personal_data or plan.needs_user_uploaded),
                "reasoner_called": bool(meta.llm_called),
                "task_plan": {
                    "domains": list(plan.domains or []),
                    "entities": list(plan.requested_metrics or []),
                    "operations": list(plan.operations or []),
                    "sources": list(task_sources),
                    "selectors": list(plan.selectors or []),
                },
                "domain_expansion": {
                    "expanded_entities": expand_requested_keys(
                        plan.requested_metrics or ([plan.topic] if plan.topic else [])
                    ),
                    "optional_entities": list(plan.optional_entities or []),
                },
                "retrieval": {
                    "found": [
                        getattr(m, "key", None)
                        for m in getattr(context, "markers", []) or []
                        if getattr(m, "key", None)
                    ],
                    "missing": [
                        {"key": getattr(item, "key", None), "reason": getattr(item, "reason", None)}
                        for item in getattr(context, "missing", []) or []
                    ],
                    "source": list(meta.retrieval_sources or meta.sources_used or []),
                },
                "health_context": {
                    "markers": [
                        getattr(m, "key", None)
                        for m in getattr(context, "markers", []) or []
                        if getattr(m, "key", None)
                    ],
                    "domains": list(getattr(context, "domains", None) or []),
                    "facts": len(getattr(context, "facts", None) or []),
                },
                "reasoner": {"called": bool(meta.llm_called)},
                "validator": {
                    "grounding_passed": meta.grounding_passed,
                    "safety_passed": meta.safety_passed,
                    "flags": list(meta.safety_flags or []) + list(meta.grounding_flags or []),
                },
                "diagnostics": (turn.get("diagnostics").model_dump(mode="json") if turn.get("diagnostics") else None),
                "personalization": (
                    {
                        "active_goal": getattr(getattr(context, "personalization", None), "primary_health_goal", None),
                        "communication_style": getattr(
                            getattr(getattr(context, "personalization", None), "communication_preference", None),
                            "value",
                            None,
                        ),
                        "lifestyle_context": (
                            getattr(context.personalization.known_lifestyle, "already_supportive", None)
                            if getattr(context, "personalization", None)
                            else None
                        ),
                        "recent_context": (
                            context.personalization.recent_user_context.notes
                            if getattr(context, "personalization", None)
                            else []
                        ),
                    }
                    if context is not None
                    else None
                ),
                "longitudinal": (
                    {
                        "baseline_available": bool(getattr(context, "baselines", None)),
                        "persistent_abnormalities": [
                            item.entity
                            for item in getattr(context, "baselines", None) or []
                            if item.persistent_abnormality
                        ],
                        "new_abnormalities": [
                            item.entity
                            for item in getattr(context, "baselines", None) or []
                            if item.newly_abnormal
                        ],
                        "improved": [
                            item.entity
                            for item in getattr(context, "baselines", None) or []
                            if "IMPROVED" in item.classification.value or item.classification.value == "RETURNED_TO_RANGE"
                        ],
                        "worsened": [
                            item.entity
                            for item in getattr(context, "baselines", None) or []
                            if item.classification.value == "WORSENED"
                        ],
                        "stable": [
                            item.entity
                            for item in getattr(context, "baselines", None) or []
                            if item.classification.value == "STABLE"
                        ],
                    }
                    if context is not None
                    else None
                ),
                "prioritization": (
                    {
                        "themes_considered": [
                            item.title for item in (getattr(response.presentation, "themes", None) or [])
                        ],
                        "goal_relevance": getattr(getattr(context, "personalization", None), "primary_health_goal", None),
                        "selected_themes": [
                            item.title
                            for item in (getattr(response.presentation, "themes", None) or [])
                            if getattr(item, "status", None) and item.status.value != "reassuring"
                        ],
                    }
                    if context is not None
                    else None
                ),
                "response": {
                    "mode": response.presentation.mode.value if response.presentation else None,
                    "themes_selected": [
                        item.title for item in (getattr(response.presentation, "themes", None) or [])
                    ],
                    "followups": [getattr(item, "text", item) for item in (response.follow_ups or [])][:4],
                    "package_suggestion": bool(response.testing_option),
                    "quiet_mode": bool(getattr(response.presentation, "quiet_mode", False)) if response.presentation else False,
                },
                "final_response_path": (
                    "llm"
                    if meta.llm_called and meta.llm_mode not in {"deterministic_fallback", "structured_blood"}
                    else meta.llm_mode or "deterministic"
                ),
                "retrieval_status": meta.retrieval_status,
                "query_plan_topic": plan.topic,
                "query_plan_intent": plan.intent.value,
                "requested_metrics": list(plan.requested_metrics or []),
                "retrieved_biomarkers": [
                    getattr(m, "key", None)
                    for m in getattr(context, "markers", []) or []
                    if getattr(m, "key", None)
                ],
                "time_operation": plan.time_operation,
                "user_message": (payload.message or "")[:160],
            }
            semantic_debug = _semantic_trace(turn, plan, meta, response, context, payload.message)
            if semantic_debug:
                meta.debug["semantic_plan"] = semantic_debug
            if context is not None and getattr(context, "answer_evidence_trace", None):
                meta.debug["answer_evidence"] = context.answer_evidence_trace
            if context is not None and getattr(context, "answer_transformations", None):
                meta.debug["answer_transformations"] = context.answer_transformations
            if turn.get("answer_stages"):
                meta.debug["answer_stages"] = {**turn["answer_stages"], "final_answer": response.answer}
        refs = []
        for item in response.evidence or []:
            refs.append(
                {
                    "source": item.source,
                    "report_id": item.report_id,
                    "document_id": item.document_id,
                    "metric": item.marker,
                    "value": item.value,
                    "unit": item.unit,
                    "date": item.report_date.isoformat() if item.report_date else None,
                    "page": item.page_start,
                }
            )
        row = self.repo.add_interaction(
            commit=False,
            conversation_id=conv.id,
            subject_id=principal.subject_id,
            detected_intent=plan.intent.value,
            routing_decision=meta.router,
            personal_data_required=bool(plan.needs_personal_data),
            retrieval_used=bool(meta.retrieval_used),
            retrieval_sources=json.dumps(meta.retrieval_sources or []),
            retrieval_operation=meta.jev_operation or plan.intent.value,
            retrieval_status=meta.retrieval_status,
            evidence_refs=json.dumps(refs) if refs else None,
            ihr_queried=bool(meta.ihr_queried),
            documents_queried=bool(meta.documents_queried),
            model_used=meta.model,
            grounding_result=json.dumps(meta.grounding_flags or []),
            grounding_passed=meta.grounding_passed,
            safety_result=json.dumps(
                {"flags": meta.safety_flags or [], "escalation": meta.escalation}
            ),
            safety_passed=meta.safety_passed,
            fallback_used=bool(meta.fallback_used or meta.jev_fallback),
            error_status=None if meta.status in {"ok", "document_retrieved", "cross_source_comparison"} else meta.status,
            request_id=meta.request_id,
            user_message_id=turn.get("user_message_id"),
            message_id=turn.get("assistant_message_id"),
        )
        fact_rows = []
        for item in response.evidence or []:
            if item.marker is None or item.value is None:
                continue
            fact_rows.append(
                {
                    "subject_id": principal.subject_id,
                    "conversation_id": conv.id,
                    "interaction_id": row.id,
                    "source": item.source or "unknown",
                    "report_id": item.report_id,
                    "document_id": item.document_id,
                    "metric": item.marker,
                    "value": str(item.value) if settings.store_health_fact_values else None,
                    "unit": item.unit,
                    "observed_at": item.report_date.isoformat() if item.report_date else None,
                    "page": item.page_start,
                }
            )
        self.repo.add_health_fact_refs(fact_rows)
        return response



def _semantic_trace(turn: dict, plan, meta, response, context, message: str) -> dict | None:
    """Developer-only trace of planning -> retrieval -> selection -> response (never sent in production)."""
    semantic = turn.get("semantic_plan")
    if semantic is None:
        return None
    evidence = getattr(context, "answer_evidence_trace", None) or {}
    retrieved = [
        name
        for name, present in (
            ("blood", bool(getattr(context, "markers", None))),
            ("bio_ai", bool(getattr(context, "bio_ai_risks", None))),
            ("questionnaire", bool(getattr(context, "questionnaire", None))),
            ("profile", bool(getattr(context, "profile", None))),
        )
        if present
    ]
    timing = meta.timing or {}
    return {
        "raw_query": (message or "")[:200],
        **semantic.trace(),
        "plan_corrections": list(turn.get("semantic_changes") or []),
        "retrieved_sources": retrieved,
        "retrieved_fact_count": len(getattr(context, "facts", None) or []),
        "selected_fact_count": evidence.get("selected_answer_fact_count"),
        "questionnaire_fields_selected": evidence.get("questionnaire_selected_keys"),
        "response_mode": response.presentation.mode.value if getattr(response, "presentation", None) else None,
        "latency_ms": {
            "planner": (timing.get("planning_ms") or 0) + (timing.get("semantic_planning_ms") or 0),
            "jev": meta.jev_latency_ms,
            "retrieval": timing.get("database_retrieval_ms"),
            "first_token": timing.get("first_token_ms"),
            "generation": meta.medical_llm_latency_ms,
            "total": timing.get("total_ms"),
        },
    }


def _attach_perf(response, eval_turn: dict, request_perf) -> None:
    """User-facing latency for this request, by stage. Numbers and labels only (no PHI)."""
    plan = eval_turn.get("plan")
    semantic = eval_turn.get("semantic_plan")
    meta = getattr(response, "meta", None)
    stages = request_perf.snapshot()
    ctx_total = stages.get("context_build_ms", 0)
    if ctx_total:
        stages["context_only_ms"] = max(0, ctx_total - stages.get("retrieval_ms", 0))
    stages.update(
        {
            "intent": getattr(getattr(plan, "intent", None), "value", None),
            "goal": getattr(getattr(semantic, "primary_goal", None), "value", None),
            "execution_path": getattr(getattr(semantic, "execution_path", None), "value", None),
            "jev_called": bool(getattr(meta, "jev_called", False)),
            "jev_ms": getattr(meta, "jev_latency_ms", None),
            "llm_called": bool(getattr(meta, "llm_called", False)),
            "status": getattr(meta, "status", None),
        }
    )
    perf.emit({k: v for k, v in stages.items() if k != "request_id"})
    if meta is not None:
        timing = dict(meta.timing or {})
        timing["stages"] = stages
        meta.timing = timing


_CONTRAST_OPENER = re.compile(r"^\s*(?:but|and|so|though|however|then|also|what about|how about|ok(?:ay)?,? but)\b", re.I)


def _previous_entities(conv) -> list[str]:
    """Entities discussed on the previous turn (from the stored conversation state)."""
    raw = getattr(conv, "conversation_state_json", None)
    found: list[str] = []
    if raw:
        try:
            data = json.loads(raw)
            found = list(data.get("active_entities") or [])
        except (ValueError, TypeError, AttributeError):
            found = []
    marker = getattr(conv, "current_marker_code", None)
    if marker and marker not in found:
        found.append(marker)
    return found


def model_routing_record(response, eval_turn) -> dict | None:
    """Structured routing telemetry for one turn: no message text, values or identifiers."""
    plan = eval_turn.get("routing_plan")
    assessment = eval_turn.get("tier_assessment")
    if plan is None:
        return None
    meta = response.meta
    stages = ((getattr(meta, "timing", None) or {}) if isinstance(getattr(meta, "timing", None), dict) else {}).get("stages") or {}
    initial = plan.initial_answer_tier or plan.answer_model_tier
    final = eval_turn.get("final_tier") or (plan.answer_model_tier if meta.llm_called else None)
    return {
        "intent": plan.intent.value if plan.intent else None,
        "complexity_score": plan.complexity_score if plan.complexity_score is not None else (assessment.score if assessment else None),
        "initial_tier": tier_name(initial) or (initial.value.lower() if initial else None),
        "answer_tier": tier_name(final) if meta.llm_called else "deterministic",
        "answer_model": meta.answer_model if meta.llm_called else None,
        "routing_reason": list(dict.fromkeys([
            *(assessment.reasons if assessment else []),
            *(r for r in plan.model_selection_reasons or [] if r.startswith(("retrieved_", "forced:"))),
        ])),
        "answer_model_ms": meta.medical_llm_latency_ms,
        "total_ms": stages.get("total_ms"),
        "input_tokens": meta.input_tokens,
        "output_tokens": meta.output_tokens,
        "estimated_cost_usd": meta.estimated_cost_usd,
        "escalated": bool(eval_turn.get("model_escalated")) or (initial is not None and final is not None and initial != final),
        "escalation_reason": eval_turn.get("escalation_reason")
        or next((r for r in plan.model_selection_reasons or [] if r.startswith("retrieved_")), None),
        "fallback_used": bool(eval_turn.get("model_fallback_used")),
    }


def _record_model_routing(response, eval_turn) -> None:
    try:
        record = model_routing_record(response, eval_turn)
    except Exception:  # noqa: BLE001 - telemetry never breaks a chat
        logger.debug("model_routing_record_failed", exc_info=True)
        return
    if record is None:
        return
    logger.info("cura_model_routing %s", json.dumps(record, sort_keys=True))
    if settings.cura_model_routing_debug and settings.is_development:
        logger.info(
            "MODEL ROUTING tier=%s model=%s score=%s reasons=%s escalated=%s",
            record["answer_tier"], record["answer_model"], record["complexity_score"],
            ", ".join(record["routing_reason"]), record["escalated"],
        )
        debug = dict(response.meta.debug or {})
        debug["model_routing"] = record
        response.meta.debug = debug


def _carry_conversation_markers(plan, conv_state, continuing: bool, previous: list[str] | None = None):
    """Follow-ups keep the markers already under discussion as supporting context.

    "Why is my HbA1c high?" -> "But my fasting glucose is normal?": the answer needs the
    HbA1c as well as the glucose. The earlier markers are read with the new ones but stay
    off the answer cards (display_entities) and are supporting, not primary, evidence.
    """
    from app.pipeline.lab_parameters import is_lab_key

    if not continuing or conv_state is None or not plan.needs_personal_data:
        return plan
    current = list(plan.requested_metrics or ([plan.topic] if plan.topic else []))
    candidates = [*(previous or []), *(conv_state.active_entities or [])]
    prior = [k for k in dict.fromkeys(candidates) if is_lab_key(k) and k not in current][:3]
    if not prior or not current:
        return plan
    return plan.model_copy(
        update={
            "requested_metrics": list(dict.fromkeys([*current, *prior])),
            "display_entities": list(plan.display_entities or current),
            "conversation_entities": list(dict.fromkeys([*(plan.conversation_entities or []), *prior])),
            "needs_blood": True,
        }
    )


def _add_related_markers(plan, semantic):
    """Read the markers that change how a named result is interpreted (glucose and HDL for
    triglycerides). They are supporting context for the model, not extra answer cards."""
    from app.pipeline.health_patterns import related_markers

    if (plan.conversation_turn or "") in {"REFERENCE_RESOLUTION", "FOLLOW_UP_QUESTION"} and re.search(
        r"\b(it|that|this)\b", plan.raw_message or "", re.I
    ):
        return plan, []
    if (
        not plan.needs_personal_data
        or not semantic.markers
        or semantic.primary_goal.value in {"LOOKUP", "GENERAL_EDUCATION", "COMPARE"}
        or plan.premise_claim
        or plan.history
        or plan.intent.value in {"trend", "previous_result", "bio_ai_comparison"}
    ):
        return plan, []
    current = list(plan.requested_metrics or semantic.markers)
    related = related_markers(list(semantic.markers))
    if not related:
        return plan, []
    return plan.model_copy(update={
        "requested_metrics": list(dict.fromkeys([*current, *related])),
        "display_entities": list(plan.display_entities or current),
        "needs_blood": True,
    }), related
