"""Idea scorer using Claude for 5-dimension evaluation."""

from __future__ import annotations

import logging
import sqlite3

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import SCORE_WEIGHTS
from ideaforge.db import get_idea_by_id, get_unscored_ideas, update_idea_scores
from ideaforge.models import Idea, ScoreDimensions
from ideaforge.prompts import SCORING_SYSTEM, format_scoring_prompt

logger = logging.getLogger(__name__)


def compute_weighted_score(scores: ScoreDimensions) -> float:
    """Compute weighted average from individual dimension scores."""
    weighted = (
        scores.opportunity * SCORE_WEIGHTS["opportunity"]
        + scores.problem * SCORE_WEIGHTS["problem"]
        + scores.feasibility * SCORE_WEIGHTS["feasibility"]
        + scores.why_now * SCORE_WEIGHTS["why_now"]
        + scores.competition * SCORE_WEIGHTS["competition"]
    )
    return round(weighted, 2)


def score_idea(client: ClaudeClient, idea: Idea) -> ScoreDimensions | None:
    """Score a single idea via Claude.

    Returns ScoreDimensions on success, None on failure.
    """
    idea_dict = {
        "title": idea.title,
        "description": idea.description,
        "problem_statement": idea.problem_statement,
        "target_audience": idea.target_audience,
        "signal_count": idea.signal_count,
        "source_subreddits": idea.source_subreddits,
    }
    user_prompt = format_scoring_prompt(idea_dict)

    try:
        result = client.generate_json(SCORING_SYSTEM, user_prompt)
    except ValueError as e:
        logger.error("Scoring failed for idea '%s': %s", idea.title, e)
        return None

    if not isinstance(result, dict):
        logger.warning("Expected dict from Claude scoring, got %s", type(result).__name__)
        return None

    try:
        return ScoreDimensions(
            opportunity=float(result.get("opportunity", 0)),
            problem=float(result.get("problem", 0)),
            feasibility=float(result.get("feasibility", 0)),
            why_now=float(result.get("why_now", 0)),
            competition=float(result.get("competition", 0)),
            rationale=result.get("rationale", {}),
        )
    except (ValueError, TypeError) as e:
        logger.error("Failed to parse scores for '%s': %s", idea.title, e)
        return None


def run_scoring(
    conn: sqlite3.Connection,
    client: ClaudeClient | None = None,
    idea_id: int | None = None,
    dry_run: bool = False,
) -> int:
    """Score unscored ideas (or a specific idea).

    Args:
        conn: Database connection.
        client: Optional ClaudeClient (created if not provided).
        idea_id: If set, score only this idea.
        dry_run: If True, count ideas to score but don't call Claude.

    Returns:
        Number of ideas scored.
    """
    if idea_id is not None:
        idea = get_idea_by_id(conn, idea_id)
        if idea is None:
            logger.error("Idea #%d not found", idea_id)
            return 0
        ideas = [idea]
    else:
        ideas = get_unscored_ideas(conn)

    if not ideas:
        logger.info("No ideas to score")
        return 0

    if dry_run:
        return len(ideas)

    if client is None:
        client = ClaudeClient()

    scored = 0
    for idea in ideas:
        logger.info("Scoring idea #%d: %s", idea.id, idea.title)
        dimensions = score_idea(client, idea)
        if dimensions is None:
            continue

        weighted = compute_weighted_score(dimensions)
        update_idea_scores(
            conn,
            idea.id,  # type: ignore[arg-type]
            opportunity=dimensions.opportunity,
            problem=dimensions.problem,
            feasibility=dimensions.feasibility,
            why_now=dimensions.why_now,
            competition=dimensions.competition,
            weighted=weighted,
            rationale=dimensions.rationale,
        )
        scored += 1
        logger.info("  Score: %.1f (O:%.0f P:%.0f F:%.0f W:%.0f C:%.0f)",
                     weighted, dimensions.opportunity, dimensions.problem,
                     dimensions.feasibility, dimensions.why_now, dimensions.competition)

    return scored
