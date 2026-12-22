"""Second check of CURA's answers by MedGemma 2: do the numbers match the member's stored results?

Mode "shadow" runs after the answer is sent, in the background, and changes nothing a member sees.
It logs only how many mismatches were found, never the values or the answer, so the logs hold no health
data. Used to measure how often answers misstate a result before anything is ever blocked.
"""

from __future__ import annotations

import logging
import re
import threading

from app.core.config import settings

logger = logging.getLogger("cura.medgemma")

_DIGIT = re.compile(r"\d")

_PROMPT = (
    "You check an answer written for a health app member against their stored lab results. "
    "List every place where the answer states a value, a result, a date or whether a result is high, low "
    "or in range for this member, and it does not match the stored results. General facts that are not about "
    "this member's own results are not mismatches. Reply with JSON only: "
    '{"mismatches": [{"quote": "<short quote from the answer>", "reason": "<short>"}]}. '
    'Reply {"mismatches": []} when everything matches.'
)


def enabled() -> bool:
    from app.llm import medgemma

    return (settings.medgemma_answer_check or "off").strip().lower() == "shadow" and medgemma.configured()


def _stored_lines(markers) -> str:
    lines = []
    for marker in markers or []:
        if marker.value is None:
            continue
        flag = getattr(getattr(marker, "flag", None), "value", None) or ""
        when = getattr(marker, "measured_at", None)
        lines.append(
            f"- {marker.name or marker.key}: {marker.value:g} {marker.unit or ''}"
            + (f", {flag}" if flag else "")
            + (f", {when}" if when else "")
        )
    return "\n".join(lines[:80])


def mismatches(answer: str, markers, client=None) -> int | None:
    """How many mismatches MedGemma finds, or None when it could not check."""
    from app.llm import medgemma

    stored = _stored_lines(markers)
    if not stored or not _DIGIT.search(answer or ""):
        return 0
    try:
        verdict = medgemma.chat_json(
            [
                {"role": "system", "content": _PROMPT},
                {"role": "user", "content": f"Stored results:\n{stored}\n\nAnswer:\n{answer[:6000]}"},
            ],
            max_tokens=600,
            client=client,
        )
    except medgemma.MedGemmaUnavailable:
        return None
    found = verdict.get("mismatches")
    return len(found) if isinstance(found, list) else None


def check_in_background(answer: str, markers, intent: str | None) -> None:
    if not enabled() or not markers:
        return

    def run() -> None:
        count = mismatches(answer, markers)
        if count is None:
            logger.info("medgemma_answer_check status=unavailable intent=%s", intent)
        else:
            logger.info("medgemma_answer_check status=%s mismatches=%s intent=%s", "mismatch" if count else "ok", count, intent)

    threading.Thread(target=run, name="medgemma-answer-check", daemon=True).start()
