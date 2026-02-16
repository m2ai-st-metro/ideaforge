"""Reddit signal harvester using public .json API."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import httpx

from ideaforge.config import (
    MIN_ENGAGEMENT_COMMENTS,
    MIN_ENGAGEMENT_SCORE,
    REDDIT_FETCH_LIMIT,
    REDDIT_REQUEST_DELAY,
    SELFTEXT_MAX_LENGTH,
    SIGNAL_KEYWORDS,
    SUBREDDITS,
    USER_AGENT,
)
from ideaforge.models import Signal, SignalType

logger = logging.getLogger(__name__)


def classify_signal(title: str, selftext: str) -> tuple[SignalType | None, list[str]]:
    """Classify a post by matching keywords against title + body.

    Returns (signal_type, matched_keywords) or (None, []) if no match.
    """
    text = f"{title} {selftext}".lower()
    best_type: SignalType | None = None
    best_matches: list[str] = []

    for signal_type_str, keywords in SIGNAL_KEYWORDS.items():
        matches = [kw for kw in keywords if kw in text]
        if len(matches) > len(best_matches):
            best_type = SignalType(signal_type_str)
            best_matches = matches

    return best_type, best_matches


def passes_engagement_filter(score: int, num_comments: int) -> bool:
    """Check if a post meets minimum engagement thresholds."""
    return score >= MIN_ENGAGEMENT_SCORE or num_comments >= MIN_ENGAGEMENT_COMMENTS


def fetch_subreddit_posts(
    subreddit: str,
    client: httpx.Client | None = None,
    limit: int = REDDIT_FETCH_LIMIT,
) -> list[dict]:
    """Fetch recent posts from a subreddit using the .json API.

    Returns list of raw post data dicts. Handles HTTP errors gracefully.
    """
    url = f"https://www.reddit.com/r/{subreddit}/new.json"
    params = {"limit": limit, "raw_json": 1}
    headers = {"User-Agent": USER_AGENT}

    should_close = client is None
    if client is None:
        client = httpx.Client(headers=headers, timeout=30.0)

    try:
        response = client.get(url, params=params, headers=headers)
        response.raise_for_status()
        data = response.json()
        children = data.get("data", {}).get("children", [])
        return [child["data"] for child in children if child.get("kind") == "t3"]
    except httpx.HTTPStatusError as e:
        logger.warning("HTTP %s fetching r/%s: %s", e.response.status_code, subreddit, e)
        return []
    except (httpx.RequestError, KeyError, ValueError) as e:
        logger.warning("Error fetching r/%s: %s", subreddit, e)
        return []
    finally:
        if should_close:
            client.close()


def process_posts(subreddit: str, posts: list[dict]) -> list[Signal]:
    """Filter and classify posts into signals."""
    signals: list[Signal] = []
    now = datetime.now(timezone.utc)

    for post in posts:
        title = post.get("title", "")
        selftext = post.get("selftext", "")[:SELFTEXT_MAX_LENGTH]
        score = post.get("score", 0)
        num_comments = post.get("num_comments", 0)
        post_id = post.get("id", "")

        if not passes_engagement_filter(score, num_comments):
            continue

        signal_type, matched_keywords = classify_signal(title, selftext)
        if signal_type is None:
            continue

        signals.append(
            Signal(
                signal_id=f"sig_{subreddit}_{post_id}",
                subreddit=subreddit,
                post_id=post_id,
                title=title,
                selftext=selftext,
                author=post.get("author", "[deleted]"),
                url=f"https://reddit.com{post.get('permalink', '')}",
                score=score,
                num_comments=num_comments,
                created_utc=post.get("created_utc", 0.0),
                signal_type=signal_type,
                matched_keywords=matched_keywords,
                harvested_at=now,
            )
        )

    return signals


def harvest(
    subreddits: list[str] | None = None,
    client: httpx.Client | None = None,
) -> list[Signal]:
    """Harvest signals from configured subreddits.

    Args:
        subreddits: Override default subreddit list.
        client: Optional httpx.Client for testing.

    Returns:
        List of classified signals ready for DB insertion.
    """
    target_subs = subreddits or SUBREDDITS
    all_signals: list[Signal] = []

    should_close = client is None
    if client is None:
        client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30.0)

    try:
        for i, sub in enumerate(target_subs):
            logger.info("Harvesting r/%s (%d/%d)", sub, i + 1, len(target_subs))
            posts = fetch_subreddit_posts(sub, client=client)
            signals = process_posts(sub, posts)
            all_signals.extend(signals)
            logger.info("  Found %d signals from %d posts", len(signals), len(posts))

            if i < len(target_subs) - 1:
                time.sleep(REDDIT_REQUEST_DELAY)
    finally:
        if should_close:
            client.close()

    return all_signals
