"""Tests for the JTBD-based idea classifier."""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock

import pytest

from ideaforge.db import get_idea_by_id, insert_idea, update_idea_scores
from ideaforge.models import ArtifactType, Idea, IdeaStatus, RouteResult
from ideaforge.classifier import _apply_thresholds, classify_idea, run_classification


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


def _make_scored_idea(conn: sqlite3.Connection, title: str = "Test Idea", weighted: float = 7.0) -> int:
    """Insert and score an idea, returning its ID."""
    idea_id = insert_idea(conn, _make_idea(title=title))
    update_idea_scores(
        conn, idea_id,
        opportunity=8, problem=7, feasibility=6,
        why_now=5, competition=9, weighted=weighted,
        rationale={"opportunity": "Good market"},
    )
    return idea_id


class TestClassifyIdea:
    def test_valid_tool_classification(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.85,
            "rationale": "This is a deterministic automation task",
            "struggling_user": "DevOps engineer managing 50+ repos",
        }

        idea = _make_idea(weighted_score=7.0)
        result = classify_idea(mock_client, idea)
        assert result is not None
        assert result.artifact_type == ArtifactType.TOOL
        assert result.confidence == 0.85
        assert "deterministic" in result.rationale
        assert "DevOps" in result.struggling_user

    def test_valid_agent_classification(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "agent",
            "confidence": 0.75,
            "rationale": "Requires judgment about tradeoffs",
            "struggling_user": "Junior developer choosing architecture",
        }

        idea = _make_idea(weighted_score=6.0)
        result = classify_idea(mock_client, idea)
        assert result is not None
        assert result.artifact_type == ArtifactType.AGENT

    def test_valid_product_classification(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "product",
            "confidence": 0.90,
            "rationale": "Broad audience needs packaged solution",
            "struggling_user": "Solo founder learning marketing",
        }

        idea = _make_idea(weighted_score=7.5)
        result = classify_idea(mock_client, idea)
        assert result is not None
        assert result.artifact_type == ArtifactType.PRODUCT

    def test_dismiss_classification(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "dismiss",
            "confidence": 0.60,
            "rationale": "Too vague, no clear user",
            "struggling_user": "Cannot identify a specific user",
        }

        idea = _make_idea(weighted_score=3.0)
        result = classify_idea(mock_client, idea)
        assert result is not None
        assert result.artifact_type == ArtifactType.DISMISS

    def test_json_error(self):
        mock_client = MagicMock()
        mock_client.generate_json.side_effect = ValueError("Bad JSON")

        result = classify_idea(mock_client, _make_idea())
        assert result is None

    def test_non_dict_response(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = [1, 2, 3]

        result = classify_idea(mock_client, _make_idea())
        assert result is None

    def test_malformed_response_missing_type(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "confidence": 0.5,
            "rationale": "Something",
        }

        result = classify_idea(mock_client, _make_idea())
        assert result is None

    def test_invalid_artifact_type(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "spaceship",
            "confidence": 0.9,
            "rationale": "Invalid type",
            "struggling_user": "Nobody",
        }

        result = classify_idea(mock_client, _make_idea())
        assert result is None

    def test_struggling_user_populated(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.8,
            "rationale": "Clear automation need",
            "struggling_user": "SRE managing cloud costs",
        }

        idea = _make_idea(weighted_score=6.0)
        result = classify_idea(mock_client, idea)
        assert result is not None
        assert result.struggling_user == "SRE managing cloud costs"


class TestApplyThresholds:
    def test_below_dismiss_threshold(self):
        route = RouteResult(
            artifact_type=ArtifactType.TOOL,
            confidence=0.8,
            rationale="Looks good",
            struggling_user="Someone",
        )
        result = _apply_thresholds(route, weighted_score=3.0)
        assert result.artifact_type == ArtifactType.DISMISS
        assert "below minimum threshold" in result.rationale

    def test_dismiss_stays_dismiss_below_threshold(self):
        route = RouteResult(
            artifact_type=ArtifactType.DISMISS,
            confidence=0.8,
            rationale="Already dismissed",
            struggling_user="Nobody",
        )
        result = _apply_thresholds(route, weighted_score=3.0)
        assert result.artifact_type == ArtifactType.DISMISS
        assert result.rationale == "Already dismissed"

    def test_tool_below_tool_threshold(self):
        # Tool threshold is 4.5, score at exactly 4.5 should pass
        route = RouteResult(
            artifact_type=ArtifactType.TOOL,
            confidence=0.7,
            rationale="Good tool",
            struggling_user="Someone",
        )
        result = _apply_thresholds(route, weighted_score=4.5)
        assert result.artifact_type == ArtifactType.TOOL

    def test_product_below_product_threshold(self):
        # Product threshold is 6.0, score at 5.5 should be dismissed
        route = RouteResult(
            artifact_type=ArtifactType.PRODUCT,
            confidence=0.8,
            rationale="Decent product",
            struggling_user="Someone",
        )
        result = _apply_thresholds(route, weighted_score=5.5)
        assert result.artifact_type == ArtifactType.DISMISS
        assert "below product threshold" in result.rationale

    def test_agent_below_agent_threshold(self):
        # Agent threshold is 5.0, score at 4.8 should be dismissed
        route = RouteResult(
            artifact_type=ArtifactType.AGENT,
            confidence=0.7,
            rationale="Good agent idea",
            struggling_user="Someone",
        )
        result = _apply_thresholds(route, weighted_score=4.8)
        assert result.artifact_type == ArtifactType.DISMISS
        assert "below agent threshold" in result.rationale

    def test_above_threshold_passes(self):
        route = RouteResult(
            artifact_type=ArtifactType.PRODUCT,
            confidence=0.9,
            rationale="Great product",
            struggling_user="Someone",
        )
        result = _apply_thresholds(route, weighted_score=8.0)
        assert result.artifact_type == ArtifactType.PRODUCT
        assert result.rationale == "Great product"


class TestRunClassification:
    def test_no_ideas(self, conn: sqlite3.Connection):
        count = run_classification(conn, client=MagicMock())
        assert count == 0

    def test_dry_run(self, conn: sqlite3.Connection):
        _make_scored_idea(conn)
        count = run_classification(conn, dry_run=True)
        assert count == 1  # Reports count but doesn't classify

    def test_classifies_scored_ideas(self, conn: sqlite3.Connection):
        idea_id = _make_scored_idea(conn)

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.85,
            "rationale": "Automation task",
            "struggling_user": "DevOps engineer",
        }

        count = run_classification(conn, client=mock_client)
        assert count == 1

        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.status == IdeaStatus.CLASSIFIED
        assert idea.artifact_type == ArtifactType.TOOL
        assert idea.route_confidence == 0.85
        assert idea.route_rationale == "Automation task"
        assert idea.struggling_user == "DevOps engineer"

    def test_dismiss_sets_dismissed_status(self, conn: sqlite3.Connection):
        idea_id = _make_scored_idea(conn, weighted=3.0)

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.5,
            "rationale": "Maybe a tool",
            "struggling_user": "Someone",
        }

        count = run_classification(conn, client=mock_client)
        assert count == 1

        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.status == IdeaStatus.DISMISSED
        assert idea.artifact_type == ArtifactType.DISMISS

    def test_classify_specific_idea(self, conn: sqlite3.Connection):
        id1 = _make_scored_idea(conn, title="Idea 1")
        id2 = _make_scored_idea(conn, title="Idea 2")

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "agent",
            "confidence": 0.75,
            "rationale": "Needs judgment",
            "struggling_user": "Junior dev",
        }

        count = run_classification(conn, client=mock_client, idea_id=id2)
        assert count == 1

        # Only idea 2 should be classified
        assert get_idea_by_id(conn, id1).status == IdeaStatus.SCORED
        assert get_idea_by_id(conn, id2).status == IdeaStatus.CLASSIFIED

    def test_already_classified_skipped(self, conn: sqlite3.Connection):
        """run_classification only picks up status='scored' ideas."""
        idea_id = _make_scored_idea(conn)

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "product",
            "confidence": 0.9,
            "rationale": "Good product",
            "struggling_user": "Founder",
        }

        # Classify once
        run_classification(conn, client=mock_client)
        assert get_idea_by_id(conn, idea_id).status == IdeaStatus.CLASSIFIED

        # Second run should find nothing to classify
        count = run_classification(conn, client=mock_client)
        assert count == 0

    def test_nonexistent_idea(self, conn: sqlite3.Connection):
        count = run_classification(conn, client=MagicMock(), idea_id=999)
        assert count == 0

    def test_one_failure_continues(self, conn: sqlite3.Connection):
        _make_scored_idea(conn, title="Fail")
        _make_scored_idea(conn, title="Succeed")

        mock_client = MagicMock()
        mock_client.generate_json.side_effect = [
            ValueError("Bad JSON"),
            {
                "artifact_type": "tool",
                "confidence": 0.8,
                "rationale": "Automation",
                "struggling_user": "Engineer",
            },
        ]

        count = run_classification(conn, client=mock_client)
        assert count == 1

    def test_processes_multiple_ideas(self, conn: sqlite3.Connection):
        _make_scored_idea(conn, title="Idea A")
        _make_scored_idea(conn, title="Idea B")
        _make_scored_idea(conn, title="Idea C")

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.8,
            "rationale": "Automation task",
            "struggling_user": "DevOps engineer",
        }

        count = run_classification(conn, client=mock_client)
        assert count == 3

    def test_force_reclassifies_classified_idea(self, conn: sqlite3.Connection):
        """--force allows re-classifying an already-classified idea by ID."""
        idea_id = _make_scored_idea(conn)

        mock_client = MagicMock()
        mock_client.generate_json.return_value = {
            "artifact_type": "tool",
            "confidence": 0.8,
            "rationale": "Automation task",
            "struggling_user": "Old user",
        }

        # Classify once
        run_classification(conn, client=mock_client, idea_id=idea_id)
        assert get_idea_by_id(conn, idea_id).status == IdeaStatus.CLASSIFIED
        assert get_idea_by_id(conn, idea_id).struggling_user == "Old user"

        # Without force, re-classifying by ID returns 0
        count = run_classification(conn, client=mock_client, idea_id=idea_id)
        assert count == 0

        # With force, re-classification succeeds
        mock_client.generate_json.return_value = {
            "artifact_type": "agent",
            "confidence": 0.9,
            "rationale": "Needs judgment",
            "struggling_user": "New user persona",
        }
        count = run_classification(conn, client=mock_client, idea_id=idea_id, force=True)
        assert count == 1

        idea = get_idea_by_id(conn, idea_id)
        assert idea.artifact_type == ArtifactType.AGENT
        assert idea.struggling_user == "New user persona"

    def test_force_batch_includes_all_statuses(self, conn: sqlite3.Connection):
        """--force without --id re-classifies scored + classified + dismissed ideas."""
        id1 = _make_scored_idea(conn, title="Scored Only")
        id2 = _make_scored_idea(conn, title="Will Classify")
        id3 = _make_scored_idea(conn, title="Will Dismiss", weighted=3.0)

        mock_client = MagicMock()
        # First pass: classify id2 and id3
        mock_client.generate_json.side_effect = [
            {"artifact_type": "tool", "confidence": 0.8,
             "rationale": "Tool", "struggling_user": "Someone"},
            {"artifact_type": "product", "confidence": 0.7,
             "rationale": "Product", "struggling_user": "Another"},
        ]
        run_classification(conn, client=mock_client, idea_id=id2)
        run_classification(conn, client=mock_client, idea_id=id3)  # dismissed by threshold

        # id1=scored, id2=classified, id3=dismissed
        assert get_idea_by_id(conn, id1).status == IdeaStatus.SCORED
        assert get_idea_by_id(conn, id2).status == IdeaStatus.CLASSIFIED
        assert get_idea_by_id(conn, id3).status == IdeaStatus.DISMISSED

        # Force batch should pick up all 3
        mock_client.generate_json.side_effect = None
        mock_client.generate_json.return_value = {
            "artifact_type": "tool", "confidence": 0.85,
            "rationale": "All tools", "struggling_user": "Force user",
        }
        count = run_classification(conn, client=mock_client, force=True)
        assert count == 3
