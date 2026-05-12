# IdeaForge Data Contract

Stable interface for all systems that read from or write to `data/ideaforge.db`. This document defines schemas, valid values, access patterns, and integration contracts.

## Database: `data/ideaforge.db`

SQLite 3 database. External consumers **must** open in read-only mode:

```python
import sqlite3
conn = sqlite3.connect("file:/path/to/ideaforge.db?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
```

## Tables

### `signals`

Harvested market signals from Hacker News (Algolia API) and research agents.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal row ID |
| `signal_id` | TEXT | UNIQUE NOT NULL | Dedup key: `sig_hn_{objectID}` or `sig_{subreddit}_{post_id}` |
| `subreddit` | TEXT | NOT NULL | Source community (e.g. `hackernews`) |
| `post_id` | TEXT | NOT NULL | Platform-specific post ID |
| `title` | TEXT | NOT NULL | Post title |
| `selftext` | TEXT | DEFAULT '' | Post body (max 500 chars, HTML stripped) |
| `author` | TEXT | DEFAULT '' | Post author |
| `url` | TEXT | DEFAULT '' | Link to post/discussion |
| `score` | INTEGER | DEFAULT 0 | Platform engagement metric (HN points) |
| `num_comments` | INTEGER | DEFAULT 0 | Comment count |
| `created_utc` | REAL | DEFAULT 0 | UNIX timestamp of post creation |
| `signal_type` | TEXT | NOT NULL | `pain_point`, `wish`, `solution_request`, `complaint` |
| `matched_keywords` | TEXT | DEFAULT '[]' | JSON array of matched keywords |
| `harvested_at` | TIMESTAMP | NOT NULL | ISO-8601 harvest timestamp |
| `processed` | INTEGER | DEFAULT 0 | 0=unprocessed, 1=synthesized |
| `batch_id` | TEXT | nullable | UUID linking signals in same synthesis batch |

**Indexes:** `idx_signals_processed` on `(processed)`, `idx_signals_subreddit` on `(subreddit)`

**Signal types:**
- `pain_point` — frustrated, broken, nightmare, waste of time
- `wish` — "wish there was", "would love", "need a tool"
- `solution_request` — how-to, recommendations, alternative-to
- `complaint` — switched from, cancelled, too expensive, buggy

### `ideas`

Synthesized product ideas from the full pipeline (harvest → synthesize → score → classify).

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal row ID |
| `title` | TEXT | NOT NULL | Idea title |
| `description` | TEXT | NOT NULL | Synthesized description |
| `problem_statement` | TEXT | DEFAULT '' | Problem being solved |
| `target_audience` | TEXT | DEFAULT '' | Target user segment |
| `source_signals` | TEXT | DEFAULT '[]' | JSON array of source signal IDs |
| `source_subreddits` | TEXT | DEFAULT '[]' | JSON array of source communities |
| `signal_count` | INTEGER | DEFAULT 0 | Number of contributing signals |
| `opportunity_score` | REAL | nullable | 0–10 |
| `problem_score` | REAL | nullable | 0–10 |
| `feasibility_score` | REAL | nullable | 0–10 (solo dev MVP in 2–4 weeks?) |
| `why_now_score` | REAL | nullable | 0–10 (timing + trend alignment) |
| `competition_score` | REAL | nullable | 0–10 (lower = more competitive) |
| `weighted_score` | REAL | nullable | Weighted average, 0–10, rounded to 2 decimals |
| `score_rationale` | TEXT | nullable | JSON dict of per-dimension rationale |
| `artifact_type` | TEXT | nullable | `tool`, `agent`, `product`, `dismiss` |
| `route_rationale` | TEXT | nullable | Classification explanation |
| `route_confidence` | REAL | nullable | 0.0–1.0 |
| `struggling_user` | TEXT | nullable | JTBD persona description |
| `classified_at` | TIMESTAMP | nullable | ISO-8601 classification timestamp |
| `status` | TEXT | DEFAULT 'unscored' | Lifecycle state (see below) |
| `synthesized_at` | TIMESTAMP | nullable | ISO-8601 creation timestamp |
| `scored_at` | TIMESTAMP | nullable | ISO-8601 scoring timestamp |
| `exported_at` | TIMESTAMP | nullable | ISO-8601 export timestamp |
| `ultra_magnus_id` | TEXT | nullable | UM caught_ideas row ID (UUID string) |
| `claimed_by` | TEXT | nullable | System name claiming the idea (e.g. `metroplex`) |
| `claimed_at` | TEXT | nullable | ISO-8601 claim timestamp |
| `relatability_score` | REAL | nullable | 0–10, life-domain rubric only |
| `plausibility_score` | REAL | nullable | 0–10, life-domain rubric only |
| `weight_score` | REAL | nullable | 0–10, life-domain rubric only (concrete cost) |
| `audience_score` | REAL | nullable | 0–10, life-domain rubric only |
| `novelty_score` | REAL | nullable | 0–10, life-domain rubric only |
| `scoring_rubric` | TEXT | DEFAULT `'tech'` | Rubric router: `'tech'` or `'life_domain'`. Per-row, immutable. |

