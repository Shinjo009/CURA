"""Answers "I am pregnant, is my hemoglobin safe?" from the stored result. No model call.

A lab prints ranges for adults who are not pregnant, so neither Cura nor a model can call the number safe.
The reply gives the stored value, says why the printed range may not apply, and sends the person to their doctor.
"""

from __future__ import annotations

import re

from app.contracts.common import MarkerFlag

_PREGNANT = re.compile(r"\b(?:i am|i'm|im|i m|while|being|am)\b.{0,30}\bpregnan\w*|\bpregnan\w*\b.{0,60}\bmy\b|\bmy\b.{0,60}\b(?:in|during|for) (?:my )?pregnan\w*", re.I)
_ABOUT_RESULT = re.compile(r"\b(?:safe|normal|ok|okay|fine|good|low|high|bad|worr\w*|enough|risky?|right)\b", re.I)
_OTHER_ASK = re.compile(r"\b(?:eat|food|foods|diet|drink|exercise|take|taking|tablet\w*|medicine\w*|supplement\w*|dose|injection\w*|travel|not pregnant)\b", re.I)


def pregnancy_result_keys(message: str | None) -> list[str]:
    """The named tests when a pregnant member asks whether their own result is all right. Otherwise empty."""
    from app.pipeline.lab_parameters import match_lab_keys
    from app.pipeline.safety import SYMPTOM_HINT

    text = message or ""
    if not (_PREGNANT.search(text) and _ABOUT_RESULT.search(text)) or not re.search(r"\bmy\b", text, re.I):
        return []
    if _OTHER_ASK.search(text) or SYMPTOM_HINT.search(text):
        return []
    return list(match_lab_keys(text))[:2]


def _line(marker) -> str:
    unit = marker.unit or ""
    unit = unit if unit.startswith("%") else f" {unit}" if unit else ""
    when = marker.measured_at
    on = f", from {when.day} {when:%b %Y}" if when else ""
    where = {
        MarkerFlag.low: " The lab marks it as low.",
        MarkerFlag.high: " The lab marks it as high.",
        MarkerFlag.normal: " It is inside the lab's usual range.",
    }.get(marker.flag, "")
    return f"- **{marker.name or marker.key}:** {marker.value:g}{unit}{on}.{where}"


def pregnancy_result(markers, missing_names: list[str]) -> str:
    found = [marker for marker in markers if marker.value is not None]
    lines = [_line(marker) for marker in found]
    lines += [f"- **{name}:** I don't see this test in your reports." for name in missing_names]
    if found:
        opening = "I can show you your result, but only your doctor can say if it is safe in pregnancy."
        lines.append(
            "- **Why I can't say it is safe:** the range on a lab report is usually for adults who are not pregnant. "
            "Pregnancy changes many blood results, and what is normal can change from month to month."
        )
        out = any(marker.flag in {MarkerFlag.low, MarkerFlag.high} for marker in found)
        lines.append(
            "- **What to do:** show this result to your pregnancy doctor"
            + (" in the next few days. Don't wait for your next visit." if out else " at your next visit, or call them if you are worried.")
            + " If the test was done before you became pregnant, ask if you need a new one."
        )
    else:
        opening = "I can't tell you if it is safe, because I don't have that result."
        lines.append("- **What to do:** ask your pregnancy doctor about this test. They know which range fits your month of pregnancy.")
    lines.append(
        "- **Get medical help straight away** if you have bleeding, strong stomach pain, fainting, trouble breathing, "
        "a very bad headache, or your baby is moving less than usual."
    )
    return opening + "\n\n" + "\n".join(lines)
