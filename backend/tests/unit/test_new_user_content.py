import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pipeline.home_welcome import build_home_welcome
from app.pipeline.new_user_content import NEW_USER_CONTENT as C

client = TestClient(app)
MESSAGES = [answer.message for goal in C.goals.items for answer in goal.answers]


def test_choices_are_sent_only_to_a_member_known_to_have_no_reports():
    assert build_home_welcome("Asha", has_reports=False).new_user == C
    assert build_home_welcome("Asha", has_reports=True).new_user is None
    assert build_home_welcome("Asha", has_reports=None).new_user is None


def test_first_visit_introduces_cura_and_a_later_visit_does_not():
    first = build_home_welcome("Asha", has_reports=False)
    assert first.heading == "Hi Asha, I'm CURA"
    old_talk = SimpleNamespace(title="Sleep", updated_at=datetime(2026, 11, 20, tzinfo=timezone.utc))
    later = build_home_welcome(
        "Asha", has_reports=False, conversations=[old_talk], now=datetime(2026, 12, 3, tzinfo=timezone.utc)
    )
    assert "I'm CURA" not in later.heading


@pytest.mark.parametrize("number,message", list(enumerate(MESSAGES)))
def test_every_goal_choice_reaches_an_answer_without_personal_data(number, message):
    """A choice CURA offers must not end in "I don't have enough information"."""
    body = client.post(
        "/api/chat", headers={"X-Cura-User-Id": f"new-user-choice-{number}"}, json={"message": message}
    ).text
    for dead_end in ("enough supported", "No matching blood result", "don't have your", "No personal"):
        assert dead_end not in body


def test_ids_join_up_and_words_stay_simple():
    goals = {goal.id for goal in C.goals.items}
    assert {choice.goal_id for choice in C.find_test.choices if choice.goal_id} <= goals
    blob = C.model_dump_json()
    assert not re.search("[\u2013\u2014]", blob)
    assert "diagnos" not in blob.lower()
