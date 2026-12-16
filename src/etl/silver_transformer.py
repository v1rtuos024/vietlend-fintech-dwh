"""Silver Layer Transformer: Cleansing, Deduplication, Quarantine, PII Masking & SCD Type 2."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from src.utils.db import LOGGER, etl_job_audit, stable_hash, utc_now_iso

VALID_TIERS = {"A_PRIME", "B_NEAR_PRIME", "C_STANDARD", "D_SUBPRIME"}
VALID_LOAN_STATUSES = {"ACTIVE", "CLOSED", "DELINQUENT", "NPL", "WRITTEN_OFF"}
VALID_PAY_STATUSES = {"PAID", "PARTIAL", "UNPAID", "WAIVED"}
VALID_COLL_CHANNELS = {"CALL", "SMS", "ZALO_OA", "FIELD_VISIT"}
VALID_COLL_OUTCOMES = {
    "PROMISE_TO_PAY", "PAID_ON_SPOT", "NO_ANSWER", "REFUSED", "WRONG_NUMBER", "RESTRUCTURE_REQ"
}


def normalize_vn_phone(raw_phone: str | None) -> str:
    """Normalize messy Vietnamese phone numbers to standard E.164 (+84xxxxxxxxx)."""
    digits = re.sub(r"\D+", "", raw_phone or "")
    if digits.startswith("84") and len(digits) >= 11:
        return f"+{digits[:11]}"
    if digits.startswith("0") and len(digits) >= 10:
        return f"+84{digits[1:10]}"
    if len(digits) == 9:
        return f"+84{digits}"
    return f"+84{digits[-9:]}" if len(digits) >= 9 else "UNKNOWN"


def mask_national_id(nat_id: str | None) -> tuple[str, str]:
    """Return (masked_id, sha256_hash) to protect customer PII in analytics layers."""
    cleaned = re.sub(r"\s+", "", nat_id or "")
    hashed = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    if len(cleaned) >= 7:
        masked = f"{cleaned[:3]}{'*' * (len(cleaned) - 7)}{cleaned[-4:]}"
    else:
        masked = "***MASKED***"
    return masked, hashed


def parse_iso_date(val: str | None) -> date | None:
    """Safely parse YYYY-MM-DD date string; returns None on malformed dates."""
    if not val:
        return None
    try:
        return date.fromisoformat(val.strip()[:10])
    except ValueError:
        return None


def compute_age_band(dob_dt: date, ref_date: date) -> str:
    age = ref_date.year - dob_dt.year - ((ref_date.month, ref_date.day) < (dob_dt.month, dob_dt.day))
    if age < 25:
        return "18-24"
    if age < 35:
        return "25-34"
    if age < 45:
        return "35-44"
    if age < 55:
        return "45-54"
    return "55+"


def _quarantine(
    conn: sqlite3.Connection,
    batch_id: str,
    source_table: str,
    record_key: str,
    rule_violated: str,
    raw_row: dict[str, Any],
) -> None:
    """Record a rejected row in dq_quarantine idempotently per batch."""
    exists = conn.execute(
        """
        SELECT 1 FROM dq_quarantine
         WHERE batch_id = ? AND source_table = ? AND record_key = ? AND rule_violated = ?
         LIMIT 1
        """,
        (batch_id, source_table, record_key, rule_violated),
    ).fetchone()
    if not exists:
        conn.execute(
            """
            INSERT INTO dq_quarantine
                (batch_id, source_table, record_key, rule_violated, raw_payload, quarantined_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                source_table,
                record_key,
                rule_violated,
                json.dumps(raw_row, ensure_ascii=False),
                utc_now_iso(),
            ),
        )


