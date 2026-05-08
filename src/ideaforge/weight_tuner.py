"""Outcome-Informed Scoring Weight Tuner (L5 B3).

Adjusts IdeaForge scoring weights based on actual build outcomes.
Each build outcome is a labeled training example. Over MIN_SAMPLE_SIZE
outcomes, the weight vector converges toward a configuration that
maximizes correlation between weighted_score and build success.

The loop: IdeaForge scores idea -> Metroplex builds it -> outcome feeds
back -> scoring weights adjust -> next similar idea scores differently.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import datetime, timezone

from ideaforge.config import SCORE_WEIGHTS

logger = logging.getLogger(__name__)

# --- Constants ---
MIN_SAMPLE_SIZE = 30     # Minimum ideas with build_outcome before tuning activates
LEARNING_RATE = 0.1      # How aggressively to adjust weights
MIN_WEIGHT = 0.05        # No dimension drops below 5%
MAX_WEIGHT = 0.40        # No dimension exceeds 40%
MIN_IMPROVEMENT = 0.02   # 2% correlation improvement required to apply

DIMENSIONS = ["opportunity", "problem", "feasibility", "why_now", "competition", "factory_fit"]


def _get_connection(db_path: str) -> sqlite3.Connection:
    """Get a database connection with row factory."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_tables(conn: sqlite3.Connection) -> None:
    """Ensure the scoring_weights and build_outcome column exist."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scoring_weights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            weights TEXT NOT NULL,
            correlation REAL,
            sample_size INTEGER NOT NULL,
            applied_at TEXT NOT NULL
        )
    """)
    # Safe migration: add build_outcome column if missing
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN build_outcome TEXT DEFAULT NULL")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists


def get_active_weights(db_path: str) -> dict:
    """Read latest weights from scoring_weights table.

    If none exist or sample_size < MIN_SAMPLE_SIZE, return static defaults.
    """
    try:
        conn = _get_connection(db_path)
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT weights, sample_size FROM scoring_weights ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()

        if row is None:
            return dict(SCORE_WEIGHTS)

        sample_size = row["sample_size"]
        if sample_size < MIN_SAMPLE_SIZE:
            return dict(SCORE_WEIGHTS)

        weights = json.loads(row["weights"])
        # Validate all dimensions present
        for dim in DIMENSIONS:
            if dim not in weights:
                return dict(SCORE_WEIGHTS)

        return weights
    except Exception as e:
        logger.warning("Failed to get active weights, using defaults: %s", e)
        return dict(SCORE_WEIGHTS)


def _pearson_correlation(x: list[float], y: list[float]) -> float:
    """Compute Pearson correlation coefficient between two lists."""
    n = len(x)
    if n < 3:
        return 0.0

    mean_x = sum(x) / n
    mean_y = sum(y) / n

    numerator = sum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, y))
    denom_x = math.sqrt(sum((xi - mean_x) ** 2 for xi in x))
    denom_y = math.sqrt(sum((yi - mean_y) ** 2 for yi in y))

    if denom_x == 0 or denom_y == 0:
        return 0.0

    return numerator / (denom_x * denom_y)


def compute_dimension_correlations(db_path: str) -> dict:
    """Compute Pearson correlation between each dimension score and binary outcome.

    For ideas with build_outcome, 1=published, 0=failed.
    Returns dict of dimension -> correlation.
    """
    conn = _get_connection(db_path)
    _ensure_tables(conn)

    # PARTIAL INTEGRATION (2026-05-08): scoping the legacy tuner to tech-rubric
    # rows only. Life-domain ideas use a different score basis (relatability,
    # plausibility, weight, audience, novelty) that does NOT correlate with the
    # legacy 6 dims, so feeding them through this tuner would corrupt the
    # learned weights. A dedicated life-domain tuner is out of scope for this
    # patch — track as follow-up.
    rows = conn.execute("""
        SELECT opportunity_score, problem_score, feasibility_score,
               why_now_score, competition_score, factory_fit_score,
               build_outcome
        FROM ideas
        WHERE build_outcome IS NOT NULL
        AND opportunity_score IS NOT NULL
        AND COALESCE(scoring_rubric, 'tech') = 'tech'
    """).fetchall()
    conn.close()

    if len(rows) < 3:
        return {dim: 0.0 for dim in DIMENSIONS}

    # Binary outcome: published=1, everything else=0
    outcomes = [1.0 if r["build_outcome"] == "published" else 0.0 for r in rows]

    correlations = {}
    dim_cols = {
        "opportunity": "opportunity_score",
        "problem": "problem_score",
        "feasibility": "feasibility_score",
        "why_now": "why_now_score",
        "competition": "competition_score",
        "factory_fit": "factory_fit_score",
    }

    for dim, col in dim_cols.items():
        values = [float(r[col]) if r[col] is not None else 5.0 for r in rows]
        correlations[dim] = round(_pearson_correlation(values, outcomes), 4)

    return correlations


