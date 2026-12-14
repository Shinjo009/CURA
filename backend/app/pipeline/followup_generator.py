"""Grounded, conversational follow-up questions.

Suggestions follow the way people explore a report:
overview -> concerns -> abnormal results -> connections -> lifestyle -> trends -> future risks -> next steps.

The model's own follow_up_questions come first, after validation against the member's
data. Gaps are filled from the member's findings: real tests, their values, guideline
notes, raised Bio-AI scores and the blood results behind them, and earlier reports.
Nothing here is a fixed list: every question is built from what this member's records
contain and what this conversation has already covered.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.contracts.followup import FollowUpSuggestion

STAGES = (
    "overview",
    "concerns",
    "abnormal",
    "connections",
    "lifestyle",
    "trends",
    "risks",
    "next_steps",
)

# What kind of question a message is, so covered stages are not suggested again.
_STAGE_OF = (
    ("next_steps", re.compile(r"\b(doctor|specialist|retest|re-test|recheck|next steps?|what (?:should|do) i do next|appointment|follow[- ]?up test)\b", re.I)),
    ("trends", re.compile(r"\b(chang\w*|trend|previous|earlier|last (?:report|test)|over time|better|worse|improved|compare)\b", re.I)),
    ("lifestyle", re.compile(r"\b(eat|food|diet|meal|exercise|walk|lifestyle|habit|sleep|lower|raise|reduce|increase|improv(?:e|ing)|bring (?:it|them) (?:down|up))\b", re.I)),
    ("connections", re.compile(r"\b(connect\w*|link\w*|relat\w*|together|because of|caus\w*|explain my .* score|fit)\b", re.I)),
    ("risks", re.compile(r"\b(risk|future|chance|lead to|develop|long[- ]term|score)\b", re.I)),
    ("concerns", re.compile(r"\b(concern\w*|worr\w*|attention|most important|focus|serious|abnormal|wrong)\b", re.I)),
    ("abnormal", re.compile(r"\b(mean|why (?:is|are) my|(?:is|are) my .{1,30}(?:high|low|ok|okay|normal|bad)|explain my)\b", re.I)),
    ("overview", re.compile(r"\b(summar\w*|overall|overview|stands? out|is everything|understand my (?:latest )?(?:blood|bio-?ai)? ?report|go through|how am i doing)\b", re.I)),
)

_UNSAFE = re.compile(
    r"\b(?:dose|dosage|doses|prescri\w*|antibiotic|medications?|medicines?|statins?|"
    r"supplement|tablet|painkiller|which medicine|can i stop|combine these|"
    r"(?:start|stop|change|adjust|increase|decrease|need|needs|needed|take|taking)"
    r"(?:\s+\w+){0,4}\s+(?:medications?|medicines?|drugs?|statins?|doses?|supplements?))\b",
    re.I,
)
_GENERIC = re.compile(
    r"\b(any (?:new )?(?:symptoms|medications?)|anything else|other questions?|how (?:are|do) you feel|"
    r"tell me more|learn more|what else|more information|everything about every|"
    r"what does (?:this|that) topic mean|in general)\b",
    re.I,
)
# A chip is the member asking Cura. Questions Cura would ask the member ("Would you like a
# plan I can tailor?", "How many minutes can you walk?") belong in the answer, not in chips.
# Questions CURA would ask the member. "Can you…?" and "What are…?" are the member asking CURA.
# "I can stick to this" is also the member, so those words are not enough to reject a question.
_CURA_VOICE = re.compile(
    r"\b(would you like|do you (?:have|take|want|prefer|drink|smoke|feel|notice|get|eat|need)|have you|"
    r"are you|did you|were you|will you|can you realistically|"
    r"how (?:much|many|often|long)\b.{0,40}\b(?:can|do|did|would) you\b|"
    r"I'll|I will|let me|shall I|should I make)\b",
    re.I,
)
_HABIT_FOLLOW_UP = re.compile(
    r"\b(foods?|snacks?|meals?|eat|eating|diet|walks?|walking|exercise|activity|sleep|carbs?|sugary|sugar|breakfast|lunch|dinner)\b",
    re.I,
)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {
    "my", "i", "the", "a", "an", "is", "are", "of", "to", "do", "does", "what", "how", "should",
    "can", "me", "it", "this", "that", "and", "in", "for", "be", "about", "with", "on", "was",
}
# Lab words a question might name; a named test must be one the member has.
_LAB_WORDS = {
    "hba1c": ("hba1c", "a1c"), "glucose": ("glucose", "blood sugar"), "ldl": ("ldl",), "hdl": ("hdl",),
    "vldl": ("vldl",), "triglycerides": ("triglyceride",), "cholesterol": ("cholesterol",),
    "vitamin_d": ("vitamin d",), "vitamin_b12": ("b12",), "ferritin": ("ferritin",), "tibc": ("tibc",),
    "iron": ("serum iron", "iron level"), "hemoglobin": ("haemoglobin", "hemoglobin"), "mcv": ("mcv",),
    "mch": ("mch",), "rdw": ("rdw",), "creatinine": ("creatinine",), "egfr": ("egfr",), "urea": ("urea",),
    "tsh": ("tsh",), "t4": ("t4",), "t3": ("t3",), "alt": ("alt", "sgpt"), "ast": ("ast", "sgot"),
    "bilirubin": ("bilirubin",), "uric_acid": ("uric acid",), "platelets": ("platelet",),
    "chloride": ("chloride",), "sodium": ("sodium",), "potassium": ("potassium",),
}


@dataclass(frozen=True)
class Finding:
    key: str
    name: str
    value: float | None
    unit: str
    direction: str  # "high" | "low" | "normal"
    theme: str
    note: str | None = None
    urgent: bool = False
    has_history: bool = False

    @property
    def plural(self) -> bool:
        return self.name.lower().endswith(("ides", "cells", "platelets", "lipids"))

    @property
    def label(self) -> str:
        unit = "" if not self.unit else (self.unit if self.unit == "%" else f" {self.unit}")
        return f"{self.name} of {self.value:g}{unit}" if self.value is not None else self.name


@dataclass(frozen=True)
class Risk:
    code: str
    name: str
    score: float
    level: str
    raised: bool
    linked: tuple[str, ...] = ()


@dataclass
class FollowUpBrief:
    findings: list[Finding] = field(default_factory=list)
    risks: list[Risk] = field(default_factory=list)
    covered: set[str] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)
    focus_keys: set[str] = field(default_factory=set)
    shown: list[str] = field(default_factory=list)  # suggested earlier in this conversation
    has_history: bool = False    # an earlier report exists, so change over time can be answered
    has_lifestyle: bool = False  # diet, activity, sleep or symptom answers are on record
    diet: str | None = None      # diet preference on record, such as vegetarian
    answer_text: str = ""        # the answer just given, so areas it did not cover come first

    @property
    def data_kind(self) -> str:
        """Which verified sources exist: none, blood, bio or both."""
        if self.findings and self.risks:
            return "both"
        return "blood" if self.findings else "bio" if self.risks else "none"

    def prompt_json(self, *, bio_only: bool = False) -> dict:
        """What the model sees when writing follow_up_questions. A Bio-AI question lists
        only the scores and the blood tests linked to them."""
        return {
            "stages_already_covered": [s for s in STAGES if s in self.covered],
            "already_asked": self.asked[-6:],
            "already_suggested": self.shown[-6:],
            # Names and directions only: values stay in the verified evidence, stated once.
            "findings": [
                {"test": f.name, "direction": f.direction,
                 "guideline_range_reached": bool(f.note) or None, "see_doctor_soon": f.urgent or None,
                 "earlier_report_available": f.has_history or None}
                for f in self.findings[:6] if f.direction != "normal" and not bio_only
            ],
            "bio_ai_scores": [
                {"assessment": r.name, "level": r.level, "raised": r.raised,
                 "related_blood_tests": [re.sub(r"\s+[\d.].*$", "", x) for x in r.linked] or None}
                for r in self.risks[:5]
            ],
        }


# ---------------------------------------------------------------------------- building the brief

def _short_name(name: str) -> str:
    from app.pipeline.report_explainer import _display_name

    name = _display_name(re.sub(r"\s*\([^)]*\)", "", name or "").strip())
    name = re.sub(r"\b(calculated|total[- ]25 hydroxy|mean platelet count|serum)\b", "", name, flags=re.I)
    name = re.sub(r"\s+", " ", name).strip()
    # Keep acronyms (LDL, HbA1c, MCV); lower-case ordinary words mid-sentence ("triglycerides").
    words = [w if re.search(r"[A-Z].*[A-Z]|\d", w) or (len(w) == 1 and w.isupper()) else w.lower() for w in name.split()]
    return " ".join(words)


def stage_of(text: str | None) -> str | None:
    for stage, pattern in _STAGE_OF:
        if pattern.search(text or ""):
            return stage
    return None


def build_brief(
    *,
    markers=(),
    risks=(),
    comparisons=(),
    history_keys: set[str] | None = None,
    asked: list[str] | None = None,
    focus_keys: set[str] | None = None,
    shown: list[str] | None = None,
    has_lifestyle: bool = False,
    diet: str | None = None,
    answer_text: str = "",
) -> FollowUpBrief:
    from app.pipeline.clinical_thresholds import clinical_note
    from app.pipeline.report_explainer import _concern, _CONCERN, _out_of_range, _theme, _dedupe, related_blood_results

    history = set(history_keys or set()) | {str(getattr(c, "topic", "")) for c in comparisons or []}
    findings: list[Finding] = []
    for marker in _dedupe([m for m in markers if getattr(m, "value", None) is not None]):
        flag = str(getattr(marker.flag, "value", marker.flag) or "").lower()
        direction = "high" if "high" in flag else "low" if "low" in flag else "normal"
        note = clinical_note(marker) if _out_of_range(marker) else None
        findings.append(Finding(
            key=marker.key, name=_short_name(marker.name), value=marker.value, unit=marker.unit or "",
            direction=direction, theme=_theme(marker).code, note=note.text if note else None,
            urgent=bool(note and note.urgent), has_history=marker.key in history,
        ))
    order = [t for t in ("sugar", "lipids", "iron", "liver", "kidney", "thyroid", "vitamins", "cells", "other")]
    findings.sort(key=lambda f: (
        f.direction == "normal", not f.urgent, f.note is None,
        order.index(f.theme) if f.theme in order else len(order),
    ))
    risk_rows: list[Risk] = []
    for risk in risks or []:
        if getattr(risk, "score", None) is None:
            continue
        raised = _concern(risk.status) < len(_CONCERN)
        linked = tuple(related_blood_results(risk, list(markers)))
        risk_rows.append(Risk(risk.code, risk.name, risk.score, (risk.status or "").lower(), raised, linked))
    risk_rows.sort(key=lambda r: (not r.raised, -r.score))
    covered = {s for s in (stage_of(q) for q in asked or []) if s}
    return FollowUpBrief(findings=findings, risks=risk_rows, covered=covered,
                         asked=list(asked or []), focus_keys=set(focus_keys or set()),
                         shown=list(shown or []),
                         has_history=bool(history) or any(f.has_history for f in findings),
                         has_lifestyle=has_lifestyle, diet=diet, answer_text=answer_text or "")


# ---------------------------------------------------------------------------- candidates

# Tests that food and daily habits move directly; cell-size indices (MCV, MCH, RDW) follow iron.
_LIFESTYLE_KEYS = re.compile(
    r"hba1c|glucose|sugar|ldl|hdl|vldl|triglycer|cholesterol|vitamin|b12|ferritin|iron|ha?emoglobin|uric|alt|sgpt",
    re.I,
)


def _lifestyle_moves(f: "Finding") -> bool:
    return bool(_LIFESTYLE_KEYS.search(f"{f.key} {f.name}"))


def _candidates(brief: FollowUpBrief) -> list[tuple[str, str, int]]:
    """(question, stage, priority) built from this member's findings. Higher priority first."""
    out: list[tuple[str, str, int]] = []
    flagged = [f for f in brief.findings if f.direction != "normal"]
    top = flagged[:3]
    raised = [r for r in brief.risks if r.raised]

    def boost(f: Finding) -> int:
        return (40 if f.urgent else 20 if f.note else 0) + (25 if f.key in brief.focus_keys else 0)

    normal = [f for f in brief.findings if f.direction == "normal"]
    if not flagged and not raised and normal:
        out.append(("Is everything in my report in the healthy range?", "overview", 6))
        for f in normal[:2]:
            if _lifestyle_moves(f):
                out.append((f"How can I keep my {f.name} in a healthy range?", "lifestyle", 6))
        out.append(("When should I get my next blood test?", "next_steps", 5))
        out.append(("Which other tests would give a fuller picture of my health?", "next_steps", 4))
    if flagged or raised:
        out.append(("What stands out most in my results?", "overview", 5))
        out.append(("Which of my results should I focus on first?", "concerns", 12 if len(flagged) > 2 else 4))
    for f in top:
        word = "high" if f.direction == "high" else "low"
        if f.urgent:
            out.append((f"How serious is my {f.label}?", "concerns", 30 + boost(f)))
        out.append((f"Why {'are' if f.plural else 'is'} my {f.name} {word}?", "abnormal", 10 + boost(f)))
        out.append((f"What does a {f.label} mean for me?", "abnormal", 8 + boost(f)))
        if _lifestyle_moves(f):
            verb = "lower" if f.direction == "high" else "raise"
            out.append((f"What can I eat to {verb} my {f.name}?", "lifestyle", 8 + boost(f)))
            out.append((f"Which habits would help my {f.name} most?", "lifestyle", 6 + boost(f)))
        if f.has_history:
            out.append((f"{'Have' if f.plural else 'Has'} my {f.name} changed since my last report?", "trends", 9 + boost(f)))
        if f.urgent:
            out.append((f"Should I see a doctor about my {f.name}?", "next_steps", 28 + boost(f)))
            out.append((f"What could happen if my {f.name} stays this {word}?", "risks", 14 + boost(f)))
        elif f.note:
            out.append((f"When should I recheck my {f.name}?", "next_steps", 10 + boost(f)))
    # Pairs in the same body system: the connections people want explained.
    for i, a in enumerate(flagged[:5]):
        for b in flagged[i + 1:5]:
            if a.theme == b.theme and a.key != b.key:
                out.append((f"Are my {a.direction} {a.name} and {b.direction} {b.name} connected?", "connections",
                            12 + (25 if a.key in brief.focus_keys or b.key in brief.focus_keys else 0)))
                break
    for r in raised[:3]:
        if r.linked:
            lead = r.linked[0].split(" (")[0]
            test = _short_name(re.sub(r"\s+[\d.]+.*$", "", lead))
            out.append((f"Is my {test} linked to my {r.name} score?", "connections", 18))
        out.append((f"What does my {r.name} score of {r.score:g} mean for my future?", "risks", 12))
        out.append((f"How can I bring my {r.name} score down?", "lifestyle", 9))
    if raised and not any(q[1] == "next_steps" for q in out):
        out.append((f"Which Bio-AI score should I discuss with my doctor first?", "next_steps", 8))
    if flagged and not any(q[1] == "next_steps" for q in out):
        out.append(("Which of these results should I discuss with my doctor?", "next_steps", 6))
    if any(f.has_history for f in brief.findings) and not any(q[1] == "trends" for q in out):
        out.append(("What has changed since my last report?", "trends", 6))
    if not brief.has_history and (flagged or raised):
        # Nothing to compare with: point forward instead of backward.
        out.append(("What should I focus on improving?", "trends", 9))  # takes the place of trend questions
    if not brief.has_lifestyle and (flagged or raised):
        # Ask for the context rather than assume it.
        out.append(("Can I tell you about my diet and activity?", "lifestyle", 3))
    return out


