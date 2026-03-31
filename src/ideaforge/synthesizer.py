"""Signal-to-idea synthesizer using Claude."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime, timezone

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import SYNTHESIS_BATCH_SIZE
from ideaforge.db import get_unprocessed_signals, insert_idea, mark_signals_processed
from ideaforge.models import Idea
from ideaforge.prompts import SYNTHESIS_SYSTEM, format_synthesis_prompt

logger = logging.getLogger(__name__)


def synthesize_batch(
    client: ClaudeClient,
    signals: list[dict],
) -> list[dict]:
    """Send a batch of signals to Claude and get back idea dicts.

    Args:
        client: ClaudeClient instance.
        signals: List of signal dicts with keys: signal_id, subreddit, title, selftext,
                 signal_type, score, num_comments.

    Returns:
        List of raw idea dicts from Claude's response.
    """
    user_prompt = format_synthesis_prompt(signals)

    try:
        result = client.generate_json(SYNTHESIS_SYSTEM, user_prompt)
    except ValueError as e:
        logger.error("Synthesis failed for batch: %s", e)
        return []

    if not isinstance(result, list):
        logger.warning("Expected list from Claude, got %s", type(result).__name__)
        return []

    return result


def run_synthesis(
    conn: sqlite3.Connection,
    client: ClaudeClient | None = None,
    dry_run: bool = False,
) -> int:
    """Synthesize ideas from unprocessed signals.

    Args:
        conn: Database connection.
        client: Optional ClaudeClient (created if not provided).
        dry_run: If True, don't save anything.

    Returns:
        Number of ideas created.
    """
    signals = get_unprocessed_signals(conn, limit=SYNTHESIS_BATCH_SIZE)
    if not signals:
        logger.info("No unprocessed signals to synthesize")
        return 0

    logger.info("Synthesizing from %d signals", len(signals))

    if dry_run:
        return 0

    if client is None:
        from ideaforge.config import SYNTHESIS_MODEL
        client = ClaudeClient(model=SYNTHESIS_MODEL)

    # Convert signals to dicts for prompt formatting
    signal_dicts = [
        {
            "signal_id": s.signal_id,
            "subreddit": s.subreddit,
            "title": s.title,
            "selftext": s.selftext,
            "signal_type": s.signal_type.value,
            "score": s.score,
            "num_comments": s.num_comments,
        }
        for s in signals
    ]

    raw_ideas = synthesize_batch(client, signal_dicts)
    batch_id = f"batch_{uuid.uuid4().hex[:8]}"
    ideas_created = 0

    for raw in raw_ideas:
        try:
            idea = Idea(
                title=raw.get("title", "Untitled"),
                description=raw.get("description", ""),
                problem_statement=raw.get("problem_statement", ""),
                target_audience=raw.get("target_audience", ""),
                source_signals=raw.get("source_signal_ids", []),
                source_subreddits=raw.get("source_subreddits", []),
                signal_count=len(raw.get("source_signal_ids", [])),
                synthesized_at=datetime.now(timezone.utc),
                signal_source="hackernews",
            )
            insert_idea(conn, idea)
            ideas_created += 1
        except Exception as e:
            logger.warning("Failed to create idea from Claude output: %s", e)
            continue

    # Mark all signals as processed regardless of idea count
    signal_ids = [s.signal_id for s in signals]
    mark_signals_processed(conn, signal_ids, batch_id)

    logger.info("Created %d ideas from %d signals (batch: %s)", ideas_created, len(signals), batch_id)
    return ideas_created
