"""End-to-end orchestration of the PRISMA systematic review pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Union

import pandas as pd

from ..crawlers import crawl_all_sources
from .config_loader import DEFAULT_CONFIG_PATH, PROJECT_ROOT, load_config
from .models import PaperRecord, PrismaStats, ReviewConfig
from .prisma_plot import generate_prisma_diagram
from .screening import export_results, records_to_dataframes, run_prisma_screening


@dataclass
class PipelineResult:
    config: ReviewConfig
    search_query: str
    all_records: List[PaperRecord]
    included_records: List[PaperRecord]
    all_papers_df: pd.DataFrame
    included_df: pd.DataFrame
    stats: PrismaStats
    paths: Dict[str, Path]


def run_full_pipeline(
    config_or_path: Union[ReviewConfig, str, Path, None] = None,
    *,
    query_override: Optional[str] = None,
    max_results_override: Optional[int] = None,
    progress_callback: Optional[Callable[[str, int], None]] = None,
) -> PipelineResult:
    """Executes Search Query -> Crawling -> PRISMA Screening -> Per-Paper & Included CSVs -> Diagram."""
    if isinstance(config_or_path, ReviewConfig):
        cfg = config_or_path
    else:
        cfg = load_config(config_or_path or DEFAULT_CONFIG_PATH)

    if query_override is not None and query_override.strip():
        cfg.raw["search_query"] = query_override.strip()

    if max_results_override is not None:
        cfg.sources_config["max_results_per_source"] = int(max_results_override)

    query = cfg.search_query
    if not query:
        raise ValueError("`search_query` is empty. Set `search_query` in src/config/config.json or pass --query.")

    # 1. Multi-Source Crawling
    all_records, source_counts = crawl_all_sources(
        search_query=query,
        sources_config=cfg.sources_config,
        additional_queries=cfg.additional_queries,
        progress_callback=progress_callback,
    )

    # 2. PRISMA Deduplication, Screening & Eligibility
    included_records, stats = run_prisma_screening(
        records=all_records,
        source_counts=source_counts,
        screening_cfg=cfg.screening_criteria,
        eligibility_cfg=cfg.eligibility_criteria,
        dedup_cfg=cfg.deduplication_config,
    )

    # 3. DataFrames & CSV/JSON Export
    all_df, inc_df = records_to_dataframes(all_records, included_records)
    paths = export_results(
        all_records=all_records,
        included_records=included_records,
        stats=stats,
        search_query=query,
        output_cfg=cfg.output_config,
        base_dir=PROJECT_ROOT,
        additional_queries=cfg.additional_queries,
    )

    # 4. PRISMA Flow Diagram
    diagram_name = str(cfg.output_config.get("prisma_diagram", "prisma_flow_diagram.png"))
    diagram_path = generate_prisma_diagram(stats=stats, output_path=paths["output_dir"] / diagram_name)
    paths["prisma_diagram"] = diagram_path

    return PipelineResult(
        config=cfg,
        search_query=query,
        all_records=all_records,
        included_records=included_records,
        all_papers_df=all_df,
        included_df=inc_df,
        stats=stats,
        paths=paths,
    )
