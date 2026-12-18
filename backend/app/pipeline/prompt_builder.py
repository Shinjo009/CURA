from app.contracts.common import KnowledgeScope
from app.contracts.facts import FactKind
from app.contracts.health_context import HealthContext
from app.pipeline.model_safe_context import to_model_safe_payload, wrap_untrusted_document_text
import json
import re

from app.pipeline.topic_risk import high_risk_topics
from app.pipeline.answer_evidence import build_answer_evidence, uses_answer_evidence  # noqa: E402
from app.pipeline.personal_projection import personal_context_block  # noqa: E402


class PromptBuilder:
    def build(
        self,
        context: HealthContext,
        conversation_summary: str,
        user_message: str,
        response_language=None,
        routing_note: str | None = None,
    ) -> list[dict[str, str]]:
        personal = context.knowledge_scope == KnowledgeScope.personal
        depth = _depth_instruction(context)
        if personal and context.evidence_package:
            contract = context.task_contract or {}
            # One resolved task. The goal, intent and focus are stated here once and nowhere else.
            task = {
                "intent": getattr(context.intent, "value", context.intent),
                "goal": contract.get("goal"),
                "focus": contract.get("focus"),
                "response_type": contract.get("response_type"),
                "operations": contract.get("operations") or None,
                "required_sources": contract.get("required_sources") or None,
                "broad_summary": bool(contract.get("broad_summary")),
                "recommendations_requested": bool(contract.get("recommendations_requested")),
                "primary_source": contract.get("primary_source"),
                "requested_entities": contract.get("requested_entities") or contract.get("card_keys") or None,
            }
            task = {k: v for k, v in task.items() if v not in (None, "", [], False)}
            evidence_block = ""
            if uses_answer_evidence(context) and getattr(context.intent, "value", context.intent) == "latest_result":
                evidence = build_answer_evidence(context, user_message)
                context.answer_evidence_trace = evidence.trace
                evidence_block = f"ANSWER EVIDENCE JSON:\n{compact_json(evidence.payload())}\n"
            user = (
                "Mode: PERSONAL_HEALTH\n"
                f"{_answer_preamble(user_message, context)}"
                "VERIFIED PATIENT EVIDENCE is the only source of this member's measurements and scores, and it is for reasoning. A listed measurement does not have to appear in the answer. Add no value that is not listed. "
                "Answer the task's response type only. "
                "Each entry under missing has a status. NOT_PRESENT means the report was checked and does not include it: say so only if the "
                "question needs it, and do not ask for an upload. NOT_RETRIEVED means it was not looked up for this answer, so never say the report "
                "lacks it; if the question needs it, say you do not have it in this answer and offer to look. RETRIEVAL_FAILED or EXTRACTION_FAILED "
                "means it could not be read just now: say that, never that it is absent. Never print the words task contract or evidence package.\n"
                + (
                    "Use a supported comparison's values and dates. For an unsupported one, state no numeric change, copy no unit, "
                    "and do not say it improved or worsened.\n"
                    if (context.task_contract or {}).get("goal") == "compare"
                    else "Do not compare an earlier report unless the question asks what changed.\n"
                )
                + f"TASK:\n{compact_json(task)}\n"
                f"VERIFIED PATIENT EVIDENCE:\n{compact_json(context.evidence_package)}\n"
                f"{evidence_block}"
                + personal_context_block(context, user_message)
                + f"{_follow_up_brief_block(context)}"
                + _selected_upload_block(context)
                + _medical_block(context, user_message)
                + "Conversation focus (topic and follow-up only; never a source of current lab values): "
                f"{(conversation_summary or '')[:500]}\n"
                + f"Answer depth: {context.answer_depth.value}\n"
                f"{depth}\n"
                f"{_scope_line(context, user_message)}"
                f"{_presentation_line(context, user_message)}"
                f"{_adaptive_response_brief(context)}"
                f"{_asked_task(user_message, context)}{_reading_note(context, user_message)}{_report_opening(user_message)}{_own_number_note(user_message)}{_test_name_note(user_message)}{_nutrition_opening(user_message)}{_metabolic_age_opening(user_message)}{_lifestyle_opening(user_message, context)}{_bio_ai_opening(user_message, context)}User question: {user_message}\n"
            )
        elif personal and uses_answer_evidence(context):
            # Answer director: the model sees the few facts that answer this question, the
            # questionnaire answers that change the advice, and ranked next steps - not the record.
            evidence = build_answer_evidence(context, user_message)
            context.answer_evidence_trace = evidence.trace
            from app.pipeline.observability import trace

            trace("ANSWER EVIDENCE", **{k: v for k, v in evidence.trace.items() if not isinstance(v, list)})
            user = (
                "Mode: PERSONAL_HEALTH\n"
                f"{_answer_preamble(user_message, context)}"
                "ANSWER EVIDENCE was selected from the member's full record for this question. Facts that are not "
                "listed were left out on purpose: do not mention, guess or ask about them.\n"
                "SOURCE BOUNDARIES: each fact carries its source. Measured blood results are the only lab values. "
                "Bio-AI items are risk assessments, not diagnoses. questionnaire_context is self-reported lifestyle "
                "context, never a lab value and never proof of cause. Never merge conflicting sources.\n"
                "how_to_answer says what this answer must achieve; you choose its format. If premise_check is present, "
                "address it in the first sentence. "
                "checked_and_within_range lists results that were looked at and are in range; use them to rule "
                "things out, not to list values.\n"
                f"Data source: {context.data_source}\n"
                + f"ANSWER EVIDENCE JSON:\n{compact_json(evidence.payload())}\n"
                + personal_context_block(context, user_message)
                + _medical_block(context, user_message)
                + "Conversation focus (topic and follow-up only; never a source of current lab values): "
                f"{conversation_summary}\n"
                + (f"Routing (not medical evidence): {routing_note}\n" if routing_note else "")
                + f"Answer depth: {context.answer_depth.value}\n"
                f"{depth}\n"
                f"{_adaptive_response_brief(context)}"
                f"{_bio_explain_note(context, user_message)}"
                f"{_scope_line(context, user_message)}"
                f"{_presentation_line(context, user_message)}"
                f"{_asked_task(user_message, context)}{_reading_note(context, user_message)}User question: {user_message}\n"
            )
        elif personal:
            compact = _use_compact_context(context)
            payload = _minimal_context_payload(context, compact=compact)
            # Stable text and the member's data come first and the question last, so
            # follow-up turns share a long prefix that providers can cache (plan 6, lever 3).
            user = (
                "Mode: PERSONAL_HEALTH\n"
                f"{_answer_preamble(user_message, context)}"
                "DISPLAY_ENTITIES were asked for; REASONING_CONTEXT is background, used only when it changes the answer.\n"
                f"Data source: {context.data_source}\n"
                + _fact_kind_blocks(context)
                + _clinical_brief_block(context, user_message)
                + _focus_brief_block(context)
                + f"PERSONAL HEALTH CONTEXT JSON:\n{compact_json(payload)}\n"
                + personal_context_block(context, user_message)
                + _library_refs_block(context)
                + _selected_upload_block(context)
                + (
                    "Cards show: "
                    + ", ".join(marker.name for marker in (context.markers or [])[:6] if marker.name)
                    + ".\n"
                    if context.markers
                    else ""
                )
                + _medical_block(context, user_message)
                + "Conversation focus (topic and follow-up only; never a source of current lab values): "
                f"{conversation_summary}\n"
                + (f"Routing (not medical evidence): {routing_note}\n" if routing_note else "")
                + f"Answer depth: {context.answer_depth.value}\n"
                f"{depth}\n"
                f"{_adaptive_response_brief(context)}"
                f"{_bio_explain_note(context, user_message)}"
                f"{_scope_line(context, user_message)}"
                f"{_presentation_line(context, user_message)}"
                f"{_asked_task(user_message, context)}{_reading_note(context, user_message)}User question: {user_message}\n"
            )
        else:
            topic = context.resolved_topic_name or "the asked topic"
            contract = context.task_contract or {}
            teach_only = contract.get("goal") == "explain" and contract.get("personal_context") != "required"
            personal_context = {} if teach_only else _general_personal_context(context)
            user = (
                "Mode: GENERAL_HEALTH\n"
                "Write the entire answer in English. Explain the idea in everyday words. "
                "In the same JSON, put 2 to 4 follow_up_questions the user would ask next, unless the turn is urgent or closing.\n"
                + "Answer from the retrieved medical evidence below when present. "
                "Do not invent personal SuperShyft values. "
                "Do not name any organization that is not in the retrieved evidence. "
                "Do not write a Source line.\n"
                + _medical_block(context, user_message)
                + f"Topic: {topic}\n"
                + (
                    "VERIFIED RELEVANT PERSONAL CONTEXT (optional; not the main answer):\n"
                    f"{compact_json(personal_context)}\n"
                    "Teach the concept first in everyday words. If these facts help, mention them inside the explanation. "
                    "Do not open a separate results section, and do not say a habit or score caused a result.\n"
                    + (
                        "VISIBLE RESULT CARDS will show exact values for: "
                        + ", ".join(
                            item.get("name")
                            for group in personal_context.values()
                            for item in group
                            if item.get("name") and item.get("kind") == "measured"
                        )
                        + ".\n"
                        if any(
                            item.get("kind") == "measured"
                            for group in personal_context.values()
                            for item in group
                        )
                        else ""
                    )
                    if personal_context
                    else "No relevant personal context is supplied. Explain the concept without mentioning this absence.\n"
                )
                + f"{_adaptive_response_brief(context)}"
                + f"{_presentation_line(context, user_message)}"
                + f"{_asked_task(user_message, context)}User question: {user_message}\n"
            )
        from app.pipeline.prompt_modules import house_system

        system = house_system(context, user_message)
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]


