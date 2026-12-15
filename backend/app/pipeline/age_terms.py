"""Names for the age estimate SuperShyft stores on a Bio-AI report.

SuperShyft sometimes labels metabolic age as Bio Age. That label is not biological
age, Health Rank, or a measured blood result. The comparison formula and population
are not in the CURA contract.
"""

from __future__ import annotations

import re

_METABOLIC_OR_BIO_LABEL = re.compile(r"\b(?:metabolic age|bio age)\b", re.I)
_BIOLOGICAL = re.compile(r"\bbiological age\b", re.I)
_HEALTH_RANK = re.compile(r"\bhealth rank\b", re.I)


def asks_metabolic_age(text: str | None) -> bool:
    return bool(_METABOLIC_OR_BIO_LABEL.search(text or ""))


def age_prompt_note(message: str | None) -> str:
    text = message or ""
    if _BIOLOGICAL.search(text):
        return (
            "Biological age is not a stored measurement. Do not treat metabolic age as biological age. "
            "If a metabolic age estimate is in the context, you may mention it only as a separate estimate. "
            "SuperShyft may label that estimate Bio Age. The formula and comparison population are not in the record, so do not invent them.\n"
        )
    if _HEALTH_RANK.search(text):
        return (
            "Health Rank is not a field on the health record. Do not invent a rank, scale, or comparison population. "
            "A Bio-AI percentile is not Health Rank.\n"
        )
    if not asks_metabolic_age(text):
        return ""
    note = (
        "Metabolic age is an estimate stored on the Bio-AI report, not a disease score, not biological age, "
        "and not a measured lab result. Use the ages in context when both are present. "
        "Do not claim a blood result or habit caused the estimate. "
        "The formula and comparison population are not documented in the record, so say that if asked how it is calculated.\n"
    )
    if re.search(r"\bbio age\b", text, re.I):
        note += "The person said Bio Age. That is SuperShyft's label for this metabolic age estimate.\n"
    return note
