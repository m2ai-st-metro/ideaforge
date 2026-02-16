# IdeaForge - Project CLAUDE.md

## What This Is
Automated pipeline that harvests Reddit community signals, uses Claude to synthesize product ideas, scores them on 5 dimensions, and exports top ideas to ultra-magnus.

## Architecture
- **CLI tool** built with Typer, Rich for output
- **SQLite** database in `data/ideaforge.db`
- **Reddit .json API** for signal harvesting (no auth needed)
- **Anthropic SDK** for Claude synthesis and scoring
- **Pydantic v2** models for validation

## Key Commands
```bash
ideaforge init          # Create database
ideaforge harvest       # Scrape Reddit signals
ideaforge synthesize    # Claude: signals -> ideas
ideaforge score         # Claude: score ideas 0-10
ideaforge run           # Full pipeline
ideaforge status        # Pipeline summary
ideaforge export <id>   # Push to ultra-magnus
```

## Testing
```bash
pytest tests/ -v        # Run all tests
pytest tests/test_harvester.py -v  # Single module
```

## Code Patterns
- httpx sync client (not async) for simplicity
- `INSERT OR IGNORE` for signal dedup
- Config as Python module (config.py), no YAML
- Claude responses parsed as JSON with Pydantic validation
- All external calls (Reddit, Claude) are isolated for easy mocking

## Database
Two tables: `signals` and `ideas` in `data/ideaforge.db`.
Schema managed in `db.py` with `init_db()`.
