"""Inactive chat graph. Production routes still call ChatService.

The local safety node is the same gate the native path uses. Later nodes are explicit
and do not call ChatService. The graph is not compiled with a checkpointer and tracing
is turned off for every invocation.
"""

from __future__ import annotations

import os

from langgraph.graph import END, StateGraph

from app.orchestration.state import ConversationState
from app.pipeline.safety_gate import SAFETY_POOL, join_model_classifier, local_safety_decision

GRAPH_ACTIVE = False


def _silence_tracing() -> None:
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_CALLBACKS_BACKGROUND"] = "false"


def _plan_view(prepared) -> dict:
    plan = prepared.plan
    tier = getattr(plan, "answer_model_tier", None)
    return {
        "intent": plan.intent.value,
        "needs_personal_data": bool(plan.needs_personal_data),
        "needs_blood": bool(plan.needs_blood),
        "needs_bio_ai": bool(plan.needs_bio_ai),
        "needs_questionnaire": bool(plan.needs_questionnaire),
        "needs_lifestyle": bool(plan.needs_lifestyle),
        "needs_profile": bool(plan.needs_profile),
        "needs_general": bool(plan.needs_general),
        "needs_user_uploaded": bool(plan.needs_user_uploaded),
        "time_scope": plan.time_scope,
        "requested_metrics": list(plan.requested_metrics or []),
        "topic": plan.topic,
        "answer_model_tier": getattr(tier, "value", None),
        "clarification": plan.intent.value == "ambiguous_clarification" or bool(prepared.semantic.clarification_needed),
        "turn_type": prepared.conv_state.turn_type.value,
        "graph_status": "planned",
        "persisted": False,
    }


def local_safety(state: ConversationState) -> dict:
    visits = [*(state.get("node_visits") or []), "local_safety"]
    if state.get("safety_decision") is not None and state.get("safety_future") is not None:
        decision = state["safety_decision"]
        return {
            "safety_blocked": bool(decision.blocked),
            "safety_category": getattr(decision, "category", None),
            "safety_answer": getattr(decision, "answer", None),
            "persisted": False,
            "node_visits": visits,
        }
    decision, future = local_safety_decision(
        state.get("message") or "",
        SAFETY_POOL,
        state.get("previous_user_question") or state.get("previous_user_message"),
    )
    visits = [*(state.get("node_visits") or []), "local_safety"]
    return {
        "safety_blocked": bool(decision.blocked),
        "safety_category": getattr(decision, "category", None),
        "safety_decision": decision,
        "safety_answer": getattr(decision, "answer", None),
        "safety_future": future,
        "persisted": False,
        "node_visits": visits,
    }


def blocked(state: ConversationState) -> dict:
    persisted = False
    conversation_id = None
    if state.get("runtime_persist") and state.get("runtime_db") is not None and state.get("runtime_principal") is not None:
        from app.db.repositories import ConversationRepository
        from app.pipeline.conversation_state import conversation_title
        from app.pipeline.conversation_state import save_exchange

        repo = ConversationRepository(state["runtime_db"])
        conversation = repo.create(state["runtime_principal"].subject_id, title=conversation_title(state.get("message") or ""))
        answer = state.get("safety_answer") or "I can't help with that request."
        save_exchange(repo, conversation, state.get("message") or "", answer, "safety_block")
        persisted = True
        conversation_id = conversation.id
    return {
        "graph_status": "blocked",
        "persisted": persisted,
        "conversation_id": conversation_id,
        "answer": state.get("safety_answer"),
        "node_visits": [*(state.get("node_visits") or []), "blocked"],
    }


