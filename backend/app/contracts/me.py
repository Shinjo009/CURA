from typing import Literal

from pydantic import BaseModel, Field

from app.contracts.new_user import NewUserContent
from app.contracts.starters import StarterQuestionSet


class MeCapabilities(BaseModel):
    has_blood_report: bool = False
    has_bio_ai_report: bool = False
    has_questionnaire: bool = False
    has_nutrition: bool = False
    has_health_scenario: bool = False
    has_health_goals: bool = False
    # Speech-to-text is configured on this deployment (VOICE_ENABLED + STT_PROVIDER).
    voice_input: bool = False


class LastConversation(BaseModel):
    """The chat to reopen from "Let's pick up where we left off"."""

    id: str
    title: str


class HomeWelcome(BaseModel):
    """Heading and the one line under the name on the CURA home screen."""

    id: str
    # Which home the app should open. "unknown" means the report check did not finish or
    # failed: show a neutral welcome, never the new user screen.
    screen: Literal["new_user", "has_results", "unknown"] = "unknown"
    heading: str
    primary: str
    supporting: str
    # Present only when screen is "new_user".
    new_user: NewUserContent | None = None
    # Present only when the line under the name offers to pick up the last chat.
    last_conversation: LastConversation | None = None


class MeResponse(BaseModel):
    user_id: str | int
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    greeting: str
    profile_available: bool = False
    capabilities: MeCapabilities = Field(default_factory=MeCapabilities)
    starters: StarterQuestionSet = Field(default_factory=StarterQuestionSet)
    home: HomeWelcome
