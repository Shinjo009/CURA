"""SuperShyft age terms.

Chronological age is the person's age from their date of birth.
Bio-Age and Metabolic Age are the same metric: the metabolic_age field on the
Bio-AI report. CURA does not know the formula or the weight of each input.
"""

from __future__ import annotations

import re

_AGE_METRIC = re.compile(r"\b(?:metabolic age|bio[-\s]?age|biological age)\b", re.I)
_HEALTH_RANK = re.compile(r"\bhealth rank\b", re.I)

AGE_EXPLANATION = (
    "In SuperShyft, Bio-Age and Metabolic Age are the same metric: the metabolic_age field on the member's Bio-AI report. "
    "Chronological age is the person's age calculated from their date of birth. "
    "When both numbers are in the context, state the current Bio-Age, the chronological age, and the difference. "
    "A higher Bio-Age means this assessment sits above chronological age. A lower Bio-Age means it sits below. "
    "An equal pair means they match. "
    "Do not say that Bio-Age is a different measurement from Metabolic Age. "
    "Do not describe the calculation, the comparison population, or how much any input contributed unless that contribution is written on this member's report. "
    "Do not turn general lifestyle topics into this person's factor contributions.\n"
)


def asks_metabolic_age(text: str | None) -> bool:
    return bool(_AGE_METRIC.search(text or ""))


def age_prompt_note(message: str | None) -> str:
    text = message or ""
    if asks_metabolic_age(text):
        return AGE_EXPLANATION
    if _HEALTH_RANK.search(text):
        return (
            "Health Rank is not a field on the health record. Do not invent a rank, scale, or comparison population. "
            "A Bio-AI percentile is not Health Rank.\n"
        )
    return ""
