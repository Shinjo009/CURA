"""Medical knowledge library, revision 2.3.

Loaded once. Screens and chat read this library directly. A row is not hidden
because of an old review status. The medical text is not rewritten here.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

LIBRARY = Path(__file__).resolve().parents[1] / "medical_content" / "library"
CONTENT_VERSION = "2.3"
REJECTED = "rejected"


def _load(relative: str):
    return json.loads((LIBRARY / relative).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def inventory() -> tuple[dict, ...]:
    return tuple(_load("inventory/master_biomarker_inventory.json"))


@lru_cache(maxsize=1)
def _identity_by_content_key() -> dict[str, str]:
    path = Path(__file__).resolve().parents[1] / "biomarkers" / "data" / "identity_extension_v2.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["content_key"]: item["canonical_id"] for item in data.get("entries") or []}


@lru_cache(maxsize=1)
def _biomarker_index() -> dict[str, dict]:
    from app.biomarkers.resolver import resolve_marker

    identities = _identity_by_content_key()
    rows = _load("content/biomarker_content.json")
    index: dict[str, dict] = {}
    for row in rows:
        marker_id = (row.get("biomarker_id") or "").strip() or identities.get(row.get("content_key") or "", "")
        if not marker_id:
            hit = resolve_marker(row.get("clinical_name") or "", None)
            if hit.canonical_id and hit.method in {"source_label", "source_group_label", "alias", "slug", "cura_key"}:
                marker_id = hit.canonical_id
        if marker_id:
            row = {**row, "biomarker_id": marker_id}
            index.setdefault(marker_id, row)
    return index


def biomarker_content() -> dict[str, dict]:
    path = LIBRARY / "content/biomarker_content.json"
    stamp = path.stat().st_mtime_ns
    if getattr(biomarker_content, "_stamp", None) != stamp:
        _biomarker_index.cache_clear()
        biomarker_content._stamp = stamp
    return _biomarker_index()


@lru_cache(maxsize=1)
def allergy_content() -> dict[str, dict]:
    identities = _identity_by_content_key()
    rows = _load("content/allergy_content.json")
    index = {}
    for row in rows:
        key = (row.get("biomarker_id") or "").strip() or identities.get(row.get("content_key") or "", "") or row.get("content_key")
        if key and not str(key).startswith("WB-"):
            index[key] = {**row, "biomarker_id": key if not str(key).startswith("WB-") else row.get("biomarker_id")}
        elif row.get("content_key"):
            index[row["content_key"]] = row
    return index


@lru_cache(maxsize=1)
def bio_ai_content() -> dict[str, dict]:
    """Canonical Bio-AI education. The file is an envelope, not a bare list."""

    payload = json.loads((LIBRARY / "content" / "bio_ai_risk_explanations.json").read_text(encoding="utf-8"))
    rows = payload.get("entries") if isinstance(payload, dict) else payload
    shared = payload.get("shared_bio_ai_info") if isinstance(payload, dict) else ""
    index = {}
    for row in rows or []:
        if row.get("risk_id"):
            index[row["risk_id"]] = {**row, "shared_bio_ai_info": shared or ""}
    return index


def content_risk_band(status: object) -> str | None:
    """Map a report label onto the library band. Unknown labels are not guessed."""

    from app.contracts.risk_status import risk_status_key

    key = risk_status_key(status)
    if key in {"healthy", "low", "normal", "mild"}:
        return "healthy"
    if key in {"increased", "elevated", "moderate", "medium"}:
        return "increased_risk"
    if key == "high":
        return "high_risk"
    if key in {"very high", "very_high"}:
        return "very_high_risk"
    return None


def user_facing_risk_name(code: str | None, fallback: str | None = None) -> str | None:
    """The library display name for an assessment. The canonical code stays internal."""
    row = bio_ai_content().get(code or "") or {}
    name = str(row.get("display_name") or "").strip()
    return name or fallback


def metabolic_age_comparison_key(direction: str | None) -> str | None:
    return {"lower": "below_actual_age", "equal": "equal_to_actual_age", "higher": "above_actual_age"}.get(direction or "")


@lru_cache(maxsize=1)
def relationships() -> tuple[dict, ...]:
    return tuple(_load("relationships/biomarker_relationships.json"))


def library_revision() -> str:
    """Stable fingerprint of the library files. Not a clinical approval."""

    import hashlib

    root = LIBRARY
    digest = hashlib.sha256()
    if root.is_dir():
        for path in sorted(root.rglob("*.json")):
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def eligible(row: dict | None) -> bool:
    """A library row is usable when it exists. Review status does not hide it."""

    if not row:
        return False
    return row.get("review_status") != REJECTED


def eligible_for_chat(row: dict | None) -> bool:
    """Chat may use any library row that is not rejected. The same rule applies in every environment;
    clinical approval is not a prerequisite. Personal statements still come only from member data."""
    return eligible(row)


def eligible_for_personal_interpretation(row: dict | None) -> bool:
    """Kept for callers that name the old rule. Same as eligible_for_chat."""
    return eligible_for_chat(row)


@lru_cache(maxsize=1)
def _verified_claims() -> frozenset[tuple[str, str, str]]:
    """(entry id, field, claim) for claims a source page was read for. High-stakes fields are gated on this."""
    try:
        data = json.loads((LIBRARY / "evidence" / "claim_evidence_map.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    return frozenset((c["id"], c["field"], c["claim"]) for c in data.get("claims") or [] if c.get("status") == "page_read_supports_claim")


def claim_verified(entry_id: str | None, field: str, claim: str) -> bool:
    return (entry_id or "", field, claim) in _verified_claims()


@lru_cache(maxsize=1)
def _opened_sources() -> dict[str, str]:
    """Titles of sources a reviewer opened. Proposed or unread sources are omitted."""
    try:
        rows = json.loads((LIBRARY / "evidence" / "content_sources.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    titles: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if not str(row.get("verification") or "").startswith("opened_and_read"):
            continue
        title = str(row.get("title") or "").strip()
        source_id = str(row.get("source_id") or "").strip()
        if source_id and title:
            titles[source_id] = title
    return titles


def verified_source_titles(entry_id: str | None, field: str, claim: str) -> list[str]:
    """Named references for one claim. Empty unless that claim was read against an opened source."""
    if not claim_verified(entry_id, field, claim):
        return []
    try:
        data = json.loads((LIBRARY / "evidence" / "claim_evidence_map.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    opened = _opened_sources()
    titles: list[str] = []
    for row in data.get("claims") or []:
        if row.get("status") != "page_read_supports_claim":
            continue
        if (row.get("id"), row.get("field"), row.get("claim")) != (entry_id or "", field, claim):
            continue
        for source_id in row.get("source_ids") or []:
            title = opened.get(str(source_id))
            if title and title not in titles:
                titles.append(title)
    return titles


def category_about(category_id: str | None) -> str:
    rows = {row.get("health_category"): row for row in _load("content/health_category_content.json")}
    row = rows.get(category_id or "")
    if not eligible(row):
        return ""
    body = row.get("what_happens_inside_my_body") or []
    return " ".join(str(part) for part in body if part) or row.get("short_description") or ""


def category_intro(category_id: str | None) -> str:
    """The one-line V2.3 short description, for overview cards. Full text stays on the detail screen."""
    rows = {row.get("health_category"): row for row in _load("content/health_category_content.json")}
    row = rows.get(category_id or "")
    return (row.get("short_description") or "").strip() if eligible(row) else ""


def _intent_of(text: str) -> str:
    if re.search(r"\b(eat|diet|food|foods|nutrition|meal|meals)\b", text):
        return "nutrition"
    if re.search(r"\b(why|cause|causes|reason|reasons|explain why|what could|how come)\b", text):
        return "possible_causes"
    if re.search(r"\b(relate|related|relationship|connected|connection|link|linked|together|compare|affect|affects)\b", text):
        return "relationship"
    if re.search(r"\b(what does|mean|means|results?|meaning|explain|my report|my score|my level)\b", text):
        return "interpretation"
    return "definition"


def _clean_lines(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [str(v).strip() for v in value or [] if str(v).strip()]


_RISK_CODES = {
    "thyroid_health": "thyroid",
    "diabetes": "type_2_diabetes",
    "cholesterol_imbalance": "dyslipidemia",
    "high_blood_pressure": "hypertension",
    "heart_health": "cardiac_health",
    "fatty_liver": "nafld",
}


def canonical_key(key: str | None) -> str | None:
    """The library id for a CURA key ("hdl" becomes "hdl_cholesterol_direct"), or the key itself."""
    if not key:
        return key
    key = _RISK_CODES.get(key, key)
    if key in biomarker_content() or key in bio_ai_content():
        return key
    try:
        from app.biomarkers.resolver import resolve_marker

        hit = resolve_marker(key)
        return hit.canonical_id if hit.canonical_id and hit.canonical_id in biomarker_content() else key
    except Exception:  # noqa: BLE001 - a missing identity leaves the key as it was
        return key


def _factor_lines(row: dict, limit: int = 4, *, everyday: bool = False) -> list[str]:
    """Factors with how each one acts, when the library explains them; names alone otherwise."""
    explained = [f"{x.get('factor')}: {x.get('how_it_acts')}" for x in row.get("factor_explanations") or [] if x.get("factor") and x.get("how_it_acts")]

    def _rank(line: str) -> int:
        low = line.lower()
        if any(word in low for word in ("falsely", "too high", "too low", "false")):
            return 0
        if any(word in low for word in (
            "food", "diet", "meal", "activity", "exercise", "sleep", "weight", "alcohol",
            "medicine", "tablet", "metformin", "sunlight", "sun ", "period", "bleeding", "blood loss",
        )):
            return 1
        return 2

    explained.sort(key=_rank)
    if everyday:
        explained = [
            line for line in explained
            if _rank(line) <= 1 or any(word in line.lower() for word in ("trait", "inherited"))
        ]
    chosen = explained[:limit]
    if chosen or everyday:
        return chosen
    return _clean_lines(row.get("possible_influencing_factors") or row.get("influencing_factors"))


# Token budget for curated knowledge, by question type. A definition needs little; a personal explanation
# that spans several results gets more. Estimates use about four characters per token.
BASE_BUDGET = {"definition": 220, "body": 380, "interpretation": 520, "possible_causes": 520, "relationship": 520,
               "nutrition": 620, "improvement": 560}
PER_EXTRA_RESULT = 200
MAX_BUDGET = 1600
_HOW_BODY = re.compile(r"\b(how does|how do|what does .* do|work|works|role|function|in my body|in the body)\b")
_IMPROVE = re.compile(
    r"\b(improve|lower my|raise my|reduce|bring (it )?down|what can i do|what should i do|how can i)\b"
)
_FACTORS = re.compile(r"\b(why|cause|causes|factor|factors|affect|affects|influenc)\b")
_SCALE = re.compile(r"\b(scale|bands|categories|what counts as|difference between)\b")
_BROAD = re.compile(r"\b(my results|my report|overall|everything|whole report|all my|summary|summar)\b")


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _named_spans(row: dict) -> list[str]:
    names = [row.get("display_name"), row.get("clinical_name"), *(row.get("aliases") or [])]
    spans = []
    for name in names:
        if not name:
            continue
        base = str(name).lower().split(" (")[0].strip()
        if len(base) >= 3:
            spans.append(base)
    return spans


def _claimed_result_side(text: str, row: dict | None) -> str:
    """A word such as high inside an assessment name is the condition, not a claimed result.

    The side counts only when the person is talking about their score, risk or result.
    """
    scrubbed = text or ""
    extra = [row.get("definition_question") if row else None, row.get("diagnosis_question") if row else None]
    for span in [*_named_spans(row or {}), *[str(item) for item in extra if item]]:
        scrubbed = re.sub(rf"\b{re.escape(span.lower())}\b", " ", scrubbed)
    match = re.search(
        r"\b(?:score|risk|result|level|reading)\s+(?:is\s+|was\s+)?(high|low|elevated|raised)\b"
        r"|\b(high|low|elevated|raised)\s+(?:score|risk|result|level|reading)\b"
        r"|\b(?:is|was)\s+(high|low|elevated|raised)\b"
        r"|\bwhy\b[^.?]{0,48}\b(high|low|elevated|raised)\b",
        scrubbed,
    )
    if not match:
        return ""
    word = next(group for group in match.groups() if group)
    return "low" if word == "low" else "high"


def _mentioned(row: dict, key: str, text: str) -> bool:
    names = [row.get("display_name"), row.get("clinical_name"), key.replace("_", " ")] + list(row.get("aliases") or [])
    for name in names:
        if not name:
            continue
        base = str(name).lower().split(" (")[0].strip()
        short = re.search(r"\(([^)]+)\)", str(name))
        for token in filter(None, [base, short.group(1).lower() if short else None]):
            if len(token) >= 3 and re.search(rf"\b{re.escape(token)}\b", text):
                return True
    return False


_PERSONAL = re.compile(r"\b(my|mine|me|i|i'm|i've)\b")
_ABOUT_TEST = re.compile(r"\bwhat (?:does|do) .+? (?:measure|measures|show|shows|test|tests|check|checks|do|does)\b")


def question_mode(text: str) -> str:
    if not re.search(r"\bwhat (?:is|are)\b", text or "") and re.search(
        r"\b(habit|habits|lifestyle|sleep|smoking|exercise|food|diet)\b", text or ""
    ):
        return "improvement"
    if not _PERSONAL.search(text) and _ABOUT_TEST.search(text):
        # "What does HbA1c measure?" asks about the test, not a result.
        return "body" if re.search(r"\b(do|does)\??$", text.strip()) else "definition"
    mode = _intent_of(text)
    if mode in {"definition", "interpretation"} and _IMPROVE.search(text):
        return "improvement"
    if mode == "definition" and _HOW_BODY.search(text):
        return "body"
    return mode


def passage_budget(mode: str, extra_results: int, broad: bool) -> int:
    budget = BASE_BUDGET.get(mode, 400) + PER_EXTRA_RESULT * max(0, extra_results)
    if broad:
        budget += 300
    return min(budget, MAX_BUDGET)


_ORGAN_WORDS = {
    "liver_health": r"liver",
    "kidney_urinary": r"kidneys?|urinary|bladder",
    "heart_circulation": r"heart|arter(?:y|ies)|circulation|blood vessels?",
    "thyroid_health": r"thyroid",
    "blood_sugar_metabolism": r"blood sugar|insulin|metabolism|pancreas",
    "bone_mineral": r"bones?",
    "immunity_inflammation": r"immune system|immunity|inflammation",
    "hormonal_health": r"hormones?|periods?|menstrual|ovar(?:y|ies)|testes",
    "vitamins_nutrition": r"vitamins?|minerals?|nutrients?",
    "blood_iron": r"bone marrow|red (?:blood )?cells|blood cells|anaemia|anemia",
    "sleep_recovery": r"sleep",
    "allergy": r"allerg(?:y|ies|ic)",
}


def categories_named(text: str) -> list[dict]:
    """Health categories whose organ or system the message names, for questions such as "How does the liver work?"."""
    rows = {row.get("health_category"): row for row in _load("content/health_category_content.json")}
    out = []
    for category, pattern in _ORGAN_WORDS.items():
        row = rows.get(category)
        if row and eligible(row) and re.search(rf"\b(?:{pattern})\b", text):
            out.append(row)
    return out[:2]


def chat_passages(message: str, keys: list[str], sides: dict[str, str] | None = None) -> list[str]:
    """Relevant V2.3 knowledge for this question, ranked and cut to a budget that fits its complexity.

    Never the whole library and never every field of an entry: each question type pulls the fields that
    help answer it, results the person asked about or that are outside their range come first, and
    threshold notes are used only where a source page supports them."""

    text = (message or "").lower()
    mode = question_mode(text)
    detailed = bool(re.search(r"\b(in detail|mechanism|anaemia|anemia|intrinsic|pernicious|homocysteine|methylmalonic)\b", text))
    everyday_cause = mode == "possible_causes" and not detailed
    broad = bool(_BROAD.search(text))
    side = ""
    sides = sides or {}
    candidates: list[tuple[float, int, str]] = []  # (priority, order, line)
    seen: set[str] = set()

    def add(priority: float, label: str, parts: list[str]) -> None:
        fresh = []
        for part in parts:
            k = " ".join(part.lower().split()).rstrip(".")
            if k and k not in seen:
                seen.add(k)
                fresh.append(part.rstrip("."))
        if fresh:
            candidates.append((priority, len(candidates), f"{label}: " + ". ".join(fresh) + "."))

    keys = [canonical_key(k) for k in keys if k]
    used_keys: list[str] = []
    shared_line = ""
    if not keys or mode == "body":
        for category in categories_named(text):
            name = category.get("display_name") or category["health_category"]
            add(96, f"{name}, how it works", _clean_lines(category.get("what_happens_inside_my_body"))[:4])
            add(70, f"{name}, why it matters", _clean_lines(category.get("why_it_matters"))[:2])
            if mode in {"improvement", "nutrition"} or _IMPROVE.search(text):
                add(85, f"{name}, keeping it healthy", _clean_lines(category.get("keeping_healthy"))[:2])
                add(72, f"{name}, lowering modifiable risk", _clean_lines(category.get("lowering_risk"))[:2])
            add(50, f"{name}, a common misunderstanding", _clean_lines(category.get("common_misconceptions"))[:1])
    for position, key in enumerate(keys):
        risk = bio_ai_content().get(key)
        row = entry_for(key) or (risk if eligible(risk) else None)
        if not eligible_for_chat(row):
            continue
        primary = position == 0
        actual = sides.get(key)
        relevant = primary or _mentioned(row, key, text) or (actual in {"high", "low"} and (broad or mode in {"nutrition", "improvement"}))
        if not relevant:
            continue  # related results still contribute through the relationship lines
        used_keys.append(key)
        weight = 1.0 if (primary or broad) else 0.7
        name = row.get("display_name") or row.get("clinical_name") or key
        explanations = row.get("result_explanations") or {}
        limits = _clean_lines(row.get("clinical_limitations"))
        is_risk = risk is not None and row is risk
        if primary:
            side = _claimed_result_side(text, row)
        state = (side if primary else "") or actual or ""

        if primary and actual == "normal" and mode in {"improvement", "nutrition"} and re.search(
            r"\b(?:improv\w*|raise|lower|fix|better)\b", text
        ):
            add(100, f"{name}, premise check", [
                "The latest result is inside the range on the report. This is encouraging. Focus on keeping it there rather than correcting it.",
            ])
        if primary and side and actual and actual != side and mode in {"possible_causes", "interpretation", "nutrition", "improvement"}:
            note = (f"The latest result is inside the range on the report, so an explanation for a {side} result does not describe it"
                    if actual == "normal" else f"The latest result is {actual} on the report, not {side}")
            add(100, f"{name}, premise check", [note])
            state = actual

        if mode in {"definition", "body"}:
            body = _clean_lines(row.get("what_happens_inside_my_body"))
            add(95 * weight, name, _clean_lines(row.get("short_description")) + body[: (4 if mode == "body" else 2)])
            if mode == "body":
                add(60 * weight, f"{name}, why it matters", _clean_lines(row.get("why_this_test_matters") or row.get("why_it_matters"))[:1])
        else:
            add(70 * weight, name, _clean_lines(row.get("short_description")))
            if is_risk and mode in {"interpretation", "possible_causes"}:
                add(84 * weight, f"{name}, what happens in the body", _clean_lines(row.get("what_happens_inside_my_body"))[:3])

        if is_risk and key != "metabolic_age" and row.get("shared_bio_ai_info"):
            shared_line = str(row["shared_bio_ai_info"]).strip()
        if is_risk and key == "metabolic_age":
            direction = actual if actual in {"lower", "equal", "higher"} else None
            comparison = (row.get("age_comparison_interpretation") or {}).get(metabolic_age_comparison_key(direction) or "")
            if comparison:
                add(90 * weight, f"{name}, age comparison", _clean_lines(comparison)[:2])
            add(80, "MetSights inputs, not a formula", _clean_lines(row.get("product_inputs"))[:1])
            limits = _clean_lines(row.get("clinical_limitations"))
            if limits:
                add(70, f"{name}, limits", limits[:1])
        elif is_risk and mode != "definition":
            bands = row.get("risk_band_interpretation") or {}
            if _SCALE.search(text):
                for label, band_text in bands.items():
                    add(80 * weight, f"{name}, {label.replace('_', ' ')}", _clean_lines(band_text)[:1])
            else:
                band = content_risk_band(actual) if actual else None
                band_text = bands.get(band) if band else None
                if band_text:
                    add(90 * weight, f"{name}, reported risk band", _clean_lines(band_text)[:1])
                elif actual and not band:
                    add(90 * weight, f"{name}, reported label", [
                        f"The report label is {actual}. It is not one of the explained risk bands, so no band explanation is added.",
                    ])
            if mode in {"interpretation", "body", "possible_causes"}:
                add(88 * weight, f"{name}, what the assessment means", _clean_lines(row.get("risk_meaning"))[:2])
            if mode in {"possible_causes", "relationship"} or _FACTORS.search(text):
                note = row.get("influencing_factors_note")
                if note:
                    add(86 * weight, f"{name}, these factors are not a score breakdown", _clean_lines(note)[:1])
                linked = []
                for item in row.get("relevant_biomarker_context") or []:
                    reason = str(item.get("reason") or "").strip()
                    if not reason:
                        continue
                    if item.get("model_contributor_confirmed") is False:
                        reason = reason.rstrip(".") + ". This blood test is not a confirmed input to this person's score"
                    linked.append(reason)
                if linked:
                    add(87 * weight, f"{name}, related blood tests, not a direct measurement", linked[:4])
            question = str(row.get("diagnosis_question") or "").strip()
            if question and mode in {"interpretation", "possible_causes"}:
                add(60 * weight, f"{name}, what this does not confirm", [question] + _clean_lines(row.get("clinical_limitations"))[:1])
        if state and mode != "definition" and not everyday_cause:
            label = "an in-range" if state == "normal" else f"a {state}"
            add(92 * weight, f"{name}, what {label} result may reflect", _clean_lines(explanations.get(state)))

        if mode in {"possible_causes", "nutrition"}:
            add(85 * weight, f"{name}, how influencing factors act", _factor_lines(row, 4, everyday=everyday_cause))
        elif mode in {"interpretation", "improvement"}:
            add(55 * weight, f"{name}, how influencing factors act", _factor_lines(row, 4))

        if mode in {"nutrition", "improvement"}:
            boost = 1.0 if mode in {"nutrition", "improvement"} else 0.75
            if state == "normal" or not state:
                add(80 * weight * boost, f"{name}, keeping it healthy", _clean_lines(row.get("keeping_healthy"))[:2])
            else:
                add(80 * weight * boost, f"{name}, everyday steps that may help", _clean_lines(row.get("everyday_support"))[:3])
            add(62 * weight * boost, f"{name}, lowering modifiable risk", _clean_lines(row.get("lowering_risk"))[:2])

        if mode in {"interpretation", "possible_causes", "improvement"} and not is_risk:
            note = row.get("reference_range_note")
            if note and claim_verified(row.get("content_key"), "reference_range_note", note):
                titles = verified_source_titles(row.get("content_key"), "reference_range_note", note)
                cited = f" Named source: {'; '.join(titles)}." if titles else ""
                add(78 * weight, f"{name}, lab range and clinical thresholds", [note + cited])
            if not everyday_cause:
                add(50 * weight, f"{name}, a common misunderstanding", _clean_lines(row.get("common_misconceptions"))[:1])
                add(58 * weight, f"{name}, limits", limits[:1])
            if state in {"high", "low"}:
                add(48 * weight, f"{name}, when to see a doctor", _clean_lines(row.get("when_to_seek_medical_advice"))[:1])

    if used_keys and (mode in {"possible_causes", "relationship", "interpretation"} or len(used_keys) > 1):
        used = set(used_keys)
        added = 0
        for rel in sorted(relationships(), key=lambda r: 0 if r.get("priority") == "primary" else 1):
            if added >= (5 if mode == "relationship" else 3):
                break
            if not eligible_for_chat(rel) or (
                mode not in (rel.get("retrieve_when") or []) and mode != "possible_causes" and len(used_keys) < 2
            ):
                continue
            left, right = _endpoint(rel, "source"), _endpoint(rel, "related")
            both = left in used and right in used
            other = right if left == used_keys[0] else left if right == used_keys[0] else (right if both else None)
            if other and rel.get("user_explanation"):
                priority = 90 if (mode == "relationship" or both) else 65
                add(priority, f"Relationship with {other.replace('_', ' ')}", [rel["user_explanation"]] + _clean_lines(rel.get("reading_together")) + _clean_lines(rel.get("clinical_limitations"))[:1])
                added += 1

    if shared_line:
        add(72, "What a Bio-AI score means", [shared_line])

    budget = passage_budget(mode, len(used_keys) - 1, broad)
    chosen, spent = [], 0
    for priority, order, line in sorted(candidates, key=lambda c: (-c[0], c[1])):
        cost = _tokens(line)
        if spent + cost > budget and chosen:
            continue
        chosen.append((order, line))
        spent += cost
    # Keep the reading order the passages were built in, so each result's lines stay together.
    return [line for _, line in sorted(chosen)]


def entry_for(biomarker_id: str | None) -> dict | None:
    row = biomarker_content().get(biomarker_id or "")
    if eligible(row):
        return row
    return None


def invalidate() -> None:
    inventory.cache_clear()
    _biomarker_index.cache_clear()
    biomarker_content._stamp = None
    allergy_content.cache_clear()
    bio_ai_content.cache_clear()
    relationships.cache_clear()
    _verified_claims.cache_clear()


def _endpoint(row: dict, side: str) -> str | None:
    marker = row.get(f"{side}_biomarker_id")
    if marker:
        return marker
    key = row.get(f"{side}_content_key")
    if not key:
        return None
    for entry in biomarker_content().values():
        if entry.get("content_key") == key and entry.get("biomarker_id"):
            return entry["biomarker_id"]
    return None


def related_ids(biomarker_id: str, present: set[str] | None = None) -> list[str]:
    """One hop. When present is set, only biomarkers on this person's report."""

    biomarker_id = canonical_key(biomarker_id) or biomarker_id
    found: list[str] = []
    for row in relationships():
        if not eligible(row):
            continue
        left = _endpoint(row, "source")
        right = _endpoint(row, "related")
        other = right if left == biomarker_id else left if right == biomarker_id else None
        if not other or other in found:
            continue
        if present is not None and other not in present:
            continue
        found.append(other)
    return found


def lifestyle_personalisation_enabled() -> bool:
    """Staging question ids are not production keys. Keep this off."""

    return False