def _house() -> bool:
    """The shipped prompt is the house prompt. Brevity hints that fight that voice stay off."""
    return True


_ASKS_ACTION = re.compile(
    r"\b(what should i do|what can i do|how can i|how do i|how to|improve|prevent|lifestyle|diet|exercise|focus on|next step)\b",
    re.I,
)
_WANTS_DETAIL = re.compile(
    r"\b(in detail|(?:complete|full|whole|entire) (?:blood |bio-?\s*ai )?report|everything|all (?:my )?(?:results|scores))\b",
    re.I,
)
_WHOLE_REPORT = re.compile(
    r"\b(?:(?:complete|full|whole|entire|overall)\b.{0,20}\b(?:report|results|scores|picture)|all (?:my )?(?:results|scores)|"
    r"(?:explain|summari[sz]e|go through|walk me through|interpret) (?:my|the) (?:blood |bio-?\s*ai |lab |latest )?(?:report|results|scores))\b",
    re.I,
)
_BIO_WORDS = re.compile(r"\bbio-?\s*ai\b|\brisk (?:score|assessment|report)s?\b|\bscores?\b", re.I)
_SHORT_FOLLOW_UP = re.compile(
    r"^\s*(?:why|how so|is (?:that|this|it) (?:bad|serious|okay|ok|normal|dangerous|high|low)|so\??|and\??|"
    r"what does that mean|should i (?:be )?worr(?:y|ied)|tell me more)\s*[?.!]*\s*$",
    re.I,
)
_DEFINITION = re.compile(r"^\s*(what is|what are|what does .{0,40} mean|define)\b", re.I)
_COMPARISON = re.compile(r"\b(improved|compared|comparison|trend|changed|over time|previous|history)\b", re.I)


def _narrative_target(context: HealthContext, user_message: str) -> str:
    """Length is the model's judgement (a simple question gets a simple answer). No target is sent."""
    return ""
    text = user_message or ""
    if _WANTS_DETAIL.search(text) or _WHOLE_REPORT.search(text):
        band = "as many short bullets as the important findings need; do not pad or list every value"
    elif _COMPARISON.search(text):
        band = "about 100 to 150 words"
    elif _DEFINITION.search(text) and not getattr(context, "general_personalization", False):
        band = "about 30 to 60 words for one result"
    else:
        band = "about 150 words or less; do not pad"
    advice = (
        "They asked what to do: include relevant steps."
        if _ASKS_ACTION.search(text)
        else "No lifestyle advice; a next step only for a result needing timely medical review."
    )
    return f"NARRATIVE LENGTH: {band} (a guide; never cut a warning). {advice}\n"


