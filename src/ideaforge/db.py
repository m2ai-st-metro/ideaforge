"""SQLite database schema and CRUD operations."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def _safe_json_loads(text: str | None) -> dict | None:
    """Parse JSON safely, returning None on invalid input."""
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        logger.debug("Invalid JSON in score_rationale: %s", text[:100])
        return None


def _safe_artifact_type(raw: str | None):
    """Parse ArtifactType safely, falling back to TOOL for unknown types."""
    if not raw:
        return None
    try:
        return ArtifactType(raw)
    except ValueError:
        # Map known variants to canonical types
        _ALIASES = {"cli_tool": ArtifactType.TOOL, "mcp_server": ArtifactType.TOOL, "library": ArtifactType.TOOL}
        return _ALIASES.get(raw, ArtifactType.TOOL)

from ideaforge.models import ArtifactType, Idea, IdeaStatus, PipelineStatus, Signal, SignalType

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id TEXT UNIQUE NOT NULL,
    subreddit TEXT NOT NULL,
    post_id TEXT NOT NULL,
    title TEXT NOT NULL,
    selftext TEXT DEFAULT '',
    author TEXT DEFAULT '',
    url TEXT DEFAULT '',
    score INTEGER DEFAULT 0,
    num_comments INTEGER DEFAULT 0,
    created_utc REAL DEFAULT 0,
    signal_type TEXT NOT NULL,
    matched_keywords TEXT DEFAULT '[]',
    harvested_at TIMESTAMP NOT NULL,
    processed INTEGER DEFAULT 0,
    batch_id TEXT
);

CREATE TABLE IF NOT EXISTS ideas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    problem_statement TEXT DEFAULT '',
    target_audience TEXT DEFAULT '',
    source_signals TEXT DEFAULT '[]',
    source_subreddits TEXT DEFAULT '[]',
    signal_count INTEGER DEFAULT 0,
    opportunity_score REAL,
    problem_score REAL,
    feasibility_score REAL,
    why_now_score REAL,
    competition_score REAL,
    weighted_score REAL,
    score_rationale TEXT,
    artifact_type TEXT,
    route_rationale TEXT,
    route_confidence REAL,
    struggling_user TEXT,
    classified_at TIMESTAMP,
    status TEXT DEFAULT 'unscored',
    synthesized_at TIMESTAMP,
    scored_at TIMESTAMP,
    exported_at TIMESTAMP,
    ultra_magnus_id TEXT,
    claimed_by TEXT,
    claimed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_signals_processed ON signals(processed);
CREATE INDEX IF NOT EXISTS idx_signals_subreddit ON signals(subreddit);
CREATE INDEX IF NOT EXISTS idx_ideas_status ON ideas(status);
CREATE INDEX IF NOT EXISTS idx_ideas_weighted_score ON ideas(weighted_score);
"""


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Create a database connection with row factory."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path) -> None:
    """Create database schema."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        migrate_add_classification(conn)
        migrate_add_claim_columns(conn)
        migrate_fix_ultra_magnus_id_type(conn)
        migrate_add_factory_fit(conn)
        migrate_add_source_metrics(conn)
        migrate_add_signal_source(conn)
        migrate_add_source_stats(conn)
        migrate_add_build_outcome(conn)
        migrate_add_scoring_weights(conn)
        migrate_add_reality_data(conn)
        migrate_add_strategic_theme(conn)
        migrate_add_capability_gaps(conn)
        migrate_add_life_domain_scoring(conn)
        migrate_add_agentic_relief(conn)
    finally:
        conn.close()


def migrate_add_agentic_relief(conn: sqlite3.Connection) -> None:
    """Add agentic_relief + weight_hint columns to ideas (2026-05-12, R-A 1.6).

    Pivot R2 fix: the synthesizer (research-agents/idea-surfacer) packs
    `agentic_relief` and `weight_hint` into the score_rationale JSON
    envelope, which the life-domain scorer then overwrites with its
    5-factor breakdown. The Builder prompt instructs the LLM to anchor
    on these two fields, but they never reach it. Dedicated columns
    let the writer persist them once and the reader surface them
    unchanged — no JSON-envelope contention with the scorer.

    Both columns are nullable so existing rows survive the migration
    unchanged. The classifier + scorer do not touch them; only the
    writer writes them and the reader reads them.
    """
    for col, dtype in [
        ("agentic_relief", "TEXT"),
        ("weight_hint", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE ideas ADD COLUMN {col} {dtype}")
        except sqlite3.OperationalError:
            pass  # Column already exists
    conn.commit()


def migrate_add_life_domain_scoring(conn: sqlite3.Connection) -> None:
    """Add life-domain scoring columns and the scoring_rubric router (2026-05-08).

    Life-domain rubric scores ideas on relatability/plausibility/weight/audience/novelty
    (5 factors, 100 points pre-normalize). The legacy 'tech' rubric scores
    opportunity/problem/feasibility/why_now/competition/factory_fit. Both rubrics
    write to weighted_score on a 0-10 scale so Metroplex's ideaforge_reader
    (which orders by weighted_score DESC) keeps working without changes.

    Per-rubric score columns are append-only — see DATA_CONTRACT.md.
    """
    for col, dtype in [
        ("relatability_score", "REAL"),
        ("plausibility_score", "REAL"),
        ("weight_score", "REAL"),
        ("audience_score", "REAL"),
        ("novelty_score", "REAL"),
        ("scoring_rubric", "TEXT DEFAULT 'tech'"),
    ]:
        try:
            conn.execute(f"ALTER TABLE ideas ADD COLUMN {col} {dtype}")
        except sqlite3.OperationalError:
            pass  # Column already exists
    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ideas_scoring_rubric "
            "ON ideas(scoring_rubric)"
        )
    except sqlite3.OperationalError:
        pass
    conn.commit()


def migrate_add_classification(conn: sqlite3.Connection) -> None:
    """Add classification columns to existing ideas table."""
    for col, dtype in [
        ("artifact_type", "TEXT"),
        ("route_rationale", "TEXT"),
        ("route_confidence", "REAL"),
        ("struggling_user", "TEXT"),
        ("classified_at", "TIMESTAMP"),
    ]:
        try:
            conn.execute(f"ALTER TABLE ideas ADD COLUMN {col} {dtype}")
        except sqlite3.OperationalError:
            pass  # Column already exists
    conn.commit()


def migrate_add_factory_fit(conn: sqlite3.Connection) -> None:
    """Add factory_fit_score column to ideas table (Phase 14 scorer upgrade)."""
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN factory_fit_score REAL")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists


def migrate_add_source_metrics(conn: sqlite3.Connection) -> None:
    """Create source_metrics table for per-source performance tracking (L5 A1)."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS source_metrics (
            source TEXT PRIMARY KEY,
            idea_count INTEGER DEFAULT 0,
            scored_count INTEGER DEFAULT 0,
            classified_count INTEGER DEFAULT 0,
            dismissed_count INTEGER DEFAULT 0,
            exported_count INTEGER DEFAULT 0,
            avg_weighted_score REAL,
            approval_rate REAL,
            weight REAL DEFAULT 1.0,
            updated_at TEXT NOT NULL
        );
    """)
    conn.commit()


def migrate_add_signal_source(conn: sqlite3.Connection) -> None:
    """Add signal_source column to ideas table for per-source tracking."""
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN signal_source TEXT DEFAULT 'unknown'")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists


def migrate_add_source_stats(conn: sqlite3.Connection) -> None:
    """Create source_stats table for per-source hit-rate tracking and deprioritization."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS source_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            total_ideas INTEGER DEFAULT 0,
            classified_ideas INTEGER DEFAULT 0,
            dismissed_ideas INTEGER DEFAULT 0,
            hit_rate REAL DEFAULT 0.0,
            is_deprioritized INTEGER DEFAULT 0,
            computed_at TEXT NOT NULL,
            UNIQUE(source, window_end)
        );
    """)
    conn.commit()


def migrate_add_build_outcome(conn: sqlite3.Connection) -> None:
    """Add build_outcome column to ideas table (L5 B3: outcome-informed scoring)."""
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN build_outcome TEXT DEFAULT NULL")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists


def migrate_add_scoring_weights(conn: sqlite3.Connection) -> None:
    """Create scoring_weights table for dynamic weight tuning (L5 B3)."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS scoring_weights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            weights TEXT NOT NULL,
            correlation REAL,
            sample_size INTEGER NOT NULL,
            applied_at TEXT NOT NULL
        );
    """)
    conn.commit()


def migrate_add_reality_data(conn: sqlite3.Connection) -> None:
    """Add reality_data JSON column to ideas table (pre-score market enrichment)."""
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN reality_data TEXT DEFAULT NULL")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # Column already exists


def migrate_add_claim_columns(conn: sqlite3.Connection) -> None:
    """Add claimed_by/claimed_at columns used by Metroplex to track idea ownership."""
    for col, dtype in [
        ("claimed_by", "TEXT"),
        ("claimed_at", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE ideas ADD COLUMN {col} {dtype}")
        except sqlite3.OperationalError:
            pass  # Column already exists
    conn.commit()


def migrate_add_strategic_theme(conn: sqlite3.Connection) -> None:
    """Add strategic_theme column for goal traceability (Paperclip pattern)."""
    try:
        conn.execute("ALTER TABLE ideas ADD COLUMN strategic_theme TEXT DEFAULT NULL")
    except sqlite3.OperationalError:
        pass  # Column already exists
    conn.commit()


def migrate_add_capability_gaps(conn: sqlite3.Connection) -> None:
    """Create capability_gaps table for orchestrator_reflector post-mortems.

    These are internal build-failure signals from ClaudeClaw, not market ideas.
    Separated from the ideas table (2026-04-15) to stop them polluting the
    scoring/classification pipeline.
    """
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS capability_gaps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        problem_statement TEXT DEFAULT '',
        target_audience TEXT DEFAULT '',
        source_signals TEXT DEFAULT '[]',
        signal_source TEXT DEFAULT 'orchestrator_reflector',
        signal_count INTEGER DEFAULT 0,
        status TEXT DEFAULT 'raw',
        created_at TIMESTAMP NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_capability_gaps_status
        ON capability_gaps(status);
    """)
    conn.commit()


