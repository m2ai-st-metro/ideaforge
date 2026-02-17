"""Tests for Pydantic models."""

import pytest

from ideaforge.models import (
    ArtifactType,
    Idea,
    IdeaStatus,
    PipelineStatus,
    RouteResult,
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


class TestArtifactType:
    def test_all_values(self):
        assert ArtifactType.TOOL.value == "tool"
        assert ArtifactType.AGENT.value == "agent"
        assert ArtifactType.PRODUCT.value == "product"
        assert ArtifactType.DISMISS.value == "dismiss"

    def test_from_string(self):
        assert ArtifactType("tool") == ArtifactType.TOOL
        assert ArtifactType("agent") == ArtifactType.AGENT

    def test_invalid_value(self):
        with pytest.raises(ValueError):
            ArtifactType("spaceship")


class TestRouteResult:
    def test_valid(self):
        rr = RouteResult(
            artifact_type=ArtifactType.TOOL,
            confidence=0.85,
            rationale="Automation task",
            struggling_user="DevOps engineer",
        )
        assert rr.artifact_type == ArtifactType.TOOL
        assert rr.confidence == 0.85

    def test_confidence_bounds(self):
        with pytest.raises(Exception):
            RouteResult(
                artifact_type=ArtifactType.TOOL,
                confidence=1.5,
                rationale="R",
                struggling_user="S",
            )
        with pytest.raises(Exception):
            RouteResult(
                artifact_type=ArtifactType.TOOL,
                confidence=-0.1,
                rationale="R",
                struggling_user="S",
            )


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
        assert idea.artifact_type is None
        assert idea.route_rationale is None

    def test_idea_with_classification(self):
        idea = Idea(
            title="T", description="D",
            problem_statement="P", target_audience="A",
            artifact_type=ArtifactType.TOOL,
            route_rationale="Automation task",
            route_confidence=0.85,
            status=IdeaStatus.CLASSIFIED,
        )
        assert idea.artifact_type == ArtifactType.TOOL
        assert idea.status == IdeaStatus.CLASSIFIED

    def test_idea_statuses(self):
        for status in IdeaStatus:
            idea = Idea(
                title="T", description="D",
                problem_statement="P", target_audience="A",
                status=status,
            )
            assert idea.status == status

    def test_classified_status_exists(self):
        assert IdeaStatus.CLASSIFIED.value == "classified"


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
        assert ps.classified_ideas == 0
        assert ps.dismissed_ideas == 0
        assert ps.classified_by_type == {}
