"""Tests for the signal-to-idea synthesizer."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from ideaforge.db import get_unprocessed_signals, insert_signal, get_idea_by_id
from ideaforge.models import Idea, Signal, SignalType
from ideaforge.synthesizer import run_synthesis, synthesize_batch


def _make_signal(post_id: str, subreddit: str = "SaaS", title: str = "Frustrated with CRM") -> Signal:
    return Signal(
        signal_id=f"sig_{subreddit}_{post_id}",
        subreddit=subreddit,
        post_id=post_id,
        title=title,
        selftext="Body text here",
        author="testuser",
        url=f"https://reddit.com/r/{subreddit}/comments/{post_id}",
        score=15,
        num_comments=8,
        created_utc=1700000000.0,
        signal_type=SignalType.PAIN_POINT,
        matched_keywords=["frustrated"],
        harvested_at=datetime.now(timezone.utc),
    )


class TestSynthesizeBatch:
    def test_returns_ideas(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = [
            {
                "title": "CRM Lite",
                "description": "Simple CRM for freelancers",
                "problem_statement": "Current CRMs are too complex",
                "target_audience": "Freelancers",
                "source_signal_ids": ["sig_SaaS_p1"],
                "source_subreddits": ["SaaS"],
            }
        ]

        signals = [
            {
                "signal_id": "sig_SaaS_p1",
                "subreddit": "SaaS",
                "title": "Frustrated with CRM",
                "selftext": "Body",
                "signal_type": "pain_point",
                "score": 15,
                "num_comments": 8,
            }
        ]

        ideas = synthesize_batch(mock_client, signals)
        assert len(ideas) == 1
        assert ideas[0]["title"] == "CRM Lite"

    def _minimal_signal(self):
        return {
            "signal_id": "sig_SaaS_s1",
            "subreddit": "SaaS",
            "title": "Test",
            "selftext": "Body",
            "signal_type": "pain_point",
            "score": 5,
            "num_comments": 3,
        }

    def test_empty_result(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = []

        ideas = synthesize_batch(mock_client, [self._minimal_signal()])
        assert ideas == []

    def test_handles_json_error(self):
        mock_client = MagicMock()
        mock_client.generate_json.side_effect = ValueError("Invalid JSON")

        ideas = synthesize_batch(mock_client, [self._minimal_signal()])
        assert ideas == []

    def test_handles_non_list_response(self):
        mock_client = MagicMock()
        mock_client.generate_json.return_value = {"error": "unexpected"}

        ideas = synthesize_batch(mock_client, [self._minimal_signal()])
        assert ideas == []


class TestRunSynthesis:
    def test_no_unprocessed_signals(self, conn: sqlite3.Connection):
        count = run_synthesis(conn, client=MagicMock())
        assert count == 0

    def test_dry_run(self, conn: sqlite3.Connection):
        insert_signal(conn, _make_signal("p1"))
        count = run_synthesis(conn, dry_run=True)
        assert count == 0
        # Signals should still be unprocessed
        unprocessed = get_unprocessed_signals(conn)
        assert len(unprocessed) == 1

    def test_creates_ideas_and_marks_processed(self, conn: sqlite3.Connection):
        insert_signal(conn, _make_signal("p1"))
        insert_signal(conn, _make_signal("p2"))

        mock_client = MagicMock()
        mock_client.generate_json.return_value = [
            {
                "title": "CRM Lite",
                "description": "Simple CRM",
                "problem_statement": "Too complex",
                "target_audience": "Freelancers",
                "source_signal_ids": ["sig_SaaS_p1", "sig_SaaS_p2"],
                "source_subreddits": ["SaaS"],
            },
            {
                "title": "Invoice Bot",
                "description": "Auto invoicing",
                "problem_statement": "Manual invoicing sucks",
                "target_audience": "Small businesses",
                "source_signal_ids": ["sig_SaaS_p1"],
                "source_subreddits": ["SaaS"],
            },
        ]

        count = run_synthesis(conn, client=mock_client)
        assert count == 2

        # Signals should be marked as processed
        unprocessed = get_unprocessed_signals(conn)
        assert len(unprocessed) == 0

        # Ideas should exist in DB
        idea = get_idea_by_id(conn, 1)
        assert idea is not None
        assert idea.title == "CRM Lite"
        assert idea.signal_count == 2

    def test_handles_malformed_idea(self, conn: sqlite3.Connection):
        insert_signal(conn, _make_signal("p1"))

        mock_client = MagicMock()
        # Missing required 'description' field - but Idea has defaults, so this works
        # Test with something truly broken
        mock_client.generate_json.return_value = [
            {
                "title": "Good Idea",
                "description": "Valid",
                "problem_statement": "Valid",
                "target_audience": "Valid",
                "source_signal_ids": ["sig_SaaS_p1"],
                "source_subreddits": ["SaaS"],
            },
            "not a dict",  # This should be skipped
        ]

        count = run_synthesis(conn, client=mock_client)
        assert count == 1  # Only the valid one