def migrate_fix_ultra_magnus_id_type(conn: sqlite3.Connection) -> None:
    """Ensure ultra_magnus_id column exists as TEXT (UM uses UUID strings, not integers).

    SQLite doesn't support ALTER COLUMN, but its type affinity means the existing
    INTEGER-declared column already stores TEXT values correctly. This migration
    is a no-op on existing DBs but documents the intended type. On fresh DBs,
    the column is created as TEXT in the schema below.
    """
    # For existing DBs the column already exists (as INTEGER affinity but storing TEXT).
    # Nothing to alter — SQLite's dynamic typing handles it. This function exists
    # to document the contract and ensure fresh DBs get the right schema.
    pass


# --- Signal CRUD ---

def insert_signal(conn: sqlite3.Connection, signal: Signal) -> bool:
    """Insert a signal. Returns True if inserted, False if duplicate."""
    try:
        cursor = conn.execute(
            """INSERT OR IGNORE INTO signals
            (signal_id, subreddit, post_id, title, selftext, author, url,
             score, num_comments, created_utc, signal_type, matched_keywords,
             harvested_at, processed, batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                signal.signal_id,
                signal.subreddit,
                signal.post_id,
                signal.title,
                signal.selftext,
                signal.author,
                signal.url,
                signal.score,
                signal.num_comments,
                signal.created_utc,
                signal.signal_type.value,
                json.dumps(signal.matched_keywords),
                signal.harvested_at or datetime.now(timezone.utc).isoformat(),
                int(signal.processed),
                signal.batch_id,
            ),
        )
        conn.commit()
        return cursor.rowcount > 0
    except sqlite3.Error:
        return False


def insert_signals(conn: sqlite3.Connection, signals: list[Signal]) -> int:
    """Bulk insert signals. Returns count of newly inserted."""
    inserted = 0
    for signal in signals:
        if insert_signal(conn, signal):
            inserted += 1
    return inserted


def get_unprocessed_signals(conn: sqlite3.Connection, limit: int = 100) -> list[Signal]:
    """Get signals not yet fed to synthesizer."""
    rows = conn.execute(
        "SELECT * FROM signals WHERE processed = 0 ORDER BY score DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_row_to_signal(row) for row in rows]


def mark_signals_processed(conn: sqlite3.Connection, signal_ids: list[str], batch_id: str) -> None:
    """Mark signals as processed with a batch ID."""
    if not signal_ids:
        return
    placeholders = ",".join("?" for _ in signal_ids)
    conn.execute(
        f"UPDATE signals SET processed = 1, batch_id = ? WHERE signal_id IN ({placeholders})",
        [batch_id, *signal_ids],
    )
    conn.commit()


def _row_to_signal(row: sqlite3.Row) -> Signal:
    """Convert a database row to a Signal model."""
    return Signal(
        id=row["id"],
        signal_id=row["signal_id"],
        subreddit=row["subreddit"],
        post_id=row["post_id"],
        title=row["title"],
        selftext=row["selftext"],
        author=row["author"],
        url=row["url"],
        score=row["score"],
        num_comments=row["num_comments"],
        created_utc=row["created_utc"],
        signal_type=SignalType(row["signal_type"]),
        matched_keywords=json.loads(row["matched_keywords"]),
        harvested_at=row["harvested_at"],
        processed=bool(row["processed"]),
        batch_id=row["batch_id"],
    )


# --- Idea CRUD ---

def insert_idea(conn: sqlite3.Connection, idea: Idea) -> int:
    """Insert an idea. Returns the new row ID."""
    cursor = conn.execute(
        """INSERT INTO ideas
        (title, description, problem_statement, target_audience,
         source_signals, source_subreddits, signal_count,
         status, synthesized_at, signal_source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            idea.title,
            idea.description,
            idea.problem_statement,
            idea.target_audience,
            json.dumps(idea.source_signals),
            json.dumps(idea.source_subreddits),
            idea.signal_count,
            idea.status.value,
            idea.synthesized_at or datetime.now(timezone.utc).isoformat(),
            idea.signal_source,
        ),
    )
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