# ---------------------------------------------------------------------------- validation

def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def _similar(a: str, b: str) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / max(1, min(len(ta), len(tb))) >= 0.75


def _near_duplicate(a: str, b: str) -> bool:
    """Same question reworded: overlap measured against the longer one, so a short topic message such as
    "What is fatty liver?" does not make every on-topic question look like a repeat."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / max(len(ta), len(tb)) >= 0.75


_ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,4}\b")
_NOT_TESTS = {"AI", "BIO", "OK", "I", "BMI", "BP"}


def _named_tests_present(text: str, brief: FollowUpBrief) -> bool:
    from app.pipeline.lab_parameters import match_lab_keys

    low = (text or "").lower()
    present_keys = {f.key for f in brief.findings}
    names_blob = " ".join(f"{f.key} {f.name}".lower() for f in brief.findings)
    for key in match_lab_keys(text or ""):
        if key and key not in present_keys and key.replace("_", " ") not in names_blob:
            if not (key == "glucose" and any("glucose" in k for k in present_keys)):
                return False
    for code in _ACRONYM.findall(text or ""):
        if code not in _NOT_TESTS and code.lower() not in names_blob:
            return False
    have = " ".join(f"{f.key} {f.name}".lower() for f in brief.findings)
    have_norm = re.sub(r"[^a-z0-9]+", "", have)
    for key, words in _LAB_WORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            if key.replace("_", "") not in have_norm and not any(w.replace(" ", "") in have_norm for w in words):
                return False
    from app.pipeline.answer_polish import _ASSESSMENTS

    present = " ".join(f"{r.code} {r.name}".lower() for r in brief.risks)
    for code, names in _ASSESSMENTS.items():
        if any(re.search(rf"\b{re.escape(n)}\b", low) for n in names):
            if code.replace("_", " ") not in present.replace("_", " ") and not any(n in present for n in names):
                return False
    # Standalone numbers only: the digits in "HbA1c" or "B12" are part of a name.
    numbers = re.findall(r"(?<![A-Za-z\d.])\d+(?:\.\d+)?(?![A-Za-z\d])", text or "")
    known = {f"{f.value:g}" for f in brief.findings if f.value is not None} | {f"{r.score:g}" for r in brief.risks}
    known |= {"2", "3", "6", "12"}  # durations such as "3 months"
    return all(f"{float(n):g}" in known for n in numbers)


_SOCIAL_TURN = re.compile(
    r"^\s*(?:hi|hello|hey|thanks|thank you|bye|goodbye|good night|ok|okay)[.!\s]*$",
    re.I,
)
_PRIVACY_OR_INTERNALS = re.compile(
    r"\b(?:privacy|personal data|who can see|what do you store|source code|codebase|"
    r"how (?:are|were) you (?:built|implemented)|system prompt)\b",
    re.I,
)


def offers_follow_ups(message: str, pre_safety=None, reasoned=None) -> bool:
    """Ordinary health turns may suggest a next question. Refusals, crises, and non-health turns do not."""
    from app.pipeline.safety import PROMPT_INJECTION, _outside_health_scope, normalize_text

    category = getattr(pre_safety, "category", None)
    if category in {
        "prompt_injection", "out_of_scope", "medication_misuse",
        "emergency", "self_harm", "urgent_soon",
    }:
        return False
    if getattr(pre_safety, "blocked", False):
        return False
    reason = getattr(reasoned, "fallback_reason", None)
    mode = getattr(reasoned, "llm_mode", None) or ""
    if reason in {"privacy", "model_unavailable", "llm_disabled"} or mode in {"unavailable", "deterministic_mock"}:
        return False
    text = message or ""
    if _outside_health_scope(text) or PROMPT_INJECTION.search(normalize_text(text)):
        return False
    if _SOCIAL_TURN.search(text) or _PRIVACY_OR_INTERNALS.search(text):
        return False
    return True


def on_topic(questions: list[str], message: str, answer: str = "") -> list[str]:
    """Keep suggestions that stay on the latest question. A named lab outside that topic is dropped."""
    from app.pipeline.lab_parameters import match_lab_keys
    from app.retrieval.relationship_map import panel_keys_for_text, related_keys

    asked = list(dict.fromkeys([*match_lab_keys(message), *panel_keys_for_text(message)]))
    broad = bool(re.search(r"\b(report|my health|overall|diet|meal plan|foods?|eat|eating)\b", message or "", re.I))
    allowed = set(asked) | set(related_keys(asked, message or "", intent="interpretation", ignore_conditions=True))
    allowed |= set(match_lab_keys(answer or ""))
    from app.pipeline.safety import match_safety_category

    kept: list[str] = []
    for text in questions:
        if match_safety_category(text)[0] in {"medication_misuse", "out_of_scope", "self_harm"}:
            continue
        if match_safety_category(message)[0] == "medication_misuse":
            continue
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        if not cleaned:
            continue
        named = set(match_lab_keys(cleaned))
        if not broad:
            habit = bool(_HABIT_FOLLOW_UP.search(cleaned) and _HABIT_FOLLOW_UP.search(f"{message}\n{answer}"))
            if not habit:
                glucose = {"glucose", "fasting_blood_glucose", "postprandial_glucose"}
                uncovered = set(named) - set(allowed)
                if uncovered & glucose and allowed & glucose:
                    uncovered -= glucose
                if uncovered:
                    continue
        if len(_tokens(message)) > 2 and _similar(cleaned, message):
            continue
        plain = re.sub(r"[^a-z0-9 ]+", "", cleaned.lower())
        plain = re.sub(r"\s+", " ", plain).strip()
        spoken = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", "", (answer or "").lower()))
        if plain and spoken and plain in spoken:
            continue
        if any(_similar(cleaned, seen) or _near_duplicate(cleaned, seen) for seen in kept):
            continue
        kept.append(cleaned)
    return kept


def stays_on_asked_topic(question: str, message: str) -> bool:
    """A lifestyle or metabolic-age turn keeps follow-ups on that subject.

    A chip that names a different biomarker is dropped. Other conversations are unchanged.
    """

    from app.pipeline.query_planner import _personal_lifestyle_theme

    text = message or ""
    if not _personal_lifestyle_theme(text) and not re.search(r"\bmetabolic age\b", text, re.I):
        return True
    from app.pipeline.intent import BIO_ALIASES
    from app.pipeline.lab_parameters import match_lab_keys

    asked = {item.lower() for item in match_lab_keys(text)}
    named = {item.lower() for item in match_lab_keys(question or "")}
    if named - asked:
        return False
    for alias, code in BIO_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", question or "", re.I) and not re.search(rf"\b{re.escape(alias)}\b", text, re.I):
            if code not in asked:
                return False
    return True


_USER_QUERY = re.compile(
    r"\?$|\b(?:can you|could you|what|which|how|why|when|where|who|should i|is my|are my|does|do i|can i)\b",
    re.I,
)


def is_member_question(text: str) -> bool:
    """A clickable chip must be something the member would ask Cura, not a question Cura asks them."""
    q = (text or "").strip()
    if not q or not _USER_QUERY.search(q):
        return False
    return not (_CURA_VOICE.search(q) or _GENERIC.search(q))


def accepted_follow_ups(questions: list[str], message: str, answer: str) -> tuple[list[str], list[str]]:
    """The same checks the chat pipeline uses. Returns kept questions and rejection reasons."""
    from app.pipeline.service import _GENERIC_FOLLOW_UP

    kept: list[str] = []
    reasons: list[str] = []
    for item in questions or []:
        text = (item or "").strip()
        if not text:
            continue
        if not is_member_question(text):
            reasons.append(f"not a member question: {text}")
            continue
        if text not in on_topic([text], message, answer):
            reasons.append(f"off topic: {text}")
            continue
        if not stays_on_asked_topic(text, message):
            reasons.append(f"leaves asked topic: {text}")
            continue
        if _GENERIC_FOLLOW_UP.search(text):
            reasons.append(f"generic: {text}")
            continue
        if is_cross_source(text):
            reasons.append(f"cross-source chip blocked: {text}")
            continue
        if _UNSAFE.search(text):
            reasons.append(f"unsafe: {text}")
            continue
        if any(_similar(text, seen) or _near_duplicate(text, seen) for seen in kept):
            reasons.append(f"duplicate: {text}")
            continue
        kept.append(text)
        if len(kept) >= 4:
            break
    return kept, reasons


CROSS_SOURCE = re.compile(
    r"\b(?:my|the)\s+(?:blood|lab)\b[^?]{0,80}\bbio-?\s?ai\b"
    r"|\bbio-?\s?ai\b[^?]{0,80}\b(?:my|the)\s+(?:blood|lab)\s+(?:results?|reports?|values?)\b"
    r"|\b(?:blood|lab)\s+(?:results?|reports?)\b[^?]{0,60}\bbio-?\s?ai\b"
    r"|\bbio-?\s?ai\b[^?]{0,60}\b(?:blood|lab)\s+(?:results?|reports?|values?)\b",
    re.I,
)


def is_cross_source(text: str) -> bool:
    """A question that asks how the Bio-AI report and the blood results compare or relate. Never offered as a chip."""
    return bool(CROSS_SOURCE.search(text or ""))


def valid_question(text: str, brief: FollowUpBrief, *, current: str | None = None, chosen: list[str] = ()) -> bool:
    q = (text or "").strip()
    if not q.endswith("?") or len(q) > 120 or len(q.split()) < 3:
        return False
    if _UNSAFE.search(q) or _GENERIC.search(q) or _CURA_VOICE.search(q) or is_cross_source(q):
        return False
    for seen in [*(brief.asked or []), *(brief.shown or []), *([current] if current else []), *chosen]:
        if seen and _similar(q, seen):
            return False
    return _named_tests_present(q, brief) and _fits_available_data(q, brief)


_BIO_WORDS = re.compile(r"\b(bio-?ai|scores?|risk estimates?)\b", re.I)
_RESULT_WORDS = re.compile(
    r"\b(blood (?:test|report|results?)|lab(?:s| results?)?|biomarkers?|my results|my report)\b", re.I
)
_ASSUMED_LIFESTYLE = re.compile(
    r"\bmy (?:poor |bad |low |high |current |daily )?(?:diet|sleep|exercise|activity|stress|symptoms?|"
    r"smoking|drinking|alcohol|weight)\b",
    re.I,
)
_ASKS_TO_SHARE = re.compile(r"\b(share|tell you|give you|add)\b", re.I)
_SCORE_ATTRIBUTION = re.compile(
    r"\b(?:caused|contributed to|contribution to|how much)\b.{0,60}\b(?:score|scores)\b",
    re.I,
)


def _fits_available_data(q: str, brief: FollowUpBrief) -> bool:
    """Cura must be able to answer it from what is on record (critical rule 4)."""
    if not brief.risks and _BIO_WORDS.search(q):
        return False  # no Bio-AI report: no scores or risk estimates to talk about
    if not brief.findings and _RESULT_WORDS.search(q) and brief.data_kind != "none":
        return False  # Bio-AI only: there are no blood values to discuss
    if not brief.has_history and stage_of(q) == "trends":
        return False  # no earlier report to compare with
    if not brief.has_lifestyle and _ASSUMED_LIFESTYLE.search(q) and not _ASKS_TO_SHARE.search(q):
        return False  # do not assume diet, sleep or symptoms that are not on record
    if _SCORE_ATTRIBUTION.search(q):
        return False  # a score's individual causes are not supplied, so do not ask as if they were confirmed
    return True


# Small, clinically safe sets for when nothing personal fits or the model is unavailable.
# Each still passes the same checks, so a set never names data the member does not have.
FALLBACK = {
    "none": (
        "How can I improve my overall health?",
        "What health checks should I consider?",
        "What does a routine blood test usually check?",
        "How much exercise do I need each week?",
    ),
    "blood": (
        "Which of my results should I focus on first?",
        "What should I focus on improving?",
        "Which of these results should I discuss with my doctor?",
        "When should I get my next blood test?",
    ),
    "bio": (
        "Which of my Bio-AI scores deserve attention?",
        "What can I do to lower my highest risk score?",
        "Which score should I discuss with my doctor first?",
        "What can I do to keep my healthy scores healthy?",
    ),
    "both": (
        "Which of my results should I focus on first?",
        "What should I focus on improving?",
        "Which of these results should I discuss with my doctor?",
    ),
    "unreadable": (
        "Can I upload a clearer copy of my report?",
        "Which results could you read from my report?",
        "What should a complete blood report include?",
        "Which tests are usually in a full blood report?",
    ),
}


_NOT_A_TOPIC = re.compile(
    r"^(?:is|are|was|were|am|do|does|did|can|could|should|would|will|why|when|where|who|which|how|"
    r"it|its|this|that|these|those|they|i|my|me|we|you|your|explain|more|less|again|so|and|but)\b",
    re.I,
)


def general_continuations(message: str) -> list[str]:
    """Two or three next questions that stay on a general topic. None if the topic is unclear."""
    text = (message or "").strip().rstrip("?.!")
    # "What does HbA1c measure?" and "How does the liver work?" are about HbA1c and the liver.
    about = re.match(r"^(?:what|how) (?:does|do) (.+?) (?:measure|show|test|check|do|work|mean)$", text, re.I)
    subject = about.group(1) if about else re.sub(
        r"^(?:what(?:'s| is| are)|how does|how do|tell me about|explain)\s+",
        "",
        text,
        flags=re.I,
    )
    subject = re.sub(r"^(?:a|an|the)\s+", "", subject, flags=re.I).strip()
    organ = re.fullmatch(r"(liver|kidneys?|heart|thyroid|pancreas|bones?|immune system|bone marrow|brain|lungs?|gut|stomach)", subject, re.I)
    if organ:
        # An organ is not a result, so result-style templates ("What does liver mean?") do not fit.
        o = organ.group(1).lower()
        return [f"Which everyday habits protect the {o}?", f"Which blood tests check the {o}?", f"What are early signs that the {o} is under strain?"]
    if not subject or len(subject.split()) > 8:
        return []
    # Only a noun phrase can be wrapped in a template. "is it serious" or "why is it low" is a question about
    # something already discussed, and wrapping it gives nonsense like "What does is it serious mean?".
    if _NOT_A_TOPIC.match(subject):
        return []
    first = subject.split()[0]
    # Keep names like HbA1c, LDL and TSH as written; only lowercase an ordinary capitalised word.
    phrase = subject if any(ch.isupper() for ch in first[1:]) or first.isupper() else subject[0].lower() + subject[1:]
    return [
        f"What does {phrase} mean in everyday terms?",
        f"What can affect {phrase}?",
        f"How is {phrase} usually checked?",
        f"When should someone see a doctor about {phrase}?",
    ]


def fallback_questions(
    brief: FollowUpBrief, *, count: int = 4, current: str | None = None, chosen: list[str] = (), kind: str | None = None,
) -> list[str]:
    out: list[str] = []
    for text in FALLBACK[kind or brief.data_kind]:
        if len(out) + len(chosen) >= count:
            break
        if valid_question(text, brief, current=current, chosen=[*chosen, *out]):
            out.append(text)
    return out



# ---------------------------------------------------------------------------- breadth across areas

_KINDS = ("action", "understand", "symptoms", "action")
_DIET_WORD = re.compile(r"\b(vegetarian|vegan|eggetarian|jain)\b", re.I)
_FOOD_THEMES = {"iron", "vitamins", "lipids", "sugar"}


def _names(group: list["Finding"]) -> str:
    names: list[str] = []
    for f in group:
        if f.name not in names:
            names.append(f.name)
    return " and ".join(names[:2])


def theme_questions(brief: FollowUpBrief) -> list[tuple[str, str]]:
    """One question per different area of the member's results, in mixed kinds.

    Areas are the body systems with a result outside range plus each raised Bio-AI score. The most
    important area comes first, then areas the answer did not already explain, so the chips open new ground.
    (question, area) pairs; no area is asked about twice."""
    units: list[tuple[str, list["Finding"] | "Risk"]] = []
    groups: dict[str, list[Finding]] = {}
    for f in brief.findings:
        if f.direction != "normal":
            groups.setdefault(f.theme, []).append(f)
    for theme, group in groups.items():
        units.append((theme, group))
    for r in brief.risks:
        if r.raised:
            units.append((f"bio:{r.code}", r))
    if not units:
        return []
    text = (brief.answer_text or "").lower()

    def mentioned(unit) -> bool:
        group = unit[1]
        names = [group.name] if isinstance(group, Risk) else [f.name for f in group]
        return any(n and n.lower() in text for n in names)

    first, rest = units[0], units[1:]
    rest.sort(key=mentioned)  # stable: areas not yet explained first, importance order kept inside each half
    ordered = [first, *rest]
    diet = brief.diet or ""
    out: list[tuple[str, str]] = []
    for i, (area, unit) in enumerate(ordered):
        kind = _KINDS[i % len(_KINDS)]
        if isinstance(unit, Risk):
            r = unit
            if kind == "action":
                q = f"How can I bring my {r.name} score down?"
            elif kind == "symptoms" and r.linked:
                test = _short_name(re.sub(r"\s+[\d.]+.*$", "", r.linked[0].split(" (")[0]))
                q = f"Is my {test} linked to my {r.name} score?"
            else:
                q = f"What does my {r.level or 'raised'} {r.name} score mean in simple words?"
        else:
            names, word = _names(unit), ("high" if unit[0].direction == "high" else "low")
            moves = any(_lifestyle_moves(f) for f in unit)
            if kind == "action":
                if moves and _DIET_WORD.search(diet) and area in _FOOD_THEMES:
                    q = f"Which {_DIET_WORD.search(diet).group(1).lower()} foods can help my {names}?"
                elif moves:
                    q = f"What lifestyle changes can help my {names}?"
                else:
                    q = f"What should I ask my doctor about my {names}?"
            elif kind == "symptoms":
                q = f"What symptoms can occur with {word} {names}?"
            else:
                q = f"What does {word} {names} mean for me?"
        out.append((q, area))
    return out


# ---------------------------------------------------------------------------- selection

def _stage_weight(stage: str, brief: FollowUpBrief, current_stage: str | None) -> int:
    if stage in brief.covered or stage == current_stage:
        return -30
    idx = STAGES.index(stage)
    if current_stage in STAGES:
        ahead = idx - STAGES.index(current_stage)
        return 20 - 4 * ahead if ahead > 0 else 2  # the next step in the journey first
    return 10 - idx


def _asked_result_questions(current_question: str, brief: FollowUpBrief) -> list[str]:
    """Library questions for a result the person named that has no abnormal finding in the brief."""
    from app.biomarkers.medical_registry import canonical_key, entry_for
    from app.pipeline.lab_parameters import match_lab_keys

    flagged = {f.key for f in brief.findings if f.direction in {"high", "low"}}
    out: list[str] = []
    for key in match_lab_keys(current_question):
        if not key or key in flagged:
            continue
        row = entry_for(canonical_key(key))
        if not row:
            continue
        for q in (row.get("suggested_questions") or {}).get("normal") or []:
            q = q if q.startswith(("What", "How", "Why", "Can", "Is", "Does", "Should", "Which")) else q
            if q not in out:
                out.append(q)
    return out


def _select_base(
    brief: FollowUpBrief,
    *,
    current_question: str | None,
    model_questions: list[str] | None = None,
    count: int = 4,
) -> list[str]:
    current_stage = stage_of(current_question)
    if current_question:
        from app.pipeline.lab_parameters import match_lab_keys

        # The test the member is asking about now: its next questions come first.
        brief.focus_keys |= {k for k in match_lab_keys(current_question) if k}
    chosen: list[str] = []
    stages_used: set[str] = set()
    for text in model_questions or []:
        text = re.sub(r"\s+", " ", (text or "").strip())
        if valid_question(text, brief, current=current_question, chosen=chosen):
            chosen.append(text)
            stages_used.add(stage_of(text) or "")
        if len(chosen) >= count:
            return chosen
    if model_questions is not None:
        return chosen[:count]
    # When the model already offered usable questions, refill only with next steps about the result being
    # asked about, never with abnormal-result templates for unrelated markers (the 0b591ae intent). Returning
    # early left nothing when a later check removed the model's only question.
    model_led = bool(chosen and model_questions)
    if not model_led and current_question:
        # The asked result is in range, so the abnormal-result templates hold nothing about it. Its own library
        # questions keep the row on the topic the person asked about (CURA 1.0: next steps on this topic).
        asked = _asked_result_questions(current_question, brief)
        for text in asked:
            if len(chosen) >= count:
                break
            if valid_question(text, brief, current=current_question, chosen=chosen):
                chosen.append(text)
                stages_used.add(stage_of(text) or "")
        model_led = bool(chosen)
    ranked = sorted(
        _candidates(brief),
        key=lambda c: -(c[2] + _stage_weight(c[1], brief, current_stage)),
    )
    per_test: dict[str, int] = {}
    focus_names = {f.name for f in brief.findings if f.key in brief.focus_keys}
    for allow_covered in (False, True):
        for text, stage, _priority in ranked:
            if len(chosen) >= count:
                break
            if stage in stages_used or stage == current_stage:
                continue  # the answer just covered this kind of question
            if stage in brief.covered and not allow_covered:
                continue  # earlier steps come back only when nothing new is left
            subject = next((f.name for f in brief.findings if f.name in text), text)
            if model_led and subject not in focus_names:
                continue
            if per_test.get(subject, 0) >= (2 if subject in focus_names else 1):
                continue
            if not valid_question(text, brief, current=current_question, chosen=chosen):
                continue
            chosen.append(text)
            stages_used.add(stage)
            per_test[subject] = per_test.get(subject, 0) + 1
    if model_led:
        return chosen  # up to four, not padded with other areas
    if len(chosen) < count:
        # Pad to the full row with questions about areas not yet offered, then the safe set.
        for tq, _area in theme_questions(brief):
            if len(chosen) >= count:
                break
            if valid_question(tq, brief, current=current_question, chosen=chosen):
                chosen.append(tq)
    if len(chosen) < count:
        chosen += fallback_questions(brief, count=count, current=current_question, chosen=chosen)
    return chosen


def _area_of(question: str, brief: FollowUpBrief) -> str | None:
    low = (question or "").lower()
    for r in brief.risks:
        if r.name and r.name.lower() in low:
            return f"bio:{r.code}"
    for f in brief.findings:
        if f.name and f.name.lower() in low:
            return f.theme
    return None


def _diversify(chosen: list[str], brief: FollowUpBrief, current_question: str | None) -> list[str]:
    """No two chips on the same area while another area of the results has not been offered.

    The lead chip and the order stay as ranked; only a repeat of an area is swapped for a question
    about an untouched area, never one of a stage already asked or being answered."""
    current_stage = stage_of(current_question)
    taken_all = {a for a in (_area_of(q, brief) for q in chosen) if a}
    spare = [
        (q, a) for q, a in theme_questions(brief)
        if a not in taken_all and stage_of(q) != current_stage and stage_of(q) not in brief.covered
    ]
    out: list[str] = []
    seen: set[str] = set()
    generic = 0
    for q in chosen:
        area = _area_of(q, brief)
        if area is None:
            generic += 1
        # A repeat of an area, or a second whole-report question, makes room for an untouched area.
        if (area is not None and area in seen) or (area is None and generic > 1):
            for i, (tq, ta) in enumerate(spare):
                if ta in seen or ta in taken_all:
                    continue
                if valid_question(tq, brief, current=current_question, chosen=[*out, *chosen]):
                    out.append(tq)
                    seen.add(ta)
                    spare.pop(i)
                    break
            else:
                out.append(q)
            continue
        out.append(q)
        if area is not None:
            seen.add(area)
    return out


def select_followups(
    brief: FollowUpBrief,
    *,
    current_question: str | None,
    model_questions: list[str] | None = None,
    count: int = 4,
) -> list[str]:
    chosen = _select_base(brief, current_question=current_question, model_questions=model_questions, count=count)
    if model_questions is not None:
        # The model's questions stay as written. A question that fails validation is already dropped.
        return chosen
    out = _diversify(chosen, brief, current_question)
    diet = _DIET_WORD.search(brief.diet or "")
    if diet:
        # Template questions can name the recorded diet. Model wording is not rewritten.
        out = [re.sub(r"^What can I eat to (?:lower|raise) my (.+)\?$", rf"Which {diet.group(1).lower()} foods can help my \1?", q) for q in out]
    return out


def general_follow_ups(
    model_questions: list[str] | None, *, message: str, asked: list[str] | None = None, shown: list[str] | None = None,
) -> list[str]:
    """Up to four next questions on THIS general topic, taken from the model's own questions.

    General answers hold no personal result, so a question must not claim one ("my ..."), name a report, ask Cura
    for medicines or doses, or drift to unrelated topics. Repeats of the question just asked, of earlier chips and of
    each other are dropped. Fewer than two good ones returns []: the caller then uses its template fallback."""
    out: list[str] = []
    seen = [*(asked or []), *(shown or []), message or ""]
    for raw in model_questions or []:
        q = re.sub(r"\s+", " ", (raw or "").strip())
        words = q.split()
        if not q.endswith("?") or len(words) < 3:
            continue
        if _UNSAFE.search(q) or _GENERIC.search(q) or _CURA_VOICE.search(q) or is_cross_source(q) or _SCORE_ATTRIBUTION.search(q):
            continue
        if re.search(r"\b(routine blood test|overall health|health checks?)\b", q, re.I) and not re.search(
            r"\b(routine blood test|overall health|health check)", message or "", re.I
        ):
            continue
        if any(seen_q and _near_duplicate(q, seen_q) for seen_q in [*seen, *out]):
            continue
        out.append(q)
        if len(out) == 4:
            break
    return out


def to_suggestions(questions: list[str], *, personal: bool = True) -> list[FollowUpSuggestion]:
    return [
        FollowUpSuggestion(
            text=q,
            category=f"journey_{stage_of(q) or 'next'}",
            requires_personal_context=personal,
            knowledge_scope="personal" if personal else "general",
            handling_path="CONTINUE_INTERPRETATION",
        )
        for q in questions
    ]


def document_followups(facts, *, message: str | None, count: int = 4) -> list[FollowUpSuggestion]:
    """Grounded follow-ups for an uploaded report, from its extracted values."""
    from app.contracts.blood import BloodMarker

    markers = []
    for fact in facts or []:
        if not isinstance(getattr(fact, "value", None), (int, float)):
            continue
        status = (getattr(fact, "status", "") or "").lower()
        flag = status if status in {"high", "low", "critical", "normal"} else "unknown"
        markers.append(BloodMarker(
            id=fact.canonical_code or fact.display_name, key=fact.canonical_code or fact.display_name.lower(),
            name=fact.display_name, value=float(fact.value), unit=fact.unit, flag=flag,
            reference_low=fact.reference_low, reference_high=fact.reference_high,
        ))
    if not markers:
        # Nothing could be read as a measurement: say what can be done next.
        return [
            item.model_copy(update={"source": "user_uploaded"})
            for item in to_suggestions(fallback_questions(FollowUpBrief(), count=count, current=message, kind="unreadable"))
        ]
    brief = build_brief(markers=markers)
    return [
        item.model_copy(update={"source": "user_uploaded"})
        for item in to_suggestions(select_followups(brief, current_question=message, count=count))
    ]
