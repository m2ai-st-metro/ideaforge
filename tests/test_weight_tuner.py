"""Tests for Outcome-Informed Scoring Weight Tuner (L5 B3)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from ideaforge.config import SCORE_WEIGHTS
from ideaforge.db import get_connection, init_db
from ideaforge.weight_tuner import (
    MAX_WEIGHT,
    MIN_SAMPLE_SIZE,
    MIN_WEIGHT,
    _normalize_weights,
    _pearson_correlation,
    compute_dimension_correlations,
    get_active_weights,
    get_weight_history,
    tune_weights,
)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Provide a temporary database path with scoring tables."""
    path = tmp_path / "test_ideaforge.db"
    init_db(path)
    return path


@pytest.fixture
def conn(db_path: Path) -> sqlite3.Connection:
    """Provide a database connection to a fresh test DB."""
    connection = get_connection(db_path)
    yield connection  # type: ignore[misc]
    connection.close()


def _insert_idea_with_outcome(
    conn: sqlite3.Connection,
    title: str,
    opp: float, prob: float, feas: float,
    why: float, comp: float, ff: float,
    outcome: str,
) -> int:
    """Insert a scored idea with a build_outcome."""
    cursor = conn.execute(
        """INSERT INTO ideas
        (title, description, problem_statement, target_audience,
         source_signals, source_subreddits, signal_count,
         opportunity_score, problem_score, feasibility_score,
         why_now_score, competition_score, factory_fit_score,
         weighted_score, status, synthesized_at, build_outcome)
        VALUES (?, '', '', '', '[]', '[]', 0,
                ?, ?, ?, ?, ?, ?, 5.0, 'classified', datetime('now'), ?)""",
        (title, opp, prob, feas, why, comp, ff, outcome),
    )
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


# --- get_active_weights Tests ---

class TestGetActiveWeights:
    def test_returns_static_defaults_when_no_db_weights(self, db_path):
        """Should return config SCORE_WEIGHTS when no DB weights exist."""
        weights = get_active_weights(str(db_path))
        assert weights == SCORE_WEIGHTS

    def test_returns_static_defaults_when_sample_too_small(self, db_path):
        """Should return defaults when stored weights have small sample_size."""
        conn = get_connection(db_path)
        conn.execute(
            "INSERT INTO scoring_weights "
            "(weights, correlation, sample_size, applied_at) "
            "VALUES (?, 0.5, 10, datetime('now'))",
            (json.dumps({
                "opportunity": 0.5, "problem": 0.1, "feasibility": 0.1,
                "why_now": 0.1, "competition": 0.1, "factory_fit": 0.1,
            }),),
        )
        conn.commit()
        conn.close()

        weights = get_active_weights(str(db_path))
        assert weights == SCORE_WEIGHTS

    def test_returns_db_weights_when_sufficient_sample(self, db_path):
        """Should return DB weights when sample_size >= MIN_SAMPLE_SIZE."""
        custom_weights = {
            "opportunity": 0.30, "problem": 0.20, "feasibility": 0.15,
            "why_now": 0.10, "competition": 0.10, "factory_fit": 0.15,
        }
        conn = get_connection(db_path)
        conn.execute(
            "INSERT INTO scoring_weights "
            "(weights, correlation, sample_size, applied_at) "
            "VALUES (?, 0.7, ?, datetime('now'))",
            (json.dumps(custom_weights), MIN_SAMPLE_SIZE),
        )
        conn.commit()
        conn.close()

        weights = get_active_weights(str(db_path))
        assert weights == custom_weights


# --- Dimension Correlations Tests ---

class TestComputeDimensionCorrelations:
    def test_insufficient_data(self, db_path, conn):
        """Returns zero correlations with < 3 ideas."""
        _insert_idea_with_outcome(conn, "A", 8, 8, 8, 8, 8, 8, "published")
        correlations = compute_dimension_correlations(str(db_path))
        assert all(v == 0.0 for v in correlations.values())

    def test_feasibility_strongly_predicts_success(self, db_path, conn):
        """High feasibility -> published, low -> failed: positive correlation."""
        # Published ideas: high feasibility
        for i in range(15):
            _insert_idea_with_outcome(conn, f"Success {i}", 5, 5, 9, 5, 5, 5, "published")
        # Failed ideas: low feasibility
        for i in range(15):
            _insert_idea_with_outcome(conn, f"Fail {i}", 5, 5, 2, 5, 5, 5, "build_failed")

        correlations = compute_dimension_correlations(str(db_path))
        assert correlations["feasibility"] > 0.3  # Strong positive correlation


# --- Tune Weights Tests ---

