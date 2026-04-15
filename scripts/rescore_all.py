"""Re-score all ideas with updated scoring prompt.

Usage:
    python scripts/rescore_all.py                         # Full re-score
    python scripts/rescore_all.py --dry-run               # Count only, no API calls
    python scripts/rescore_all.py --limit 5               # Re-score first 5 only
    python scripts/rescore_all.py --broken-rationale-only # Only ideas with placeholder rationales (pre-532ad9d)
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
import time
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ideaforge.claude_client import ClaudeClient
from ideaforge.config import get_db_path
from ideaforge.db import update_idea_scores
from ideaforge.models import Idea
from ideaforge.scorer import compute_weighted_score, score_idea

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def get_all_scored_ideas(
    conn: sqlite3.Connection, broken_rationale_only: bool = False
) -> list[dict]:
    """Get ideas that have scores, as dicts.

    Args:
        conn: DB connection.
        broken_rationale_only: If True, only return ideas whose score_rationale
            contains the literal prompt placeholder "1-2 sentence reasoning"
            (pre-532ad9d scoring bug). These ideas have unreliable scores
            produced before the validation check was added.
    """
    query = (
        "SELECT id, title, description, problem_statement, target_audience, "
        "signal_count, source_subreddits, weighted_score "
        "FROM ideas WHERE weighted_score IS NOT NULL"
    )
    if broken_rationale_only:
        query += " AND score_rationale LIKE '%1-2 sentence reasoning%'"
    query += " ORDER BY id"
    rows = conn.execute(query).fetchall()
    results = []
    for row in rows:
        subreddits = row["source_subreddits"]
        if subreddits and isinstance(subreddits, str):
            import json as _json
            try:
                subreddits = _json.loads(subreddits)
            except (ValueError, TypeError):
                subreddits = []
        results.append({
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "problem_statement": row["problem_statement"],
            "target_audience": row["target_audience"],
            "signal_count": row["signal_count"] or 0,
            "source_subreddits": subreddits or [],
            "weighted_score": row["weighted_score"],
        })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-score all ideas with updated prompt")
    parser.add_argument("--dry-run", action="store_true", help="Count only")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of ideas")
    parser.add_argument(
        "--broken-rationale-only",
        action="store_true",
        help="Only re-score ideas with placeholder rationales (pre-532ad9d Nemotron-3 bug)",
    )
    args = parser.parse_args()

    db_path = get_db_path()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    ideas = get_all_scored_ideas(conn, broken_rationale_only=args.broken_rationale_only)

    if args.limit > 0:
        ideas = ideas[: args.limit]

    logger.info("Found %d ideas to re-score", len(ideas))

    if args.dry_run:
        return

    client = ClaudeClient()
    scored = 0
    failed = 0
    deltas: list[tuple[str, float, float]] = []

    for i, idea_dict in enumerate(ideas, 1):
        old_weighted = idea_dict["weighted_score"] or 0.0
        logger.info("[%d/%d] Scoring: %s (old=%.2f)", i, len(ideas), idea_dict["title"], old_weighted)

        # Build a minimal Idea-like object for score_idea
        idea_obj = Idea(
            id=idea_dict["id"],
            title=idea_dict["title"],
            description=idea_dict["description"],
            problem_statement=idea_dict["problem_statement"],
            target_audience=idea_dict["target_audience"],
            signal_count=idea_dict["signal_count"],
            source_subreddits=idea_dict["source_subreddits"],
        )

        dimensions = score_idea(client, idea_obj)
        if dimensions is None:
            logger.warning("  FAILED — skipping")
            failed += 1
            time.sleep(1)
            continue

        new_weighted = compute_weighted_score(dimensions)
        delta = new_weighted - old_weighted

        update_idea_scores(
            conn,
            idea_dict["id"],
            opportunity=dimensions.opportunity,
            problem=dimensions.problem,
            feasibility=dimensions.feasibility,
            why_now=dimensions.why_now,
            competition=dimensions.competition,
            factory_fit=dimensions.factory_fit,
            weighted=new_weighted,
            rationale=dimensions.rationale,
        )
        scored += 1
        deltas.append((idea_dict["title"], old_weighted, new_weighted))

        logger.info(
            "  NEW: O:%.0f P:%.0f F:%.0f W:%.0f C:%.0f FF:%.0f -> %.2f (%+.2f)",
            dimensions.opportunity,
            dimensions.problem,
            dimensions.feasibility,
            dimensions.why_now,
            dimensions.competition,
            dimensions.factory_fit,
            new_weighted,
            delta,
        )

        # Brief pause to avoid rate limiting
        time.sleep(0.5)

    # Summary
    print("\n" + "=" * 60)
    print(f"RE-SCORE COMPLETE: {scored} scored, {failed} failed")
    print("=" * 60)

    if deltas:
        avg_old = sum(d[1] for d in deltas) / len(deltas)
        avg_new = sum(d[2] for d in deltas) / len(deltas)
        print(f"\nAverage weighted score: {avg_old:.2f} -> {avg_new:.2f} ({avg_new - avg_old:+.2f})")

        # Show biggest movers
        deltas.sort(key=lambda d: d[2] - d[1])
        print("\nBiggest drops:")
        for title, old, new in deltas[:5]:
            print(f"  {title}: {old:.2f} -> {new:.2f} ({new - old:+.2f})")

        print("\nBiggest gains:")
        for title, old, new in deltas[-5:]:
            print(f"  {title}: {old:.2f} -> {new:.2f} ({new - old:+.2f})")

    print(f"\nNote: All re-scored ideas now have status='scored'.")
    print("Run 'ideaforge classify --force' to re-classify with new scores.")


if __name__ == "__main__":
    main()
