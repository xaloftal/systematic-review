"""Command-Line Interface (CLI) for the Automated Systematic Literature Review Pipeline."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .config_loader import DEFAULT_CONFIG_PATH, PROJECT_ROOT, load_config, load_env
from .models import PrismaStats
from .pipeline import run_full_pipeline
from .prisma_plot import generate_prisma_diagram
from .screening import query_to_folder_name

app = typer.Typer(
    name="systematic-review",
    help="Automated Systematic Literature Review CLI (PRISMA).",
    add_completion=False,
)
console = Console()


@app.command("run")
def cmd_run(
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c", help="Path to src/config/config.json"),
    query: Optional[str] = typer.Option(None, "--query", "-q", help="Override search_query from config.json"),
    max_results: Optional[int] = typer.Option(None, "--max-results", "-n", help="Override max_results_per_source"),
) -> None:
    """Run the Search Query -> Crawlers -> PRISMA Screening -> Per-Paper & Included CSVs -> Flow Diagram pipeline."""
    cfg = load_config(config)
    effective_query = query.strip() if (query and query.strip()) else cfg.search_query
    console.print(Panel(effective_query, title="Search Query", border_style="green"))

    def on_source_done(source_name: str, count: int) -> None:
        console.print(f"  [cyan]✓[/cyan] Collected [bold]{count}[/bold] records from [bold]{source_name}[/bold]")

    console.print("[bold]Querying enabled sources...[/bold]")
    result = run_full_pipeline(
        cfg,
        query_override=query,
        max_results_override=max_results,
        progress_callback=on_source_done,
    )

    stats = result.stats
    summary_table = Table(title="PRISMA Pipeline Summary", show_lines=True)
    summary_table.add_column("PRISMA Stage", style="bold magenta")
    summary_table.add_column("Count", justify="right", style="bold")
    summary_table.add_column("Details")

    src_detail = ", ".join(f"{k}: {v}" for k, v in stats.source_counts.items())
    scr_detail = ", ".join(f"{k}: {v}" for k, v in stats.screening_excluded_reasons.items()) or "None"
    elig_detail = ", ".join(f"{k}: {v}" for k, v in stats.eligibility_excluded_reasons.items()) or "None"

    summary_table.add_row("Identification (Total)", str(stats.total_identified), src_detail)
    summary_table.add_row("Duplicates Removed", str(stats.duplicates_removed), "DOI / title deduplication")
    summary_table.add_row("Records Screened", str(stats.records_screened), "")
    summary_table.add_row("Screening Excluded", str(stats.screening_excluded_total), scr_detail)
    summary_table.add_row("Assessed for Eligibility", str(stats.fulltext_assessed), "")
    summary_table.add_row("Eligibility Excluded", str(stats.eligibility_excluded_total), elig_detail)
    summary_table.add_row("Studies Included", f"[green]{stats.studies_included}[/green]", "Exported to CSV")
    console.print(summary_table)

    console.print(f"\n[bold green]Generated Outputs ({result.paths['output_dir']}):[/bold green]")
    console.print(f"  • Every Paper's Result CSV: {result.paths['all_papers_csv']}")
    console.print(f"  • Included Studies CSV:     {result.paths['included_csv']}")
    console.print(f"  • PRISMA Diagram:           {result.paths['prisma_diagram']}")
    console.print(f"  • Summary JSON:             {result.paths['summary_json']}")


@app.command("replot")
def cmd_replot(
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", "-c", help="Path to src/config/config.json"),
    summary_json: Optional[Path] = typer.Option(None, "--summary", "-s", help="Optional explicit path to prisma_summary.json"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Optional explicit output PNG path"),
    show_counts: bool = typer.Option(True, "--counts/--no-counts", help="Show per-reason counts in exclusion boxes"),
) -> None:
    """Regenerate the PRISMA flow diagram PNG for the current query's output folder without re-crawling."""
    if summary_json is None or output is None:
        cfg = load_config(config)
        out_cfg = cfg.output_config
        q_dir = (
            PROJECT_ROOT
            / str(out_cfg.get("directory", "output"))
            / query_to_folder_name(cfg.search_query, str(out_cfg.get("query_folder", "")))
        )
        if summary_json is None:
            summary_json = q_dir / str(out_cfg.get("summary_json", "prisma_summary.json"))
        if output is None:
            output = q_dir / str(out_cfg.get("prisma_diagram", "prisma_flow_diagram.png"))

    if not summary_json.exists():
        console.print(f"[red]Summary file not found: {summary_json}[/red]")
        raise typer.Exit(code=1)
    with summary_json.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    stats = PrismaStats(**payload["prisma"])
    out_path = generate_prisma_diagram(stats, output, show_reason_counts=show_counts)
    console.print(f"[bold green]PRISMA diagram saved to {out_path}[/bold green]")


@app.command("check-keys")
def cmd_check_keys() -> None:
    """Check which publisher API keys are configured in .env and show setup URLs."""
    load_env()
    rows = [
        ("CONTACT_EMAIL", "OpenAlex / Crossref / Entrez polite pool", "Any valid email (no signup)"),
        ("NCBI_API_KEY", "PubMed (10 req/s rate limit boost)", "https://www.ncbi.nlm.nih.gov/account/settings/"),
        ("IEEE_API_KEY", "IEEE Xplore Native Search API", "https://developer.ieee.org/"),
        ("ELSEVIER_API_KEY", "ScienceDirect Native Search API", "https://dev.elsevier.com/"),
    ]
    table = Table(title="API Keys & Credentials Status (.env)", show_lines=True)
    table.add_column("Variable", style="bold cyan")
    table.add_column("Status")
    table.add_column("Purpose")
    table.add_column("Where to Obtain")

    for env_var, purpose, url in rows:
        val = os.getenv(env_var, "").strip()
        is_set = bool(val and val != "your.email@university.edu")
        status = "[bold green]SET[/bold green]" if is_set else "[yellow]NOT SET (using fallback)[/yellow]"
        table.add_row(env_var, status, purpose, url)
    console.print(table)


if __name__ == "__main__":
    app()
