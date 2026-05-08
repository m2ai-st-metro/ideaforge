"""IdeaForge CLI - Typer application."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from ideaforge.config import DATA_DIR, HN_SEARCH_QUERIES, get_db_path
from ideaforge.db import (
    get_connection,
    get_pipeline_status,
    get_unscored_ideas,
    init_db,
    insert_signals,
    migrate_add_classification,
)
from ideaforge.harvester import harvest
from ideaforge.source_tracker import (
    get_source_metrics,
    refresh_source_metrics,
    update_all_source_stats,
)

app = typer.Typer(name="ideaforge", help="Automated startup idea discovery from Hacker News signals.")
console = Console()


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _log_run(**step_counts: int | float) -> None:
    """Append a JSON line to data/runs.log with pipeline run metadata."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / "runs.log"
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **step_counts,
    }
    with open(log_path, "a") as f:
        f.write(json.dumps(entry) + "\n")


@app.command()
def init() -> None:
    """Initialize the IdeaForge database."""
    db_path = get_db_path()
    init_db(db_path)
    console.print(f"[green]Database initialized at {db_path}[/green]")


@app.command(name="harvest")
def harvest_cmd(
    query: Optional[str] = typer.Option(None, "--query", "-q", help="Single search query"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Harvest signals from Hacker News."""
    _setup_logging(verbose)
    db_path = get_db_path()

    queries = [query] if query else HN_SEARCH_QUERIES
    console.print(f"[bold]Harvesting from {len(queries)} HN search queries...[/bold]")

    signals = harvest(queries=queries)
    console.print(f"Found [cyan]{len(signals)}[/cyan] signals")

    if dry_run:
        for sig in signals[:10]:
            console.print(f"  [{sig.signal_type.value}] {sig.title[:80]}")
        if len(signals) > 10:
            console.print(f"  ... and {len(signals) - 10} more")
        console.print("[yellow]Dry run — nothing saved[/yellow]")
        return

    conn = get_connection(db_path)
    try:
        inserted = insert_signals(conn, signals)
        console.print(f"[green]Inserted {inserted} new signals ({len(signals) - inserted} dupes skipped)[/green]")
    finally:
        conn.close()



@app.command()
def synthesize(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Synthesize product ideas from unprocessed signals."""
    _setup_logging(verbose)
    from ideaforge.synthesizer import run_synthesis

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        count = run_synthesis(conn, dry_run=dry_run)
        if dry_run:
            console.print(f"[yellow]Dry run — would process signals into ideas[/yellow]")
        else:
            console.print(f"[green]Synthesized {count} new ideas[/green]")
    finally:
        conn.close()


@app.command()
def classify(
    idea_id: Optional[int] = typer.Option(None, "--id", help="Classify a specific idea"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving"),
    force: bool = typer.Option(False, "--force", help="Re-classify already-classified ideas"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Classify scored ideas into artifact types (tool/agent/product/dismiss)."""
    _setup_logging(verbose)
    from ideaforge.classifier import run_classification

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        migrate_add_classification(conn)
        count = run_classification(conn, idea_id=idea_id, dry_run=dry_run, force=force)
        if dry_run:
            console.print(f"[yellow]Dry run — would classify {count} ideas[/yellow]")
        else:
            action = "Re-classified" if force else "Classified"
            console.print(f"[green]{action} {count} ideas[/green]")
    finally:
        conn.close()


@app.command()
def score(
    idea_id: Optional[int] = typer.Option(None, "--id", help="Score a specific idea"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving"),
    rubric: Optional[str] = typer.Option(
        None, "--rubric",
        help="Force a specific rubric: 'tech' or 'life_domain'. "
             "Default: dispatch per-row by ideas.scoring_rubric.",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Score unscored ideas. Routes per-row by ideas.scoring_rubric.

    Tech rubric (legacy): opportunity / problem / feasibility / why_now /
    competition / factory_fit (6 dims, scorer.py).

    Life-domain rubric (2026-05-08): relatability / plausibility / weight /
    audience / novelty (5 factors, life_domain_scorer.py).
    """
    _setup_logging(verbose)
    from ideaforge.life_domain_scorer import run_life_domain_scoring
    from ideaforge.scorer import run_scoring

    if rubric is not None and rubric not in ("tech", "life_domain"):
        console.print(f"[red]Unknown rubric '{rubric}'. Use 'tech' or 'life_domain'.[/red]")
        raise typer.Exit(1)

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        tech_count = 0
        life_count = 0

        if rubric == "tech":
            tech_count = run_scoring(conn, idea_id=idea_id, dry_run=dry_run)
        elif rubric == "life_domain":
            life_results = run_life_domain_scoring(
                conn=conn, idea_id=idea_id, dry_run=dry_run,
            )
            life_count = len(life_results)
        else:
            # Auto-dispatch: route per-row by scoring_rubric.
            if idea_id is not None:
                row = conn.execute(
                    "SELECT scoring_rubric FROM ideas WHERE id = ?", (idea_id,),
                ).fetchone()
                if row is None:
                    console.print(f"[red]Idea #{idea_id} not found[/red]")
                    raise typer.Exit(1)
                row_rubric = (row["scoring_rubric"] if "scoring_rubric" in row.keys()
                              else None) or "tech"
                if row_rubric == "life_domain":
                    life_count = len(run_life_domain_scoring(
                        conn=conn, idea_id=idea_id, dry_run=dry_run,
                    ))
                else:
                    tech_count = run_scoring(conn, idea_id=idea_id, dry_run=dry_run)
            else:
                # Bulk: run both branches; each filters its own rubric.
                tech_count = run_scoring(conn, dry_run=dry_run)
                life_count = len(run_life_domain_scoring(
                    conn=conn, dry_run=dry_run,
                ))

        if dry_run:
            console.print(
                f"[yellow]Dry run — would score {tech_count} tech ideas, "
                f"{life_count} life-domain ideas[/yellow]"
            )
        else:
            console.print(
                f"[green]Scored {tech_count} tech ideas, "
                f"{life_count} life-domain ideas[/green]"
            )
    finally:
        conn.close()


@app.command()
def run(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview all steps without saving"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Run full pipeline: harvest + synthesize + score + classify."""
    _setup_logging(verbose)
    from ideaforge.classifier import run_classification
    from ideaforge.scorer import run_scoring
    from ideaforge.synthesizer import run_synthesis

    db_path = get_db_path()
    start_time = time.monotonic()
    inserted = 0

    # Step 1: Harvest
    console.print("[bold]Step 1/4: Harvesting signals...[/bold]")
    signals = harvest()
    console.print(f"  Found {len(signals)} signals")

    conn = get_connection(db_path)
    try:
        migrate_add_classification(conn)

        if not dry_run:
            inserted = insert_signals(conn, signals)
            console.print(f"  Inserted {inserted} new signals")

        # Step 2: Synthesize
        console.print("[bold]Step 2/4: Synthesizing ideas...[/bold]")
        idea_count = run_synthesis(conn, dry_run=dry_run)
        console.print(f"  Created {idea_count} new ideas")

        # Step 3: Score
        console.print("[bold]Step 3/4: Scoring ideas...[/bold]")
        scored_count = run_scoring(conn, dry_run=dry_run)
        console.print(f"  Scored {scored_count} ideas")

        # Step 4: Classify
        console.print("[bold]Step 4/4: Classifying ideas...[/bold]")
        classified_count = run_classification(conn, dry_run=dry_run)
        console.print(f"  Classified {classified_count} ideas")

        # Step 5: Refresh source metrics + deprioritization decisions
        if not dry_run:
            console.print("[bold]Refreshing source metrics...[/bold]")
            refresh_source_metrics(str(db_path))
            depri_decisions = update_all_source_stats(str(db_path))
            depri_count = sum(1 for d in depri_decisions if d["is_deprioritized"])
            console.print(f"  Source metrics updated ({depri_count} sources deprioritized)")

        # Step 6: Tune scoring weights (L5 B3 - no-ops if < 30 outcomes)
        if not dry_run:
            from ideaforge.weight_tuner import tune_weights as _tune
            new_weights = _tune(str(db_path))
            if new_weights:
                console.print(f"  [bold green]Scoring weights tuned:[/bold green] {new_weights}")
            else:
                console.print("  Scoring weights: no adjustment needed")

        console.print("[green bold]Pipeline complete![/green bold]")

        # Log run metadata
        if not dry_run:
            _log_run(
                duration=time.monotonic() - start_time,
                signals_found=len(signals),
                signals_inserted=inserted,
                ideas_synthesized=idea_count,
                ideas_scored=scored_count,
                ideas_classified=classified_count,
            )
    finally:
        conn.close()


@app.command()
def status(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show more detail"),
) -> None:
    """Show pipeline status summary."""
    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        ps = get_pipeline_status(conn)
    finally:
        conn.close()

    table = Table(title="IdeaForge Pipeline Status")
    table.add_column("Metric", style="cyan")
    table.add_column("Count", justify="right")

    table.add_row("Total Signals", str(ps.total_signals))
    table.add_row("  Unprocessed", str(ps.unprocessed_signals))
    table.add_row("  Processed", str(ps.processed_signals))
    table.add_row("Total Ideas", str(ps.total_ideas))
    table.add_row("  Unscored", str(ps.unscored_ideas))
    table.add_row("  Scored", str(ps.scored_ideas))
    table.add_row("  Classified", str(ps.classified_ideas))
    table.add_row("  Dismissed", str(ps.dismissed_ideas))
    table.add_row("  Exported", str(ps.exported_ideas))
    console.print(table)

    if ps.classified_by_type:
        console.print()
        type_table = Table(title="Classification Breakdown")
        type_table.add_column("Artifact Type", style="cyan")
        type_table.add_column("Count", justify="right")
        for atype, count in sorted(ps.classified_by_type.items()):
            type_table.add_row(atype.upper(), str(count))
        console.print(type_table)

    if ps.top_ideas:
        console.print()
        ideas_table = Table(title="Top Ideas by Score")
        ideas_table.add_column("#", justify="right", style="dim")
        ideas_table.add_column("Title")
        ideas_table.add_column("Score", justify="right", style="green")
        ideas_table.add_column("Type", style="magenta")
        ideas_table.add_column("Signals", justify="right")
        ideas_table.add_column("Status")

        for idea in ps.top_ideas:
            ideas_table.add_row(
                str(idea.id),
                idea.title[:50],
                f"{idea.weighted_score:.1f}" if idea.weighted_score else "-",
                idea.artifact_type.value if idea.artifact_type else "-",
                str(idea.signal_count),
                idea.status.value,
            )
        console.print(ideas_table)


@app.command(name="source-stats")
def source_stats(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Show per-source performance metrics."""
    _setup_logging(verbose)
    db_path = get_db_path()

    console.print("[bold]Refreshing source metrics...[/bold]")
    refresh_source_metrics(str(db_path))

    metrics = get_source_metrics(str(db_path))
    if not metrics:
        console.print("[yellow]No source metrics available yet[/yellow]")
        return

    table = Table(title="Source Performance Metrics")
    table.add_column("Source", style="cyan")
    table.add_column("Ideas", justify="right")
    table.add_column("Scored", justify="right")
    table.add_column("Classified", justify="right")
    table.add_column("Dismissed", justify="right")
    table.add_column("Exported", justify="right")
    table.add_column("Avg Score", justify="right", style="green")
    table.add_column("Approval %", justify="right", style="magenta")

    for m in metrics:
        avg = f"{m['avg_weighted_score']:.1f}" if m["avg_weighted_score"] is not None else "-"
        rate = f"{m['approval_rate'] * 100:.0f}%" if m["approval_rate"] is not None else "-"
        table.add_row(
            m["source"],
            str(m["idea_count"]),
            str(m["scored_count"]),
            str(m["classified_count"]),
            str(m["dismissed_count"]),
            str(m["exported_count"]),
            avg,
            rate,
        )

    console.print(table)

    # Show hit-rate and deprioritization status
    console.print()
    console.print("[bold]Updating hit-rate stats...[/bold]")
    decisions = update_all_source_stats(str(db_path))

    if decisions:
        hr_table = Table(title="Source Hit-Rate & Deprioritization")
        hr_table.add_column("Source", style="cyan")
        hr_table.add_column("Terminal Ideas", justify="right")
        hr_table.add_column("Hit Rate", justify="right", style="green")
        hr_table.add_column("Status", style="magenta")

        for d in sorted(decisions, key=lambda x: x["hit_rate"], reverse=True):
            terminal = d["classified_ideas"] + d["dismissed_ideas"]
            status_str = "[red]DEPRIORITIZED[/red]" if d["is_deprioritized"] else "active"
            hr_table.add_row(
                d["source"],
                str(terminal),
                f"{d['hit_rate'] * 100:.1f}%",
                status_str,
            )

        console.print(hr_table)


@app.command(name="tune-weights")
def tune_weights_cmd(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Tune scoring weights based on build outcome correlations (L5 B3)."""
    _setup_logging(verbose)
    from ideaforge.config import SCORE_WEIGHTS as STATIC_WEIGHTS
    from ideaforge.weight_tuner import (
        compute_dimension_correlations,
        get_active_weights,
        tune_weights as _tune,
    )

    db_path = get_db_path()

    console.print("[bold]Current weights:[/bold]")
    current = get_active_weights(str(db_path))
    for dim, w in sorted(current.items()):
        default = STATIC_WEIGHTS.get(dim, 0)
        marker = " (static default)" if abs(w - default) < 0.001 else " (tuned)"
        console.print(f"  {dim}: {w:.4f}{marker}")

    console.print("\n[bold]Dimension correlations with build outcomes:[/bold]")
    correlations = compute_dimension_correlations(str(db_path))
    for dim, corr in sorted(correlations.items(), key=lambda x: abs(x[1]), reverse=True):
        color = "green" if corr > 0 else "red" if corr < 0 else "white"
        console.print(f"  {dim}: [{color}]{corr:+.4f}[/{color}]")

    console.print("\n[bold]Tuning weights...[/bold]")
    new_weights = _tune(str(db_path))
    if new_weights:
        console.print("[green bold]Weights updated:[/green bold]")
        for dim, w in sorted(new_weights.items()):
            console.print(f"  {dim}: {w:.4f}")
    else:
        console.print(
            "[yellow]No adjustment applied (insufficient data or no improvement)[/yellow]"
        )


@app.command(name="reality-check")
def reality_check_cmd(
    idea: str = typer.Argument(..., help="Idea description to check against market reality"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Run a standalone reality check against the idea-reality-mcp API."""
    _setup_logging(verbose)
    from ideaforge.reality_check import check_idea_reality

    console.print(f"[bold]Checking market reality for:[/bold] {idea}")
    console.print("[dim]This may take up to 60s on first call (Render cold start)...[/dim]")

    result = check_idea_reality(title=idea, description="")
    if result is None:
        console.print("[red]Reality check failed — API may be unavailable[/red]")
        raise typer.Exit(1)

    console.print()
    signal_val = result.get("reality_signal", "?")
    console.print(f"[bold green]Reality Signal:[/bold green] {signal_val}/100")
    dup_val = result.get("duplicate_likelihood", "?")
    console.print(f"[bold]Duplicate Likelihood:[/bold] {dup_val}")
    trend_val = result.get("trend", "?")
    console.print(f"[bold]Trend:[/bold] {trend_val}")

    sub_scores = result.get("sub_scores", {})
    if sub_scores:
        console.print("\n[bold]Sub-scores:[/bold]")
        for key, val in sub_scores.items():
            if val is not None:
                label = key.replace("_", " ").title()
                console.print(f"  {label}: {val}/100")

    similars = result.get("top_similars", [])
    if similars:
        console.print("\n[bold]Top Competitors:[/bold]")
        for proj in similars[:5]:
            name = proj.get("name", "unknown")
            stars = proj.get("stars", 0)
            desc = proj.get("description", "")[:80]
            console.print(f"  [cyan]{name}[/cyan] ({stars} stars) — {desc}")

    pivots = result.get("pivot_hints", [])
    if pivots:
        console.print("\n[bold]Pivot Suggestions:[/bold]")
        for hint in pivots[:3]:
            console.print(f"  - {hint}")

    console.print(f"\n[dim]Checked at: {result.get('meta', {}).get('checked_at', '?')}[/dim]")


@app.command()
def export(
    idea_id: Optional[int] = typer.Argument(None, help="ID of the idea to export"),
    all_ideas: bool = typer.Option(False, "--all", help="Export all classified ideas"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Export idea(s) to ultra-magnus caught_ideas.db."""
    _setup_logging(verbose)
    from ideaforge.db import get_classified_ideas
    from ideaforge.exporter import export_idea

    if not idea_id and not all_ideas:
        console.print("[red]Provide an idea ID or use --all[/red]")
        raise typer.Exit(1)

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        if all_ideas:
            ideas = get_classified_ideas(conn)
            if not ideas:
                console.print("[yellow]No classified ideas to export[/yellow]")
                return
            exported = 0
            for idea in ideas:
                try:
                    um_id = export_idea(conn, idea.id)  # type: ignore[arg-type]
                    console.print(f"  [green]#{idea.id} {idea.title[:40]} → UM #{um_id}[/green]")
                    exported += 1
                except ValueError as e:
                    console.print(f"  [dim]#{idea.id} skipped: {e}[/dim]")
            console.print(f"[green bold]Exported {exported}/{len(ideas)} ideas to ultra-magnus[/green bold]")
        else:
            export_idea(conn, idea_id)  # type: ignore[arg-type]
            console.print(f"[green]Idea #{idea_id} exported to ultra-magnus[/green]")
    finally:
        conn.close()


if __name__ == "__main__":
    app()
