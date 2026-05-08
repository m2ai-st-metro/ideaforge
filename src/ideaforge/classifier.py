"""Idea classifier using Claude for JTBD-based artifact type routing."""

from __future__ import annotations

import logging
import sqlite3

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import (
    DISMISS_THRESHOLD,
    LIFE_DOMAIN_INCLUSION_THRESHOLD,
    ROUTE_THRESHOLDS,
)
from ideaforge.db import (
    get_idea_by_id,
    get_scored_unclassified_ideas,
    update_idea_classification,
)
from ideaforge.models import ArtifactType, Idea, IdeaStatus, RouteResult
from ideaforge.prompts import CLASSIFY_SYSTEM, format_classify_prompt

logger = logging.getLogger(__name__)


def classify_idea(client: ClaudeClient, idea: Idea) -> RouteResult | None:
    """Classify a single scored idea via Claude.

    Returns RouteResult on success, None on failure.
    """
    idea_dict = {
        "title": idea.title,
        "description": idea.description,
        "problem_statement": idea.problem_statement,
        "target_audience": idea.target_audience,
        "opportunity_score": idea.opportunity_score,
        "problem_score": idea.problem_score,
        "feasibility_score": idea.feasibility_score,
        "why_now_score": idea.why_now_score,
        "competition_score": idea.competition_score,
        "weighted_score": idea.weighted_score,
        "score_rationale": idea.score_rationale,
        "signal_count": idea.signal_count,
    }
    user_prompt = format_classify_prompt(idea_dict)

    try:
        result = client.generate_json(CLASSIFY_SYSTEM, user_prompt)
    except ValueError as e:
        logger.error("Classification failed for idea '%s': %s", idea.title, e)
        return None

    if not isinstance(result, dict):
        logger.warning("Expected dict from Claude classification, got %s", type(result).__name__)
        return None

    try:
        route = RouteResult(
            artifact_type=ArtifactType(result["artifact_type"]),
            confidence=float(result.get("confidence", 0)),
            rationale=result.get("rationale", ""),
            struggling_user=result.get("struggling_user", ""),
        )
    except (ValueError, KeyError, TypeError) as e:
        logger.error("Failed to parse classification for '%s': %s", idea.title, e)
        return None

    # Apply threshold guardrails AFTER Claude's classification
    route = _apply_thresholds(route, idea.weighted_score or 0.0)
    return route


def _apply_thresholds(route: RouteResult, weighted_score: float) -> RouteResult:
    """Force dismiss if score is below thresholds, regardless of Claude's opinion."""
    # Below absolute minimum — dismiss everything
    if weighted_score < DISMISS_THRESHOLD:
        if route.artifact_type != ArtifactType.DISMISS:
            return RouteResult(
                artifact_type=ArtifactType.DISMISS,
                confidence=route.confidence,
                rationale=(
                    f"Score {weighted_score:.1f} below minimum threshold "
                    f"{DISMISS_THRESHOLD}. Original: {route.rationale}"
                ),
                struggling_user=route.struggling_user,
            )
        return route

    # Check type-specific threshold
    if route.artifact_type != ArtifactType.DISMISS:
        type_threshold = ROUTE_THRESHOLDS.get(route.artifact_type.value)
        if type_threshold is not None and weighted_score < type_threshold:
            return RouteResult(
                artifact_type=ArtifactType.DISMISS,
                confidence=route.confidence,
                rationale=(
                    f"Score {weighted_score:.1f} below {route.artifact_type.value} threshold "
                    f"{type_threshold}. Original: {route.rationale}"
                ),
                struggling_user=route.struggling_user,
            )

    return route


def _get_classifiable_ideas(conn: sqlite3.Connection) -> list[Idea]:
    """Get all ideas that can be (re-)classified: scored, classified, or dismissed.

    EXPORTED ideas are excluded — they have already been claimed by an
    external system (e.g. Metroplex) and re-classifying them would
    overwrite their status, causing data corruption.
    """
    from ideaforge.db import _row_to_idea

    rows = conn.execute(
        "SELECT * FROM ideas WHERE status IN (?, ?, ?) AND claimed_by IS NULL ORDER BY weighted_score DESC",
        (
            IdeaStatus.SCORED.value,
            IdeaStatus.CLASSIFIED.value,
            IdeaStatus.DISMISSED.value,
        ),
    ).fetchall()
    return [_row_to_idea(row) for row in rows]


