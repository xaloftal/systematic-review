"""Automated Systematic Literature Review auxiliary package (PRISMA)."""

from .config_loader import DEFAULT_CONFIG_PATH, PROJECT_ROOT, load_config, save_config
from .models import PaperRecord, PrismaStats, ReviewConfig

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "PROJECT_ROOT",
    "load_config",
    "save_config",
    "PaperRecord",
    "PrismaStats",
    "ReviewConfig",
]