def get_unscored_ideas(conn: sqlite3.Connection) -> list[Idea]:
    """Get unscored ideas for the legacy tech rubric.

    Excludes ``scoring_rubric = 'life_domain'`` rows so the tech scorer
    does not steal life-domain rows from ``life_domain_scorer``. Mirrors
    the rubric filter already present in
    ``life_domain_scorer._get_unscored_life_domain_ideas`` (sibling pattern).
    NULL rubric is treated as legacy 'tech' (back-compat with rows that
    predate the 2026-05-08 ``scoring_rubric`` column migration).
    """
    rows = conn.execute(
        "SELECT * FROM ideas "
        "WHERE status = ? "
        "  AND (scoring_rubric IS NULL OR scoring_rubric != 'life_domain') "
        "ORDER BY signal_count DESC",
        (IdeaStatus.UNSCORED.value,),
    ).fetchall()
    return [_row_to_idea(row) for row in rows]


def get_idea_by_id(conn: sqlite3.Connection, idea_id: int) -> Idea | None:
    """Get a single idea by ID."""
    row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
    if row is None:
        return None
    return _row_to_idea(row)


def update_idea_scores(
    conn: sqlite3.Connection,
    idea_id: int,
    opportunity: float,
    problem: float,
    feasibility: float,
    why_now: float,
    competition: float,
    weighted: float,
    rationale: dict,
    factory_fit: float = 5.0,
) -> None:
    """Update an idea with scores."""
    conn.execute(
        """UPDATE ideas SET
            opportunity_score = ?, problem_score = ?, feasibility_score = ?,
            why_now_score = ?, competition_score = ?, factory_fit_score = ?,
            weighted_score = ?,
            score_rationale = ?, status = ?, scored_at = ?
        WHERE id = ?""",
        (
            opportunity, problem, feasibility, why_now, competition, factory_fit,
            weighted,
            json.dumps(rationale),
            IdeaStatus.SCORED.value,
            datetime.now(timezone.utc).isoformat(),
            idea_id,
        ),
    )
    conn.commit()


