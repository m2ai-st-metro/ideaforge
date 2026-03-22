"""Tests for source performance tracking (L5 A1)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from ideaforge.db import init_db, get_connection
from ideaforge.source_tracker import (
    _parse_source,
    compute_source_metrics,
    refresh_source_metrics,
    get_source_metrics,
)


@pytest.fixture
def tracker_db(tmp_path: Path) -> str:
    """Create a test DB with source_metrics table and sample ideas."""
    db_path = tmp_path / "test_tracker.db"
    init_db(db_path)
    return str(db_path)


def _insert_idea(
    conn: sqlite3.Connection,
    title: str,
    status: str,
    weighted_score: float | None = None,
    source_subreddits: list[str] | None = None,
    source_signals: list[str] | None = None,
) -> None:
    """Helper to insert a test idea."""
    conn.execute(
        """INSERT INTO ideas
        (title, description, problem_statement, target_audience,
         source_subreddits, source_signals, signal_count, status, weighted_score)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            title,
            "test description",
            "test problem",
            "developers",
            json.dumps(source_subreddits or []),
            json.dumps(source_signals or []),
            1,
            status,
            weighted_score,
        ),
    )
    conn.commit()


class TestParseSource:
    """Test source ID prefix parsing for all known agent types."""

    def test_hackernews_subreddit(self):
        assert _parse_source(["hackernews"], []) == "hackernews"

    def test_idea_surfacer_subreddit(self):
        assert _parse_source(["research-agents:idea-surfacer"], []) == "idea_surfacer"

    def test_arxiv_signal_prefix(self):
        assert _parse_source([], ["arxiv_2024.12345"]) == "arxiv"

    def test_tool_monitor_signal_prefix(self):
        assert _parse_source([], ["tool_monitor-abc123"]) == "tool_monitor"

    def test_tool_hash_prefix(self):
        assert _parse_source([], ["tool-abc123def456"]) == "tool_monitor"

    def test_chatgpt_signal_prefix(self):
        assert _parse_source([], ["chatgpt-gap-analysis"]) == "chatgpt"

    def test_perplexity_signal_prefix(self):
        assert _parse_source([], ["perplexity-research"]) == "perplexity"

    def test_rss_signal_prefix(self):
        assert _parse_source([], ["rss-feed-item"]) == "rss_scanner"

    def test_youtube_signal_prefix(self):
        assert _parse_source([], ["youtube-video123"]) == "youtube_scanner"

    def test_domain_watcher_signal_prefix(self):
        assert _parse_source([], ["domain_watcher-healthcare"]) == "domain_watcher"

    def test_github_trending_signal_prefix(self):
        assert _parse_source([], ["github_trending-abc123"]) == "github_trending"

    def test_unknown_source(self):
        assert _parse_source([], []) == "unknown"

    def test_unknown_signal_prefix(self):
        assert _parse_source([], ["weird_prefix-123"]) == "unknown"

    def test_subreddit_takes_priority(self):
        """Subreddit source should win over signal prefix."""
        assert _parse_source(["hackernews"], ["arxiv_123"]) == "hackernews"


class TestComputeSourceMetrics:
    """Test metric computation with mock DB data."""

    def test_basic_counts(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "HN Idea 1", "scored", 6.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "HN Idea 2", "classified", 7.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "HN Idea 3", "dismissed", 3.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        metrics = compute_source_metrics(tracker_db)
        assert len(metrics) == 1
        m = metrics[0]
        assert m["source"] == "hackernews"
        assert m["idea_count"] == 3
        assert m["scored_count"] >= 1
        assert m["classified_count"] == 1
        assert m["dismissed_count"] == 1

    def test_multiple_sources(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "HN Idea", "scored", 6.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "Arxiv Idea", "classified", 7.0, source_signals=["arxiv_123"])
        finally:
            conn.close()

        metrics = compute_source_metrics(tracker_db)
        sources = {m["source"] for m in metrics}
        assert "hackernews" in sources
        assert "arxiv" in sources

    def test_avg_weighted_score(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea 1", "scored", 6.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "Idea 2", "scored", 8.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        metrics = compute_source_metrics(tracker_db)
        m = metrics[0]
        assert m["avg_weighted_score"] == 7.0

    def test_approval_rate_null_when_few_ideas(self, tracker_db):
        """approval_rate should be NULL when < 3 terminal ideas."""
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea 1", "exported", 7.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "Idea 2", "dismissed", 3.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        metrics = compute_source_metrics(tracker_db)
        m = metrics[0]
        assert m["approval_rate"] is None

    def test_approval_rate_computed_with_enough_ideas(self, tracker_db):
        """approval_rate should be computed when >= 3 terminal ideas."""
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea 1", "exported", 7.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "Idea 2", "exported", 8.0, source_subreddits=["hackernews"])
            _insert_idea(conn, "Idea 3", "dismissed", 3.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        metrics = compute_source_metrics(tracker_db)
        m = metrics[0]
        # 2 exported / 3 terminal = 0.667
        assert m["approval_rate"] is not None
        assert abs(m["approval_rate"] - 0.667) < 0.01

    def test_empty_db(self, tracker_db):
        metrics = compute_source_metrics(tracker_db)
        assert metrics == []


class TestRefreshSourceMetrics:
    """Test refresh is idempotent and materializes correctly."""

    def test_refresh_idempotent(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "HN Idea", "scored", 6.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        refresh_source_metrics(tracker_db)
        metrics_1 = get_source_metrics(tracker_db)

        refresh_source_metrics(tracker_db)
        metrics_2 = get_source_metrics(tracker_db)

        assert len(metrics_1) == len(metrics_2) == 1
        assert metrics_1[0]["source"] == metrics_2[0]["source"]
        assert metrics_1[0]["idea_count"] == metrics_2[0]["idea_count"]

    def test_refresh_updates_on_new_data(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea 1", "scored", 6.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        refresh_source_metrics(tracker_db)
        m1 = get_source_metrics(tracker_db)
        assert m1[0]["idea_count"] == 1

        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea 2", "scored", 7.0, source_subreddits=["hackernews"])
        finally:
            conn.close()

        refresh_source_metrics(tracker_db)
        m2 = get_source_metrics(tracker_db)
        assert m2[0]["idea_count"] == 2

    def test_get_source_metrics_reads_table(self, tracker_db):
        conn = get_connection(Path(tracker_db))
        try:
            _insert_idea(conn, "Idea", "classified", 5.5, source_subreddits=["hackernews"])
        finally:
            conn.close()

        refresh_source_metrics(tracker_db)
        metrics = get_source_metrics(tracker_db)
        assert len(metrics) == 1
        assert "source" in metrics[0]
        assert "updated_at" in metrics[0]
