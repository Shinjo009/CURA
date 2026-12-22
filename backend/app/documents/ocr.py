from __future__ import annotations

import logging
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("cura.documents")


class OCRProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def ocr_page(self, pdf_bytes: bytes, page_number: int) -> str: ...


class NoneOCRProvider:
    name = "none"

    def available(self) -> bool:
        return False

    def ocr_page(self, pdf_bytes: bytes, page_number: int) -> str:
        raise RuntimeError("ocr_unavailable")


class LocalOCRProvider:
    """Optional pytesseract + pypdfium2/pdf2image. Missing deps → unavailable."""

    name = "local"

    def available(self) -> bool:
        try:
            import pytesseract  # noqa: F401
        except Exception:
            return False
        return True

    def ocr_page(self, pdf_bytes: bytes, page_number: int) -> str:
        raise RuntimeError("ocr_unavailable")


_PAGE_PROMPT = (
    "This is one page of a medical lab report. Copy all of its text exactly as printed, line by line, "
    "keeping each test name with its result, unit and reference range on the same line. Keep every number "
    "exactly as printed. Do not add, explain, correct or summarise anything. If a part cannot be read, write "
    "[unreadable] there."
)


class MedGemmaOCRProvider:
    """Reads a scanned page with MedGemma 2 on Supershyft's own server."""

    name = "medgemma"

    def available(self) -> bool:
        from app.llm import medgemma

        if not (settings.medgemma_report_reading and medgemma.configured()):
            return False
        try:
            import pypdfium2  # noqa: F401
        except Exception:
            return False
        return True

    def ocr_page(self, pdf_bytes: bytes, page_number: int) -> str:
        from app.llm import medgemma

        png = render_page_png(pdf_bytes, page_number)
        return medgemma.chat(
            [{"role": "user", "content": [medgemma.image_part(png), {"type": "text", "text": _PAGE_PROMPT}]}],
            max_tokens=3000,
            timeout=settings.document_ocr_timeout_seconds,
        )


def render_page_png(pdf_bytes: bytes, page_number: int, scale: float = 2.0) -> bytes:
    """One page as a PNG. page_number counts from 1, as ExtractedPage does."""
    import io

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        image = pdf[page_number - 1].render(scale=scale).to_pil()
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()
    finally:
        pdf.close()


def get_ocr_provider() -> OCRProvider:
    raw = (settings.document_ocr_provider or "none").strip().lower()
    if raw == "medgemma":
        provider = MedGemmaOCRProvider()
        if provider.available():
            return provider
        logger.info("ocr_provider_unavailable requested=%s", raw)
        return NoneOCRProvider()
    if raw in {"local", "tesseract"}:
        provider = LocalOCRProvider()
        if provider.available():
            return provider
        logger.info("ocr_provider_unavailable requested=%s", raw)
        return NoneOCRProvider()
    return NoneOCRProvider()
