"""Choose the execution path for one turn.

Native chat and the inactive graph both call choose_execution. It uses the
existing query plan and attached-document resolution. It does not retrieve
health records and it does not call a model.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field

from app.contracts.common import IntentType, KnowledgeScope
from app.pipeline.document_context import resolve_attached_documents
from app.pipeline.health_sources import has_supershyft_sources, is_lab_source_compare

_EXPLICIT_UPLOAD = re.compile(r"\b(upload(?:ed)?|pdf|document|attachment|attached|file)\b", re.I)
_WHICH_IS_NEWER = re.compile(r"\bwhich (?:one|report) is (?:newer|later)\b", re.I)
_PAGE = re.compile(r"\bpage\s+\d+\b", re.I)
_UPLOAD_WORD = re.compile(r"\b(uploaded|upload|pdf)\b", re.I)


@dataclass
class ExecutionChoice:
    path: str
    plan: object
    document_ids: list[str] = field(default_factory=list)
    reply_kind: str | None = None
    status: str | None = None


def choose_execution(
    *,
    plan,
    message: str,
    explicit_document_ids: list[str] | None = None,
    context_ref=None,
    last_document_id: str | None = None,
    completed_docs=None,
) -> ExecutionChoice:
    """Return ordinary, casual, clarification, cross_source, document, or an early reply kind."""
    intent = getattr(getattr(plan, "intent", None), "value", None)
    if intent == "casual_conversation":
        return ExecutionChoice(path="casual", plan=plan, reply_kind="casual")
    if intent == "ambiguous_clarification":
        return ExecutionChoice(path="clarification", plan=plan, reply_kind="clarification", status="clarification_required")
    if is_lab_source_compare(plan):
        return ExecutionChoice(path="cross_source", plan=plan)
    if _WHICH_IS_NEWER.search(message or "") and (explicit_document_ids or last_document_id):
        plan = plan.model_copy(
            update={
                "needs_cross_source": True,
                "needs_user_uploaded": True,
                "needs_blood": True,
                "needs_supershyft": True,
                "document_ids": list(explicit_document_ids or ([last_document_id] if last_document_id else [])),
            }
        )
        return ExecutionChoice(
            path="cross_source",
            plan=plan,
            document_ids=list(plan.document_ids),
        )

    attached = resolve_attached_documents(
        explicit_ids=list(explicit_document_ids or []),
        context_ref=context_ref,
        last_document_id=last_document_id,
        completed_docs=list(completed_docs or []),
    )
    if plan.needs_user_uploaded:
        if attached.status == "ambiguous":
            return ExecutionChoice(
                path="early_reply",
                plan=plan,
                reply_kind="document_choice",
                status="cross_source_ambiguous" if plan.needs_cross_source else "document_ambiguous",
            )
        if attached.status == "missing" and not plan.needs_cross_source and not _EXPLICIT_UPLOAD.search(message or ""):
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
            attached = dataclasses.replace(attached, status="not_needed")
        elif attached.status == "missing":
            return ExecutionChoice(
                path="early_reply",
                plan=plan,
                reply_kind="document_missing",
                status="cross_source_missing_document" if plan.needs_cross_source else "document_missing",
            )
        else:
            plan = plan.model_copy(
                update={
                    "document_ids": attached.document_ids,
                    "active_document_id": attached.active_document_id,
                }
            )

    explicit_document = bool(
        explicit_document_ids
        and plan.needs_user_uploaded
        and not plan.needs_cross_source
        and not (plan.needs_bio_ai or plan.needs_questionnaire or plan.needs_lifestyle)
    )
    asked_for_upload = bool(_UPLOAD_WORD.search(message or ""))
    use_docs = bool(
        plan.needs_user_uploaded
        and attached.document_ids
        and (explicit_document or asked_for_upload or not has_supershyft_sources(plan))
    )
    if explicit_document_ids and not plan.needs_cross_source and _PAGE.search(message or ""):
        use_docs = bool(attached.document_ids or explicit_document_ids)
    elif plan.needs_general and not plan.needs_cross_source and not plan.needs_user_uploaded:
        use_docs = False
    if use_docs:
        ids = list(plan.document_ids or attached.document_ids or explicit_document_ids or [])
        return ExecutionChoice(path="document", plan=plan, document_ids=ids)
    return ExecutionChoice(path="ordinary", plan=plan, document_ids=list(getattr(plan, "document_ids", None) or []))

from app.core.copy import casual_reply, thanks_reply

_THANKS = re.compile(r"^\s*(?:thanks|thank you)\b", re.I)

CLARIFICATIONS = {
    "number_without_measure": (
        "Which test is that number from (for example fasting glucose, LDL or blood pressure)? "
        "Tell me and I will check it against its usual range."
    ),
    "unresolved_reference": "Which result or topic do you mean? You can name it, for example HbA1c, sleep or your Bio-AI report.",
}


def early_reply(*, kind: str, message: str = "", plan=None, semantic=None, jev_trace=None, language: str = "en") -> str:
    if kind == "casual":
        if _THANKS.match(message or ""):
            return thanks_reply(language)
        return casual_reply(language)
    if kind == "document_choice":
        if plan is not None and getattr(plan, "needs_cross_source", False):
            return "I can compare them. Which uploaded report do you want to compare with your latest SuperShyft report?"
        return "I can use your uploaded reports. Which uploaded report would you like me to use?"
    if kind == "document_missing":
        if plan is not None and getattr(plan, "needs_cross_source", False):
            return "I don't have an uploaded report to compare with SuperShyft."
        return "I don't have an uploaded report to use for this question."
    if kind == "cross_source_choice":
        return "I can compare them. Which uploaded report do you want to compare with your latest SuperShyft report?"
    reason = getattr(semantic, "clarification_reason", None) or ""
    decision = getattr(jev_trace, "decision", None) if jev_trace is not None else None
    metrics = (getattr(decision, "requested_metrics", None) if decision else None) or [
        "fasting glucose",
        "post-prandial glucose",
        "HbA1c",
    ]
    return (
        CLARIFICATIONS.get(reason)
        or (getattr(decision, "clarification_question", None) if decision else None)
        or "I can look at " + ", ".join(metrics[:-1]) + f", or {metrics[-1]}. Which would you like me to use?"
    )
