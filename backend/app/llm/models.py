from pydantic import BaseModel, Field

from app.contracts.recommendation import RecommendationCandidate


class LLMCompletion(BaseModel):
    text: str
    model: str
    provider: str


class LLMClaim(BaseModel):
    text: str
    evidence_codes: list[str] = Field(default_factory=list)


class LLMStructuredOutput(BaseModel):
    answer: str
    claims: list[LLMClaim] = Field(default_factory=list)
    recommendation_candidates: list[RecommendationCandidate] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(
        default_factory=list,
        description="Two to four next messages the member would send, unless the turn is urgent, closing, or nothing new remains. Not questions for the member to answer.",
    )
    safety_flags: list[str] = Field(default_factory=list)
    escalation: str | None = None
    parse_error: str | None = None
    finish_reason: str | None = None
    truncated: bool = False
    overall_summary: str | None = None
    themes: list[dict] = Field(default_factory=list)
    # Semantic response (same call): a short standalone summary and optional blocks that
    # reference evidence keys; the backend resolves values (app/pipeline/semantic_blocks.py).
    summary: str | None = None
    blocks: list[dict] = Field(default_factory=list)
