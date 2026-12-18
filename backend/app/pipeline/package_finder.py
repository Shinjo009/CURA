"""Answers package questions from SuperShyft's own package list.

"Is there any package that covers thyroid tests?" was sent to the model, which had no package data
and said so. The list comes from the read-only database (diagnostic_package with its tests), only
packages a member can see (active and public). Names, prices and tests are never written by a model.
"""

from __future__ import annotations

import re

from app.contracts.chat import PackageCard
from app.contracts.diagnostics import CatalogItemKind, DiagnosticCatalogItem
from app.pipeline.lab_parameters import FAMILY_MEMBERS, display_name_for, match_lab_keys, related_keys_ordered

# Words people use for a group of tests, and the tests each one means.
_TOPICS: list[tuple[re.Pattern, str, tuple[str, ...]]] = [
    (re.compile(r"\bthyroids?\b", re.I), "thyroid", FAMILY_MEMBERS["thyroid_labs"]),
    (re.compile(r"\b(?:liver|lft)\b", re.I), "liver", (*FAMILY_MEMBERS["liver"], "ggt", "alp", "albumin")),
    (re.compile(r"\b(?:kidneys?|kft|rft|renal)\b", re.I), "kidney", FAMILY_MEMBERS["kidney"]),
    (re.compile(r"\b(?:diabetes|diabetic|sugar|glucose)\b", re.I), "blood sugar", ("hba1c", *FAMILY_MEMBERS["glucose"])),
    (re.compile(r"\b(?:heart|cholesterol|lipids?)\b", re.I), "cholesterol", FAMILY_MEMBERS["lipid_panel"]),
    (re.compile(r"\b(?:anaemia|anemia|iron)\b", re.I), "iron", (*FAMILY_MEMBERS["iron"], "hemoglobin")),
    (re.compile(r"\b(?:cbc|complete blood count|blood count|hemogram|haemogram)\b", re.I), "blood count", FAMILY_MEMBERS["cbc"]),
    (re.compile(r"\bvitamins\b", re.I), "vitamin", ("vitamin_d", "vitamin_b12")),
]

_TEST_WORD = r"(?:tests?|packages?|checkups?|check ups?|health checks?|panels?|profiles?)"
_NEAR = r"(?:" + _TEST_WORD + r"|this|that|it|them|one)"
_ASKS = re.compile(
    r"\bpackages?\b"
    r"|\b(?:book|booking|buy)\b.{0,30}\b" + _NEAR + r"\b|\b" + _TEST_WORD + r"\b.{0,20}\bbook(?:ing)?\b"
    r"|\b(?:price|prices|cost|costs|charges?|fees?|kitna|kitne)\b.{0,40}\b" + _NEAR + r"\b"
    r"|\b" + _TEST_WORD + r"\b.{0,40}\b(?:price|prices|cost|costs|charges?|fees?|kitna|kitne)\b"
    r"|\bhow much\b.{0,15}\b(?:is|does|do|for)\b.{0,30}\b" + _TEST_WORD + r"\b"
    r"|\b(?:do you|does supershyft|can i|where can i|where do i|how can i|is there|are there|any)\b.{0,40}"
    r"\b(?:get|have|offer|provide|available|covers?|includes?|do)\b.{0,30}\b" + _TEST_WORD + r"\b"
    r"|\b" + _TEST_WORD + r"\b.{0,30}\b(?:available|offered|do you have)\b",
    re.I,
)
# Whether the member needs a test is a clinical question, answered by the usual path with its checks.
_NEEDS_ADVICE = re.compile(r"\b(?:do i need|should i|is it worth|worth it|do i have to|is it necessary)\b", re.I)
# A question about the member's own result is not a shopping question.
_OWN_RESULT = re.compile(r"\b(?:my|mera|meri)\s+(?:\w+\s+){0,3}(?:result|report|level|value|reading|score)s?\b", re.I)
_POINTS_BACK = re.compile(r"\b(?:this|that|these|those|it|them|same)\b", re.I)
_MAX_CARDS = 3


def asks_for_packages(message: str | None) -> bool:
    text = message or ""
    return bool(_ASKS.search(text)) and not _OWN_RESULT.search(text) and not _NEEDS_ADVICE.search(text)


def about_a_test(message: str | None) -> bool:
    """ "CBC", "Test for thyroids", "What is a vitamin D test?". Not a question about the member's own result."""
    from app.pipeline.test_name import only_a_test_name

    text = message or ""
    if re.search(r"\b(?:my|mera|meri|mine)\b", text, re.I):
        return False
    return only_a_test_name(text) or bool(re.search(r"\btests?\b", text, re.I) and wanted_tests(text)[0])


