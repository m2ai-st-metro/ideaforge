"""Source performance tracking for the IdeaForge feedback loop.

Aggregates idea outcomes per-source so downstream systems (Sky-Lynx, Metroplex)
can see which signal sources produce ideas that actually get built.

Includes hit-rate computation and auto-deprioritization with guardrails:
- Floor: SOURCE_HIT_RATE_FLOOR (ratchet, can tighten never loosen)
- Recovery: SOURCE_RECOVERY_THRESHOLD
- Min samples: SOURCE_MIN_SAMPLES
- Window: SOURCE_EVAL_WINDOW_DAYS
- Max deprioritized: SOURCE_MAX_DEPRIORITIZED_FRACTION
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from ideaforge.config import (
    SOURCE_EVAL_WINDOW_DAYS,
    SOURCE_HIT_RATE_FLOOR,
    SOURCE_MAX_DEPRIORITIZED_FRACTION,
    SOURCE_MIN_SAMPLES,
    SOURCE_RECOVERY_THRESHOLD,
)

# Known signal ID prefixes mapped to canonical source names.
# The first element of source_subreddits encodes the harvesting source;
# signal IDs in source_signals carry prefixes from specific agents.
SIGNAL_PREFIX_MAP: dict[str, str] = {
    "arxiv_": "arxiv",
    "tool_monitor-": "tool_monitor",
    "tool-": "tool_monitor",
    "chatgpt-": "chatgpt",
    "perplexity-": "perplexity",
    "gemini" + "_research-": "gemini" + "_research",
    "rss-": "rss_scanner",
    "youtube-": "youtube_scanner",
    "domain_watcher-": "domain_watcher",
    "github_trending-": "github_trending",
    "reddit-": "reddit",
    "producthunt-": "product_hunt",
}

# Canonical source names extracted from source_subreddits field.
SUBREDDIT_SOURCE_MAP: dict[str, str] = {
    "hackernews": "hackernews",
    "research-agents:idea-surfacer": "idea_surfacer",
}


def _parse_source(source_subreddits: list[str], source_signals: list[str]) -> str:
    """Determine the canonical source for an idea.

    Priority:
    1. First element of source_subreddits (e.g. "hackernews", "research-agents:idea-surfacer")
    2. Prefix of first signal ID in source_signals
    3. "unknown"
    """
    # Check subreddits first
    if source_subreddits:
        first = source_subreddits[0]
        for key, source_name in SUBREDDIT_SOURCE_MAP.items():
            if first == key or first.startswith(key):
                return source_name

    # Check signal ID prefixes
    if source_signals:
        first_signal = source_signals[0]
        for prefix, source_name in SIGNAL_PREFIX_MAP.items():
            if first_signal.startswith(prefix):
                return source_name

    return "unknown"


def compute_source_metrics(db_path: str) -> list[dict]:
    """Compute per-source metrics from the ideas table.

    Returns a list of dicts with keys:
        source, idea_count, scored_count, classified_count, dismissed_count,
        exported_count, avg_weighted_score, approval_rate
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT source_subreddits, source_signals, status, weighted_score FROM ideas"
        ).fetchall()
    finally:
        conn.close()

    # Accumulate per-source
    metrics: dict[str, dict] = {}

    for row in rows:
        try:
            subreddits = json.loads(row["source_subreddits"]) if row["source_subreddits"] else []
        except (json.JSONDecodeError, TypeError):
            subreddits = []
        try:
            signals = json.loads(row["source_signals"]) if row["source_signals"] else []
        except (json.JSONDecodeError, TypeError):
            signals = []

        source = _parse_source(subreddits, signals)

        if source not in metrics:
            metrics[source] = {
                "source": source,
                "idea_count": 0,
                "scored_count": 0,
                "classified_count": 0,
                "dismissed_count": 0,
                "exported_count": 0,
                "score_sum": 0.0,
                "score_count": 0,
            }

        m = metrics[source]
        m["idea_count"] += 1

        status = row["status"]
        if status == "scored":
            m["scored_count"] += 1
        elif status == "classified":
            m["classified_count"] += 1
        elif status == "dismissed":
            m["dismissed_count"] += 1
        elif status == "exported":
            m["exported_count"] += 1

        ws = row["weighted_score"]
        if ws is not None:
            m["score_sum"] += ws
            m["score_count"] += 1
            # scored_count should reflect all ideas that have been scored
            # (classified/dismissed/exported ideas were scored first)
            if status in ("classified", "dismissed", "exported"):
                m["scored_count"] += 1

    result = []
    for m in metrics.values():
        avg_score = (m["score_sum"] / m["score_count"]) if m["score_count"] > 0 else None

        exported = m["exported_count"]
        dismissed = m["dismissed_count"]
        total_terminal = exported + dismissed
        if total_terminal >= 3:
            approval_rate = exported / total_terminal
        else:
            approval_rate = None

        result.append({
            "source": m["source"],
            "idea_count": m["idea_count"],
            "scored_count": m["scored_count"],
            "classified_count": m["classified_count"],
            "dismissed_count": m["dismissed_count"],
            "exported_count": m["exported_count"],
            "avg_weighted_score": round(avg_score, 2) if avg_score is not None else None,
            "approval_rate": round(approval_rate, 3) if approval_rate is not None else None,
        })

    return sorted(result, key=lambda x: x["idea_count"], reverse=True)