def route_and_plan(state: ConversationState) -> dict:
    """Same planner as native chat. Routing overlaps the model classifier when one is running."""
    from app.pipeline.turn_plan import build_turn_plan

    conv = None
    if state.get("runtime_conversation_id") and state.get("runtime_db") is not None and state.get("runtime_principal") is not None:
        from app.db.repositories import ConversationRepository

        try:
            conv = ConversationRepository(state["runtime_db"]).get_for_subject(
                state["runtime_conversation_id"], state["runtime_principal"].subject_id
            )
        except Exception:
            conv = None
    if state.get("runtime_prepared") is not None:
        prepared = state["runtime_prepared"]
    else:
        prepared = build_turn_plan(
            state.get("message") or "",
            conv=conv,
            document_ids=list(state.get("runtime_document_ids") or []) or None,
            context_ref=state.get("runtime_context_ref"),
        )
    return {
        **_plan_view(prepared),
        "prepared": prepared,
        "node_visits": [*(state.get("node_visits") or []), "route_and_plan"],
    }


def join_classifier(state: ConversationState) -> dict:
    """Finish the model classifier before any protected read."""
    decision, future = state.get("safety_decision"), state.get("safety_future")
    if decision is None:
        return {"node_visits": [*(state.get("node_visits") or []), "join_classifier"]}
    decision = join_model_classifier(decision, future, state.get("message") or "")
    return {
        "safety_blocked": bool(decision.blocked),
        "safety_category": getattr(decision, "category", None),
        "safety_decision": decision,
        "safety_answer": getattr(decision, "answer", None),
        "persisted": False,
        "node_visits": [*(state.get("node_visits") or []), "join_classifier"],
    }


def source_execution(state: ConversationState) -> dict:
    """Uploaded-document answers and numeric cross-source comparisons. No catch-all chat call."""
    from app.documents.service import DocumentService
    from app.pipeline.execution_path import choose_execution
    from app.pipeline.execution_path import early_reply

    prepared = state.get("prepared")
    plan = getattr(prepared, "plan", None)
    visits = [*(state.get("node_visits") or []), "source_execution"]
    if plan is None:
        return {"graph_status": "context_skipped", "node_visits": visits}
    db = state.get("runtime_db")
    principal = state.get("runtime_principal")
    doc_svc = DocumentService(db)
    completed = [
        d for d in doc_svc.list_for_user(principal.subject_id)
        if d.extraction_status == "completed" or getattr(d, "structured_facts_ready", False)
    ]
    last_document_id = None
    if state.get("runtime_conversation_id"):
        from app.db.repositories import ConversationRepository

        try:
            conv = ConversationRepository(db).get_for_subject(state["runtime_conversation_id"], principal.subject_id)
            last_document_id = getattr(conv, "last_document_id", None)
        except Exception:
            last_document_id = None
    choice = choose_execution(
        plan=plan,
        message=state.get("message") or "",
        explicit_document_ids=list(state.get("runtime_document_ids") or []),
        last_document_id=last_document_id,
        completed_docs=completed,
    )
    if prepared is not None:
        prepared.plan = choice.plan
    if choice.path in {"ordinary", "casual", "clarification"}:
        return {"graph_status": "context_skipped", "active_plan": choice.plan, "prepared": prepared, "node_visits": visits}
    if choice.path == "early_reply":
        return {
            "answer": early_reply(kind=choice.reply_kind, plan=choice.plan),
            "graph_status": "specialised",
            "llm_called": False,
            "node_visits": visits,
        }
    plan = choice.plan
    if choice.path == "cross_source":
        from types import SimpleNamespace

        from app.documents.service import DocumentService
        from app.pipeline.cross_source_execution import run_cross_source
        from app.pipeline.safety import SafetyLayer
        from app.pipeline.observability import ProgressEmitter

        payload = SimpleNamespace(
            message=state.get("message") or "",
            document_ids=list(state.get("runtime_document_ids") or []),
            context_ref=None,
            language_mode="auto",
        )
        doc_svc = DocumentService(state.get("runtime_db"))
        completed = [
            d for d in doc_svc.list_for_user(state["runtime_principal"].subject_id)
            if d.extraction_status == "completed" or d.structured_facts_ready
        ]
        outcome = run_cross_source(
            state.get("runtime_db"),
            state.get("runtime_builder"),
            SafetyLayer(),
            ProgressEmitter(),
            state.get("runtime_principal"),
            payload,
            plan,
            None,
            doc_svc,
            completed,
            "en",
        )
        return {
            "answer": outcome.answer,
            "graph_status": "cross_source",
            "llm_called": bool(getattr(outcome.meta, "llm_called", False)),
            "evidence": list(getattr(outcome, "evidence", []) or []),
            "source_mode": getattr(outcome, "source_mode", None),
            "document_id": getattr(outcome, "document_id", None),
            "topic": getattr(outcome, "topic", None),
            "topic_name": getattr(outcome, "topic_name", None),
            "node_visits": visits,
        }
    from app.pipeline.document_execution import explain_uploaded_documents

    ids = list(choice.document_ids or [])
    if not ids:
        return {"graph_status": "context_skipped", "active_plan": plan, "node_visits": visits}
    outcome = explain_uploaded_documents(
        state.get("runtime_db"),
        subject_id=state["runtime_principal"].subject_id,
        plan=plan,
        message=state.get("message") or "",
        document_ids=ids,
        response_lang="en",
    )
    from app.pipeline.safety import SafetyLayer

    answer, _flags = SafetyLayer().review(outcome.answer, state.get("message") or "")
    return {
        "answer": answer,
        "graph_status": "document",
        "llm_called": outcome.llm_called,
        "evidence": outcome.evidence,
        "follow_ups": outcome.follow_ups,
        "source_mode": outcome.source_mode,
        "document_id": outcome.document_id,
        "node_visits": visits,
    }


