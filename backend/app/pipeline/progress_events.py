"""Processing-stage events shared by native chat and the inactive graph."""

from __future__ import annotations

from app.contracts.processing import ProcessingStage


def emit_plan_stages(progress, plan, *, follow_up: bool) -> None:
    """Same stage order ChatService used before retrieval."""
    if progress is None or plan is None:
        return
    if follow_up:
        progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
        return
    if plan.needs_cross_source:
        progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
        return
    if plan.needs_user_uploaded and not (plan.needs_blood or plan.needs_bio_ai or plan.needs_supershyft):
        progress.emit(ProcessingStage.reading_document, plan=plan)
        return
    if plan.needs_general and not plan.needs_personal_data:
        progress.emit(ProcessingStage.checking_medical_evidence, plan=plan)
        return
    if plan.history:
        progress.emit(ProcessingStage.fetching_history, plan=plan)
        return
    if plan.needs_blood:
        progress.emit(ProcessingStage.fetching_blood_data, plan=plan)
    elif plan.needs_bio_ai:
        progress.emit(ProcessingStage.fetching_bioai_data, plan=plan)
    elif plan.needs_questionnaire:
        progress.emit(ProcessingStage.fetching_questionnaire, plan=plan)
    elif plan.general_personalization:
        progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
    elif plan.needs_personal_data:
        progress.emit(ProcessingStage.fetching_personal_data, plan=plan)
