"""Read-only comparison of CURA's mapped health records with stored SuperShyft rows.

CURA is not given a preferred column. Each biomarker is read from
``blood_parameters`` and from ``blood_report_raw.digital_data`` with the
existing parsers, then compared with the marker CURA already builds. Bio-AI
scores, risk classifications, and metabolic age are compared with the JSON
fields CURA copies. Nothing is written.

Exit 0 when every compared field matches.
Exit 1 when the report contains a discrepancy.
Exit 2 when the database URL or member ids are missing, or the read fails.

Usage, from backend/, with the CURA environment that can read SuperShyft:

    SUPERSHYFT_DATABASE_URL='postgresql://reader@host:5432/supershyft' \\
      .venv/bin/python scripts/reconcile_supershyft.py --user-ids 101,102

The URL must be a read-only role. This script only runs the existing SELECT
helpers. It does not run migrations and it does not change CURA or SuperShyft.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_backend = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_backend))
sys.path.insert(0, str(_backend.parent))

from app.auth.models import AuthenticatedPrincipal
from integrations.supershyft.blood import fetch_blood_booking_rows
from integrations.supershyft.ihr import fetch_ihr_rows
from integrations.supershyft.mapping import (
    _booking_report_date,
    _float,
    _row_report_date,
    _unwrap_reports,
    bio_ai_from_row,
    blood_report_from_booking_row,
    blood_report_from_row,
    _key,
    markers_from_blood_parameters,
    markers_from_digital_data,
)


def _same_number(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return abs(left - right) <= max(1e-9, 1e-6 * max(abs(left), abs(right)))


def _unit(value: Any) -> str:
    return str(value or "").strip().lower().replace("µ", "u")


def _digital_blob(raw: Any) -> dict | None:
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw if isinstance(raw, dict) else None


def _index(markers: list) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for marker in markers:
        found.setdefault(marker.key, marker)
    return found


def compare_markers(parameters: Any, digital_raw: Any, cura_markers: list) -> list[dict]:
    """Compare both stored columns with the marker CURA already returns.

    A disagreement between the two stored columns is reported. This function
    does not choose which column is authoritative.
    """
    parameters_by_key = _index(markers_from_blood_parameters(parameters))
    digital_by_key = _index(markers_from_digital_data(_digital_blob(digital_raw) or {}))
    cura_by_key = _index(cura_markers)
    rows: list[dict] = []
    for key in sorted(set(parameters_by_key) | set(digital_by_key) | set(cura_by_key)):
        left = parameters_by_key.get(key)
        right = digital_by_key.get(key)
        cura = cura_by_key.get(key)
        stored_conflict = bool(
            left and right and left.value is not None and right.value is not None
            and (
                not _same_number(left.value, right.value)
                or (_unit(left.unit) and _unit(right.unit) and _unit(left.unit) != _unit(right.unit))
            )
        )
        status = "match"
        if cura is None:
            status = "missing_in_cura"
        elif left is None and right is None:
            status = "extra_in_cura"
        elif stored_conflict:
            kept = {cura.value, cura.disputed_value}
            sources = {left.value, right.value}
            disclosed = sources <= kept or (cura.disputed_value is not None and cura.value in sources)
            status = "stored_conflict_disclosed" if disclosed and cura.disputed_value is not None else "stored_conflict_dropped"
        else:
            source = left or right
            if not _same_number(cura.value, source.value):
                status = "value_mismatch"
            elif _unit(source.unit) and _unit(cura.unit) != _unit(source.unit):
                status = "unit_mismatch"
            elif not _same_number(cura.reference_low, source.reference_low) or not _same_number(
                cura.reference_high, source.reference_high
            ):
                status = "range_mismatch"
        rows.append(
            {
                "key": key,
                "status": status,
                "blood_parameters": None if left is None else {
                    "value": left.value,
                    "unit": left.unit,
                    "reference_low": left.reference_low,
                    "reference_high": left.reference_high,
                },
                "digital_data": None if right is None else {
                    "value": right.value,
                    "unit": right.unit,
                    "reference_low": right.reference_low,
                    "reference_high": right.reference_high,
                },
                "cura": None if cura is None else {
                    "value": cura.value,
                    "unit": cura.unit,
                    "reference_low": cura.reference_low,
                    "reference_high": cura.reference_high,
                    "disputed_value": cura.disputed_value,
                    "disputed_unit": cura.disputed_unit,
                    "origin": cura.origin,
                    "disputed_origin": cura.disputed_origin,
                },
            }
        )
    return rows


def compare_bio(reports_blob: Any, cura) -> list[dict]:
    reports = _unwrap_reports(reports_blob)
    diseases = reports.get("diseases") if isinstance(reports.get("diseases"), list) else []
    rows: list[dict] = []
    raw_age = _float(reports.get("metabolic_age"))
    cura_age = None if cura is None else cura.metabolic_age
    if raw_age is not None or cura_age is not None:
        rows.append(
            {
                "field": "metabolic_age",
                "status": "match" if _same_number(raw_age, cura_age) else "value_mismatch",
                "source": raw_age,
                "cura": cura_age,
            }
        )
    cura_risks = {} if cura is None else {risk.code: risk for risk in cura.risks}
    seen: set[str] = set()
    for item in diseases:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or item.get("id") or item.get("name") or "").strip()
        if not code:
            continue
        code_key = _key(code)
        seen.add(code_key)
        raw_score = _float(item.get("risk_score_scaled") or item.get("score") or item.get("risk_score"))
        raw_status = str(item.get("status") or item.get("risk_status") or item.get("band") or "") or None
        risk = cura_risks.get(code_key)
        if risk is None:
            status = "missing_in_cura"
        elif not _same_number(risk.score, raw_score):
            status = "score_mismatch"
        elif (risk.status or None) != raw_status:
            status = "classification_mismatch"
        else:
            status = "match"
        rows.append(
            {
                "field": "risk",
                "code": code_key,
                "status": status,
                "source_score": raw_score,
                "source_classification": raw_status,
                "cura_score": None if risk is None else risk.score,
                "cura_classification": None if risk is None else risk.status,
            }
        )
    for code, risk in cura_risks.items():
        if code in seen:
            continue
        rows.append(
            {
                "field": "risk",
                "code": code,
                "status": "extra_in_cura",
                "source_score": None,
                "source_classification": None,
                "cura_score": risk.score,
                "cura_classification": risk.status,
            }
        )
    return rows


def _date_row(kind: str, report_id: str, raw_dates: dict, cura_date, expected) -> dict:
    if expected is None:
        status = "no_report"
    else:
        status = "match" if cura_date == expected else "date_mismatch"
    return {
        "kind": kind,
        "report_id": report_id,
        "status": status,
        "source_dates": raw_dates,
        "cura_report_date": None if cura_date is None else cura_date.isoformat(),
        "selection_date": None if expected is None else expected.isoformat(),
    }


class _Row:
    def __init__(self, mapping: dict):
        self.__dict__.update(mapping)


def compare_ihr_row(raw: dict) -> dict:
    row = _Row(raw)
    cura_blood = blood_report_from_row(row)
    cura_bio = bio_ai_from_row(row)
    reports = _unwrap_reports(raw.get("reports"))
    digital = None
    nested = reports.get("blood_report_raw")
    if isinstance(nested, dict):
        digital = nested
    elif isinstance(reports.get("digital_data"), list):
        digital = reports
    cura_markers = [] if cura_blood is None else cura_blood.markers
    markers = compare_markers(reports.get("blood_parameters"), digital, cura_markers)
    cura_date = None
    if cura_blood is not None:
        cura_date = cura_blood.report_date
    elif cura_bio is not None:
        cura_date = cura_bio.report_date
    return {
        "source": "individual_health_report",
        "report_id": str(raw.get("report_id") or ""),
        "user_id": raw.get("user_id"),
        "dates": _date_row(
            "individual_health_report",
            str(raw.get("report_id") or ""),
            {"created_at": _iso(raw.get("created_at")), "reports_created_at": _iso(reports.get("created_at"))},
            cura_date,
            None if cura_date is None and not markers else _row_report_date(row),
        ),
        "markers": markers,
        "bio_ai": compare_bio(raw.get("reports"), cura_bio),
    }


def compare_booking_row(raw: dict) -> dict:
    row = _Row(raw)
    cura = blood_report_from_booking_row(row)
    report_id = "" if raw.get("id") in (None, "") else f"blood-{raw.get('id')}"
    return {
        "source": "participant_blood_bookings",
        "report_id": report_id,
        "user_id": raw.get("user_id"),
        "dates": _date_row(
            "participant_blood_bookings",
            report_id,
            {
                "collection_date": _iso(raw.get("collection_date")),
                "collected_at": _iso(raw.get("collected_at")),
                "created_at": _iso(raw.get("created_at")),
            },
            None if cura is None else cura.report_date,
            None if cura is None else _booking_report_date(row),
        ),
        "markers": compare_markers(raw.get("blood_parameters"), raw.get("blood_report_raw"), [] if cura is None else cura.markers),
        "bio_ai": [],
    }


def _iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def discrepancy_count(report: dict) -> int:
    count = 0
    for record in report.get("records", []):
        date_status = (record.get("dates") or {}).get("status")
        if date_status and date_status not in {"match", "no_report"}:
            count += 1
        for row in record.get("markers", []):
            if row.get("status") != "match":
                count += 1
        for row in record.get("bio_ai", []):
            if row.get("status") != "match":
                count += 1
    return count


def reconcile_members(user_ids: list[int]) -> dict:
    records = []
    for user_id in user_ids:
        principal = AuthenticatedPrincipal(subject_id=str(user_id))
        for raw in fetch_ihr_rows(principal) or []:
            if int(raw.get("user_id") or 0) != user_id:
                continue
            records.append(compare_ihr_row(raw))
        for raw in fetch_blood_booking_rows(principal) or []:
            if int(raw.get("user_id") or 0) != user_id:
                continue
            records.append(compare_booking_row(raw))
    report = {"members": user_ids, "records": records, "read_only": True}
    report["discrepancies"] = discrepancy_count(report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only SuperShyft vs CURA health reconciliation")
    parser.add_argument("--user-ids", required=True, help="Comma-separated numeric SuperShyft user ids")
    args = parser.parse_args(argv)
    from app.core.config import settings

    if not (settings.supershyft_database_url or "").strip():
        print(
            "Reconciliation cannot be completed: SUPERSHYFT_DATABASE_URL is not set. "
            "No health rows were read or written.",
            file=sys.stderr,
        )
        return 2
    try:
        user_ids = [int(part.strip()) for part in args.user_ids.split(",") if part.strip()]
    except ValueError:
        print("User ids must be numeric SuperShyft user ids.", file=sys.stderr)
        return 2
    if not user_ids:
        print("Pass at least one authorised test member id.", file=sys.stderr)
        return 2
    try:
        report = reconcile_members(user_ids)
    except Exception as exc:
        print(f"Reconciliation cannot be completed: {type(exc).__name__}", file=sys.stderr)
        return 2
    json.dump(report, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 1 if report["discrepancies"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
