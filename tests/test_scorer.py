"""Tests for the 5-dimension idea scorer."""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock

import pytest

from ideaforge.db import get_idea_by_id, insert_idea
from ideaforge.models import Idea, IdeaStatus, ScoreDimensions
from ideaforge.scorer import compute_weighted_score, run_scoring, score_idea


def _make_idea(**kwargs) -> Idea:
    defaults = dict(
        title="Test Idea",
        description="A test product",
        problem_statement="Problem here",
        target_audience="Developers",
        source_signals=["sig_SaaS_p1"],
        source_subreddits=["SaaS"],
        signal_count=1,
    )
    defaults.update(kwargs)
    return Idea(**defaults)


class TestComputeWeightedScore:
    def test_perfect_scores(self):
        scores = ScoreDimensions(
            opportunity=10, problem=10, feasibility=10, why_now=10, competition=10, factory_fit=10,
        )
        assert compute_weighted_score(scores) == 10.0

    def test_zero_scores(self):
        scores = ScoreDimensions(
            opportunity=0, problem=0, feasibility=0, why_now=0, competition=0, factory_fit=0,
        )
        assert compute_weighted_score(scores) == 0.0

    def test_weighted_calculation(self):
        # opportunity=8 * 0.20 + problem=6 * 0.22 + feasibility=4 * 0.18
        # + why_now=2 * 0.13 + competition=10 * 0.12 + factory_fit=7 * 0.15
        # = 1.6 + 1.32 + 0.72 + 0.26 + 1.2 + 1.05 = 6.15
        scores = ScoreDimensions(
            opportunity=8, problem=6, feasibility=4, why_now=2, competition=10, factory_fit=7,
        )
        assert compute_weighted_score(scores) == 6.15


class TestScoreIdea:
    def test_success(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "opportunity": 7.5,
            "problem": 8.0,
            "feasibility": 6.0,
            "why_now": 5.5,
            "competition": 9.0,
            "rationale": {
                "opportunity": "Large TAM",
                "problem": "Severe pain",
                "feasibility": "Moderate complexity",
                "why_now": "Growing trend",
                "competition": "Few alternatives",
            },
        }

        idea = _make_idea()
        result = score_idea(mock_client, idea)
        assert result is not None
        assert result.opportunity == 7.5
        assert result.rationale["opportunity"] == "Large TAM"

    def test_json_error(self):
        mock_client = MagicMock()
        mock_client.generate_json.side_effect = ValueError("Bad JSON")

        result = score_idea(mock_client, _make_idea())
        assert result is None

    def test_non_dict_response(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = [1, 2, 3]

        result = score_idea(mock_client, _make_idea())
        assert result is None

    def test_out_of_range_score(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "opportunity": 15,  # Out of range
            "problem": 8,
            "feasibility": 6,
            "why_now": 5,
            "competition": 9,
        }

        result = score_idea(mock_client, _make_idea())
        assert result is None  # Pydantic validation fails


class TestRunScoring:
    def test_no_ideas(self, conn: sqlite3.Connection):
        count = run_scoring(conn, client=MagicMock())
        assert count == 0

    def test_dry_run(self, conn: sqlite3.Connection):
        insert_idea(conn, _make_idea())
        count = run_scoring(conn, dry_run=True)
        assert count == 1  # Reports count but doesn't score

    def test_scores_unscored(self, conn: sqlite3.Connection):
        idea_id = insert_idea(conn, _make_idea())

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "opportunity": 7, "problem": 8, "feasibility": 6,
            "why_now": 5, "competition": 9,
            "rationale": {"opportunity": "Good"},
        }

        count = run_scoring(conn, client=mock_client)
        assert count == 1

        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.status == IdeaStatus.SCORED
        assert idea.opportunity_score == 7
        assert idea.weighted_score is not None

    def test_score_specific_idea(self, conn: sqlite3.Connection):
        id1 = insert_idea(conn, _make_idea(title="Idea 1"))
        id2 = insert_idea(conn, _make_idea(title="Idea 2"))

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "opportunity": 7, "problem": 8, "feasibility": 6,
            "why_now": 5, "competition": 9, "rationale": {},
        }

        count = run_scoring(conn, client=mock_client, idea_id=id2)
        assert count == 1

        # Only idea 2 should be scored
        assert get_idea_by_id(conn, id1).status == IdeaStatus.UNSCORED
        assert get_idea_by_id(conn, id2).status == IdeaStatus.SCORED

    def test_nonexistent_idea(self, conn: sqlite3.Connection):
        count = run_scoring(conn, client=MagicMock(), idea_id=999)
        assert count == 0

    def test_one_failure_continues(self, conn: sqlite3.Connection):
        insert_idea(conn, _make_idea(title="Fail"))
        insert_idea(conn, _make_idea(title="Succeed"))

        mock_client = MagicMock()
        mock_client.generate_json.side_effect = [
            ValueError("Bad JSON"),
            {
                "opportunity": 7, "problem": 8, "feasibility": 6,
                "why_now": 5, "competition": 9, "rationale": {},
            },
        ]

        count = run_scoring(conn, client=mock_client)
        assert count == 1  # One failed, one succeeded
