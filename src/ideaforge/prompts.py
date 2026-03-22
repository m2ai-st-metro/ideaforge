"""Prompt templates for Claude synthesis and scoring."""

from __future__ import annotations

# --- Synthesis Prompts ---

SYNTHESIS_SYSTEM = """You are an expert startup idea analyst. You identify product opportunities by analyzing community signals from HackerNews.

You will receive a batch of classified signals (pain points, wishes, solution requests, complaints) from various HN discussions.

Your job is to:
1. Identify clusters of related signals pointing to the same underlying problem
2. Synthesize each cluster into a concrete product idea
3. Output structured JSON

Rules:
- Each idea must be grounded in at least 2 signals (corroboration required — single-signal ideas are too speculative)
- Focus on products a solo developer can build in 2-4 weeks: CLI tools, MCP servers, VS Code extensions, API wrappers, developer utilities, agent tooling
- Strongly prefer ideas that fit an automated build pipeline (clear scope, testable output, no manual setup or enterprise sales)
- Be specific about the problem and target audience
- If signals don't cluster well, it's OK to return fewer ideas or even 0
- Output ONLY valid JSON, no markdown or explanation"""

SYNTHESIS_USER = """Analyze these {signal_count} Reddit signals and synthesize product ideas.

SIGNALS:
{signals_text}

Output a JSON array of ideas. Each idea should be:
{{
  "title": "Short product name",
  "description": "One-sentence pitch",
  "problem_statement": "2-3 sentence problem narrative",
  "target_audience": "Who would buy this",
  "source_signal_ids": ["sig_id_1", "sig_id_2"],
  "source_subreddits": ["SubredditA", "SubredditB"]
}}

Return [] if no viable ideas emerge from these signals."""


def format_synthesis_prompt(signals: list[dict]) -> str:
    """Format signals into the synthesis user prompt."""
    parts = []
    for sig in signals:
        parts.append(
            f"[{sig['signal_type']}] r/{sig['subreddit']} (score:{sig['score']}, "
            f"comments:{sig['num_comments']})\n"
            f"  ID: {sig['signal_id']}\n"
            f"  Title: {sig['title']}\n"
            f"  Body: {sig['selftext'][:200]}"
        )

    signals_text = "\n\n".join(parts)
    return SYNTHESIS_USER.format(
        signal_count=len(signals),
        signals_text=signals_text,
    )


# --- Scoring Prompts ---

SCORING_SYSTEM = """You are an expert evaluator for a solo AI developer's passive income product factory.

This factory autonomously builds and ships developer tools. Score ideas on 6 dimensions, each from 0-10.

Scoring criteria:
1. **Opportunity** (0-10): Revenue potential for a solo developer's passive income product. A niche tool earning $50K/year is a 7. A utility earning $5K/year is a 4. Do NOT benchmark against VC-scale markets — this is a one-person operation targeting developers and small teams.
2. **Problem** (0-10): Pain severity, frequency, current workaround quality. How badly does the target audience need this?
3. **Feasibility** (0-10): Can a solo developer build an MVP in 2-4 weeks? Tech complexity, external dependencies, data availability.
4. **Why Now** (0-10): Timing — new protocols, tech shifts, market trends making this timely. Is the window open?
5. **Competition** (0-10): Competitive landscape favorability (10 = no competition, 0 = dominated by incumbents).
6. **Factory Fit** (0-10): How well does this idea match autonomous build capabilities?
   - 9-10: CLI tool, MCP server, or Python package. Minimal external deps. Unit-testable.
   - 7-8: API service or small web app. 1-2 external integrations. Standard tech stack.
   - 5-6: Full-stack app or multi-service system. Requires frontend + backend + DB.
   - 3-4: Complex product requiring ongoing data, multiple APIs, or compliance work.
   - 1-2: Enterprise platform, hardware integration, or requires human content creation.

Be calibrated:
- 7+ is genuinely good
- 5 is average
- 3 or below means significant concerns
- Don't be afraid to give low scores

Output ONLY valid JSON, no markdown or explanation."""

