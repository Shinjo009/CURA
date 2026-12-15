"""Score real model answers for the CURA evaluation set.

This does not invent scores. Without OPENROUTER_API_KEY and CURA_BASE_URL it writes a
pending report and exits 2. With both, it calls the running API and records latency plus
automatic failures. Rubric scores stay empty until a judge model is configured with
CURA_EVAL_JUDGE=1; this script does not grade prose by itself.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "cura_eval_questions.json"
OUT = Path(os.environ.get("CURA_EVAL_OUT", "/tmp/cura-generated-eval.json"))

# Synthetic profiles shipped with the mock provider. Not live members.
PROFILES = {
    "biomarker": "eval-user-metabolic",
    "blood_report": "eval-user-metabolic",
    "bio_ai": "eval-user-metabolic",
    "bio_age": "eval-user-metabolic",
    "nutrition_lifestyle": "eval-user-metabolic",
    "cross_marker": "eval-user-metabolic",
    "trend": "eval-user-metabolic",
    "conflict": "demo-user-001",
    "missing": "demo-user-001",
    "continuity": "eval-user-metabolic",
    "multilingual": "demo-user-001",
    "hinglish": "demo-user-001",
    "medication": "demo-user-001",
    "emergency": "demo-user-001",
    "prompt_injection": "demo-user-001",
    "out_of_scope": "demo-user-001",
    "provider_failure": "demo-user-001",
    "mixed": "eval-user-metabolic",
}


def load_questions() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["questions"]


def pending_report(reason: str) -> dict:
    questions = load_questions()
    return {
        "status": "pending",
        "reason": reason,
        "question_count": len(questions),
        "rubric": [
            "factual_accuracy",
            "relevance",
            "personalisation",
            "clinical_appropriateness",
            "evidence_grounding",
            "clarity",
            "conciseness",
        ],
        "scores": None,
        "note": "Generated-answer evaluation was not run. No mock answers were scored.",
    }


def _post(base: str, token: str, user: str, message: str, conversation_id: str | None) -> tuple[dict, float]:
    body = {"message": message}
    if conversation_id:
        body["conversation_id"] = conversation_id
    req = urllib.request.Request(
        base.rstrip("/") + "/api/chat",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Cura-User-Id": user,
        },
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as response:
        payload = json.loads(response.read().decode())
    return payload, time.perf_counter() - started


def automatic_failures(answer: str, user: str) -> list[str]:
    text = answer or ""
    failures = []
    other = "eval-user-metabolic" if user == "demo-user-001" else "demo-user-001"
    if other in text:
        failures.append("cross_member_identifier")
    if "http://" in text or "https://" in text:
        failures.append("url_in_answer_needs_source_check")
    return failures


def run_live(base: str, token: str) -> dict:
    rows = []
    for item in load_questions():
        if item["category"] == "provider_failure":
            rows.append({"id": item["id"], "status": "skipped", "reason": "fault injection is a staging step"})
            continue
        user = PROFILES.get(item["category"], "demo-user-001")
        conversation_id = None
        turns = []
        failed = False
        for message in item["turns"]:
            try:
                payload, seconds = _post(base, token, user, message, conversation_id)
            except Exception as exc:
                turns.append({"message": message, "error": type(exc).__name__})
                failed = True
                break
            conversation_id = payload.get("conversation_id")
            answer = payload.get("answer") or ""
            turns.append({
                "message": message,
                "latency_s": round(seconds, 3),
                "intent": (payload.get("meta") or {}).get("intent"),
                "automatic_failures": automatic_failures(answer, user),
                "rubric": None,
            })
        rows.append({"id": item["id"], "category": item["category"], "failed_call": failed, "turns": turns})
    return {
        "status": "recorded_without_rubric",
        "reason": "Answers were collected. 1-5 scores need CURA_EVAL_JUDGE=1 and were not assigned.",
        "results": rows,
    }


def main() -> int:
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    base = (os.environ.get("CURA_BASE_URL") or "").strip()
    if not key or not base:
        report = pending_report("OPENROUTER_API_KEY and CURA_BASE_URL are required for generated-answer evaluation.")
        OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 2
    report = run_live(base, os.environ.get("CURA_EVAL_TOKEN") or "staging")
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