def _after_source(state: ConversationState) -> str:
    if state.get("graph_status") == "context_skipped":
        return "retrieve_context"
    return "persist" if state.get("runtime_persist") else "end"


def retrieve_context(state: ConversationState) -> dict:
    """Same context build as native chat. Stops before an answer or a write."""
    from app.pipeline.turn_context import build_turn_context, context_fingerprint, prepare_retrieval_plan

    prepared = state.get("prepared")
    conv = None
    if state.get("runtime_conversation_id") and state.get("runtime_db") is not None and state.get("runtime_principal") is not None:
        from app.db.repositories import ConversationRepository

        conv = ConversationRepository(state["runtime_db"]).get_for_subject(
            state["runtime_conversation_id"], state["runtime_principal"].subject_id
        )
    runtime = {
        "principal": state.get("runtime_principal"),
        "builder": state.get("runtime_builder"),
        "db": state.get("runtime_db"),
    }
    plan, _enriched = prepare_retrieval_plan(prepared.plan, state.get("message") or "")
    from app.pipeline.observability import ProgressEmitter
    from app.pipeline.observability import emit_plan_stages

    emit_plan_stages(state.get("runtime_progress") or ProgressEmitter(), plan, follow_up=False)
    general_only = (
        plan.knowledge_scope.value == "general"
        and not plan.needs_personal_data
        and not plan.needs_supershyft
        and not plan.needs_user_uploaded
        and not plan.needs_cross_source
    )
    if runtime.get("builder") is None and not general_only:
        return {
            "graph_status": "context_skipped",
            "retrieval_status": "no_principal",
            "persisted": False,
            "node_visits": [*(state.get("node_visits") or []), "retrieve_context"],
        }
    built = build_turn_context(
        builder=runtime.get("builder"),
        principal=runtime.get("principal"),
        plan=plan,
        message=state.get("message") or "",
        db=runtime.get("db"),
        document_ids=list(plan.document_ids or []),
        semantic=prepared.semantic,
        tone=prepared.tone,
        carrying=prepared.carrying,
        related_codes=prepared.related_codes,
        conversation_state=prepared.conv_state,
        conv=conv,
        memory=__import__("app.memory.conversation", fromlist=["FollowUpMemory"]).FollowUpMemory(),
        progress=state.get("runtime_progress"),
    )
    if built.provider_unavailable_reason:
        from app.core.copy import personal_data_unavailable

        return {
            "graph_status": "provider_unavailable",
            "retrieval_status": "provider_unavailable",
            "answer": personal_data_unavailable(),
            "db_status": built.provider_unavailable_reason,
            "llm_called": False,
            "persisted": False,
            "context_facts": {"missing": True},
            "node_visits": [*(state.get("node_visits") or []), "retrieve_context"],
        }
    progress = state.get("runtime_progress")
    if progress is not None and plan.needs_personal_data:
        try:
            from app.contracts.presentation import AnswerPreview
            from app.pipeline.presentation import preview_findings

            progress.preview(AnswerPreview(findings=preview_findings(plan, built.context)))
        except Exception:
            pass
    return {
        "graph_status": "context_ready",
        "retrieval_status": "ready",
        "needs_personal_data": bool(plan.needs_personal_data),
        "needs_blood": bool(plan.needs_blood),
        "needs_bio_ai": bool(plan.needs_bio_ai),
        "needs_questionnaire": bool(plan.needs_questionnaire),
        "needs_lifestyle": bool(plan.needs_lifestyle),
        "persisted": False,
        "context_facts": context_fingerprint(built.context),
        "health_context": built.context,
        "active_plan": plan,
        "rewrite_angle": built.rewrite_angle,
        "node_visits": [*(state.get("node_visits") or []), "retrieve_context"],
    }