**Indexes:** `idx_ideas_status` on `(status)`, `idx_ideas_weighted_score` on `(weighted_score)`, `idx_ideas_scoring_rubric` on `(scoring_rubric)`

## Status Lifecycle

```
unscored  →  scored  →  classified  →  exported
                              ↓
                          dismissed
```

- `unscored` → `scored` — after 5-dimension scoring
- `scored` → `classified` — after artifact type assignment
- `classified` → `exported` — after export to Ultra-Magnus
- `classified` → `dismissed` — if artifact_type = `dismiss`
- Reclassification possible with `--force` flag

## Score Dimensions & Weights

Two rubrics share `weighted_score` (0–10 scale, rounded 2 decimals). The
active rubric for a row is named in `scoring_rubric` and is immutable per
row. Rubrics are mutually exclusive — `tech` rows leave life-domain columns
NULL, and vice-versa.

### Tech Rubric (`scoring_rubric = 'tech'`, default)

Six dimensions scored 0–10. Columns: `opportunity_score`, `problem_score`,
`feasibility_score`, `why_now_score`, `competition_score`, `factory_fit_score`.

| Dimension | Weight | Interpretation |
|-----------|--------|----------------|
| opportunity | 20% | Market size and revenue potential |
| problem | 22% | Pain severity, frequency, emotional intensity |
| feasibility | 18% | Solo dev MVP feasibility (2–4 weeks) |
| why_now | 13% | Timing and trend alignment |
| competition | 12% | Competitive landscape favorability |
| factory_fit | 15% | Match to autonomous build pipeline |

Weights are dynamic (see L5 B3 weight_tuner) but always sum to 1.0, so
`weighted_score` stays 0–10.

### Life-Domain Rubric (`scoring_rubric = 'life_domain'`, 2026-05-08)

Five factors scored 0–10. Columns: `relatability_score`,
`plausibility_score`, `weight_score`, `audience_score`, `novelty_score`.

| Factor | Weight | Interpretation |
|--------|--------|----------------|
| relatability | 25% | Recognizable daily reality, specific persona, concrete details |
| plausibility | 25% | Can coordination/scheduling/decision AI capture ~60–70% of work |
| weight | 20% | Concrete cost (hours/week, $/year, cognitive load) |
| audience | 15% | Population × income/access × distribution feasibility |
| novelty | 15% | What exists today, why AI-feasible NOW |

```
weighted_score = round(rel*0.25 + plaus*0.25 + weight*0.20 + aud*0.15 + nov*0.15, 2)
```

Both rubrics produce a 0–10 `weighted_score`, so Metroplex's
`ideaforge_reader` (which orders by `weighted_score DESC`) does not need
rubric-aware logic.

## Classification Thresholds

**Tech rubric** (legacy JTBD routing):

| Artifact Type | Min Weighted Score |
|---------------|-------------------|
| `product` | 6.0 |
| `agent` | 5.0 |
| `tool` | 4.5 |
| `dismiss` | < 4.5 |

Score below `DISMISS_THRESHOLD` (4.5) forces dismiss regardless of Claude's classification.

**Life-domain rubric** (threshold-only, no JTBD call):

| Artifact Type | Condition |
|---------------|-----------|
| `product` | `weighted_score >= LIFE_DOMAIN_INCLUSION_THRESHOLD` (6.0) |
| `dismiss` | `weighted_score < 6.0` |

