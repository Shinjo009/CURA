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
    intent: str | None
    needs_personal_data: bool
    needs_blood: bool
    needs_bio_ai: bool
    needs_questionnaire: bool
    needs_lifestyle: bool
    needs_profile: bool
    needs_general: bool
    needs_user_uploaded: bool
    time_scope: str | None
    requested_metrics: list[str]
    topic: str | None
    answer_model_tier: str | None
    clarification: bool
    turn_type: str | None
    retrieval_status: str | None
    db_status: str | None
    context_facts: dict
    prepared: object
    runtime_principal: object
    runtime_builder: object
    runtime_db: object
    runtime_persist: bool
    conversation_id: str | None
    safety_decision: object
    safety_future: object
    health_context: object
    active_plan: object
    answer: str | None
    llm_called: bool
    llm_mode: str | None
    turn_bundle: dict
    chat_response: object
    runtime_progress: object
    runtime_context_ref: object
    llm_result: object
    answer_stages: dict
    model_follow_ups: list
    user_message_id: str | None
    assistant_message_id: str | None
    rewrite_angle: object
    reasoned: object
    runtime_prepared: object
    runtime_skip_record: bool
    runtime_conversation_id: str | None
    runtime_document_ids: list
    source_mode: str | None
    document_id: str | None
    topic_name: str | None
    evidence: list
    follow_ups: list
