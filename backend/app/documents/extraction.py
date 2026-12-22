from __future__ import annotations

import io
import logging
from dataclasses import dataclass

from pypdf import PdfReader

logger = logging.getLogger("cura.documents")


@dataclass
class ExtractedPage:
    page_number: int
    text: str
    character_count: int
    method: str = "text"


def stream_from(data: bytes) -> io.BytesIO:
    return io.BytesIO(data)


# Words further apart than this (in points) sit in different table columns.
_CELL_GAP = 6.0
_LINE_TOLERANCE = 3.0


def _rows_from_words(words: list[dict]) -> str:
    """Rebuild printed rows from word positions, one line per row, cells joined by " | ".

    Lab systems often write a PDF column by column (every test name, then every value).
    Reading in file order then puts all names before all values, and a value lands on the
    wrong test. Grouping words by their height on the page keeps each test with its value.
    """
    lines: list[tuple[float, list[dict]]] = []
    for word in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0] - word["top"]) <= _LINE_TOLERANCE:
            lines[-1][1].append(word)
        else:
            lines.append((word["top"], [word]))
    out = []
    for _top, row in lines:
        row.sort(key=lambda w: w["x0"])
        parts = [row[0]["text"]]
        for left, right in zip(row, row[1:]):
            parts.append((" | " if right["x0"] - left["x1"] > _CELL_GAP else " ") + right["text"])
        out.append("".join(parts))
    return "\n".join(out)


def _pages_by_rows(data: bytes) -> list[str] | None:
    try:
        import pdfplumber
    except ImportError:
        return None
    try:
        with pdfplumber.open(stream_from(data)) as pdf:
            return [
                _rows_from_words(page.extract_words(x_tolerance=1.5, y_tolerance=_LINE_TOLERANCE)) for page in pdf.pages
            ]
    except Exception:  # noqa: BLE001 - damaged or unusual file: fall back to the plain reader
        logger.warning("document_row_reading_failed")
        return None


def extract_pdf_pages(data: bytes) -> list[ExtractedPage]:
    reader = PdfReader(stream_from(data))
    rows = _pages_by_rows(data)
    pages: list[ExtractedPage] = []
    for i, page in enumerate(reader.pages, start=1):
        plain = page.extract_text() or ""
        by_rows = rows[i - 1] if rows and i - 1 < len(rows) else ""
        # The row reader can drop text it cannot place (rotated or unusual fonts). Keep whichever kept more.
        raw = by_rows if len(by_rows.replace(" | ", " ").strip()) >= 0.8 * len(plain.strip()) else plain
        pages.append(ExtractedPage(page_number=i, text=raw, character_count=len(raw.strip()), method="text"))
    return pages
