"""The reconciliation report compares stored columns with CURA's mapped records."""

from scripts.reconcile_supershyft import compare_bio, compare_booking_row, compare_ihr_row, compare_markers


def test_agreeing_marker_matches_cura():
    parameters = [{"group_name": "Iron", "tests": [{"test_name": "Serum iron", "value": 68.6, "unit": "µg/dL"}]}]
    digital = {"digital_data": [{"test_name": "Serum iron", "value": 68.6, "unit": "µg/dL"}]}
    from integrations.supershyft.mapping import markers_from_booking_payload

    rows = compare_markers(parameters, digital, markers_from_booking_payload(parameters, digital))
    assert rows[0]["status"] == "match"
    assert rows[0]["cura"]["value"] == 68.6


def test_conflicting_marker_is_reported_not_resolved():
    parameters = [{"group_name": "Iron", "tests": [{"test_name": "Serum iron", "value": 19.6, "unit": "µg/dL"}]}]
    digital = {"digital_data": [{"test_name": "Serum iron", "value": 68.6, "unit": "µg/dL"}]}
    from integrations.supershyft.mapping import markers_from_booking_payload

    rows = compare_markers(parameters, digital, markers_from_booking_payload(parameters, digital))
    assert rows[0]["status"] == "stored_conflict_disclosed"
    assert rows[0]["blood_parameters"]["value"] == 19.6
    assert rows[0]["digital_data"]["value"] == 68.6
    assert {rows[0]["cura"]["value"], rows[0]["cura"]["disputed_value"]} == {19.6, 68.6}


def test_bio_age_and_risk_are_copied():
    blob = {
        "metabolic_age": 46,
        "diseases": [{"code": "diabetes", "name": "Diabetes", "risk_score_scaled": 0.22, "status": "low"}],
    }
    from integrations.supershyft.mapping import bio_ai_from_row

    class Row:
        report_id = "9"
        assessment_instance_id = None
        engagement_id = None
        report_url = None
        created_at = "2026-06-12"
        reports = blob

    rows = compare_bio(blob, bio_ai_from_row(Row()))
    assert {row["status"] for row in rows} == {"match"}


def test_ihr_and_booking_dates_follow_the_existing_selection():
    ihr = compare_ihr_row(
        {
            "report_id": 4,
            "user_id": 7,
            "created_at": "2026-09-20T00:00:00",
            "reports": {
                "blood_parameters": [{"group_name": "Lipids", "tests": [{"test_name": "HDL", "value": 38, "unit": "mg/dL"}]}],
                "metabolic_age": 46,
            },
        }
    )
    booking = compare_booking_row(
        {
            "id": 3,
            "user_id": 7,
            "collection_date": "2026-09-20",
            "created_at": "2026-09-21",
            "blood_parameters": [{"group_name": "Lipids", "tests": [{"test_name": "HDL", "value": 38, "unit": "mg/dL"}]}],
        }
    )
    assert ihr["dates"]["status"] == "match"
    assert ihr["dates"]["cura_report_date"] == "2026-09-20"
    assert booking["dates"]["status"] == "match"
    assert booking["report_id"] == "blood-3"
    assert booking["markers"][0]["status"] == "match"
