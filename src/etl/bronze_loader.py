"""Bronze Layer Loader: Idempotent raw ingestion of CSV & JSON feeds with lineage metadata."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER, etl_job_audit, stable_hash, utc_now_iso

CSV_TABLE_SPECS: list[tuple[str, str, list[str]]] = [
    (
        "branches.csv",
        "bronze_branches",
        ["branch_code", "branch_name", "region", "province", "manager_name", "opened_date", "status", "updated_at"],
    ),
    (
        "customers.csv",
        "bronze_customers",
        [
            "customer_id", "full_name", "national_id", "phone_raw", "dob", "gender",
            "province", "occupation", "monthly_income_vnd", "credit_tier",
            "acquisition_channel", "updated_at",
        ],
    ),
    (
        "loan_contracts.csv",
        "bronze_loan_contracts",
        [
            "loan_id", "customer_id", "branch_code", "product_code", "collateral_type",
            "collateral_desc", "appraised_value_vnd", "principal_vnd",
            "interest_rate_monthly", "mgmt_fee_rate_monthly", "tenor_months",
            "disbursement_date", "maturity_date", "loan_status", "has_insurance",
            "insurance_premium_vnd", "updated_at",
        ],
    ),
    (
        "repayments.csv",
        "bronze_repayments",
        [
            "payment_id", "loan_id", "installment_no", "due_date", "payment_date",
            "scheduled_amount_vnd", "principal_paid_vnd", "interest_paid_vnd",
            "fee_paid_vnd", "penalty_paid_vnd", "payment_channel",
            "payment_status", "updated_at",
        ],
    ),
    (
        "collections.csv",
        "bronze_collections",
        [
            "activity_id", "loan_id", "collector_id", "collector_name", "collector_team",
            "activity_date", "channel", "dpd_at_contact", "outcome",
            "promise_amount_vnd", "promise_date", "updated_at",
        ],
    ),
]


def load_batch_to_bronze(conn: sqlite3.Connection, batch_dir: Path, batch_id: str) -> dict[str, int]:
    """Ingest all CSV and JSON files in batch_dir into Bronze landing tables idempotently."""
    ingested_at = utc_now_iso()
    counts: dict[str, int] = {}

    with etl_job_audit(conn, f"bronze_load_{batch_id}", batch_id, "BRONZE") as metrics:
        for filename, table_name, cols in CSV_TABLE_SPECS:
            file_path = batch_dir / filename
            if not file_path.exists():
                continue

            with file_path.open("r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows_to_insert = []
                read_cnt = 0
                for row in reader:
                    read_cnt += 1
                    row_vals = [row.get(c, "") for c in cols]
                    r_hash = stable_hash(row_vals)
                    rows_to_insert.append((batch_id, filename, ingested_at, r_hash, *row_vals))

            col_list = ", ".join(["_batch_id", "_source_file", "_ingested_at", "_row_hash", *cols])
            placeholders = ", ".join(["?"] * (4 + len(cols)))
            before = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            conn.executemany(
                f"INSERT OR IGNORE INTO {table_name} ({col_list}) VALUES ({placeholders})",
                rows_to_insert,
            )
            after = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            inserted = after - before

            metrics["rows_read"] += read_cnt
            metrics["rows_written"] += inserted
            counts[table_name] = inserted

        # Optional JSON feed: external_market_benchmarks.json
        json_path = batch_dir / "external_market_benchmarks.json"
        if json_path.exists():
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            records = payload.get("records", [])
            j_cols = [
                "as_of_month", "collateral_type", "annual_depreciation_rate",
                "sbv_ref_rate_annual", "max_policy_ltv", "market_liquidity_score",
            ]
            j_rows = []
            for rec in records:
                vals = [str(rec.get(c, "")) for c in j_cols]
                j_rows.append((batch_id, json_path.name, ingested_at, stable_hash(vals), *vals))

            before = conn.execute("SELECT COUNT(*) FROM bronze_market_benchmarks").fetchone()[0]
            conn.executemany(
                """
                INSERT OR IGNORE INTO bronze_market_benchmarks
                    (_batch_id, _source_file, _ingested_at, _row_hash,
                     as_of_month, collateral_type, annual_depreciation_rate,
                     sbv_ref_rate_annual, max_policy_ltv, market_liquidity_score)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                j_rows,
            )
            after = conn.execute("SELECT COUNT(*) FROM bronze_market_benchmarks").fetchone()[0]
            inserted = after - before
            metrics["rows_read"] += len(records)
            metrics["rows_written"] += inserted
            counts["bronze_market_benchmarks"] = inserted

    LOGGER.info("Bronze load complete for %s: %s", batch_id, counts)
    return counts
