"""IdeaForge configuration: subreddits, keywords, weights, constants."""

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


# --- Reddit ---
SUBREDDITS: list[str] = [
    "SaaS",
    "startups",
    "Entrepreneur",
    "smallbusiness",
    "indiehackers",
    "microsaas",
    "nocode",
    "automation",
    "freelance",
    "digital_marketing",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

REDDIT_FETCH_LIMIT = 50  # Posts per subreddit per run
REDDIT_REQUEST_DELAY = 2.0  # Seconds between subreddit requests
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

MIN_ENGAGEMENT_SCORE = 3  # Minimum Reddit score to keep a signal
MIN_ENGAGEMENT_COMMENTS = 2  # Minimum comments to keep a signal

# --- Synthesis ---
SYNTHESIS_BATCH_SIZE = 20  # Max signals per Claude synthesis call
CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
CLAUDE_MAX_TOKENS = 4096

# --- Scoring ---
SCORE_WEIGHTS: dict[str, float] = {
    "opportunity": 0.25,
    "problem": 0.25,
    "feasibility": 0.20,
    "why_now": 0.15,
    "competition": 0.15,
}
