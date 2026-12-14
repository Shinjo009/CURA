"""Overview cache identity: one member, no stale overwrite, no model call."""

from datetime import datetime, timezone

from app.pipeline.overview_cache import invalidate_overview, publish_overview, read_current_overview
from app.providers.cache import invalidate_health_data
from app.snapshot.cache import _store


def _payload(blood_id: str, question: str) -> dict:
    return {
        "available": True,
        "state": "ready",
        "provenance": {"blood_report_id": blood_id},
        "priorities": [{"category_id": "liver_health", "title": question, "detail": "d", "icon": "i", "tone": "attention"}],
        "categories": [{"id": "liver_health", "status": "worth_attention"}],
    }


def test_members_do_not_share_an_overview():
    publish_overview("member-a", _payload("r1", "How is my liver?"), 1.0)
    publish_overview("member-b", _payload("r9", "How is my heart?"), 1.0)
    assert read_current_overview("member-a")["provenance"]["blood_report_id"] == "r1"
    assert read_current_overview("member-b")["provenance"]["blood_report_id"] == "r9"


def test_a_slower_older_build_cannot_replace_a_newer_overview():
    publish_overview("member-a", _payload("new", "How is my liver?"), started_at=20.0)
    publish_overview("member-a", _payload("old", "Give your liver some attention"), started_at=10.0)
    current = read_current_overview("member-a")
    assert current["provenance"]["blood_report_id"] == "new"
    assert current["priorities"][0]["title"] == "How is my liver?"


def test_invalidating_health_data_drops_the_overview_pointer():
    publish_overview("member-a", _payload("r1", "How is my liver?"), 1.0)
    invalidate_health_data("member-a")
    assert read_current_overview("member-a") is None


def test_explicit_overview_invalidation_is_per_member():
    publish_overview("member-a", _payload("r1", "How is my liver?"), 1.0)
    publish_overview("member-b", _payload("r2", "How is my heart?"), 1.0)
    invalidate_overview("member-a")
    assert read_current_overview("member-a") is None
    assert read_current_overview("member-b")["provenance"]["blood_report_id"] == "r2"


def test_an_older_snapshot_does_not_overwrite_a_newer_one():
    class Snap:
        def __init__(self, built_at, version):
            self.built_at = built_at
            self.version = version

        def model_dump_json(self):
            return '{"snapshot_version": "%s"}' % self.version

    class Store:
        def __init__(self):
            self.body = None

        def _set(self, key, body, ttl):
            self.body = body

    store = Store()
    newer = Snap(datetime(2026, 6, 2, tzinfo=timezone.utc), "new")
    older = Snap(datetime(2026, 6, 1, tzinfo=timezone.utc), "old")

    def read(store, key):
        if store.body is None:
            return None
        return newer

    import app.snapshot.cache as cache

    original = cache._read
    cache._read = read
    try:
        _store(store, "k", newer, 10)
        _store(store, "k", older, 10)
    finally:
        cache._read = original
    assert "new" in store.body
