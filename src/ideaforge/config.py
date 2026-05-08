"""IdeaForge configuration: search queries, keywords, weights, constants."""

from __future__ import annotations

import os
from pathlib import Path

# --- Paths ---
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DB_PATH = DATA_DIR / "ideaforge.db"

def get_db_path() -> Path:
    """Return database path from env or default."""
    env_path = os.environ.get("IDEAFORGE_DB_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return DEFAULT_DB_PATH


def get_ultra_magnus_db_path() -> Path | None:
    """Return ultra-magnus DB path if configured."""
    env_path = os.environ.get("ULTRA_MAGNUS_DB_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return None


# --- Hacker News ---
# Each query is searched via HN Algolia API (search_by_date).
# These target the same signal types as the old Reddit keywords but
# are tuned for HN's search syntax (short phrases work best).
HN_SEARCH_QUERIES: list[str] = [
    "frustrated with",
    "wish there was",
    "looking for a tool",
    "alternative to",
    "what do you use for",
    "switched from",
    "too expensive",
    "anyone built",
    "need a better",
    "how do you automate",
]

HN_TAGS = "story"  # Restrict to stories (not comments) by default
HN_HITS_PER_QUERY = 30  # Results per search query
HN_REQUEST_DELAY = 1.0  # Seconds between API calls (be polite)
SELFTEXT_MAX_LENGTH = 500  # Truncate post body

# --- Signal Classification ---
SIGNAL_KEYWORDS: dict[str, list[str]] = {
    "pain_point": [
        "frustrated", "frustrating", "annoying", "hate", "struggle",
        "painful", "nightmare", "waste of time", "broken", "terrible",
        "sucks", "worst", "impossible", "fed up", "sick of",
    ],
    "wish": [
        "wish there was", "wish i could", "would love", "dream tool",
        "if only", "would pay for", "need a tool", "looking for a",
        "anyone know of", "is there a", "want something that",
    ],
    "solution_request": [
        "how do you", "what do you use", "recommendations",
        "best tool for", "alternative to", "looking for",
        "any suggestions", "what software", "how to automate",
        "workflow for", "stack for", "tool for",
    ],
    "complaint": [
        "switched from", "left", "cancelled", "too expensive",
        "overpriced", "poor support", "no response", "buggy",
        "unreliable", "keeps breaking", "downtime", "outage",
    ],
}

MIN_ENGAGEMENT_SCORE = 3  # Minimum points to keep a signal
MIN_ENGAGEMENT_COMMENTS = 2  # Minimum comments to keep a signal

# --- Synthesis ---
SYNTHESIS_BATCH_SIZE = 20  # Max signals per synthesis call

# LLM Models (via DeepInfra OpenAI-compatible API)
# Standardized on Nemotron-3 Super 120B — affordable MoE, good at structured JSON
SCORING_MODEL = "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
SYNTHESIS_MODEL = "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
CLAUDE_MODEL = SCORING_MODEL  # Default for backward compat
CLAUDE_MAX_TOKENS = 4096

# --- Scoring ---
SCORE_WEIGHTS: dict[str, float] = {
    "opportunity": 0.20,
    "problem": 0.22,
    "feasibility": 0.18,
    "why_now": 0.13,
    "competition": 0.12,
    "factory_fit": 0.15,
}

# --- Classification ---
ROUTE_THRESHOLDS: dict[str, float] = {
    "product": 6.0,   # Products require most effort
    "agent": 5.0,     # Agents are reusable, moderate bar
    "tool": 4.5,      # Tools cheapest to build, lower bar
}
DISMISS_THRESHOLD = 4.5  # Below this, not worth building in any form

# --- Source Hit-Rate Tracking ---
SOURCE_HIT_RATE_FLOOR = 0.15  # Ratchet: can tighten, never loosen
SOURCE_RECOVERY_THRESHOLD = 0.25  # Source must exceed this to recover from deprioritization
SOURCE_MIN_SAMPLES = 30  # Minimum classified ideas before deprioritization kicks in
SOURCE_EVAL_WINDOW_DAYS = 30  # Rolling window for hit-rate computation
SOURCE_MAX_DEPRIORITIZED_FRACTION = 0.50  # Max 50% of sources can be deprioritized at once

# --- Life-Domain Scoring (2026-05-08) ---
# Five factors, 0-10 each, weights sum to 1.0 → weighted_score stays 0-10.
# Pivot from dev-tool ideas to human-life-domain ideas. Threshold 6.0 (=60/100).
LIFE_DOMAIN_WEIGHTS: dict[str, float] = {
    "relatability": 0.25,
    "plausibility": 0.25,
    "weight": 0.20,
    "audience": 0.15,
    "novelty": 0.15,
}
LIFE_DOMAIN_INCLUSION_THRESHOLD = 6.0  # 60+ on a 0-100 scale, expressed as 0-10

CLASSIFY_KEYWORDS: dict[str, list[str]] = {
    "tool": [
        "automate", "convert", "sync", "extract", "validate", "transform",
        "deploy", "pipeline", "workflow", "format", "api", "cli",
        "script", "batch", "parse", "generate", "migrate",
    ],
    "agent": [
        "decide", "analyze", "advise", "evaluate", "prioritize", "recommend",
        "strategy", "tradeoff", "context", "judgment", "review", "assess",
        "coach", "guide", "consult", "triage", "negotiate",
    ],
    "product": [
        "learn", "understand", "set up", "implement", "get started",
        "guide", "template", "framework", "blueprint", "course",
        "dashboard", "marketplace", "platform", "saas", "app",
    ],
}
