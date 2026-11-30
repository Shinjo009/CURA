"""Import map for the pipeline modules.

Status stays NOT_MIGRATED until a graph node is the only owner of that module's work.
"""

from __future__ import annotations

import ast
from pathlib import Path

PIPELINE = Path(__file__).resolve().parents[1] / "pipeline"
BACKEND = PIPELINE.parents[1]

BUCKETS: dict[str, tuple[str, ...]] = {
    "workflow": ("__init__.py", "service.py", "stages.py", "observability.py", "dev_trace.py", "operations.py"),
    "safety": (
        "safety.py", "safety_classifier.py", "safety_messages.py", "red_flags.py", "urgency_guard.py",
        "dlp.py", "identity_filter.py", "line_safe.py", "clinical_postcheck.py", "clinical_thresholds.py",
        "clinician_handoff.py", "grounding.py", "numeric_grounding.py", "claim_check.py", "validator.py",
        "answer_judge.py", "answer_consistency.py", "quality_gate.py", "package_policy.py", "diet_rules.py",
        "safety_gate.py",
    ),
    "routing": (
        "intent.py", "planner.py", "query_planner.py", "semantic_plan.py", "evidence_planner.py",
        "response_planner.py", "source_routing.py", "questionnaire_intent.py", "questionnaire_relevance.py",
        "questionnaire_topics.py", "health_topics.py", "health_domains.py", "ontology.py", "lab_parameters.py",
        "turn_kinds.py", "task_contract.py", "topic_risk.py", "test_need.py", "package_matcher.py",
        "turn_plan.py", "turn_context.py", "turn_persistence.py", "specialised_turns.py",
        "document_execution.py", "cross_source_execution.py", "execution_path.py", "progress_events.py",
        "evaluation_record.py",
    ),
    "context": (
        "context_builder.py", "context_merger.py", "evidence_inventory.py", "answer_evidence.py",
        "fact_envelope.py", "data.py", "retrieval_executor.py", "model_safe_context.py", "relevant_context.py",
        "recent_context.py", "personal_selection.py", "personal_profile.py", "personal_projection.py",
        "personalization_context.py", "personalization_layer.py", "general_personalization.py",
        "bio_ai_selection.py", "health_gateway.py", "health_sources.py", "health_snapshot.py",
        "health_timeline.py", "overview_cache.py", "document_context.py", "document_select.py",
    ),
    "prompts": (
        "prompt_builder.py", "prompt_modules.py", "reasoning.py", "education_answer.py", "document_answer.py",
        "answer_shape.py", "language.py", "indic_terms.py", "medical_terms.py", "translation.py",
    ),
    "conversation": (
        "conversation_state.py", "conversation_title.py", "conversation_experience.py", "tone_signals.py",
        "quiet_mode.py",
    ),
    "response": (
        "composer.py", "presentation.py", "presentation_policy.py", "semantic_blocks.py", "visible_output.py",
        "markdown_tidy.py", "answer_polish.py", "response_mode.py", "experience_orchestrator.py",
        "followup_generator.py", "gap_words.py", "provenance.py", "supporting_content.py", "renderer.py",
        "recommendation_engine.py", "testing_option.py", "answer_generation.py", "response_preparation.py",
    ),
    "domain": (
        "baselines.py", "cross_source.py", "derived.py", "diagnostic_catalog.py", "goal_progress.py",
        "health_gaps.py", "health_narrative.py", "health_overview.py", "health_patterns.py", "health_scenario.py",
        "health_story.py", "insight_candidates.py", "journey.py", "longitudinal.py", "me_service.py",
        "micro_insights.py", "narrative.py", "priority.py", "proactive_insights.py", "report_explainer.py",
        "starters.py", "suggestion_engine.py", "trend_engine.py", "unified_service.py", "unified_wording.py",
    ),
}


def pipeline_modules() -> list[str]:
    return sorted(path.name for path in PIPELINE.glob("*.py"))


def bucket_of(name: str) -> str:
    for bucket, names in BUCKETS.items():
        if name in names:
            return bucket
    return "unassigned"


def _imported_modules(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.pipeline."):
            found.add(node.module.removeprefix("app.pipeline.").split(".")[0] + ".py")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.pipeline."):
                    found.add(alias.name.removeprefix("app.pipeline.").split(".")[0] + ".py")
    return found


def caller_map() -> dict[str, list[str]]:
    """Static import callers under backend/. Dynamic imports are not included."""
    callers: dict[str, set[str]] = {name: set() for name in pipeline_modules()}
    for path in BACKEND.rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for name in _imported_modules(tree):
            if name in callers:
                callers[name].add(str(path.relative_to(BACKEND)))
    return {name: sorted(paths) for name, paths in callers.items()}


SHARED = {
    "safety_gate.py": "safety_gate.local_safety_decision",
    "turn_plan.py": "turn_plan.build_turn_plan",
    "turn_context.py": "turn_context.build_turn_context",
    "answer_generation.py": "answer_generation.complete_structured_answer",
    "response_preparation.py": "response_preparation.prepare_validated_response",
    "turn_persistence.py": "turn_persistence.save_ordinary_turn",
    "specialised_turns.py": "specialised_turns.early_reply",
    "document_execution.py": "document_execution.explain_uploaded_documents",
    "cross_source_execution.py": "cross_source_execution.run_cross_source",
    "execution_path.py": "execution_path.choose_execution",
    "progress_events.py": "progress_events.emit_plan_stages",
    "evaluation_record.py": "evaluation_record.record_evaluation",
}


def inventory() -> list[dict]:
    callers = caller_map()
    rows = []
    for name in pipeline_modules():
        shared = name in SHARED
        rows.append({
            "module": name,
            "bucket": bucket_of(name),
            "responsibility": bucket_of(name),
            "status": "SHARED" if shared else "NOT_MIGRATED",
            "owner": SHARED.get(name, name),
            "parity": "verified" if shared else "native_only",
            "caller_count": len(callers.get(name) or []),
            "callers": callers.get(name) or [],
        })
    return rows
