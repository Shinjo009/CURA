from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.pipeline.home_welcome import build_home_welcome

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def _talk(title, when):
    return SimpleNamespace(id=f"conv-{title}", title=title, updated_at=when)


def test_new_results_are_the_two_lines_under_the_name():
    home = build_home_welcome(
        "Neha",
        has_reports=True,
        conversations=[_talk("Nutrition guidance", datetime(2026, 11, 1, tzinfo=timezone.utc))],
        latest_report_at=date(2026, 11, 19),
        now=NOW,
    )
    assert home.id == "new_report"
    assert home.heading == "Hi Neha 👋"
    assert home.primary == "Your new health results are here!"
    assert home.supporting.startswith("Let's understand what your body is telling you")


def test_recent_conversation_uses_one_line_under_the_name():
    home = build_home_welcome(
        "Neha",
        has_reports=True,
        conversations=[_talk("Nutrition guidance", datetime(2026, 12, 1, tzinfo=timezone.utc))],
        latest_report_at=date(2026, 11, 19),
        now=NOW,
    )
    assert home.id == "continue_conversation"
    assert home.heading == "Good to see you again, Neha 👋"
    assert home.primary == "Let's pick up where we left off."
    assert home.supporting == ""
    assert "Last time" not in (home.heading + home.primary + home.supporting)


def test_heart_health_title_does_not_say_your_my():
    from app.pipeline.home_welcome import natural_topic

    assert natural_topic("My Heart Health") == "your heart health"
    assert natural_topic("your my Heart Health") == "your heart health"


def test_first_visit_with_reports_does_not_claim_new_results():
    home = build_home_welcome("Pratheek", has_reports=True, conversations=[], now=NOW)
    assert home.id == "first_with_reports"
    assert home.heading == "Hi Pratheek 👋"
    assert home.primary == "Let's get to know your health, together."


def test_picking_up_where_we_left_off_names_the_chat_to_open():
    older = _talk("Vitamin D foods", datetime(2026, 11, 28, tzinfo=timezone.utc))
    latest = _talk("Test for Thyroids", datetime(2026, 12, 1, tzinfo=timezone.utc))
    home = build_home_welcome("Yukti", has_reports=False, conversations=[older, latest], now=NOW)
    assert home.id == "continue_conversation" and home.screen == "new_user"
    assert home.last_conversation is not None
    assert home.last_conversation.title == "Test for Thyroids"
    assert home.last_conversation.id == str(latest.id)
    assert build_home_welcome("Yukti", has_reports=False, conversations=[], now=NOW).last_conversation is None
