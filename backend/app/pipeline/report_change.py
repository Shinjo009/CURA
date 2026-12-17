"""Answers "what changed since my last report?" from the stored values. No model call.

A model asked this without named tests either listed unrelated scores or said the report was
unavailable. The numbers, dates and range flags are already on record, so they are written directly.
"""

from __future__ import annotations

import re

from app.contracts.common import MarkerFlag

_CHANGE = re.compile(
    r"\b(?:what(?:'s| is| has|s)?|anything|has|have|is|did|how)\b.{0,40}\b(?:changed|change|different|new|moved)\b"
    r"|\bcompare\b.{0,20}\b(?:last|latest|previous|two|both|old)\b",
    re.I,
)
_REPORT = re.compile(r"\b(?:reports?|results?|blood tests?|last time|last test|previous test)\b", re.I)
_OTHER_SOURCE = re.compile(r"\b(?:bio-?\s*ai|risks?|scores?|metabolic age|bio-?\s*age|upload\w*|pdf|document|file)\b", re.I)
# "Compare it with my previous result" is about the test just discussed, not the whole report.
_POINTS_BACK = re.compile(r"\b(?:it|its|them|that|those|this(?! (?:report|result|blood|time)))\b", re.I)
_OUT = {MarkerFlag.low: "below", MarkerFlag.high: "above"}
_MAX_LINES = 8


def asks_whole_report_change(message: str | None) -> bool:
    """The question is about the report as a whole. One that names a test keeps its own path."""
    text = message or ""
    if not (_CHANGE.search(text) and _REPORT.search(text)) or _OTHER_SOURCE.search(text) or _POINTS_BACK.search(text):
        return False
    from app.pipeline.lab_parameters import match_lab_keys

    return not match_lab_keys(text)


def _day(value) -> str:
    return f"{value.day} {value:%b %Y}" if value else "an earlier date"


def _rows(reports) -> list[tuple]:
    """(group, -size of move, previous marker, latest marker, previous date) for the latest report."""
    from app.pipeline.personal_selection import latest_report, measurements_for_key

    latest = latest_report(reports)
    rows, seen = [], set()
    for marker in latest.markers if latest else []:
        if marker.value is None:
            continue
        hits = [hit for hit in measurements_for_key(reports, marker.key) if hit[1].value is not None]
        if len(hits) < 2 or hits[-1][0].report_id != latest.report_id:
            continue
        (old_report, old), (_, new) = hits[-2], hits[-1]
        if (old.unit or "") != (new.unit or "") or old.value == new.value:
            continue
        # Labs print some tests twice under two names with the same numbers.
        twin = (round(old.value, 3), round(new.value, 3), new.unit)
        if twin in seen:
            continue
        seen.add(twin)
        was_out, is_out = old.flag in _OUT, new.flag in _OUT
        group = 0 if is_out and not was_out else 1 if is_out else 2 if was_out else 3
        move = abs(new.value - old.value) / abs(old.value) if old.value else 1.0
        if group in {1, 3} and move < 0.05:
            continue
        rows.append((group, -move, old, new, old_report.report_date))
    return sorted(rows, key=lambda row: row[:2])


def _line(group: int, old, new) -> str:
    from app.biomarkers.education import education_for, first_sentence

    note = education_for(new.key, new.name)
    unit = new.unit or ""
    unit = unit if unit.startswith("%") else f" {unit}" if unit else ""
    state = {
        0: f"and is now {_OUT.get(new.flag, 'outside')} the range",
        1: f"and is still {_OUT.get(new.flag, 'outside')} the range",
        2: "and is back within the range",
        3: "and is not marked high or low",
    }[group]
    text = f"- **{new.name or new.key}** went from {old.value:g} to {new.value:g}{unit} {state}."
    if group < 2 and note is not None and note.what_it_is:
        text += f" {first_sentence(note.what_it_is)}"
    return text


def whole_report_change(reports) -> str:
    """Plain comparison of the latest blood report with the one before it."""
    from app.pipeline.personal_selection import latest_report

    latest = latest_report(reports)
    dates = {report.report_date for report in reports}
    if latest is None:
        return "I don't see a blood report for you yet, so there is nothing to compare."
    if len(dates) < 2:
        return (
            f"I have one blood report for you, from {_day(latest.report_date)}, so there is nothing to compare it with yet.\n\n"
            "- After your next blood test, ask me this again and I will show you what moved."
        )
    rows = _rows(reports)
    if not rows:
        return f"Nothing moved by much in your latest blood report, from {_day(latest.report_date)}, compared with your earlier one."
    important = [row for row in rows if row[0] < 2][:6]
    others = [row for row in rows if row[0] >= 2][: max(2, _MAX_LINES - len(important))]
    earlier = {row[4] for row in important + others}
    before = f"the one from {_day(next(iter(earlier)))}" if len(earlier) == 1 else "your earlier results"
    parts = [f"I compared your latest blood report, from {_day(latest.report_date)}, with {before}."]
    if important:
        parts += ["## Worth a closer look", "\n".join(_line(*row[:1], row[2], row[3]) for row in important)]
    if others:
        title = "## Back in range and other changes" if any(row[0] == 2 for row in others) else "## Other changes"
        parts += [title, "\n".join(_line(*row[:1], row[2], row[3]) for row in others)]
    if important:
        parts.append("A changed number does not show the cause. Please go through the results outside the range with a doctor.")
    else:
        parts.append("None of these changes moved a result outside its range.")
    return "\n\n".join(parts)
