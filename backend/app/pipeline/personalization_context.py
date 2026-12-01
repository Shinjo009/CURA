"""Summarize existing profile/goals/lifestyle/questionnaire into PersonalizationContext."""

from __future__ import annotations

from app.contracts.blood import BloodReport
from app.contracts.conversation_state import ConversationState
from app.contracts.goals import ALLOWED_GOAL_CODES, GOAL_LABELS, GOAL_METRICS, GOAL_PHRASES, HealthGoal
from app.contracts.health_context import HealthContext
from app.contracts.personalization import (
    CommunicationStyle,
    GoalSource,
    KnownLifestyle,
    LanguageRegister,
    PersonalizationContext,
)
from app.pipeline.baselines import build_baselines, build_health_story, compact_longitudinal
from app.pipeline.clinician_handoff import build_clinician_handoff
from app.pipeline.goal_progress import compute_goal_progress
from app.pipeline.journey import build_health_journey
from app.pipeline.proactive_insights import build_proactive_insights
from app.pipeline.quiet_mode import decide_quiet

_QUICK = r"\b(briefly|in short|quick|just the headline|tl;dr|keep it short|be (?:brief|concise)|short answer)\b"
_DEEP = r"\b(in detail|in more detail|deep dive|explain fully|walk me through|technical|detailed)\b"
_SIMPLE = r"\b(in simple (?:terms|language)|like i('m| am) five|plain (?:english|language))\b"
_TECHNICAL = r"\b(technical|use (?:lab|medical) terms)\b"
_ACTION = r"\b(action[- ]focused|just (?:the )?next steps?|what should i do)\b"

import re

_QUICK_RE = re.compile(_QUICK, re.I)
_DEEP_RE = re.compile(_DEEP, re.I)
_SIMPLE_RE = re.compile(_SIMPLE, re.I)
_TECHNICAL_RE = re.compile(_TECHNICAL, re.I)


def goal_code_from_message(message: str) -> str | None:
    text = (message or "").lower()
    if "goal" not in text and "focus" not in text and "want" not in text and "improving" not in text:
        if not any(token in text for token in ("energy", "metabolic", "sleep", "fitness")):
            return None
    for code, phrases in GOAL_PHRASES:
        if any(phrase in text for phrase in phrases):
            return code
    return None


_ACTION_RE = re.compile(_ACTION, re.I)


def communication_style_from_message(message: str, state: ConversationState | None = None) -> CommunicationStyle:
    if _ACTION_RE.search(message or ""):
        return CommunicationStyle.action_focused
    if _DEEP_RE.search(message or ""):
        return CommunicationStyle.deep
    if _QUICK_RE.search(message or ""):
        return CommunicationStyle.quick
    if state and state.communication_style:
        try:
            return CommunicationStyle(state.communication_style)
        except ValueError:
            if state.communication_style in {"CONCISE", "SHORT"}:
                return CommunicationStyle.quick
            if state.communication_style in {"DETAILED"}:
                return CommunicationStyle.deep
    return CommunicationStyle.standard


def language_register_from_message(message: str) -> LanguageRegister | None:
    if _TECHNICAL_RE.search(message or ""):
        return LanguageRegister.technical
    if _SIMPLE_RE.search(message or ""):
        return LanguageRegister.simple
    return None


def _lifestyle_value(answers, key: str) -> str | None:
    for answer in answers or []:
        if answer.question_key == key and answer.value not in (None, ""):
            return str(answer.value)
    return None


def _supportive(sleep: str | None, activity: str | None, lifestyle) -> list[str]:
    out: list[str] = []
    sleep_text = (sleep or "").lower()
    activity_text = (activity or "").lower()
    level = (getattr(lifestyle, "activity_level", None) or "").lower()
    quality = (getattr(lifestyle, "sleep_quality", None) or "").lower()
    if any(token in sleep_text for token in ("7-9", "7–9", "8-", "8 hours", "7 hours")) or quality in {
        "good",
        "excellent",
    }:
        out.append("sleep")
    if (
        any(token in activity_text for token in ("3-4", "4-5", "5-6", "daily", "most days"))
        or level in {"moderate", "high", "active"}
    ):
        out.append("activity")
    return out


def build_personalization_context(
    context: HealthContext,
    *,
    message: str = "",
    conversation_state: ConversationState | None = None,
) -> PersonalizationContext:
    stored = [goal.goal_code for goal in context.goals or [] if goal.status == "active"]
    stated = goal_code_from_message(message)
    if conversation_state and conversation_state.session_goal_code and not stated:
        stated = conversation_state.session_goal_code
    primary = stored[0] if stored else stated
    secondary = stored[1:]
    source = GoalSource.user_goal if stored else (GoalSource.conversation if stated else None)
    answers = context.questionnaire or []
    sleep = _lifestyle_value(answers, "sleeping_hours") or (context.lifestyle.sleep_quality if context.lifestyle else None)
    activity = _lifestyle_value(answers, "physical_activity_frequency") or (
        context.lifestyle.activity_level if context.lifestyle else None
    )
    diet = _lifestyle_value(answers, "diet_preference")
    if not diet and context.profile and context.profile.dietary_preferences:
        diet = str(context.profile.dietary_preferences[0].value)
    alcohol = _lifestyle_value(answers, "alcohol_frequency")
    smoking = _lifestyle_value(answers, "tobacco_frequency")
    dietary = [diet] if diet else []
    known = KnownLifestyle(
        sleep=sleep,
        activity=activity,
        diet=diet,
        alcohol=alcohol,
        smoking=smoking,
        already_supportive=_supportive(sleep, activity, context.lifestyle),
    )
    recent = extract_recent_context(message, conversation_state)
    return PersonalizationContext(
        primary_health_goal=primary,
        secondary_health_goals=secondary,
        goal_source=source,
        communication_preference=communication_style_from_message(message, conversation_state),
        language_register=language_register_from_message(message),
        dietary_preferences=dietary,
        activity_preferences=[activity] if activity else [],
        known_lifestyle=known,
        recent_user_context=recent,
        health_focus_areas=list(context.domains or []),
        session_only=not bool(stored),
    )