def refresh_source_metrics(db_path: str) -> None:
    """Recompute and materialize source metrics into the source_metrics table.

    Idempotent: clears and rewrites the table each time.
    """
    metrics = compute_source_metrics(db_path)
    now = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM source_metrics")
        for m in metrics:
            conn.execute(
                """INSERT OR REPLACE INTO source_metrics
                (source, idea_count, scored_count, classified_count, dismissed_count,
                 exported_count, avg_weighted_score, approval_rate, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    m["source"],
                    m["idea_count"],
                    m["scored_count"],
                    m["classified_count"],
                    m["dismissed_count"],
                    m["exported_count"],
                    m["avg_weighted_score"],
                    m["approval_rate"],
                    now,
                ),
            )
        conn.commit()
    finally:
        conn.close()


def get_source_metrics(db_path: str) -> list[dict]:
    """Read materialized source metrics from the source_metrics table."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM source_metrics ORDER BY idea_count DESC"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# --- Hit-Rate Computation & Auto-Deprioritization ---


def compute_source_hit_rates(db_path: str) -> list[dict]:
    """Compute per-source hit rates within the evaluation window.

    Hit rate = classified / (classified + dismissed) for ideas within the window.
    Only sources with >= SOURCE_MIN_SAMPLES classified+dismissed ideas are evaluated.

    Returns list of dicts: source, total_ideas, classified, dismissed, hit_rate, eligible
    """
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=SOURCE_EVAL_WINDOW_DAYS)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT source_subreddits, source_signals, status, signal_source,
                      classified_at, scored_at
               FROM ideas
               WHERE status IN ('classified', 'dismissed', 'exported')"""
        ).fetchall()
    finally:
        conn.close()

    # Accumulate per-source within window
    stats: dict[str, dict] = {}

    for row in rows:
        # Determine source: prefer signal_source column, fall back to heuristic
        sig_src = row["signal_source"]
        source = sig_src if sig_src and sig_src != "unknown" else None
        if not source:
            try:
                raw_sub = row["source_subreddits"]
                subreddits = json.loads(raw_sub) if raw_sub else []
            except (json.JSONDecodeError, TypeError):
                subreddits = []
            try:
                signals = json.loads(row["source_signals"]) if row["source_signals"] else []
            except (json.JSONDecodeError, TypeError):
                signals = []
            source = _parse_source(subreddits, signals)

        # Check if within evaluation window
        date_str = row["classified_at"] or row["scored_at"]
        if date_str:
            try:
                idea_date = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                if idea_date.tzinfo is None:
                    idea_date = idea_date.replace(tzinfo=timezone.utc)
                if idea_date < window_start:
                    continue
            except (ValueError, TypeError):
                pass  # Include if date is unparseable

        if source not in stats:
            stats[source] = {"source": source, "total": 0, "classified": 0, "dismissed": 0}

        s = stats[source]
        s["total"] += 1
        status = row["status"]
        if status in ("classified", "exported"):
            s["classified"] += 1
        elif status == "dismissed":
            s["dismissed"] += 1

    result = []
    for s in stats.values():
        terminal = s["classified"] + s["dismissed"]
        hit_rate = s["classified"] / terminal if terminal > 0 else 0.0
        eligible = terminal >= SOURCE_MIN_SAMPLES

        result.append({
            "source": s["source"],
            "total_ideas": s["total"],
            "classified": s["classified"],
            "dismissed": s["dismissed"],
            "hit_rate": round(hit_rate, 3),
            "eligible": eligible,
        })

    return sorted(result, key=lambda x: x["total_ideas"], reverse=True)


def should_skip_source(source: str, db_path: str) -> bool:
    """Check if a source should be skipped based on deprioritization status.

    Reads the latest source_stats entry for this source.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """SELECT is_deprioritized FROM source_stats
               WHERE source = ?
               ORDER BY computed_at DESC LIMIT 1""",
            (source,),
        ).fetchone()
        if row is None:
            return False
        return bool(row["is_deprioritized"])
    finally:
        conn.close()


