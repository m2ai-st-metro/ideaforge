#!/usr/bin/env python3
"""
Soundwave hunt consumer — Phase 4 starter for the interest model.

Reads `interest_topics WHERE hunt=1` (the topics Matthew flagged for Soundwave to
lead into), turns each into a research DISPATCH, and records the resulting findings.
This is the CONSUMER the seeded AGI topics were waiting for: it closes the loop from
"captured interest" to "Soundwave actually hunts it."

Separation of concerns (so it is testable and not another dead-end):
  - get_hunt_targets()  : query hunt:true topics past their cooldown   (deterministic, testable)
  - build_dispatch()    : topic -> a research task spec (queries, focus) (deterministic, testable)
  - record_findings()   : write a findings .md + mark last_hunted_at      (deterministic, testable)
  - run_hunt(execute)   : --dry-run returns the dispatch only; --execute shells the dispatch to a
                          headless Soundwave (`claude -p`, smart model) to produce findings.

The smart-model layer is the EXECUTION (build_dispatch is deterministic). Model is configurable
(--model); the long-term target for the judgment layer is Fable. Promotion of a finding into
IdeaForge stays a HUMAN-IN-THE-LOOP gate (use scripts/promote_to_ideaforge.py) — this consumer
never auto-promotes.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

DEFAULT_IDEAFORGE_DB = os.environ.get(
    "METROPLEX_IDEAFORGE_DB",
    str(Path.home() / "projects" / "ideaforge" / "data" / "ideaforge.db"),
)
FINDINGS_DIR = Path.home() / "vault" / "soundwave-hunts"
DEFAULT_COOLDOWN_HOURS = 24


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def get_hunt_targets(db_path: str = DEFAULT_IDEAFORGE_DB,
                     cooldown_hours: int = DEFAULT_COOLDOWN_HOURS,
                     limit: Optional[int] = None) -> list[dict]:
    """hunt:true topics whose last_hunted_at is NULL or older than the cooldown."""
    cutoff = (_now() - timedelta(hours=cooldown_hours)).isoformat()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT * FROM interest_topics
               WHERE hunt = 1 AND (last_hunted_at IS NULL OR last_hunted_at < ?)
               ORDER BY weight DESC, id ASC""",
            (cutoff,),
        ).fetchall()
    finally:
        conn.close()
    out = [dict(r) for r in rows]
    return out[:limit] if limit else out


def build_dispatch(target: dict) -> dict:
    """Deterministic research task spec for one interest topic."""
    topic = target["topic"]
    base = re.sub(r"[:\-].*$", "", topic).strip()  # drop the ": subtitle"
    queries = [
        f"{base} latest developments 2026",
        f"{base} {target.get('theme','')}".strip(),
        f"new research on {base}",
    ]
    if target.get("source_subject"):
        queries.append(f"articles similar to: {target['source_subject']}")
    return {
        "topic_id": target["id"],
        "topic": topic,
        "theme": target.get("theme"),
        "seed_url": target.get("source_url"),
        "queries": [q for q in dict.fromkeys(queries) if q],  # dedupe, keep order
        "focus": (f"Find NEW material (articles, papers, tools, launches) advancing "
                  f"'{topic}'. Cross-reference 2+ sources. Surface anything buildable as a "
                  f"candidate for IdeaForge promotion (HIL). Cite sources."),
    }


def record_findings(target: dict, dispatch: dict, findings_md: str,
                    db_path: str = DEFAULT_IDEAFORGE_DB,
                    findings_dir: Path = FINDINGS_DIR) -> Path:
    """Write a findings .md and mark the topic hunted (last_hunted_at + action_history)."""
    findings_dir.mkdir(parents=True, exist_ok=True)
    now = _now()
    path = findings_dir / f"{now:%Y-%m-%d}-{_slug(target['topic'])}.md"
    header = (f"# Soundwave hunt: {target['topic']}\n\n"
              f"- Hunted: {now.isoformat()}\n- Theme: {target.get('theme')}\n"
              f"- Seed: {target.get('source_url')}\n- Queries: {', '.join(dispatch['queries'])}\n\n---\n\n")
    path.write_text(header + findings_md, encoding="utf-8")

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT action_history FROM interest_topics WHERE id=?",
                           (target["id"],)).fetchone()
        hist = json.loads(row[0]) if row and row[0] else []
        hist.append({"action": "hunt", "ts": now.isoformat(), "findings": str(path)})
        conn.execute("UPDATE interest_topics SET last_hunted_at=?, updated_at=?, action_history=? WHERE id=?",
                     (now.isoformat(), now.isoformat(), json.dumps(hist), target["id"]))
        conn.commit()
    finally:
        conn.close()
    return path


def run_hunt(target: dict, execute: bool = False, model: str = "sonnet",
             db_path: str = DEFAULT_IDEAFORGE_DB) -> dict:
    """--dry-run: return dispatch only. --execute: shell to headless Soundwave, record findings."""
    dispatch = build_dispatch(target)
    if not execute:
        return {"dispatch": dispatch, "executed": False}
    prompt = (f"You are Soundwave, ingestion meta-agent. Research this interest topic and report "
              f"findings.\n\nTopic: {dispatch['topic']}\nFocus: {dispatch['focus']}\n"
              f"Suggested queries: {dispatch['queries']}\nSeed URL: {dispatch['seed_url']}\n\n"
              f"Use web search. Output: Summary, Details (with sources), Buildable candidates (if any).")
    proc = subprocess.run(["claude", "-p", prompt, "--model", model],
                          capture_output=True, text=True, timeout=600)
    findings_md = proc.stdout.strip() or f"[hunt produced no output; rc={proc.returncode}]"
    path = record_findings(target, dispatch, findings_md, db_path=db_path)
    return {"dispatch": dispatch, "executed": True, "findings_path": str(path), "rc": proc.returncode}


def main() -> None:
    ap = argparse.ArgumentParser(description="Soundwave hunt consumer (interest_topics WHERE hunt=1)")
    ap.add_argument("--db", default=DEFAULT_IDEAFORGE_DB)
    ap.add_argument("--cooldown-hours", type=int, default=DEFAULT_COOLDOWN_HOURS)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--model", default="sonnet")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--list", action="store_true", help="list hunt targets due (no dispatch)")
    g.add_argument("--dry-run", action="store_true", help="build dispatches, do not execute (default)")
    g.add_argument("--execute", action="store_true", help="run hunts via headless Soundwave")
    args = ap.parse_args()

    targets = get_hunt_targets(args.db, args.cooldown_hours, args.limit)
    if args.list:
        for t in targets:
            print(f"  id={t['id']} w={t['weight']} hunt={t['hunt']} last={t['last_hunted_at']} | {t['topic']}")
        print(f"[{len(targets)} target(s) due]")
        return
    for t in targets:
        r = run_hunt(t, execute=args.execute, model=args.model, db_path=args.db)
        if r["executed"]:
            print(f"[hunted] id={t['id']} -> {r['findings_path']} (rc={r['rc']})")
        else:
            print(f"[dispatch] id={t['id']} '{t['topic']}': queries={r['dispatch']['queries']}")


if __name__ == "__main__":
    main()