_BIO_AI_CODES = {
    "metabolicsyndrome", "metabolicscore", "dyslipidemia", "cardiachealth", "nafld", "oxidativestress",
    "hypertension", "obesity", "thyroid", "thyroidhealth", "type2diabetes", "pcos",
}


def question_scope(context: HealthContext, user_message: str) -> str:
    """Which kind of personal question this is, so the answer matches its scope (no model call)."""
    from app.pipeline.answer_shape import _EMERGENCY

    text = user_message or ""
    if _EMERGENCY.search(text):
        return "urgent"
    if _SHORT_FOLLOW_UP.match(text):
        return "follow_up"
    if _ASKS_ACTION.search(text):
        return "action"
    bio_asked = bool(_BIO_WORDS.search(text))
    blood_asked = bool(re.search(r"\bblood\b|\blabs?\b", text, re.I))
    risk_codes = _BIO_AI_CODES | {_topic_key(r.code) for r in (context.bio_ai_risks or [])}
    requested = {_topic_key(code) for code in (context.requested_entity_codes or []) if code}
    named_risks = requested & risk_codes
    from app.pipeline.lab_parameters import match_lab_keys

    named_in_question = {_topic_key(code) for code in match_lab_keys(text)}
    named_markers = named_in_question or (requested - risk_codes)
    if (named_risks or bio_asked) and (named_markers or blood_asked):
        return "cross_source"
    if _WHOLE_REPORT.search(text):
        return "whole_bio_ai" if bio_asked else "whole_blood"
    if len(named_risks) == 1:
        return "single_bio_ai"
    if named_risks or bio_asked:
        return "whole_bio_ai"
    if len(named_markers) >= 2:
        return "several_markers"
    if len(named_markers) == 1:
        return "single_marker"
    return "general"


_SCOPE_NOTES = {
    "urgent": "possible urgent symptoms. The first sentence is the safety action.",
    "cross_source": "blood results and Bio-AI together. Keep measurements and risk estimates apart and say how they relate.",
}


_HOUSE_SCOPE_NOTES = _SCOPE_NOTES


def _scope_line(context: HealthContext, user_message: str) -> str:
    notes = _HOUSE_SCOPE_NOTES if _house() else _SCOPE_NOTES
    note = notes.get(question_scope(context, user_message))
    return f"QUESTION SCOPE: {note}\n" if note else ""


def _presentation_line(context: HealthContext, user_message: str) -> str:
    """Grounding boundary only. No answer shape, length or format is prescribed."""
    spec = context.task_contract or {}
    if not spec.get("goal"):
        return ""
    primary = spec.get("primary_source") or "unspecified"
    return (
        "Do not call a selected fact reassuring if it is out of range or raised. "
        + (
            "The question is about measured blood results; do not swap in Bio-AI scores.\n"
            if primary == "blood_report"
            else "The question is about risk estimates; never call them lab measurements or diagnoses.\n"
            if primary == "bio_ai"
            else "\n"
        )
    )


def _general_personal_context(context: HealthContext) -> dict:
    """Small verified supplement for general education; never a record dump."""
    if not context.general_personalization:
        return {}
    requested = set(context.requested_entity_codes or [])
    candidates: list[tuple[int, int, str, dict]] = []
    for marker in context.markers or []:
        status = getattr(getattr(marker, "flag", None), "value", getattr(marker, "flag", None))
        if marker.key not in requested:
            continue
        rank = 5 if status == "critical" else 4 if status in {"high", "low"} else 1
        candidates.append(
            (
                rank,
                2,
                "blood_results",
                {
                    "name": marker.name,
                    "canonical_id": marker.key,
                    "value": marker.value,
                    "unit": marker.unit,
                    "status": status,
                    "reference_range": {
                        "low": marker.reference_low,
                        "high": marker.reference_high,
                    },
                    "measured_at": str(marker.measured_at) if marker.measured_at else None,
                    "source_report": marker.report_id,
                    "kind": "measured",
                    "origin": getattr(marker, "origin", None),
                    "disputed_value": getattr(marker, "disputed_value", None),
                    "disputed_unit": getattr(marker, "disputed_unit", None),
                    "disputed_name": getattr(marker, "disputed_name", None),
                    "disputed_origin": getattr(marker, "disputed_origin", None),
                },
            )
        )
    for risk in context.bio_ai_risks or []:
        if risk.code not in requested:
            continue
        status = (risk.status or "").lower()
        rank = 4 if status and status not in {"healthy", "normal", "low"} else 1
        candidates.append(
            (
                rank,
                1,
                "bio_ai",
                {
                    "name": __import__("app.biomarkers.medical_registry", fromlist=["user_facing_risk_name"]).user_facing_risk_name(risk.code, risk.name),
                    "canonical_id": risk.code,
                    "score": risk.score,
                    "category": risk.status,
                    "measured_at": str(risk.measured_at) if risk.measured_at else None,
                    "source_report": risk.report_id,
                    "kind": "model-estimated prediction, not a diagnosis",
                },
            )
        )
    wanted_questions = set(context.reasoning_context_codes or [])
    for answer in context.questionnaire or []:
        if answer.question_key not in wanted_questions or answer.value in (None, ""):
            continue
        candidates.append(
            (
                2,
                0,
                "lifestyle",
                {
                    "question": answer.question,
                    "canonical_id": answer.question_key,
                    "answer": answer.value,
                    "unit": answer.unit,
                    "recorded_at": str(answer.recorded_at) if answer.recorded_at else None,
                    "kind": "self-reported",
                },
            )
        )
    # Usually three facts. Significance leads; source diversity breaks ties.
    selected = sorted(candidates, key=lambda row: (row[0], row[1]), reverse=True)[:3]
    payload: dict[str, list[dict]] = {}
    for _rank, _diversity, group, item in selected:
        payload.setdefault(group, []).append(item)
    return payload


