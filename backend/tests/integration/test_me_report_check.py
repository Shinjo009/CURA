"""GET /api/me must never call a member with reports a new user."""

import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.contracts.user import UserProfile
from app.main import app
from app.providers.registry import build_registry, set_registry

client = TestClient(app)


class _Named:
    def get_profile(self, principal):
        return UserProfile(subject_id=principal.subject_id, display_name="Asha", first_name="Asha")

    def available_topics(self, principal):
        return []


class _Rows:
    def __init__(self, rows=(), *, seconds=0.0, fail=False):
        self.rows, self.seconds, self.fail = list(rows), seconds, fail

    def query(self, *args, **kwargs):
        time.sleep(self.seconds)
        if self.fail:
            raise RuntimeError("database down")
        return self.rows


class _NoLife:
    def query(self, *args, **kwargs):
        return None


def _blood():
    from app.contracts.blood import BloodReport

    return BloodReport(report_id="r1", subject_id="x", report_date=date(2026, 10, 1), markers=[])


@pytest.fixture
def me():
    def call(user, *, blood, bio):
        reg = build_registry()
        reg.users, reg.blood, reg.bio_ai, reg.lifestyle = _Named(), blood, bio, _NoLife()
        reg.questionnaires = _Rows()
        set_registry(reg)
        started = time.perf_counter()
        res = client.get("/api/me", headers={"X-Cura-User-Id": user})
        assert res.status_code == 200
        return res.json(), time.perf_counter() - started

    yield call
    set_registry(None)


def test_first_open_with_nothing_cached_sees_the_reports():
    """The reported bug: the first visit said no reports, the second said reports."""
    from app.providers.cache import invalidate_health_data

    invalidate_health_data("demo-user-001")
    body = client.get("/api/me", headers={"X-Cura-User-Id": "demo-user-001"}).json()
    assert body["home"]["screen"] == "has_results"
    assert body["capabilities"]["has_blood_report"] is True
    assert body["capabilities"]["has_bio_ai_report"] is True
    assert body["home"]["id"] != "no_reports"


def test_no_reports_is_said_only_after_both_reads_finish(me):
    body, _ = me("check-none", blood=_Rows(), bio=_Rows())
    assert body["home"]["screen"] == "new_user"
    assert body["home"]["id"] == "no_reports"


def test_one_report_is_enough_even_if_the_other_read_fails(me):
    body, _ = me("check-one", blood=_Rows([_blood()]), bio=_Rows(fail=True))
    assert body["home"]["screen"] == "has_results"


@pytest.mark.parametrize(
    "blood,bio",
    [
        (_Rows(fail=True), _Rows()),
        (_Rows(), _Rows(fail=True)),
        (_Rows(fail=True), _Rows(fail=True)),
        (_Rows(seconds=2), _Rows()),
        (_Rows(), _Rows(seconds=2)),
    ],
)
def test_a_slow_or_failed_read_is_unknown_and_does_not_hold_the_screen(me, blood, bio):
    body, elapsed = me("check-unknown", blood=blood, bio=bio)
    assert body["home"]["screen"] == "unknown"
    assert body["home"]["id"] == "welcome"
    assert elapsed < 1.0


def test_unreadable_profile_is_unknown():
    from app.core.errors import ProviderUnavailableError

    class Boom:
        def get_profile(self, principal):
            raise ProviderUnavailableError("down")

    reg = build_registry()
    reg.users = Boom()
    set_registry(reg)
    try:
        body = client.get("/api/me", headers={"X-Cura-User-Id": "5"}).json()
        assert body["home"]["screen"] == "unknown"
    finally:
        set_registry(None)


def test_answered_questionnaire_is_reported(me):
    from types import SimpleNamespace

    reg = build_registry()
    reg.users, reg.blood, reg.bio_ai, reg.lifestyle = _Named(), _Rows(), _Rows(), _NoLife()
    reg.questionnaires = _Rows([SimpleNamespace(answers=["x"])])
    set_registry(reg)
    body = client.get("/api/me", headers={"X-Cura-User-Id": "check-quiz"}).json()
    assert body["capabilities"]["has_questionnaire"] is True
    assert body["home"]["screen"] == "new_user"
