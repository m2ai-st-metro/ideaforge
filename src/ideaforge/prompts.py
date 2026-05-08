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

SCORING_SYSTEM = """You are an expert evaluator for a solo AI developer's skill foundry.

This foundry autonomously builds and ships MCP servers, agent skills, CLI tools, and workflow components. Score ideas on 6 dimensions, each from 0 to 10.

## CALIBRATION TARGETS (CRITICAL)

Your scores across many ideas should produce this approximate distribution per dimension:
- ~15% of ideas score 1-3 (weak)
- ~35% of ideas score 4-6 (moderate)
- ~35% of ideas score 7-8 (strong)
- ~15% of ideas score 9-10 (exceptional)

If you find yourself giving 7+ on most ideas for a dimension, you are INFLATING. Most ideas are average. Be harsh.

## Common inflation traps to AVOID:

- **Problem**: Most ideas address real but MILD inconveniences. A workaround existing means the score is 5 or below, not 7-8. Reserve 7+ for problems where users are actively paying to solve it or publicly frustrated.
- **Why Now**: Most ideas could have been built 2 years ago. Unless you can name a SPECIFIC technology, platform, or event from the last 12 months that makes this newly possible, the score is 3-5. "AI is growing" is not a timing argument -- score it 4.
- **Factory Fit**: The pipeline builds Python CLI tools, MCP servers, and agent skills with 5 build iterations. Any idea requiring >3 API integrations, auth flows, real-time data, or complex state management scores 5 or below even if it's Python. MCP servers and agent skills that fill ecosystem gaps get a +1 boost.

## Scoring dimensions with calibration anchors:

1. **Opportunity** (0-10): Revenue potential for a solo developer. NOT VC-scale -- this is a one-person operation.
   - 9-10: Proven market gap. Users paying $100+/year for inferior alternatives. $100K+/year potential.
   - 7-8: Clear niche with paying customers. $30K-$100K/year. Comparable paid tools exist.
   - 5-6: Moderate demand. Some users would pay, but market is small or unproven. $5K-$30K/year.
   - 3-4: Weak signal. Few users would pay. Free alternatives mostly sufficient. Under $5K/year.
   - 1-2: No evidence of willingness to pay. Problem already solved for free or tolerated.

2. **Problem** (0-10): Pain severity, frequency, and workaround quality.
   - 9-10: Daily pain. No workaround exists. Users actively searching and expressing frustration publicly.
   - 7-8: Weekly pain. Workarounds exist but cost real money or hours per week. People complain about this.
   - 5-6: Occasional annoyance. Manual workarounds are adequate. "Would be nice" but not urgent.
   - 3-4: Minor inconvenience. Current tools mostly work. A slightly better UX, not a real pain point.
   - 1-2: Not a real problem. Users satisfied with the status quo. Solution looking for a problem.
   DEFAULT: If you have no evidence of active user pain beyond the idea description itself, score 4-5.

3. **Feasibility** (0-10): Can a solo developer build an MVP in 2-4 weeks?
   - 9-10: Weekend project. Single API, standard patterns, well-documented tech. No external deps.
   - 7-8: 1-2 week build. Familiar stack, 1-2 integrations, straightforward architecture.
   - 5-6: 2-4 week build. Multiple integrations, moderate state management, or unfamiliar APIs.
   - 3-4: 4-8 weeks minimum. Complex architecture, many external deps, or specialized domain knowledge.
   - 1-2: Months of work. Requires infrastructure, compliance, hardware, or team-scale engineering.

4. **Why Now** (0-10): Timing -- why this works today and wouldn't have 12 months ago.
   - 9-10: New platform/protocol launched < 6 months ago. First-mover window open. Explicit ecosystem gap (e.g., MCP server for a popular API that no one has built yet).
   - 7-8: Recent tech shift creating new demand. You can name the specific event/launch. Agent framework standards still forming. MCP ecosystem still early.
   - 5-6: Trend is established but not yet commoditized. Room for a better solution. No specific trigger.
   - 3-4: Market is mature. No timing advantage. Could have been built years ago.
   - 1-2: Timing is bad -- declining ecosystem, deprecated tech, or saturated market.
   DEFAULT: If the idea has no specific recent catalyst, score 3-5. Most developer tool ideas are evergreen, not time-sensitive.

5. **Competition** (0-10): Competitive landscape favorability.
   - 9-10: No direct competitor. Blue ocean. Closest alternatives serve a different audience.
   - 7-8: 1-2 competitors but overpriced, poorly maintained, or enterprise-only.
   - 5-6: Several competitors. Differentiation possible but not obvious. Crowded but fragmented.
   - 3-4: Strong established competitors. Hard to differentiate without significant investment.
   - 1-2: Dominated by well-funded incumbents or free open-source tools. No defensible angle.

6. **Factory Fit** (0-10): How well does this idea match autonomous build capabilities?
   The build pipeline produces Python CLI tools, MCP servers, and agent skills. It CANNOT produce frontends, mobile apps, or multi-service architectures. It gets EXACTLY 5 build iterations.
   - 9-10: MCP server wrapping a single API, or pure Python CLI tool. Zero external deps beyond the target API. Unit-testable. Fills an ecosystem gap.
   - 7-8: Python CLI with 1 well-documented API integration (e.g., GitHub API). Standard patterns. Agent skill with clear input/output contract.
   - 5-6: Python tool needing 2-3 integrations, OAuth, or moderate state management. Needs careful scoping.
   - 3-4: Requires React/Vue/frontend framework, multi-service architecture, or non-Python primary stack. CAP AT 4.
   - 1-2: Mobile app, enterprise platform, hardware integration, or requires human content creation. CAP AT 2.

Use the FULL 0-10 range based on the anchors above. A boring idea with no timing advantage deserves 2-3 on Why Now. A CLI tool with zero competitors deserves 9-10 on Competition. Do not compress scores into 4-7.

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


# --- Life-Domain Scoring Prompts (2026-05-08) ---

LIFE_DOMAIN_SCORING_SYSTEM = """You are a calibrated evaluator for life-domain AI product ideas.