def generate_answer(state: ConversationState) -> dict:
    """Same reasoner as native chat. The result stays inside the graph and is not persisted."""
    from langchain_core.runnables import RunnableLambda

    from app.pipeline.answer_generation import complete_structured_answer
    from app.pipeline.reasoning import ReasoningService

    context = state.get("health_context")
    plan = state.get("active_plan")
    if context is None or plan is None:
        return {
            "graph_status": "generation_skipped",
            "persisted": False,
            "node_visits": [*(state.get("node_visits") or []), "generate"],
        }

    from app.core.config import settings
    from app.pipeline.safety import explicit_diagnosis_request

    from app.pipeline.observability import stream_token_callback

    token_cb = stream_token_callback(state.get("runtime_progress"), state.get("message") or "")
    diagnosis_restraint = bool(settings.assistant_quality_v2 and explicit_diagnosis_request(state.get("message") or ""))

    def _run(_payload: dict):
        return ReasoningService().run(
            message=state.get("message") or "",
            plan=plan,
            context=context,
            complete_answer=lambda messages, plan, budget=None: complete_structured_answer(
                messages, plan, budget, stream_callback=token_cb
            ),
            general_only=getattr(plan.knowledge_scope, "value", None) == "general",
            diagnosis_restraint=diagnosis_restraint,
            on_token=token_cb,
        )

    reasoned = RunnableLambda(_run).invoke({})
    from types import SimpleNamespace

    from app.contracts.chat import ChatMeta, ChatResponse
    from app.db.session import SessionLocal
    from app.pipeline.response_preparation import prepare_validated_response
    from app.pipeline.service import ChatService
    from app.providers.registry import build_registry

    db = state.get("runtime_db")
    opened = None
    if db is None:
        opened = SessionLocal()
        db = opened
    try:
        service = ChatService(db, build_registry())
        service._progress = state.get("runtime_progress") or service._progress
        prepared_turn = state.get("prepared")
        conv = None
        if state.get("runtime_conversation_id") and db is not None and state.get("runtime_principal") is not None:
            from app.db.repositories import ConversationRepository

            conv = ConversationRepository(db).get_for_subject(
                state["runtime_conversation_id"], state["runtime_principal"].subject_id
            )
        payload = SimpleNamespace(message=state.get("message") or "", language=None, language_mode=None)
        eval_turn = {
            "answer_stages": {
                "path": reasoned.llm_mode,
                "llm_called": bool(reasoned.llm_called),
                "model_tier": plan.answer_model_tier.value if plan.answer_model_tier else None,
                "raw_llm_answer": reasoned.llm_result.answer if reasoned.llm_result else None,
                "reasoner_answer": reasoned.answer,
            },
            "model_follow_ups": list(getattr(reasoned.llm_result, "follow_ups", None) or []),
            "llm_result": reasoned.llm_result,
        }
        validated = prepare_validated_response(
            service,
            payload=payload,
            plan=plan,
            context=context,
            answer=reasoned.answer,
            llm_result=reasoned.llm_result,
            llm_called=reasoned.llm_called,
            pre_safety=state.get("safety_decision"),
            conv=conv,
            conv_state=getattr(prepared_turn, "conv_state", None),
            tone=getattr(prepared_turn, "tone", None),
            rewrite_angle=state.get("rewrite_angle"),
            principal=state.get("runtime_principal"),
            eval_turn=eval_turn,
            reasoned=reasoned,
            medical_hits=[],
        )
    finally:
        if opened is not None:
            opened.rollback()
            opened.close()
    response = ChatResponse(
        conversation_id="unpersisted",
        answer=validated.answer,
        follow_ups=list(validated.suggestions or []),
        recommendations=list(validated.approved_recommendations or []),
        presentation=validated.presentation,
        experience=validated.turn_experience,
        testing_option=validated.testing_option,
        meta=ChatMeta(
            status="ok",
            llm_mode=reasoned.llm_mode or "none",
            llm_called=bool(reasoned.llm_called),
            safety_flags=list(validated.flags or []),
            grounding_flags=list(validated.grounding_flags or []),
            escalation=getattr(validated.escalation, "value", validated.escalation) if validated.escalation else None,
            response_language=validated.response_language,
            intent=plan.intent.value,
        ),
    )
    return {
        "graph_status": "validated",
        "persisted": False,
        "llm_called": bool(reasoned.llm_called),
        "llm_mode": reasoned.llm_mode,
        "llm_result": reasoned.llm_result,
        "reasoned": reasoned,
        "answer_stages": eval_turn.get("answer_stages") or {},
        "model_follow_ups": eval_turn.get("model_follow_ups") or [],
        "answer": response.answer,
        "chat_response": response,
        "turn_bundle": {
            "plan": plan,
            "context": context,
            "suggestions": list(validated.suggestions or []),
            "presentation": validated.presentation,
            "testing_option": validated.testing_option,
            "experience": validated.experience,
            "tone": getattr(prepared_turn, "tone", None),
            "conv_state": getattr(prepared_turn, "conv_state", None),
            "reply_language": validated.reply_language,
        },
        "node_visits": [*(state.get("node_visits") or []), "generate"],
    }


