"""Idea scorer using Claude for 5-dimension evaluation."""

from __future__ import annotations

import logging
import sqlite3

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import SCORE_WEIGHTS
from ideaforge.db import (
    get_idea_by_id,
    get_unscored_ideas,
    update_idea_reality_data,
    update_idea_scores,
)
from ideaforge.models import Idea, ScoreDimensions
from ideaforge.prompts import SCORING_SYSTEM, format_scoring_prompt
from ideaforge.reality_check import check_idea_reality, format_reality_for_prompt

logger = logging.getLogger(__name__)


import re

# Keywords that indicate ideas Metroplex cannot build
_FRONTEND_PATTERNS = re.compile(
    r"\b(react|vue|angular|next\.?js|svelte|frontend|front.end|dashboard\s+ui|"
    r"web\s+app|mobile\s+app|ios|android|flutter|electron|tauri)\b",
    re.IGNORECASE,
)
_MULTISERVICE_PATTERNS = re.compile(
    r"\b(microservice|multi.service|docker.compose|kubernetes|k8s|"
    r"separate\s+frontend|separate\s+backend|distributed)\b",
    re.IGNORECASE,
)
_NON_PYTHON_PATTERNS = re.compile(
    r"\b(java\b|kotlin|swift|c\#|\.net|ruby\s+on\s+rails|php|golang|"
    r"unity|unreal)\b",
    re.IGNORECASE,
)

# Maximum factory_fit score when pattern is detected
_FACTORY_FIT_CAPS = {
    "frontend": 4.0,
    "multiservice": 3.0,
    "non_python": 5.0,
}


def apply_buildability_cap(scores: ScoreDimensions, idea_text: str) -> ScoreDimensions:
    """Cap factory_fit based on keyword detection in the idea description.

    The LLM prompt already instructs capping, but this enforces it
    deterministically as a safety net.
    """
    cap = 10.0
    if _FRONTEND_PATTERNS.search(idea_text):
        cap = min(cap, _FACTORY_FIT_CAPS["frontend"])
    if _MULTISERVICE_PATTERNS.search(idea_text):
        cap = min(cap, _FACTORY_FIT_CAPS["multiservice"])
    if _NON_PYTHON_PATTERNS.search(idea_text):
        cap = min(cap, _FACTORY_FIT_CAPS["non_python"])

    if scores.factory_fit > cap:
        logger.info(
            "  Buildability cap: factory_fit %.0f -> %.0f (keyword penalty)",
            scores.factory_fit, cap,
        )
        scores.factory_fit = cap

    return scores


def compute_weighted_score(scores: ScoreDimensions, weights: dict | None = None) -> float:
    """Compute weighted average from individual dimension scores.

    Args:
        scores: ScoreDimensions with per-dimension scores.
        weights: Optional weight dict. If None, uses dynamic weights from
                 weight_tuner (L5 B3), falling back to static SCORE_WEIGHTS.
    """
    if weights is None:
        weights = _get_scoring_weights()
    weighted = (
        scores.opportunity * weights.get("opportunity", SCORE_WEIGHTS["opportunity"])
        + scores.problem * weights.get("problem", SCORE_WEIGHTS["problem"])
        + scores.feasibility * weights.get("feasibility", SCORE_WEIGHTS["feasibility"])
        + scores.why_now * weights.get("why_now", SCORE_WEIGHTS["why_now"])
        + scores.competition * weights.get("competition", SCORE_WEIGHTS["competition"])
        + scores.factory_fit * weights.get("factory_fit", SCORE_WEIGHTS["factory_fit"])
    )
    return round(weighted, 2)


def _get_scoring_weights() -> dict:
    """Get active scoring weights, preferring dynamic weights from B3 tuner."""
    try:
        from ideaforge.config import get_db_path
        from ideaforge.weight_tuner import get_active_weights
        db_path = str(get_db_path())
        return get_active_weights(db_path)
    except Exception:
        return dict(SCORE_WEIGHTS)


def score_idea(
    client: ClaudeClient, idea: Idea, reality_data: dict | None = None
) -> ScoreDimensions | None:
    """Score a single idea via Claude.

    Args:
        client: Claude API client.
        idea: The idea to score.
        reality_data: Optional market reality data to inject into the prompt.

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

    # Inject reality data into the prompt when available
    if reality_data:
        reality_section = format_reality_for_prompt(reality_data)
        user_prompt = f"{user_prompt}\n\n{reality_section}"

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
            factory_fit=float(result.get("factory_fit", 5)),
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

        # Pre-score enrichment: get market reality data (non-blocking)
        reality_data = check_idea_reality(idea.title, idea.description)
        if reality_data is not None:
            update_idea_reality_data(conn, idea.id, reality_data)  # type: ignore[arg-type]
            logger.info("  Reality check: signal=%s, trend=%s",
                        reality_data.get("reality_signal"), reality_data.get("trend"))

        dimensions = score_idea(client, idea, reality_data=reality_data)
        if dimensions is None:
            continue

        # Apply deterministic buildability cap before weighted average
        idea_text = f"{idea.title} {idea.description} {idea.problem_statement}"
        dimensions = apply_buildability_cap(dimensions, idea_text)

        weighted = compute_weighted_score(dimensions)
        update_idea_scores(
            conn,
            idea.id,  # type: ignore[arg-type]
            opportunity=dimensions.opportunity,
            problem=dimensions.problem,
            feasibility=dimensions.feasibility,
            why_now=dimensions.why_now,
            competition=dimensions.competition,
            factory_fit=dimensions.factory_fit,
            weighted=weighted,
            rationale=dimensions.rationale,
        )
        scored += 1
        logger.info("  Score: %.1f (O:%.0f P:%.0f F:%.0f W:%.0f C:%.0f FF:%.0f)",
                     weighted, dimensions.opportunity, dimensions.problem,
                     dimensions.feasibility, dimensions.why_now, dimensions.competition,
                     dimensions.factory_fit)

    return scored