def _focus_brief_block(context: HealthContext) -> str:
    """Both a blood report and Bio-AI scores, asked as a priority question: one brief grouped by body system."""
    from app.contracts.common import IntentType

    if getattr(context, "intent", None) not in {IntentType.health_scenario, IntentType.broad_health_summary}:
        return ""
    if not (context.markers and context.bio_ai_risks):
        return ""
    from app.pipeline.answer_evidence import build_focus_brief

    return f"FOCUS BRIEF JSON:\n{compact_json(build_focus_brief(context))}\n"


def _clinical_brief_block(context: HealthContext, user_message: str) -> str:
    del user_message
    spec = context.task_contract or {}
    if spec.get("goal") != "interpret":
        return ""
    primary = spec.get("primary_source")
    if primary not in {"blood_report", "bio_ai"}:
        return ""
    from app.pipeline.answer_evidence import build_clinical_evidence_brief

    brief = build_clinical_evidence_brief(context, primary_source=primary)
    return (
        "CLINICAL EVIDENCE BRIEF JSON:\n"
        f"{compact_json(brief)}\n"
        "Use this brief for the measured results. Name no condition the facts do not support. "
        "Include an important guideline_note in plain words when one is supplied. "
        "These are lab measurements, never risk estimates.\n"
    )


def _bio_explain_note(context: HealthContext, user_message: str) -> str:
    return _bio_ai_opening(user_message, context)


def _medical_block(context: HealthContext, user_message: str = "") -> str:
    passages = getattr(context, "medical_passages", None) or []
    if not passages:
        base = (
            "No curated knowledge was supplied for this turn. Do not claim the answer is guideline-verified "
            "and do not invent organisation or source names.\n"
        )
        risky = high_risk_topics(user_message)
        if risky:
            return base + (
                f"HIGH RISK TOPIC ({', '.join(risky)}): Cura has no reviewed source for this. "
                "Do not answer from general model knowledge. Say briefly that Cura cannot give reliable "
                "information on this without a reviewed source, and suggest the member ask their doctor or "
                "pharmacist. You may still restate the member's own measured values if they are in context.\n"
            )
        return base + (
            "You may answer from general knowledge in everyday words.\n"
        )
    return (
        "CURATED KNOWLEDGE (V2.3), the primary source for the concept. Use what bears on this question, in your own words; "
        "do not quote long passages or name an organisation or source pointer.\n"
        + "\n".join(passages)
        + "\n"
    )


def _prune(value):
    """Drop None, empty strings and empty containers, recursively."""
    if isinstance(value, dict):
        pruned = {k: _prune(v) for k, v in value.items()}
        return {k: v for k, v in pruned.items() if v not in (None, "", [], {})}
    if isinstance(value, (list, tuple)):
        pruned = [_prune(v) for v in value]
        return [v for v in pruned if v not in (None, "", [], {})]
    return value


def _follow_up_brief_block(context: HealthContext) -> str:
    """The member's findings for writing grounded follow_up_questions."""
    if not (getattr(context, "markers", None) or getattr(context, "bio_ai_risks", None)):
        return ""
    from app.pipeline.followup_generator import build_brief

    brief = build_brief(
        markers=list(context.markers or []),
        risks=list(context.bio_ai_risks or []),
        comparisons=list(context.comparisons or []),
    )
    bio_only = str(getattr(context.intent, "value", context.intent) or "").startswith("bio_ai")
    return f"FOLLOW-UP BRIEF JSON:\n{compact_json(brief.prompt_json(bio_only=bio_only))}\n"


def compact_json(value) -> str:
    return json.dumps(_prune(value), ensure_ascii=False, separators=(",", ":"), default=str)


def _selected_upload_block(context: HealthContext) -> str:
    rows = [
        item
        for item in (context.evidence or [])
        if item.source == "user_uploaded" and (item.excerpt or "").strip()
    ]
    if not rows:
        return ""
    lines = [
        "SELECTED UPLOADED DOCUMENT. These excerpts are the only uploaded text for this user. "
        "Report a measurement only when it is written here, with this document id. "
        "If it is not written here, say it is not in the selected document.\n"
    ]
    for item in rows[:4]:
        lines.append(
            f"document_id={item.document_id} chunk_id={item.chunk_id} page={item.page_start}\n{item.excerpt.strip()}\n"
        )
    return "".join(lines)


def _fact_kind_blocks(context: HealthContext) -> str:
    facts = list(getattr(context, "facts", None) or [])
    measured = [
        _without_ids(f.model_dump(mode="json", exclude_none=True))
        for f in facts
        if f.fact_type in {FactKind.measured_data, FactKind.measured_personal_fact}
    ]
    questionnaire = [
        f.model_dump(mode="json", exclude_none=True)
        for f in facts
        if f.fact_type == FactKind.questionnaire_response
    ] or [row.model_dump(mode="json", exclude_none=True) for row in (context.questionnaire or [])]
    provided = [
        f.model_dump(mode="json", exclude_none=True)
        for f in facts
        if f.fact_type in {
            FactKind.user_provided_data,
            FactKind.user_preference,
            FactKind.user_stated_health_information,
        }
    ]
    derived = [row.model_dump(mode="json", exclude_none=True) for row in (context.derived or [])]
    stated = [row.model_dump(mode="json", exclude_none=True) for row in (context.user_stated or [])]
    bio = [risk.model_dump(mode="json", exclude_none=True) for risk in context.bio_ai_risks]
    profile = _without_ids(context.profile.model_dump(mode="json", exclude_none=True)) if context.profile else None
    timeline = None
    if context.timeline:
        timeline = [
            {
                "event_type": event.event_type,
                "occurred_at": str(event.occurred_at) if event.occurred_at else None,
                "source": event.source,
                "report_id": event.report_id,
                "document_id": event.document_id,
                "title": event.title,
                "fact_count": len(event.facts),
            }
            for event in context.timeline.events[-12:]
        ]
    progress = [row.model_dump(mode="json", exclude_none=True) for row in (context.goal_progress or [])]
    sections = (
        ("PERSONAL BLOOD DATA / MEASURED_DATA JSON", measured),
        ("QUESTIONNAIRE RESPONSES JSON", questionnaire),
        ("BIO-AI DATA JSON", bio),
        ("DERIVED FACTS JSON", derived),
        ("USER_STATED_HEALTH_INFORMATION JSON", stated),
        ("USER PROFILE/GOALS JSON", profile),
        ("USER_PROVIDED_DATA_AND_PREFERENCES JSON", provided),
        ("PERSONAL_HEALTH_TIMELINE JSON", timeline),
        ("GOAL_PROGRESS JSON", progress),
        ("SOURCE CONFLICTS JSON", [row.model_dump(mode="json", exclude_none=True) for row in (context.source_conflicts or [])]),
    )
    # Cost lever 2: compact JSON, empty fields and empty sections left out. No fact is dropped.
    return (
        "".join(
            f"{title}:\n{compact_json(value)}\n"
            for title, value in sections
            # MEASURED_DATA always appears: the rules below depend on seeing it empty.
            if title.startswith("PERSONAL BLOOD DATA") or _prune(value) not in (None, [], {})
        )
        + "If MEASURED_DATA is empty, do not invent lab values. Keep SOURCE CONFLICTS separate.\n"
    )


