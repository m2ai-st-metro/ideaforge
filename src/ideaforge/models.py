"""Pydantic models for IdeaForge data structures."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class SignalType(str, Enum):
    PAIN_POINT = "pain_point"
    WISH = "wish"
    SOLUTION_REQUEST = "solution_request"
    COMPLAINT = "complaint"


class Signal(BaseModel):
    """A Reddit post classified as a market signal."""

    id: int | None = None
    signal_id: str  # sig_{subreddit}_{post_id}
    subreddit: str
    post_id: str
    title: str
    selftext: str = ""
    author: str = ""
    url: str = ""
    score: int = 0
    num_comments: int = 0
    created_utc: float = 0.0
    signal_type: SignalType
    matched_keywords: list[str] = Field(default_factory=list)
    harvested_at: datetime | None = None
    processed: bool = False
    batch_id: str | None = None


class ArtifactType(str, Enum):
    TOOL = "tool"               # MCP server / deterministic utility (legacy tech rubric)
    AGENT = "agent"             # AI persona with judgment capabilities (legacy tech rubric)
    PRODUCT = "product"         # Digital product (legacy tech rubric)
    CCOS_AGENT = "ccos_agent"   # CCOS agent — the only artifact type under the life_domain rubric
    DISMISS = "dismiss"         # Not worth building in any form


class IdeaStatus(str, Enum):
    UNSCORED = "unscored"
    SCORED = "scored"
    CLASSIFIED = "classified"
    EXPORTED = "exported"
    DISMISSED = "dismissed"


class Idea(BaseModel):
    """A product idea synthesized from signals."""

    id: int | None = None
    title: str
    description: str
    problem_statement: str
    target_audience: str
    source_signals: list[str] = Field(default_factory=list)
    source_subreddits: list[str] = Field(default_factory=list)
    signal_count: int = 0
    opportunity_score: float | None = None
    problem_score: float | None = None
    feasibility_score: float | None = None
    why_now_score: float | None = None
    competition_score: float | None = None
    factory_fit_score: float | None = None
    weighted_score: float | None = None
    score_rationale: dict | None = None
    artifact_type: ArtifactType | None = None
    route_rationale: str | None = None
    route_confidence: float | None = None
    struggling_user: str | None = None
    classified_at: datetime | None = None
    status: IdeaStatus = IdeaStatus.UNSCORED
    synthesized_at: datetime | None = None
    scored_at: datetime | None = None
    exported_at: datetime | None = None
    ultra_magnus_id: str | None = None
    claimed_by: str | None = None
    claimed_at: str | None = None
    signal_source: str = "unknown"
    reality_data: dict | None = None
    strategic_theme: str | None = None
    # R-A 1.6 (2026-05-12): the synthesizer packs these, the scorer leaves
    # them alone, and the Builder anchors on them. Dedicated columns
    # replace the prior score_rationale JSON-envelope shuttle (R2 RED).
    agentic_relief: str | None = None
    weight_hint: str | None = None


class RouteResult(BaseModel):
    """Classification output from Claude."""

    artifact_type: ArtifactType
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    struggling_user: str


class ScoreDimensions(BaseModel):
    """Score output from Claude for a single idea."""

    opportunity: float = Field(ge=0, le=10)
    problem: float = Field(ge=0, le=10)
    feasibility: float = Field(ge=0, le=10)
    why_now: float = Field(ge=0, le=10)
    competition: float = Field(ge=0, le=10)
    factory_fit: float = Field(ge=0, le=10, default=5.0)
    rationale: dict[str, str] = Field(default_factory=dict)


class PipelineStatus(BaseModel):
    """Summary of the current pipeline state."""

    total_signals: int = 0
    unprocessed_signals: int = 0
    processed_signals: int = 0
    total_ideas: int = 0
    unscored_ideas: int = 0
    scored_ideas: int = 0
    classified_ideas: int = 0
    dismissed_ideas: int = 0
    exported_ideas: int = 0
    classified_by_type: dict[str, int] = Field(default_factory=dict)
    top_ideas: list[Idea] = Field(default_factory=list)
