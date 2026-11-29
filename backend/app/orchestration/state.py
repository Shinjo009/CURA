"""Per-request graph state. Runtime objects such as the database session stay out of this."""

from __future__ import annotations

from typing import TypedDict


class ConversationState(TypedDict, total=False):
    message: str
    safety_blocked: bool
    safety_category: str | None
    graph_status: str
    persisted: bool
    node_visits: list[str]