# Keyword-to-theme mapping for lightweight goal traceability.
# No LLM call needed — simple pattern match on title + description.
THEME_KEYWORDS: dict[str, list[str]] = {
    "developer_tools": ["cli", "linter", "formatter", "debug", "sdk", "api", "devtool", "codebase", "compiler", "ide"],
    "ai_infrastructure": ["llm", "model", "embedding", "rag", "vector", "agent", "prompt", "fine-tun", "inference", "gpu"],
    "content_creation": ["blog", "video", "podcast", "social media", "content", "newsletter", "writing", "creator"],
    "productivity": ["workflow", "automat", "schedule", "task", "notif", "dashboard", "monitor", "track"],
    "education": ["learn", "course", "tutor", "quiz", "flashcard", "study", "teach", "training"],
    "automation": ["scraper", "bot", "pipeline", "cron", "webhook", "integration", "sync", "etl"],
}


def infer_strategic_theme(title: str, description: str, artifact_type: str | None = None) -> str:
    """Infer a strategic theme from idea title and description via keyword matching.

    Returns the best-matching theme, or 'other' if no strong match.
    """
    text = f"{title} {description}".lower()
    scores: dict[str, int] = {}
    for theme, keywords in THEME_KEYWORDS.items():
        scores[theme] = sum(1 for kw in keywords if kw in text)

    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    if scores[best] == 0:
        return "other"
    return best


def run_classification(
    conn: sqlite3.Connection,
    client: ClaudeClient | None = None,
    idea_id: int | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> int:
    """Classify scored but unclassified ideas.

    Args:
        conn: Database connection.
        client: Optional ClaudeClient (created if not provided).
        idea_id: If set, classify only this idea.
        dry_run: If True, count ideas to classify but don't call Claude.
        force: If True, re-classify already-classified ideas.

    Returns:
        Number of ideas classified.
    """
    if idea_id is not None:
        idea = get_idea_by_id(conn, idea_id)
        if idea is None:
            logger.error("Idea #%d not found", idea_id)
            return 0
        if not force and idea.status not in (IdeaStatus.SCORED,):
            logger.error(
                "Idea #%d has status '%s' — use --force to re-classify",
                idea_id, idea.status.value,
            )
            return 0
        ideas = [idea]
    elif force:
        ideas = _get_classifiable_ideas(conn)
    else:
        ideas = get_scored_unclassified_ideas(conn)

    if not ideas:
        logger.info("No ideas to classify")
        return 0

    if dry_run:
        return len(ideas)

    if client is None:
        client = ClaudeClient()

    classified = 0
    for idea in ideas:
        logger.info("Classifying idea #%d: %s", idea.id, idea.title)

        # Look up the row's scoring_rubric (not on the Idea pydantic model yet).
        rubric_row = conn.execute(
            "SELECT scoring_rubric FROM ideas WHERE id = ?", (idea.id,),
        ).fetchone()
        rubric = (
            (rubric_row["scoring_rubric"] if rubric_row is not None else None)
            or "tech"
        )

        if rubric == "life_domain":
            # Life-domain rows skip the JTBD tool/agent/product decision tree.
            # Threshold-based: weighted_score >= 6.0 → product, else dismiss.
            score = idea.weighted_score or 0.0
            if score >= LIFE_DOMAIN_INCLUSION_THRESHOLD:
                artifact = ArtifactType.PRODUCT
                rationale = (
                    f"Life-domain idea passed inclusion threshold "
                    f"({score:.2f} >= {LIFE_DOMAIN_INCLUSION_THRESHOLD}). "
                    f"Routed to product."
                )
            else:
                artifact = ArtifactType.DISMISS
                rationale = (
                    f"Life-domain idea below inclusion threshold "
                    f"({score:.2f} < {LIFE_DOMAIN_INCLUSION_THRESHOLD}). Dismissed."
                )
            theme = infer_strategic_theme(
                idea.title, idea.description, artifact.value,
            )
            update_idea_classification(
                conn,
                idea.id,  # type: ignore[arg-type]
                artifact_type=artifact,
                rationale=rationale,
                confidence=1.0,
                struggling_user=idea.struggling_user or "",
                strategic_theme=theme,
            )
            classified += 1
            logger.info(
                "  → %s (life_domain, score: %.2f, theme: %s)",
                artifact.value.upper(), score, theme,
            )
            continue

        # Tech rubric: existing JTBD path, untouched.
        route = classify_idea(client, idea)
        if route is None:
            continue

        theme = infer_strategic_theme(
            idea.title, idea.description, route.artifact_type.value
        )
        update_idea_classification(
            conn,
            idea.id,  # type: ignore[arg-type]
            artifact_type=route.artifact_type,
            rationale=route.rationale,
            confidence=route.confidence,
            struggling_user=route.struggling_user,
            strategic_theme=theme,
        )
        classified += 1
        logger.info(
            "  → %s (confidence: %.0f%%, theme: %s) — %s",
            route.artifact_type.value.upper(),
            route.confidence * 100,
            theme,
            route.struggling_user,
        )

    return classified