Life-domain rows skip the tool/agent/product decision tree — they default to
`product` if they pass the threshold, else `dismiss`.

## Reader Contracts

### Metroplex (`readers/ideaforge_reader.py`)

**Reads:** `status='classified'` ideas with `weighted_score IS NOT NULL`, sorted by `weighted_score DESC`.

**Writes:**
- `claim_idea(idea_id, claimed_by='metroplex')` — sets `claimed_by` + `claimed_at`. Idempotent. Does NOT change status.
- `update_idea_status(idea_id, status)` — marks ideas `'exported'` when moved downstream.

### Sky-Lynx (`src/sky_lynx/ideaforge_reader.py`)

**Reads only** (opens with `?mode=ro`):
- Signal type breakdown (counts by `signal_type`)
- Artifact type breakdown (counts by `artifact_type`)
- Dismiss rate: `COUNT(status='dismissed') / total_ideas`
- Score averages (weighted + per-dimension) for scored ideas
- Top 5 classified ideas by `weighted_score`
- Signal engagement stats (avg score, avg comments)

### Ultra-Magnus Exporter (`src/ideaforge/exporter.py`)

**Reads:** `status='classified'` ideas. Rejects `unscored`, `scored`, `dismissed`.

**Writes:** Sets `status='exported'`, `ultra_magnus_id=<UM row ID>`, `exported_at=now()`.

## Writer Contracts

### IdeaForge Core (internal)

- **Harvester** (`harvester.py`): Inserts signals with `processed=0`. Uses `INSERT OR IGNORE` on unique `signal_id`. *(Orphan post-CLEANUP-A Scope 4 2026-05-12 — signals are no longer consumed.)*
- **Synthesizer** *(retired 2026-05-12 — CLEANUP-A Scope 4)*: previously marked signals `processed=1` and inserted ideas with `status='unscored'`. Replaced by research-agents/idea-surfacer writing ideas directly.
- **Scorer** (`scorer.py`): Updates idea scores, sets `status='scored'`.
- **Classifier** (`classifier.py`): Sets `artifact_type`, `route_confidence`, `route_rationale`, `struggling_user`, `classified_at`, `status='classified'` or `'dismissed'`.

### Research Agents (`research_agents/agents/ideaforge_writer.py`)

**Writes:** Ideas with `status='unscored'` via raw SQL INSERT (no import dependency).

**Frequency:** Weekly Saturday 11 PM UTC.

**Fields set:** `title`, `description`, `source_signals` (JSON array), `source_subreddits` (includes `research-agents:idea-surfacer` provenance tag), `signal_count`, `status='unscored'`, `synthesized_at=now()`.

**Idempotent:** Creates table if missing (bootstrap schema).

## Engagement Filters

Signals must meet minimum thresholds:
- HN score >= 3 OR comments >= 2

## Migrations

All migrations in `db.py`, called by `init_db()`, idempotent (catch `OperationalError` on duplicate columns):

1. `migrate_add_classification()` — adds artifact_type, route_rationale, route_confidence, struggling_user, classified_at
2. `migrate_add_claim_columns()` — adds claimed_by, claimed_at
3. `migrate_fix_ultra_magnus_id_type()` — documents TEXT type for ultra_magnus_id (no-op, SQLite dynamic typing)
4. `migrate_add_life_domain_scoring()` — adds relatability/plausibility/weight/audience/novelty score columns and the `scoring_rubric` router (default `'tech'`), plus `idx_ideas_scoring_rubric`

## Stability Guarantees

- Column names and types are stable. New columns may be added; existing columns will not be renamed or removed.
- Status values are stable. New statuses may be added.
- Score scale is 0–10 for both rubrics (`tech` and `life_domain`). Metroplex scales to 0–100 internally — that scaling is NOT reflected here.
- **Per-rubric score columns are append-only.** New rubrics may be added; existing rubric columns will not be reused for different semantics. `relatability_score` will always mean life-domain relatability; `opportunity_score` will always mean tech opportunity.
- `scoring_rubric` is per-row and immutable once set.
- Always use `?mode=ro` for read-only consumers.
- External writers must use `INSERT OR IGNORE` to respect signal_id uniqueness.
