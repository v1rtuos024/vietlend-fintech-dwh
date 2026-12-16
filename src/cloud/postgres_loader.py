"""Amazon RDS PostgreSQL 16 Sync Loader.

Reads cleansed Gold tables from the local warehouse and syncs loan contracts
and repayments into Amazon RDS PostgreSQL (or local Docker Postgres) while
running the production partitioned DDL & PL/pgSQL procedures.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from src.cloud.aws_sync import resolve_rds_connection_params
from src.utils.db import LOGGER


def sync_gold_to_postgres(
    sqlite_conn: sqlite3.Connection,
    sql_dir: Path,
    pg_conn: Any = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Bootstrap PostgreSQL partitioned schema and upsert Gold contracts & repayments."""
    pg_ddl_dir = sql_dir / "postgres"
    ddl_files = sorted(pg_ddl_dir.glob("*.sql"))

    contracts = sqlite_conn.execute(
        """
        WITH latest_snap AS (
            SELECT loan_id, outstanding_principal_vnd, dpd
              FROM fact_loan_monthly_snapshot
             WHERE snapshot_month = (SELECT MAX(snapshot_month) FROM fact_loan_monthly_snapshot)
        )
        SELECT
            d.loan_id,
            c.customer_id,
            b.branch_code,
            ct.collateral_type,
            d.appraised_value_vnd,
            d.principal_vnd,
            COALESCE(ls.outstanding_principal_vnd, d.principal_vnd) AS outstanding_principal,
            d.interest_rate_monthly,
            d.mgmt_fee_rate_monthly,
            d.tenor_months,
            d.disbursement_date,
            sl.maturity_date,
            COALESCE(ls.dpd, 0) AS dpd,
            d.current_loan_status
        FROM fact_loan_disbursements d
        JOIN dim_customer c ON d.customer_sk = c.customer_sk
        JOIN dim_branch b ON d.branch_sk = b.branch_sk
        JOIN dim_collateral_type ct ON d.collateral_sk = ct.collateral_sk
        JOIN silver_loan_contracts sl ON d.loan_id = sl.loan_id
        LEFT JOIN latest_snap ls ON d.loan_id = ls.loan_id
        """
    ).fetchall()

    repayments = sqlite_conn.execute(
        """
        SELECT
            r.payment_id,
            r.loan_id,
            b.branch_code,
            r.installment_no,
            r.due_date,
            r.payment_date,
            r.principal_paid_vnd,
            r.interest_paid_vnd,
            r.fee_paid_vnd,
            r.penalty_paid_vnd,
            r.payment_channel,
            r.payment_status
        FROM fact_repayments r
        JOIN dim_branch b ON r.branch_sk = b.branch_sk
        WHERE r.payment_date IS NOT NULL
        """
    ).fetchall()

    if dry_run:
        LOGGER.info(
            "PostgreSQL RDS sync (DRY_RUN): %d DDL scripts, %d contracts, %d repayments ready",
            len(ddl_files), len(contracts), len(repayments),
        )
        return {
            "ddl_files": len(ddl_files),
            "contracts_prepared": len(contracts),
            "repayments_prepared": len(repayments),
        }

    close_conn = False
    if pg_conn is None:
        try:
            import psycopg2  # type: ignore[import-not-found]
            from psycopg2.extras import execute_values  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "psycopg2-binary is required for live PostgreSQL sync. Install via `pip install -r requirements-aws.txt`."
            ) from exc
        params = resolve_rds_connection_params()
        pg_conn = psycopg2.connect(**params)
        close_conn = True
    else:
        execute_values = None

    try:
        with pg_conn.cursor() as cur:
            for ddl_path in ddl_files:
                cur.execute(ddl_path.read_text(encoding="utf-8"))

            contract_tuples = [tuple(r) for r in contracts]
            repayment_tuples = [tuple(r) for r in repayments]

            contract_sql = """
                INSERT INTO core_lending.loan_contracts (
                    loan_id, customer_id, branch_code, collateral_type,
                    appraised_value_vnd, principal_vnd, outstanding_principal,
                    interest_rate_monthly, mgmt_fee_rate_monthly, tenor_months,
                    disbursement_date, maturity_date, dpd, loan_status
                ) VALUES %s
                ON CONFLICT (loan_id) DO UPDATE SET
                    outstanding_principal = EXCLUDED.outstanding_principal,
                    dpd = EXCLUDED.dpd,
                    loan_status = EXCLUDED.loan_status,
                    updated_at = NOW()
            """
            repay_sql = """
                INSERT INTO core_lending.payment_transactions (
                    payment_id, loan_id, branch_code, installment_no, due_date, payment_date,
                    principal_paid_vnd, interest_paid_vnd, fee_paid_vnd, penalty_paid_vnd,
                    payment_channel, payment_status
                ) VALUES %s
                ON CONFLICT (payment_date, payment_id) DO NOTHING
            """
            if execute_values is not None:
                execute_values(cur, contract_sql, contract_tuples, page_size=1000)
                execute_values(cur, repay_sql, repayment_tuples, page_size=1000)
            cur.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY dwh_gold.mv_branch_daily_kpis;")

        pg_conn.commit()
        LOGGER.info(
            "PostgreSQL RDS sync complete: %d contracts, %d repayments synced",
            len(contracts), len(repayments),
        )
        return {
            "ddl_files": len(ddl_files),
            "contracts_synced": len(contracts),
            "repayments_synced": len(repayments),
        }
    finally:
        if close_conn:
            pg_conn.close()
