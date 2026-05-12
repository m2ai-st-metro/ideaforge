# IdeaForge

Automated startup idea discovery. Ingests ideas (from research-agents/idea-surfacer), scores them on 5 dimensions, and classifies them into artifact types using the JTBD framework.

## Pipeline

```
research-agents/idea-surfacer -> ideas table (status='unscored')
ideaforge score               -> Claude           -> scored ideas
ideaforge classify            -> Claude + JTBD    -> tool / agent / product / dismiss
ideaforge export <id>         -> ultra-magnus caught_ideas.db
```

The HN-Algolia `synthesize` step was retired 2026-05-12 (CLEANUP-A
Scope 4); `ideaforge harvest` still ingests HN signals into the
`signals` table as an orphan side-channel, but they are no longer
turned into ideas.

## Setup

```bash
cd ~/projects/ideaforge
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# Edit .env with your ANTHROPIC_API_KEY
```

## Usage

```bash
# Initialize database
ideaforge init

# Full pipeline (harvest + score + classify)
ideaforge run

# Individual steps
ideaforge harvest                  # Harvest HN signals (orphan post-2026-05-12)
ideaforge harvest --query "wish there was"  # Single search query
ideaforge harvest --dry-run        # Preview without saving
ideaforge score                    # Score all unscored ideas
ideaforge score --id 3             # Score specific idea
ideaforge classify                 # Classify scored ideas
ideaforge classify --id 5          # Classify specific idea
ideaforge classify --force         # Re-classify already-classified ideas
ideaforge status                   # Pipeline summary + classification breakdown
ideaforge export 1                 # Export idea to ultra-magnus
ideaforge export --all             # Export all classified ideas
```

## Artifact Types (JTBD Classification)

| Type | Description | Score Threshold |
|------|-------------|-----------------|
| **tool** | Deterministic utility (MCP server, CLI) | >= 4.5 |
| **agent** | AI persona with judgment capabilities | >= 5.0 |
| **product** | Digital product (SaaS, template, course) | >= 6.0 |
| **dismiss** | Not worth building in any form | below 4.5 |

## Scoring Dimensions

| Dimension | Weight | What it measures |
|-----------|--------|-----------------|
| Opportunity | 25% | Market size and revenue potential |
| Problem | 25% | Pain severity and frequency |
| Feasibility | 20% | Can a solo dev build MVP in 2-4 weeks? |
| Why Now | 15% | Timing and trend alignment |
| Competition | 15% | Competitive landscape favorability |

## Cron (Daily)

```
0 6 * * * cd ~/projects/ideaforge && .venv/bin/ideaforge run >> /var/log/ideaforge/pipeline.log 2>&1
```

## Testing

```bash
pytest tests/ -v
```

## Architecture

- **Python 3.11+** with Typer CLI, Pydantic v2, Rich output
- **httpx** for HN Algolia API (sync)
- **Anthropic SDK** for Claude scoring and classification
- **SQLite** for signal and idea storage
- Feeds into **ultra-magnus** for the idea-to-project pipeline
