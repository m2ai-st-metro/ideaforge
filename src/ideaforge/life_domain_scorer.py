"""Life-domain idea scorer (2026-05-08).

Sibling to scorer.py. Scores ideas where scoring_rubric='life_domain' on five
factors (relatability, plausibility, weight, audience, novelty), each 0-10.
Weighted average lands on the same 0-10 scale used by Metroplex's
ideaforge_reader, so downstream consumers don't need rubric-aware logic.

Single combined LLM call (the five factors are interpretively interdependent).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import LIFE_DOMAIN_WEIGHTS, get_db_path
from ideaforge.db import get_connection
from ideaforge.models import IdeaStatus
from ideaforge.prompts import (
    LIFE_DOMAIN_SCORING_SYSTEM,
    format_life_domain_scoring_prompt,
)

logger = logging.getLogger(__name__)

FACTORS = ("relatability", "plausibility", "weight", "audience", "novelty")


def compute_life_domain_weighted_score(scores: dict, weights: dict | None = None) -> float:
    """Weighted average of the 5 factors, all on 0-10. Result is 0-10."""
    weights = weights or LIFE_DOMAIN_WEIGHTS
    weighted = sum(
        float(scores.get(factor, 0.0)) * weights.get(factor, 0.0)
        for factor in FACTORS
    )
    return round(weighted, 2)


def _row_to_idea_dict(row: sqlite3.Row) -> dict:
    """Pull the fields needed for prompt formatting from a raw row."""
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "problem_statement": row["problem_statement"] or "",
        "target_audience": row["target_audience"] or "",
        "struggling_user": (
            row["struggling_user"] if "struggling_user" in row.keys() else None
        ),
    }


def _get_unscored_life_domain_ideas(conn: sqlite3.Connection) -> list[dict]:
    """Fetch unscored ideas tagged for the life-domain rubric."""
    rows = conn.execute(
        """SELECT * FROM ideas
           WHERE status = ? AND scoring_rubric = 'life_domain'
           ORDER BY signal_count DESC, id ASC""",
        (IdeaStatus.UNSCORED.value,),
    ).fetchall()
    return [_row_to_idea_dict(r) for r in rows]


def _get_unscored_life_domain_idea_by_id(
    conn: sqlite3.Connection, idea_id: int
) -> dict | None:
    row = conn.execute(
        "SELECT * FROM ideas WHERE id = ? AND scoring_rubric = 'life_domain'",
        (idea_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_idea_dict(row)


def _parse_scores(result: dict, title: str) -> dict | None:
    """Parse and validate the LLM response. Mirrors scorer.score_idea guards."""
    if not isinstance(result, dict):
        logger.warning(
            "Expected dict from life-domain scoring, got %s",
            type(result).__name__,
        )
        return None

    parsed: dict[str, float] = {}
    try:
        for factor in FACTORS:
            val = float(result.get(factor, 0))
            if not (0.0 <= val <= 10.0):
                logger.error(
                    "Factor '%s' out of range for '%s': %s", factor, title, val,
                )
                return None
            parsed[factor] = val
    except (ValueError, TypeError) as e:
        logger.error("Failed to parse life-domain scores for '%s': %s", title, e)
        return None

    rationale = result.get("rationale", {})
    if not isinstance(rationale, dict):
        rationale = {}

    # Reject all-zero (LLM echo / template failure)
    if all(parsed[f] == 0.0 for f in FACTORS):
        logger.error(
            "All factors are 0 for '%s' -- likely LLM echo failure, rejecting",
            title,
        )
        return None

    # Reject literal template placeholders
    rationale_str = str(rationale)
    placeholders = ("1-2 concrete sentences", "<1-2 concrete sentences", "<0-10>")
    if any(ph in rationale_str for ph in placeholders):
        logger.error(
            "Rationale contains template placeholder for '%s' -- LLM echoed prompt, "
            "rejecting", title,
        )
        return None

    parsed["rationale"] = rationale  # type: ignore[assignment]
    return parsed


def score_life_domain_idea(
    client: ClaudeClient, idea: dict
) -> dict | None:
    """Score a single life-domain idea via the configured LLM client.

    Returns a dict with 5 numeric factors plus 'rationale', or None on failure.
    """
    user_prompt = format_life_domain_scoring_prompt(idea)
    try:
        result = client.generate_json(LIFE_DOMAIN_SCORING_SYSTEM, user_prompt)
    except ValueError as e:
        logger.error("Life-domain scoring failed for '%s': %s", idea.get("title"), e)
        return None
    return _parse_scores(result, idea.get("title", "<untitled>"))


def _update_life_domain_scores(
    conn: sqlite3.Connection,
    idea_id: int,
    scores: dict,
    weighted: float,
) -> None:
    """Idempotent UPDATE writing the 5 factor columns + weighted_score + status."""
    rationale_json = json.dumps(scores.get("rationale", {}))
    conn.execute(
        """UPDATE ideas SET
            relatability_score = ?,
            plausibility_score = ?,
            weight_score = ?,
            audience_score = ?,
            novelty_score = ?,
            weighted_score = ?,
            score_rationale = ?,
            status = ?,
            scored_at = ?
        WHERE id = ?""",
        (
            scores["relatability"],
            scores["plausibility"],
            scores["weight"],
            scores["audience"],
            scores["novelty"],
            weighted,
            rationale_json,
            IdeaStatus.SCORED.value,
            datetime.now(timezone.utc).isoformat(),
            idea_id,
        ),
    )
    conn.commit()


def run_life_domain_scoring(
    db_path: Path | str | None = None,
    model: str | None = None,
    dry_run: bool = False,
    *,
    conn: sqlite3.Connection | None = None,
    client: ClaudeClient | None = None,
    idea_id: int | None = None,
) -> list[dict]:
    """Score unscored ideas with scoring_rubric='life_domain'.

    Public entry point — mirrors scorer.run_scoring but returns a list of dicts
    summarizing each scored idea (id, title, factors, weighted_score) so callers
    (CLI, tests, dispatch wrappers) can introspect results without re-querying.
    """
    own_conn = False
    if conn is None:
        path = Path(db_path) if db_path is not None else get_db_path()
        conn = get_connection(path)
        own_conn = True

    try:
        if idea_id is not None:
            idea = _get_unscored_life_domain_idea_by_id(conn, idea_id)
            if idea is None:
                logger.error(
                    "Life-domain idea #%d not found (or not tagged life_domain)",
                    idea_id,
                )
                return []
            ideas = [idea]
        else:
            ideas = _get_unscored_life_domain_ideas(conn)

        if not ideas:
            logger.info("No life-domain ideas to score")
            return []

        if dry_run:
            return [
                {"id": i["id"], "title": i["title"], "dry_run": True}
                for i in ideas
            ]

        if client is None:
            client = ClaudeClient(model=model) if model else ClaudeClient()

        results: list[dict] = []
        for idea in ideas:
            logger.info("Scoring life-domain idea #%d: %s", idea["id"], idea["title"])
            scores = score_life_domain_idea(client, idea)
            if scores is None:
                continue
            weighted = compute_life_domain_weighted_score(scores)
            _update_life_domain_scores(conn, idea["id"], scores, weighted)
            results.append({
                "id": idea["id"],
                "title": idea["title"],
                "relatability": scores["relatability"],
                "plausibility": scores["plausibility"],
                "weight": scores["weight"],
                "audience": scores["audience"],
                "novelty": scores["novelty"],
                "weighted_score": weighted,
            })
            logger.info(
                "  Score: %.1f (R:%.1f P:%.1f W:%.1f A:%.1f N:%.1f)",
                weighted,
                scores["relatability"], scores["plausibility"],
                scores["weight"], scores["audience"], scores["novelty"],
            )
        return results
    finally:
        if own_conn:
            conn.close()
