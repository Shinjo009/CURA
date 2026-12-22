"""Canonical lab-parameter aliases for routing and retrieval. Not an answer dictionary."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class LabParameter:
    key: str
    display_name: str
    aliases: tuple[str, ...]
    family: str
    units: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()


# Longer aliases must be listed first within each parameter.
PARAMETERS: tuple[LabParameter, ...] = (
    LabParameter(
        "fasting_blood_glucose",
        "Fasting Blood Sugar Glucose",
        (
            "fasting blood sugar glucose",
            "fasting blood glucose",
            "fasting blood sugar",
            "fasting glucose",
            "fasting sugar",
            "fbs",
        ),
        "glucose",
    ),
    LabParameter(
        "postprandial_glucose",
        "Postprandial Glucose",
        (
            "post prandial blood glucose",
            "post prandial blood sugar",
            "postprandial blood sugar",
            "post prandial glucose",
            "postprandial glucose",
            "post prandial sugar",
            "pp blood sugar",
            "pp glucose",
            "ppbs",
        ),
        "glucose",
    ),
    LabParameter(
        "glucose",
        "Glucose",
        (
            "blood glucose",
            "blood sugar",
            "sugar level",
            "glucose level",
            "glucose",
            "sugar",
        ),
        "glucose",
    ),
    LabParameter("hba1c", "HbA1c", ("hba1c", "hb a1c", "a1c", "glycated hemoglobin", "glycosylated hemoglobin"), "hba1c"),
    LabParameter(
        "absolute_basophils_count",
        "Absolute Basophils Count",
        ("absolute basophils count", "absolute basophil count", "basophils count", "basophil count"),
        "cbc",
    ),
    LabParameter(
        "hemoglobin",
        "Hemoglobin",
        (
            "haemoglobin (hb)",
            "haemoglobin hb",
            "hemoglobin hb",
            "hemoglobin blood",
            "haemoglobin blood",
            "haemoglobin",
            "hemoglobin",
            "hgb",
            "hb",
        ),
        "hemoglobin",
    ),
    LabParameter(
        "fasting_insulin",
        "Fasting insulin",
        ("fasting insulin", "fasting serum insulin", "serum insulin", "insulin fasting"),
        "insulin",
    ),
    LabParameter("magnesium", "Magnesium", ("serum magnesium", "magnesium", "mg level"), "mineral"),
    LabParameter("calcium", "Calcium", ("total calcium serum", "serum calcium", "total calcium", "calcium"), "mineral"),
    LabParameter("mcv", "MCV", ("mean corpuscular volume", "mean corp volume", "mcv"), "cbc"),
    LabParameter(
        "mch",
        "MCH",
        ("mean corpuscular hemoglobin", "mean corp hb", "mean corp haemoglobin", "mch"),
        "cbc",
    ),
    LabParameter("mchc", "MCHC", ("mean corpuscular hemoglobin concentration", "mchc"), "cbc"),
    LabParameter("rbc", "RBC", ("red blood cell count", "red blood cells", "rbc"), "cbc"),
    LabParameter(
        "wbc",
        "WBC",
        ("total leukocyte count", "total leucocyte count", "white blood cell count", "white blood cells", "tlc", "wbc"),
        "cbc",
    ),
    LabParameter("platelets", "Platelets", ("platelet count", "platelets", "plt"), "cbc"),
    LabParameter(
        "hematocrit",
        "Hematocrit",
        ("packed cell volume", "haematocrit", "hematocrit", "pcv", "hct"),
        "cbc",
    ),
    LabParameter("iron", "Iron", ("iron serum", "serum iron", "iron"), "iron"),
    LabParameter("tibc", "TIBC", ("total iron binding capacity", "tibc"), "iron"),
    LabParameter("transferrin", "Transferrin", ("transferrin saturation", "transferrin"), "iron"),
    LabParameter(
        "cholesterol",
        "Cholesterol",
        ("total cholesterol", "serum cholesterol", "cholesterol"),
        "cholesterol",
    ),
    LabParameter(
        "ldl",
        "LDL cholesterol",
        (
            "low density lipoprotein cholesterol",
            "low density lipoprotein",
            "serum ldl cholesterol",
            "ldl cholesterol calculated",
            "ldl cholesterol - direct",
            "ldl cholesterol direct",
            "ldl cholesterol",
            "serum ldl",
            "ldl-c",
            "ldl",
        ),
        "lipid",
    ),
    LabParameter(
        "non_hdl",
        "Non-HDL cholesterol",
        ("non-hdl cholesterol", "non hdl cholesterol", "non-hdl", "non hdl"),
        "lipid",
    ),
    LabParameter(
        "hdl",
        "HDL cholesterol",
        (
            "high density lipoprotein cholesterol",
            "high density lipoprotein",
            "serum hdl cholesterol",
            "hdl cholesterol - direct",
            "hdl cholesterol direct",
            "hdl cholesterol",
            "serum hdl-c",
            "serum hdl",
            "hdl-c",
            "hdl",
        ),
        "lipid",
    ),
    LabParameter("triglycerides", "Triglycerides", ("triglycerides", "triglyceride", "tg"), "lipid"),
    LabParameter(
        "lipid_profile",
        "Lipid profile",
        ("lipid profile", "lipid panel", "lipid studies"),
        "lipid_panel",
    ),
    LabParameter(
        "cbc_panel",
        "Complete blood count",
        ("complete blood count", "full blood count", "cbc"),
        "cbc",
    ),
    LabParameter(
        "iron_studies",
        "Iron studies",
        ("iron studies", "iron profile", "iron panel"),
        "iron",
    ),
    LabParameter(
        "vldl",
        "VLDL cholesterol",
        (
            "very low density lipoprotein cholesterol",
            "very low density lipoprotein",
            "vldl cholesterol",
            "vldl cholestrol",
            "vldl",
        ),
        "lipid",
    ),
    LabParameter(
        "phosphorus",
        "Phosphorus",
        ("phosphorus inorganic", "inorganic phosphorus", "serum phosphorus", "phosphorus"),
        "mineral",
    ),
    LabParameter("homocysteine", "Homocysteine", ("homocysteine", "homocystine"), "metabolic"),
    LabParameter(
        "kidney_function",
        "Kidney function",
        (
            "kidney function test",
            "kidney function",
            "renal function test",
            "renal function",
            "kft",
            "rft",
            "kidney results",
            "kidney result",
            "kidney markers",
            "kidney marker",
            "renal markers",
            "kidney panel",
            "kidney health",
            "kidneys",
            "kidney",
        ),
        "kidney",
    ),
    LabParameter(
        "thyroid_function",
        "Thyroid function",
        (
            "thyroid function test",
            "thyroid tests",
            "thyroid test",
            "thyroid function",
            "thyroid hormones",
            "thyroid results",
            "thyroid result",
            "thyroid panel",
            "thyroid labs",
            "thyroid lab",
            "thyroid markers",
            "thyroid marker",
            "thyroid health",
        ),
        "thyroid_labs",
    ),
    LabParameter(
        "liver_function",
        "Liver function",
        ("liver function", "liver results", "liver result", "lft", "liver panel"),
        "liver",
    ),
    LabParameter(
        "creatinine",
        "Creatinine",
        ("serum creatinine", "creatinine", "creat"),
        "kidney",
    ),
    LabParameter(
        "egfr_cystatin",
        "eGFR (cystatin C)",
        ("egfr cystatin c", "cystatin c egfr", "egfr cystatin", "cystatin c based egfr"),
        "kidney",
    ),
    LabParameter(
        "egfr",
        "eGFR",
        ("estimated glomerular filtration rate", "estimated gfr", "gfr estimated", "egfr", "e-gfr", "gfr"),
        "kidney",
    ),
    # Urea and BUN are different measurements (urea is about 2.14 x BUN in mg/dL): never
    # merged, never converted. Each question reads the marker the report actually names.
    LabParameter("urea", "Urea", ("blood urea", "serum urea", "urea"), "kidney"),
    LabParameter(
        "bun",
        "Blood Urea Nitrogen (BUN)",
        ("blood urea nitrogen", "bun urea nitrogen", "urea nitrogen", "bun"),
        "kidney",
    ),
    LabParameter("uric_acid", "Uric Acid", ("uric acid",), "kidney"),
    LabParameter(
        "sodium",
        "Sodium",
        ("serum sodium", "sodium", "na+", "na"),
        "electrolyte",
    ),
    LabParameter(
        "chloride",
        "Chloride",
        ("serum chloride", "chlorides", "chloride", "cl-", "cl"),
        "electrolyte",
    ),
    LabParameter(
        "potassium",
        "Potassium",
        ("serum potassium", "potassium", "k+"),
        "electrolyte",
    ),
    LabParameter(
        "tsh",
        "TSH",
        ("thyroid-stimulating hormone", "thyroid stimulating hormone (tsh)", "thyroid stimulating hormone", "tsh ultrasensitive", "tsh"),
        "thyroid_labs",
    ),
    LabParameter("t3", "T3", ("free t3", "serum t3", "total t3", "ft3", "t3"), "thyroid_labs"),
    LabParameter("free_t4", "Free T4", ("free t4", "free thyroxine", "ft4"), "thyroid_labs"),
    LabParameter("t4", "T4", ("total t4", "serum t4", "thyroxine", "t4"), "thyroid_labs"),
    LabParameter(
        "vitamin_d",
        "Vitamin D",
        (
            "25 hydroxy vitamin d",
            "25-oh vitamin d",
            "vitamin d 25 hydroxy",
            "vitamin d total",
            "vitamin d",
            "vit d",
            "25 oh",
            "25-oh",
        ),
        "vitamin",
    ),
    LabParameter("vitamin_b12", "Vitamin B12", ("vitamin b12", "vit b12", "b12"), "vitamin"),
    LabParameter("ferritin", "Ferritin", ("ferritin",), "iron"),
    LabParameter("esr", "ESR", ("erythrocyte sedimentation", "esr"), "inflammation"),
    LabParameter(
        "crp",
        "CRP",
        ("hs-crp", "hs crp", "hscrp", "c-reactive protein", "c reactive protein", "crp"),
        "inflammation",
    ),
    LabParameter("globulin", "Globulin", ("serum globulin", "globulin"), "liver"),
    LabParameter(
        "alkaline_phosphatase",
        "Alkaline Phosphatase",
        ("alkaline phosphatase", "alp"),
        "liver",
    ),
    LabParameter(
        "absolute_eosinophil_count",
        "Absolute Eosinophil Count",
        ("absolute eosinophil count (aec)", "absolute eosinophil count", "absolute eosinophils", "aec"),
        "cbc",
    ),
    LabParameter(
        "absolute_neutrophil_count",
        "Absolute Neutrophil Count",
        ("absolute neutrophil count", "absolute neutrophils", "anc"),
        "cbc",
    ),
    LabParameter("alt", "ALT", ("sgpt (alt)", "sgpt alt", "alanine aminotransferase", "sgpt", "alt"), "liver"),
    LabParameter("ast", "AST", ("sgot (ast)", "sgot ast", "aspartate aminotransferase", "sgot", "ast"), "liver"),
    LabParameter(
        "blood_pressure",
        "Blood pressure",
        ("blood pressure",),
        "blood_pressure",
    ),
    LabParameter(
        "bilirubin",
        "Bilirubin",
        ("serum bilirubin total", "bilirubin total", "total bilirubin", "serum bilirubin", "bilirubin"),
        "liver",
    ),
    LabParameter("albumin", "Albumin", ("serum albumin", "albumin"), "liver"),
    LabParameter(
        "ggt",
        "GGTP",
        ("ggtp", "ggt", "gamma gt", "gamma-glutamyl", "ggpt"),
        "liver",
    ),
    LabParameter(
        "proteins_serum",
        "Proteins Serum",
        ("proteins serum", "protein serum", "serum proteins", "total protein", "serum protein"),
        "liver",
    ),
    LabParameter(
        "systolic",
        "Systolic pressure",
        ("systolic pressure", "systolic bp", "sbp", "systolic"),
        "blood_pressure",
    ),
    LabParameter(
        "diastolic",
        "Diastolic pressure",
        ("diastolic pressure", "diastolic bp", "dbp", "diastolic"),
        "blood_pressure",
    ),
    LabParameter("mentzer", "Mentzer index", ("mentzer index", "mentzer"), "derived"),
    LabParameter("bmi", "BMI", ("body mass index", "bmi"), "derived"),
    LabParameter("waist", "Waist circumference", ("waist circumference", "waist"), "derived"),
)

DERIVED_ENTITY_KEYS = frozenset({"mentzer", "bmi", "waist"})

FAMILY_MEMBERS = {
    "glucose": ("fasting_blood_glucose", "postprandial_glucose", "glucose"),
    "cholesterol": ("ldl", "hdl", "cholesterol", "triglycerides"),
    "blood_pressure": ("systolic", "diastolic"),
    "kidney": ("creatinine", "egfr", "egfr_cystatin", "urea", "bun", "uric_acid"),
    "electrolyte": ("sodium", "chloride", "potassium"),
    "thyroid_labs": ("tsh", "t3", "t4", "free_t4"),
    "liver": ("alt", "ast", "bilirubin"),
    "cbc": ("hemoglobin", "mcv", "mch", "mchc", "rbc", "wbc", "platelets", "hematocrit"),
    "lipid_panel": ("ldl", "hdl", "cholesterol", "triglycerides", "vldl"),
    "iron": ("iron", "ferritin", "tibc", "transferrin"),
}

FAMILY_QUERY_KEYS = {
    "kidney_function",
    "thyroid_function",
    "liver_function",
    "blood_pressure",
    "lipid_profile",
    "cbc_panel",
    "iron_studies",
}
FAMILY_UNITS = {
    "glucose": ("mg/dL", "mmol/L"),
    "hba1c": ("%",),
    "hemoglobin": ("g/dL", "g/L"),
    "insulin": ("µIU/mL", "mIU/L"),
    "mineral": ("mg/dL", "mmol/L"),
    "cbc": ("10^3/µL", "10^6/µL", "%", "fL", "pg"),
    "iron": ("µg/dL", "ng/mL", "%"),
    "cholesterol": ("mg/dL", "mmol/L"),
    "lipid": ("mg/dL", "mmol/L"),
    "lipid_panel": ("mg/dL", "mmol/L"),
    "kidney": ("mg/dL", "mL/min/1.73m2"),
    "electrolyte": ("mmol/L", "mEq/L"),
    "thyroid_labs": ("µIU/mL", "pg/mL", "ng/dL", "ng/mL"),
    "vitamin": ("ng/mL", "pg/mL", "nmol/L"),
    "inflammation": ("mm/hr", "mg/L"),
    "liver": ("U/L", "mg/dL", "g/dL"),
    "blood_pressure": ("mmHg",),
    "derived": (),
}
FAMILY_DOMAINS = {
    "glucose": ("glycemic_health",),
    "hba1c": ("glycemic_health",),
    "hemoglobin": ("hematology",),
    "insulin": ("glycemic_health",),
    "mineral": ("metabolic_health",),
    "cbc": ("hematology",),
    "iron": ("iron_health",),
    "cholesterol": ("lipid_health",),
    "lipid": ("lipid_health",),
    "kidney": ("kidney_health",),
    "electrolyte": ("kidney_health",),
    "thyroid_labs": ("thyroid_health",),
    "vitamin": ("micronutrient_health",),
    "inflammation": ("inflammation",),
    "liver": ("liver_health",),
    "blood_pressure": ("blood_pressure_health",),
}
_SLUG_ALIASES = {
    "serum_creatinine": "creatinine",
    "creatinine": "creatinine",
    "free_t3": "t3",
    "serum_t3": "t3",
    "total_t3": "t3",
    "ft3": "t3",
    "t3": "t3",
    "free_t4": "free_t4",
    "serum_t4": "t4",
    "total_t4": "t4",
    "ft4": "free_t4",
    "t4": "t4",
    "thyroid_stimulating_hormone": "tsh",
    "thyroid_stimulating_hormone_tsh": "tsh",
    "tsh": "tsh",
    "ggpt_value": "ggt",
    "ggpt": "ggt",
    "ggtp": "ggt",
    "ggt": "ggt",
    "proteins_serum": "proteins_serum",
    "serum_proteins": "proteins_serum",
    "total_protein": "proteins_serum",
    "sgpt": "alt",
    "sgpt_alt": "alt",
    "alanine_aminotransferase": "alt",
    "alt": "alt",
    "sgot": "ast",
    "sgot_ast": "ast",
    "aspartate_aminotransferase": "ast",
    "ast": "ast",
    "estimated_gfr": "egfr",
    "e_gfr": "egfr",
    "egfr": "egfr",
    "gfr": "egfr",
    "blood_urea_nitrogen": "bun",
    "bun_urea_nitrogen": "bun",
    "urea_nitrogen": "bun",
    "blood_urea": "urea",
    "bun": "bun",
    "serum_sodium": "sodium",
    "na": "sodium",
    "serum_chloride": "chloride",
    "cl": "chloride",
    "serum_potassium": "potassium",
    "haemoglobin": "hemoglobin",
    "haemoglobin_hb": "hemoglobin",
    "hemoglobin_hb": "hemoglobin",
    "hb": "hemoglobin",
    "hgb": "hemoglobin",
    "serum_albumin": "albumin",
    "albumin": "albumin",
    "bilirubin_total": "bilirubin",
    "serum_bilirubin_total": "bilirubin",
    "serum_bilirubin": "bilirubin",
    "total_bilirubin": "bilirubin",
    "iron_serum": "iron",
    "pcv": "hematocrit",
    "hct": "hematocrit",
    "haematocrit": "hematocrit",
    "hematocrit": "hematocrit",
    "platelet_count": "platelets",
    "plt": "platelets",
    "tlc": "wbc",
    "total_leukocyte_count": "wbc",
    "total_leucocyte_count": "wbc",
    "hba1c_glycosylated_hemoglobin": "hba1c",
    "fasting_insulin": "fasting_insulin",
    "serum_insulin": "fasting_insulin",
    "serum_magnesium": "magnesium",
    "serum_iron": "iron",
    "transferrin_saturation": "transferrin",
    "vitamin_d_total_25_hydroxy": "vitamin_d",
    "vitamin_d_total": "vitamin_d",
    "25_hydroxy_vitamin_d": "vitamin_d",
    "ubic": "tibc",
    "unsaturated_iron_binding_capacity": "tibc",
    "fasting_sugar": "fasting_blood_glucose",
    "average_blood_glucose": "glucose",
    "mean_corp_hb": "mch",
    "mean_corp_volume": "mcv",
    "ldl_cholesterol": "ldl",
    "ldl_cholesterol_calculated": "ldl",
    "hdl_cholesterol": "hdl",
    "hdl_cholesterol_direct": "hdl",
    "serum_hdl_cholesterol": "hdl",
    "fasting_blood_sugar": "fasting_blood_glucose",
    "fasting_glucose": "fasting_blood_glucose",
    "fbs": "fasting_blood_glucose",
    "blood_sugar": "glucose",
    "total_cholesterol": "cholesterol",
    "cholesterol_total": "cholesterol",
    "serum_triglycerides": "triglycerides",
}

def _vendor_variants(alias: str) -> list[str]:
    raw = (alias or "").strip().lower()
    if not raw:
        return []
    variants = {raw, raw.replace("-", " "), raw.replace("–", " "), re.sub(r"\s+", " ", raw)}
    if len(raw) > 3:
        for prefix in ("serum ", "plasma "):
            if not raw.startswith(prefix.strip()):
                variants.add(f"{prefix}{raw}".strip())
        for suffix in (" direct", " - direct", " blood"):
            variants.add(f"{raw}{suffix}")
    return [item for item in variants if item]


def _augment_parameter(param: LabParameter) -> LabParameter:
    aliases = list(param.aliases)
    for alias in list(param.aliases):
        aliases.extend(_vendor_variants(alias))
    return LabParameter(
        param.key,
        param.display_name,
        tuple(dict.fromkeys(aliases)),
        param.family,
        param.units or FAMILY_UNITS.get(param.family, ()),
        param.domains or FAMILY_DOMAINS.get(param.family, ()),
    )


PARAMETERS = tuple(_augment_parameter(param) for param in PARAMETERS)
_BY_KEY = {p.key: p for p in PARAMETERS}


def parameter_alias_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for param in PARAMETERS:
        out[param.key.replace("_", " ")] = param.key
        for alias in param.aliases:
            out[alias] = param.key
    return out


@lru_cache(maxsize=None)
def _alias_pattern(value: str) -> re.Pattern[str]:
    # Compile once per alias; ~1k aliases overflow re's internal 512-entry cache.
    return re.compile(rf"(?<!\w){re.escape(value)}(?!\w)", re.I)


def _alias_span(alias: str, text: str):
    value = (alias or "").strip().lower()
    if not value:
        return None
    match = _alias_pattern(value).search(text)
    if not match:
        return None
    return match.start(), match.end()


def prepare_entity_query(text: str) -> str:
    lowered = (text or "").lower().replace("&", " and ")
    lowered = lowered.replace("cholestrol", "cholesterol")
    lowered = re.sub(r"[,/;|]+", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()


def normalize_label(name: str) -> str:
    text = (name or "").lower().replace("cholestrol", "cholesterol")
    text = text.replace("&", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass(frozen=True)
class BiomarkerMatch:
    canonical_code: str
    display_name: str
    confidence: float
    method: str


_FUZZY_CUTOFF = 0.92


@lru_cache(maxsize=1)
def _alias_map() -> dict[str, LabParameter]:
    return {normalize_label(alias): param for param in PARAMETERS for alias in param.aliases}


@lru_cache(maxsize=1)
def _fuzzy_aliases() -> tuple[tuple[LabParameter, str], ...]:
    return tuple(
        (param, normalize_label(alias))
        for param in PARAMETERS
        if param.key not in FAMILY_QUERY_KEYS
        for alias in param.aliases
    )


# PARAMETERS is fixed at import and the result is frozen, so a name always resolves the same way.
# One health overview asks for the same dozens of names each time.
@lru_cache(maxsize=4096)
def resolve_biomarker(raw: str) -> BiomarkerMatch | None:
    """Layered ontology match. Never invents a biomarker outside PARAMETERS."""
    if not (raw or "").strip():
        return None
    normalized = normalize_label(raw)
    slug = normalized.replace(" ", "_")
    if slug in _BY_KEY:
        param = _BY_KEY[slug]
        return BiomarkerMatch(param.key, param.display_name, 1.0, "exact_canonical")
    if slug in _SLUG_ALIASES and _SLUG_ALIASES[slug] in _BY_KEY:
        param = _BY_KEY[_SLUG_ALIASES[slug]]
        return BiomarkerMatch(param.key, param.display_name, 0.99, "provider_alias")
    param = _alias_map().get(normalized)
    if param is not None:
        return BiomarkerMatch(param.key, param.display_name, 0.99, "exact_alias")
    from difflib import SequenceMatcher

    best: tuple[float, LabParameter] | None = None
    tied = False
    for param, alias in _fuzzy_aliases():
        matcher = SequenceMatcher(None, normalized, alias)
        # Both are upper bounds of ratio(), so a skipped alias could never have reached the cut-off.
        if matcher.real_quick_ratio() < _FUZZY_CUTOFF or matcher.quick_ratio() < _FUZZY_CUTOFF:
            continue
        ratio = matcher.ratio()
        if ratio < _FUZZY_CUTOFF:
            continue
        if best is None or ratio > best[0]:
            best = (ratio, param)
            tied = False
        elif best and abs(ratio - best[0]) < 0.001 and param.key != best[1].key:
            tied = True
    if best and not tied:
        return BiomarkerMatch(best[1].key, best[1].display_name, round(best[0], 3), "fuzzy")
    return None


def match_lab_keys(text: str) -> list[str]:
    """Return canonical lab keys using word boundaries and longest non-overlapping aliases."""
    lowered = prepare_entity_query(text)
    found: list[tuple[int, int, str]] = []
    for param in PARAMETERS:
        best = None
        for alias in param.aliases:
            span = _alias_span(alias, lowered)
            if span is None:
                continue
            start, end = span
            length = end - start
            if best is None or length > best[0] or (length == best[0] and start < best[1]):
                best = (length, start, end, param.key)
        if best:
            _, start, end, key = best
            found.append((start, end, key))
    found.sort(key=lambda row: (row[0], -(row[1] - row[0])))
    picked: list[str] = []
    occupied: list[tuple[int, int]] = []
    seen: set[str] = set()
    for start, end, key in found:
        if key in seen:
            continue
        if any(start < other_end and end > other_start for other_start, other_end in occupied):
            continue
        seen.add(key)
        occupied.append((start, end))
        picked.append(key)
    return picked


def normalize_lab_query(text: str) -> list[LabParameter]:
    return [_BY_KEY[key] for key in match_lab_keys(text) if key in _BY_KEY]


def primary_lab_key(text: str) -> str | None:
    keys = match_lab_keys(text)
    return keys[0] if keys else None


# Clinically different names that string similarity will otherwise collapse.
_NOT_THE_SAME = (
    frozenset({"creatinine", "creatine"}),
    frozenset({"ldl", "hdl", "vldl", "non_hdl"}),
    frozenset({"free_t4", "t4"}),
    frozenset({"fasting_blood_glucose", "glucose"}),
    frozenset({"urea", "bun"}),
)
_STOP_WORDS = frozenset({
    "what", "whats", "is", "my", "the", "a", "an", "of", "me", "about", "please",
    "level", "levels", "result", "results", "test", "report", "normal", "explain",
})


def question_clarification(text: str) -> str | None:
    """Ask when the wording is close to two different tests. Do not guess."""
    lowered = prepare_entity_query(text)
    if re.search(r"(?<!\w)creatine(?!\w)", lowered) and "creatinine" not in lowered:
        return "Creatine and creatinine are different tests. Which one should I look up?"
    return None


def fuzzy_lab_keys(text: str) -> list[str]:
    """Exact aliases first. A question token may correct one misspelling. Never reads PDF values."""
    from difflib import SequenceMatcher

    exact = match_lab_keys(text)
    words = prepare_entity_query(text).split()
    if "glucose" in exact and any(SequenceMatcher(None, word, "fasting").ratio() >= 0.8 for word in words):
        return ["fasting_blood_glucose"]
    if exact:
        return exact
    return _question_typos(words)


def _question_typos(words: list[str]) -> list[str]:
    """Match a misspelled test name in the question. Ambiguous pairs are left unresolved."""
    from difflib import SequenceMatcher

    unique = _unique_alias_word(words)
    if unique:
        return [unique]
    phrases = [word for word in words if word not in _STOP_WORDS and len(word) >= 5]
    for size in (3, 2):
        if len(words) < size:
            continue
        phrases.extend(
            " ".join(words[index : index + size])
            for index in range(0, len(words) - size + 1)
            if any(len(part) >= 4 for part in words[index : index + size])
        )
    scored: list[tuple[float, str]] = []
    for phrase in phrases:
        if _blocked_surface(phrase):
            continue
        for param in PARAMETERS:
            for alias in (*param.aliases, param.key.replace("_", " ")):
                ratio = SequenceMatcher(None, phrase, normalize_label(alias)).ratio()
                if ratio >= 0.86:
                    scored.append((ratio, param.key))
    if not scored:
        return []
    scored.sort(key=lambda item: item[0], reverse=True)
    best_ratio, best_key = scored[0]
    rivals = [item for item in scored if item[1] != best_key]
    if rivals and best_ratio - rivals[0][0] < 0.04:
        return []
    if any(best_key in group and rivals and rivals[0][1] in group and best_ratio - rivals[0][0] < 0.08 for group in _NOT_THE_SAME):
        return []
    return [best_key]


def _unique_alias_word(words: list[str]) -> str | None:
    """A question word that already occurs in exactly one test's aliases."""
    owners: set[str] = set()
    for word in words:
        if word in _STOP_WORDS or len(word) < 5:
            continue
        hits = set()
        for param in PARAMETERS:
            if any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", alias) for alias in param.aliases):
                hits.add(param.key)
        if len(hits) == 1:
            owners |= hits
        elif len(hits) > 1:
            return None
    if len(owners) == 1:
        return next(iter(owners))
    return None


