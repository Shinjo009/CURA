import re

from app.contracts.bio_ai import BioAIRisk
from app.contracts.health_context import HealthContext, SourceConflict
from app.pipeline.presentation import (
    bio_ai_source_label,
    format_user_date,
    sanitize_internal_ids,
    user_source_caption,
)

BIO_AI_DISCLAIMER = "These scores are from your Bio-AI assessment and are not a medical diagnosis."


def format_bio_ai_score_value(score: float) -> str:
    if float(score).is_integer():
        return str(int(score))
    return str(score)


def format_bio_ai_risk_line(risk: BioAIRisk) -> str:
    name = (risk.name or risk.code or "Assessment").strip()
    if risk.score is None:
        return f"• **{name}:** No score reported"
    score = format_bio_ai_score_value(risk.score)
    status = (risk.status or "").strip()
    if status:
        return f"• **{name}:** {score} ({status})"
    return f"• **{name}:** {score}"


def render_bio_ai_score_list(risks: list[BioAIRisk]) -> str:
    lines = [format_bio_ai_risk_line(risk) for risk in risks]
    return (
        "Your Bio-AI Report\n\n"
        "Your latest Bio-AI assessment shows:\n\n"
        + "\n".join(lines)
        + f"\n\n{BIO_AI_DISCLAIMER}"
    )


