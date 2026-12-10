"""Automated Systematic Literature Review package (`src`)."""

from .aux_files.config_loader import DEFAULT_CONFIG_PATH, PROJECT_ROOT, load_config, save_config
from .aux_files.models import PaperRecord, PrismaStats, ReviewConfig
from .aux_files.pipeline import run_full_pipeline
from .aux_files.prisma_plot import generate_prisma_diagram
from .aux_files.screening import (
    export_results,
    query_to_folder_name,
    records_to_dataframes,
    run_prisma_screening,
)
from .crawlers import SOURCE_DISPLAY_NAMES, crawl_all_sources

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "PROJECT_ROOT",
    "SOURCE_DISPLAY_NAMES",
    "PaperRecord",
    "PrismaStats",
    "ReviewConfig",
    "crawl_all_sources",
    "export_results",
    "generate_prisma_diagram",
    "load_config",
    "query_to_folder_name",
    "records_to_dataframes",
    "run_full_pipeline",
    "run_prisma_screening",
    "save_config",
]
