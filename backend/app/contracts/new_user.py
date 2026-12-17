"""Words for the first screens of a member with no reports. Layout and icons belong to the app."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PackageChoice(BaseModel):
    """One thing to check. ``concern`` is the Packages page's own name for it.

    The app hides a choice when no listed package covers its concern.
    """

    id: str
    label: str
    concern: str
    ready_text: str
    # The goal to open when the member would rather talk first.
    goal_id: str | None = None


class FindTest(BaseModel):
    title: str
    description: str
    heading: str
    question: str
    choices: list[PackageChoice]
    unsure_label: str
    type_hint: str
    input_hint: str
    ready_heading: str
    steps: list[str]
    open_label: str
    later_label: str
    safety_note: str


class GoalAnswer(BaseModel):
    label: str
    # Sent to chat as the member's message.
    message: str


class Goal(BaseModel):
    id: str
    label: str
    said: str
    heading: str
    question: str
    answers: list[GoalAnswer]


class Goals(BaseModel):
    title: str
    items: list[Goal]
    input_hint: str
    nudge_text: str
    nudge_label: str


class ExamplePart(BaseModel):
    title: str
    text: str


class ExampleResult(BaseModel):
    title: str
    description: str
    heading: str
    badge: str
    report_label: str
    marker_name: str
    parts: list[ExamplePart]
    test_label: str
    goal_label: str


class NewUserContent(BaseModel):
    input_hint: str
    find_test: FindTest
    goals: Goals
    example: ExampleResult = Field(description="General words only. Never a value that could look like the member's own.")