def update_idea_reality_data(
    conn: sqlite3.Connection, idea_id: int, reality_data: dict
) -> None:
    """Store reality check data for an idea."""
    conn.execute(
        "UPDATE ideas SET reality_data = ? WHERE id = ?",
        (json.dumps(reality_data), idea_id),
    )
    conn.commit()


def update_idea_exported(
    conn: sqlite3.Connection, idea_id: int, ultra_magnus_id: str | int
) -> None:
    """Mark an idea as exported to ultra-magnus."""
    conn.execute(
        """UPDATE ideas SET
            status = ?, exported_at = ?, ultra_magnus_id = ?
        WHERE id = ?""",
        (
            IdeaStatus.EXPORTED.value,
            datetime.now(timezone.utc).isoformat(),
            ultra_magnus_id,
            idea_id,
        ),
    )
    conn.commit()


def _row_to_idea(row: sqlite3.Row) -> Idea:
    """Convert a database row to an Idea model."""
    rationale = row["score_rationale"]
    artifact_raw = row["artifact_type"]
    return Idea(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        problem_statement=row["problem_statement"],
        target_audience=row["target_audience"],
        source_signals=json.loads(row["source_signals"]),
        source_subreddits=json.loads(row["source_subreddits"]),
        signal_count=row["signal_count"],
        opportunity_score=row["opportunity_score"],
        problem_score=row["problem_score"],
        feasibility_score=row["feasibility_score"],
        why_now_score=row["why_now_score"],
        competition_score=row["competition_score"],
        factory_fit_score=row["factory_fit_score"] if "factory_fit_score" in row.keys() else None,
        weighted_score=row["weighted_score"],
        score_rationale=_safe_json_loads(rationale),
        artifact_type=_safe_artifact_type(artifact_raw),
        route_rationale=row["route_rationale"],
        route_confidence=row["route_confidence"],
        struggling_user=row["struggling_user"],
        classified_at=row["classified_at"],
        status=IdeaStatus(row["status"]),
        synthesized_at=row["synthesized_at"],
        scored_at=row["scored_at"],
        exported_at=row["exported_at"],
        ultra_magnus_id=row["ultra_magnus_id"],
        strategic_theme=row["strategic_theme"] if "strategic_theme" in row.keys() else None,
        claimed_by=row["claimed_by"],
        claimed_at=row["claimed_at"],
        signal_source=row["signal_source"] if "signal_source" in row.keys() else "unknown",
        reality_data=(
            _safe_json_loads(row["reality_data"]) if "reality_data" in row.keys() else None
        ),
    )