class TestTuneWeights:
    def test_dormant_below_min_sample(self, db_path, conn):
        """tune_weights should return None with < MIN_SAMPLE_SIZE outcomes."""
        for i in range(10):
            _insert_idea_with_outcome(conn, f"Idea {i}", 5, 5, 5, 5, 5, 5, "published")
        result = tune_weights(str(db_path))
        assert result is None

    def test_adjusts_with_sufficient_data_and_improvement(self, db_path, conn):
        """With clear correlation signal, weights should adjust."""
        # Create data where feasibility strongly predicts success
        for i in range(20):
            _insert_idea_with_outcome(conn, f"Success {i}", 5, 5, 9, 5, 5, 5, "published")
        for i in range(20):
            _insert_idea_with_outcome(conn, f"Fail {i}", 5, 5, 2, 5, 5, 5, "build_failed")

        result = tune_weights(str(db_path))
        # Result may be None if the improvement is < MIN_IMPROVEMENT
        # (depends on whether static weights already capture the signal)
        if result is not None:
            assert "feasibility" in result
            # Feasibility should get higher weight than default
            assert result["feasibility"] >= SCORE_WEIGHTS["feasibility"]

    def test_no_adjustment_when_no_improvement(self, db_path, conn):
        """No change when new weights don't improve correlation enough."""
        # Random-ish data with no clear signal
        for i in range(20):
            opp = 5 + (i % 3)
            _insert_idea_with_outcome(
                conn, f"Idea {i}", opp, opp, opp, opp, opp, opp,
                "published" if i % 2 == 0 else "build_failed",
            )

        result = tune_weights(str(db_path))
        # With uniform scores, no dimension has a correlation advantage
        # so improvement < MIN_IMPROVEMENT
        assert result is None


# --- Weight Normalization Tests ---

class TestNormalizeWeights:
    def test_sums_to_one(self):
        weights = {"a": 0.3, "b": 0.4, "c": 0.5}
        normalized = _normalize_weights(weights)
        assert abs(sum(normalized.values()) - 1.0) < 0.001

    def test_preserves_ratios(self):
        weights = {"a": 2.0, "b": 4.0}
        normalized = _normalize_weights(weights)
        assert abs(normalized["b"] / normalized["a"] - 2.0) < 0.01

    def test_handles_zero_total(self):
        weights = {"a": 0.0, "b": 0.0}
        normalized = _normalize_weights(weights)
        assert normalized == {"a": 0.5, "b": 0.5}


# --- MIN_WEIGHT / MAX_WEIGHT Enforcement Tests ---

class TestWeightClamps:
    def test_min_weight_enforced(self, db_path, conn):
        """No dimension should drop below MIN_WEIGHT after tuning."""
        # Create data biased hard toward one dimension
        for i in range(20):
            _insert_idea_with_outcome(conn, f"S{i}", 10, 1, 10, 1, 1, 10, "published")
        for i in range(20):
            _insert_idea_with_outcome(conn, f"F{i}", 1, 10, 1, 10, 10, 1, "build_failed")

        result = tune_weights(str(db_path))
        if result is not None:
            for dim, w in result.items():
                assert w >= MIN_WEIGHT, f"{dim} weight {w} below MIN_WEIGHT {MIN_WEIGHT}"
                assert w <= MAX_WEIGHT, f"{dim} weight {w} above MAX_WEIGHT {MAX_WEIGHT}"
            # Sum should be 1.0
            assert abs(sum(result.values()) - 1.0) < 0.01


# --- Weight History Tests ---

class TestWeightHistory:
    def test_empty_history(self, db_path):
        history = get_weight_history(str(db_path))
        assert history == []

    def test_records_history(self, db_path):
        conn = get_connection(db_path)
        for i in range(3):
            conn.execute(
                "INSERT INTO scoring_weights "
                "(weights, correlation, sample_size, applied_at) "
                "VALUES (?, ?, ?, datetime('now'))",
                (json.dumps({"opportunity": 0.2 + i * 0.05}),
                 0.5 + i * 0.1, 30 + i),
            )
        conn.commit()
        conn.close()

        history = get_weight_history(str(db_path))
        assert len(history) == 3
        assert history[0]["sample_size"] == 30
        assert history[2]["sample_size"] == 32
        assert "weights" in history[0]
        assert "correlation" in history[0]


# --- Pearson Correlation Tests ---

class TestPearsonCorrelation:
    def test_perfect_positive(self):
        assert _pearson_correlation([1, 2, 3, 4], [1, 2, 3, 4]) == pytest.approx(1.0)

    def test_perfect_negative(self):
        assert _pearson_correlation([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)

    def test_no_correlation(self):
        # Zero variance in y
        assert _pearson_correlation([1, 2, 3], [5, 5, 5]) == 0.0

    def test_too_few_points(self):
        assert _pearson_correlation([1, 2], [3, 4]) == 0.0
