"""Measure CURA streaming latency against a running API.

Cold is the first request in the process. Warm is every later request.
Deterministic means the stream had a preview and no token event.
Generated means at least one token event arrived.

Usage:
  CURA_BASE_URL=https://staging.example CURA_TOKEN=... \\
    python scripts/staging_latency.py --message "What is my HDL?" --runs 20 --user eval-user-metabolic
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
import urllib.request


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((pct / 100) * (len(ordered) - 1))))
    return round(ordered[index], 3)


def _one(base: str, token: str, user: str, message: str) -> dict:
    body = json.dumps({"message": message}).encode()
    req = urllib.request.Request(
        base.rstrip("/") + "/api/chat/stream",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "X-Cura-User-Id": user,
        },
        method="POST",
    )
    started = time.perf_counter()
    first_preview = None
    first_token = None
    failed = False
    fallback = False
    event = ""
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if line.startswith("event:"):
                    event = line.split(":", 1)[1].strip()
                    now = time.perf_counter() - started
                    if event == "preview" and first_preview is None:
                        first_preview = now
                    if event == "token" and first_token is None:
                        first_token = now
                    if event in {"error", "fallback"}:
                        failed = event == "error"
                        fallback = event == "fallback"
                elif line.startswith("data:") and event == "meta":
                    try:
                        meta = json.loads(line.split(":", 1)[1])
                    except json.JSONDecodeError:
                        meta = {}
                    if meta.get("fallback_reason") or meta.get("llm_mode") == "fallback":
                        fallback = True
    except Exception:
        failed = True
    total = time.perf_counter() - started
    kind = "generated" if first_token is not None else "deterministic"
    return {
        "kind": kind,
        "first_preview_s": None if first_preview is None else round(first_preview, 3),
        "first_token_s": None if first_token is None else round(first_token, 3),
        "total_s": round(total, 3),
        "failed": failed,
        "fallback": fallback,
    }


def _summary(rows: list[dict], label: str) -> dict:
    def col(name: str) -> list[float]:
        return [row[name] for row in rows if row.get(name) is not None]

    return {
        "label": label,
        "n": len(rows),
        "p50_preview_s": _percentile(col("first_preview_s"), 50),
        "p95_preview_s": _percentile(col("first_preview_s"), 95),
        "p50_token_s": _percentile(col("first_token_s"), 50),
        "p95_token_s": _percentile(col("first_token_s"), 95),
        "p50_total_s": _percentile(col("total_s"), 50),
        "p95_total_s": _percentile(col("total_s"), 95),
        "failure_rate": round(sum(1 for row in rows if row["failed"]) / len(rows), 3) if rows else None,
        "fallback_rate": round(sum(1 for row in rows if row["fallback"]) / len(rows), 3) if rows else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--message", default="What is my HDL?")
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--user", default="eval-user-metabolic")
    args = parser.parse_args()
    base = (os.environ.get("CURA_BASE_URL") or "").strip()
    token = (os.environ.get("CURA_TOKEN") or "").strip()
    if not base or not token:
        print(json.dumps({"status": "pending", "reason": "Set CURA_BASE_URL and CURA_TOKEN."}))
        return 2
    rows = []
    for _ in range(args.runs):
        rows.append(_one(base, token, args.user, args.message))
    cold = rows[:1]
    warm = rows[1:]
    report = {
        "message": args.message,
        "user": args.user,
        "cold": _summary(cold, "cold"),
        "warm": _summary(warm, "warm"),
        "deterministic": _summary([row for row in rows if row["kind"] == "deterministic"], "deterministic"),
        "generated": _summary([row for row in rows if row["kind"] == "generated"], "generated"),
        "runs": rows,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    main()
