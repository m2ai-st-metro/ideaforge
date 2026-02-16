# IdeaForge - Blueprint

## Phase 1: Walking Skeleton (Foundation + Harvest)
- [x] Project scaffolding (pyproject.toml, dirs, config files)
- [x] config.py - subreddits, keywords, weights, constants
- [x] models.py - Signal, PipelineStatus Pydantic models
- [x] db.py - Full schema, signal CRUD
- [x] harvester.py - Reddit .json scraping, classification, filtering
- [x] cli.py - init, harvest, status commands
- [x] Tests: test_db.py, test_models.py, test_harvester.py (39 tests)
- [x] Verify: `ideaforge init && ideaforge harvest && ideaforge status`

## Phase 2: Synthesis (Signals to Ideas)
- [x] claude_client.py - Thin Anthropic SDK wrapper
- [x] prompts.py - Synthesis prompt templates
- [x] synthesizer.py - Signal clustering, idea extraction
- [x] Idea model + idea CRUD in db.py
- [x] synthesize command in cli.py
- [x] Tests: test_synthesizer.py (8 tests)
- [x] Verify: `ideaforge synthesize` creates ideas

## Phase 3: Scoring + Full Pipeline
- [x] scorer.py - 5-dimension scoring via Claude
- [x] Scoring prompts in prompts.py
- [x] ScoreDimensions/ScoreResult models
- [x] Score CRUD in db.py
- [x] score + run commands in cli.py
- [x] Tests: test_scorer.py (13 tests)
- [x] Verify: `ideaforge run` end-to-end

## Phase 4: Export + Polish
- [x] exporter.py - Write to ultra-magnus caught_ideas.db
- [x] export command in cli.py
- [x] Tests: test_exporter.py (6 tests)
- [x] README finalized
- [x] BLUEPRINT checkboxes complete
- [x] Verify: full E2E + `pytest tests/ -v` (66 tests all passing)