_INTERNAL_KEYS = {"subject_id", "source_id", "report_id", "id", "evidence_id", "document_id", "chunk_id"}


def _without_ids(value):
    """Internal identifiers cost tokens and must never reach the answer."""
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k not in _INTERNAL_KEYS}
    if isinstance(value, list):
        return [_without_ids(v) for v in value]
    return value


def _topic_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _adaptive_response_brief(context: HealthContext) -> str:
    """Only what differs from the defaults in the system prompt."""
    conversation_goal = context.conversation_goal or ""
    depth = context.response_depth or ""
    explained = ", ".join(context.explained_entities or [])
    style = ""
    if context.personalization and context.personalization.communication_preference:
        style = context.personalization.communication_preference.value
    from app.pipeline.tone_signals import tone_brief

    lines = []
    spec = context.task_contract or {}
    goal = spec.get("goal") or ""
    tone = tone_brief(context)
    if _house():
        if tone:
            lines.append(tone)
        if explained and not getattr(context, "rewrite_previous_answer", None):
            lines.append(f"Already explained: {explained}. Do not define these again.")
        return ("RESPONSE BRIEF: " + " ".join(lines) + "\n") if lines else ""
    if tone:
        lines.append(tone)
    if goal == "explain" and spec.get("personal_context") != "required":
        lines.append("This is a general question; teach the concept.")
    if conversation_goal == "REASSURANCE":
        lines.append(
            "Balance what is reassuring, what deserves attention, and what is uncertain; never call them healthy or unhealthy."
        )
    if explained and not getattr(context, "rewrite_previous_answer", None):
        lines.append(f"Already explained: {explained}. Do not define these again.")
    return ("RESPONSE BRIEF: " + " ".join(lines) + "\n") if lines else ""


def _experience_instruction(context: HealthContext) -> str:
    """Backward-compatible alias for older tests/callers."""
    return _adaptive_response_brief(context)


def _continuation_note(message: str, context: HealthContext | None) -> str:
    spec = (getattr(context, "task_contract", None) or {}) if context else {}
    if not spec.get("continuation"):
        return ""
    if getattr(context, "rewrite_previous_answer", None):
        return ""  # an explicit simplification may repeat what was said, in simpler words
    text = message or ""
    if re.search(r"\b(changed|change|since|previous|trend|compare|last report)\b", text, re.I):
        return "Lead with what changed. Do not define the topic again.\n"
    if re.search(r"\b(exact value|what is my|how much)\b", text, re.I):
        return "Give the value they asked for. Do not add a new definition.\n"
    if spec.get("concept_already_explained") or spec.get("measurement_already_stated"):
        return (
            "Answer only the new question. Do not repeat the definition"
            + (" or the number already given" if spec.get("measurement_already_stated") else "")
            + ".\n"
        )
    return ""


def _metabolic_age_opening(message: str) -> str:
    from app.pipeline.age_terms import age_prompt_note, asks_metabolic_age

    note = age_prompt_note(message)
    if asks_metabolic_age(message):
        return (
            "Use metabolic_comparison for the ages and the direction when it is present. "
            "Bio-Age is not a disease score. "
            "Do not claim a blood result or habit caused the Bio-Age unless the report says that it did.\n"
            + note
        )
    return note


def _reading_note(context: HealthContext, message: str) -> str:
    """A short task note. It does not add a new classifier or a second prompt."""
    lines: list[str] = []
    disputed = [marker for marker in (context.markers or []) if getattr(marker, "disputed_value", None) is not None]
    if disputed:
        lines.append(
            "Some markers have two different values on the same report. State both values, their units, their sources, and the report date. Do not describe either value as high, low, or normal, and do not explain a cause from one of them."
        )
    risks = list(getattr(context, "bio_ai_risks", None) or [])
    if getattr(context, "status", None) == "ambiguous" and len(risks) >= 2:
        lines.append(
            "More than one assessment is listed. Explain each score and status separately. Do not average them or invent a combined score."
        )
    if re.search(r"\b(?:improv\w*|raise|lower|fix|better)\b", message or "", re.I):
        lines.append(
            "If the relevant result is inside its report range, say that this is encouraging and talk about keeping it there. Do not treat it as a problem to correct. A small change that stays inside the range is not a meaningful clinical change."
        )
    if re.search(r"\b(?:high|elevated|raised)\b", message or "", re.I) and risks:
        lines.append("If the question assumes the wrong category, correct it after the explanation, not as the first words.")
    if re.search(r"\bwhy\b", message or "", re.I) and not re.search(
        r"\b(in detail|mechanism|anaemia|anemia|intrinsic|pernicious|homocysteine|methylmalonic)\b", message or "", re.I
    ):
        lines.append(
            "Give the everyday explanation first. Leave uncommon conditions and extra tests for a later question, unless a symptom means the person should see a doctor."
        )
    if not lines:
        return ""
    return " ".join(lines) + "\n"


