"""A message that is only the name of a test, such as "CBC" or "Lipid profile".

People type this on the "I'm looking for a test" screen, often because a doctor asked for the test.
The model was given the bare name and often wrote one line. For a new member it was also told the
test is not in their records, and could answer only that.
"""

from __future__ import annotations

import re

_FILLER = re.compile(r"\b(?:the|a|an|test|tests|testing|report|check|checkup|check up|level|levels|please|blood|ka|ki|ke)\b", re.I)
_TEST_WORD = re.compile(
    r"\b(?:test|profile|panel|routine|screening|scan|x ?-?ray|ecg|ekg|ultrasound|sonography|mri|ct|hemogram|haemogram|"
    r"pap smear|calcium|hiv|dengue|malaria|typhoid|widal|culture)\b",
    re.I,
)
# Names the test lookup does not hold on their own.
_PANELS = {"thyroid", "liver", "kidney", "diabetes", "sugar", "cholesterol", "vitamin", "vitamins", "hormone", "hormones"}
_ASKING = re.compile(
    r"\b(?:what|why|how|when|which|who|where|is|are|was|my|mine|me|i|should|can|could|do|does|did|need|want|book|price|cost|"
    r"kya|kaise|kyu|kyon|mera|meri|mujhe|explain|mean|means|normal|high|low|stone|stones|pain|problem|disease|infection|cancer|failure|fatty)\b|\?",
    re.I,
)


def only_a_test_name(message: str | None) -> bool:
    text = re.sub(r"[^\w\s+-]", " ", message or "").strip()
    words = text.split()
    if not words or len(words) > 5 or _ASKING.search(message or ""):
        return False
    from app.pipeline.lab_parameters import match_lab_keys

    if _TEST_WORD.search(text):
        return True
    rest = _FILLER.sub(" ", text).strip()
    return bool(match_lab_keys(text)) or (bool(rest) and bool(match_lab_keys(rest))) or rest.lower() in _PANELS


TEST_NAME_NOTE = (
    "TEST NAME ONLY: the person typed just the name of a test. They may be deciding whether to take it, often because a "
    "doctor asked them to. Write about 120 words. Open with one sentence saying in everyday words what the test is. Then "
    "four bullets: what it checks in the body; why doctors usually ask for it; how it is done (which sample, and common "
    "preparation such as fasting, saying the lab will confirm); and what it cannot tell on its own. If the evidence holds "
    "the person's own result for this test, add one bullet with the value and its date. If it does not, do not mention "
    "that. Give no normal ranges, medicines, prices or package names: the app shows packages that include this test under your answer. Make the first follow_up_question \"Where can I book this test?\".\n"
)
