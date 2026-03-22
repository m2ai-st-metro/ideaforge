"""Tests for source hit-rate tracking and auto-deprioritization (A2)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ideaforge.db import init_db, get_connection
from ideaforge.source_tracker import (
    compute_source_hit_rates,
    should_skip_source,
    update_all_source_stats,
)


@pytest.fixture
def hr_db(tmp_path: Path) -> str:
    """Create a test DB with the source_stats table and some ideas."""
    db_path = tmp_path / "test_hitrate.db"
    init_db(db_path)
    return str(db_path)


def _insert_idea(
    db_path: str,
    title: str,
    status: str = "classified",
    signal_source: str = "unknown",
    weighted_score: float = 5.0,
) -> None:
    """Insert a test idea into the DB."""
    conn = sqlite3.connect(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO ideas
           (title, description, status, signal_source, weighted_score,
            source_signals, source_subreddits, classified_at, synthesized_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (title, "test desc", status, signal_source, weighted_score,
         "[]", "[]", now, now),
    )
    conn.commit()
    conn.close()


class TestComputeSourceHitRates:
    def test_empty_db(self, hr_db: str):
        rates = compute_source_hit_rates(hr_db)
        assert rates == []

    def test_single_source(self, hr_db: str):
        for i in range(5):
            _insert_idea(hr_db, f"idea_{i}", status="classified", signal_source="perplexity")
        for i in range(3):
            _insert_idea(hr_db, f"dismissed_{i}", status="dismissed", signal_source="perplexity")

        rates = compute_source_hit_rates(hr_db)
        assert len(rates) == 1
        assert rates[0]["source"] == "perplexity"
        assert rates[0]["classified"] == 5
        assert rates[0]["dismissed"] == 3
        # hit_rate = 5/8 = 0.625
        assert rates[0]["hit_rate"] == 0.625

    def test_multiple_sources(self, hr_db: str):
        _insert_idea(hr_db, "a1", status="classified", signal_source="perplexity")
        _insert_idea(hr_db, "a2", status="dismissed", signal_source="chatgpt")

        rates = compute_source_hit_rates(hr_db)
        sources = {r["source"] for r in rates}
        assert "perplexity" in sources
        assert "chatgpt" in sources

    def test_exported_counts_as_classified(self, hr_db: str):
        _insert_idea(hr_db, "exp1", status="exported", signal_source="rss_scanner")
        _insert_idea(hr_db, "dis1", status="dismissed", signal_source="rss_scanner")

        rates = compute_source_hit_rates(hr_db)
        rss = [r for r in rates if r["source"] == "rss_scanner"][0]
        assert rss["classified"] == 1
        assert rss["dismissed"] == 1
        assert rss["hit_rate"] == 0.5


class TestShouldSkipSource:
    def test_unknown_source_not_skipped(self, hr_db: str):
        assert should_skip_source("nonexistent", hr_db) is False

    def test_deprioritized_source_is_skipped(self, hr_db: str):
        conn = sqlite3.connect(hr_db)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """INSERT INTO source_stats
               (source, window_start, window_end, total_ideas,
                classified_ideas, dismissed_ideas, hit_rate,
                is_deprioritized, computed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("bad_source", now, now, 50, 5, 45, 0.1, 1, now),
        )
        conn.commit()
        conn.close()

        assert should_skip_source("bad_source", hr_db) is True

    def test_active_source_not_skipped(self, hr_db: str):
        conn = sqlite3.connect(hr_db)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """INSERT INTO source_stats
               (source, window_start, window_end, total_ideas,
                classified_ideas, dismissed_ideas, hit_rate,
                is_deprioritized, computed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("good_source", now, now, 50, 40, 10, 0.8, 0, now),
        )
        conn.commit()
        conn.close()

        assert should_skip_source("good_source", hr_db) is False


class TestUpdateAllSourceStats:
    def test_no_deprioritization_below_min_samples(self, hr_db: str):
        """Sources with < SOURCE_MIN_SAMPLES should never be deprioritized."""
        # Add 10 ideas (below 30 threshold) with 0% hit rate
        for i in range(10):
            _insert_idea(hr_db, f"dis_{i}", status="dismissed", signal_source="test_source")

        decisions = update_all_source_stats(hr_db)
        test_source = [d for d in decisions if d["source"] == "test_source"]
        assert len(test_source) == 1
        assert test_source[0]["is_deprioritized"] is False

    def test_deprioritization_above_min_samples(self, hr_db: str):
        """Sources with >= 30 samples and hit rate < 0.15 should be deprioritized."""
        # 5 classified, 30 dismissed = hit rate 5/35 = 0.143 < 0.15
        for i in range(5):
            _insert_idea(hr_db, f"good_{i}", status="classified", signal_source="bad_src")
        for i in range(30):
            _insert_idea(hr_db, f"bad_{i}", status="dismissed", signal_source="bad_src")

        decisions = update_all_source_stats(hr_db)
        bad = [d for d in decisions if d["source"] == "bad_src"]
        assert len(bad) == 1
        assert bad[0]["is_deprioritized"] is True

    def test_max_deprioritized_cap(self, hr_db: str):
        """At most 50% of sources can be deprioritized at once."""
        # Create 3 sources, all with terrible hit rates (>= 30 samples each)
        for source in ["src_a", "src_b", "src_c"]:
            for i in range(3):
                _insert_idea(hr_db, f"g_{source}_{i}", status="classified", signal_source=source)
            for i in range(30):
                _insert_idea(hr_db, f"b_{source}_{i}", status="dismissed", signal_source=source)

        decisions = update_all_source_stats(hr_db)
        deprioritized = [d for d in decisions if d["is_deprioritized"]]
        # Max 50% of 3 sources = 1 (floor of cap)
        assert len(deprioritized) <= 1

    def test_writes_to_source_stats_table(self, hr_db: str):
        for i in range(5):
            _insert_idea(hr_db, f"idea_{i}", status="classified", signal_source="perplexity")

        update_all_source_stats(hr_db)

        conn = sqlite3.connect(hr_db)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM source_stats").fetchall()
        conn.close()

        assert len(rows) >= 1
        sources = [r["source"] for r in rows]
        assert "perplexity" in sources


class TestFeedbackLoop:
    """Integration tests verifying the complete feedback loop behavior."""

    def test_deprioritize_then_recover(self, hr_db: str):
        """A source that improves its hit rate should recover from deprioritization."""
        # Phase 1: Bad performance
        for i in range(5):
            _insert_idea(hr_db, f"g1_{i}", status="classified", signal_source="recovering")
        for i in range(35):
            _insert_idea(hr_db, f"b1_{i}", status="dismissed", signal_source="recovering")

        decisions = update_all_source_stats(hr_db)
        rec = [d for d in decisions if d["source"] == "recovering"][0]
        assert rec["is_deprioritized"] is True

        # Phase 2: Improve by adding many classified ideas (simulate recovery)
        for i in range(50):
            _insert_idea(hr_db, f"recovery_{i}", status="classified", signal_source="recovering")

        decisions = update_all_source_stats(hr_db)
        rec = [d for d in decisions if d["source"] == "recovering"][0]
        # hit_rate now = 55/90 = 0.611 > 0.25 recovery threshold
        assert rec["is_deprioritized"] is False
