#!/usr/bin/env python3
"""Acceptance + QA tests for soundwave_hunt.py. Runs against a TEMP COPY of the live DB
so it never marks real interest_topics as hunted. Run: python3 scripts/test_soundwave_hunt.py
(also pytest-discoverable: each test_* function asserts)."""
import os, sys, shutil, tempfile, sqlite3
sys.path.insert(0, os.path.dirname(__file__))
import soundwave_hunt as H

LIVE = H.DEFAULT_IDEAFORGE_DB


# Deterministic fixture seeded into every temp DB. Tests MUST NOT depend on live
# interest_topics state: real hunts put the seeded topics on cooldown, which used to
# make get_hunt_targets() return 0 and the tests fail spuriously (an IndexError on
# `[0]`). The clone still inherits the live SCHEMA (so schema drift is caught); only
# the DATA is replaced with a known fixture of two due (last_hunted_at=NULL) AGI topics.
_FIXTURE = [
    # (topic, theme, weight, hunt, last_hunted_at)
    ("Path to AGI: timelines & trajectory", "agi-trajectory", 1.0, 1, None),
    ("AI building AI: recursive self-improvement", "agi-trajectory", 1.0, 1, None),
]


def _temp_db():
    # sqlite backup API, NOT shutil.copy: the live DB is in WAL mode, so a file copy of
    # just the .db misses tables/rows still in the -wal file. backup() clones consistently.
    fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
    src = sqlite3.connect(LIVE); dst = sqlite3.connect(path)
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    # Replace live rows with the deterministic fixture so tests are hermetic.
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("DELETE FROM interest_topics")
        conn.executemany(
            """INSERT INTO interest_topics
                 (topic, theme, weight, hunt, last_hunted_at, action_history)
               VALUES (?, ?, ?, ?, ?, '[]')""",
            _FIXTURE,
        )
    conn.close()
    return path


def test_get_hunt_targets_returns_seeded_agi_topics():
    db = _temp_db()
    try:
        t = H.get_hunt_targets(db)
        assert len(t) >= 2, f"expected >=2 hunt targets, got {len(t)}"
        assert all(r["hunt"] == 1 for r in t)
        topics = " ".join(r["topic"].lower() for r in t)
        assert "agi" in topics, "seeded AGI topics not found"
        print(f"  ok: {len(t)} hunt targets due, AGI present")
    finally:
        os.unlink(db)


def test_build_dispatch_nonempty_queries():
    db = _temp_db()
    try:
        for tgt in H.get_hunt_targets(db):
            d = H.build_dispatch(tgt)
            assert d["queries"], f"empty queries for {tgt['topic']}"
            assert d["focus"] and d["topic_id"] == tgt["id"]
        print("  ok: every target yields a dispatch with non-empty queries")
    finally:
        os.unlink(db)


def test_record_findings_writes_file_and_marks_hunted():
    db = _temp_db()
    tmpdir = tempfile.mkdtemp()
    try:
        import pathlib
        tgt = H.get_hunt_targets(db)[0]
        d = H.build_dispatch(tgt)
        path = H.record_findings(tgt, d, "test findings body", db_path=db,
                                 findings_dir=pathlib.Path(tmpdir))
        assert path.exists() and "test findings body" in path.read_text()
        row = sqlite3.connect(db).execute(
            "SELECT last_hunted_at, action_history FROM interest_topics WHERE id=?", (tgt["id"],)).fetchone()
        assert row[0] is not None, "last_hunted_at not set"
        assert "hunt" in row[1], "action_history not appended"
        print("  ok: findings written, last_hunted_at + action_history updated")
    finally:
        os.unlink(db); shutil.rmtree(tmpdir)


def test_cooldown_idempotency():
    """QA: after a hunt, the same topic is NOT re-dispatched within the cooldown."""
    db = _temp_db()
    tmpdir = tempfile.mkdtemp()
    try:
        import pathlib
        before = H.get_hunt_targets(db, cooldown_hours=24)
        tgt = before[0]
        H.record_findings(tgt, H.build_dispatch(tgt), "x", db_path=db, findings_dir=pathlib.Path(tmpdir))
        after = H.get_hunt_targets(db, cooldown_hours=24)
        assert tgt["id"] not in [r["id"] for r in after], "topic re-dispatched within cooldown (not idempotent)"
        assert len(after) == len(before) - 1
        print(f"  ok: cooldown holds — {len(before)} -> {len(after)} after one hunt")
    finally:
        os.unlink(db); shutil.rmtree(tmpdir)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    print(f"running {len(fns)} tests against temp copies of {LIVE}")
    failed = 0
    for fn in fns:
        try:
            print(f"- {fn.__name__}"); fn()
        except AssertionError as e:
            failed += 1; print(f"  FAIL: {e}")
    print(f"\n{'ALL PASS' if not failed else f'{failed} FAILED'} ({len(fns)-failed}/{len(fns)})")
    sys.exit(1 if failed else 0)
