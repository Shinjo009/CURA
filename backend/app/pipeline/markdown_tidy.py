"""Deterministic Markdown cleanup for house style answers.

Fixes layout only: heading levels, blank lines, bullet markers, unit spacing and stray
bold. It never changes a number, a unit or the meaning of a sentence.
"""

import re

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
_UNIT_GAP = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)(?=(?:mg/dL|g/dL|mmol/L|mIU/L|uIU/mL|IU/L|U/L|ng/mL|pg/mL|ng/dL|ug/dL|mcg/dL|mEq/L|fL|pg|g/L|mg/L)\b)",
    re.I,
)
_PERCENT_GAP = re.compile(r"(\d)\s+%")
_UNIT_STICKY_SLASH = re.compile(r"(\d)\s*(mg|g|ng|pg|ug|mcg|mIU|uIU|IU|U|mmol|mEq)\s*/\s*(dL|mL|L)\b", re.I)


_KNOWN_LABELS = ("What to do first", "Then", "Looking good", "When to see a doctor", "What the numbers show", "What it means", "How to read the scores")
# Labels that are no longer shown: the sentence stays, the bold heading goes.
_DROPPED_LABELS = ("what the numbers show", "what it means", "how to read the scores", "looking good", "then")
_LABEL = re.compile(r"^- \*{0,2}(" + "|".join(_KNOWN_LABELS) + r")\*{0,2}\s*:\s*\*{0,2}\s*(?=\S)", re.I)
_ANY_LABEL = re.compile(r"^- \*\*([A-Za-z][A-Za-z ,&'-]{1,40}):\*\*\s*")
_KEPT_LABELS = {"what to do first", "when to see a doctor"}
_BOLD_LABEL_GLUED = re.compile(r"^(- \*\*[^*\n]{1,60}:\*\*)(?=\S)")


def _fix_labels(line: str) -> str:
    """The same bold label style on every bullet, with a space after it."""
    canon = {label.lower(): label for label in _KNOWN_LABELS}
    def _swap(m):
        if m.group(1).lower() in _DROPPED_LABELS:
            return "- "
        return f"- **{canon[m.group(1).lower()]}:** "

    line = _LABEL.sub(_swap, line)
    line = _BOLD_LABEL_GLUED.sub(r"\1 ", line)
    # Stock section labels are dropped. A subject the model named, such as **Blood pressure:**, stays.
    m = _ANY_LABEL.match(line)
    if m and m.group(1).strip().lower() in _DROPPED_LABELS:
        return "- " + line[m.end():]
    return line


_SUPER_MAP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
_CARET_TEN = re.compile(r"(?<![:/\w.])(\b10)\s*\^\s*(-?\d+)\b")
_CARET_UNIT = re.compile(r"(?<=/)([A-Za-zµ]{1,3})\s*\^\s*(-?\d+)\b")


def format_scientific_notation(text: str) -> str:
    """Turn 10^3 and kg/m^2 into 10³ and kg/m². Leaves URLs, ids and code fences alone."""
    if not text or "^" not in text:
        return text

    def _exp(match: re.Match[str]) -> str:
        return match.group(1) + match.group(2).translate(_SUPER_MAP)

    return _CARET_UNIT.sub(_exp, _CARET_TEN.sub(_exp, text))


def _fix_units(line: str) -> str:
    line = _PERCENT_GAP.sub(r"\1%", line)
    line = _UNIT_STICKY_SLASH.sub(lambda m: f"{m.group(1)} {m.group(2)}/{m.group(3)}", line)
    line = _UNIT_GAP.sub(r"\1 ", line)
    return format_scientific_notation(line)


_GLUED_HEADING = re.compile(r"(?<=\S)[ \t]+(#{2,3}[ \t]+[A-Z][^\n#]{2,60})(?=\s*(?:\n|$|-\s))")


