"""Idea scorer using Claude for 5-dimension evaluation."""

from __future__ import annotations

import logging
import sqlite3

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import SCORE_WEIGHTS, get_db_path
from ideaforge.db import (
    get_idea_by_id,
    get_unscored_ideas,
    update_idea_scores,
)
from ideaforge.models import Idea, ScoreDimensions
from ideaforge.prompts import SCORING_SYSTEM, format_scoring_prompt
from ideaforge.reality_check import format_reality_for_prompt  # used when reality_data passed in directly
from ideaforge.source_tracker import should_skip_source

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


def deflate_inflated_dimensions(scores: ScoreDimensions) -> ScoreDimensions:
    """Apply post-hoc deflation to dimensions that LLMs consistently over-score.

    Empirical data (N=206) shows problem, why_now, and factory_fit cluster
    70%+ in the 7-9 range. This applies a gentle linear squeeze to those
    dimensions, mapping [0,10] -> [0,10] but pulling the 6-8 midrange down
    by ~1 point. Scores at 0 and 10 are unchanged.

    Formula per dimension: score' = score * (1 - penalty) + floor * penalty
    where penalty is small (0.1-0.15) and floor is 0. This is equivalent
    to: score' = score * deflation_factor.
    """
    DEFLATION = {
        "problem": 0.85,      # 7 -> 5.95, 8 -> 6.8, 5 -> 4.25
        "why_now": 0.80,      # 7 -> 5.6, 8 -> 6.4, 5 -> 4.0
        "factory_fit": 0.88,  # 8 -> 7.04, 9 -> 7.92, 5 -> 4.4
    }

    original_p, original_w, original_f = scores.problem, scores.why_now, scores.factory_fit

    scores.problem = round(min(10.0, max(0.0, scores.problem * DEFLATION["problem"])), 1)
    scores.why_now = round(min(10.0, max(0.0, scores.why_now * DEFLATION["why_now"])), 1)
    scores.factory_fit = round(min(10.0, max(0.0, scores.factory_fit * DEFLATION["factory_fit"])), 1)

    if (scores.problem != original_p or scores.why_now != original_w
            or scores.factory_fit != original_f):
        logger.info(
            "  Deflation: problem %.0f->%.1f, why_now %.0f->%.1f, factory_fit %.0f->%.1f",
            original_p, scores.problem, original_w, scores.why_now,
            original_f, scores.factory_fit,
        )

    return scores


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
        dims = ScoreDimensions(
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

    # Reject all-zero dimensions (Nemotron-3 echo/template failure)
    numeric_dims = [dims.opportunity, dims.problem, dims.feasibility,
                    dims.why_now, dims.competition, dims.factory_fit]
    if all(d == 0 for d in numeric_dims):
        logger.error(
            "All dimensions are 0 for '%s' -- likely LLM echo failure, rejecting",
            idea.title,
        )
        return None

    # Reject if rationale contains literal template placeholders
    rationale_str = str(dims.rationale)
    if "1-2 sentence reasoning" in rationale_str:
        logger.error(
            "Rationale contains template placeholder for '%s' -- LLM echoed prompt, rejecting",
            idea.title,
        )
        return None

    return dims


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

    db_path = str(get_db_path())
    scored = 0
    skipped_depri = 0
    for idea in ideas:
        # Skip ideas from deprioritized sources (saves LLM calls)
        source = idea.signal_source or "unknown"
        if source != "unknown" and should_skip_source(source, db_path):
            logger.info("Skipping idea #%d '%s' — source '%s' is deprioritized",
                        idea.id, idea.title, source)
            skipped_depri += 1
            continue

        logger.info("Scoring idea #%d: %s", idea.id, idea.title)

        # Reality-check disabled 2026-04-15: idea-reality-mcp is orphaned
        # ultra-magnus-era infra. 4 of 8 sub-score fetchers are 100% dead and
        # the GitHub-search aggregator floors empty results to 0, producing a
        # bimodal cluster (78% of ideas in the <30 bucket) that polluted the
        # scorer prompt rather than grounding it. No active dashboard, no
        # owner, no remediation path. Module + DB column kept for historical
        # blobs; new ideas score without reality enrichment.
        reality_data = None

        dimensions = score_idea(client, idea, reality_data=reality_data)
        if dimensions is None:
            continue

        # Apply post-hoc deflation for historically inflated dimensions
        dimensions = deflate_inflated_dimensions(dimensions)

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

    if skipped_depri:
        logger.info("Skipped %d ideas from deprioritized sources", skipped_depri)

    return scored
