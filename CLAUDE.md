# IdeaForge - Project CLAUDE.md

## What This Is
Automated pipeline that harvests Hacker News signals, uses Claude to synthesize product ideas, scores them on 5 dimensions, classifies them into artifact types (tool/agent/product/dismiss) using JTBD framework, and exports routable ideas to ultra-magnus.

## Architecture
- **CLI tool** built with Typer, Rich for output
- **SQLite** database in `data/ideaforge.db`
- **HN Algolia API** for signal harvesting (free, no auth)
- **Anthropic SDK** for Claude synthesis, scoring, and classification
- **Pydantic v2** models for validation
- Exports to **ultra-magnus** `caught_ideas.db` with classification metadata

## Pipeline
```
harvest (HN Algolia) -> synthesize (Claude) -> score (Claude) -> classify (Claude + JTBD) -> export (UM)
```

## Key Commands
```bash
ideaforge init              # Create database
ideaforge harvest           # Harvest HN signals
ideaforge synthesize        # Claude: signals -> ideas
ideaforge score             # Claude: score ideas 0-10
ideaforge classify          # Claude + JTBD: route to tool/agent/product/dismiss
ideaforge classify --force  # Re-classify already-classified ideas
ideaforge run               # Full pipeline (4 steps)
ideaforge status            # Pipeline summary + classification breakdown
ideaforge export <id>       # Push single idea to ultra-magnus
ideaforge export --all      # Push all classified ideas to ultra-magnus
```

## Testing
```bash
pytest tests/ -v        # Run all tests (113+)
pytest tests/test_classifier.py -v  # Classification tests only
```

## Code Patterns
- httpx sync client (not async) for simplicity
- `INSERT OR IGNORE` for signal dedup
- Config as Python module (config.py), no YAML
- Claude responses parsed as JSON with Pydantic validation
- All external calls (HN, Claude) are isolated for easy mocking
- Score threshold guardrails applied AFTER Claude classification
- `_row_to_idea()` pattern for SQLite -> Pydantic conversion

## Database
Two tables: `signals` and `ideas` in `data/ideaforge.db`.
Schema managed in `db.py` with `init_db()` and `migrate_add_classification()`.

## Classification Thresholds
- **DISMISS_THRESHOLD**: 4.5 (below this, nothing gets built)
- **tool**: >= 4.5 (cheapest to build)
- **agent**: >= 5.0 (reusable, moderate bar)
- **product**: >= 6.0 (most effort required)

## Cron Automation
- **Schedule**: Daily at 6 AM UTC (`cron/ideaforge`)
- **Wrapper**: `run-pipeline.sh` — sources ~/.env.shared, runs full pipeline, generates report, uploads to Google Drive
- **Lock file**: `/tmp/ideaforge-pipeline.lock` prevents overlapping runs
- **Log rotation**: Weekly, 12 weeks kept (`cron/logrotate-ideaforge`)
- **Report**: `scripts/generate_report.py` generates `data/report.html` (dark theme, self-contained)
- **Dry run**: `./run-pipeline.sh --dry-run` skips API calls and upload
- **Install**: See cron/ directory for install commands

## Sky-Lynx Integration
Sky-Lynx reads this project's SQLite DB directly via `ideaforge_reader.py` (no Python import).
It pulls signal type breakdown, idea classifications, score averages, and top ideas for weekly analysis.