# --- Classification CRUD ---

def get_scored_unclassified_ideas(conn: sqlite3.Connection) -> list[Idea]:
    """Get ideas with status='scored' (ready for classification)."""
    rows = conn.execute(
        "SELECT * FROM ideas WHERE status = ? ORDER BY weighted_score DESC",
        (IdeaStatus.SCORED.value,),
    ).fetchall()
    return [_row_to_idea(row) for row in rows]


def update_idea_classification(
    conn: sqlite3.Connection,
    idea_id: int,
    artifact_type: ArtifactType,
    rationale: str,
    confidence: float,
    struggling_user: str = "",
    strategic_theme: str | None = None,
) -> None:
    """Update an idea with classification results."""
    status = IdeaStatus.DISMISSED if artifact_type == ArtifactType.DISMISS else IdeaStatus.CLASSIFIED
    conn.execute(
        """UPDATE ideas SET
            artifact_type = ?, route_rationale = ?, route_confidence = ?,
            struggling_user = ?, classified_at = ?, status = ?, strategic_theme = ?
        WHERE id = ?""",
        (
            artifact_type.value,
            rationale,
            confidence,
            struggling_user,
            datetime.now(timezone.utc).isoformat(),
            status.value,
            strategic_theme,
            idea_id,
        ),
    )
    conn.commit()


