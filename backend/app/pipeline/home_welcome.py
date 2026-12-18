"""Home-screen lines for GET /api/me.

The heading and one line under the name come from the member's name, reports,
and whether they have talked in CURA. Conversation titles are not shown as a recap.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

from app.contracts.me import HomeWelcome

_SENSITIVE = re.compile(
    r"\b(suicid|self-harm|emergency|chest pain|cancer|tumou?r|hiv|pregnan|miscarriage|"
    r"depress|anxiety|panic|medication|dose|diagnos|symptom|sexual|std|sti|abuse|overdose)\b",
    re.I,
)
_DEFAULT_TITLE = re.compile(r"^(cura conversation|new conversation)$", re.I)


def _heading(name: str | None, named: str, plain: str) -> str:
    return named.format(name=name) if name else plain


def natural_topic(title: str | None) -> str | None:
    """A short recap phrase such as 'your heart health'. Does not prepend 'your' onto 'my'."""
    text = re.sub(r"\s+", " ", title or "").strip()
    if not text or len(text) > 80 or _SENSITIVE.search(text) or _DEFAULT_TITLE.match(text):
        return None
    if "?" in text:
        return None
    # Classification sentences are not topics. "Give your immune health some attention"
    # must not become a starter question.
    if re.match(r"^(give|please|try|keep|pay|consider|focus)\b", text, re.I):
        return None
    while True:
        stripped = re.sub(r"^(my|your)\s+", "", text, flags=re.I).strip()
        if stripped == text:
            break
        text = stripped
    if not text:
        return None
    words = text.split()
    if len(words) > 6:
        return None
    if all(word[:1].isupper() for word in words if word[:1].isalpha()):
        text = " ".join(word.lower() for word in words)
    else:
        text = text[:1].lower() + text[1:]
    return f"your {text}"


def recent_safe_topic(conversations: list, now: datetime | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    ordered = sorted(
        conversations or [],
        key=lambda item: _when(item) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    for item in ordered:
        updated = _when(item)
        if updated is None or (now - updated).days > 7:
            continue
        topic = natural_topic(getattr(item, "title", None))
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


def _last_conversation(conversations: list | None):
    """Without a chat to open, "pick up where we left off" promises something the screen can't do."""
    from app.contracts.me import LastConversation

    dated = [item for item in conversations or [] if _when(item) and getattr(item, "id", None)]
    if not dated:
        return None
    last = max(dated, key=_when)
    title = " ".join(str(getattr(last, "title", "") or "").split())
    if not title or title.lower() in {"new conversation", "new chat", "untitled"}:
        return None
    return LastConversation(id=str(last.id), title=title[:80])


def home_screen(has_reports: bool | None) -> str:
    if has_reports is None:
        return "unknown"
    return "has_results" if has_reports else "new_user"


def build_home_welcome(
    first_name: str | None,
    *,
    has_reports: bool | None,
    conversations: list | None = None,
    latest_report_at: datetime | None = None,
    now: datetime | None = None,
) -> HomeWelcome:
    """``has_reports`` is None when the check did not finish. That is not "no reports"."""
    home = _welcome(
        first_name,
        has_reports=has_reports,
        conversations=conversations,
        latest_report_at=latest_report_at,
        now=now,
    )
    update: dict = {"screen": home_screen(has_reports)}
    if home.id == "continue_conversation":
        update["last_conversation"] = _last_conversation(conversations)
        if update["last_conversation"] is None:
            update["primary"] = "What would you like to talk about today?"
    if update["screen"] == "new_user":
        from app.pipeline.new_user_content import NEW_USER_CONTENT

        update["new_user"] = NEW_USER_CONTENT
    return home.model_copy(update=update)


def _welcome(
    first_name: str | None,
    *,
    has_reports: bool | None,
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
    recent = bool(talked and last_talk and (now - last_talk).days <= 7)

    if has_reports is None and not recent and not away:
        kind = "welcome"
    elif not talked and has_reports:
        kind = "first_with_reports"
    elif not talked and not has_reports:
        kind = "no_reports"
    elif new_results:
        kind = "new_report"
    elif away:
        kind = "long_absence"
    elif recent:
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
        first_time = not talked
        return HomeWelcome(
            id=kind,
            heading=_heading(name, "Hi {name}, I'm CURA", "Hi, I'm CURA")
            if first_time
            else _heading(name, "Welcome back, {name} 👋", "Welcome back 👋"),
            primary="Your health companion. What brings you here today?" if first_time else "What brings you here today?",
            supporting="",
        )
    if kind == "welcome":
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
            supporting="",
        )
    return HomeWelcome(
        id="returning",
        heading=_heading(name, "Welcome back, {name} 👋", "Welcome back 👋"),
        primary="The more you understand your health, the better it gets.",
        supporting="Whether you're curious about your results, looking to build healthier habits, or simply have a question, I'm here to help.",
    )