def _lifestyle_notes(context: HealthContext | None) -> list[str]:
    notes: list[str] = []
    lifestyle = getattr(context, "lifestyle", None) if context is not None else None
    if lifestyle is not None and getattr(lifestyle, "notes", None):
        notes.extend(str(item) for item in lifestyle.notes if item)
    if not notes and context is not None:
        notes.extend(str(item) for item in (context.notes or []) if item)
    return notes[:4]


_PROCESS_QUESTION = re.compile(r"\b(how does that|how do they|inside (?:my |the )?body|in the body)\b", re.I)


def _answer_preamble(message: str, context: HealthContext | None = None) -> str:
    goal = ((getattr(context, "task_contract", None) or {}).get("goal") or "") if context is not None else ""
    if _PROCESS_QUESTION.search(message or ""):
        opening = (
            "Explain the body process in this question. "
            "Do not restate a score, classification, report date, or disclaimer unless they asked for it. "
        )
    elif goal == "lookup":
        opening = "They asked for a result. State that value, score or classification and its category first. Keep that number exact. "
    elif goal == "advise":
        opening = "They asked for guidance. Open with the relevant advice. Use personal results only where they change that advice. "
    elif goal == "compare":
        opening = "They asked for a comparison. Open with the relationship or difference. "
    elif goal == "synthesize":
        opening = "They asked about the overall picture. Open with the meaningful synthesis, not a recitation of every result. "
    else:
        opening = "Open with the answer to the question. Include a number only when it answers the question or materially improves the explanation. "
    return (
        "Write the entire answer in English. Use the display name supplied in the evidence, without adding a technical name in brackets. "
        + opening
        + "In the same JSON, put 2 to 4 follow_up_questions the user would ask next, unless the turn is urgent or closing.\n"
    )


def _lifestyle_opening(message: str, context: HealthContext | None = None) -> str:
    habits = bool(re.search(r"\b(already doing|doing right|doing well|healthy habits|what am i doing)\b", message or "", re.I))
    food = bool(re.search(r"\b(eat|food|foods|meal|meals|diet)\b", message or "", re.I))
    if not habits and not food:
        return ""
    notes = _lifestyle_notes(context)
    if habits:
        if not notes:
            return "This question is about habits. Use verified lifestyle notes and questionnaire answers when they are present. Do not infer habits from normal blood results.\n"
            return (
            "This question asks what already helps. Answer that first, using only these verified notes: "
            + "; ".join(notes)
            + ". Name a habit as helpful only when the note supports that. Do not call short or uncertain sleep an unequivocally healthy habit. "
            "Mention changes only after the helpful habits. Do not invent habits, and do not claim a habit caused a score.\n"
        )
    if not notes:
        return ""
    return (
        "Shape food advice around these verified lifestyle notes: "
        + "; ".join(notes)
        + ". Do not claim a habit caused a measurement.\n"
    )


def _bio_ai_opening(message: str, context: HealthContext | None = None) -> str:
    """Shared Bio-AI briefing. Attached only when the question is about a Bio-AI assessment."""
    if not _question_is_about_bio_ai(message, context):
        return ""
    if _PROCESS_QUESTION.search(message or ""):
        return (
            "BIO-AI CONTEXT: Continue the process already being discussed. "
            "Explain that process in everyday words. Do not restart with the score, classification, date, or disclaimer.\n"
        )
    asked_for_score = bool(
        re.search(r"\bwhat is my\b", message or "", re.I)
        and re.search(r"\bscore\b", message or "", re.I)
        and not re.search(r"\b(?:mean|means|explain)\b", message or "", re.I)
    )
    verified = _verified_score_line(message, context) if asked_for_score else ""
    return (
        "BIO-AI CONTEXT: This question is about the assessment in the evidence. Use its display name. "
        + (verified or "If they only asked for the score, state the score and classification and stop. ")
        + "If they asked what it means, explain what the assessment represents, then their score and classification. "
        "Use related measurements and recorded habits to show whether that area looks favourable or needs attention. "
        "Say why a related result matters. An in-range result is supportive. An out-of-range result still matters when the classification is Healthy. "
        "Do not invent a missing result or call it normal. Do not say a result or habit caused the score unless a confirmed contributor is supplied. "
        "Do not describe alcohol as protective. "
        "Healthy means maintain what already helps. Increased means name the concern and the habits that still help. "
        "High or Very High means explain the concern calmly and mention professional review when it is warranted. "
        "Follow-up questions stay with this assessment. For a Healthy classification, do not steer toward symptoms or treatment. "
        "On a follow-up, stay with this assessment. "
    )


def _verified_score_line(message: str, context: HealthContext | None) -> str:
    """The one result a direct score question must not lose inside the evidence JSON."""
    risks = list(getattr(context, "bio_ai_risks", None) or [])
    if not risks:
        return ""
    chosen = risks[0]
    try:
        from app.pipeline.intent import extract_topics

        _markers, codes = extract_topics(message or "")
        if codes:
            for risk in risks:
                if getattr(risk, "code", None) in codes:
                    chosen = risk
                    break
    except Exception:
        pass
    score = getattr(chosen, "score", None)
    if score is None:
        return ""
    from app.biomarkers.medical_registry import user_facing_risk_name

    name = user_facing_risk_name(getattr(chosen, "code", None), getattr(chosen, "name", None))
    category = getattr(chosen, "status", None)
    category = getattr(category, "value", category)
    return f"State this first: {name}, score {score}, classification {category}. "


def _question_is_about_bio_ai(message: str, context: HealthContext | None) -> bool:
    text = message or ""
    if re.search(r"\b(bio-?ai|metsights|risk score|predicted risk|metabolic age)\b", text, re.I):
        return True
    intent = getattr(getattr(context, "intent", None), "value", "") if context is not None else ""
    if intent in {"bio_ai_score", "bio_ai_explanation", "bio_ai_comparison"}:
        return True
    try:
        from app.biomarkers.medical_registry import bio_ai_content

        for row in bio_ai_content().values():
            name = str(row.get("display_name") or "")
            if name and re.search(rf"\b{re.escape(name)}\b", text, re.I):
                return True
    except Exception:
        return False
    return False


