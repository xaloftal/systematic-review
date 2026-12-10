"""Configuration and environment variable loader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Union

from dotenv import load_dotenv

from .models import ReviewConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.json"


def load_env(env_path: Union[str, Path, None] = None) -> None:
    """Loads API keys and settings from .env if present."""
    target = Path(env_path) if env_path else (PROJECT_ROOT / ".env")
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)
    else:
        load_dotenv(override=False)


def load_config(config_path: Union[str, Path, None] = None) -> ReviewConfig:
    """Loads and validates the JSON configuration file."""
    load_env()
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        example_path = DEFAULT_CONFIG_PATH.with_name("config.example.json")
        raise FileNotFoundError(
            f"Configuration file not found: {path}. "
            f"Copy '{example_path}' to '{DEFAULT_CONFIG_PATH}' and edit your settings."
        )
    with path.open("r", encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)
    return ReviewConfig(raw=data)


def save_config(config: Union[ReviewConfig, Dict[str, Any]], config_path: Union[str, Path, None] = None) -> Path:
    """Persists updated configuration back to JSON."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    raw = config.raw if isinstance(config, ReviewConfig) else config
    with path.open("w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
    return path