def _blocked_surface(phrase: str) -> bool:
    """A shorter clinical word is not a typo for the longer one."""
    from difflib import SequenceMatcher

    token = normalize_label(phrase)
    guards = (("creatine", "creatinine"), ("bun", "urea"), ("hdl", "ldl"), ("vldl", "ldl"))
    for short, long in guards:
        short_ratio = SequenceMatcher(None, token, short).ratio()
        if short_ratio < 0.8:
            continue
        if short_ratio >= SequenceMatcher(None, token, long).ratio():
            return True
    return False


@lru_cache(maxsize=4096)
def canonicalize_marker_name(name: str) -> str:
    """Map a SuperShyft / lab display name onto a CURA canonical biomarker key."""
    matched = resolve_biomarker(name)
    if matched:
        return matched.canonical_code
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    slug = slug.replace("cholestrol", "cholesterol")
    if slug in _SLUG_ALIASES:
        return _SLUG_ALIASES[slug]
    if slug in _BY_KEY:
        return slug
    lowered = (name or "").lower()
    best_key = None
    best_len = 0
    for param in PARAMETERS:
        if param.key in FAMILY_QUERY_KEYS:
            continue
        for alias in param.aliases:
            span = _alias_span(alias, lowered)
            if span is None:
                continue
            length = len(alias)
            if length > best_len:
                best_len = length
                best_key = param.key
    if best_key:
        return best_key
    return _SLUG_ALIASES.get(slug, slug or "marker")