def get_classified_ideas(
    conn: sqlite3.Connection, artifact_type: ArtifactType | None = None
) -> list[Idea]:
    """Get classified ideas, optionally filtered by artifact type."""
    if artifact_type is not None:
        rows = conn.execute(
            "SELECT * FROM ideas WHERE status = ? AND artifact_type = ? ORDER BY weighted_score DESC",
            (IdeaStatus.CLASSIFIED.value, artifact_type.value),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ideas WHERE status = ? ORDER BY weighted_score DESC",
            (IdeaStatus.CLASSIFIED.value,),
        ).fetchall()
    return [_row_to_idea(row) for row in rows]


# --- Pipeline Status ---

def get_pipeline_status(conn: sqlite3.Connection) -> PipelineStatus:
    """Get a summary of the pipeline state."""
    total_signals = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    unprocessed = conn.execute(
        "SELECT COUNT(*) FROM signals WHERE processed = 0"
    ).fetchone()[0]
    total_ideas = conn.execute("SELECT COUNT(*) FROM ideas").fetchone()[0]
    unscored = conn.execute(
        "SELECT COUNT(*) FROM ideas WHERE status = ?", (IdeaStatus.UNSCORED.value,)
    ).fetchone()[0]
    scored = conn.execute(
        "SELECT COUNT(*) FROM ideas WHERE status = ?", (IdeaStatus.SCORED.value,)
    ).fetchone()[0]
    classified = conn.execute(
        "SELECT COUNT(*) FROM ideas WHERE status = ?", (IdeaStatus.CLASSIFIED.value,)
    ).fetchone()[0]
    dismissed = conn.execute(
        "SELECT COUNT(*) FROM ideas WHERE status = ?", (IdeaStatus.DISMISSED.value,)
    ).fetchone()[0]
    exported = conn.execute(
        "SELECT COUNT(*) FROM ideas WHERE status = ?", (IdeaStatus.EXPORTED.value,)
    ).fetchone()[0]

    # Count by artifact type for classified ideas
    type_rows = conn.execute(
        "SELECT artifact_type, COUNT(*) FROM ideas WHERE artifact_type IS NOT NULL GROUP BY artifact_type"
    ).fetchall()
    classified_by_type = {row[0]: row[1] for row in type_rows}

    top_rows = conn.execute(
        """SELECT * FROM ideas WHERE weighted_score IS NOT NULL
        ORDER BY weighted_score DESC LIMIT 5"""
    ).fetchall()
    top_ideas = [_row_to_idea(row) for row in top_rows]

    return PipelineStatus(
        total_signals=total_signals,
        unprocessed_signals=unprocessed,
        processed_signals=total_signals - unprocessed,
        total_ideas=total_ideas,
        unscored_ideas=unscored,
        scored_ideas=scored,
        classified_ideas=classified,
        dismissed_ideas=dismissed,
        exported_ideas=exported,
        classified_by_type=classified_by_type,
        top_ideas=top_ideas,
    )
