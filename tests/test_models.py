"""Tests for Pydantic models."""

from ideaforge.models import (
    Idea,
    IdeaStatus,
    PipelineStatus,
    ScoreDimensions,
    Signal,
    SignalType,
)


class TestSignal:
    def test_create_minimal(self):
        sig = Signal(
            signal_id="sig_SaaS_abc123",
            subreddit="SaaS",
            post_id="abc123",
            title="Test post",
            signal_type=SignalType.PAIN_POINT,
        )
        assert sig.signal_id == "sig_SaaS_abc123"
        assert sig.processed is False
        assert sig.matched_keywords == []

    def test_signal_types(self):
        for st in SignalType:
            sig = Signal(
                signal_id=f"sig_test_{st.value}",
                subreddit="test",
                post_id="123",
                title="Test",
                signal_type=st,
            )
            assert sig.signal_type == st


class TestIdea:
    def test_create_minimal(self):
        idea = Idea(
            title="Test Idea",
            description="A test idea",
            problem_statement="Problem",
            target_audience="Devs",
        )
        assert idea.status == IdeaStatus.UNSCORED
        assert idea.weighted_score is None
        assert idea.source_signals == []

    def test_idea_statuses(self):
        for status in IdeaStatus:
            idea = Idea(
                title="T", description="D",
                problem_statement="P", target_audience="A",
                status=status,
            )
            assert idea.status == status


class TestScoreDimensions:
    def test_valid_scores(self):
        sd = ScoreDimensions(
            opportunity=7.5, problem=8.0, feasibility=6.0,
            why_now=5.5, competition=9.0,
            rationale={"opportunity": "Large market"},
        )
        assert sd.opportunity == 7.5

    def test_score_bounds(self):
        import pytest
        with pytest.raises(Exception):
            ScoreDimensions(
                opportunity=11.0, problem=8.0, feasibility=6.0,
                why_now=5.5, competition=9.0,
            )
        with pytest.raises(Exception):
            ScoreDimensions(
                opportunity=-1.0, problem=8.0, feasibility=6.0,
                why_now=5.5, competition=9.0,
            )


class TestPipelineStatus:
    def test_defaults(self):
        ps = PipelineStatus()
        assert ps.total_signals == 0
        assert ps.top_ideas == []
