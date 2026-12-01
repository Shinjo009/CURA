"""Numeric uploaded-report versus SuperShyft comparison.

Deterministic. The visible answer is the comparator, not an extra model call.
Native chat and the inactive graph both call run_cross_source. Callers persist.
"""
from __future__ import annotations

from types import SimpleNamespace

def _finish(**kwargs):
    return SimpleNamespace(**kwargs)

def run_cross_source(
    db,
    builder,
    safety,
    progress,
    principal,
    payload,
    plan,
    request_id,
    doc_svc,
    completed_docs,
    response_lang,
    conv=None,
    meta_builder=None,
    budget=None,
):
    if meta_builder is not None:
        global_meta = meta_builder
    else:
        def globalglobal_meta(**extra):
            return SimpleNamespace(**extra)

    from datetime import date
    import logging
    import re
    from app.contracts.chat import ChatResponse, EvidenceItem
    from app.contracts.common import IntentType, KnowledgeScope, MarkerFlag
    from app.contracts.blood import BloodMarker
    from app.contracts.health_context import CrossSourceFinding, CrossSourceValue
    from app.core.config import settings
    from app.core.copy import document_extraction_unavailable, document_unread, personal_data_unavailable
    from app.core.errors import ProviderUnavailableError
    from app.documents.lookup import lookup_facts
    from app.documents.metadata import load_meta
    from app.documents.retrieval import DocumentRetriever
    from app.documents.uploaded_context import context_from_row
    from app.documents.value_extraction import extract_keys_present, extract_marker_from_text
    from app.llm.structured import looks_like_structured_json, public_answer_text
    from app.pipeline.cross_source import (
        CrossSourceComparator, compare_uploaded_with_blood, extracted_to_source,
        marker_to_source, render_comparison, render_multi_comparison, uploaded_fact_to_source,
    )
    from app.pipeline.document_context import resolve_attached_documents
    from app.pipeline.intent import NAMES
    from app.pipeline.specialised_turns import early_reply
    from app.contracts.processing import ProcessingStage
    from integrations.supershyft.db import DB_PROVIDER_NOT_CALLED
    logger = logging.getLogger("cura.pipeline")
    attached = resolve_attached_documents(
        explicit_ids=payload.document_ids,
        context_ref=payload.context_ref,
        last_document_id=getattr(conv, "last_document_id", None),
        completed_docs=completed_docs,
    )
    resolved = list(attached.document_ids)
    if attached.status == "ambiguous":
        latest_id = None
        if re.search(r"latest uploaded", payload.message, re.I):
            from app.pipeline.document_context import latest_uploaded_by_test_date

            latest_id = latest_uploaded_by_test_date(db, principal.subject_id, completed_docs)
        if latest_id:
            resolved = [latest_id]
        else:
            from app.pipeline.specialised_turns import early_reply

            answer = early_reply(kind="cross_source_choice", plan=plan)
            return _finish(
                                    answer=answer,
                evidence=[],
                follow_ups=[],
                meta=global_meta(status="cross_source_ambiguous", llm_mode="none"),
            )
    if attached.status == "missing" or not resolved:
        answer = "I don't have an uploaded report to compare with SuperShyft."
        return _finish(
                            answer=answer,
            evidence=[],
            follow_ups=[],
            meta=global_meta(status="cross_source_missing_document", llm_mode="none", sources_used=["supershyft"]),
        )
    docs = doc_svc.assert_owned(principal.subject_id, resolved)
    progress.emit(ProcessingStage.comparing_results, plan=plan)
    from app.documents.metadata import load_meta
    from app.documents.lookup import lookup_facts
    from app.documents.uploaded_context import context_from_row

    pending = [
        d
        for d in docs
        if d.extraction_status in {"not_started", "processing"}
        and not loadglobal_meta(d).get("structured_facts_ready")
    ]
    if pending:
        answer = document_unread()
        return _finish(
                            answer=answer,
            evidence=[],
            follow_ups=[],
            meta=global_meta(status="document_processing", llm_mode="none", sources_used=["user_uploaded"]),
        )
    if any(d.extraction_status == "failed" for d in docs):
        answer = document_extraction_unavailable()
        return _finish(
                            answer=answer,
            evidence=[],
            follow_ups=[],
            meta=global_meta(
                status="document_failed",
                llm_mode="none",
                sources_used=["user_uploaded"],
                retrieval_status="extraction_failed",
                documents_queried=True,
            ),
        )

    topic = plan.topic
    query = payload.message if not topic else f"{plan.topic_name or topic} {payload.message}"
    contexts = [context_from_row(d) for d in docs]
    from app.pipeline.lab_parameters import retrieval_keys

    fact_keys = retrieval_keys(topic) or ([topic] if topic else None)
    structured_facts = lookup_facts(contexts, keys=fact_keys)
    uploaded_keys = {
        (item.canonical_code or "").lower()
        for item in structured_facts
        if item.canonical_code
    }
    hits = []
    ext = None
    ext_hit = None
    if not structured_facts:
        hits = DocumentRetriever(db).retrieve(
            principal.subject_id, query, document_ids=resolved, limit=5
        )
        for h in hits:
            uploaded_keys |= extract_keys_present(h.text)
            if topic:
                found = extract_marker_from_text(h.text, topic, page=h.page_start)
                if found and (ext is None or found.confidence == "high"):
                    ext = found
                    ext_hit = h
        if ext is None:
            ext_hit = hits[0] if hits else None

    from app.contracts.common import IntentType

    try:
        ss_plan = plan.model_copy(
            update={
                "needs_blood": True,
                "needs_bio_ai": False,
                "needs_lifestyle": False,
                "needs_supershyft": True,
                "needs_user_uploaded": False,
                "needs_cross_source": False,
                "history": False,
                "intent": IntentType.latest_result,
                "knowledge_scope": KnowledgeScope.personal,
            }
        )
        if not topic and uploaded_keys and not ss_plan.requested_metrics:
            # "Compare my report with SuperShyft": fetch the markers the uploaded report has,
            # otherwise the SuperShyft side is empty and every marker reads as "not found".
            ss_plan = ss_plan.model_copy(update={"requested_metrics": sorted(uploaded_keys)})
        context = builder.build(
            principal, ss_plan, db=db, document_ids=payload.document_ids
        )
    except ProviderUnavailableError:
        answer = personal_data_unavailable()
        return _finish(
                            answer=answer,
            evidence=[],
            follow_ups=[],
            meta=global_meta(
                status="provider_unavailable",
                llm_mode="none",
                sources_used=["supershyft"],
                retrieval_status="provider_unavailable",
                retrieval_used=True,
                ihr_queried=True,
            ),
        )
    context.uploaded_documents = contexts

    ss_marker = next((m for m in context.markers if topic and m.key == topic), None)
    ss_date = None
    for e in context.evidence:
        if e.source == "user_uploaded" or e.report_type == "uploaded_document":
            continue
        if e.marker and e.report_date:
            ss_date = e.report_date
        if topic and e.marker and topic.replace("_", " ") in (e.marker or "").lower().replace("_", " "):
            ss_date = e.report_date
            break
    from app.contracts.blood import BloodMarker
    from app.contracts.common import MarkerFlag

    if ss_marker is None:
        ss_sv = marker_to_source(
            BloodMarker(id="missing", key=topic or "unknown", name=NAMES.get(topic or "", topic or "marker"), value=None, flag=MarkerFlag.missing),
            ss_date,
        )
    else:
        ss_sv = marker_to_source(ss_marker, ss_date)

    filename = docs[0].original_filename if docs else "uploaded.pdf"
    doc_id = resolved[0]
    result = None
    answer = ""
    if structured_facts:
        from app.pipeline.lab_parameters import retrieval_keys

        evidence_dates = {
            (e.marker or "").lower(): e.report_date
            for e in context.evidence
            if e.source == "ihr" and e.marker and e.report_date
        }
        panel_dates = [e.report_date for e in context.evidence if e.source == "ihr" and e.report_date]
        panel_date = max(panel_dates) if panel_dates else ss_date
        stamped = []
        for marker in context.markers:
            when = evidence_dates.get((marker.name or "").lower()) or marker.measured_at or panel_date
            stamped.append(marker.model_copy(update={"measured_at": when}) if when else marker)
        context.markers = stamped
        compare_keys = retrieval_keys(topic) or ([topic] if topic else None)
        structured_results = compare_uploaded_with_blood(
            lookup_facts(contexts),
            context.markers,
            ss_date,
            keys=compare_keys,
        )
        if not topic and structured_results:
            result = structured_results[0]
            up_sv = result.source_a
            filename = next(
                (d.original_filename for d in docs if d.id == up_sv.document_id),
                filename,
            )
            doc_id = up_sv.document_id or doc_id
            lower = payload.message.lower()
            why = "why" in lower and "different" in lower
            answer = (
                render_comparison(result, why=why, newer="newer" in lower)
                if len(structured_results) == 1
                else render_multi_comparison(structured_results, why=why, newer="newer" in lower)
            )
        elif structured_results:
            result = structured_results[0]
            up_sv = result.source_a
            filename = next(
                (d.original_filename for d in docs if d.id == up_sv.document_id),
                filename,
            )
            doc_id = up_sv.document_id or doc_id
        else:
            fact = structured_facts[0]
            up_sv = uploaded_fact_to_source(fact)
            filename = next(
                (d.original_filename for d in docs if d.id == fact.source_document_id),
                filename,
            )
            doc_id = fact.source_document_id
            result = CrossSourceComparator().compare(
                topic or fact.canonical_code or "marker",
                fact.display_name or NAMES.get(topic or "", topic or "marker"),
                up_sv,
                ss_sv,
            )
    else:
        from app.documents.value_extraction import ExtractedValue

        if ext is None:
            ext = ExtractedValue(
                parameter=topic or "unknown",
                name=NAMES.get(topic or "", topic or "marker"),
                value=None,
                unit=None,
                source_text=(ext_hit.text[:200] if ext_hit else ""),
                page=ext_hit.page_start if ext_hit else None,
                date=None,
                date_kind=None,
                confidence="low",
            )
            filename = ext_hit.filename if ext_hit else filename
            doc_id = ext_hit.document_id if ext_hit else doc_id
        else:
            filename = ext_hit.filename if ext_hit else filename
            doc_id = ext_hit.document_id if ext_hit else doc_id
        up_sv = extracted_to_source(ext, doc_id, filename)
        result = CrossSourceComparator().compare(topic or "marker", NAMES.get(topic or "", topic or "marker"), up_sv, ss_sv)

    context.cross_source = CrossSourceFinding(
        parameter=result.parameter,
        name=result.name,
        values=[
            CrossSourceValue(
                source=result.source_a.source,
                value=result.source_a.value,
                unit=result.source_a.unit,
                measured_at=result.source_a.date,
                document_id=result.source_a.document_id,
                page=result.source_a.page,
                confidence=result.source_a.confidence,
            ),
            CrossSourceValue(
                source=result.source_b.source,
                value=result.source_b.value,
                unit=result.source_b.unit,
                measured_at=result.source_b.date,
                report_id=context.evidence[0].report_id if context.evidence else None,
                confidence=result.source_b.confidence,
            ),
        ],
        difference=result.difference,
        direction=result.direction,
        notes=result.notes,
    )
    lower = payload.message.lower()
    if not answer:
        answer = render_comparison(
            result,
            why="why" in lower and "different" in lower,
            newer="newer" in lower,
        )
    llm_mode = "none"
    answer_client = None
    model_fallback_used = False
    cross_llm_called = False
    cross_fallback_reason = None
    # The user-visible text is the comparator. A model call here was discarded.
    if result.difference is None:
        answer += "\n\nThe measurements cannot be reliably compared until the missing unit or matching units are verified."
    else:
        answer += "\n\nThis numeric difference is not a clinical judgment about kidney function."
    if looks_like_structured_json(answer):
        answer = public_answer_text(answer)
    answer, flags = safety.review(answer, payload.message)
    if flags:
        logger.info("safety_flags request_id=%s flags=%s", request_id, flags)

    evidence = []
    if ext_hit:
        evidence.append(
            EvidenceItem(
                evidence_id=ext_hit.chunk_id,
                report_id=doc_id,
                report_type="user_uploaded",
                report_date=ext.date or date.today(),
                source="user_uploaded",
                document_id=doc_id,
                chunk_id=ext_hit.chunk_id,
                filename=filename,
                page_start=ext_hit.page_start,
                page_end=ext_hit.page_end,
                excerpt=ext.source_text,
                marker=NAMES.get(topic or "", topic),
                value=up_sv.value,
                unit=up_sv.unit,
            )
        )
    elif up_sv.document_id:
        evidence.append(
            EvidenceItem(
                evidence_id=f"ev-{doc_id[:8]}",
                report_id=doc_id,
                report_type="user_uploaded",
                report_date=up_sv.date or date.today(),
                source="user_uploaded",
                document_id=doc_id,
                filename=filename,
                page_start=up_sv.page,
                excerpt=(up_sv.excerpt or "")[:240],
                marker=result.name,
                value=up_sv.value,
                unit=up_sv.unit,
            )
        )
    for e in context.evidence:
        if e.source == "user_uploaded" or e.report_type == "uploaded_document":
            continue
        dump = e.model_dump()
        dump["source"] = "supershyft"
        label = (NAMES.get(topic or "", topic or "") or "").lower()
        if not e.marker:
            continue
        if topic and label not in (e.marker or "").lower():
            continue
        dump["marker"] = NAMES.get(topic or "", topic)
        evidence.append(EvidenceItem.model_validate(dump))

    suggestions = []
    return _finish(
        answer=answer,
        evidence=evidence,
        follow_ups=suggestions,
        source_mode="cross",
        document_id=resolved[0],
        topic=plan.topic,
        topic_name=plan.topic_name,
        meta=global_meta(
            status="cross_source_comparison",
            llm_mode=llm_mode,
            sources_used=["supershyft", "user_uploaded"],
            safety_flags=flags,
            document_retrieval_called=True,
            supershyft_called=True,
            llm_called=cross_llm_called,
            fallback_reason=cross_fallback_reason,
            model=answer_client.model if answer_client and cross_llm_called else None,
            provider=settings.resolved_llm_provider() if cross_llm_called else None,
            model_fallback_used=model_fallback_used if cross_llm_called else None,
            answer_model=answer_client.model if answer_client and cross_llm_called else None,
            retrieval_used=True,
            retrieval_sources=["supershyft", "user_uploaded"],
            ihr_queried=True,
            documents_queried=True,
        ),
    )

