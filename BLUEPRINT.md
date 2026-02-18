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

## Phase 5: Idea Classification & Routing
- [x] models.py - ArtifactType enum, RouteResult model, classification fields on Idea, CLASSIFIED status
- [x] config.py - ROUTE_THRESHOLDS, DISMISS_THRESHOLD, CLASSIFY_KEYWORDS
- [x] db.py - Schema migration, classification CRUD, updated _row_to_idea and pipeline_status
- [x] prompts.py - CLASSIFY_SYSTEM, CLASSIFY_USER templates, format_classify_prompt
- [x] classifier.py - NEW: Claude-powered classification with threshold guardrails
- [x] cli.py - classify command, run pipeline updated to 4 steps, status shows classification breakdown
- [x] exporter.py - Uses artifact_type instead of hardcoded "standalone", requires CLASSIFIED status
- [x] Tests: test_classifier.py (24 tests), updated test_models.py, test_exporter.py
- [x] Verify: `pytest tests/ -v` (109 tests all passing)

---

## Phase 6: Housekeeping & Pipeline Polish
_Priority: immediate. Fix accumulated tech debt and operational gaps._

- [x] Fix README.md — updated from Reddit to HN, added classify/export --all commands, artifact types
- [x] Update project CLAUDE.md — reflects HN source, classify step, thresholds, current pipeline
- [x] Score remaining 6 unscored ideas (`ideaforge score`)
- [x] Re-classify ideas #2 and #3 to backfill `struggling_user` (was None before persistence fix)
- [x] Add `--force` flag to `classify` command for re-classifying already-classified ideas
- [x] Add `export --all` command to batch-export all classified (non-dismissed) ideas
- [x] Pipeline run logging — write run metadata (timestamp, step counts, duration) to `data/runs.log`
- [x] Tests: test_force_reclassifies, test_force_batch, test_log_run (113 tests all passing)
- [x] Verify: README accurate, all 15 ideas scored/classified, 5 routable (3 product, 1 agent, 1 tool)

## Phase 7: Multi-Source Harvesting
_Priority: high. Diversify beyond HN to improve signal volume and reduce audience bias._

- [ ] Harvester protocol — define `BaseHarvester` with `harvest() -> list[Signal]` interface
- [ ] Refactor existing HN harvester to implement protocol
- [ ] Add `source` field to Signal model (currently `source_subreddits` — rename to `source_communities`)
- [ ] ProductHunt harvester — launched products, user comments, upvote signals
- [ ] GitHub Trending harvester — trending repos, issue discussions, README pain points
- [ ] Source registry in config.py — enable/disable sources, per-source settings
- [ ] Cross-source dedup — URL-based first, then title similarity (fuzzy matching)
- [ ] `ideaforge harvest --source hn|producthunt|github` for single-source runs
- [ ] Source attribution in `status` output (signals per source breakdown)
- [ ] Tests for each new harvester, protocol compliance, dedup logic
- [ ] Verify: `ideaforge harvest` pulls from multiple sources, dedup works

## Phase 8: Signal Quality & Noise Reduction
_Priority: high. 87% dismiss rate means signal quality is the bottleneck._

- [ ] Analyze current data — which HN queries produce routable ideas vs. noise
- [ ] Query effectiveness scoring — track dismiss rate per search query
- [ ] Pre-synthesis signal scoring — lightweight relevance check before sending to Claude
- [ ] Minimum signal quality gate — filter out low-engagement, off-topic signals early
- [ ] Smarter synthesis clustering — group related signals across queries before synthesis
- [ ] Trend detection — same problem appearing in multiple signals = amplified score
- [ ] Config-driven query tuning — easy add/remove/weight queries based on effectiveness
- [ ] `ideaforge analytics` command — query effectiveness, source quality, dismiss rate trends
- [ ] Tests for signal quality filters, clustering improvements
- [ ] Verify: dismiss rate drops below 60%, higher-quality ideas produced

## Phase 9: Feedback Loop from Ultra-Magnus
_Priority: medium. Learn from downstream outcomes to improve upstream decisions._

- [ ] Query UM DB for outcome data on exported ideas (published/rejected/deferred/built)
- [ ] `ideaforge feedback` command — pull and display UM outcomes for exported ideas
- [ ] Outcome tracking in IdeaForge DB — store UM stage progression per exported idea
- [ ] Score calibration report — compare IdeaForge predicted scores vs. actual UM outcomes
- [ ] Classification accuracy tracking — were tools built as tools? agents as agents?
- [ ] Threshold auto-tuning recommendations — suggest threshold adjustments based on outcomes
- [ ] Feedback-informed synthesis — include "ideas that worked" as few-shot examples in prompts
- [ ] Tests for feedback pull, calibration logic
- [ ] Verify: `ideaforge feedback` shows outcome data, calibration report is meaningful

## Phase 10: Observability & Scheduling
_Priority: low. Operational maturity for reliable daily runs._

- [ ] Structured JSON logging (CloudWatch-compatible format)
- [ ] Pipeline metrics — run history, step durations, error rates, source breakdown
- [ ] `ideaforge health` command — writes status file for monitoring
- [x] Cron reliability — wrapper script with error capture, lock file to prevent overlapping runs
- [ ] Alert on pipeline failure (email or Slack webhook)
- [ ] Database backup strategy — periodic copy of ideaforge.db
- [ ] Tests for health check, logging format
- [x] HTML report generation script (scripts/generate_report.py)
- [x] Cron schedule (daily 6 AM UTC) with logrotate (weekly, 12 weeks)
- [x] rclone upload to Google Drive (report.html + dated archive)
- [ ] Verify: daily cron runs reliably, failures are detected
