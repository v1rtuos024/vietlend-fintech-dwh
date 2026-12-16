"""Executes the Advanced SQL Analytics Library and exports structured summaries."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER, utc_now_iso


def run_analytics_suite(
    conn: sqlite3.Connection,
    sql_dir: Path,
    export_path: Path | None = None,
) -> dict[str, Any]:
    """Run all SQL scripts under sql/analytics/ and return columns + rows per query."""
    analytics_dir = sql_dir / "analytics"
    results: dict[str, Any] = {"generated_at": utc_now_iso(), "queries": {}}

    for sql_file in sorted(analytics_dir.glob("*.sql")):
        query_name = sql_file.stem
        sql_text = sql_file.read_text(encoding="utf-8")
        cur = conn.execute(sql_text)
        columns = [desc[0] for desc in cur.description] if cur.description else []
        rows = [dict(zip(columns, row)) for row in cur.fetchall()]
        results["queries"][query_name] = {
            "file": sql_file.name,
            "row_count": len(rows),
            "columns": columns,
            "rows": rows,
        }
        LOGGER.info("Analytics query %-35s -> %d rows", query_name, len(rows))

    if export_path is not None:
        export_path.parent.mkdir(parents=True, exist_ok=True)
        export_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    return results