def expand_requested_keys(keys: list[str] | None) -> list[str]:
    out: list[str] = []
    for key in keys or []:
        for item in retrieval_keys(key):
            if item not in out:
                out.append(item)
    return out


def display_name_for(key: str) -> str:
    if key in _BY_KEY:
        return _BY_KEY[key].display_name
    from app.pipeline.intent import NAMES

    return NAMES.get(key, key.replace("_", " "))


def family_for(key: str | None) -> str | None:
    if not key:
        return None
    if key in _BY_KEY:
        return _BY_KEY[key].family
    return None


# Different measurements that people confuse (BUN vs urea). Retrieved alongside so a
# "not on your report" answer can say what IS there; never selected, merged or converted.
DISTINCT_NEIGHBOURS = {"bun": frozenset({"urea"}), "urea": frozenset({"bun"})}


def distinct_neighbours(key: str | None) -> set[str]:
    return set(DISTINCT_NEIGHBOURS.get(key or "", ()))


def related_keys(key: str | None) -> set[str]:
    return set(related_keys_ordered(key))


def related_keys_ordered(key: str | None) -> list[str]:
    if not key:
        return []
    if key in FAMILY_QUERY_KEYS:
        fam = family_for(key) or "kidney"
        return list(FAMILY_MEMBERS.get(fam, ()))
    fam = family_for(key)
    if fam in {"glucose", "cholesterol", "blood_pressure"}:
        return list(FAMILY_MEMBERS[fam])
    return [key]


def retrieval_keys(key: str | None) -> list[str]:
    if not key:
        return []
    if key in DERIVED_ENTITY_KEYS:
        return []
    # A generic "sugar" or "glucose" is answered by whichever glucose results the report holds, each under its own name.
    if key in FAMILY_QUERY_KEYS or family_for(key) == "cholesterol" or key == "glucose":
        return related_keys_ordered(key)
    return [key]


def is_lab_key(key: str) -> bool:
    return key in _BY_KEY and key not in FAMILY_QUERY_KEYS


def aliases_for(key: str) -> list[str]:
    param = _BY_KEY.get(key)
    if not param:
        return [key.replace("_", " ")]
    return list(param.aliases) + [param.display_name.lower(), key.replace("_", " ")]
