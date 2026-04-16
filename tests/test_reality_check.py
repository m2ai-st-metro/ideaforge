"""Tests for the reality_check pre-score enrichment module."""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock, patch

import httpx

from ideaforge.db import get_idea_by_id, insert_idea, update_idea_reality_data
from ideaforge.models import Idea
from ideaforge.reality_check import (
    REALITY_API_URL,
    check_idea_reality,
    format_reality_for_prompt,
)

SAMPLE_RESPONSE = {
    "reality_signal": 37,
    "duplicate_likelihood": "medium",
    "sub_scores": {
        "competition_density": 39,
        "market_maturity": 45,
        "community_buzz": 49,
        "ecosystem_depth_npm": None,
        "ecosystem_depth_pypi": None,
        "product_launches": None,
        "developer_interest": None,
        "market_momentum": 29,
    },
    "trend": "declining",
    "evidence": [
        {
            "source": "github",
            "type": "repo_count",
            "query": "dependency age checker",
            "count": 16,
            "detail": "16 repos found across queries",
        },
    ],
    "top_similars": [
        {
            "name": "DepsHubHQ/depshub",
            "url": "https://github.com/DepsHubHQ/depshub",
            "stars": 34,
            "updated": "2025-12-05T22:12:20Z",
            "description": "Dependency management toolkit",
        },
        {
            "name": "yavorsky/Bump",
            "url": "https://github.com/yavorsky/Bump",
            "stars": 76,
            "updated": "2025-10-22T16:28:15Z",
            "description": "Sublime Text 3 Plugin to keep package.json dependencies fresh.",
        },
    ],
    "pivot_hints": [
        "Focus on Gradle/Maven ecosystem",
        "Build a real-time staleness scoring API",
    ],
    "meta": {
        "checked_at": "2026-03-27T03:30:13.030007+00:00",
        "sources_used": ["github", "hackernews"],
    },
    "idea_hash": "abc123",
}


def _make_idea(**kwargs) -> Idea:
    defaults = dict(
        title="Test Idea",
        description="A test product",
        problem_statement="Problem here",
        target_audience="Developers",
        source_signals=["sig_SaaS_p1"],
        source_subreddits=["SaaS"],
        signal_count=1,
    )
    defaults.update(kwargs)
    return Idea(**defaults)


class TestCheckIdeaReality:
    @patch("ideaforge.reality_check.httpx.Client")
    def test_success(self, mock_client_cls: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.json.return_value = SAMPLE_RESPONSE
        mock_response.raise_for_status.return_value = None

        mock_client = MagicMock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client

        result = check_idea_reality("Test Tool", "A CLI for testing")
        assert result is not None
        assert result["reality_signal"] == 37
        assert result["trend"] == "declining"

        # Verify correct API call
        mock_client.post.assert_called_once_with(
            REALITY_API_URL,
            json={"idea_text": "Test Tool: A CLI for testing"},
        )

    @patch("ideaforge.reality_check.httpx.Client")
    def test_timeout_returns_none(self, mock_client_cls: MagicMock) -> None:
        mock_client = MagicMock()
        mock_client.post.side_effect = httpx.TimeoutException("timed out")
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client

        result = check_idea_reality("Test Tool", "desc")
        assert result is None

    @patch("ideaforge.reality_check.httpx.Client")
    def test_http_error_returns_none(self, mock_client_cls: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "Server Error", request=MagicMock(), response=mock_response
        )

        mock_client = MagicMock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client

        result = check_idea_reality("Test Tool", "desc")
        assert result is None

    @patch("ideaforge.reality_check.httpx.Client")
    def test_generic_exception_returns_none(self, mock_client_cls: MagicMock) -> None:
        mock_client = MagicMock()
        mock_client.post.side_effect = ConnectionError("DNS failure")
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client

        result = check_idea_reality("Test Tool", "desc")
        assert result is None


class TestFormatRealityForPrompt:
    def test_full_data(self) -> None:
        text = format_reality_for_prompt(SAMPLE_RESPONSE)
        assert "MARKET REALITY DATA" in text
        assert "37/100" in text
        assert "medium" in text
        assert "declining" in text
        assert "DepsHubHQ/depshub" in text
        assert "34 stars" in text
        assert "Focus on Gradle/Maven" in text
        assert "Competition, Opportunity, and Why Now" in text

    def test_empty_data(self) -> None:
        text = format_reality_for_prompt({})
        assert "MARKET REALITY DATA" in text
        # Should not crash on missing keys

    def test_partial_data(self) -> None:
        text = format_reality_for_prompt({
            "reality_signal": 80,
            "trend": "rising",
        })
        assert "80/100" in text
        assert "rising" in text

    def test_null_sub_scores_filtered(self) -> None:
        text = format_reality_for_prompt({
            "sub_scores": {
                "competition_density": 50,
                "ecosystem_depth_npm": None,
            },
        })
        assert "Competition Density: 50/100" in text
        assert "Ecosystem Depth Npm" not in text


class TestRealityDataDB:
    def test_store_and_retrieve(self, conn: sqlite3.Connection) -> None:
        idea_id = insert_idea(conn, _make_idea())
        update_idea_reality_data(conn, idea_id, SAMPLE_RESPONSE)

        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.reality_data is not None
        assert idea.reality_data["reality_signal"] == 37
        assert idea.reality_data["trend"] == "declining"

    def test_null_by_default(self, conn: sqlite3.Connection) -> None:
        idea_id = insert_idea(conn, _make_idea())
        idea = get_idea_by_id(conn, idea_id)
        assert idea is not None
        assert idea.reality_data is None
