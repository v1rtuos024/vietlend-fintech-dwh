"""Automated Data Quality (DQ) & Financial Reconciliation Framework."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER, utc_now_iso


def run_data_quality_checks(
    conn: sqlite3.Connection,
    cfg: dict[str, Any],
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Execute automated DQ assertions across Bronze, Silver, and Gold layers."""
    dq_cfg = cfg["data_quality"]
    max_ltv = float(cfg["business_rules"]["max_allowed_ltv"])
    checks: list[dict[str, Any]] = []

    def add_check(name: str, category: str, passed: bool, observed: Any, expected: Any, detail: str) -> None:
        checks.append({
            "check_name": name,
            "category": category,
            "status": "PASS" if passed else "FAIL",
            "observed": observed,
            "expected": expected,
            "detail": detail,
        })

    # 1. Minimum volume completeness check
    gold_loans = conn.execute("SELECT COUNT(*) FROM fact_loan_disbursements").fetchone()[0]
    add_check(
        "gold_loan_volume_threshold",
        "COMPLETENESS",
        gold_loans >= dq_cfg["min_expected_loans"],
        gold_loans,
        f">= {dq_cfg['min_expected_loans']}",
        "Ensures Gold fact_loan_disbursements meets minimum expected contract volume.",
    )

    # 2. Financial reconciliation: Silver vs Gold principal disbursed
    silver_prin = conn.execute("SELECT COALESCE(SUM(principal_vnd), 0) FROM silver_loan_contracts").fetchone()[0]
    gold_prin = conn.execute("SELECT COALESCE(SUM(principal_vnd), 0) FROM fact_loan_disbursements").fetchone()[0]
    diff_prin = abs(silver_prin - gold_prin)
    add_check(
        "reconcile_disbursed_principal_silver_vs_gold",
        "FINANCIAL_RECONCILIATION",
        diff_prin <= dq_cfg["max_reconciliation_diff_vnd"],
        {"silver_vnd": silver_prin, "gold_vnd": gold_prin, "diff_vnd": diff_prin},
        "diff == 0 VND",
        "Zero-drift reconciliation between Silver contracts and Gold disbursement fact.",
    )

    # 3. Financial reconciliation: Silver vs Gold total repayments
    silver_paid = conn.execute("SELECT COALESCE(SUM(total_paid_vnd), 0) FROM silver_repayments").fetchone()[0]
    gold_paid = conn.execute("SELECT COALESCE(SUM(total_paid_vnd), 0) FROM fact_repayments").fetchone()[0]
    diff_paid = abs(silver_paid - gold_paid)
    add_check(
        "reconcile_total_repayments_silver_vs_gold",
        "FINANCIAL_RECONCILIATION",
        diff_paid <= dq_cfg["max_reconciliation_diff_vnd"],
        {"silver_vnd": silver_paid, "gold_vnd": gold_paid, "diff_vnd": diff_paid},
        "diff == 0 VND",
        "Zero-drift reconciliation between Silver and Gold repayment facts.",
    )

    # 4. Quarantine SLA & verification that corrupt rows were caught
    quarantined_cnt = conn.execute("SELECT COUNT(*) FROM dq_quarantine").fetchone()[0]
    bronze_total = (
        conn.execute("SELECT COUNT(*) FROM bronze_loan_contracts").fetchone()[0]
        + conn.execute("SELECT COUNT(*) FROM bronze_repayments").fetchone()[0]
        + conn.execute("SELECT COUNT(*) FROM bronze_customers").fetchone()[0]
    )
    q_rate = round(quarantined_cnt / max(1, bronze_total), 6)
    add_check(
        "quarantine_rate_within_sla_and_active",
        "INGESTION_HYGIENE",
        0 < quarantined_cnt and q_rate <= dq_cfg["max_quarantine_rate"],
        {"quarantined_rows": quarantined_cnt, "quarantine_rate": q_rate},
        f"0 < rate <= {dq_cfg['max_quarantine_rate']}",
        "Verifies corrupt records were isolated in dq_quarantine without breaching SLA.",
    )

    # 5. Policy compliance: LTV <= 90% in Gold
    ltv_breaches = conn.execute(
        "SELECT COUNT(*) FROM fact_loan_disbursements WHERE ltv_ratio <= 0 OR ltv_ratio > ?",
        (max_ltv,),
    ).fetchone()[0]
    add_check(
        "gold_ltv_policy_bounds",
        "BUSINESS_RULE",
        ltv_breaches == 0,
        ltv_breaches,
        0,
        f"All Gold loans must satisfy 0 < LTV <= {max_ltv:.0%}.",
    )

    # 6. Non-negative balances in snapshot fact
    neg_bal = conn.execute(
        "SELECT COUNT(*) FROM fact_loan_monthly_snapshot WHERE outstanding_principal_vnd < 0 OR dpd < 0"
    ).fetchone()[0]
    add_check(
        "snapshot_non_negative_balances_and_dpd",
        "VALIDITY",
        neg_bal == 0,
        neg_bal,
        0,
        "Outstanding principal and DPD must never be negative.",
    )

    # 7. SCD Type 2 uniqueness of current rows (exactly 1 is_current=1 per natural key)
    multi_curr_cust = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT customer_id FROM dim_customer WHERE is_current = 1
             GROUP BY customer_id HAVING COUNT(*) != 1
        )
        """
    ).fetchone()[0]
    scd2_hist_cust = conn.execute("SELECT COUNT(*) FROM dim_customer WHERE is_current = 0").fetchone()[0]
    add_check(
        "scd2_customer_single_active_and_history_preserved",
        "SCD2_INTEGRITY",
        multi_curr_cust == 0 and scd2_hist_cust > 0,
        {"multi_active_keys": multi_curr_cust, "historical_versions": scd2_hist_cust},
        "multi_active == 0 and historical_versions > 0",
        "Each customer has exactly 1 active SCD2 row and delta changes created historical versions.",
    )

    # 8. SCD Type 2 branch history preserved
    multi_curr_br = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT branch_code FROM dim_branch WHERE is_current = 1
             GROUP BY branch_code HAVING COUNT(*) != 1
        )
        """
    ).fetchone()[0]
    scd2_hist_br = conn.execute("SELECT COUNT(*) FROM dim_branch WHERE is_current = 0").fetchone()[0]
    add_check(
        "scd2_branch_single_active_and_history_preserved",
        "SCD2_INTEGRITY",
        multi_curr_br == 0 and scd2_hist_br > 0,
        {"multi_active_keys": multi_curr_br, "historical_versions": scd2_hist_br},
        "multi_active == 0 and historical_versions > 0",
        "Each branch has exactly 1 active SCD2 row and manager transfers created historical versions.",
    )

    # 9. Referential integrity across Gold facts
    orphan_fact_keys = conn.execute(
        """
        SELECT COUNT(*) FROM fact_loan_disbursements d
         LEFT JOIN dim_branch b ON d.branch_sk = b.branch_sk
         LEFT JOIN dim_customer c ON d.customer_sk = c.customer_sk
         LEFT JOIN dim_collateral_type ct ON d.collateral_sk = ct.collateral_sk
        WHERE b.branch_sk IS NULL OR c.customer_sk IS NULL OR ct.collateral_sk IS NULL
        """
    ).fetchone()[0]
    add_check(
        "gold_star_schema_referential_integrity",
        "REFERENTIAL_INTEGRITY",
        orphan_fact_keys == 0,
        orphan_fact_keys,
        0,
        "Every fact_loan_disbursements record resolves cleanly to all Star Schema dimensions.",
    )

    # 10. Phone E.164 normalization check in Silver
    bad_phones = conn.execute(
        "SELECT COUNT(*) FROM silver_customers_scd2 WHERE phone_e164 NOT LIKE '+84%'"
    ).fetchone()[0]
    add_check(
        "silver_phone_e164_standardization",
        "STANDARDIZATION",
        bad_phones == 0,
        bad_phones,
        0,
        "All customer phone numbers standardized to Vietnamese E.164 (+84...) format.",
    )

    # 11. PII masking check (no raw 12-digit national IDs exposed in Gold dim_customer)
    exposed_pii = conn.execute(
        "SELECT COUNT(*) FROM dim_customer WHERE national_id_masked NOT LIKE '%*%'"
    ).fetchone()[0]
    add_check(
        "gold_pii_national_id_masked",
        "SECURITY_GOVERNANCE",
        exposed_pii == 0,
        exposed_pii,
        0,
        "National IDs (CCCD) must be masked before entering Gold analytics dimensions.",
    )

    # 12. Snapshot coverage in latest month
    latest_m = conn.execute("SELECT MAX(snapshot_month) FROM fact_loan_monthly_snapshot").fetchone()[0]
    latest_snap_cnt = conn.execute(
        "SELECT COUNT(*) FROM fact_loan_monthly_snapshot WHERE snapshot_month = ?",
        (latest_m,),
    ).fetchone()[0]
    add_check(
        "latest_snapshot_full_portfolio_coverage",
        "COMPLETENESS",
        latest_snap_cnt == gold_loans,
        {"latest_month": latest_m, "snapshot_loans": latest_snap_cnt, "total_loans": gold_loans},
        f"snapshot_loans == {gold_loans}",
        "Latest month-end portfolio snapshot covers 100% of originated loans.",
    )

    passed_cnt = sum(1 for c in checks if c["status"] == "PASS")
    quarantine_breakdown = [
        dict(r)
        for r in conn.execute(
            """
            SELECT source_table, rule_violated, COUNT(*) AS row_count
              FROM dq_quarantine
             GROUP BY source_table, rule_violated
             ORDER BY row_count DESC, source_table
            """
        ).fetchall()
    ]

    report = {
        "generated_at": utc_now_iso(),
        "overall_status": "PASS" if passed_cnt == len(checks) else "FAIL",
        "passed_checks": passed_cnt,
        "total_checks": len(checks),
        "pass_rate_pct": round(100.0 * passed_cnt / len(checks), 2),
        "checks": checks,
        "quarantine_breakdown": quarantine_breakdown,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    LOGGER.info(
        "Data Quality audit complete: %s (%d/%d passed)",
        report["overall_status"],
        passed_cnt,
        len(checks),
    )
    return report
