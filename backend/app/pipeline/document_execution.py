"""Uploaded-document answers shared by native chat and the inactive graph.

Ownership checks, extraction status, structured document answers, passage retrieval,
and the optional explanation model all stay here. Callers persist the result.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.contracts.chat import EvidenceItem
from app.core.copy import document_extraction_unavailable, document_no_match, document_ocr_unavailable, document_unread
from app.documents.lab_answer import evidence_from_value, extract_lab_hits, render_lab_answer
from app.documents.metadata import load_meta
from app.documents.retrieval import DocumentRetriever
from app.pipeline.reasoning import explanation_requested
from integrations.supershyft.db import DB_PROVIDER_NOT_CALLED


@dataclass
class DocumentTurn:
    answer: str
    status: str
    evidence: list = field(default_factory=list)
    follow_ups: list = field(default_factory=list)
    llm_mode: str = "none"
    llm_called: bool = False
    model: str | None = None
    provider: str | None = None
    fallback_reason: str | None = None
    document_id: str | None = None
    source_mode: str | None = None
    document_retrieval_called: bool = False
    db_status: str | None = None
    supershyft_called: bool = False


def explain_uploaded_documents(db, *, subject_id: str, plan, message: str, document_ids: list[str], response_lang, progress=None) -> DocumentTurn:
    from app.documents.service import DocumentService
    from app.contracts.processing import ProcessingStage

    resolved = list(document_ids or [])
    if not resolved:
        return DocumentTurn(answer="I don't have an uploaded report to use for this question.", status="document_missing")
    docs = DocumentService(db).assert_owned(subject_id, resolved)
    if progress is not None:
        progress.emit(ProcessingStage.reading_document, plan=plan)
    pending = [
        d
        for d in docs
        if d.extraction_status in {"not_started", "processing"} and not load_meta(d).get("structured_facts_ready")
    ]
    failed = [d for d in docs if d.extraction_status == "failed"]
    if pending:
        return DocumentTurn(
            answer=document_unread(response_lang),
            status="document_processing",
            evidence=_file_evidence(docs),
            document_id=resolved[0],
        )
    if failed:
        err = failed[0].extraction_error or ""
        from app.core.copy import DOCUMENT_OCR
        from app.documents.report_gate import NOT_A_REPORT

        if err == NOT_A_REPORT:
            answer, status = NOT_A_REPORT, "document_not_a_report"
        elif err == DOCUMENT_OCR or "OCR" in err:  # "OCR" matches rows stored before the wording changed
            answer, status = document_ocr_unavailable(response_lang), "document_ocr_unavailable"
        else:
            answer, status = document_extraction_unavailable(response_lang), "document_failed"
        return DocumentTurn(answer=answer, status=status, evidence=_file_evidence(docs), document_id=resolved[0])

    from app.documents.query_policy import wants_document_narrative
    from app.pipeline.document_answer import DocumentAnswer, _maybe_explain, answer_uploaded_document

    if progress is not None and wants_document_narrative(message, plan):
        progress.emit(ProcessingStage.retrieving_document_section, plan=plan)
    doc_answer = answer_uploaded_document(db, user_id=subject_id, plan=plan, message=message, document_ids=resolved)
    structured_miss = doc_answer is not None and (
        doc_answer.status == "document_no_match"
        or (doc_answer.answer or "").startswith("I couldn't find")
    )
    if doc_answer is not None and not structured_miss:
        return DocumentTurn(
            answer=doc_answer.answer,
            status=doc_answer.status,
            evidence=list(doc_answer.evidence or []),
            follow_ups=list(doc_answer.follow_ups or []),
            llm_mode=doc_answer.llm_mode,
            llm_called=doc_answer.llm_called,
            model=doc_answer.model if doc_answer.llm_called else None,
            provider=doc_answer.provider if doc_answer.llm_called else None,
            fallback_reason=doc_answer.fallback_reason,
            document_id=resolved[0],
            source_mode="user_uploaded",
            document_retrieval_called=True,
            supershyft_called=False,
            db_status=DB_PROVIDER_NOT_CALLED,
        )

    hits = DocumentRetriever(db).retrieve(subject_id, message, document_ids=resolved)
    generic = {"uploaded", "upload", "report", "about", "what", "does", "this", "your", "with", "from", "document", "blood", "says", "serum", "that", "have", "please"}
    terms = {token for token in re.findall(r"[a-z0-9]{4,}", (message or "").lower()) if token not in generic}
    if terms:
        hits = [hit for hit in hits if any(term in (hit.text or "").lower() for term in terms)]
    if not hits:
        if doc_answer is not None:
            return DocumentTurn(
                answer=doc_answer.answer,
                status=doc_answer.status,
                evidence=list(doc_answer.evidence or []),
                follow_ups=list(doc_answer.follow_ups or []),
                llm_mode=doc_answer.llm_mode,
                llm_called=doc_answer.llm_called,
                model=doc_answer.model if doc_answer.llm_called else None,
                provider=doc_answer.provider if doc_answer.llm_called else None,
                fallback_reason=doc_answer.fallback_reason,
                document_id=resolved[0],
                source_mode="user_uploaded",
                document_retrieval_called=True,
                supershyft_called=False,
                db_status=DB_PROVIDER_NOT_CALLED,
            )
        return DocumentTurn(
            answer=document_no_match(response_lang),
            status="document_no_match",
            document_id=resolved[0],
            document_retrieval_called=True,
            db_status=DB_PROVIDER_NOT_CALLED,
            supershyft_called=False,
        )
    extracted = extract_lab_hits(hits, message)
    answer = render_lab_answer(extracted, message)
    if extracted and answer:
        primary = extracted[0]
        hit = next(
            (h for h in hits if (primary.page and h.page_start == primary.page) or primary.source_text in h.text),
            hits[0],
        )
        evidence = [evidence_from_value(hit, primary)]
    else:
        hit = hits[0]
        excerpt = hit.text[:400]
        answer = f"The uploaded report includes this passage: {excerpt}"
        if hit.page_start:
            answer += f" Source: Uploaded report · page {hit.page_start}."
        evidence = [
            EvidenceItem(
                evidence_id=hit.chunk_id,
                report_id=hit.document_id,
                report_type="user_uploaded",
                report_date=date.today(),
                source="user_uploaded",
                document_id=hit.document_id,
                chunk_id=hit.chunk_id,
                filename=hit.filename,
                page_start=hit.page_start,
                page_end=hit.page_end,
                excerpt=excerpt,
            )
        ]
    llm_called = False
    llm_mode = "none"
    model = provider = fallback = None
    if explanation_requested(plan, message):
        explained = _maybe_explain(DocumentAnswer(answer=answer, evidence=evidence), message, plan)
        answer = explained.answer
        llm_called = explained.llm_called
        llm_mode = explained.llm_mode
        model = explained.model
        provider = explained.provider
        fallback = explained.fallback_reason
    return DocumentTurn(
        answer=answer,
        status="document_retrieved",
        evidence=evidence,
        llm_mode=llm_mode,
        llm_called=llm_called,
        model=model,
        provider=provider,
        fallback_reason=fallback,
        document_id=resolved[0],
        source_mode="user_uploaded",
        document_retrieval_called=True,
        db_status=DB_PROVIDER_NOT_CALLED,
        supershyft_called=False,
    )


def _file_evidence(docs) -> list:
    return [
        EvidenceItem(
            evidence_id=d.id,
            report_id=d.id,
            report_type="user_uploaded",
            report_date=date.today(),
            source="user_uploaded",
            document_id=d.id,
            filename=d.original_filename,
        )
        for d in docs
    ]