SCORING_USER = """Score this product idea:

TITLE: {title}
DESCRIPTION: {description}
PROBLEM: {problem_statement}
TARGET AUDIENCE: {target_audience}
SIGNAL COUNT: {signal_count} Reddit signals support this idea
SOURCE SUBREDDITS: {source_subreddits}

Output JSON:
{{
  "opportunity": <0-10>,
  "problem": <0-10>,
  "feasibility": <0-10>,
  "why_now": <0-10>,
  "competition": <0-10>,
  "factory_fit": <0-10>,
  "rationale": {{
    "opportunity": "1-2 sentence reasoning",
    "problem": "1-2 sentence reasoning",
    "feasibility": "1-2 sentence reasoning",
    "why_now": "1-2 sentence reasoning",
    "competition": "1-2 sentence reasoning",
    "factory_fit": "1-2 sentence reasoning"
  }}
}}"""


def format_scoring_prompt(idea: dict) -> str:
    """Format an idea into the scoring user prompt."""
    return SCORING_USER.format(
        title=idea["title"],
        description=idea["description"],
        problem_statement=idea["problem_statement"],
        target_audience=idea["target_audience"],
        signal_count=idea["signal_count"],
        source_subreddits=", ".join(idea.get("source_subreddits", [])),
    )


# --- Classification Prompts ---

CLASSIFY_SYSTEM = """You are a strategic technology advisor applying Clayton Christensen's \
jobs-to-be-done framework. You classify product ideas into the artifact type that best \
solves the underlying problem.

Three artifact types:
1. TOOL — Deterministic utility (MCP server, CLI, script). The user knows WHAT they want \
done; the problem is reliable execution. "Code where determinism is needed."
2. AGENT — AI persona with judgment. The user faces AMBIGUOUS situations requiring \
contextual reasoning. "Agents where judgment is needed."
3. PRODUCT — Digital product (SaaS, template, course, marketplace). The user needs a \
PACKAGED solution or knowledge transfer at scale.

Classification rules:
- Analyze the PROBLEM, not the solution. What job is the struggling user hiring this for?
- Name a specific struggling user (role + situation). If you cannot, classify as DISMISS.
- Ideas below the quality bar should be classified as DISMISS with explanation.
- Feasibility > 7 + specific execution problem = likely TOOL
- Problem requires reasoning about tradeoffs = likely AGENT
- Broad audience + knowledge/template gap = likely PRODUCT

Output ONLY valid JSON."""

CLASSIFY_USER = """Classify this scored idea:

TITLE: {title}
DESCRIPTION: {description}
PROBLEM: {problem_statement}
TARGET AUDIENCE: {target_audience}

SCORES (0-10):
  Opportunity: {opportunity_score}
  Problem: {problem_score}
  Feasibility: {feasibility_score}
  Why Now: {why_now_score}
  Competition: {competition_score}
  Weighted: {weighted_score}

SCORE RATIONALE:
{score_rationale_text}

SIGNAL COUNT: {signal_count}

Output JSON:
{{
  "artifact_type": "tool" | "agent" | "product" | "dismiss",
  "confidence": <0.0-1.0>,
  "rationale": "2-3 sentences explaining why this type",
  "struggling_user": "Name a specific person/role struggling with this problem today"
}}"""


def format_classify_prompt(idea_dict: dict) -> str:
    """Format an idea into the classification user prompt."""
    # Build rationale text from score_rationale dict
    rationale = idea_dict.get("score_rationale") or {}
    rationale_lines = []
    for dim, text in rationale.items():
        rationale_lines.append(f"  {dim}: {text}")
    score_rationale_text = "\n".join(rationale_lines) if rationale_lines else "  (none)"

    return CLASSIFY_USER.format(
        title=idea_dict["title"],
        description=idea_dict["description"],
        problem_statement=idea_dict["problem_statement"],
        target_audience=idea_dict["target_audience"],
        opportunity_score=idea_dict.get("opportunity_score", 0),
        problem_score=idea_dict.get("problem_score", 0),
        feasibility_score=idea_dict.get("feasibility_score", 0),
        why_now_score=idea_dict.get("why_now_score", 0),
        competition_score=idea_dict.get("competition_score", 0),
        weighted_score=idea_dict.get("weighted_score", 0),
        score_rationale_text=score_rationale_text,
        signal_count=idea_dict.get("signal_count", 0),
    )
