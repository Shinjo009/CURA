"""Wording for turns that never call an answer model.

Native chat and the inactive graph both use these. Persistence stays with the caller.
"""

from __future__ import annotations

from app.core.copy import casual_reply

CLARIFICATIONS = {
    "number_without_measure": (
        "Which test is that number from (for example fasting glucose, LDL or blood pressure)? "
        "Tell me and I will check it against its usual range."
    ),
    "unresolved_reference": "Which result or topic do you mean? You can name it, for example HbA1c, sleep or your Bio-AI report.",
}


def early_reply(*, kind: str, message: str = "", plan=None, semantic=None, jev_trace=None, language: str = "en") -> str:
    if kind == "casual":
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