def _after_safety(state: ConversationState) -> str:
    return "blocked" if state.get("safety_blocked") else "route_and_plan"


def _after_join(state: ConversationState) -> str:
    if state.get("safety_blocked"):
        return "blocked"
    intent = state.get("intent")
    if intent in {"casual_conversation", "ambiguous_clarification"}:
        return "specialised"
    if state.get("runtime_db") is not None and state.get("runtime_principal") is not None:
        if state.get("needs_cross_source") or state.get("needs_user_uploaded"):
            return "source_execution"
    if state.get("needs_user_uploaded") and not state.get("needs_personal_data") and not state.get("needs_blood"):
        return "specialised"
    if state.get("needs_cross_source") and state.get("needs_user_uploaded"):
        return "specialised"
    return "retrieve_context"


def specialised_turn(state: ConversationState) -> dict:
    """Deterministic early replies. No answer model."""
    from app.pipeline.execution_path import early_reply

    prepared = state.get("prepared")
    plan = getattr(prepared, "plan", None)
    intent = state.get("intent")
    if intent == "casual_conversation":
        kind = "casual"
    elif intent == "ambiguous_clarification":
        kind = "clarification"
    elif state.get("needs_cross_source"):
        kind = "cross_source_choice"
    else:
        kind = "document_missing"
    answer = early_reply(
        kind=kind,
        message=state.get("message") or "",
        plan=plan,
        semantic=getattr(prepared, "semantic", None),
        jev_trace=getattr(prepared, "jev_trace", None),
    )
    return {
        "answer": answer,
        "graph_status": "specialised",
        "llm_called": False,
        "llm_mode": "casual" if kind == "casual" else "none",
        "persisted": False,
        "node_visits": [*(state.get("node_visits") or []), "specialised"],
    }