def transform_batch_to_silver(
    conn: sqlite3.Connection,
    batch_id: str,
    cfg: dict[str, Any],
) -> dict[str, int]:
    """Transform Bronze records for batch_id into cleansed Silver + SCD2 tables."""
    ref_date = date.fromisoformat(cfg["snapshot_as_of_date"])
    max_ltv = float(cfg["business_rules"]["max_allowed_ltv"])
    now_iso = utc_now_iso()
    stats = {
        "branches_upserted": 0,
        "customers_upserted": 0,
        "loans_upserted": 0,
        "repayments_upserted": 0,
        "collections_upserted": 0,
        "benchmarks_upserted": 0,
        "quarantined": 0,
    }

    with etl_job_audit(conn, f"silver_transform_{batch_id}", batch_id, "SILVER") as metrics:
        # ---------------------------------------------------------------------
        # 1. Branches -> silver_branches_scd2 (SCD Type 2)
        # ---------------------------------------------------------------------
        b_rows = conn.execute(
            """
            WITH ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY branch_code
                           ORDER BY updated_at DESC, _ingestion_id DESC
                       ) AS rn
                  FROM bronze_branches
                 WHERE _batch_id = ?
            )
            SELECT * FROM ranked WHERE rn = 1
            """,
            (batch_id,),
        ).fetchall()
        metrics["rows_read"] += len(b_rows)

        for r in b_rows:
            code = (r["branch_code"] or "").strip()
            opened = parse_iso_date(r["opened_date"])
            upd_dt = parse_iso_date(r["updated_at"]) or ref_date
            if not code or not opened:
                _quarantine(conn, batch_id, "bronze_branches", code or "NULL", "INVALID_BRANCH_KEY_OR_DATE", dict(r))
                stats["quarantined"] += 1
                continue

            tracked = [r["branch_name"], r["region"], r["province"], r["manager_name"], r["status"]]
            a_hash = stable_hash(tracked)
            curr = conn.execute(
                """
                SELECT branch_sk, attr_hash, valid_from
                  FROM silver_branches_scd2
                 WHERE branch_code = ? AND is_current = 1
                """,
                (code,),
            ).fetchone()

            if curr is None:
                conn.execute(
                    """
                    INSERT INTO silver_branches_scd2
                        (branch_code, branch_name, region, province, manager_name,
                         opened_date, status, attr_hash, valid_from, valid_to, is_current, _batch_id, _updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '9999-12-31', 1, ?, ?)
                    """,
                    (
                        code, r["branch_name"].strip(), r["region"].strip(), r["province"].strip(),
                        r["manager_name"].strip(), opened.isoformat(), r["status"].strip(),
                        a_hash, upd_dt.isoformat(), batch_id, now_iso,
                    ),
                )
                stats["branches_upserted"] += 1
            elif curr["attr_hash"] != a_hash and upd_dt.isoformat() >= curr["valid_from"]:
                already_applied = conn.execute(
                    """
                    SELECT 1 FROM silver_branches_scd2
                     WHERE branch_code = ? AND attr_hash = ? AND valid_from = ?
                     LIMIT 1
                    """,
                    (code, a_hash, upd_dt.isoformat()),
                ).fetchone()
                if already_applied:
                    continue
                # Close existing version the day before new effective date
                close_dt = max(date.fromisoformat(curr["valid_from"]), upd_dt - timedelta(days=1))
                conn.execute(
                    "UPDATE silver_branches_scd2 SET valid_to = ?, is_current = 0, _updated_at = ? WHERE branch_sk = ?",
                    (close_dt.isoformat(), now_iso, curr["branch_sk"]),
                )
                conn.execute(
                    """
                    INSERT INTO silver_branches_scd2
                        (branch_code, branch_name, region, province, manager_name,
                         opened_date, status, attr_hash, valid_from, valid_to, is_current, _batch_id, _updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '9999-12-31', 1, ?, ?)
                    """,
                    (
                        code, r["branch_name"].strip(), r["region"].strip(), r["province"].strip(),
                        r["manager_name"].strip(), opened.isoformat(), r["status"].strip(),
                        a_hash, upd_dt.isoformat(), batch_id, now_iso,
                    ),
                )
                stats["branches_upserted"] += 1

        # ---------------------------------------------------------------------
        # 2. Customers -> silver_customers_scd2 (SCD Type 2 + PII masking)
        # ---------------------------------------------------------------------
        c_rows = conn.execute(
            """
            WITH ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY customer_id
                           ORDER BY updated_at DESC, _ingestion_id DESC
                       ) AS rn
                  FROM bronze_customers
                 WHERE _batch_id = ?
            )
            SELECT * FROM ranked WHERE rn = 1
            """,
            (batch_id,),
        ).fetchall()
        metrics["rows_read"] += len(c_rows)

        for r in c_rows:
            cid = (r["customer_id"] or "").strip()
            dob_dt = parse_iso_date(r["dob"])
            upd_dt = parse_iso_date(r["updated_at"]) or ref_date
            tier = (r["credit_tier"] or "").strip()
            try:
                income = int(float(r["monthly_income_vnd"]))
            except (TypeError, ValueError):
                income = -1

            if not cid or not dob_dt or income < 0 or tier not in VALID_TIERS:
                rule = "NEGATIVE_INCOME" if income < 0 else ("INVALID_CREDIT_TIER" if tier not in VALID_TIERS else "INVALID_CUSTOMER_RECORD")
                _quarantine(conn, batch_id, "bronze_customers", cid or "NULL", rule, dict(r))
                stats["quarantined"] += 1
                continue

            phone_e164 = normalize_vn_phone(r["phone_raw"])
            masked_id, hashed_id = mask_national_id(r["national_id"])
            age_band = compute_age_band(dob_dt, ref_date)

            tracked = [
                r["full_name"].strip(), phone_e164, r["province"].strip(),
                r["occupation"].strip(), income, tier,
            ]
            a_hash = stable_hash(tracked)

            curr = conn.execute(
                """
                SELECT customer_sk, attr_hash, valid_from
                  FROM silver_customers_scd2
                 WHERE customer_id = ? AND is_current = 1
                """,
                (cid,),
            ).fetchone()

            if curr is None:
                conn.execute(
                    """
                    INSERT INTO silver_customers_scd2
                        (customer_id, full_name, national_id_masked, national_id_hash, phone_e164,
                         dob, age_band, gender, province, occupation, monthly_income_vnd,
                         credit_tier, acquisition_channel, attr_hash, valid_from, valid_to,
                         is_current, _batch_id, _updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '9999-12-31', 1, ?, ?)
                    """,
                    (
                        cid, r["full_name"].strip(), masked_id, hashed_id, phone_e164,
                        dob_dt.isoformat(), age_band, r["gender"].strip(), r["province"].strip(),
                        r["occupation"].strip(), income, tier, r["acquisition_channel"].strip(),
                        a_hash, upd_dt.isoformat(), batch_id, now_iso,
                    ),
                )
                stats["customers_upserted"] += 1
            elif curr["attr_hash"] != a_hash and upd_dt.isoformat() >= curr["valid_from"]:
                already_applied = conn.execute(
                    """
                    SELECT 1 FROM silver_customers_scd2
                     WHERE customer_id = ? AND attr_hash = ? AND valid_from = ?
                     LIMIT 1
                    """,
                    (cid, a_hash, upd_dt.isoformat()),
                ).fetchone()
                if already_applied:
                    continue
                close_dt = max(date.fromisoformat(curr["valid_from"]), upd_dt - timedelta(days=1))
                conn.execute(
                    "UPDATE silver_customers_scd2 SET valid_to = ?, is_current = 0, _updated_at = ? WHERE customer_sk = ?",
                    (close_dt.isoformat(), now_iso, curr["customer_sk"]),
                )
                conn.execute(
                    """
                    INSERT INTO silver_customers_scd2
                        (customer_id, full_name, national_id_masked, national_id_hash, phone_e164,
                         dob, age_band, gender, province, occupation, monthly_income_vnd,
                         credit_tier, acquisition_channel, attr_hash, valid_from, valid_to,
                         is_current, _batch_id, _updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '9999-12-31', 1, ?, ?)
                    """,
                    (
                        cid, r["full_name"].strip(), masked_id, hashed_id, phone_e164,
                        dob_dt.isoformat(), age_band, r["gender"].strip(), r["province"].strip(),
                        r["occupation"].strip(), income, tier, r["acquisition_channel"].strip(),
                        a_hash, upd_dt.isoformat(), batch_id, now_iso,
                    ),
                )
                stats["customers_upserted"] += 1

        # Build fast lookup sets for FK validation
        valid_branches = {
            row[0] for row in conn.execute("SELECT DISTINCT branch_code FROM silver_branches_scd2").fetchall()
        }
        valid_customers = {
            row[0] for row in conn.execute("SELECT DISTINCT customer_id FROM silver_customers_scd2").fetchall()
        }

        # ---------------------------------------------------------------------
        # 3. Loan Contracts -> silver_loan_contracts (Dedup + Policy Check)
        # ---------------------------------------------------------------------
        l_rows = conn.execute(
            """
            WITH ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY loan_id
                           ORDER BY updated_at DESC, _ingestion_id DESC
                       ) AS rn
                  FROM bronze_loan_contracts
                 WHERE _batch_id = ?
            )
            SELECT * FROM ranked WHERE rn = 1
            """,
            (batch_id,),
        ).fetchall()
        metrics["rows_read"] += len(l_rows)

        loan_upserts = []
        for r in l_rows:
            lid = (r["loan_id"] or "").strip()
            cid = (r["customer_id"] or "").strip()
            bcode = (r["branch_code"] or "").strip()
            disb_dt = parse_iso_date(r["disbursement_date"])
            mat_dt = parse_iso_date(r["maturity_date"])
            status = (r["loan_status"] or "").strip()

            try:
                appraised = int(float(r["appraised_value_vnd"]))
                principal = int(float(r["principal_vnd"]))
                i_rate = float(r["interest_rate_monthly"])
                f_rate = float(r["mgmt_fee_rate_monthly"])
                tenor = int(r["tenor_months"])
                has_ins = int(r["has_insurance"])
                ins_prem = int(float(r["insurance_premium_vnd"]))
            except (TypeError, ValueError):
                _quarantine(conn, batch_id, "bronze_loan_contracts", lid or "NULL", "NUMERIC_PARSE_ERROR", dict(r))
                stats["quarantined"] += 1
                continue

            rule_err = None
            if not lid or not cid:
                rule_err = "MISSING_LOAN_OR_CUSTOMER_ID"
            elif cid not in valid_customers:
                rule_err = "UNKNOWN_CUSTOMER_FK"
            elif bcode not in valid_branches:
                rule_err = "UNKNOWN_BRANCH_FK"
            elif not disb_dt or not mat_dt or mat_dt <= disb_dt:
                rule_err = "INVALID_DISBURSEMENT_OR_MATURITY_DATE"
            elif appraised <= 0:
                rule_err = "NON_POSITIVE_APPRAISED_VALUE"
            elif principal <= 0:
                rule_err = "NON_POSITIVE_PRINCIPAL"
            elif (principal / appraised) > max_ltv:
                rule_err = "LTV_EXCEEDS_POLICY_LIMIT"
            elif status not in VALID_LOAN_STATUSES:
                rule_err = "INVALID_LOAN_STATUS"

            if rule_err:
                _quarantine(conn, batch_id, "bronze_loan_contracts", lid or "NULL", rule_err, dict(r))
                stats["quarantined"] += 1
                continue

            ltv = round(principal / appraised, 4)
            loan_upserts.append((
                lid, cid, bcode, r["product_code"].strip(), r["collateral_type"].strip(),
                r["collateral_desc"].strip(), appraised, principal, ltv, i_rate, f_rate,
                tenor, disb_dt.isoformat(), mat_dt.isoformat(), status, has_ins, ins_prem,
                r["updated_at"].strip(), batch_id,
            ))

        conn.executemany(
            """
            INSERT INTO silver_loan_contracts
                (loan_id, customer_id, branch_code, product_code, collateral_type, collateral_desc,
                 appraised_value_vnd, principal_vnd, ltv_ratio, interest_rate_monthly,
                 mgmt_fee_rate_monthly, tenor_months, disbursement_date, maturity_date,
                 loan_status, has_insurance, insurance_premium_vnd, updated_at, _batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(loan_id) DO UPDATE SET
                loan_status = excluded.loan_status,
                updated_at = excluded.updated_at,
                _batch_id = excluded._batch_id
             WHERE excluded.updated_at >= silver_loan_contracts.updated_at
            """,
            loan_upserts,
        )
        stats["loans_upserted"] = len(loan_upserts)

        valid_loans = {
            row[0] for row in conn.execute("SELECT loan_id FROM silver_loan_contracts").fetchall()
        }

        # ---------------------------------------------------------------------
        # 4. Repayments -> silver_repayments
        # ---------------------------------------------------------------------
        p_rows = conn.execute(
            """
            WITH ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY payment_id
                           ORDER BY updated_at DESC, _ingestion_id DESC
                       ) AS rn
                  FROM bronze_repayments
                 WHERE _batch_id = ?
            )
            SELECT * FROM ranked WHERE rn = 1
            """,
            (batch_id,),
        ).fetchall()
        metrics["rows_read"] += len(p_rows)

        pay_upserts = []
        for r in p_rows:
            pid = (r["payment_id"] or "").strip()
            lid = (r["loan_id"] or "").strip()
            due_dt = parse_iso_date(r["due_date"])
            pay_dt = parse_iso_date(r["payment_date"]) if (r["payment_date"] or "").strip() else None
            p_status = (r["payment_status"] or "").strip()

            try:
                inst_no = int(r["installment_no"])
                sched = int(float(r["scheduled_amount_vnd"]))
                p_paid = int(float(r["principal_paid_vnd"]))
                i_paid = int(float(r["interest_paid_vnd"]))
                f_paid = int(float(r["fee_paid_vnd"]))
                pen_paid = int(float(r["penalty_paid_vnd"]))
            except (TypeError, ValueError):
                _quarantine(conn, batch_id, "bronze_repayments", pid or "NULL", "NUMERIC_PARSE_ERROR", dict(r))
                stats["quarantined"] += 1
                continue

            rule_err = None
            if not pid or lid not in valid_loans:
                rule_err = "ORPHAN_LOAN_FK"
            elif not due_dt:
                rule_err = "INVALID_DUE_DATE"
            elif min(sched, p_paid, i_paid, f_paid, pen_paid) < 0:
                rule_err = "NEGATIVE_PAYMENT_AMOUNT"
            elif p_status not in VALID_PAY_STATUSES:
                rule_err = "INVALID_PAYMENT_STATUS"

            if rule_err:
                _quarantine(conn, batch_id, "bronze_repayments", pid or "NULL", rule_err, dict(r))
                stats["quarantined"] += 1
                continue

            if pay_dt is not None:
                days_late = max(0, (pay_dt - due_dt).days)
            elif p_status == "UNPAID":
                days_late = max(0, (ref_date - due_dt).days)
            else:
                days_late = 0

            total_paid = p_paid + i_paid + f_paid + pen_paid
            pay_upserts.append((
                pid, lid, inst_no, due_dt.isoformat(),
                pay_dt.isoformat() if pay_dt else None,
                days_late, sched, p_paid, i_paid, f_paid, pen_paid, total_paid,
                (r["payment_channel"] or "NONE").strip(), p_status,
                r["updated_at"].strip(), batch_id,
            ))

        conn.executemany(
            """
            INSERT INTO silver_repayments
                (payment_id, loan_id, installment_no, due_date, payment_date, days_late,
                 scheduled_amount_vnd, principal_paid_vnd, interest_paid_vnd, fee_paid_vnd,
                 penalty_paid_vnd, total_paid_vnd, payment_channel, payment_status, updated_at, _batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(payment_id) DO UPDATE SET
                payment_date = excluded.payment_date,
                days_late = excluded.days_late,
                principal_paid_vnd = excluded.principal_paid_vnd,
                interest_paid_vnd = excluded.interest_paid_vnd,
                fee_paid_vnd = excluded.fee_paid_vnd,
                penalty_paid_vnd = excluded.penalty_paid_vnd,
                total_paid_vnd = excluded.total_paid_vnd,
                payment_status = excluded.payment_status,
                updated_at = excluded.updated_at,
                _batch_id = excluded._batch_id
             WHERE excluded.updated_at >= silver_repayments.updated_at
            """,
            pay_upserts,
        )
        stats["repayments_upserted"] = len(pay_upserts)

        # ---------------------------------------------------------------------
        # 5. Collections -> silver_collections
        # ---------------------------------------------------------------------
        col_rows = conn.execute(
            """
            WITH ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY activity_id
                           ORDER BY updated_at DESC, _ingestion_id DESC
                       ) AS rn
                  FROM bronze_collections
                 WHERE _batch_id = ?
            )
            SELECT * FROM ranked WHERE rn = 1
            """,
            (batch_id,),
        ).fetchall()
        metrics["rows_read"] += len(col_rows)

        col_upserts = []
        for r in col_rows:
            aid = (r["activity_id"] or "").strip()
            lid = (r["loan_id"] or "").strip()
            act_dt = parse_iso_date(r["activity_date"])
            prom_dt = parse_iso_date(r["promise_date"]) if (r["promise_date"] or "").strip() else None
            channel = (r["channel"] or "").strip()
            outcome = (r["outcome"] or "").strip()

            if (
                not aid
                or lid not in valid_loans
                or not act_dt
                or channel not in VALID_COLL_CHANNELS
                or outcome not in VALID_COLL_OUTCOMES
            ):
                _quarantine(conn, batch_id, "bronze_collections", aid or "NULL", "INVALID_COLLECTION_RECORD", dict(r))
                stats["quarantined"] += 1
                continue

            col_upserts.append((
                aid, lid, r["collector_id"].strip(), r["collector_name"].strip(),
                r["collector_team"].strip(), act_dt.isoformat(), channel,
                max(0, int(r["dpd_at_contact"])), outcome,
                max(0, int(float(r["promise_amount_vnd"] or 0))),
                prom_dt.isoformat() if prom_dt else None,
                r["updated_at"].strip(), batch_id,
            ))

        conn.executemany(
            """
            INSERT INTO silver_collections
                (activity_id, loan_id, collector_id, collector_name, collector_team,
                 activity_date, channel, dpd_at_contact, outcome, promise_amount_vnd,
                 promise_date, updated_at, _batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(activity_id) DO UPDATE SET
                outcome = excluded.outcome,
                promise_amount_vnd = excluded.promise_amount_vnd,
                updated_at = excluded.updated_at,
                _batch_id = excluded._batch_id
            """,
            col_upserts,
        )
        stats["collections_upserted"] = len(col_upserts)

        # ---------------------------------------------------------------------
        # 6. Market Benchmarks JSON -> silver_market_benchmarks
        # ---------------------------------------------------------------------
        bm_rows = conn.execute(
            "SELECT * FROM bronze_market_benchmarks WHERE _batch_id = ?",
            (batch_id,),
        ).fetchall()
        bm_upserts = [
            (
                r["as_of_month"], r["collateral_type"], float(r["annual_depreciation_rate"]),
                float(r["sbv_ref_rate_annual"]), float(r["max_policy_ltv"]),
                int(float(r["market_liquidity_score"])), batch_id,
            )
            for r in bm_rows
        ]
        conn.executemany(
            """
            INSERT INTO silver_market_benchmarks
                (as_of_month, collateral_type, annual_depreciation_rate, sbv_ref_rate_annual,
                 max_policy_ltv, market_liquidity_score, _batch_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(as_of_month, collateral_type) DO UPDATE SET
                annual_depreciation_rate = excluded.annual_depreciation_rate,
                sbv_ref_rate_annual = excluded.sbv_ref_rate_annual,
                max_policy_ltv = excluded.max_policy_ltv,
                market_liquidity_score = excluded.market_liquidity_score,
                _batch_id = excluded._batch_id
            """,
            bm_upserts,
        )
        stats["benchmarks_upserted"] = len(bm_upserts)

        # Update watermark
        conn.execute(
            """
            INSERT INTO etl_watermarks (pipeline_name, last_watermark, last_batch_id, updated_at)
            VALUES ('silver_lending_core', ?, ?, ?)
            ON CONFLICT(pipeline_name) DO UPDATE SET
                last_watermark = excluded.last_watermark,
                last_batch_id = excluded.last_batch_id,
                updated_at = excluded.updated_at
            """,
            (ref_date.isoformat(), batch_id, now_iso),
        )

        metrics["rows_written"] = (
            stats["branches_upserted"]
            + stats["customers_upserted"]
            + stats["loans_upserted"]
            + stats["repayments_upserted"]
            + stats["collections_upserted"]
            + stats["benchmarks_upserted"]
        )
        metrics["rows_quarantined"] = stats["quarantined"]

    LOGGER.info("Silver transform complete for %s: %s", batch_id, stats)
    return stats
