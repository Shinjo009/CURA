"""MedGemma 2 on Supershyft's own server: address rules, report reading, answer check."""

import io
import json
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import settings


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(settings, "medgemma_base_url", "http://10.0.0.5:8000")
    monkeypatch.setattr(settings, "medgemma_api_key", "vllm-key")
    monkeypatch.setattr(settings, "medgemma_report_reading", True)
    monkeypatch.setattr(settings, "medgemma_answer_check", "shadow")


def _client(reply, seen):
    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("url,expected", [
    ("https://medgemma.supershyft.com/v1", "https://medgemma.supershyft.com"),
    ("http://10.0.0.5:8000", "http://10.0.0.5:8000"),
    ("http://localhost:8000/", "http://localhost:8000"),
    ("http://203.0.113.9:8000", None),
    ("http://8.8.8.8:8000", None),
    ("http://192.168.1.20:8000", "http://192.168.1.20:8000"),
    ("http://medgemma.example.com", None),
    ("", None),
    ("ftp://10.0.0.5", None),
])
def test_health_data_never_goes_over_plain_http_to_a_public_address(url, expected):
    from app.llm.medgemma import safe_base_url

    assert safe_base_url(url) == expected


def test_off_by_default():
    from app.documents.ocr import NoneOCRProvider, get_ocr_provider
    from app.llm import medgemma
    from app.pipeline import medgemma_answer_check

    assert not medgemma.configured()
    assert not medgemma_answer_check.enabled()
    assert isinstance(get_ocr_provider(), NoneOCRProvider)


def test_a_request_goes_to_our_server_with_its_own_key(on):
    from app.llm import medgemma

    seen = []
    assert medgemma.chat([{"role": "user", "content": "hi"}], client=_client("hello", seen)) == "hello"
    url, auth, body = seen[0]
    assert url == "http://10.0.0.5:8000/v1/chat/completions"
    assert auth == "Bearer vllm-key" and body["model"] == settings.medgemma_model and body["temperature"] == 0


def test_a_scanned_page_is_sent_as_an_image(on, monkeypatch):
    from pypdf import PdfWriter

    from app.documents import ocr
    from app.llm import medgemma

    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    pdf = io.BytesIO()
    writer.write(pdf)
    monkeypatch.setattr(settings, "document_ocr_provider", "medgemma")
    provider = ocr.get_ocr_provider()
    assert isinstance(provider, ocr.MedGemmaOCRProvider)
    seen = []
    monkeypatch.setattr(medgemma, "get_http_client", lambda: _client("Haemoglobin 12.4 g/dL", seen))
    assert provider.ocr_page(pdf.getvalue(), 1) == "Haemoglobin 12.4 g/dL"
    parts = seen[0][2]["messages"][0]["content"]
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_a_value_not_printed_in_the_report_is_dropped(on, monkeypatch):
    from app.documents import llm_extract
    from app.llm import medgemma

    reply = json.dumps({"biomarkers": [
        {"name": "Vitamin D", "normalized_name": "vitamin_d", "value": 18.2, "unit": "ng/mL"},
        {"name": "Vitamin B12", "normalized_name": "vitamin_b12", "value": 250, "unit": "pg/mL"},
    ]})
    monkeypatch.setattr(medgemma, "chat", lambda *a, **k: reply)
    chunks = [SimpleNamespace(page_start=1, text="Vitamin D, 25 Hydroxy 18.2 ng/mL 30 - 100")]
    doc = llm_extract.extract_structured_with_llm("doc-1", chunks)
    assert [b.value for b in doc.biomarkers] == [18.2]
    assert doc.extraction_method == "medgemma"


def test_the_rule_reader_stays_first_and_medgemma_only_adds(on, monkeypatch):
    from app.documents import llm_extract, structured
    from app.documents.structured import ExtractedBiomarker, ExtractedHealthDocument

    def doc(*items):
        return ExtractedHealthDocument(document_id="d", biomarkers=[
            ExtractedBiomarker(name=n, normalized_name=k, value=v) for n, k, v in items])

    monkeypatch.setattr(structured, "extract_structured_from_chunks", lambda *_: doc(("Hb", "hemoglobin", 12.4)))
    monkeypatch.setattr(llm_extract, "extract_structured_with_llm",
                        lambda *_: doc(("Hb", "hemoglobin", 99), ("TSH", "tsh", 2.1)))
    merged = structured.extract_health_document("d", [])
    assert [(b.normalized_name, b.value) for b in merged.biomarkers] == [("hemoglobin", 12.4), ("tsh", 2.1)]
    assert merged.extraction_method == "deterministic_plus_medgemma"


def test_medgemma_down_keeps_the_rule_reader(on, monkeypatch):
    from app.documents import llm_extract, structured
    from app.documents.structured import ExtractedHealthDocument

    base = ExtractedHealthDocument(document_id="d")
    monkeypatch.setattr(structured, "extract_structured_from_chunks", lambda *_: base)
    monkeypatch.setattr(llm_extract, "extract_structured_with_llm", lambda *_: None)
    assert structured.extract_health_document("d", []) is base


def test_the_answer_check_counts_mismatches(on):
    from app.contracts.common import MarkerFlag
    from app.pipeline.medgemma_answer_check import mismatches

    markers = [SimpleNamespace(name="Vitamin D", key="vitamin_d", value=18.2, unit="ng/mL", flag=MarkerFlag.low, measured_at=None)]
    seen = []
    reply = json.dumps({"mismatches": [{"quote": "vitamin D is 28", "reason": "stored 18.2"}]})
    assert mismatches("Your vitamin D is 28 ng/mL.", markers, client=_client(reply, seen)) == 1
    assert "Vitamin D: 18.2 ng/mL, low" in seen[0][2]["messages"][1]["content"]
    assert mismatches("Vitamin D helps bones.", markers, client=_client(reply, [])) == 0


def test_the_answer_check_never_changes_the_answer(on, monkeypatch):
    from fastapi.testclient import TestClient

    from app.llm.models import LLMStructuredOutput
    from app.main import app
    from app.pipeline import answer_generation as ag
    from app.pipeline import medgemma_answer_check as check

    started = []
    monkeypatch.setattr(check, "check_in_background", lambda answer, markers, intent: started.append((answer, intent)))
    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(ag, "_complete_once", lambda messages, plan, budget=None, stream_callback=None: (
        LLMStructuredOutput(answer="Your vitamin D is below the usual range."),
        SimpleNamespace(model="m", provider="p", last_usage=None), plan.answer_model_tier, False))
    body = TestClient(app).post("/api/chat", headers={"X-Cura-User-Id": "demo-user-001"},
                                json={"message": "How is my vitamin D?"}).json()
    assert "below the usual range" in body["answer"]
    assert started and started[0][0] == "Your vitamin D is below the usual range."
