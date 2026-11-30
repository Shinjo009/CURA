"""Conversation writes shared by native chat and the inactive graph.

The CURA database and ConversationRepository stay authoritative. This module
does not open a second store and does not retry generation after a write fails.
"""

from __future__ import annotations


def save_exchange(repo, conversation, user_text: str, assistant_text: str, intent: str | None) -> None:
    """Two committed messages, in order. Used by early replies that are not one turn transaction."""
    repo.add_message(conversation, "user", user_text, intent=intent)
    repo.add_message(conversation, "assistant", assistant_text, intent=intent)


def apply_conversation_state(
    repo,
    conversation,
    *,
    conv_state,
    plan,
    context,
    message: str,
    answer: str,
    suggestions,
    presentation,
    testing_option,
    experience,
    tone,
    rewrite_angle,
    reply_language,
    memory,
):
    """Write the same conversation-state record native chat writes after an ordinary turn."""
    import re

    from app.contracts.conversation_state import ExpectedReplyType
    from app.pipeline.conversation_state import discussed_entities, persistable_state, stated_measurement_keys
    from app.pipeline.tone_signals import FRUSTRATED

    selected_report_id = None
    if context.status != "ambiguous":
        selected_report_id = context.evidence[0].report_id if context.evidence else plan.report_id
    follow = suggestions[0] if suggestions else None
    expected = ExpectedReplyType.none
    if follow and getattr(follow, "expected_reply_type", None):
        try:
            expected = ExpectedReplyType(follow.expected_reply_type)
        except ValueError:
            expected = ExpectedReplyType.none
    if context.status == "ambiguous":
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
        user_message=message,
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
            list(context.personalization.recent_user_context.notes) if context.personalization else None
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
    upset = rewrite_angle or tone.tone == FRUSTRATED
    next_state = next_state.model_copy(update={
        "user_tone": tone.tone,
        "explanations_tried": [] if conv_state.turn_type.value in {"NEW_QUESTION", "TOPIC_SWITCH"} and not rewrite_angle else tried[-6:],
        "frustration_count": (conv_state.frustration_count + 1) if upset else 0,
        "reply_language": reply_language if reply_language != "en" else None,
    })
    repo.update_conversation_state(conversation, next_state.model_dump_json(), commit=False)
    repo.update_context_state(
        conversation,
        marker_code=context.resolved_topic or plan.topic,
        report_id=selected_report_id,
        summary=memory.updated_summary(conversation, plan.intent.value, context.resolved_topic_name or plan.topic_name),
        commit=False,
    )
    return next_state


def save_ordinary_turn(repo, conversation, *, user_content: str, assistant_content: str, intent: str | None, topic, topic_name):
    """One transaction for the user/assistant pair, then the active topic, uncommitted until the caller commits."""
    user_message, assistant_message = repo.add_turn_messages(
        conversation,
        user_content=user_content,
        assistant_content=assistant_content,
        intent=intent,
    )
    repo.update_follow_up(conversation, topic, topic_name, commit=False)
    return user_message, assistant_message