def _after_retrieve(state: ConversationState) -> str:
    if state.get("graph_status") == "provider_unavailable":
        return "persist" if state.get("runtime_persist") else "end"
    return "generate" if state.get("graph_status") == "context_ready" and state.get("health_context") is not None else "end"


def persist_conversation(state: ConversationState) -> dict:
    """Write the validated turn once. Generation is not repeated if this fails."""
    from app.db.repositories import ConversationRepository
    from app.pipeline.conversation_state import conversation_title
    db = state.get("runtime_db")
    principal = state.get("runtime_principal")
    if db is None or principal is None or not state.get("answer"):
        return {"persisted": False, "node_visits": [*(state.get("node_visits") or []), "persist"]}
    repo = ConversationRepository(db)
    if state.get("runtime_conversation_id"):
        conversation = repo.get_for_subject(state["runtime_conversation_id"], principal.subject_id)
    else:
        conversation = repo.create(principal.subject_id, title=conversation_title(state.get("message") or ""))
    from app.pipeline.conversation_state import save_exchange, save_ordinary_turn

    message_ids = {}
    if state.get("graph_status") in {"specialised", "document", "cross_source", "provider_unavailable"}:
        save_exchange(repo, conversation, state.get("message") or "", state.get("answer") or "", state.get("intent"))
        if state.get("source_mode") and state.get("document_id"):
            repo.update_source_mode(conversation, state.get("source_mode"), state.get("document_id"))
        if state.get("graph_status") == "cross_source":
            repo.update_follow_up(conversation, state.get("topic"), state.get("topic_name"), commit=False)
    else:
        user_message, assistant_message = save_ordinary_turn(
            repo,
            conversation,
            user_content=state.get("message") or "",
            assistant_content=state.get("answer") or "",
            intent=state.get("intent"),
            topic=state.get("topic"),
            topic_name=None,
        )
        message_ids = {
            "user_message_id": user_message.id,
            "assistant_message_id": assistant_message.id,
        }
    bundle = state.get("turn_bundle")
    if bundle and bundle.get("conv_state") is not None and bundle.get("experience") is not None:
        from app.memory.conversation import FollowUpMemory
        from app.pipeline.conversation_state import apply_conversation_state

        apply_conversation_state(
            repo,
            conversation,
            conv_state=bundle["conv_state"],
            plan=bundle["plan"],
            context=bundle["context"],
            message=state.get("message") or "",
            answer=state.get("answer") or "",
            suggestions=bundle["suggestions"],
            presentation=bundle["presentation"],
            testing_option=bundle["testing_option"],
            experience=bundle["experience"],
            tone=bundle["tone"],
            rewrite_angle=state.get("rewrite_angle"),
            reply_language=bundle["reply_language"] or "en",
            memory=FollowUpMemory(),
        )
    bundle = state.get("turn_bundle") or {}
    plan = bundle.get("plan") or getattr(state.get("prepared"), "plan", None)
    if plan is not None and state.get("answer") and not state.get("runtime_skip_record"):
        from types import SimpleNamespace

        from app.contracts.chat import ChatMeta, ChatResponse
        from app.pipeline.evaluation_record import record_evaluation
        from app.pipeline.observability import ProgressEmitter

        response = state.get("chat_response") or ChatResponse(
            conversation_id=conversation.id,
            answer=state.get("answer") or "",
            meta=ChatMeta(
                status="ok",
                intent=getattr(getattr(plan, "intent", None), "value", None),
                llm_called=bool(state.get("llm_called")),
            ),
        )
        record_evaluation(
            response,
            {
                "conv": conversation,
                "plan": plan,
                "routing_plan": plan,
                "principal": principal,
                "payload": SimpleNamespace(message=state.get("message") or "", language_mode="auto"),
                "context": bundle.get("context"),
                "user_message_id": None,
                "assistant_message_id": None,
            },
            progress=state.get("runtime_progress") or ProgressEmitter(),
            repo=repo,
        )
    db.commit()
    return {
        "persisted": True,
        "conversation_id": conversation.id,
        "graph_status": "persisted",
        **message_ids,
        "node_visits": [*(state.get("node_visits") or []), "persist"],
    }


