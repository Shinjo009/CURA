"""Uploaded reports: reading values in four common lab layouts, and refusing files that are not reports.

The PDFs in tests/fixtures/reports are made up. D_columns.pdf is written column by column, as many
lab systems do: read in file order, every value lands on the wrong test.
"""

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.documents.extraction import extract_pdf_pages
from app.documents.facts import extract_facts_from_pages
from app.documents.normalization import normalize_extracted_text
from app.documents.report_gate import NOT_A_REPORT
from app.main import app

REPORTS = Path(__file__).resolve().parents[1] / "fixtures" / "reports"
EXPECTED = json.loads((REPORTS / "expected_values.json").read_text())
LAB_REPORTS = ["A_table4.pdf", "B_thyro.pdf", "C_twoline.pdf", "D_columns.pdf"]


def _values(name):
    pages = extract_pdf_pages((REPORTS / name).read_bytes())
    for page in pages:
        page.text = normalize_extracted_text(page.text)
    doc = extract_facts_from_pages("d", pages)
    got = {}
    for item in doc.biomarkers:
        if item.measurement_kind == "measured":
            got.setdefault(item.normalized_name, item.value)
    return got


@pytest.mark.parametrize("name", LAB_REPORTS)
def test_every_value_is_read_onto_the_right_test(name):
    got = _values(name)
    assert {key: got.get(key) for key in EXPECTED[name]} == EXPECTED[name]


def test_numbers_inside_test_names_and_units_are_not_results():
    from app.documents.value_extraction import extract_known_observations

    rows = {
        "Vitamin D, 25 - Hydroxy | 18.20 L | nmol/L | 75.00 - 250.00": ("vitamin_d", 18.2),
        "PLATELET COUNT | 2.45 | X 10^5 / µL | 1.5-4.1": ("platelets", 2.45),
        "Post Prandial Blood Sugar | 142 | mg/dl | 70 - 140": ("postprandial_glucose", 142.0),
        "Serum Calcium | 9.4 | mg/dl | 8.5 - 10.5": ("calcium", 9.4),
    }
    for row, expected in rows.items():
        first = extract_known_observations(row)[0]
        assert (first.parameter, first.value) == expected, row


def test_average_blood_glucose_is_marked_calculated():
    from app.documents.value_extraction import extract_known_observations

    row = extract_known_observations("AVERAGE BLOOD GLUCOSE (ABG) | CALCULATED | 108 | mg/dl | 90-120")[0]
    assert row.measurement_kind == "calculated"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage_path", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "document_ocr_provider", "none")
    return TestClient(app), tmp_path / "uploads"


def _upload(client, name):
    http, _ = client
    out = http.post(
        "/api/documents",
        headers={"X-Cura-User-Id": "user-gate"},
        files={"file": (name, io.BytesIO((REPORTS / name).read_bytes()), "application/pdf")},
    )
    assert out.status_code == 200
    return http.get(f"/api/documents/{out.json()['document_id']}", headers={"X-Cura-User-Id": "user-gate"}).json()


@pytest.mark.parametrize("name", LAB_REPORTS)
def test_a_lab_report_is_kept(client, name):
    assert _upload(client, name)["extraction_status"] == "completed"


@pytest.mark.parametrize("name", ["X_invoice.pdf", "X_resume.pdf", "X_prompt.pdf"])
def test_anything_else_is_refused_and_its_file_deleted(client, name):
    got = _upload(client, name)
    assert got["extraction_status"] == "failed"
    assert got.get("extraction_error") == NOT_A_REPORT
    _, folder = client
    assert not [path for path in folder.rglob("*") if path.is_file()]


def test_a_bio_ai_report_is_kept():
    from types import SimpleNamespace

    from app.documents.extraction import ExtractedPage
    from app.documents.report_gate import report_kind

    page = ExtractedPage(1, "Bio-AI Report\nHeart risk: Medium\nDiabetes risk score 12\nMetabolic age 31", 60)
    assert report_kind([page], SimpleNamespace(biomarkers=[])) == "bio_ai_report"


def test_a_one_test_lab_report_is_kept():
    from types import SimpleNamespace

    from app.documents.extraction import ExtractedPage
    from app.documents.report_gate import report_kind

    page = ExtractedPage(1, "City Lab | Collected 10/12/2026\nVitamin D | 18.2 | ng/mL | Reference range 30 - 100", 80)
    marker = SimpleNamespace(normalized_name="vitamin_d", value=18.2, measurement_kind="measured", resolution_status="verified")
    assert report_kind([page], SimpleNamespace(biomarkers=[marker])) == "blood_report"


def test_asking_about_a_refused_upload_says_why(client):
    http, _ = client
    did = _upload(client, "X_invoice.pdf")["document_id"]
    page = http.get(f"/api/documents/{did}/pages/1", headers={"X-Cura-User-Id": "user-gate"})
    assert page.status_code == 404
    chat = http.post("/api/chat", headers={"X-Cura-User-Id": "user-gate"},
                     json={"message": "What is my LDL in this report?", "document_ids": [did]}).json()
    assert chat["answer"] == NOT_A_REPORT