def wanted_tests(message: str | None) -> tuple[list[str], str]:
    """The tests a message names, and a short label for them. Empty when it names none."""
    text = message or ""
    keys: list[str] = []
    labels: list[str] = []
    for pattern, label, members in _TOPICS:
        if pattern.search(text):
            keys.extend(members)
            labels.append(label)
    for key in match_lab_keys(text):
        expanded = related_keys_ordered(key) or [key]
        keys.extend(expanded)
        if not any(member in keys[: -len(expanded)] for member in expanded):
            labels.append(display_name_for(key) or key.replace("_", " "))
    keys = list(dict.fromkeys(keys))
    labels = list(dict.fromkeys(labels))
    return keys, _join(labels)


def tests_for_turn(message: str, earlier: list[str]) -> tuple[list[str], str]:
    """"Where can I book this test?" means the test from an earlier question."""
    keys, label = wanted_tests(message)
    if keys or not _POINTS_BACK.search(message or ""):
        return keys, label
    for previous in reversed(earlier[-3:]):
        keys, label = wanted_tests(previous)
        if keys:
            return keys, label
    return [], ""


def find_packages(keys: list[str], catalog: list[DiagnosticCatalogItem] | None = None) -> list[PackageCard]:
    items = [item for item in (catalog if catalog is not None else _catalog()) if _sold(item)]
    if not keys:
        ranked = sorted(items, key=lambda item: (not item.is_most_popular, item.price is None, item.price or 0))
        return [_card(item, []) for item in ranked[:_MAX_CARDS]]
    scored = []
    for item in items:
        hits = [key for key in keys if key in item.included_tests]
        if hits:
            scored.append((item, hits))
    scored.sort(key=lambda pair: (-len(pair[1]), not pair[0].is_most_popular, pair[0].price is None, pair[0].price or 0))
    return [_card(item, hits) for item, hits in scored[:_MAX_CARDS]]


def package_answer(cards: list[PackageCard], label: str) -> str:
    if not cards and label:
        return (
            f"I couldn't find a package with {label} tests in the list right now, so I won't guess.\n\n"
            "- Open **Packages** from the menu at the bottom to see everything on offer.\n"
            "- Or tell me another test you'd like, and I'll check for it."
        )
    if not cards:
        return (
            "I can't see the package list right now, so I won't guess.\n\n"
            "- Open **Packages** from the menu at the bottom. Each package shows its price and what it checks."
        )
    if label:
        count = "This package includes" if len(cards) == 1 else f"These {len(cards)} packages include"
        opening = f"Yes. {count} {label} tests:"
    else:
        opening = "Here are some of our most chosen packages:"
    lines = [f"- {_line(card)}" for card in cards]
    closing = "Tap a package below to see everything it checks and book it, or open **Packages** to see them all."
    if not label:
        closing += " Tell me what you'd like to check, such as thyroid, sugar or vitamins, and I'll narrow it down."
    return opening + "\n\n" + "\n".join(lines) + "\n\n" + closing


def _line(card: PackageCard) -> str:
    parts = [f"**{card.name}**"]
    if card.price is not None:
        parts[0] += f": {_rupees(card.price)}"
    if card.matched_tests:
        shown = card.matched_tests[:4]
        more = card.test_count - len(shown)
        tail = f", and {more} more test{'s' if more != 1 else ''}" if more > 0 else ""
        parts.append(f"Includes {', '.join(shown)}{tail}.")
    elif card.test_count:
        parts.append(f"Checks {card.test_count} things.")
    return (parts[0] + "." if len(parts) == 1 else parts[0] + ". " + parts[1]).replace("..", ".")


def _rupees(value: float) -> str:
    whole = int(round(value))
    digits = str(whole)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"₹{digits}"


def _card(item: DiagnosticCatalogItem, hits: list[str]) -> PackageCard:
    return PackageCard(
        id=str(item.catalog_id),
        name=item.display_name,
        price=item.price,
        original_price=item.original_price if item.original_price and item.price and item.original_price > item.price else None,
        matched_tests=[item.included_test_labels.get(key) or display_name_for(key) or key for key in hits],
        test_count=len(item.included_tests),
        most_popular=bool(item.is_most_popular),
    )


def _sold(item: DiagnosticCatalogItem) -> bool:
    status = (item.status or "active").strip().lower()
    return item.kind == CatalogItemKind.package and status in {"active", "available"} and (item.package_for or "public") == "public"


def _catalog() -> list[DiagnosticCatalogItem]:
    from app.pipeline.diagnostic_catalog import load_diagnostic_catalog

    try:
        return load_diagnostic_catalog()
    except Exception:  # noqa: BLE001 - no package list means a safe "can't see it" reply
        return []


def _join(labels: list[str]) -> str:
    if len(labels) <= 1:
        return labels[0] if labels else ""
    return ", ".join(labels[:-1]) + " and " + labels[-1]
