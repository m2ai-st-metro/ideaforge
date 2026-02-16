# IdeaForge

Automated startup idea discovery from Reddit signals. Harvests community pain points, synthesizes product ideas with Claude, and scores them on 5 dimensions.

## Pipeline

```
ideaforge harvest     →  Reddit .json API  →  signals table
ideaforge synthesize  →  Claude            →  ideas table
ideaforge score       →  Claude            →  scored ideas
ideaforge export <id> →  ultra-magnus caught_ideas.db
```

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

# Full pipeline (harvest + synthesize + score)
ideaforge run

# Individual steps
ideaforge harvest                # Scrape Reddit signals
ideaforge harvest --subreddit SaaS  # Single subreddit
ideaforge harvest --dry-run      # Preview without saving
ideaforge synthesize             # Generate ideas from signals
ideaforge score                  # Score all unscored ideas
ideaforge score --id 3           # Score specific idea
ideaforge status                 # Pipeline summary
ideaforge export 1               # Push idea to ultra-magnus
```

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
- **httpx** for Reddit API (sync, browser User-Agent)
- **Anthropic SDK** for Claude synthesis/scoring
- **SQLite** for signal and idea storage
- Feeds into **ultra-magnus** for the idea-to-project pipeline
