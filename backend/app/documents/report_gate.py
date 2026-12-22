"""Only blood test reports and Bio-AI reports may be kept.

CURA reads uploads to answer questions about a member's health. Anything else (an invoice, a CV,
a page of instructions written to steer CURA) is rejected after reading and its file is deleted,
so it never reaches a chat.
"""

from __future__ import annotations

import re

from app.documents.extraction import ExtractedPage

_LAB_WORDS = re.compile(
    r"\b(reference\s+(?:range|interval)|ref\.?\s*(?:range|interval)|bio\.?\s*ref|biological\s+ref\w*|normal\s+range|"
    r"laborator\w*|patholog\w*|diagnostic\w*|collect(?:ed|ion)|sample|profile|panel|specimen|reported|investigation|test\s+name|units?|result)\b",
    re.I,
)
_BIO_AI = re.compile(r"\b(bio[\s\-]?ai|metsights)\b", re.I)
_RISK_WORDS = re.compile(r"\b(risk|score|metabolic\s+age|biological\s+age|health\s+age|percentile)\b", re.I)

NOT_A_REPORT = (
    "CURA can only read blood test reports and Bio-AI reports. This file doesn't look like one, so it was not kept."
)


def report_kind(pages: list[ExtractedPage], extracted) -> str | None:
    """"blood_report", "bio_ai_report", or None when the upload is neither."""
    text = "\n".join(page.text or "" for page in pages)
    results = [
        item
        for item in extracted.biomarkers
        if item.value is not None
        and (getattr(item, "measurement_kind", None) or "measured") == "measured"
        and (getattr(item, "resolution_status", None) or "verified") == "verified"
    ]
    # A lab result has a unit or a printed range. A test name with a bare number does not count.
    printed_as_results = [
        item
        for item in results
        if getattr(item, "unit", None)
        or getattr(item, "reference_low", None) is not None
        or getattr(item, "reference_high", None) is not None
    ]
    lab_words = {match.lower() for match in _LAB_WORDS.findall(text)}
    named = {item.normalized_name for item in results}
    if printed_as_results or len(named) >= 3 or (named and len(lab_words) >= 2):
        return "blood_report"
    if _BIO_AI.search(text) and len(_RISK_WORDS.findall(text)) >= 2:
        return "bio_ai_report"
    return None
