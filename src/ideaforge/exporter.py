"""Export ideas to ultra-magnus caught_ideas.db."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone

from ideaforge.config import get_ultra_magnus_db_path
from ideaforge.db import get_idea_by_id, update_idea_exported
from ideaforge.models import IdeaStatus

logger = logging.getLogger(__name__)

# Schema for ultra-magnus caught_ideas table
UM_SCHEMA = """
CREATE TABLE IF NOT EXISTS caught_ideas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    raw_content TEXT,
    tags TEXT DEFAULT '[]',
    source_context TEXT,
    status TEXT DEFAULT 'pending',
    stage TEXT DEFAULT 'captured',
    idea_type TEXT DEFAULT 'standalone',
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);
"""


def _ensure_um_table(um_conn: sqlite3.Connection) -> None:
    """Create the caught_ideas table if it doesn't exist."""
    um_conn.executescript(UM_SCHEMA)


def _build_provenance(idea_subreddits: list[str], signal_count: int) -> str:
    """Build a provenance string for source_context."""
    subs = ", ".join(f"r/{s}" for s in idea_subreddits[:5])
    return f"IdeaForge: {signal_count} signals from {subs}"


def export_idea(
    conn: sqlite3.Connection,
    idea_id: int,
    um_db_path: str | None = None,
) -> int:
    """Export an idea to ultra-magnus caught_ideas.db.

    Args:
        conn: IdeaForge database connection.
        idea_id: ID of the idea to export.
        um_db_path: Override path to ultra-magnus DB.

    Returns:
        The ultra-magnus caught_ideas row ID.

    Raises:
        ValueError: If idea not found, not scored, or already exported.
        FileNotFoundError: If ultra-magnus DB path not configured.
    """
    idea = get_idea_by_id(conn, idea_id)
    if idea is None:
        raise ValueError(f"Idea #{idea_id} not found")

    if idea.status == IdeaStatus.EXPORTED:
        raise ValueError(f"Idea #{idea_id} already exported (UM ID: {idea.ultra_magnus_id})")

    if idea.status == IdeaStatus.UNSCORED:
        raise ValueError(f"Idea #{idea_id} has not been scored yet")

    # Resolve ultra-magnus DB path
    if um_db_path is None:
        resolved = get_ultra_magnus_db_path()
        if resolved is None:
            raise FileNotFoundError(
                "ULTRA_MAGNUS_DB_PATH not set. "
                "Set it in .env or pass --um-db-path"
            )
        um_db_path = str(resolved)

    raw_content = f"{idea.description}\n\n{idea.problem_statement}"
    tags = json.dumps(idea.source_subreddits)
    provenance = _build_provenance(idea.source_subreddits, idea.signal_count)
    now = datetime.now(timezone.utc).isoformat()

    um_conn = sqlite3.connect(um_db_path)
    try:
        _ensure_um_table(um_conn)
        cursor = um_conn.execute(
            """INSERT INTO caught_ideas
            (title, raw_content, tags, source_context, status, stage, idea_type,
             created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                idea.title,
                raw_content,
                tags,
                provenance,
                "pending",
                "captured",
                "standalone",
                now,
                now,
            ),
        )
        um_conn.commit()
        um_id = cursor.lastrowid
    finally:
        um_conn.close()

    # Mark as exported in IdeaForge
    update_idea_exported(conn, idea_id, um_id)  # type: ignore[arg-type]

    logger.info("Exported idea #%d to ultra-magnus as #%d", idea_id, um_id)
    return um_id  # type: ignore[return-value]
