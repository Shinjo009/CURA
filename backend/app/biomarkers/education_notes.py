"""Turns a Medical Knowledge Library V2.3 row into the education note a screen shows.

The only source is backend/app/medical_content/library, read through medical_registry. A missing
entry stays empty. Nothing here asks a model to rewrite the text.
"""

from __future__ import annotations

import re

from app.contracts.unified_health import EducationNote

# A line that points at a sentence the reader has not seen cannot open an explanation.
_FRAGMENT = re.compile(r"^(this|that|it|these|those)\b", re.I)



def _join(lines: list | None) -> str:
    return " ".join(str(line).strip() for line in lines or [] if str(line).strip())


def _factor_labels(row: dict) -> list[str]:
    chosen = _lines(row.get("influencing_factors"))
    if not chosen:
        chosen = _lines(row.get("relevant_lifestyle_factors") or row.get("possible_influencing_factors"))
    return [line for line in chosen if len(line) <= 48][:6]


def _lines(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [str(line).strip() for line in value or [] if str(line).strip() and not _FRAGMENT.match(str(line).strip())]


def _distinct(lines: list[str], seen: set[str]) -> str:
    """Join lines, leaving out any sentence another section of the same screen already shows."""
    kept = []
    for line in lines:
        key = " ".join(line.lower().split()).rstrip(".")
        if key and key not in seen:
            seen.add(key)
            kept.append(line)
    return " ".join(kept)


def _note(row: dict, canonical_id: str | None) -> EducationNote:
    explanations = row.get("result_explanations") or {}
    seen: set[str] = set()
    # Short introduction first, then the biology, then why it matters. Each field of the V2.3 entry is
    # used for its own purpose and a sentence is never shown twice.
    points = [str(line).strip() for line in (row.get("definition_points") or []) if str(line).strip()][:3]
    for line in points:
        seen.add(" ".join(line.lower().split()).rstrip("."))
    short = " ".join(points) if points else _distinct(_lines(row.get("short_description")), seen)
    body = _distinct(_lines(row.get("what_happens_inside_my_body")), seen)
    # Sentences used for the result explanations are not repeated under "why this test matters".
    for side in ("high", "above_range", "low", "below_range", "normal", "within_range"):
        _distinct(_lines(explanations.get(side)), seen)
    why = _distinct(_lines(row.get("why_this_test_matters") or row.get("why_it_matters")), seen)
    return EducationNote(
        name=row.get("display_name") or row.get("clinical_name") or canonical_id or "",
        what_it_is=short or body,
        definition_points=points,
        body=body if short else "",
        why_it_matters=why,
        if_high=_join(explanations.get("high") or explanations.get("above_range")),
        if_low=_join(explanations.get("low") or explanations.get("below_range")),
        next_step=_join(explanations.get("normal") or explanations.get("within_range")),
        common_factors=_join(row.get("possible_influencing_factors")),
        limitations=_join(row.get("clinical_limitations")),
        factors=_factor_labels(row),
        actions=_lines(row.get("everyday_support"))[:4],
        questions=[str(q).strip() for group in (row.get("suggested_questions") or {}).values() if isinstance(group, list) for q in group][:4]
        if isinstance(row.get("suggested_questions"), dict)
        else _lines(row.get("suggested_questions"))[:4],
        related_markers=[str(item) for item in row.get("related_biomarkers") or []][:8],
        content_version=str(row.get("content_version") or ""),
        review_status=str(row.get("review_status") or ""),
        content_source="medical_knowledge_v2.3",
    )


def note_for(canonical_id: str | None, *names: str | None) -> EducationNote | None:
    from app.biomarkers.medical_registry import allergy_content, entry_for

    library = entry_for(canonical_id)
    if library is None:
        for name in (canonical_id, *names):
            library = entry_for(name)
            if library:
                break
    if library is None and canonical_id:
        row = allergy_content().get(canonical_id)
        from app.biomarkers.medical_registry import eligible

        library = row if eligible(row) else None
    if not library:
        return None
    return _note(library, canonical_id)


def risk_note(code: str | None, status: object | None = None, metabolic_direction: str | None = None) -> EducationNote | None:
    """Expanded card for one Bio-AI assessment. Text is copied from the library."""
    from app.contracts.unified_health import BioAiExpanded
    from app.biomarkers.medical_registry import (
        bio_ai_content,
        content_risk_band,
        eligible,
        metabolic_age_comparison_key,
    )

    row = bio_ai_content().get((code or "").strip())
    if not eligible(row):
        return None
    short = str(row.get("short_description") or "").strip()
    metabolic = row.get("risk_id") == "metabolic_age"
    band_text = ""
    band_limit = ""
    heading = "What does my metabolic age mean?" if metabolic else "What does my risk mean?"
    if metabolic:
        key = metabolic_age_comparison_key(metabolic_direction)
        band_text = str((row.get("age_comparison_interpretation") or {}).get(key or "") or "").strip()
    elif status:
        band = content_risk_band(status)
        band_text = str((row.get("risk_band_interpretation") or {}).get(band or "") or "").strip()
        if not band_text:
            band_limit = f"The report says {status}. That label is not one of the explained risk bands, so no band-specific wording is shown."
    else:
        band_limit = "No risk band was reported, so no band-specific wording is shown."
    meaning = _lines(row.get("risk_meaning"))
    limits = _lines(row.get("clinical_limitations"))
    expanded = BioAiExpanded(
        definition_question=f"What is {row.get('display_name') or code}?",
        short_description=short,
        risk_heading=heading,
        risk_band_text=band_text,
        risk_band_limitation="" if metabolic else band_limit,
        risk_meaning=meaning,
        influencing_factors=_lines(row.get("influencing_factors")),
        influencing_factors_note=str(row.get("influencing_factors_note") or "").strip(),
        diagnosis_question=str(row.get("diagnosis_question") or "").strip(),
        clinical_limitations=limits,
        shared_note="" if metabolic else str(row.get("shared_bio_ai_info") or "").strip(),
    )
    return EducationNote(
        name=row.get("display_name") or code or "",
        what_it_is=short,
        bio_ai_expanded=expanded,
        limitations=" ".join(limits),
        factors=expanded.influencing_factors,
        questions=_lines(row.get("suggested_questions"))[:4],
        content_version=str(row.get("content_version") or "2.3"),
        review_status=str(row.get("review_status") or ""),
        content_source="medical_knowledge_v2.3",
    )


def risk_explanation(code: str | None, status: object | None = None) -> str:
    from app.biomarkers.medical_registry import bio_ai_content, content_risk_band, eligible

    row = bio_ai_content().get(code or "")
    if not eligible(row):
        return ""
    parts: list[str] = []
    question = str(row.get("definition_question") or "").strip()
    short = str(row.get("short_description") or "").strip()
    if question:
        parts.append(question if question.endswith("?") else question)
    if short:
        parts.append(short)
    if row.get("risk_id") != "metabolic_age" and status:
        band = content_risk_band(status)
        text = ((row.get("risk_band_interpretation") or {}).get(band) if band else None)
        if text:
            parts.append(str(text).strip())
        else:
            parts.append(f"The report says {status}. That label is not one of the explained risk bands.")
    meaning = row.get("risk_meaning")
    if isinstance(meaning, list):
        parts.extend(str(item).strip() for item in meaning if str(item).strip())
    elif meaning:
        parts.append(str(meaning).strip())
    return " ".join(parts)
