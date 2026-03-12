"""Tests for the ultra-magnus exporter."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from ideaforge.db import get_idea_by_id, insert_idea, update_idea_classification, update_idea_scores
from ideaforge.exporter import export_idea
from ideaforge.models import ArtifactType, Idea, IdeaStatus


def _make_classified_idea(
    conn: sqlite3.Connection,
    title: str = "Test Idea",
    artifact_type: ArtifactType = ArtifactType.PRODUCT,
) -> int:
    """Insert, score, and classify an idea, returning its ID."""
    idea_id = insert_idea(conn, Idea(
        title=title,
        description="A test product",
        problem_statement="Users struggle with X",
        target_audience="Developers",
        source_signals=["sig_SaaS_p1", "sig_SaaS_p2"],
        source_subreddits=["SaaS", "startups"],
        signal_count=2,
    ))
    update_idea_scores(
        conn, idea_id,
        opportunity=8, problem=7, feasibility=6,
        why_now=5, competition=9, weighted=7.1,
        rationale={"opportunity": "Good market"},
    )
    update_idea_classification(
        conn, idea_id,
        artifact_type=artifact_type,
        rationale="Test classification",
        confidence=0.85,
        struggling_user="Test user persona",
    )
    return idea_id


class TestExportIdea:
    def test_successful_export(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = _make_classified_idea(conn)
        um_db = str(tmp_path / "caught_ideas.db")

        um_id = export_idea(conn, idea_id, um_db_path=um_db)
        assert um_id >= 1

        # Verify IdeaForge side
        idea = get_idea_by_id(conn, idea_id)
        assert idea.status == IdeaStatus.EXPORTED
        assert idea.ultra_magnus_id == str(um_id)

        # Verify ultra-magnus side
        um_conn = sqlite3.connect(um_db)
        um_conn.row_factory = sqlite3.Row
        row = um_conn.execute("SELECT * FROM caught_ideas WHERE id = ?", (um_id,)).fetchone()
        um_conn.close()

        assert row["title"] == "Test Idea"
        assert "Users struggle with X" in row["raw_content"]
        assert row["status"] == "pending"
        assert row["stage"] == "captured"
        assert "IdeaForge: 2 signals" in row["source_context"]
        tags = json.loads(row["tags"])
        assert "SaaS" in tags
        # Classification columns
        assert row["artifact_type"] == "product"
        assert row["route_confidence"] == 0.85
        assert row["route_rationale"] == "Test classification"
        assert row["struggling_user"] == "Test user persona"
        assert row["ideaforge_id"] == idea_id
        assert row["weighted_score"] == 7.1

    def test_not_found(self, conn: sqlite3.Connection, tmp_path: Path):
        with pytest.raises(ValueError, match="not found"):
            export_idea(conn, 999, um_db_path=str(tmp_path / "um.db"))

    def test_unscored(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = insert_idea(conn, Idea(
            title="Unscored", description="D",
            problem_statement="P", target_audience="A",
        ))
        with pytest.raises(ValueError, match="not been scored"):
            export_idea(conn, idea_id, um_db_path=str(tmp_path / "um.db"))

    def test_scored_but_not_classified(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = insert_idea(conn, Idea(
            title="Scored Only", description="D",
            problem_statement="P", target_audience="A",
        ))
        update_idea_scores(
            conn, idea_id,
            opportunity=7, problem=6, feasibility=5,
            why_now=4, competition=8, weighted=6.0,
            rationale={},
        )
        with pytest.raises(ValueError, match="not been classified"):
            export_idea(conn, idea_id, um_db_path=str(tmp_path / "um.db"))

    def test_dismissed_cannot_export(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = _make_classified_idea(conn, artifact_type=ArtifactType.DISMISS)
        # The helper classifies with DISMISS which sets status to DISMISSED
        with pytest.raises(ValueError, match="dismissed"):
            export_idea(conn, idea_id, um_db_path=str(tmp_path / "um.db"))

    def test_export_with_tool_type(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = _make_classified_idea(conn, artifact_type=ArtifactType.TOOL)
        um_db = str(tmp_path / "caught_ideas.db")

        um_id = export_idea(conn, idea_id, um_db_path=um_db)
        um_conn = sqlite3.connect(um_db)
        um_conn.row_factory = sqlite3.Row
        row = um_conn.execute("SELECT * FROM caught_ideas WHERE id = ?", (um_id,)).fetchone()
        um_conn.close()

        assert row["artifact_type"] == "tool"

    def test_already_exported(self, conn: sqlite3.Connection, tmp_path: Path):
        idea_id = _make_classified_idea(conn)
        um_db = str(tmp_path / "caught_ideas.db")

        export_idea(conn, idea_id, um_db_path=um_db)
        with pytest.raises(ValueError, match="already exported"):
            export_idea(conn, idea_id, um_db_path=um_db)

    def test_no_um_path_configured(self, conn: sqlite3.Connection, monkeypatch):
        idea_id = _make_classified_idea(conn)
        monkeypatch.delenv("ULTRA_MAGNUS_DB_PATH", raising=False)

        with pytest.raises(FileNotFoundError, match="ULTRA_MAGNUS_DB_PATH"):
            export_idea(conn, idea_id)

    def test_multiple_exports(self, conn: sqlite3.Connection, tmp_path: Path):
        id1 = _make_classified_idea(conn, title="Idea One")
        id2 = _make_classified_idea(conn, title="Idea Two")
        um_db = str(tmp_path / "caught_ideas.db")

        um_id1 = export_idea(conn, id1, um_db_path=um_db)
        um_id2 = export_idea(conn, id2, um_db_path=um_db)
        assert um_id1 != um_id2

        um_conn = sqlite3.connect(um_db)
        count = um_conn.execute("SELECT COUNT(*) FROM caught_ideas").fetchone()[0]
        um_conn.close()
        assert count == 2