def session_goal(subject_id: str, code: str | None) -> HealthGoal | None:
    if not code or code not in ALLOWED_GOAL_CODES:
        return None
    return HealthGoal(
        subject_id=subject_id,
        goal_code=code,
        label=GOAL_LABELS.get(code, code),
        status="active",
        source="conversation",
        target_metrics=list(GOAL_METRICS.get(code, ())),
    )


def attach_personalization_layer(
    context: HealthContext,
    *,
    message: str = "",
    conversation_state: ConversationState | None = None,
    blood_reports: list[BloodReport] | None = None,
) -> HealthContext:
    if context.knowledge_scope.value != "personal" and not context.markers:
        return context
    perso = build_personalization_context(context, message=message, conversation_state=conversation_state)
    context.personalization = perso
    if perso.primary_health_goal and not any(goal.goal_code == perso.primary_health_goal for goal in context.goals or []):
        extra = session_goal(context.profile.subject_id if context.profile else "session", perso.primary_health_goal)
        if extra:
            context.goals = list(context.goals or []) + [extra]
            context.goal_progress = compute_goal_progress(context.goals, blood_reports or [])
    keys = [m.key for m in context.markers or [] if m.key]
    if perso.primary_health_goal:
        from app.contracts.goals import GOAL_METRICS

        keys = list(dict.fromkeys([*keys, *GOAL_METRICS.get(perso.primary_health_goal, ())]))
    context.baselines = build_baselines(blood_reports, keys)
    perso.personal_baselines = {item.entity: item for item in context.baselines}
    perso.compact_longitudinal = compact_longitudinal(blood_reports, keys=keys, baselines=context.baselines)
    perso.recent_trends = list(perso.compact_longitudinal.trend_summary)
    context.health_story = build_health_story(context, context.baselines)
    perso.reassuring_domains = list(context.health_story.stable_reassuring)
    perso.stable_domains = list(context.health_story.stable_reassuring)
    perso.improved_domains = list(context.health_story.improving)
    context.quiet = decide_quiet(context, message)
    context.health_journey = build_health_journey(context)
    context.clinician_handoff = build_clinician_handoff(context)
    context.proactive_insights = build_proactive_insights(context, conversation_state=conversation_state)
    return context

"""Session-level user-stated context. Never stored as laboratory history."""


import re

from app.contracts.conversation_state import ConversationState
from app.contracts.personalization import RecentContext

_FEVER = re.compile(r"\b(fever|feverish|infection|flu|covid|was sick|felt ill|recent illness)\b", re.I)
_SUPPLEMENT = re.compile(r"\b(started|taking|take)\b.{0,24}\b(b12|vitamin d|iron|supplement|injection)s?\b", re.I)
_DAILY = re.compile(r"\b(i take|take one|once (?:a|per) day|every day|daily)\b", re.I)
_MED = re.compile(r"\b(started|changed|new|stopped)\b.{0,20}\b(medication|medicine|tablet|drug)s?\b", re.I)
_TRAVEL = re.compile(r"\b(travel|flew|flight|jet lag)\b", re.I)
_PREGNANCY = re.compile(r"\b(pregnant|pregnancy)\b", re.I)
_FASTING = re.compile(r"\b(fasting|fasted)\b", re.I)
_DIET_CHANGE = re.compile(r"\b(started .{0,16}diet|went vegetarian|stopped eating|major diet)\b", re.I)
_SYMPTOM = re.compile(r"\b(fatigue|tired|dizzy|headache|pain|cough|nausea)\b", re.I)


def extract_recent_context(message: str, state: ConversationState | None = None) -> RecentContext:
    text = message or ""
    ctx = RecentContext()
    if _FEVER.search(text):
        ctx.illness.append("recent_illness")
        ctx.notes.append("User reported recent illness or fever.")
    if _SUPPLEMENT.search(text) or (
        _DAILY.search(text) and state and (state.expected_reply_type.value == "CLINICAL_CONTEXT" or "supplement" in (state.previous_assistant_follow_up or "").lower())
    ):
        ctx.supplements.append("recent_supplement")
        ctx.notes.append("User reported a recent supplement or injection change.")
    if _MED.search(text):
        ctx.medications.append("recent_medication_change")
        ctx.notes.append("User reported a medication change.")
    if _TRAVEL.search(text):
        ctx.travel.append("recent_travel")
        ctx.notes.append("User reported recent travel.")
    if _PREGNANCY.search(text):
        ctx.pregnancy = "user_stated"
        ctx.notes.append("User mentioned pregnancy.")
    if _FASTING.search(text):
        ctx.fasting_status = "user_stated_fasting"
        ctx.notes.append("User mentioned fasting around testing.")
    if _DIET_CHANGE.search(text):
        ctx.routine_changes.append("diet_change")
        ctx.notes.append("User reported a recent diet change.")
    for match in _SYMPTOM.finditer(text):
        token = match.group(1).lower()
        if token not in ctx.symptoms:
            ctx.symptoms.append(token)
    if state:
        for note in state.recent_context_notes or []:
            if note not in ctx.notes:
                ctx.notes.append(note)
    return ctx