def _explicit_dates(message: str) -> bool:
    import re

    return len(re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", message or "")) >= 1


def _asked_dates(message: str) -> list[str]:
    import re

    return sorted(set(re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", message or "")))


def _day(value) -> str:
    return (value.isoformat() if hasattr(value, "isoformat") else str(value or ""))[:10]


def _date_gap_note(message: str, context) -> str:
    """When none of the stored results is from a date the person asked about, say so before showing anything."""
    asked = _asked_dates(message)
    if not asked:
        return ""
    held = {_day(m.measured_at) for m in context.markers} | {
        _day(getattr(r, "measured_at", None)) for r in context.bio_ai_risks
    }
    held.discard("")
    if any(day in held for day in asked):
        return ""
    return f"I don't have a result from {', '.join(asked)}. The most recent results on record are:\n\n"


def _stored_flag(marker) -> str:
    flag = getattr(getattr(marker, "flag", None), "value", getattr(marker, "flag", None))
    if flag in {"high", "low", "critical", "normal"}:
        return f" ({flag})"
    return ""


def _observation_identity(marker) -> tuple:
    when = marker.measured_at.isoformat() if hasattr(marker.measured_at, "isoformat") else str(marker.measured_at or "")
    source = getattr(marker, "source_type", None) or getattr(marker, "source", None) or "blood_report"
    return (
        str(getattr(marker, "key", None) or marker.name or "").strip().lower(),
        str(source),
        str(when)[:10],
        str(marker.value),
    )


def _dated_marker_line(marker) -> str:
    value = "unavailable" if marker.value is None else f"{marker.value} {marker.unit or ''}".strip()
    dispute = getattr(marker, "disputed_value", None)
    if dispute is not None:
        other = f"{dispute} {getattr(marker, 'disputed_unit', None) or ''}".strip()
        origin = getattr(marker, "disputed_origin", None) or "another field on the same report"
        value += (
            f". A second reading on this report is {other} from {origin}. "
            "The two readings disagree, so neither one is treated as the only result"
        )
    when = marker.measured_at.isoformat() if hasattr(marker.measured_at, "isoformat") else str(marker.measured_at or "unknown date")
    return f"• **{marker.name}:** {value}{_stored_flag(marker)} on {when}"


def _range_absence(context, message: str) -> str:
    import re

    if not re.search(r"reference range", message or "", re.I):
        return ""
    bare = [
        marker
        for marker in context.markers
        if marker.reference_low is None and marker.reference_high is None
    ]
    if not bare:
        return ""
    return "\n\nNo reference range is stored for that result."


def _format_report_day(value) -> str:
    return format_user_date(value) or str(value)


def render_missing_blood_marker(context: HealthContext) -> str:
    item = next(
        (row for row in context.missing if row.reason in {"no_reports", "not_in_reports"}),
        context.missing[0] if context.missing else None,
    )
    label = (item.name if item else None) or context.resolved_topic_name
    derived_key = (getattr(item, "key", None) or context.resolved_topic or "").lower()
    derived_label = (label or "").strip().lower()
    if derived_key in {"bmi", "waist", "mentzer"} or derived_label in {"bmi", "waist", "body mass index", "mentzer index"}:
        name = label or "BMI"
        return (
            f"{name} is calculated from height and weight. It is not a blood-test result, "
            "so I will not look it up on a lab report. I can explain how it is used and typical ranges."
        )
    if label and label.strip().lower() in {"blood", "blood report"}:
        label = context.resolved_topic_name
    if label and label.islower() and len(label) <= 4:
        label = label.upper()  # short test codes: "psa" -> "PSA"
    if item and item.reason == "not_in_reports":
        scope = item.scope or "the reports checked"
        if scope in {"latest blood report", "the reports checked"}:
            caption = user_source_caption("blood_report", item.report_date, latest=True)
            scope = caption or scope
        if label and item.related_available:
            return (
                f"I don't see {label} in {scope}. It does list {item.related_available}, which is "
                "a related marker, but it is a different measurement, so I won't swap one for the other. "
                "If you have a report that includes it, upload it and I will walk you through it."
            )
        if label:
            return (
                f"I don't see {label} in {scope}, so that value is not available to me yet, and I would rather not guess. "
                "If it was tested somewhere else, upload that report and I will explain it for you."
            )
        return f"That biomarker is not available in {scope}. I will not invent a value."
    if label:
        return f"No matching blood result is available for {label}."
    return "No matching blood result is available."


def render_bio_ai_ambiguity(context: HealthContext) -> str:
    named = list(getattr(context, "bio_ai_risks", None) or [])
    labels_for = list(context.disambiguation or [])
    if named:
        bits = []
        for index, risk in enumerate(named):
            label = "Bio-AI report"
            if index < len(labels_for):
                label = bio_ai_source_label(labels_for[index].label or labels_for[index].source_line) or label
            score = getattr(risk, "score", None)
            status = getattr(risk, "status", None) or "unlabelled"
            name = getattr(risk, "name", None) or "This assessment"
            score_bit = f"{score:g}" if isinstance(score, (int, float)) else "an unreported score"
            bits.append(f"{label}: {name} {score_bit}, {status}")
        listed = "; ".join(bits)
        return (
            f"You have more than one Bio-AI assessment for this. {listed}. "
            "A score is a risk estimate, not a diagnosis. Which report should I explain?"
        )
    candidates = list(context.disambiguation or [])
    count = len(candidates)
    count_word = {2: "two", 3: "three"}.get(count, str(count) if count else "multiple")
    dates = {item.report_date for item in candidates if item.report_date}
    date_bit = f" from {_format_report_day(next(iter(dates)))}" if len(dates) == 1 else ""
    labels = []
    for item in candidates:
        labels.append(bio_ai_source_label(item.label or item.source_line))
    labels = list(dict.fromkeys(labels))
    if len(labels) >= 2:
        label_bit = f" One is a {labels[0]} and the other is an {labels[1]}." if len(labels) == 2 else " " + " ".join(labels) + "."
    else:
        label_bit = ""
    return (
        f"I found {count_word} Bio-AI reports{date_bit}.{label_bit} "
        "Which report would you like me to use?"
    )


def render_source_conflicts(conflicts: list[SourceConflict]) -> str:
    lines = ["These records contain different values. I will not combine them into one number."]
    for conflict in conflicts:
        for item in conflict.values:
            unit = f" {item.unit}" if item.unit else ""
            value = f"{item.value}{unit}" if item.value is not None else "not found"
            source = (item.source or "").lower()
            if "upload" in source:
                label = "uploaded report"
            elif "bio" in source:
                label = "SuperShyft Bio-AI report"
            else:
                label = "SuperShyft report"
            dated = item.measured_at.isoformat() if item.measured_at else "date not shown"
            page = f" (page {item.page})" if item.page else ""
            lines.append(f"Your {label} dated {dated}{page} shows {conflict.name} {value}.")
    return " ".join(lines)


def render_mixed_retrieved_sources(context: HealthContext) -> str:
    if context.source_conflicts:
        return render_source_conflicts(context.source_conflicts)
    parts: list[str] = ["I used more than one of your health sources. Values are kept separate by source."]
    for fact in context.facts or []:
        if fact.source_type == "medical_knowledge":
            continue
        if fact.value is None:
            continue
        unit = f" {fact.unit}" if fact.unit else ""
        source = fact.source_type or fact.source
        dated = ""
        if fact.measured_at:
            dated = f" dated {fact.measured_at}"
        page = f" page {fact.page}" if fact.page else ""
        parts.append(f"{fact.fact} {fact.value}{unit} from {source}{dated}{page}.")
    if context.metabolic_age is not None and not any(
        (fact.fact or "").lower() == "metabolic_age" for fact in (context.facts or [])
    ):
        parts.append(f"metabolic age {context.metabolic_age} from supershyft_bio_ai.")
    return " ".join(parts)


def render_questionnaire_answers(context: HealthContext) -> str:
    answers = list(context.questionnaire or [])
    if not answers:
        return "No matching questionnaire answers are stored for that question."
    lines = []
    for answer in answers:
        label = (answer.question or answer.question_key or "Answer").strip()
        value = "not recorded" if answer.value in (None, "") else str(answer.value)
        if answer.unit:
            value = f"{value} {answer.unit}".strip()
        lines.append(f"• **{label}:** {value}")
    return (
        "From your latest health questionnaire:\n\n"
        + "\n".join(lines)
        + "\n\nThese are your questionnaire answers, not laboratory measurements."
    )


def _derived_and_stated(context: HealthContext, message: str = "") -> str:
    parts: list[str] = []
    asked = (message or "").lower()
    for row in context.derived or []:
        fact = (row.fact or "").lower()
        # A stored BMI is valid only as an answer to a weight question. Do not
        # attach it to an unrelated marker explanation.
        if fact == "bmi" and not any(token in asked for token in ("bmi", "body mass", "weight")):
            continue
        unit = f" {row.unit}" if row.unit else ""
        note = f" ({'; '.join(row.notes)})" if row.notes else ""
        parts.append(f" Derived {row.fact}: {row.value}{unit}{note}.")
    for row in context.user_stated or []:
        parts.append(
            f" You stated {row.fact} {row.value}; that is user-stated health information, not a laboratory measurement."
        )
    for item in context.missing or []:
        # A marker left out of this answer is not the same as a marker absent from the record.
        if item.reason == "not_computable" and item.key in {"mentzer", "bmi", "waist"}:
            parts.append(f" {item.name} was not computable from the values on this report.")
    return "".join(parts)


class DeterministicRenderer:
    """Development/test renderer used when ENABLE_LLM=false."""

    def render(self, message: str, context: HealthContext) -> str:
        return sanitize_internal_ids(self._render(message, context))

    def _render(self, message: str, context: HealthContext) -> str:
        mixed_types = {fact.source_type for fact in (context.facts or []) if fact.source_type}
        uploaded_and_ss = "uploaded_document" in mixed_types and any(
            (item or "").startswith("supershyft_") for item in mixed_types
        )
        if context.source_conflicts or uploaded_and_ss:
            return render_mixed_retrieved_sources(context)
        if context.intent.value == "personal_profile" and context.profile:
            missing = ", ".join(context.profile.missing) or "none noted"
            diet = ", ".join(str(f.value) for f in context.profile.dietary_preferences) or "not recorded"
            goals = ", ".join(str(f.value) for f in context.profile.health_goals) or "not recorded"
            return (
                f"Stored profile facts only. Dietary preference: {diet}. "
                f"Health goals: {goals}. Missing structured fields: {missing}. "
                "Conversation history is not used as a source of these facts."
            )
        if context.intent.value == "questionnaire_lookup":
            return render_questionnaire_answers(context)
        if context.intent.value == "report_explanation":
            from app.pipeline.report_explainer import explain_blood_report

            summary = context.in_range_summary
            return explain_blood_report(
                context.markers,
                in_range=summary.in_range if summary else None,
                out_of_range=summary.out_of_range if summary else None,
            )
        if context.intent.value == "health_goal_progress":
            if not context.goal_progress:
                return (
                    "No structured health goals are stored yet, so progress cannot be calculated "
                    "from historical records."
                )
            parts = [item.summary for item in context.goal_progress]
            return " ".join(parts) + " Progress is calculated only from stored reports."
        if context.intent.value == "health_scenario" and context.requested_entity_codes and not context.markers:
            from app.pipeline.report_explainer import explain_missing_topic

            return explain_missing_topic(context.requested_entity_codes)
        if context.intent.value == "health_scenario" and context.markers and context.requested_entity_codes:
            from app.pipeline.report_explainer import answer_markers

            # A topic question ("How is my liver?"): explain those tests, not the whole report.
            return answer_markers(context.markers, message)
        if context.intent.value == "health_scenario" and context.markers and question_kind_of(message) in {"top", "foods", "actions"}:
            from app.pipeline.report_explainer import answer_markers

            return answer_markers(context.markers, message)
        if context.intent.value == "health_scenario" and context.markers:
            from app.pipeline.report_explainer import explain_overall

            summary = context.in_range_summary
            return explain_overall(
                context.markers,
                context.bio_ai_risks,
                in_range=summary.in_range if summary else None,
                out_of_range=summary.out_of_range if summary else None,
            )
        if context.intent.value == "health_scenario" and context.scenario:
            from app.pipeline.narrative import build_narrative_summary, flatten_narrative

            overall, themes, _raw, next_action = build_narrative_summary(context, message=message)
            return flatten_narrative(overall, themes, next_action)
        if context.intent.value == "nutrition_guidance":
            if not context.recommendations:
                return (
                    "I don't have enough supported health and dietary context to provide personalized food guidance. "
                    "I can still explain general healthy eating principles."
                )
            items = " ".join(r.text for r in context.recommendations[:5])
            return (
                f"{items} These are general food and lifestyle suggestions, not clinical dietary treatment."
            )
        if context.status == "ambiguous":
            return render_bio_ai_ambiguity(context)
        if _explicit_dates(message) and (context.markers or context.bio_ai_risks or context.questionnaire):
            lines = []
            seen = set()
            shown_names = set()
            shown_values = set()
            for marker in context.markers:
                identity = _observation_identity(marker)
                if identity in seen:
                    continue
                seen.add(identity)
                lines.append(_dated_marker_line(marker))
                shown_names.add(str(getattr(marker, "key", None) or "").replace("_", " ").lower())
                shown_names.add(str(marker.name or "").strip().lower())
                if marker.value is not None:
                    shown_values.add(str(marker.value))
            for risk in context.bio_ai_risks:
                when = getattr(risk, "measured_at", None)
                day = when.isoformat()[:10] if hasattr(when, "isoformat") else ""
                lines.append(f"{format_bio_ai_risk_line(risk)}{(' on ' + day) if day else ''}")
            shown_q = False
            lowered = (message or "").lower()
            for answer in context.questionnaire or []:
                question = (answer.question or "").strip().lower()
                key_phrase = (answer.question_key or "").replace("_", " ")
                if answer.value in (None, ""):
                    continue
                if not ((question and question[:48] in lowered) or (key_phrase and key_phrase in lowered)):
                    continue
                repeated = str(answer.value) in shown_values and (
                    key_phrase.lower() in shown_names or question[:48] in shown_names
                )
                if repeated:
                    continue
                recorded = getattr(answer, "recorded_at", None)
                dated = "" if recorded else " Completion date is not stored."
                lines.append(f"• **{answer.question or answer.question_key}:** {answer.value}.{dated}")
                shown_q = True
            note = "\n\nThe questionnaire answer is separate from the laboratory result." if shown_q else ""
            gap = _date_gap_note(message, context)
            heading = gap or "Stored results for the requested dates:\n\n"
            return heading + "\n".join(lines) + _range_absence(context, message) + note
        if context.intent.value == "latest_result" and context.markers:
            extra = _derived_and_stated(context, message)
            if len(context.markers) > 1:
                from app.pipeline.report_explainer import answer_markers

                explained = answer_markers(context.markers, message)
                if explained:
                    return explained + extra
            m = context.markers[0]
            date = context.evidence[0].report_date if context.evidence else m.measured_at
            if getattr(m, "disputed_value", None) is not None:
                return _dated_marker_line(m) + _derived_and_stated(context, message)
            value = "unavailable" if m.value is None else f"{m.value} {m.unit or ''}".strip()
            caption = user_source_caption("blood_report", date, latest=True)
            flag = m.flag.value.replace("_", " ")
            status = f" ({flag})" if flag in {"low", "high", "critical"} else ""
            from app.pipeline.clinical_thresholds import clinical_note

            note = clinical_note(m)
            return (
                f"Your latest {m.name} is {value}{status}. "
                + (f"{note.text} " if note else "")
                + f"{caption}."
                + extra
            )
        if context.intent.value == "previous_result" and context.markers:
            m = context.markers[0]
            date = context.evidence[0].report_date if context.evidence else "unknown date"
            if getattr(m, "disputed_value", None) is not None:
                return _dated_marker_line(m)
            value = "unavailable" if m.value is None else f"{m.value} {m.unit or ''}".strip()
            return (
                f"Your previous {m.name} result was {value}. "
                f"{user_source_caption('blood_report', date, latest=False)}."
            )
        if context.intent.value == "trend" and context.comparisons:
            if context.premise_verified is False and context.premise and context.premise.note:
                return (
                    context.premise.note
                    + " I will not explain a change that is not present in the retrieved reports."
                )
            return render_trend_sentence(context, context.comparisons[0])
        if context.intent.value == "blood_marker_explanation" and context.markers:
            from app.pipeline.report_explainer import answer_markers

            explained = answer_markers(context.markers, message)
            if explained:
                return explained + _derived_and_stated(context, message)
        if context.intent.value == "bio_ai_comparison":
            from app.pipeline.report_explainer import explain_bio_comparison

            # Blood comparisons can ride along in the context; only Bio-AI scores belong here.
            risk_codes = {str(r.code) for r in context.bio_ai_risks or []}
            names = {str(r.code): r.name for r in context.bio_ai_risks or []}
            bio = [c for c in context.comparisons or [] if str(c.topic) in risk_codes]
            return explain_bio_comparison(bio, names)
        if context.intent.value == "bio_ai_score" and context.bio_ai_risks:
            if len(context.bio_ai_risks) > 1:
                from app.pipeline.report_explainer import explain_bio_ai

                return explain_bio_ai(context.bio_ai_risks, context.markers)
            return render_bio_ai_score_list(context.bio_ai_risks)
        if context.intent.value == "bio_ai_explanation" and len(context.bio_ai_risks or []) > 1 and not context.comparisons:
            from app.pipeline.report_explainer import explain_bio_ai

            return explain_bio_ai(context.bio_ai_risks, context.markers)
        if context.intent.value == "bio_ai_explanation" and len(context.bio_ai_risks or []) == 1:
            from app.pipeline.report_explainer import explain_bio_risk

            risk = context.bio_ai_risks[0]
            comparison = next(
                (c for c in context.comparisons or [] if str(c.topic) == str(risk.code)), None
            )
            return explain_bio_risk(risk, comparison=comparison, markers=context.markers)
        if context.intent.value == "bio_ai_explanation" and context.bio_ai_risks:
            extra = ""
            risk_codes = {str(r.code) for r in context.bio_ai_risks}
            if context.comparisons and str(context.comparisons[0].topic) in risk_codes:
                c = context.comparisons[0]
                extra = (
                    f" Across the previous and latest Bio-AI assessments, the score moved "
                    f"from {c.previous_value} to {c.current_value} ({c.direction}, {c.percentage_change}%)."
                )
            lines = [format_bio_ai_risk_line(r) for r in context.bio_ai_risks]
            return (
                "Your latest Bio-AI assessment shows:\n\n"
                + "\n".join(lines)
                + extra
                + f"\n\n{BIO_AI_DISCLAIMER}"
            )
        if context.intent.value in {"latest_result", "previous_result", "blood_marker_explanation"}:
            if context.missing and not context.markers:
                blood_missing = next(
                    (row for row in context.missing if row.reason in {"no_reports", "not_in_reports"}),
                    None,
                )
                if blood_missing:
                    return render_missing_blood_marker(context)
        if context.missing and not context.markers and not context.bio_ai_risks:
            item = context.missing[0]
            if item.reason == "no_goals":
                return (
                    "No structured health goals are stored yet, so I cannot calculate progress "
                    "from historical records."
                )
            if item.reason == "score_not_available":
                return "Score not available in this report."
            if item.reason == "insufficient_history":
                label = context.resolved_topic_name or item.name
                return (
                    f"I only have one {label} result available, so I can't determine a trend yet. "
                    "I will not invent a previous value."
                )
            if item.reason == "no_previous":
                label = context.resolved_topic_name or item.name
                return (
                    f"I only have one {label} result available, so I can't show a previous result yet."
                )
            label = item.name or context.resolved_topic_name or "that"
            return (
                f"I couldn't find a {label} result in the health data currently available to me. "
                "I will not invent it."
            )
        if context.intent.value == "broad_health_summary" and context.requested_entity_codes and not context.markers:
            from app.pipeline.report_explainer import explain_missing_topic

            return explain_missing_topic(context.requested_entity_codes)
        if context.intent.value == "broad_health_summary" and context.markers and context.requested_entity_codes:
            from app.pipeline.report_explainer import answer_markers

            # A topic question ("How is my liver?"): explain those tests, not the whole report.
            return answer_markers(context.markers, message)
        if context.intent.value == "broad_health_summary" and context.markers and question_kind_of(message) in {"top", "foods", "actions"}:
            from app.pipeline.report_explainer import answer_markers

            return answer_markers(context.markers, message)
        if context.intent.value == "broad_health_summary" and context.markers:
            from app.pipeline.report_explainer import explain_overall

            summary = context.in_range_summary
            return explain_overall(
                context.markers,
                context.bio_ai_risks,
                in_range=summary.in_range if summary else None,
                out_of_range=summary.out_of_range if summary else None,
            )
        if context.intent.value == "follow_up" and context.markers:
            from app.pipeline.report_explainer import answer_markers

            explained = answer_markers(context.markers, message)
            if explained:
                return explained
        if context.intent.value == "general_health_question":
            from app.core.copy import GENERAL_KNOWLEDGE_UNAVAILABLE
            from app.pipeline.education_answer import general_education_answer

            from app.pipeline.education_answer import REWRITE_UNAVAILABLE

            if getattr(context, "rewrite_previous_answer", None):
                return REWRITE_UNAVAILABLE
            return general_education_answer(message) or GENERAL_KNOWLEDGE_UNAVAILABLE
        return "I could not find that in your records yet. Try asking about a specific result, like your vitamin D or HbA1c, or upload a report and I will explain it."


def _iron_pattern_note(context: HealthContext) -> str:
    keys = {m.key: m for m in context.markers}
    low = []
    for key in ("hemoglobin", "mcv", "mch", "iron"):
        marker = keys.get(key)
        if marker and marker.flag.value == "low":
            low.append(f"{marker.name} {marker.value} {marker.unit or ''}".strip())
    if len(low) < 2:
        return ""
    return (
        " Together, low haemoglobin with low MCV/MCH and/or low serum iron can be discussed with a clinician "
        "as a possible iron-related pattern; this is not a diagnosis of iron deficiency or anaemia."
    )


def _source_gap_sentence(context: HealthContext) -> str:
    gaps = []
    for row in context.source_outcomes or []:
        status = getattr(row.status, "value", row.status)
        if status in {"empty", "unavailable"}:
            gaps.append(f"{row.source.replace('_', ' ')} was {status}")
    if not gaps:
        return ""
    return "Unavailable sources: " + "; ".join(gaps) + "."


def _genuine_report(message: str | None) -> bool:
    from app.pipeline.response_planner import is_report_level_request

    text = message or ""
    if is_report_level_request(text):
        return True
    return bool(re.search(
        r"\b(overall health|important findings|health scenario|summarize my health|complete health|"
        r"biggest health concerns|blood reports?|blood tests?|lab reports?|"
        r"explain my (?:latest |last |current )?(?:blood |lab )?reports?)\b",
        text,
        re.I,
    ))


def question_kind_of(message: str | None) -> str | None:
    from app.pipeline.report_explainer import question_kind

    return question_kind(message)


def render_diagnosis_restraint(context: HealthContext) -> str:
    from app.pipeline.report_explainer import explain_markers, explain_missing_topic

    explained = explain_markers(list(context.markers or []))
    if not explained and context.requested_entity_codes:
        return (
            "I can't diagnose a condition. Only a doctor can do that, usually with a few more tests. "
            + explain_missing_topic(context.requested_entity_codes)
        )
    diabetes = next((r for r in context.bio_ai_risks if (r.code or "") in {"type_2_diabetes", "diabetes"}), None)
    has_results = bool(explained) or bool(diabetes and diabetes.score is not None)
    parts = [
        "I can't diagnose a condition. Only a doctor can do that, usually with a few more tests. "
        + ("Here is what your results show." if has_results else "Tell me which result or worry you have in mind, and I will walk you through what it shows.")
    ]
    if explained:
        parts.append(explained)
    if diabetes and diabetes.score is not None:
        parts.append(
            f"Your Bio-AI type 2 diabetes risk estimate is {format_bio_ai_score_value(diabetes.score)}"
            + (f" ({diabetes.status})" if diabetes.status else "")
            + ". That is a risk estimate, not a diagnosis."
        )
    parts.append("If you are worried, go through these results with your doctor. They can tell you what they mean for you.")
    return "\n\n".join(parts)


def render_provenance(context: HealthContext) -> str:
    family = {"cholesterol", "ldl", "hdl", "triglycerides"}
    topic = (context.resolved_topic or "").lower()
    markers = list(context.markers)
    if topic in family or topic == "cholesterol":
        lipid = [m for m in markers if m.key in family]
        if len(lipid) > 1:
            bits = []
            for m in lipid:
                evid = next((e for e in context.evidence if e.marker == m.name or e.report_id == m.report_id), None)
                bits.append(
                    f"{m.name} {m.value} {m.unit or ''} from {user_source_caption('blood_report', m.measured_at or (evid.report_date if evid else None))}"
                )
            return (
                "I used these labelled lipid values from your blood report, not a single unnamed cholesterol number: "
                + "; ".join(bits)
                + "."
            )
    if markers:
        m = markers[0]
        evid = context.evidence[0] if context.evidence else None
        caption = user_source_caption("blood_report", m.measured_at or (evid.report_date if evid else None))
        return (
            f"That {m.name} value is {m.value} {m.unit or ''} from {caption}. "
            "It is a measured lab result, not general medical knowledge."
        )
    if context.bio_ai_risks:
        risk = context.bio_ai_risks[0]
        evid = context.evidence[0] if context.evidence else None
        caption = user_source_caption("bio_ai_report", evid.report_date if evid else None)
        return (
            f"That figure is the Bio-AI {risk.name or risk.code} assessment "
            f"{format_bio_ai_score_value(risk.score) if risk.score is not None else ''} "
            f"from {caption}. "
            "It is an assessment, not a diagnosis."
        )
    return "I do not have a stored personal value for that follow-up, so I cannot name a source."


def _fmt(value) -> str:
    """Stored values exactly as stored (18.0 stays 18.0)."""
    return str(value)


def _fmt_delta(value: float) -> str:
    """A computed difference: rounded only to remove float noise (6.1 - 6.2 = 0.1)."""
    return f"{round(abs(value), 4):g}"


def render_trend_sentence(context: HealthContext, c) -> str:
    """Previous -> latest with dates, the exact change, and where it sits against the report range.

    Direction words come from the report's own range (closer to / further from / back within),
    never from a guess about whether higher or lower is better for that marker.
    """
    name = context.resolved_topic_name or c.topic
    marker = next((m for m in context.markers or [] if m.key == c.topic), None)
    unit = (marker.unit or "") if marker else ""
    pct_unit = unit.strip() == "%"
    unit_text = "%" if pct_unit else (f" {unit}" if unit else "")
    prev = f"{_fmt(c.previous_value)}{unit_text}"
    latest = f"{_fmt(c.current_value)}{unit_text}"
    delta = c.absolute_delta if c.absolute_delta is not None else round(c.current_value - c.previous_value, 4)
    if delta == 0:
        return (
            f"Your {name} was {latest} on {format_user_date(c.current_date)}, the same as on "
            f"{format_user_date(c.previous_date)}."
        )
    verb = "decreased" if delta < 0 else "increased"
    size = f"{_fmt_delta(delta)} percentage points" if pct_unit else f"{_fmt_delta(delta)}{(' ' + unit) if unit else ''}"
    pct = f" (about {abs(c.percentage_change):.1f}%)" if c.percentage_change is not None and not pct_unit else ""
    text = (
        f"Your {name} {verb} from {prev} on {format_user_date(c.previous_date)} to {latest} on "
        f"{format_user_date(c.current_date)}, a change of {size}{pct}."
    )
    if marker is None or (marker.reference_low is None and marker.reference_high is None):
        return text

    def outside(value: float) -> float:
        if marker.reference_high is not None and value > marker.reference_high:
            return value - marker.reference_high
        if marker.reference_low is not None and value < marker.reference_low:
            return marker.reference_low - value
        return 0.0

    before, after = outside(c.previous_value), outside(c.current_value)
    if marker.reference_low in (None, 0) and marker.reference_high is not None:
        ref = f"below {marker.reference_high:g}{unit_text}"
    elif marker.reference_high is None:
        ref = f"above {marker.reference_low:g}{unit_text}"
    else:
        ref = f"{marker.reference_low:g}–{marker.reference_high:g}{unit_text}"
    if after == 0 and before > 0:
        text += f" That brings it back within your report's range ({ref})."
    elif after == 0:
        text += f" Both readings sit within your report's range ({ref})."
    elif after < before:
        text += (
            f" That is movement toward your report's range ({ref}), although the latest result is still "
            f"flagged {getattr(marker.flag, 'value', marker.flag)}."
        )
    else:
        text += f" That moves it further from your report's range ({ref}), so it is worth keeping an eye on."
    return text
