"""Configuration and path helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "pipeline_config.json"


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load pipeline JSON configuration and attach resolved absolute paths."""
    path = config_path or DEFAULT_CONFIG_PATH
    with path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    paths = cfg.get("paths", {})
    cfg["resolved_paths"] = {
        "project_root": PROJECT_ROOT,
        "raw_dir": PROJECT_ROOT / paths.get("raw_dir", "data/raw"),
        "db_path": PROJECT_ROOT / paths.get("db_path", "data/warehouse/vietlend_dwh.db"),
        "reports_dir": PROJECT_ROOT / paths.get("reports_dir", "reports"),
        "logs_dir": PROJECT_ROOT / paths.get("logs_dir", "logs"),
        "sql_dir": PROJECT_ROOT / "sql",
    }
    return cfg
