"""Pre-score enrichment via idea-reality-mcp REST API.

Calls the idea-reality-mcp service to get real market data (competitors,
trends, duplicate likelihood) before LLM scoring. Non-blocking: if the
API is unavailable, scoring proceeds without reality data.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

REALITY_API_URL = "https://idea-reality-mcp.onrender.com/api/check"
REALITY_API_TIMEOUT = 60.0  # Render free-tier cold start can be slow


def check_idea_reality(title: str, description: str) -> dict[str, Any] | None:
    """Call idea-reality-mcp to get market reality data for an idea.

    Args:
        title: The idea title.
        description: The idea description / problem statement.

    Returns:
        Parsed API response dict on success, None on any failure.
    """
    idea_text = f"{title}: {description}"
    try:
        with httpx.Client(timeout=REALITY_API_TIMEOUT) as client:
            response = client.post(
                REALITY_API_URL,
                json={"idea_text": idea_text},
            )
            response.raise_for_status()
            data = response.json()
            logger.info(
                "Reality check for '%s': signal=%s, trend=%s, duplication=%s",
                title,
                data.get("reality_signal"),
                data.get("trend"),
                data.get("duplicate_likelihood"),
            )
            return dict(data)
    except httpx.TimeoutException:
        logger.warning("Reality check timed out for '%s' (%.0fs limit)", title, REALITY_API_TIMEOUT)
        return None
    except httpx.HTTPStatusError as e:
        logger.warning("Reality check HTTP %d for '%s': %s", e.response.status_code, title, e)
        return None
    except Exception as e:
        logger.warning("Reality check failed for '%s': %s", title, e)
        return None


def format_reality_for_prompt(data: dict[str, Any]) -> str:
    """Format reality check data into a text block for the scoring prompt.

    Args:
        data: The parsed reality check API response.

    Returns:
        Formatted string to inject into the scoring prompt.
    """
    lines = ["MARKET REALITY DATA (from automated market research):"]

    # Overall signal
    reality_signal = data.get("reality_signal")
    if reality_signal is not None:
        lines.append(f"  Reality Signal Score: {reality_signal}/100")

    # Duplicate likelihood and trend
    dup = data.get("duplicate_likelihood")
    if dup:
        lines.append(f"  Duplicate Likelihood: {dup}")

    trend = data.get("trend")
    if trend:
        lines.append(f"  Market Trend: {trend}")

    # Sub-scores
    sub_scores = data.get("sub_scores", {})
    if sub_scores:
        scored = {k: v for k, v in sub_scores.items() if v is not None}
        if scored:
            lines.append("  Sub-scores:")
            for key, val in scored.items():
                label = key.replace("_", " ").title()
                lines.append(f"    {label}: {val}/100")

    # Top similar projects (competitors)
    similars = data.get("top_similars", [])
    if similars:
        lines.append("  Top Competitors / Similar Projects:")
        for proj in similars[:5]:
            name = proj.get("name", "unknown")
            stars = proj.get("stars", 0)
            desc = proj.get("description", "")[:100]
            url = proj.get("url", "")
            lines.append(f"    - {name} ({stars} stars): {desc}")
            if url:
                lines.append(f"      {url}")

    # Pivot hints
    pivots = data.get("pivot_hints", [])
    if pivots:
        lines.append("  Pivot Suggestions:")
        for hint in pivots[:3]:
            lines.append(f"    - {hint}")

    lines.append(
        "\nUse this market data to ground your Competition, Opportunity, and Why Now scores -- "
        "but treat each signal as a prior to weigh against the idea's specifics, not a hard rule. "
        "High competitor star counts or 'high' duplicate likelihood are a negative prior on Competition; "
        "if the competitors serve a different audience or are poorly maintained, you may still score Competition highly. "
        "A 'declining' trend is a negative prior on Why Now (the macro timing window may be closing) "
        "but is NOT by itself a reason to lower Opportunity -- a declining category can still contain "
        "an underserved niche where a solo developer captures real revenue. Score Opportunity from the "
        "competitor list, reality_signal, and the specific target audience, independent of the trend arrow. "
        "Low reality_signal (< 30) suggests weak market demand and is a negative prior across all three."
    )

    return "\n".join(lines)
