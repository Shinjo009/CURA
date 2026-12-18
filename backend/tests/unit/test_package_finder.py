"""Package questions are answered from SuperShyft's own package list, never by a model."""

import pytest
from fastapi.testclient import TestClient

from app.contracts.diagnostics import CatalogItemKind, DiagnosticCatalogItem
from app.core.config import settings
from app.main import app
from app.pipeline.package_finder import (
    about_a_test,
    asks_for_packages,
    find_packages,
    package_answer,
    tests_for_turn as resolve_turn,
    wanted_tests,
)

client = TestClient(app)


def _item(cid, name, tests, price, **extra):
    return DiagnosticCatalogItem(
        catalog_id=cid, kind=extra.pop("kind", CatalogItemKind.package), display_name=name, included_tests=tests,
        included_test_labels={key: key.upper() for key in tests}, price=price, **extra,
    )


CATALOG = [
    _item("1", "Thyroid Care", ["tsh", "t3", "t4"], 799, is_most_popular=False),
    _item("2", "Full Body", ["tsh", "hba1c", "ldl", "hdl", "vitamin_d"], 2499, is_most_popular=True, original_price=3999),
    _item("3", "Corporate Only", ["tsh", "t3", "t4"], 100, package_for="corporate"),
    _item("4", "Old Package", ["tsh"], 50, status="inactive"),
    _item("5", "Thyroid group", ["tsh", "t3", "t4"], 300, kind=CatalogItemKind.test_group),
]


@pytest.mark.parametrize("message", [
    "Is there any package available that covers the Thyroid Tests?", "What packages do you have?", "I want to book a test",
    "price of vitamin D test", "Do you have a liver test?", "kidney test kitna hai", "Where can I book this test?",
])
def test_package_questions_are_recognised(message):
    assert asks_for_packages(message)


@pytest.mark.parametrize("message", [
    "Is my thyroid result normal?", "What is TSH?", "I feel tired", "My vitamin D level is 18", "How much sleep do adults need?",
    "Is my heart rate okay?", "Help me fix my sleep schedule", "What should I eat in order to lower LDL?",
    "Do I need another package for my cholesterol?", "Should I get a thyroid test?",
])
def test_other_questions_are_not_package_questions(message):
    assert not asks_for_packages(message)


def test_only_packages_a_member_can_buy_are_listed_best_match_first():
    cards = find_packages(wanted_tests("thyroid package")[0], CATALOG)
    assert [card.name for card in cards] == ["Thyroid Care", "Full Body"]
    assert cards[0].matched_tests == ["TSH", "T3", "T4"]
    assert cards[1].original_price == 3999


def test_no_topic_lists_the_most_chosen_packages():
    assert find_packages([], CATALOG)[0].name == "Full Body"


def test_this_test_means_the_test_asked_about_earlier():
    keys, label = resolve_turn("Where can I book this test?", ["Test for Thyroids"])
    assert "tsh" in keys and label == "thyroid"
    assert resolve_turn("I want to book a test", ["Test for Thyroids"]) == ([], "")


def test_the_answer_uses_list_prices_and_never_guesses():
    text = package_answer(find_packages(wanted_tests("thyroid")[0], CATALOG), "thyroid")
    assert "**Thyroid Care**: ₹799" in text and "**Full Body**: ₹2,499" in text
    assert "couldn't find" in package_answer([], "liver") and "can't see" in package_answer([], "")


def test_a_package_question_gets_cards_and_no_model(monkeypatch):
    from app.pipeline import answer_generation as ag
    from app.pipeline import package_finder

    monkeypatch.setattr(package_finder, "_catalog", lambda: CATALOG)
    monkeypatch.setattr(settings, "enable_llm", True)
    monkeypatch.setattr(ag, "_complete_once", lambda *a, **k: pytest.fail("no model may write package details"))
    body = client.post("/api/chat", headers={"X-Cura-User-Id": "pk-1"}, json={"message": "Is there any thyroid package?"}).json()
    assert [card["name"] for card in body["meta"]["packages"]] == ["Thyroid Care", "Full Body"]
    assert "₹799" in body["answer"]


def test_a_test_name_answer_gets_package_cards_and_an_emergency_does_not(monkeypatch):
    from app.pipeline import package_finder

    monkeypatch.setattr(package_finder, "_catalog", lambda: CATALOG)
    body = client.post("/api/chat", headers={"X-Cura-User-Id": "pk-2"}, json={"message": "Test for Thyroids"}).json()
    assert body["meta"]["packages"][0]["name"] == "Thyroid Care"
    urgent = client.post("/api/chat", headers={"X-Cura-User-Id": "pk-3"}, json={"message": "I have chest pain, which package should I book?"}).json()
    assert urgent["meta"]["packages"] == [] and "112" in urgent["answer"]
    assert not about_a_test("Is my thyroid test normal?")


def test_real_members_never_see_the_sample_packages(monkeypatch):
    from app.pipeline import diagnostic_catalog
    from integrations.supershyft import diagnostics

    monkeypatch.setattr(settings, "health_provider", "supershyft")
    monkeypatch.setattr(settings, "supershyft_database_url", "postgresql://readonly@db/supershyft")
    monkeypatch.setattr(diagnostics, "fetch_supershyft_catalog", lambda: [])
    assert diagnostic_catalog.load_diagnostic_catalog() == []
    assert "can't see the package list" in package_answer(find_packages([], []), "")
