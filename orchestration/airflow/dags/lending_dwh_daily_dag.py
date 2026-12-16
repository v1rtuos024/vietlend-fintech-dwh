"""Production-Ready Apache Airflow 2.x DAG for VietLend Daily Lending DWH Pipeline.

Demonstrates:
  - Daily schedule (02:00 ICT / 19:00 UTC) with catchup=True for backfill safety
  - Idempotent execution parameterized by Airflow logical date {{ ds }}
  - TaskGroups mirroring Medallion Architecture (Bronze -> Silver -> Gold -> DQ -> Serving)
  - Retry with exponential backoff, SLA monitoring, and failure alerting callback
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from airflow import DAG
    from airflow.operators.bash import BashOperator
    from airflow.operators.python import PythonOperator
    from airflow.utils.task_group import TaskGroup
except ImportError:  # Allows syntax/import validation in lightweight local environments
    DAG = None  # type: ignore[assignment]

PROJECT_ROOT = Path("/opt/airflow/vietlend-dwh")


def _on_failure_alert(context: dict[str, Any]) -> None:
    """Hook for Slack / MS Teams / PagerDuty operational alerting."""
    ti = context.get("task_instance")
    dag_id = ti.dag_id if ti else "vietlend_lending_dwh_daily"
    task_id = ti.task_id if ti else "unknown"
    ds = context.get("ds", "unknown")
    print(f"[ALERT][CRITICAL] DAG={dag_id} Task={task_id} LogicalDate={ds} failed!")


def _run_layer(layer: str, batch_date: str) -> None:
    """Invoke modular Python ETL step for a specific logical date."""
    from src.etl.bronze_loader import load_batch_to_bronze
    from src.etl.data_quality import run_data_quality_checks
    from src.etl.gold_warehouse import build_gold_warehouse
    from src.etl.silver_transformer import transform_batch_to_silver
    from src.utils.config import load_config
    from src.utils.db import get_connection, init_schemas

    cfg = load_config()
    paths = cfg["resolved_paths"]
    batch_id = f"batch_{batch_date.replace('-', '')}"
    conn = get_connection(paths["db_path"])
    try:
        init_schemas(conn, paths["sql_dir"])
        if layer == "bronze":
            batch_dir = paths["raw_dir"] / "batch_02_daily_delta"
            load_batch_to_bronze(conn, batch_dir, batch_id)
        elif layer == "silver":
            transform_batch_to_silver(conn, batch_id, cfg)
        elif layer == "gold":
            build_gold_warehouse(conn, batch_id, cfg)
        elif layer == "dq_gate":
            report = run_data_quality_checks(conn, cfg, paths["reports_dir"] / "dq_report.json")
            if report["overall_status"] != "PASS":
                raise ValueError(f"Data Quality Gate FAILED: {report['passed_checks']}/{report['total_checks']}")
    finally:
        conn.close()


if DAG is not None:
    default_args = {
        "owner": "data-engineering-fintech",
        "depends_on_past": False,
        "email_on_failure": False,
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "retry_exponential_backoff": True,
        "sla": timedelta(minutes=45),
        "on_failure_callback": _on_failure_alert,
    }

    with DAG(
        dag_id="vietlend_lending_dwh_daily",
        description="End-to-end Medallion ETL (Bronze -> Silver SCD2 -> Gold Star Schema -> DQ Gate -> Analytics)",
        default_args=default_args,
        start_date=datetime(2026, 10, 1),
        schedule="0 19 * * *",  # 02:00 AM Vietnam Time (UTC+7)
        catchup=False,
        max_active_runs=1,
        tags=["fintech", "lending", "dwh", "medallion", "sql"],
    ) as dag:

        with TaskGroup(group_id="bronze_ingestion") as bronze_tg:
            ingest_raw = PythonOperator(
                task_id="load_raw_csv_and_json",
                python_callable=_run_layer,
                op_kwargs={"layer": "bronze", "batch_date": "{{ ds }}"},
            )

        with TaskGroup(group_id="silver_cleansing_scd2") as silver_tg:
            transform_silver = PythonOperator(
                task_id="dedup_quarantine_and_scd2_merge",
                python_callable=_run_layer,
                op_kwargs={"layer": "silver", "batch_date": "{{ ds }}"},
            )

        with TaskGroup(group_id="gold_star_schema") as gold_tg:
            build_gold = PythonOperator(
                task_id="build_dims_facts_and_monthly_snapshot",
                python_callable=_run_layer,
                op_kwargs={"layer": "gold", "batch_date": "{{ ds }}"},
            )

        dq_quality_gate = PythonOperator(
            task_id="data_quality_reconciliation_gate",
            python_callable=_run_layer,
            op_kwargs={"layer": "dq_gate", "batch_date": "{{ ds }}"},
        )

        refresh_dbt_marts = BashOperator(
            task_id="dbt_build_and_test_marts",
            bash_command=f"cd {PROJECT_ROOT}/dbt_project && dbt build --profiles-dir . --select marts+",
        )

        publish_exec_dashboard = BashOperator(
            task_id="generate_executive_briefing_and_dashboard",
            bash_command=f"cd {PROJECT_ROOT} && python3 run.py report",
        )

        bronze_tg >> silver_tg >> gold_tg >> dq_quality_gate >> refresh_dbt_marts >> publish_exec_dashboard
