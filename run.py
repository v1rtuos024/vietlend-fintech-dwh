#!/usr/bin/env python3
"""Single-Entry CLI Orchestrator for the VietLend Fintech DWH & SQL Tuning Platform.

Usage:
  python3 run.py all          # Full end-to-end: generate -> ETL (hist+delta) -> DQ -> analytics -> benchmark -> reports
  python3 run.py generate     # Generate synthetic Vietnamese collateralized lending batches
  python3 run.py etl          # Run idempotent Medallion ETL (Bronze -> Silver SCD2 -> Gold -> DQ)
  python3 run.py analytics    # Run 5 advanced SQL analytics queries
  python3 run.py benchmark    # Run 6 SQL performance tuning benchmarks + EXPLAIN QUERY PLAN report
  python3 run.py report       # Generate ML feature export, Executive Briefing & HTML Dashboard
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from src.analytics.risk_and_reporting import generate_executive_reports
from src.analytics.sql_runner import run_analytics_suite
from src.benchmark.sql_tuning_lab import run_sql_tuning_benchmarks
from src.cloud.aws_sync import publish_artifacts_to_s3
from src.cloud.postgres_loader import sync_gold_to_postgres
from src.etl.bronze_loader import load_batch_to_bronze
from src.etl.data_quality import run_data_quality_checks
from src.etl.gold_warehouse import build_gold_warehouse
from src.etl.silver_transformer import transform_batch_to_silver
from src.generator.fintech_data_generator import generate_dataset
from src.utils.config import load_config
from src.utils.db import LOGGER, get_connection, init_schemas, setup_logging


def cmd_generate(cfg: dict) -> dict:
    return generate_dataset(cfg)


def cmd_etl(cfg: dict, full_refresh: bool = False) -> dict:
    paths = cfg["resolved_paths"]
    db_path: Path = paths["db_path"]
    if full_refresh and db_path.exists():
        db_path.unlink()
        LOGGER.info("Removed existing warehouse DB for full refresh: %s", db_path)

    conn = get_connection(db_path)
    try:
        init_schemas(conn, paths["sql_dir"])
        raw_dir: Path = paths["raw_dir"]

        # Load Batch 1 (Historical) then Batch 2 (Incremental Delta with SCD2 updates)
        batches = [
            ("batch_01_historical", raw_dir / "batch_01_historical"),
            ("batch_02_daily_delta", raw_dir / "batch_02_daily_delta"),
        ]
        summary = {"bronze": {}, "silver": {}}
        for batch_id, bdir in batches:
            if not bdir.exists():
                raise FileNotFoundError(f"Missing raw batch directory: {bdir}. Run `python3 run.py generate` first.")
            summary["bronze"][batch_id] = load_batch_to_bronze(conn, bdir, batch_id)
            summary["silver"][batch_id] = transform_batch_to_silver(conn, batch_id, cfg)

        summary["gold"] = build_gold_warehouse(conn, "batch_02_daily_delta", cfg)
        dq_report = run_data_quality_checks(conn, cfg, paths["reports_dir"] / "dq_report.json")
        summary["dq"] = {
            "status": dq_report["overall_status"],
            "passed": dq_report["passed_checks"],
            "total": dq_report["total_checks"],
        }
        return summary
    finally:
        conn.close()


def cmd_analytics(cfg: dict) -> dict:
    paths = cfg["resolved_paths"]
    conn = get_connection(paths["db_path"])
    try:
        return run_analytics_suite(conn, paths["sql_dir"], paths["reports_dir"] / "analytics_results.json")
    finally:
        conn.close()


def cmd_benchmark(cfg: dict) -> dict:
    paths = cfg["resolved_paths"]
    conn = get_connection(paths["db_path"])
    try:
        return run_sql_tuning_benchmarks(
            conn,
            json_out=paths["reports_dir"] / "benchmark_results.json",
            md_out=paths["project_root"] / "docs" / "PERFORMANCE_BENCHMARK_REPORT.md",
            runs=7,
        )
    finally:
        conn.close()


def cmd_report(cfg: dict) -> dict:
    paths = cfg["resolved_paths"]
    reports_dir: Path = paths["reports_dir"]
    conn = get_connection(paths["db_path"])
    try:
        dq_path = reports_dir / "dq_report.json"
        analytics_path = reports_dir / "analytics_results.json"
        bench_path = reports_dir / "benchmark_results.json"

        dq_report = json.loads(dq_path.read_text(encoding="utf-8")) if dq_path.exists() else run_data_quality_checks(conn, cfg, dq_path)
        analytics_res = json.loads(analytics_path.read_text(encoding="utf-8")) if analytics_path.exists() else run_analytics_suite(conn, paths["sql_dir"], analytics_path)
        bench_res = json.loads(bench_path.read_text(encoding="utf-8")) if bench_path.exists() else run_sql_tuning_benchmarks(
            conn, bench_path, paths["project_root"] / "docs" / "PERFORMANCE_BENCHMARK_REPORT.md"
        )

        out = generate_executive_reports(conn, reports_dir, dq_report, analytics_res, bench_res)
        return {k: str(v) for k, v in out.items()}
    finally:
        conn.close()


def cmd_aws_sync(
    cfg: dict,
    bucket: str | None = None,
    dashboard_bucket: str | None = None,
    sync_rds: bool = False,
    dry_run: bool = False,
) -> dict:
    paths = cfg["resolved_paths"]
    out: dict = {}
    out["s3"] = publish_artifacts_to_s3(
        cfg,
        data_lake_bucket=bucket,
        dashboard_bucket=dashboard_bucket,
        dry_run=dry_run,
    )
    if sync_rds:
        conn = get_connection(paths["db_path"])
        try:
            out["rds"] = sync_gold_to_postgres(conn, paths["sql_dir"], dry_run=dry_run)
        finally:
            conn.close()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VietLend Collateralized Lending DWH & SQL Tuning CLI")
    parser.add_argument(
        "command",
        choices=["all", "generate", "etl", "analytics", "benchmark", "report", "aws-sync", "aws-job"],
        help="Pipeline stage to execute",
    )
    parser.add_argument(
        "--full-refresh",
        action="store_true",
        help="Drop and rebuild SQLite warehouse from scratch during ETL",
    )
    parser.add_argument("--bucket", default=None, help="Target AWS S3 Data Lake bucket name")
    parser.add_argument("--dashboard-bucket", default=None, help="Target AWS S3 Dashboard bucket name")
    parser.add_argument("--sync-rds", action="store_true", help="Also sync Gold tables into Amazon RDS PostgreSQL")
    parser.add_argument("--dry-run", action="store_true", help="Validate AWS S3/RDS upload manifest without live calls")
    args = parser.parse_args(argv)

    cfg = load_config()
    setup_logging(cfg["resolved_paths"]["logs_dir"] / "pipeline.log")
    t0 = time.perf_counter()

    if args.command == "generate":
        cmd_generate(cfg)
    elif args.command == "etl":
        cmd_etl(cfg, full_refresh=args.full_refresh)
    elif args.command == "analytics":
        cmd_analytics(cfg)
    elif args.command == "benchmark":
        cmd_benchmark(cfg)
    elif args.command == "report":
        cmd_report(cfg)
    elif args.command == "aws-sync":
        cmd_aws_sync(
            cfg,
            bucket=args.bucket,
            dashboard_bucket=args.dashboard_bucket,
            sync_rds=args.sync_rds,
            dry_run=args.dry_run,
        )
    elif args.command in ("all", "aws-job"):
        cmd_generate(cfg)
        etl_res = cmd_etl(cfg, full_refresh=True)
        if etl_res["dq"]["status"] != "PASS":
            LOGGER.error("Data Quality Gate FAILED! Aborting downstream publishing.")
            return 1
        cmd_analytics(cfg)
        cmd_benchmark(cfg)
        cmd_report(cfg)
        if args.command == "aws-job":
            import os
            sync_rds_flag = args.sync_rds or bool(os.getenv("AWS_RDS_SECRET_ARN") or os.getenv("PGHOST"))
            cmd_aws_sync(
                cfg,
                bucket=args.bucket,
                dashboard_bucket=args.dashboard_bucket,
                sync_rds=sync_rds_flag,
                dry_run=args.dry_run,
            )

    elapsed = time.perf_counter() - t0
    LOGGER.info("Command '%s' finished cleanly in %.2fs", args.command, elapsed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