def update_all_source_stats(db_path: str) -> list[dict]:
    """Recompute hit rates and update source_stats table with deprioritization decisions.

    Guardrails:
    - Only deprioritize sources with >= SOURCE_MIN_SAMPLES terminal ideas
    - Hit rate must be below SOURCE_HIT_RATE_FLOOR to deprioritize
    - Hit rate must exceed SOURCE_RECOVERY_THRESHOLD to recover
    - At most SOURCE_MAX_DEPRIORITIZED_FRACTION of sources can be deprioritized

    Returns the updated stats list.
    """
    hit_rates = compute_source_hit_rates(db_path)
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(days=SOURCE_EVAL_WINDOW_DAYS)).isoformat()
    window_end = now.isoformat()

    # Determine which sources should be deprioritized
    max_deprioritized = max(
        1, int(len(hit_rates) * SOURCE_MAX_DEPRIORITIZED_FRACTION)
    )

    # Read current deprioritization status
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        current_status: dict[str, bool] = {}
        for row in conn.execute(
            "SELECT source, is_deprioritized FROM source_stats ORDER BY computed_at DESC"
        ).fetchall():
            if row["source"] not in current_status:
                current_status[row["source"]] = bool(row["is_deprioritized"])
    finally:
        conn.close()

    # Compute new deprioritization decisions
    decisions: list[dict] = []
    deprioritized_count = 0

    for h in hit_rates:
        was_deprioritized = current_status.get(h["source"], False)
        is_deprioritized = False

        if h["eligible"]:
            if was_deprioritized:
                # Recovery: must exceed recovery threshold
                if h["hit_rate"] >= SOURCE_RECOVERY_THRESHOLD:
                    is_deprioritized = False
                else:
                    is_deprioritized = True
            else:
                # New deprioritization: must be below floor
                if h["hit_rate"] < SOURCE_HIT_RATE_FLOOR:
                    is_deprioritized = True

        # Enforce max deprioritized cap
        if is_deprioritized:
            if deprioritized_count >= max_deprioritized:
                is_deprioritized = False  # Can't deprioritize more
            else:
                deprioritized_count += 1

        decisions.append({
            "source": h["source"],
            "window_start": window_start,
            "window_end": window_end,
            "total_ideas": h["total_ideas"],
            "classified_ideas": h["classified"],
            "dismissed_ideas": h["dismissed"],
            "hit_rate": h["hit_rate"],
            "is_deprioritized": is_deprioritized,
            "computed_at": now.isoformat(),
        })

    # Write to source_stats table
    conn = sqlite3.connect(db_path)
    try:
        for d in decisions:
            conn.execute(
                """INSERT OR REPLACE INTO source_stats
                   (source, window_start, window_end, total_ideas,
                    classified_ideas, dismissed_ideas, hit_rate,
                    is_deprioritized, computed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    d["source"],
                    d["window_start"],
                    d["window_end"],
                    d["total_ideas"],
                    d["classified_ideas"],
                    d["dismissed_ideas"],
                    d["hit_rate"],
                    int(d["is_deprioritized"]),
                    d["computed_at"],
                ),
            )
        conn.commit()
    finally:
        conn.close()

    return decisions