def _nutrition_opening(message: str) -> str:
    """The Nutrition card is read on a phone, so a broad food answer stays short enough to scan.
    A length guide only: the headings and the foods are still chosen from this person's results."""
    from app.pipeline.prompt_modules import is_nutrition_overview

    if not is_nutrition_overview(message):
        return ""
    return (
        "FOOD ANSWER LENGTH: about 120 to 150 words in all. Open with one sentence. Put foods to eat more of and foods "
        "to limit under short headings, each as a few bullets of one short line, most useful first. Say each food once. "
        "Use only foods that fit this person's recorded diet and allergies. "
        "This is a guide: never shorten or drop a warning, an allergy, or advice to see a clinician.\n"
    )


_OWN_NUMBER = re.compile(r"\bmy\b[^.?!]{0,40}\b(?:is|was|came|shows?|:)\s*(?:at |to |about |out )*\d+(?:\.\d+)?", re.I)


def _own_number_note(message: str) -> str:
    """ "My TSH is 8.2" was answered only with the stored TSH, so the person's question went unanswered."""
    if not _OWN_NUMBER.search(message or ""):
        return ""
    return (
        "The person gave their own number. First explain in plain words what that number usually means and what to do about it. "
        "Then, if their record holds a different value, say so in one bullet with its date. Do not say their number is wrong.\n"
    )


_EXPLAIN_REPORT = re.compile(
    r"\b(?:explain|summari[sz]e|understand|go through|interpret|tell me about)\b.{0,30}\b(?:report|results|blood test)\b"
    r"|\b(?:worry|worried|concern\w*|matters?)\b.{0,20}\bmost\b",
    re.I,
)


def _test_name_note(message: str) -> str:
    from app.pipeline.test_name import TEST_NAME_NOTE, only_a_test_name

    return TEST_NAME_NOTE if only_a_test_name(message) else ""


def _report_opening(message: str) -> str:
    """A whole report read as a list of every result is the report again. Three findings can be remembered."""
    if not _EXPLAIN_REPORT.search(message or ""):
        return ""
    return (
        "REPORT ANSWER: about 150 words. Open with one calm sentence on the overall picture. Then at most three findings, most "
        "important first, each one bullet: the everyday name, the value, and what it means in the body. Group results that tell one "
        "story, such as low iron with low hemoglobin. Then one bullet on what looks fine. End with one next step. "
        "Do not use words like microcytic, hematocrit, RDW, MCV, peripheral smear, TIBC or marrow. Leave the other results for "
        "follow_up_questions, but never leave out a result that needs prompt medical care.\n"
    )


def _asked_task(message: str, context: HealthContext | None = None) -> str:
    """Continuity only: do not repeat what was already explained. No answer shape is prescribed."""
    return _continuation_note(message or "", context)


def _depth_instruction(context: HealthContext) -> str:
    return ""


def _requested_codes(context: HealthContext) -> set[str]:
    return {_topic_key(code) for code in (context.requested_entity_codes or []) if code}


from app.pipeline.turn_kinds import spec_for  # noqa: E402


def _relevant_markers(context: HealthContext):
    if spec_for(getattr(context, "turn_kind", None)).whole_record:
        # A risk explanation links the risk to any measured result that bears on it, so it sees the whole panel.
        return list(context.markers)
    spec = context.task_contract or {}
    named = {_topic_key(key) for key in (spec.get("card_keys") or [])}
    goal = spec.get("goal") or ""
    if named and not spec.get("broad_summary") and goal in {"lookup", "interpret", "explain"}:
        matched = [
            marker
            for marker in context.markers
            if _topic_key(marker.key) in named or _topic_key(marker.name) in named
        ]
        if matched:
            return matched
    intent = getattr(context.intent, "value", "") or ""
    if (
        intent in {"bio_ai_score", "bio_ai_explanation"}
        and not spec.get("broad_summary")
        and goal in {"lookup", "interpret"}
    ):
        return []
    wanted = _requested_codes(context)
    if not wanted:
        return list(context.markers)
    matched = [
        marker
        for marker in context.markers
        if _topic_key(marker.key) in wanted or _topic_key(marker.name) in wanted
    ]
    return matched or list(context.markers)


def _relevant_risks(context: HealthContext):
    wanted = _requested_codes(context)
    if not wanted:
        return list(context.bio_ai_risks)
    matched = [
        risk
        for risk in context.bio_ai_risks
        if _topic_key(risk.code) in wanted or _topic_key(risk.name) in wanted
    ]
    return matched or list(context.bio_ai_risks)


def _use_compact_context(context: HealthContext) -> bool:
    if spec_for(getattr(context, "turn_kind", None)).whole_record:
        return False
    depth = getattr(context.answer_depth, "value", None)
    if depth in {"broad", "detailed"}:
        return False
    ops = {str(item).upper() for item in (context.operations or [])}
    if ops & {
        "CORRELATE",
        "GROUP",
        "PRIORITIZE",
        "IDENTIFY_PATTERN",
        "CROSS_SOURCE_ANALYSIS",
        "SUMMARIZE",
        "IDENTIFY_GAPS",
    }:
        return False
    if context.scenario or context.source_conflicts or context.cross_source:
        return False
    return True


