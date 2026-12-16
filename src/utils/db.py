"""Database connection management, schema initialization, hashing, and job audit logging."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

LOGGER = logging.getLogger("vietlend")


def setup_logging(log_file: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure structured console + optional file logging."""
    logger = logging.getLogger("vietlend")
    logger.setLevel(level)
    if not logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        logger.addHandler(ch)
        if log_file is not None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(fmt)
            logger.addHandler(fh)
    return logger


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stable_hash(values: list[Any] | dict[str, Any]) -> str:
    """Deterministic SHA-256 hex digest for row/attribute change detection."""
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a tuned SQLite connection with foreign keys and WAL mode enabled."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -64000;")
    return conn


def execute_sql_file(conn: sqlite3.Connection, sql_path: Path) -> None:
    """Execute a multi-statement DDL/DML SQL script."""
    sql_text = sql_path.read_text(encoding="utf-8")
    conn.executescript(sql_text)


def init_schemas(conn: sqlite3.Connection, sql_dir: Path) -> None:
    """Initialize Bronze, Silver, and Gold schemas in dependency order."""
    ddl_dir = sql_dir / "ddl"
    for filename in sorted(p.name for p in ddl_dir.glob("*.sql")):
        execute_sql_file(conn, ddl_dir / filename)


@contextmanager
def etl_job_audit(
    conn: sqlite3.Connection,
    job_name: str,
    batch_id: str,
    layer: str,
) -> Iterator[dict[str, int]]:
    """Context manager that logs ETL job run metadata into etl_job_runs."""
    run_id = f"{job_name}_{uuid.uuid4().hex[:10]}"
    started_at = utc_now_iso()
    metrics = {"rows_read": 0, "rows_written": 0, "rows_quarantined": 0}
    conn.execute(
        """
        INSERT INTO etl_job_runs (run_id, job_name, batch_id, layer, status, started_at)
        VALUES (?, ?, ?, ?, 'RUNNING', ?)
        """,
        (run_id, job_name, batch_id, layer, started_at),
    )
    conn.commit()
    try:
        yield metrics
        conn.execute(
            """
            UPDATE etl_job_runs
               SET status = 'SUCCESS',
                   finished_at = ?,
                   rows_read = ?,
                   rows_written = ?,
                   rows_quarantined = ?
             WHERE run_id = ?
            """,
            (
                utc_now_iso(),
                metrics["rows_read"],
                metrics["rows_written"],
                metrics["rows_quarantined"],
                run_id,
            ),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        conn.execute(
            """
            UPDATE etl_job_runs
               SET status = 'FAILED',
                   finished_at = ?,
                   error_message = ?
             WHERE run_id = ?
            """,
            (utc_now_iso(), str(exc)[:1000], run_id),
        )
        conn.commit()
        raise