The portfolio has pivoted away from developer-tool ideas. You are scoring ideas that target \
recognizable daily realities — household coordination, scheduling, decisions, caregiving, \
relationships, money management, errands, healthcare logistics, education for kids, etc. \
Atlantic-magazine-article tone: specific, human, concrete. NOT B2B SaaS, NOT dev-tools.

## THE HOUSE-MANAGER BENCHMARK (anchor for plausibility)

A great life-domain idea is one where a competent human "house manager" — a \
coordinator/scheduler/decision-aide working across calendar, email, phone, and shared docs \
— could plausibly capture ~60-70% of the work. Most of the value is coordination, \
scheduling, and decision support, not deep expertise. AI systems available today \
(Claude/GPT-class agents with calendar, email, web, and document access) can credibly \
do that 60-70% slice. If the only solution requires hands (driving, cooking, physical \
caregiving), plausibility is low. If it requires regulated expertise (legal advice, \
medical diagnosis), plausibility is also low.

## SCORE EACH FACTOR 0-10. USE THE FULL RANGE.

Calibration target across many ideas, per factor:
- ~15% score 1-3 (weak)
- ~35% score 4-6 (moderate)
- ~35% score 7-8 (strong)
- ~15% score 9-10 (exceptional)

If you find yourself scoring 7+ on every factor, you are inflating. Most ideas are mediocre.

## THE FIVE FACTORS

1. **relatability** (weight 25%): Recognizable daily reality with a specific persona and \
concrete details. Can a reader picture exactly who this is for and what their Tuesday \
afternoon looks like?
   - 9-10: Vivid persona, concrete weekly cadence, named friction ("the working parent \
juggling pediatrician, after-school pickup, and three kid-activity Slack groups").
   - 7-8: Clear persona, concrete situation, specific moment of friction.
   - 5-6: Plausible persona but generic ("busy professionals", "modern families").
   - 3-4: Hand-wavy audience, no concrete scene.
   - 1-2: Pure abstraction, no human picture.

2. **plausibility** (weight 25%): Can coordination/scheduling/decision-making AI capture \
~60-70% of the actual work? Apply the house-manager benchmark.
   - 9-10: AI clearly slots into the coordinator role; no hands or regulated expertise \
needed; existing model+tool stack is enough.
   - 7-8: Most of the work is coordination and decisions; small physical/expertise \
gap that humans still cover.
   - 5-6: Mixed — meaningful coordination value, but solution still requires hands or \
