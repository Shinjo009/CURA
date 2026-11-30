"""One evaluation record per turn. Native chat and the inactive graph both call this.

External tracing stays off. Development diagnostics stay behind the existing development flag.
"""
from __future__ import annotations

def record_evaluation(response, eval_turn, *, progress, repo):
    import json

    from app.contracts.processing import ProcessingStage
    from app.core.config import settings
    from app.llm.registry import provider_for_model
    from app.pipeline.claim_check import supporting_passages
    from app.pipeline.lab_parameters import expand_requested_keys
    from app.pipeline.provenance import build_user_provenance
    from app.pipeline.service import _semantic_trace
    from app.retrieval.status import infer_retrieval_status
    from integrations.supershyft.db import DB_NO_RECORDS

    turn = eval_turn or {}
    conv = turn.get("conv")
    plan = turn.get("routing_plan") or turn.get("plan")
    principal = turn.get("principal")
    payload = turn.get("payload")
    if conv is None or plan is None or principal is None or payload is None or turn.get("skip_evaluation"):
        timing = progress.finish(llm_calls=0)
        response.meta.timing = timing.model_dump(exclude_none=True)
        progress.emit(ProcessingStage.complete)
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
    timing = progress.finish(
        llm_calls=1 if meta.llm_called else 0,
        input_tokens=meta.input_tokens,
        output_tokens=meta.output_tokens,
    )
    meta.timing = timing.model_dump(exclude_none=True)
    progress.emit(ProcessingStage.complete)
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
    row = repo.add_interaction(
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
    repo.add_health_fact_refs(fact_rows)
    return response