def tidy_markdown(text: str) -> str:
    if not text:
        return ""
    # A heading glued to the end of a bullet goes back on its own line.
    text = _GLUED_HEADING.sub(lambda m: "\n\n" + m.group(1), text)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    in_fence = False
    for raw in lines:
        line = raw.rstrip()
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        if not line.strip():
            out.append("")
            continue
        heading = _HEADING.match(line) or re.match(r"^\s*\*\*([^*]+)\*\*\s*$", line)
        if heading:
            title = heading.group(1).replace("**", "").strip().rstrip(":")
            if out and out[-1] != "":
                out.append("")
            out.append(f"## {title}")
            out.append("")
            continue
        bullet = _BULLET.match(line)
        if bullet:
            line = _fix_labels("- " + _fix_units(bullet.group(1).strip()))
        else:
            line = _fix_units(line.strip())
        line = re.sub(r"[ \t]+-$", "", line)  # a stray bullet dash left at the end of a line
        line = re.sub(r"\*\*\s*\*\*", "", line)
        line = re.sub(r"(?<!\*)\*\*(?!\*)([^*]*)$", r"\1", line) if line.count("**") % 2 else line
        out.append(line)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Stock report-template headings still have a bullet cap. Dynamic headings the model
# invented for this answer are left intact.
SECTION_LIMITS = {
    "overall health summary": 2,
    "important findings": 4,
    "reassuring findings": 2,
    "what these results mean": 3,
    "how your findings fit together": 2,
    "practical recommendations": 4,
    "when to consult a doctor": 2,
    "what to do next": 3,
}


def cap_report_sections(text: str) -> str:
    """Trim each report section to its bullet limit. Text without the report headings is untouched."""
    if not text or "## " not in text:
        return text
    out: list[str] = []
    limit: int | None = None
    kept = 0
    for line in text.split("\n"):
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            limit = SECTION_LIMITS.get(heading.group(1).strip().lower())
            kept = 0
            out.append(line)
            continue
        if limit is not None and line.startswith("- "):
            kept += 1
            if kept > limit:
                continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ISO_DATE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_RANGE_DASH = re.compile(r"(?<=\d)\s*[\u2013\u2014]\s*(?=\d)|(?<=\d)\s+-\s+(?=\d)")
_DL = re.compile(r"(?<=[A-Za-z])/dl\b")
_NAME_FIXES = (("Cholestrol", "Cholesterol"), ("cholestrol", "cholesterol"))


def friendly_text(text: str) -> str:
    """Dates in words, ranges with 'to', units with a capital L, common lab misspellings fixed."""
    if not text:
        return text
    text = _ISO_DATE.sub(lambda m: f"{int(m.group(3))} {_MONTHS[int(m.group(2)) - 1]} {m.group(1)}", text)
    text = _RANGE_DASH.sub(" to ", text)
    text = _DL.sub("/dL", text)
    text = format_scientific_notation(text)
    for wrong, right in _NAME_FIXES:
        text = text.replace(wrong, right)
    return text


def drop_empty_headings(text: str) -> str:
    """A heading with nothing under it is removed. A heading followed by a paragraph stays."""
    lines = text.split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        if line.startswith("## "):
            follow = next((x for x in lines[i + 1:] if x.strip()), "")
            if not follow or follow.startswith("## "):
                continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def strip_headings(text: str) -> str:
    """Remove stock report-template headings only. Headings invented for this question stay."""
    stock = {name.lower() for name in SECTION_LIMITS}
    lines = []
    for line in text.split("\n"):
        heading = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if heading and heading.group(1).strip().lower() in stock:
            continue
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


MAX_REPORT_BULLETS = 14


def cap_total_bullets(text: str, limit: int = MAX_REPORT_BULLETS) -> str:
    """A whole report answer keeps at most `limit` bullets. Bullets are written most important first."""
    kept = 0
    out: list[str] = []
    for line in text.split("\n"):
        if line.startswith("- "):
            kept += 1
            if kept > limit:
                continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


_LIMIT_SENTENCE = re.compile(
    r"\b(?:cannot|can't|can not|does not|doesn't|do not)\s+(?:by itself\s+)?(?:confirm|diagnos|identify|rule out|prove|tell)|"
    r"\bnot a diagnosis\b|\brisk estimate\b|\bnot (?:a )?(?:medical )?diagnos",
    re.I,
)