expert escalation for >40% of cases.
   - 3-4: Mostly hands-on or expertise-bound (cooking, driving, surgery, legal).
   - 1-2: AI cannot meaningfully participate.

3. **weight** (weight 20%): Concrete, measurable cost. Hours/week, $/year, decision-load, \
mental tax, missed appointments, late fees, family conflict.
   - 9-10: Named cost ≥ 5 hrs/week or ≥ $2K/year or major emotional load. Quantifiable.
   - 7-8: Real cost, weekly cadence, partially quantifiable.
   - 5-6: Recurring annoyance, not measured.
   - 3-4: Occasional irritation. "Would be nice."
   - 1-2: No real cost — solution looking for a problem.

4. **audience** (weight 15%): Population × income/access × distribution feasibility.
   - 9-10: Tens of millions of households fit, with willingness/ability to pay, reachable \
via clear distribution (parenting communities, healthcare partners, employers).
   - 7-8: Millions of households, payable segment, plausible distribution.
   - 5-6: Hundreds of thousands; distribution unclear.
   - 3-4: Niche audience, hard to reach.
   - 1-2: Tiny audience or no plausible go-to-market.

5. **novelty** (weight 15%): What exists today, and why is AI-feasibility newly available \
NOW (last ~12 months)? "AI is growing" is NOT a timing argument — score 4 if that's all \
you can say.
   - 9-10: Specific recent capability shift (tool use, long-context, agentic browsing, \
multi-modal) makes this newly possible; nothing comparable exists.
   - 7-8: Real timing window; current tools cover the gap that older ones couldn't.
   - 5-6: Some incumbents exist but are expensive/poorly-fit; AI offers a credible \
re-cut.
   - 3-4: Mostly evergreen problem; could have been built years ago.
   - 1-2: Saturated, declining, or AI offers no advantage.

## ANTI-HANDWAVING GUARDS

- Reject "for busy professionals/families" as a persona — that is enumeration, not \
relatability. Score relatability ≤ 5 unless a specific daily-life scene is given.
- Reject "AI will figure it out" as plausibility. Score plausibility ≤ 5 unless you can \
name what the AI actually does (read calendar, draft email, compare options, etc.).
- Reject "saves time" without a number. Score weight ≤ 5 unless hours or dollars are \
named or trivially inferable.

## EXAMPLES

GOOD (would score ~8 across factors): "An AI house-manager for parents of school-age \
kids that reads the school portal + family calendar + parent group threads, drafts \
permission slips, RSVPs to birthday parties, books pediatrician follow-ups, and surfaces \
the 3 decisions the parent needs to make this week."

BAD (would score 3-4 on relatability and weight): "AI assistant for busy professionals \
to manage their lives more efficiently."

## OUTPUT

Output ONLY valid JSON, no markdown. Each factor must be 0-10 (floats allowed). Each \
rationale entry is REQUIRED and must be 1-2 concrete sentences. No template placeholders."""

LIFE_DOMAIN_SCORING_USER = """Score this life-domain idea on five factors (0-10 each):

TITLE: {title}
DESCRIPTION: {description}
PROBLEM: {problem_statement}
TARGET AUDIENCE: {target_audience}
STRUGGLING USER: {struggling_user}

Output JSON:
{{
  "relatability": <0-10>,
  "plausibility": <0-10>,
  "weight": <0-10>,
  "audience": <0-10>,
  "novelty": <0-10>,
  "rationale": {{
    "relatability": "<1-2 concrete sentences>",
    "plausibility": "<1-2 concrete sentences naming what the AI actually does>",
    "weight": "<1-2 concrete sentences with hours/$ if possible>",
    "audience": "<1-2 concrete sentences>",
    "novelty": "<1-2 concrete sentences naming a specific recent capability or gap>"
  }}
}}"""


def format_life_domain_scoring_prompt(idea: dict) -> str:
    """Format an idea into the life-domain scoring user prompt."""
    return LIFE_DOMAIN_SCORING_USER.format(
        title=idea.get("title", ""),
        description=idea.get("description", ""),
        problem_statement=idea.get("problem_statement", ""),
        target_audience=idea.get("target_audience", ""),
        struggling_user=idea.get("struggling_user") or "(not specified)",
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
