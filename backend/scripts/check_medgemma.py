"""Check that CURA can reach MedGemma 2 on the GPU server. Sends made-up text only, no member data.

Run on the CURA server: python scripts/check_medgemma.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import settings  # noqa: E402
from app.llm import medgemma  # noqa: E402

SAMPLE = "Haemoglobin 12.4 g/dL (13.0 - 17.0)\nVitamin D, 25 Hydroxy 18.2 ng/mL (30 - 100)"


def main() -> int:
    if not medgemma.configured():
        print("MEDGEMMA_BASE_URL is missing, or is plain http to a public address. Use https or a private address.")
        return 1
    print(f"Server: {medgemma.safe_base_url(settings.medgemma_base_url)}  Model: {settings.medgemma_model}")
    started = time.perf_counter()
    try:
        reply = medgemma.chat_json(
            [{"role": "user", "content": "List each test with its value as JSON {\"tests\": [{\"name\", \"value\"}]}:\n" + SAMPLE}],
            max_tokens=300,
        )
    except medgemma.MedGemmaUnavailable as exc:
        print(f"Could not reach MedGemma: {exc}")
        return 1
    print(f"OK in {time.perf_counter() - started:.1f} s: {reply}")
    print(f"Report reading: {'on' if settings.medgemma_report_reading else 'off'}  "
          f"Answer check: {settings.medgemma_answer_check}  OCR provider: {settings.document_ocr_provider}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
