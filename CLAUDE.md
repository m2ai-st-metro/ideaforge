# IdeaForge - Project CLAUDE.md

## What This Is
Unified idea intake for the ST Metro pipeline. Ingests ideas from two sources: HN Algolia signals (harvested internally) and research-agents idea-surfacer (writes directly to ideaforge.db). Uses Claude to score ideas on 5 dimensions, classifies them using JTBD framework, then feeds Metroplex for triage and build dispatch.

## Architecture
- **CLI tool** built with Typer, Rich for output
- **SQLite** database in `data/ideaforge.db`
- **HN Algolia API** for signal harvesting (free, no auth)
- **research-agents/idea-surfacer** writes synthesized ideas directly into `ideaforge.db` via `ideaforge_writer.py` (raw SQL INSERT, status='unscored')
- **DeepInfra Nemotron-3** is the current scoring/classification model via `claude_client.py` (see env section below — the SDK name is Anthropic but traffic is DeepInfra-routed)
- **Pydantic v2** models for validation
- **Metroplex** reads `status='classified'` ideas for triage (no export step needed)
- **idea-reality-mcp DISABLED 2026-04-15** — orphaned ultra-magnus-era service. 4 of 8 sub-score fetchers were 100% dead and the GitHub-search aggregator floored empty results to 0, clustering 78% of ideas in the <30 reality_signal bucket. Call site neutered in `scorer.py:266` (reality_data = None). Module + DB column kept for historical blobs; do not re-enable without rebuilding the upstream service.

## Module Map
| Module | Role |
|--------|------|
| `harvester.py` | HN Algolia ingestion -> `signals` table |
| `synthesizer.py` | Signals -> candidate ideas (LLM) |
| `reality_check.py` | Pre-score enrichment from idea-reality-mcp |
| `scorer.py` | 5-dimension 0-10 scoring (LLM) + buildability filter |
| `classifier.py` | JTBD classification -> tool/agent/product/dismiss |
| `source_tracker.py` | Per-source hit-rate + auto-deprioritization (L5 Phase A) |
| `weight_tuner.py` | Outcome-informed scoring weight tuning (L5 Phase B3) |
| `exporter.py` | Legacy export path (Metroplex reads DB directly now) |
| `db.py` | Schema, migrations, raw sqlite3 access |
| `prompts.py` | LLM system + user prompts for scoring/classification — edit here to retune calibration |
| `models.py` | Pydantic models for ideas, signals, scores |

See `DATA_CONTRACT.md` for authoritative `ideas` / `signals` schema and `BLUEPRINT.md` for phase history.

## Feedback Loop (L5 Phases A + B3)
- **Phase A (source_tracker)**: per-source hit-rate tracked; sources below `SOURCE_HIT_RATE_FLOOR` auto-deprioritized. Ratchet only tightens. Guardrails: `SOURCE_MIN_SAMPLES`, `SOURCE_RECOVERY_THRESHOLD`, `SOURCE_MAX_DEPRIORITIZED_FRACTION`.
- **Phase B3 (weight_tuner)**: once `MIN_SAMPLE_SIZE=30` ideas have `build_outcome`, scoring weights adjust toward configurations that maximize correlation with build success. `MIN_IMPROVEMENT=0.02` gate on weight updates.

## Signal Sources
- **HN Algolia** (internal harvest, daily): tech discussions, Ask HN threads, product launches
- **research-agents/idea-surfacer** (external writer, daily 11 PM UTC): synthesizes recent research signals into 0-3 project ideas, writes directly to ideaforge.db with status='unscored'

## Pipeline
```
HN Algolia ──────────────> harvest -> synthesize -> score -> classify
                                                               |
research-agents/idea-surfacer -> ideaforge.db (status=unscored) -> score -> classify
                                                               |
                                                        Metroplex triage (reads status='classified')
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
```

```bash
python scripts/rescore_all.py        # Re-run scorer across existing ideas (weight-tuner sweeps)
```

## Environment
All secrets via `~/.env.shared`. Required: `ANTHROPIC_API_KEY` (actually DeepInfra-routed via `claude_client.py`). Do NOT create a local `.env`.

## Testing
```bash
pytest tests/ -v                                # Full suite (classifier / scorer / synthesizer / harvester / db / reality_check / source_tracker / weight_tuner / source_hitrate / phase6)
pytest tests/test_classifier.py -v              # Classification tests only
pytest tests/test_weight_tuner.py -v
pytest tests/test_source_tracker.py -v
```

## Quality Gates (run before commit)
```bash
ruff check src/
mypy src/          # strict mode enabled in pyproject.toml
pytest tests/ -v
```

## Code Patterns
- httpx sync client (not async) for simplicity
- `INSERT OR IGNORE` for signal dedup
- Config as Python module (config.py), no YAML
- Claude responses parsed as JSON with Pydantic validation
- All external calls (HN, Claude) are isolated for easy mocking
- Score threshold guardrails applied AFTER Claude classification
- `_row_to_idea()` pattern for SQLite -> Pydantic conversion
- **Nemotron-3 CoT leakage (~43%)**: scorer/classifier must wrap LLM calls in retry + JSON validation; reasoning text leaks into JSON output. See `claude_client.py` retry loop (commit 532ad9d).
- `signal_source` must be written on every idea INSERT (not post-hoc) — backfill was applied for legacy ideas in commit 7c38e7b.
- Buildability filter runs AFTER scoring, BEFORE classification (commit 8b8e65c).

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

## Testing Note

Tests rely on `pythonpath = ["src"]` in `pyproject.toml` — do not run `pytest` from inside `src/` directly (imports break; fixes the recurrence of the bug corrected in commit 89081bd).

## Common Failures

- **Nemotron-3 CoT leak**: LLM reasoning text bleeds into JSON output (~43% of calls). Check `runs.log` for `rejecting` to see retries. Fix path: `claude_client.py` retry loop.
- **All-zero output**: scorer returns all 0.0 scores when the model times out or returns malformed JSON. Verify via `sqlite3 data/ideaforge.db "SELECT id, title, weighted_score FROM ideas WHERE weighted_score = 0 OR weighted_score IS NULL ORDER BY created_at DESC LIMIT 10;"`.
- **Template echo**: LLM copies scoring prompt fragments back into the response. Parrot markers in `claude_client.py` catch this; logs show `Template parroting: LLM copied N instruction fragments`.
- **Source deprioritization ratchet**: once a source drops below `SOURCE_HIT_RATE_FLOOR`, it stays deprioritized (ratchet only tightens). Check `source_tracker.py` state and `SOURCE_RECOVERY_THRESHOLD` before assuming a source is dead.

## Sky-Lynx Integration
Sky-Lynx reads this project's SQLite DB directly via `ideaforge_reader.py` (no Python import).
It pulls signal type breakdown, idea classifications, score averages, and top ideas for weekly analysis.