def _after_generate(state: ConversationState) -> str:
    if not state.get("runtime_persist"):
        return "end"
    if state.get("graph_status") in {"validated", "specialised", "document", "cross_source"}:
        return "persist"
    return "end"


def build_chat_graph():
    graph = StateGraph(ConversationState)
    graph.add_node("local_safety", local_safety)
    graph.add_node("blocked", blocked)
    graph.add_node("route_and_plan", route_and_plan)
    graph.add_node("join_classifier", join_classifier)
    graph.add_node("specialised", specialised_turn)
    graph.add_node("source_execution", source_execution)
    graph.add_node("retrieve_context", retrieve_context)
    graph.add_node("generate", generate_answer)
    graph.add_node("persist", persist_conversation)
    graph.set_entry_point("local_safety")
    graph.add_conditional_edges("local_safety", _after_safety, {"blocked": "blocked", "route_and_plan": "route_and_plan"})
    graph.add_edge("route_and_plan", "join_classifier")
    graph.add_conditional_edges(
        "join_classifier",
        _after_join,
        {
            "blocked": "blocked",
            "specialised": "specialised",
            "source_execution": "source_execution",
            "retrieve_context": "retrieve_context",
        },
    )
    graph.add_conditional_edges(
        "source_execution",
        _after_source,
        {"persist": "persist", "end": END, "retrieve_context": "retrieve_context"},
    )
    graph.add_conditional_edges("specialised", _after_generate, {"persist": "persist", "end": END})
    graph.add_conditional_edges(
        "retrieve_context",
        _after_retrieve,
        {"generate": "generate", "persist": "persist", "end": END},
    )
    graph.add_edge("blocked", END)
    graph.add_conditional_edges("generate", _after_generate, {"persist": "persist", "end": END})
    graph.add_edge("persist", END)
    return graph.compile(checkpointer=None, store=None)


def invoke_chat_graph(message: str, *, principal=None, builder=None, db=None, persist: bool = False, document_ids=None, conversation_id=None, progress=None, context_ref=None, prepared=None, safety_decision=None, safety_future=None, skip_record: bool = False) -> ConversationState:
    if GRAPH_ACTIVE:
        raise RuntimeError("The chat graph is not approved for production yet.")
    _silence_tracing()
    return build_chat_graph().invoke(
        {
            "message": message,
            "safety_blocked": False,
            "persisted": False,
            "graph_status": "",
            "node_visits": [],
            "runtime_principal": principal,
            "runtime_builder": builder,
            "runtime_db": db,
            "runtime_persist": persist,
            "runtime_document_ids": list(document_ids or []),
            "runtime_conversation_id": conversation_id,
            "runtime_progress": progress,
            "runtime_context_ref": context_ref,
            "runtime_prepared": prepared,
            "runtime_skip_record": skip_record,
            "safety_decision": safety_decision,
            "safety_future": safety_future,
        },
            config={"callbacks": [], "recursion_limit": 16},
    )
