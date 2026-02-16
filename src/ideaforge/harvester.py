"""Hacker News signal harvester using the Algolia API."""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

import httpx

from ideaforge.config import (
    HN_HITS_PER_QUERY,
    HN_REQUEST_DELAY,
    HN_SEARCH_QUERIES,
    HN_TAGS,
    MIN_ENGAGEMENT_COMMENTS,
    MIN_ENGAGEMENT_SCORE,
    SELFTEXT_MAX_LENGTH,
    SIGNAL_KEYWORDS,
)
from ideaforge.models import Signal, SignalType

logger = logging.getLogger(__name__)

HN_ALGOLIA_URL = "https://hn.algolia.com/api/v1/search_by_date"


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


def _strip_html(text: str) -> str:
    """Remove HTML tags and decode common entities from HN text."""
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&#x27;", "'").replace("&quot;", '"')
    text = text.replace("&amp;", "&").replace("&#x2F;", "/")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def search_hn(
    query: str,
    client: httpx.Client | None = None,
    hits_per_page: int = HN_HITS_PER_QUERY,
    tags: str = HN_TAGS,
) -> list[dict]:
    """Search HN Algolia API for recent posts matching a query.

    Returns list of raw hit dicts. Handles errors gracefully.
    """
    params = {
        "query": query,
        "tags": tags,
        "hitsPerPage": hits_per_page,
    }

    should_close = client is None
    if client is None:
        client = httpx.Client(timeout=30.0)

    try:
        response = client.get(HN_ALGOLIA_URL, params=params)
        response.raise_for_status()
        data = response.json()
        return data.get("hits", [])
    except httpx.HTTPStatusError as e:
        logger.warning("HTTP %s searching HN for '%s': %s", e.response.status_code, query, e)
        return []
    except (httpx.RequestError, KeyError, ValueError) as e:
        logger.warning("Error searching HN for '%s': %s", query, e)
        return []
    finally:
        if should_close:
            client.close()


def process_hits(hits: list[dict]) -> list[Signal]:
    """Filter and classify HN hits into signals."""
    signals: list[Signal] = []
    now = datetime.now(timezone.utc)
    seen_ids: set[str] = set()

    for hit in hits:
        object_id = hit.get("objectID", "")
        if not object_id or object_id in seen_ids:
            continue
        seen_ids.add(object_id)

        title = hit.get("title") or ""
        story_text = _strip_html(hit.get("story_text") or "")[:SELFTEXT_MAX_LENGTH]
        points = hit.get("points") or 0
        num_comments = hit.get("num_comments") or 0

        if not passes_engagement_filter(points, num_comments):
            continue

        signal_type, matched_keywords = classify_signal(title, story_text)
        if signal_type is None:
            continue

        # Parse created_at timestamp
        created_at_str = hit.get("created_at", "")
        try:
            created_utc = datetime.fromisoformat(created_at_str.replace("Z", "+00:00")).timestamp()
        except (ValueError, AttributeError):
            created_utc = 0.0

        url = hit.get("url") or f"https://news.ycombinator.com/item?id={object_id}"

        signals.append(
            Signal(
                signal_id=f"sig_hn_{object_id}",
                subreddit="hackernews",  # Reuses the field for source identification
                post_id=object_id,
                title=title,
                selftext=story_text,
                author=hit.get("author", ""),
                url=url,
                score=points,
                num_comments=num_comments,
                created_utc=created_utc,
                signal_type=signal_type,
                matched_keywords=matched_keywords,
                harvested_at=now,
            )
        )

    return signals


def harvest(
    queries: list[str] | None = None,
    client: httpx.Client | None = None,
) -> list[Signal]:
    """Harvest signals from Hacker News via Algolia search API.

    Args:
        queries: Override default search query list.
        client: Optional httpx.Client for testing.

    Returns:
        List of classified, deduplicated signals ready for DB insertion.
    """
    target_queries = queries or HN_SEARCH_QUERIES
    all_hits: list[dict] = []

    should_close = client is None
    if client is None:
        client = httpx.Client(timeout=30.0)

    try:
        for i, query in enumerate(target_queries):
            logger.info("Searching HN: '%s' (%d/%d)", query, i + 1, len(target_queries))
            hits = search_hn(query, client=client)
            all_hits.extend(hits)
            logger.info("  Got %d hits", len(hits))

            if i < len(target_queries) - 1:
                time.sleep(HN_REQUEST_DELAY)
    finally:
        if should_close:
            client.close()

    # Deduplicate across queries (same story can match multiple queries)
    signals = process_hits(all_hits)
    logger.info("Total: %d unique signals from %d raw hits", len(signals), len(all_hits))
    return signals
