"""Conversation writes shared by native chat and the inactive graph.

The CURA database and ConversationRepository stay authoritative. This module
does not open a second store and does not retry generation after a write fails.
"""

from __future__ import annotations


def save_exchange(repo, conversation, user_text: str, assistant_text: str, intent: str | None) -> None:
    """Two committed messages, in order. Used by early replies that are not one turn transaction."""
    repo.add_message(conversation, "user", user_text, intent=intent)
    repo.add_message(conversation, "assistant", assistant_text, intent=intent)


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
