"""Tests for Reddit signal harvester."""

from __future__ import annotations

import json

import httpx
import pytest

from ideaforge.harvester import (
    classify_signal,
    fetch_subreddit_posts,
    harvest,
    passes_engagement_filter,
    process_posts,
)
from ideaforge.models import SignalType


class TestClassifySignal:
    def test_pain_point(self):
        sig_type, keywords = classify_signal("I'm frustrated with my CRM", "")
        assert sig_type == SignalType.PAIN_POINT
        assert "frustrated" in keywords

    def test_wish(self):
        sig_type, keywords = classify_signal("Wish there was a better invoicing tool", "")
        assert sig_type == SignalType.WISH
        assert "wish there was" in keywords

    def test_solution_request(self):
        sig_type, keywords = classify_signal("What do you use for email automation?", "")
        assert sig_type == SignalType.SOLUTION_REQUEST
        assert "what do you use" in keywords

    def test_complaint(self):
        sig_type, keywords = classify_signal("Switched from Salesforce - too expensive", "")
        assert sig_type == SignalType.COMPLAINT
        assert "switched from" in keywords or "too expensive" in keywords

    def test_no_match(self):
        sig_type, keywords = classify_signal("Check out my new blog post", "")
        assert sig_type is None
        assert keywords == []

    def test_body_matching(self):
        sig_type, keywords = classify_signal(
            "Need help with my business",
            "I'm really frustrated with the current tools available",
        )
        assert sig_type == SignalType.PAIN_POINT

    def test_best_match_wins(self):
        # Title has one pain keyword, body has multiple wish keywords
        sig_type, _ = classify_signal(
            "frustrated",
            "wish there was a tool, would love something, if only there was a way",
        )
        assert sig_type == SignalType.WISH


class TestEngagementFilter:
    def test_passes_with_score(self):
        assert passes_engagement_filter(score=5, num_comments=0) is True

    def test_passes_with_comments(self):
        assert passes_engagement_filter(score=0, num_comments=3) is True

    def test_fails_low_engagement(self):
        assert passes_engagement_filter(score=1, num_comments=1) is False

    def test_exact_threshold(self):
        assert passes_engagement_filter(score=3, num_comments=0) is True
        assert passes_engagement_filter(score=0, num_comments=2) is True


def _make_reddit_response(posts: list[dict]) -> dict:
    """Build a fake Reddit .json response."""
    return {
        "data": {
            "children": [
                {"kind": "t3", "data": post} for post in posts
            ]
        }
    }


def _make_post(
    post_id: str = "abc123",
    title: str = "I'm frustrated with invoicing tools",
    selftext: str = "",
    score: int = 10,
    num_comments: int = 5,
    author: str = "testuser",
    permalink: str = "/r/SaaS/comments/abc123/test/",
) -> dict:
    return {
        "id": post_id,
        "title": title,
        "selftext": selftext,
        "score": score,
        "num_comments": num_comments,
        "author": author,
        "permalink": permalink,
        "created_utc": 1700000000.0,
    }


class TestFetchSubredditPosts:
    def test_success(self, mocker):
        posts = [_make_post()]
        mock_response = httpx.Response(
            200,
            json=_make_reddit_response(posts),
            request=httpx.Request("GET", "https://example.com"),
        )
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.return_value = mock_response

        result = fetch_subreddit_posts("SaaS", client=mock_client)
        assert len(result) == 1
        assert result[0]["id"] == "abc123"

    def test_http_error(self, mocker):
        mock_response = httpx.Response(
            429,
            request=httpx.Request("GET", "https://example.com"),
        )
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.return_value = mock_response
        # Make raise_for_status actually raise
        mock_response.raise_for_status = lambda: (_ for _ in ()).throw(
            httpx.HTTPStatusError("Rate limited", request=mock_response.request, response=mock_response)
        )
        mock_client.get.return_value = mock_response

        result = fetch_subreddit_posts("SaaS", client=mock_client)
        assert result == []

    def test_network_error(self, mocker):
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = httpx.ConnectError("Connection failed")

        result = fetch_subreddit_posts("SaaS", client=mock_client)
        assert result == []


class TestProcessPosts:
    def test_classifies_and_filters(self):
        posts = [
            _make_post(post_id="p1", title="I'm frustrated with CRM tools", score=10),
            _make_post(post_id="p2", title="Check out my blog", score=10),  # No signal
            _make_post(post_id="p3", title="Wish there was a better tool", score=1, num_comments=0),  # Low engagement
        ]
        signals = process_posts("SaaS", posts)
        assert len(signals) == 1
        assert signals[0].signal_type == SignalType.PAIN_POINT
        assert signals[0].signal_id == "sig_SaaS_p1"

    def test_truncates_selftext(self):
        long_text = "x" * 1000
        posts = [_make_post(post_id="p1", title="Frustrated with tools", selftext=long_text)]
        signals = process_posts("SaaS", posts)
        assert len(signals) == 1
        assert len(signals[0].selftext) <= 500

    def test_empty_posts(self):
        assert process_posts("SaaS", []) == []


class TestHarvest:
    def test_combines_subreddits(self, mocker):
        posts_saas = [_make_post(post_id="s1", title="Frustrated with SaaS CRM")]
        posts_startups = [_make_post(post_id="s2", title="Wish there was a better tool")]

        responses = [
            httpx.Response(200, json=_make_reddit_response(posts_saas),
                          request=httpx.Request("GET", "https://example.com")),
            httpx.Response(200, json=_make_reddit_response(posts_startups),
                          request=httpx.Request("GET", "https://example.com")),
        ]

        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = responses

        mocker.patch("ideaforge.harvester.time.sleep")

        signals = harvest(subreddits=["SaaS", "startups"], client=mock_client)
        assert len(signals) == 2

    def test_one_failed_subreddit_continues(self, mocker):
        error_response = httpx.Response(
            403,
            request=httpx.Request("GET", "https://example.com"),
        )
        # Need to make raise_for_status raise
        original_raise = error_response.raise_for_status

        def raise_error():
            raise httpx.HTTPStatusError(
                "Forbidden", request=error_response.request, response=error_response
            )

        error_response.raise_for_status = raise_error

        ok_response = httpx.Response(
            200,
            json=_make_reddit_response([_make_post(post_id="ok1", title="Frustrated with tools")]),
            request=httpx.Request("GET", "https://example.com"),
        )

        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = [error_response, ok_response]

        mocker.patch("ideaforge.harvester.time.sleep")

        signals = harvest(subreddits=["blocked_sub", "ok_sub"], client=mock_client)
        assert len(signals) == 1
