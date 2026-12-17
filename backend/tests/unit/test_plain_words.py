"""Answers are written for someone with no biology background, without losing a value or a warning."""

from app.pipeline.answer_polish import _report_date_once
from app.pipeline.prompt_modules import HOUSE_CORE


def test_the_prompt_sets_a_concrete_reading_standard():
    assert "12 year old" in HOUSE_CORE
    assert "Never simplify away a warning" in HOUSE_CORE


def test_the_same_report_date_is_stated_once():
    text = (
        "- Lymphocytes: 53.5% (your report, 10 Dec 2026) and ALC: 3.98 (your report, 10 Dec 2026).\n"
        "- ESR 23.0 mm/1st hour (your report, 10 Dec 2026)."
    )
    out = _report_date_once(text)
    assert out.count("10 Dec 2026") == 1
    assert "53.5% (your report, 10 Dec 2026) and ALC: 3.98.\n- ESR 23.0 mm/1st hour." in out


def test_different_dates_and_ranges_are_kept():
    text = "LDL 138 (your report, 10 Dec 2026), earlier 142 (your report, 9 Jul 2026). ESR 23 (your lab's range is 0 to 15)."
    assert _report_date_once(text) == text
