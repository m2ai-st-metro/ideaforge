"""Tests for database operations."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from ideaforge.db import (
    get_pipeline_status,
    get_unprocessed_signals,
    insert_idea,
    insert_signal,
    insert_signals,
    mark_signals_processed,
    get_idea_by_id,
    get_unscored_ideas,
    update_idea_scores,
)
from ideaforge.models import Idea, IdeaStatus, Signal, SignalType


def _make_signal(post_id: str = "abc123", subreddit: str = "SaaS", **kwargs) -> Signal:
    defaults = dict(
        signal_id=f"sig_{subreddit}_{post_id}",
        subreddit=subreddit,
        post_id=post_id,
        title="Test post title",
        selftext="Test body",
        author="testuser",
        url=f"https://reddit.com/r/{subreddit}/comments/{post_id}",
        score=10,
        num_comments=5,
        created_utc=1700000000.0,
        signal_type=SignalType.PAIN_POINT,
        matched_keywords=["frustrated"],
        harvested_at=datetime.now(timezone.utc),
    )
    defaults.update(kwargs)
    return Signal(**defaults)


class TestInsertSignal:
    def test_insert_new(self, conn: sqlite3.Connection):
        sig = _make_signal()
        assert insert_signal(conn, sig) is True

    def test_dedup(self, conn: sqlite3.Connection):
        sig = _make_signal()
        insert_signal(conn, sig)
        assert insert_signal(conn, sig) is False

    def test_different_signals(self, conn: sqlite3.Connection):
        sig1 = _make_signal(post_id="aaa")
        sig2 = _make_signal(post_id="bbb")
        assert insert_signal(conn, sig1) is True
        assert insert_signal(conn, sig2) is True


class TestInsertSignals:
    def test_bulk_insert(self, conn: sqlite3.Connection):
        signals = [_make_signal(post_id=f"post_{i}") for i in range(5)]
        inserted = insert_signals(conn, signals)
        assert inserted == 5

    def test_bulk_with_dupes(self, conn: sqlite3.Connection):
        signals = [_make_signal(post_id="same")] * 3
        inserted = insert_signals(conn, signals)
        assert inserted == 1


class TestGetUnprocessedSignals:
    def test_returns_unprocessed(self, conn: sqlite3.Connection):
        for i in range(3):
            insert_signal(conn, _make_signal(post_id=f"p{i}"))
        unprocessed = get_unprocessed_signals(conn)
        assert len(unprocessed) == 3
        assert all(not s.processed for s in unprocessed)

    def test_excludes_processed(self, conn: sqlite3.Connection):
        for i in range(3):
            insert_signal(conn, _make_signal(post_id=f"p{i}"))
        mark_signals_processed(
            conn,
            [f"sig_SaaS_p0", f"sig_SaaS_p1"],
            batch_id="batch_001",
        )
        unprocessed = get_unprocessed_signals(conn)
        assert len(unprocessed) == 1

    def test_ordered_by_score(self, conn: sqlite3.Connection):
        insert_signal(conn, _make_signal(post_id="low", score=1))
        insert_signal(conn, _make_signal(post_id="high", score=100))
        unprocessed = get_unprocessed_signals(conn)
        assert unprocessed[0].score > unprocessed[1].score


class TestIdeaCRUD:
    def test_insert_and_get(self, conn: sqlite3.Connection):
        idea = Idea(
            title="Test Idea",
            description="A test",
            problem_statement="Problem here",
            target_audience="Developers",
            source_signals=["sig_SaaS_abc"],
            source_subreddits=["SaaS"],
            signal_count=1,
        )
        idea_id = insert_idea(conn, idea)
        assert idea_id >= 1

        fetched = get_idea_by_id(conn, idea_id)
        assert fetched is not None
        assert fetched.title == "Test Idea"
        assert fetched.status == IdeaStatus.UNSCORED
        assert fetched.source_signals == ["sig_SaaS_abc"]

    def test_get_unscored(self, conn: sqlite3.Connection):
        for i in range(3):
            insert_idea(conn, Idea(
                title=f"Idea {i}", description="D",
                problem_statement="P", target_audience="A",
                signal_count=i + 1,
            ))
        unscored = get_unscored_ideas(conn)
        assert len(unscored) == 3
        # Ordered by signal_count DESC
        assert unscored[0].signal_count >= unscored[1].signal_count

    def test_update_scores(self, conn: sqlite3.Connection):
        idea_id = insert_idea(conn, Idea(
            title="Score Me", description="D",
            problem_statement="P", target_audience="A",
        ))
        update_idea_scores(
            conn, idea_id,
            opportunity=8.0, problem=7.0, feasibility=6.0,
            why_now=5.0, competition=9.0, weighted=7.1,
            rationale={"opportunity": "Big market"},
        )
        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.opportunity_score == 8.0
        assert idea.weighted_score == 7.1
        assert idea.status == IdeaStatus.SCORED
        assert idea.score_rationale == {"opportunity": "Big market"}


class TestPipelineStatus:
    def test_empty_db(self, conn: sqlite3.Connection):
        ps = get_pipeline_status(conn)
        assert ps.total_signals == 0
        assert ps.total_ideas == 0
        assert ps.top_ideas == []

    def test_counts(self, conn: sqlite3.Connection):
        for i in range(5):
            insert_signal(conn, _make_signal(post_id=f"p{i}"))
        mark_signals_processed(conn, ["sig_SaaS_p0", "sig_SaaS_p1"], "batch_1")

        insert_idea(conn, Idea(
            title="I1", description="D", problem_statement="P", target_audience="A",
        ))
        idea_id = insert_idea(conn, Idea(
            title="I2", description="D", problem_statement="P", target_audience="A",
        ))
        update_idea_scores(
            conn, idea_id,
            opportunity=8.0, problem=7.0, feasibility=6.0,
            why_now=5.0, competition=9.0, weighted=7.1,
            rationale={},
        )

        ps = get_pipeline_status(conn)
        assert ps.total_signals == 5
        assert ps.unprocessed_signals == 3
        assert ps.processed_signals == 2
        assert ps.total_ideas == 2
        assert ps.unscored_ideas == 1
        assert ps.scored_ideas == 1
        assert len(ps.top_ideas) == 1
