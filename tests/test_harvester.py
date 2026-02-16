"""Tests for Hacker News signal harvester."""

from __future__ import annotations

import httpx
import pytest

from ideaforge.harvester import (
    _strip_html,
    classify_signal,
    harvest,
    passes_engagement_filter,
    process_hits,
    search_hn,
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


class TestStripHtml:
    def test_removes_tags(self):
        assert _strip_html("<p>Hello</p>") == "Hello"

    def test_decodes_entities(self):
        assert _strip_html("it&#x27;s &amp; good") == "it's & good"

    def test_collapses_whitespace(self):
        assert _strip_html("<p>foo</p>  <p>bar</p>") == "foo bar"

    def test_empty_string(self):
        assert _strip_html("") == ""


def _make_hn_response(hits: list[dict]) -> dict:
    """Build a fake HN Algolia API response."""
    return {"hits": hits}


def _make_hit(
    object_id: str = "12345",
    title: str = "I'm frustrated with invoicing tools",
    story_text: str = "",
    points: int = 10,
    num_comments: int = 5,
    author: str = "testuser",
    url: str = "https://example.com",
    created_at: str = "2026-01-15T12:00:00Z",
) -> dict:
    return {
        "objectID": object_id,
        "title": title,
        "story_text": story_text,
        "points": points,
        "num_comments": num_comments,
        "author": author,
        "url": url,
        "created_at": created_at,
    }


class TestSearchHn:
    def test_success(self, mocker):
        hits = [_make_hit()]
        mock_response = httpx.Response(
            200,
            json=_make_hn_response(hits),
            request=httpx.Request("GET", "https://hn.algolia.com/api/v1/search_by_date"),
        )
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.return_value = mock_response

        result = search_hn("frustrated with", client=mock_client)
        assert len(result) == 1
        assert result[0]["objectID"] == "12345"

    def test_http_error(self, mocker):
        mock_response = httpx.Response(
            429,
            request=httpx.Request("GET", "https://hn.algolia.com/api/v1/search_by_date"),
        )
        mock_response.raise_for_status = lambda: (_ for _ in ()).throw(
            httpx.HTTPStatusError("Rate limited", request=mock_response.request, response=mock_response)
        )
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.return_value = mock_response

        result = search_hn("test query", client=mock_client)
        assert result == []

    def test_network_error(self, mocker):
        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = httpx.ConnectError("Connection failed")

        result = search_hn("test query", client=mock_client)
        assert result == []


class TestProcessHits:
    def test_classifies_and_filters(self):
        hits = [
            _make_hit(object_id="h1", title="I'm frustrated with CRM tools", points=10),
            _make_hit(object_id="h2", title="Check out my blog", points=10),  # No signal
            _make_hit(object_id="h3", title="Wish there was a better tool", points=1, num_comments=0),  # Low engagement
        ]
        signals = process_hits(hits)
        assert len(signals) == 1
        assert signals[0].signal_type == SignalType.PAIN_POINT
        assert signals[0].signal_id == "sig_hn_h1"
        assert signals[0].subreddit == "hackernews"

    def test_deduplicates_hits(self):
        """Same objectID appearing twice (from different queries) should only produce one signal."""
        hits = [
            _make_hit(object_id="dup1", title="Frustrated with tools", points=10),
            _make_hit(object_id="dup1", title="Frustrated with tools", points=10),
        ]
        signals = process_hits(hits)
        assert len(signals) == 1

    def test_truncates_story_text(self):
        long_text = "x" * 1000
        hits = [_make_hit(object_id="h1", title="Frustrated with tools", story_text=long_text)]
        signals = process_hits(hits)
        assert len(signals) == 1
        assert len(signals[0].selftext) <= 500

    def test_strips_html_from_story_text(self):
        hits = [_make_hit(
            object_id="h1",
            title="Frustrated with tools",
            story_text="<p>This is <b>really</b> annoying</p>",
        )]
        signals = process_hits(hits)
        assert len(signals) == 1
        assert "<p>" not in signals[0].selftext
        assert "<b>" not in signals[0].selftext

    def test_empty_hits(self):
        assert process_hits([]) == []

    def test_fallback_url(self):
        hits = [_make_hit(object_id="h1", title="Frustrated with tools", url="")]
        signals = process_hits(hits)
        assert len(signals) == 1
        assert "news.ycombinator.com/item?id=h1" in signals[0].url

    def test_parses_timestamp(self):
        hits = [_make_hit(object_id="h1", title="Frustrated with tools", created_at="2026-01-15T12:00:00Z")]
        signals = process_hits(hits)
        assert signals[0].created_utc > 0


class TestHarvest:
    def test_combines_queries(self, mocker):
        hits_q1 = [_make_hit(object_id="s1", title="Frustrated with SaaS CRM")]
        hits_q2 = [_make_hit(object_id="s2", title="Wish there was a better tool")]

        responses = [
            httpx.Response(200, json=_make_hn_response(hits_q1),
                          request=httpx.Request("GET", "https://example.com")),
            httpx.Response(200, json=_make_hn_response(hits_q2),
                          request=httpx.Request("GET", "https://example.com")),
        ]

        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = responses

        mocker.patch("ideaforge.harvester.time.sleep")

        signals = harvest(queries=["frustrated with", "wish there was"], client=mock_client)
        assert len(signals) == 2

    def test_deduplicates_across_queries(self, mocker):
        """Same story matched by two different queries should only appear once."""
        same_hit = _make_hit(object_id="same1", title="Frustrated and wish there was a tool")

        responses = [
            httpx.Response(200, json=_make_hn_response([same_hit]),
                          request=httpx.Request("GET", "https://example.com")),
            httpx.Response(200, json=_make_hn_response([same_hit]),
                          request=httpx.Request("GET", "https://example.com")),
        ]

        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = responses
        mocker.patch("ideaforge.harvester.time.sleep")

        signals = harvest(queries=["frustrated", "wish"], client=mock_client)
        assert len(signals) == 1

    def test_one_failed_query_continues(self, mocker):
        error_response = httpx.Response(
            500,
            request=httpx.Request("GET", "https://example.com"),
        )
        error_response.raise_for_status = lambda: (_ for _ in ()).throw(
            httpx.HTTPStatusError("Server error", request=error_response.request, response=error_response)
        )

        ok_response = httpx.Response(
            200,
            json=_make_hn_response([_make_hit(object_id="ok1", title="Frustrated with tools")]),
            request=httpx.Request("GET", "https://example.com"),
        )

        mock_client = mocker.MagicMock(spec=httpx.Client)
        mock_client.get.side_effect = [error_response, ok_response]
        mocker.patch("ideaforge.harvester.time.sleep")

        signals = harvest(queries=["broken_query", "ok_query"], client=mock_client)
        assert len(signals) == 1