def _normalize_weights(weights: dict) -> dict:
    """Normalize weights to sum to 1.0."""
    total = sum(weights.values())
    if total == 0:
        # Equal weights fallback
        n = len(weights)
        return {k: 1.0 / n for k in weights}
    return {k: round(v / total, 4) for k, v in weights.items()}


def _compute_weighted_correlation(weights: dict, db_path: str) -> float:
    """Compute correlation between weighted_score (using given weights) and outcome."""
    conn = _get_connection(db_path)
    _ensure_tables(conn)

    # PARTIAL INTEGRATION (2026-05-08): tech-rubric only — see compute_dimension_correlations.
    rows = conn.execute("""
        SELECT opportunity_score, problem_score, feasibility_score,
               why_now_score, competition_score, factory_fit_score,
               build_outcome
        FROM ideas
        WHERE build_outcome IS NOT NULL
        AND opportunity_score IS NOT NULL
        AND COALESCE(scoring_rubric, 'tech') = 'tech'
    """).fetchall()
    conn.close()

    if len(rows) < 3:
        return 0.0

    dim_cols = {
        "opportunity": "opportunity_score",
        "problem": "problem_score",
        "feasibility": "feasibility_score",
        "why_now": "why_now_score",
        "competition": "competition_score",
        "factory_fit": "factory_fit_score",
    }

    weighted_scores = []
    outcomes = []
    for r in rows:
        ws = sum(
            weights.get(dim, 0) * (float(r[col]) if r[col] is not None else 5.0)
            for dim, col in dim_cols.items()
        )
        weighted_scores.append(ws)
        outcomes.append(1.0 if r["build_outcome"] == "published" else 0.0)

    return _pearson_correlation(weighted_scores, outcomes)


def tune_weights(db_path: str) -> dict | None:
    """Tune scoring weights based on build outcome correlations.

    Returns new weights if applied, None if no improvement or insufficient data.
    """
    conn = _get_connection(db_path)
    _ensure_tables(conn)

    # Check sample size — tech rubric only (see compute_dimension_correlations note).
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM ideas "
        "WHERE build_outcome IS NOT NULL "
        "AND COALESCE(scoring_rubric, 'tech') = 'tech'"
    ).fetchone()
    sample_size = row["cnt"]
    conn.close()

    if sample_size < MIN_SAMPLE_SIZE:
        logger.info(
            "Weight tuning: insufficient data (%d/%d outcomes)",
            sample_size, MIN_SAMPLE_SIZE,
        )
        return None

    # Get current weights and correlations
    current_weights = get_active_weights(db_path)
    correlations = compute_dimension_correlations(db_path)
    current_correlation = _compute_weighted_correlation(current_weights, db_path)

    # Adjust weights based on correlations
    new_weights = {}
    for dim in DIMENSIONS:
        adjustment = correlations.get(dim, 0.0) * LEARNING_RATE
        new_val = current_weights.get(dim, 1.0 / len(DIMENSIONS)) + adjustment
        new_val = max(MIN_WEIGHT, min(MAX_WEIGHT, new_val))
        new_weights[dim] = new_val

    new_weights = _normalize_weights(new_weights)

    # Check if new weights improve correlation
    new_correlation = _compute_weighted_correlation(new_weights, db_path)

    improvement = new_correlation - current_correlation
    if improvement < MIN_IMPROVEMENT:
        logger.info(
            "Weight tuning: no significant improvement (%.4f -> %.4f, delta=%.4f < %.4f)",
            current_correlation, new_correlation, improvement, MIN_IMPROVEMENT,
        )
        return None

    # Apply new weights
    conn = _get_connection(db_path)
    _ensure_tables(conn)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO scoring_weights (weights, correlation, sample_size, applied_at) "
        "VALUES (?, ?, ?, ?)",
        (json.dumps(new_weights), new_correlation, sample_size, now),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Weight tuning applied: correlation %.4f -> %.4f (improvement %.4f), sample_size=%d",
        current_correlation, new_correlation, improvement, sample_size,
    )
    return new_weights


def get_weight_history(db_path: str) -> list[dict]:
    """Return all historical weight adjustments for auditing."""
    try:
        conn = _get_connection(db_path)
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM scoring_weights ORDER BY id ASC"
        ).fetchall()
        conn.close()

        return [
            {
                "id": r["id"],
                "weights": json.loads(r["weights"]),
                "correlation": r["correlation"],
                "sample_size": r["sample_size"],
                "applied_at": r["applied_at"],
            }
            for r in rows
        ]
    except Exception as e:
        logger.warning("Failed to get weight history: %s", e)
        return []
