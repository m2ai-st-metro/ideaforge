"""IdeaForge CLI - Typer application."""

from __future__ import annotations

import logging
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from ideaforge.config import HN_SEARCH_QUERIES, get_db_path
from ideaforge.db import (
    get_connection,
    get_pipeline_status,
    get_unscored_ideas,
    init_db,
    insert_signals,
)
from ideaforge.harvester import harvest

app = typer.Typer(name="ideaforge", help="Automated startup idea discovery from Hacker News signals.")
console = Console()


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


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
def score(
    idea_id: Optional[int] = typer.Option(None, "--id", help="Score a specific idea"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without saving"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Score unscored ideas on 5 dimensions."""
    _setup_logging(verbose)
    from ideaforge.scorer import run_scoring

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        count = run_scoring(conn, idea_id=idea_id, dry_run=dry_run)
        if dry_run:
            console.print(f"[yellow]Dry run — would score {count} ideas[/yellow]")
        else:
            console.print(f"[green]Scored {count} ideas[/green]")
    finally:
        conn.close()


@app.command()
def run(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview all steps without saving"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Run full pipeline: harvest + synthesize + score."""
    _setup_logging(verbose)
    from ideaforge.scorer import run_scoring
    from ideaforge.synthesizer import run_synthesis

    db_path = get_db_path()

    # Step 1: Harvest
    console.print("[bold]Step 1/3: Harvesting signals...[/bold]")
    signals = harvest()
    console.print(f"  Found {len(signals)} signals")

    conn = get_connection(db_path)
    try:
        if not dry_run:
            inserted = insert_signals(conn, signals)
            console.print(f"  Inserted {inserted} new signals")

        # Step 2: Synthesize
        console.print("[bold]Step 2/3: Synthesizing ideas...[/bold]")
        idea_count = run_synthesis(conn, dry_run=dry_run)
        console.print(f"  Created {idea_count} new ideas")

        # Step 3: Score
        console.print("[bold]Step 3/3: Scoring ideas...[/bold]")
        scored_count = run_scoring(conn, dry_run=dry_run)
        console.print(f"  Scored {scored_count} ideas")

        console.print("[green bold]Pipeline complete![/green bold]")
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
    table.add_row("  Exported", str(ps.exported_ideas))
    console.print(table)

    if ps.top_ideas:
        console.print()
        ideas_table = Table(title="Top Ideas by Score")
        ideas_table.add_column("#", justify="right", style="dim")
        ideas_table.add_column("Title")
        ideas_table.add_column("Score", justify="right", style="green")
        ideas_table.add_column("Signals", justify="right")
        ideas_table.add_column("Status")

        for idea in ps.top_ideas:
            ideas_table.add_row(
                str(idea.id),
                idea.title[:50],
                f"{idea.weighted_score:.1f}" if idea.weighted_score else "-",
                str(idea.signal_count),
                idea.status.value,
            )
        console.print(ideas_table)


@app.command()
def export(
    idea_id: int = typer.Argument(..., help="ID of the idea to export"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    """Export an idea to ultra-magnus caught_ideas.db."""
    _setup_logging(verbose)
    from ideaforge.exporter import export_idea

    db_path = get_db_path()
    conn = get_connection(db_path)
    try:
        export_idea(conn, idea_id)
        console.print(f"[green]Idea #{idea_id} exported to ultra-magnus[/green]")
    finally:
        conn.close()


if __name__ == "__main__":
    app()