def _minimal_context_payload(context: HealthContext, *, compact: bool = True) -> dict:
    """Only facts required for this query reach the model; the full record does not."""
    markers = _relevant_markers(context)
    risks = _relevant_risks(context)
    marker_cap = 12 if compact else 24
    risk_cap = 8 if compact else 12
    markers = markers[:marker_cap]
    risks = risks[:risk_cap]
    marker_keys = {_topic_key(m.key) for m in markers} | {_topic_key(m.name) for m in markers}
    intent = getattr(context.intent, "value", "") or ""
    goal = (context.task_contract or {}).get("goal") or ""
    bio_only = (
        not markers
        and intent in {"bio_ai_score", "bio_ai_explanation"}
        and goal in {"lookup", "interpret"}
        and not (context.task_contract or {}).get("broad_summary")
    )
    facts = []
    for row in context.facts:
        if bio_only:
            continue
        key = _topic_key(row.fact)
        if not marker_keys or key in marker_keys:
            facts.append(row)
    if not facts:
        facts = list(context.facts)[: (12 if compact else 24)]
    marker_payload = []
    for marker in markers:
        row = marker.model_dump(mode="json", exclude_none=True)
        row.pop("report_id", None)
        row.pop("id", None)
        marker_payload.append(row)
    risk_payload = []
    for risk in risks:
        row = risk.model_dump(mode="json", exclude_none=True)
        row.pop("report_id", None)
        row.pop("lifestyle_contribution", None)
        row.pop("percentile", None)
        risk_payload.append(row)
    # A measured fact or a blood evidence row that restates a listed marker adds no information;
    # its date moves onto the marker so nothing clinically relevant is lost.
    by_key = {_topic_key(row.get("key")): row for row in marker_payload}
    by_name = {_topic_key(row.get("name")): row for row in marker_payload}

    def _same_marker(row: dict, *fields: str) -> dict | None:
        for field in fields:
            hit = by_key.get(_topic_key(row.get(field))) or by_name.get(_topic_key(row.get(field)))
            if hit is not None and str(hit.get("value")) == str(row.get("value")):
                return hit
        return None

    fact_rows = []
    for row in facts[: (16 if compact else 24)]:
        dumped = row.model_dump(mode="json", exclude_none=True)
        hit = _same_marker(dumped, "fact") if dumped.get("fact_type") in {"MEASURED_DATA", "MEASURED_PERSONAL_FACT"} else None
        if hit is not None:
            if dumped.get("measured_at") and not hit.get("measured_at"):
                hit["measured_at"] = dumped["measured_at"]
            continue
        fact_rows.append(dumped)
    evidence_rows = []
    evidence_source = [] if bio_only else (context.evidence or [])
    for row in evidence_source[: (4 if compact else 12)]:
        dumped = {
            k: v
            for k, v in row.model_dump(mode="json", exclude_none=True).items()
            if k not in {"report_id", "evidence_id", "document_id", "chunk_id"}
        }
        hit = _same_marker(dumped, "marker") if dumped.get("report_type") == "blood_report" else None
        if hit is not None:
            if dumped.get("report_date") and not hit.get("measured_at"):
                hit["measured_at"] = dumped["report_date"]
            continue
        evidence_rows.append(dumped)
    payload = {
        "intent": context.intent.value,
        "answer_depth": context.answer_depth.value,
        "question_type": context.question_type,
        "operations": list(context.operations or []),
        "requested_entities": list(context.requested_entity_codes or []),
        "display_entities": list(context.display_entity_codes or []),
        "reasoning_context": list(context.reasoning_context_codes or [])[:8],
        "conversation_goal": context.conversation_goal,
        "response_depth": context.response_depth,
        "topic": context.resolved_topic,
        "topic_name": context.resolved_topic_name,
        "markers": marker_payload,
        "bio_ai_risks": risk_payload,
        "derived": [row.model_dump(mode="json", exclude_none=True) for row in (context.derived or [])[:6]],
        "user_stated": [row.model_dump(mode="json", exclude_none=True) for row in (context.user_stated or [])[:6]],
        "comparisons": [
            row.model_dump(mode="json", exclude_none=True)
            for row in (context.comparisons or [])[:6]
            if (context.task_contract or {}).get("goal") == "compare"
        ],
        "approved_recommendations": [
            row.model_dump(mode="json", exclude_none=True) for row in (context.recommendations or [])[:5]
        ],
        "missing": [row.model_dump(mode="json") for row in (context.missing or [])[:8]],
        "notes": (context.notes or [])[:6],
        "facts": fact_rows,
        "meta": context.meta.model_dump(mode="json") if context.meta else None,
    }
    if context.health_story:
        payload["health_story"] = context.health_story.model_dump(mode="json")
    if context.quiet and context.quiet.active:
        payload["quiet_mode"] = {"active": True, "reason": context.quiet.reason}
    if context.clinician_handoff and "PREPARE_CLINICIAN_DISCUSSION" in (context.operations or []):
        payload["clinician_handoff"] = context.clinician_handoff.model_dump(mode="json")
    if context.uploaded_documents:
        payload["uploaded_documents"] = [
            {
                "document_name": item.document_name,
                "document_type": item.document_type.value if item.document_type else None,
                "report_date": str(item.report_date) if item.report_date else None,
                "processing_status": item.processing_status.value,
                "pageindex_status": item.pageindex_status.value,
                "facts": [
                    row.model_dump(mode="json", exclude_none=True)
                    for row in item.structured_facts[: (12 if compact else 24)]
                ],
                "narrative": [
                    {
                        "heading": row.heading,
                        "page_start": row.page_start,
                        "text": wrap_untrusted_document_text(row.text[:400]),
                    }
                    for row in item.narrative_sections[:6]
                ],
                "source_type": "uploaded_document",
            }
            for item in context.uploaded_documents[:2]
        ]
    if context.lifestyle:
        life = context.lifestyle.model_dump(mode="json", exclude_none=True)
        life.pop("subject_id", None)
        if life:
            payload["lifestyle"] = life
    if context.questionnaire:
        payload["questionnaire"] = [
            row.model_dump(mode="json", exclude_none=True)
            for row in context.questionnaire[: (4 if compact else 8)]
        ]
    if context.source_status:
        payload["source_status"] = {
            key: row.model_dump(mode="json") for key, row in context.source_status.items()
        }
    if evidence_rows:
        payload["evidence"] = evidence_rows
    if not compact:
        if context.scenario:
            payload["scenario"] = context.scenario.model_dump(mode="json", exclude_none=True)
        if context.cross_source:
            payload["cross_source"] = context.cross_source.model_dump(mode="json", exclude_none=True)
        payload["source_conflicts"] = [
            row.model_dump(mode="json", exclude_none=True) for row in (context.source_conflicts or [])[:6]
        ]
    from app.pipeline.observability import trace

    cleaned = to_model_safe_payload(payload)
    trace("MODEL PAYLOAD", fields=sorted(cleaned.keys()) if isinstance(cleaned, dict) else [])
    return cleaned


def _library_refs_block(context: HealthContext) -> str:
    """The model is no longer asked to select educational cards; the backend attaches supporting content."""
    return ""
