#!/usr/bin/env python3
"""Generate IdeaForge HTML report.

Reads pipeline status and classified ideas from the IdeaForge database
and generates a self-contained HTML report with inline CSS (dark theme).

Usage:
    .venv/bin/python scripts/generate_report.py
    .venv/bin/python scripts/generate_report.py --output /tmp/report.html
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add project root to path so we can import ideaforge
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ideaforge.db import get_classified_ideas, get_connection, get_pipeline_status
from ideaforge.models import ArtifactType

DEFAULT_DB = PROJECT_ROOT / "data" / "ideaforge.db"
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "report.html"

# Badge colors per artifact type
TYPE_COLORS = {
    "product": "#6366f1",
    "agent": "#f59e0b",
    "tool": "#10b981",
    "dismiss": "#64748b",
}


def score_bar_color(score: float) -> str:
    """Return bar color based on score value."""
    if score >= 7.0:
        return "#10b981"
    elif score >= 5.0:
        return "#f59e0b"
    return "#ef4444"


def render_score_bar(label: str, score: float) -> str:
    """Render a single score dimension bar."""
    pct = score * 10
    color = score_bar_color(score)
    return f"""        <div class="dim-row">
            <span class="dim-label">{label}</span>
            <span class="dim-score">{score:.1f}</span>
            <div class="score-bar"><div class="score-fill" style="width:{pct:.1f}%;background:{color}"></div></div>
        </div>"""


def render_idea_card(idea) -> str:
    """Render a single idea card HTML."""
    atype = idea.artifact_type.value if idea.artifact_type else "unknown"
    color = TYPE_COLORS.get(atype, "#64748b")

    score_bars = "\n".join([
        render_score_bar("Opportunity", idea.opportunity_score or 0),
        render_score_bar("Problem", idea.problem_score or 0),
        render_score_bar("Feasibility", idea.feasibility_score or 0),
        render_score_bar("Why Now", idea.why_now_score or 0),
        render_score_bar("Competition", idea.competition_score or 0),
    ])

    struggling_html = ""
    if idea.struggling_user:
        struggling_html = f'        <div class="struggling"><strong>Struggling user:</strong> {idea.struggling_user}</div>\n'

    confidence_pct = int((idea.route_confidence or 0) * 100)

    return f"""    <div class="idea-card">
        <div class="card-header">
            <div>
                <h2>{idea.title}</h2>
                <p class="description">{idea.description}</p>
            </div>
            <div class="badges">
                <span class="badge" style="background:{color}">{atype.title()}</span>
                <span class="score-badge">{idea.weighted_score:.1f}</span>
            </div>
        </div>
        <div class="problem">
            <strong>Problem:</strong> {idea.problem_statement}
        </div>
        <div class="audience">
            <strong>Target audience:</strong> {idea.target_audience}
        </div>
{struggling_html}        <div class="scores-section">
            <h3>Score Breakdown</h3>
{score_bars}
        </div>
        <div class="meta">
            <span>{idea.signal_count} signal{"s" if idea.signal_count != 1 else ""}</span>
            <span>Confidence: {confidence_pct}%</span>
        </div>
    </div>"""


def generate_html(db_path: Path) -> str:
    """Generate complete HTML report from database."""
    conn = get_connection(db_path)
    try:
        status = get_pipeline_status(conn)
        classified = get_classified_ideas(conn)
    finally:
        conn.close()

    today = datetime.now(timezone.utc).strftime("%B %d, %Y")

    # Summary badges
    type_badges = []
    for atype_str, count in sorted(status.classified_by_type.items()):
        if atype_str == "dismiss":
            continue
        color = TYPE_COLORS.get(atype_str, "#64748b")
        label = atype_str.title()
        type_badges.append(f'<span class="summary-badge" style="background:{color}">{count} {label}{"s" if count != 1 else ""}</span>')
    badges_html = " ".join(type_badges)

    # Idea cards (classified only, sorted by score)
    cards_html = "\n\n".join(render_idea_card(idea) for idea in classified)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>IdeaForge Report — {today}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #0f172a;
    color: #e2e8f0;
    padding: 16px;
    max-width: 680px;
    margin: 0 auto;
  }}
  .header {{
    text-align: center;
    padding: 24px 0 16px;
    border-bottom: 1px solid #1e293b;
    margin-bottom: 20px;
  }}
  .header h1 {{
    font-size: 1.5rem;
    color: #f8fafc;
    margin-bottom: 4px;
  }}
  .header .date {{
    color: #94a3b8;
    font-size: 0.85rem;
  }}
  .stats {{
    display: flex;
    justify-content: center;
    gap: 12px;
    margin: 16px 0;
    flex-wrap: wrap;
  }}
  .stat {{
    background: #1e293b;
    border-radius: 8px;
    padding: 12px 16px;
    text-align: center;
    min-width: 80px;
  }}
  .stat .num {{
    font-size: 1.4rem;
    font-weight: 700;
    color: #f8fafc;
  }}
  .stat .label {{
    font-size: 0.7rem;
    color: #94a3b8;
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }}
  .summary-badges {{
    text-align: center;
    margin-bottom: 20px;
  }}
  .summary-badge {{
    display: inline-block;
    padding: 4px 12px;
    border-radius: 12px;
    font-size: 0.8rem;
    font-weight: 600;
    color: #fff;
    margin: 2px;
  }}
  .idea-card {{
    background: #1e293b;
    border-radius: 12px;
    padding: 20px;
    margin-bottom: 16px;
    border: 1px solid #334155;
  }}
  .card-header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
    margin-bottom: 12px;
  }}
  .card-header h2 {{
    font-size: 1.15rem;
    color: #f8fafc;
    margin-bottom: 4px;
  }}
  .description {{
    color: #94a3b8;
    font-size: 0.85rem;
  }}
  .badges {{
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 4px;
    flex-shrink: 0;
  }}
  .badge {{
    padding: 3px 10px;
    border-radius: 10px;
    font-size: 0.75rem;
    font-weight: 600;
    color: #fff;
    text-transform: uppercase;
  }}
  .score-badge {{
    background: #0f172a;
    border: 2px solid #10b981;
    color: #10b981;
    padding: 2px 8px;
    border-radius: 8px;
    font-size: 0.9rem;
    font-weight: 700;
  }}
  .problem, .audience, .struggling {{
    font-size: 0.85rem;
    color: #cbd5e1;
    margin-bottom: 8px;
    line-height: 1.5;
  }}
  .struggling {{
    background: #172554;
    border-left: 3px solid #3b82f6;
    padding: 8px 12px;
    border-radius: 0 6px 6px 0;
    margin: 10px 0;
  }}
  .scores-section {{
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px solid #334155;
  }}
  .scores-section h3 {{
    font-size: 0.8rem;
    color: #94a3b8;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 8px;
  }}
  .dim-row {{
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;
  }}
  .dim-label {{
    font-size: 0.78rem;
    color: #94a3b8;
    width: 90px;
    flex-shrink: 0;
  }}
  .dim-score {{
    font-size: 0.8rem;
    font-weight: 600;
    color: #e2e8f0;
    width: 28px;
    text-align: right;
    flex-shrink: 0;
  }}
  .score-bar {{
    flex-grow: 1;
    height: 6px;
    background: #0f172a;
    border-radius: 3px;
    overflow: hidden;
  }}
  .score-fill {{
    height: 100%;
    border-radius: 3px;
    transition: width 0.3s;
  }}
  .meta {{
    display: flex;
    justify-content: space-between;
    margin-top: 12px;
    font-size: 0.75rem;
    color: #64748b;
  }}
  .footer {{
    text-align: center;
    padding: 20px 0;
    color: #475569;
    font-size: 0.75rem;
  }}
</style>
</head>
<body>
<div class="header">
    <h1>IdeaForge Report</h1>
    <div class="date">{today}</div>
</div>

<div class="stats">
    <div class="stat"><div class="num">{status.total_signals}</div><div class="label">Signals</div></div>
    <div class="stat"><div class="num">{status.total_ideas}</div><div class="label">Ideas</div></div>
    <div class="stat"><div class="num">{status.classified_ideas}</div><div class="label">Classified</div></div>
    <div class="stat"><div class="num">{status.dismissed_ideas}</div><div class="label">Dismissed</div></div>
</div>

<div class="summary-badges">
    {badges_html}
</div>

{cards_html}

<div class="footer">
    Generated by IdeaForge &middot; Hacker News signals &rarr; Claude analysis
</div>
</body>
</html>"""


def main():
    parser = argparse.ArgumentParser(description="Generate IdeaForge HTML report")
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Database path (default: {DEFAULT_DB})",
    )
    args = parser.parse_args()

    if not args.db.exists():
        print(f"Error: Database not found at {args.db}", file=sys.stderr)
        sys.exit(1)

    html = generate_html(args.db)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html)
    print(f"Report written to {args.output}")


if __name__ == "__main__":
    main()