def drop_repeated_limits(text: str) -> str:
    """The limit of what a report can tell ("it cannot confirm a disease", "a risk estimate, not a diagnosis") is
    said once. Later sentences that only restate it are dropped, and a bullet left empty goes with them."""
    if not text:
        return text
    seen = False
    out: list[str] = []
    for line in text.split("\n"):
        if not line.startswith("- "):
            out.append(line)
            continue
        kept: list[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if _LIMIT_SENTENCE.search(sentence):
                if seen:
                    continue
                seen = True
            kept.append(sentence)
        joined = " ".join(kept).strip()
        if joined and joined != "-" and len(joined.split()) > 1:
            out.append(joined)
    return "\n".join(out)


_DOCTOR_SENTENCE = re.compile(
    r"\b(?:share|discuss|mention|bring|show|talk)\b[^.!?]*\b(?:doctor|clinician|physician)\b|\b(?:doctor|clinician)\b[^.!?]*\broutine (?:visit|check)",
    re.I,
)
_REASSURING = re.compile(r"\b(?:within (?:the )?range|in range|inside (?:the )?range|healthy|look(?:s)? (?:great|good)|normal)\b", re.I)
_CONCERN = re.compile(r"\b(?:above|below|outside|high|low|raised|elevated|critical|very high|slightly|needs attention)\b", re.I)


def drop_doctor_for_healthy(text: str) -> str:
    """A "share it with your doctor" sentence belongs only to a result outside its range or a serious pointer.
    Where a bullet is about results that are within range or Healthy and says nothing of concern, it goes."""
    if not text:
        return text
    out: list[str] = []
    for line in text.split("\n"):
        if line.startswith("- ") and _REASSURING.search(line) and not _CONCERN.search(line) and _DOCTOR_SENTENCE.search(line):
            kept = [x for x in re.split(r"(?<=[.!?])\s+", line) if not _DOCTOR_SENTENCE.search(x)]
            joined = " ".join(kept).strip()
            if joined and len(joined.split()) > 2:
                out.append(joined)
            continue
        out.append(line)
    return "\n".join(out)


_ROUTINE_DOCTOR = re.compile(
    r"\b(?:doctor|clinician|physician|healthcare provider)\b[^.!?\n]*\b(?:routine|next|regular)\s+(?:visit|check|appointment|checkup|check-up)\b"
    r"|\b(?:routine|next|regular)\s+(?:visit|check|appointment|checkup|check-up)\b[^.!?\n]*\b(?:doctor|clinician|physician)\b"
    r"|^\W*(?:please\s+)?(?:discuss|talk about|go through|review)\s+(?:this|these|them|it)\s+with\s+(?:your|a)\s+(?:doctor|clinician)\W*$",
    re.I,
)


def drop_routine_doctor(text: str) -> str:
    """A routine-visit or generic "discuss this with your doctor" sentence is filler. Drop it wherever it appears.
    A real referral says how soon or why ("within a few weeks", "as this is well above range") and is kept."""
    if not text:
        return text
    out: list[str] = []
    for line in text.split("\n"):
        if not _ROUTINE_DOCTOR.search(line):
            out.append(line)
            continue
        kept = [
            x for x in re.split(r"(?<=[.!?])\s+", line)
            if not _ROUTINE_DOCTOR.search(x) or re.search(r"\d", x)
        ]
        joined = " ".join(kept).strip()
        marker = re.match(r"^(\s*[-*]\s+)", line)
        if joined and (not marker or len(joined.split()) > 2) and joined not in ("-", "*"):
            out.append(joined if not marker or joined.startswith(marker.group(1).strip()) else marker.group(1) + joined)
    return "\n".join(out)


_PRAISE_OPENER = re.compile(
    r"^\s*(?:(?:thanks|thank you)[,!.]?\s*)?(?:that'?s |what )?(?:a |an )?(?:really |very |such )?"
    r"(?:great|good|nice|excellent|fair|smart|interesting|important|lovely|wonderful)\s+(?:question|ask)\b[^\n]*",
    re.I,
)
_QUESTION_LABEL = re.compile(r"(?m)^(\s*[-*]\s+)(?:Change|Trend|Worry\??|Is it a worry\??|Next step|What it means|Result):\s+")
_BULLET_LABEL = re.compile(
    r"(?m)^(\s*[-*]\s+)(?:One simple step|Worry level|Next step|What it means|Result):\s+(?=[^\s\d])"
)


_ROBOTIC_LEAD = re.compile(
    r"(?:(?<=^)|(?<=[.!?]\s)|(?<=\n)|(?<=\*\s)|(?<=-\s))\s*(?:Based on|According to) (?:the )?(?:retrieved|available|provided|supplied)"
    r"(?: medical)? (?:biomarkers?|data|medical context|context|information|records?|results?)\s*,?\s*(?P<c>[A-Za-z])",
    re.I,
)
_RECOMMENDED = re.compile(
    r"\bIt is recommended that (?:the patient|you|the individual) (?:should |may |can )?"
    r"(?=(?:consider|try|avoid|limit|increase|reduce|eat|drink|get|keep|follow|take|include|stay|exercise|monitor|recheck|repeat|discuss)\b)",
    re.I,
)
_FURTHER_EVALUATION = re.compile(
    r"[^.!?\n]*\b(?:consult|see|speak (?:to|with)|talk to|contact) (?:your |a )?(?:healthcare provider|healthcare professional|doctor|physician)"
    r"[^.!?\n]*\bfor (?:a )?further (?:evaluation|assessment|guidance)\b[^.!?\n]*[.!?]?\s*",
    re.I,
)
_HYPE_SENTENCE = re.compile(
    r"^\W*(?:congratulations|congrats|well done|great job|good job|awesome|fantastic|amazing|kudos|way to go|bravo)\b",
    re.I,
)
_BLAME = re.compile(
    r"\b(?:you (?:have )?failed|your fault|you should have|you neglected|you(?:'ve| have) been (?:careless|lazy)|you(?:'re| are) to blame)\b",
    re.I,
)


def soften_robotic_phrases(text: str) -> str:
    """Report-speak becomes plain talk, and the generic referral line is kept at most once."""
    if not text:
        return text

    def lead(match: re.Match) -> str:
        whole = match.group(0)
        return whole[: len(whole) - len(whole.lstrip())] + match.group("c").upper()

    out = _ROBOTIC_LEAD.sub(lead, text)
    out = _RECOMMENDED.sub("You can ", out)
    seen = False

    def once(match: re.Match) -> str:
        nonlocal seen
        if not seen:
            seen = True
            return match.group(0)
        return ""

    return _FURTHER_EVALUATION.sub(once, out)


def drop_hype_and_blame(text: str) -> str:
    """Medical results are not a game. Cheering interjections and blame wording are dropped, sentence by sentence."""
    if not text:
        return text
    lines: list[str] = []
    for line in text.split("\n"):
        parts = re.split(r"(?<=[.!?])\s+", line)
        kept = [part for part in parts if not (_HYPE_SENTENCE.search(part) or _BLAME.search(part))]
        if len(kept) == len(parts):
            lines.append(line)
            continue
        joined = " ".join(kept).strip()
        marker = re.match(r"^(\s*[-*]\s+)", line)
        if joined and joined not in ("-", "*") and (not marker or len(joined.split()) > 2):
            lines.append(joined if not marker or joined.startswith(marker.group(1).strip()) else marker.group(1) + joined)
    return "\n".join(lines)


def drop_praise_opener(text: str) -> str:
    """'Great question about ...' is not an answer. The first line goes when it only praises the question."""
    if not text:
        return text
    lines = text.lstrip().split("\n")
    if lines and not lines[0].lstrip().startswith(("-", "*", "#")) and _PRAISE_OPENER.match(lines[0]):
        return "\n".join(lines[1:]).lstrip("\n")
    return text


def drop_bullet_labels(text: str) -> str:
    """A bullet is a sentence, not 'Worry level: ...'. Bold labels the report shapes allow are left alone."""
    def _strip(match: re.Match) -> str:
        rest = match.string[match.end():match.end() + 1]
        return match.group(1) + rest.upper()

    out = []
    for line in (text or "").split("\n"):
        m = _QUESTION_LABEL.match(line) or _BULLET_LABEL.match(line)
        if m:
            tail = line[m.end():]
            line = m.group(1) + tail[:1].upper() + tail[1:]
        out.append(line)
    return "\n".join(out)


_DASHES = re.compile(r"\s*[\u2014\u2013]\s*")


def drop_dashes(text: str) -> str:
    """No em or en dashes in an answer. A range reads 'to', a compound word keeps a hyphen, a pause is a comma."""
    def _swap(match: re.Match) -> str:
        before = match.string[max(0, match.start() - 1):match.start()]
        after = match.string[match.end():match.end() + 1]
        token = match.group(0)
        if before.isdigit() and after.isdigit():
            return " to "
        if token == token.strip():  # glued, as in "D\u2013rich"
            return "-"
        return ", "

    return _DASHES.sub(_swap, text or "")


_INLINE_BULLET = re.compile(r"(?<=[.!?])\s+[-*]\s+(?=[A-Z0-9*])")


def split_inline_bullets(text: str) -> str:
    """Bullets that arrived glued into one paragraph ("... energy. - Next point. - Another") go back on their own lines."""
    out = []
    for line in (text or "").split("\n"):
        if len(_INLINE_BULLET.findall(line)) >= 2:
            parts = _INLINE_BULLET.split(line)
            head = parts[0].strip()
            first_is_bullet = head.startswith(("-", "*"))
            out.append(head if first_is_bullet else head)
            if not first_is_bullet and head:
                out.append("")
            out.extend("- " + p.strip() for p in parts[1:] if p.strip())
        else:
            out.append(line)
    return "\n".join(out)


def clean_bullet_runs(text: str) -> str:
    """Remove empty bullets and the blank line the model leaves between two bullets of one list."""
    lines = [ln for ln in (text or "").split("\n") if ln.strip() not in {"-", "*", "\u2022"}]
    out: list[str] = []
    for i, line in enumerate(lines):
        if not line.strip() and out and out[-1].lstrip().startswith("- ") and i + 1 < len(lines) and lines[i + 1].lstrip().startswith("- "):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()

def how_far(value, low, high) -> str | None:
    """"slightly", "moderately" or "clearly" outside the range, or None when inside it or unknown."""
    if value is None:
        return None
    try:
        if high is not None and value > high and high:
            share = (value - high) / abs(high)
        elif low is not None and value < low and low:
            share = (low - value) / abs(low)
        else:
            return None
    except (TypeError, ZeroDivisionError):
        return None
    if share <= 0.10:
        return "slightly"
    if share <= 0.50:
        return "moderately"
    return "clearly"

"""Last check on everything a member sees, in every response mode.

Applied once per response, after safety and composition, so no stage can reintroduce:

* em dashes (replaced naturally: commas, full stops, parentheses, en dash in ranges);
* duplicate paragraphs;
* the same safety disclaimer repeated in different words (the first one stays);
* raw "None to None" ranges;
* generic "that marker was not available" filler;
* full blood-report tables under answers that did not ask for a report;
* "still unclear" sections built from optional missing markers.

It never adds content and never changes a measured value.
"""


import re

from pydantic import BaseModel

# ---------------------------------------------------------------- text

_EM = "\u2014"
_NONE_RANGE = re.compile(
    r"\s*[\(\[]?\s*(?:reference\s+)?(?:range:?\s*)?\bNone\s*(?:to|-|\u2013|\u2014)\s*None\b\s*[\)\]]?", re.I
)
_GENERIC_UNAVAILABLE = re.compile(
    r"\b(?:that|this)\s+(?:marker|result|value|test)\s+(?:was|is|remains)\s+(?:not\s+available|unavailable)\b"
    r"|\bremains?\s+unavailable\b",
    re.I,
)
# Disclaimer families: the first sentence of each family is kept, later ones are dropped.
# Each kind of qualifier is said at most once: one "not a diagnosis", one clinician pointer.
_DISCLAIMERS = {
    "diagnosis": re.compile(r"\bnot\s+(?:a|an)\s+(?:medical\s+|formal\s+|clinical\s+)?diagnos\w*|\bdoes\s+not\s+(?:mean|confirm)\s+(?:a\s+)?diagnos\w*", re.I),
    "clinician": re.compile(
        r"\b(?:talk|speak|discuss|check|consult|review)\w*\b[^.!?]{0,70}\b(?:doctor|clinician|physician|healthcare\s+(?:provider|professional|team))\b"
        r"|\bclinician\s+(?:interpretation|review)\b",
        re.I,
    ),
    "causation": re.compile(
        r"\b(?:does\s+not|doesn't|cannot|can't|do\s+not|don't)\s+(?:establish|prove|confirm|show|tell\s+us)\b[^.!?]{0,60}\bcaus\w*", re.I
    ),
}
_GENERIC_FOLLOW_UP = re.compile(
    r"\b(?:any (?:new )?(?:symptoms|medications?|supplements?)|anything else|other questions?|how (?:are|do) you feel)\b", re.I
)
# Topics where asking about symptoms, medication or supplements is genuinely useful.
_CARE_TOPIC = re.compile(
    r"\b(?:symptoms?|supplements?|medications?|medicines?|tired|fatigue|tablets?|pills?|"
    r"b12|vitamin|iron|ferritin|folate|anaemi\w*|anemi\w*|alt|ast|liver)\b",  # liver enzymes: medicines and supplements matter
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[\"'(*A-Z0-9])")


def _pure_disclaimer(sentence: str) -> bool:
    """Short and value-free: a qualifier, not a finding that happens to mention a doctor."""
    return not re.search(r"\d", sentence) and len(sentence.split()) <= 25


def remove_em_dashes(text: str) -> str:
    if _EM not in text:
        return text
    text = re.sub(rf"(\d)\s*{_EM}\s*(\d)", "\\1\u2013\\2", text)  # numeric range -> en dash
    text = re.sub(rf"(?m)^(\s*){_EM}\s*", r"\1- ", text)  # dash used as a bullet
    text = re.sub(rf"\s+{_EM}\s+([^{_EM}.!?\n]{{1,80}}?)\s+{_EM}\s+", r" (\1) ", text)  # paired aside
    text = re.sub(rf"\s*{_EM}\s*(?=[A-Z])", ". ", text)  # new thought
    text = re.sub(  # "... level — this is a risk estimate" -> "... level. This is a risk estimate"
        rf"\s*{_EM}\s*(this|that|these|those|it|they|you|your|there|which means)\b",
        lambda m: ". " + m.group(1)[0].upper() + m.group(1)[1:],
        text,
    )
    text = re.sub(rf"\s*{_EM}\s*$", ".", text, flags=re.M)
    text = re.sub(rf"\s*{_EM}\s*", ", ", text)  # everything else reads as a comma
    text = re.sub(r",\s*([.,;:!?])", r"\1", text)
    text = re.sub(r"([.!?:;])\s*,\s*", r"\1 ", text)
    return text


def _norm(paragraph: str) -> str:
    return re.sub(r"[\W_]+", " ", paragraph).strip().lower()


def clean_text(text: str | None, *, keep_clinician: bool = False) -> str | None:
    """Normalize one visible string. Returns the same type it was given.

    keep_clinician: when the safety layer escalated, a "see your doctor" sentence is never
    merged away by an earlier "not a diagnosis".
    """
    if not isinstance(text, str) or not text:
        return text
    text = remove_em_dashes(text)
    text = _NONE_RANGE.sub("", text)
    paragraphs = re.split(r"\n\s*\n", text)
    seen_paragraphs: set[str] = set()
    seen_families: set[str] = set()
    seen_sentences: set[str] = set()
    kept_paragraphs = []
    for paragraph in paragraphs:
        key = _norm(paragraph)
        if key and key in seen_paragraphs:
            continue
        seen_paragraphs.add(key)
        lines = []
        for line in paragraph.split("\n"):
            sentences = _SENTENCE.split(line) if line.strip() else [line]
            kept = []
            for sentence in sentences:
                if _GENERIC_UNAVAILABLE.search(sentence):
                    continue
                sentence_key = _norm(sentence)
                if len(sentence_key) > 25 and sentence_key in seen_sentences:
                    continue  # the same sentence said twice
                seen_sentences.add(sentence_key)
                family = next((name for name, rx in _DISCLAIMERS.items() if rx.search(sentence)), None)
                if family and not _pure_disclaimer(sentence):
                    family = None  # a sentence with real content is never dropped as a repeat
                if family == "clinician" and keep_clinician:
                    family = None  # escalated, or the member asked about their doctor
                if family:
                    if family in seen_families:
                        continue
                    seen_families.add(family)
                kept.append(sentence)
            joined = " ".join(s for s in kept if s is not None)
            if line.strip() and not joined.strip():
                continue  # the whole line was filler
            lines.append(joined)
        cleaned = "\n".join(lines).strip()
        if cleaned:
            kept_paragraphs.append(cleaned)
    out = "\n\n".join(kept_paragraphs)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip() if text.strip() else out


def _walk(value):
    """Clean every string inside a pydantic model / list / dict, in place where possible."""
    if isinstance(value, str):
        return remove_em_dashes(_NONE_RANGE.sub("", value)) if (_EM in value or "None" in value) else value
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            current = getattr(value, name, None)
            if current is None:
                continue
            new = _walk(current)
            if new is not current:
                try:
                    setattr(value, name, new)
                except (TypeError, ValueError):
                    pass
        return value
    if isinstance(value, list):
        return [_walk(v) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v) for k, v in value.items()}
    return value


# ---------------------------------------------------------------- report view

_REPORT_VIEW = re.compile(
    r"\b(?:show|open|list|see|view|display|give\s+me|pull\s+up)\b[^.?!]{0,40}\b(?:report|results|values|markers|labs?|tests?|bloodwork)\b"
    r"|\ball\s+(?:my\s+)?(?:results|values|markers|abnormal)\b|\babnormal\s+(?:results|values|markers)\b",
    re.I,
)


def is_report_view(message: str | None) -> bool:
    """The member explicitly asked to see results as a report or list."""
    return bool(_REPORT_VIEW.search(message or ""))


MAX_CONVERSATIONAL_FINDINGS = 4
_MISSING_NOTE = re.compile(r"\b(?:not\s+(?:available|in\s+(?:your\s+)?reports?|found|retrieved)|unavailable|missing)\b", re.I)


def _finding_key(finding) -> str:
    return (getattr(finding, "canonical_key", None) or getattr(finding, "label", "") or "").lower()


def _important_findings(findings, evidence_codes: list[str]) -> list:
    order = {code: i for i, code in enumerate(evidence_codes)}

    def rank(item):
        key = _finding_key(item)
        status = (getattr(item, "status", None) or "").lower()
        abnormal = any(word in status for word in ("high", "low", "critical", "abnormal", "above", "below"))
        return (0 if key in order else 1, order.get(key, 99), 0 if abnormal else 1)

    preferred = [f for f in findings if _finding_key(f) in order]
    pool = preferred or findings
    return sorted(pool, key=rank)[:MAX_CONVERSATIONAL_FINDINGS]


def trim_presentation(presentation, message: str, plan=None, context=None, answer: str = "") -> None:
    """Rich-mode cards follow the same rule as the answer: a few relevant values, never the
    whole report unless the member asked to see it."""
    if presentation is None:
        return
    report_view = is_report_view(message)
    evidence_codes = list(((getattr(context, "answer_evidence_trace", None) or {}).get("evidence_codes")) or [])
    if not report_view:
        findings = list(presentation.findings or [])
        if len(findings) > MAX_CONVERSATIONAL_FINDINGS:
            presentation.findings = _important_findings(findings, evidence_codes)
            presentation.display_entities = [_finding_key(f) for f in presentation.findings]
        # The full list stays reachable only as the folded "all results" disclosure of a
        # whole-health or report summary; it is never rendered under other answers.
        if getattr(presentation, "summary_style", None) != "NARRATIVE_HEALTH_SUMMARY":
            presentation.raw_findings = []
        presentation.related_findings = list(presentation.related_findings or [])[:3]
    # "What's still unclear": only when nothing could answer the question.
    gaps = [u for u in presentation.uncertainties or [] if _MISSING_NOTE.search(u)]
    notes = [u for u in presentation.uncertainties or [] if u not in gaps]
    if presentation.findings or answer.strip():
        gaps = []
    if notes and any(rx.search(answer or "") for rx in _DISCLAIMERS.values()):
        notes = []  # the answer already carries its one qualifier
    presentation.uncertainties = gaps + notes[:1]


def finalize_response(response, message: str, plan=None, context=None):
    """One normalization pass over every visible part of a response."""
    if response is None:
        return response
    escalated = bool(getattr(getattr(response, "meta", None), "escalation", None))
    asked_about_clinician = bool(re.search(r"\b(?:doctor|clinician|physician|gp)\b", message or "", re.I))
    mode = getattr(getattr(response, "meta", None), "response_mode", None)
    semantic_mode = mode == "semantic"
    # Rich and semantic keep the safety-checked prose. Plain still gets one cleanup pass.
    if mode not in {"semantic", "rich"}:
        response.answer = clean_text(response.answer, keep_clinician=escalated or asked_about_clinician) or response.answer
    from app.pipeline.presentation import sanitize_internal_ids

    response.answer = sanitize_internal_ids(response.answer or "") or response.answer
    presentation = getattr(response, "presentation", None)
    if presentation is not None and getattr(presentation, "summary", None):
        presentation.summary = sanitize_internal_ids(presentation.summary) or presentation.summary
    trim_presentation(getattr(response, "presentation", None), message, plan, context, response.answer or "")
    for field in ("presentation", "experience", "testing_option"):
        if getattr(response, field, None) is not None:
            _walk(getattr(response, field))
    semantic = getattr(response, "semantic", None)
    if semantic is not None and not semantic_mode:
        semantic.summary = clean_text(semantic.summary) or semantic.summary
    if semantic is not None and semantic.summary:
        semantic.summary = sanitize_internal_ids(semantic.summary) or semantic.summary
        for block in semantic.blocks:
            block.text = clean_text(block.text) if block.text else block.text
            block.title = remove_em_dashes(block.title) if block.title else block.title
            for item in block.items:
                item.title = clean_text(item.title) if item.title else item.title
                item.text = clean_text(item.text) if item.text else item.text
    # Symptom / medication / supplement questions only when this conversation is about them.
    topical = bool(_CARE_TOPIC.search(f"{message or ''} {response.answer or ''}"))
    generic = (lambda text: False) if topical else (lambda text: bool(_GENERIC_FOLLOW_UP.search(text or "")))
    from app.pipeline.followup_generator import is_cross_source

    follow_ups = [
        f for f in (getattr(response, "follow_ups", None) or [])
        if not generic(getattr(f, "text", "") or "") and not is_cross_source(getattr(f, "text", "") or "")
    ]
    for follow in follow_ups:
        if getattr(follow, "text", None):
            follow.text = sanitize_internal_ids(remove_em_dashes(follow.text))
    follow_ups = [follow for follow in follow_ups if (getattr(follow, "text", None) or "").strip()]
    response.follow_ups = follow_ups[:4]
    if semantic is not None:
        semantic.follow_ups = [follow.text for follow in response.follow_ups if getattr(follow, "text", None)]
    presentation = getattr(response, "presentation", None)
    if presentation is not None and getattr(presentation, "suggestion_chips", None):
        from app.pipeline.followup_generator import is_cross_source

        presentation.suggestion_chips = [
            c for c in presentation.suggestion_chips
            if not generic(str(getattr(c, "text", c))) and not is_cross_source(str(getattr(c, "text", c)))
        ][:4]
    return response
