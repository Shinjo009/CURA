"""Home-screen lines for GET /api/me.

The three lines used to live in the web app. This chooses the same situations
from what the server already knows: the member's name, whether they have reports,
and their CURA conversations.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

from app.contracts.me import HomeWelcome

_SENSITIVE = re.compile(
    r"\b(suicid|self-harm|emergency|chest pain|cancer|tumou?r|hiv|pregnan|miscarriage|depress|anxiety|panic|medication|dose|diagnos|symptom|sexual|std|sti|abuse|overdose)\b",
    re.I,
)


def _heading(name: str | None, named: str, plain: str) -> str:
    return named.format(name=name) if name else plain


def _safe_topic(title: str | None) -> str | None:
    text = re.sub(r"\s+", " ", title or "").strip()
    if not text or len(text) > 80 or _SENSITIVE.search(text):
        return None
    if "?" in text or len(text.split(" ")) > 6:
        return None
    if text.lower().startswith("your "):
        return text
    return f"your {text[:1].lower()}{text[1:]}"


def _recent_topic(conversations: list, now: datetime) -> str | None:
    ordered = sorted(conversations, key=lambda item: _when(item) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    for item in ordered:
        updated = _when(item)
        if updated is None or (now - updated).days > 7:
            continue
        topic = _safe_topic(getattr(item, "title", None))
        if topic:
            return topic
    return None


def _as_datetime(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    return None


def _when(item) -> datetime | None:
    value = getattr(item, "updated_at", None)
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def build_home_welcome(
    first_name: str | None,
    *,
    has_reports: bool,
    conversations: list | None = None,
    latest_report_at: datetime | None = None,
    now: datetime | None = None,
) -> HomeWelcome:
    name = (first_name or "").strip() or None
    now = now or datetime.now(timezone.utc)
    conversations = list(conversations or [])
    talked = bool(conversations)
    last_talk = max((_when(item) for item in conversations if _when(item)), default=None)
    report_at = _as_datetime(latest_report_at)
    new_results = bool(has_reports and talked and report_at and last_talk and report_at > last_talk)
    away = bool(talked and last_talk and (now - last_talk).days >= 30)
    topic = _recent_topic(conversations, now) if talked else None

    if not talked and has_reports:
        kind = "first_with_reports"
    elif not talked and not has_reports:
        kind = "no_reports"
    elif new_results:
        kind = "new_report"
    elif away:
        kind = "long_absence"
    elif topic:
        kind = "continue_conversation"
    elif not has_reports:
        kind = "no_reports"
    else:
        kind = "returning"

    if kind == "first_with_reports":
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "Hi {name} 👋", "Hi there 👋"),
            primary="Let's get to know your health, together.",
            supporting="Your health is more than just numbers on a report. I'm here to help you understand what they mean, how they connect, and what you can do to feel your best.",
        )
    if kind == "new_report":
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "Hi {name} 👋", "Hi there 👋"),
            primary="Your new health results are here!",
            supporting="Let's understand what your body is telling you, what these results mean for your everyday life, and what you can do next.",
        )
    if kind == "long_absence":
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "It's been a while, {name} 👋", "It's been a while 👋"),
            primary="How have you been?",
            supporting="Today is a good day to reconnect with your health. Let's see where you are and take it one step at a time.",
        )
    if kind == "no_reports":
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "Hi {name} 👋", "Hi there 👋"),
            primary="Better health begins with curiosity.",
            supporting="From understanding your body to building healthier everyday habits, there's so much we can explore together. Feel free to ask me anything about your health.",
        )
    if kind == "continue_conversation":
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "Good to see you again, {name} 👋", "Good to see you again 👋"),
            primary="Let's pick up where we left off.",
            supporting=f"Last time, we talked about {topic}. We can explore it a little further or talk about something new today.",
        )
    return HomeWelcome(
        id="returning",
        heading=_heading(name, "Welcome back, {name} 👋", "Welcome back 👋"),
        primary="The more you understand your health, the better it gets.",
        supporting="Whether you're curious about your results, looking to build healthier habits, or simply have a question, I'm here to help.",
    )
