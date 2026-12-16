"""Gold Warehouse Loader: Kimball Star Schema Dimensions, Facts & Monthly Portfolio Snapshots."""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta
from typing import Any

from src.utils.db import LOGGER, etl_job_audit

VN_FIXED_HOLIDAYS = {
    (1, 1),   # Tết Dương lịch
    (4, 30),  # Ngày Giải phóng miền Nam
    (5, 1),   # Quốc tế Lao động
    (9, 2),   # Quốc khánh
    (9, 3),   # Nghỉ lễ Quốc khánh
}

COLLATERAL_CATALOG = {
    "MOTO_REG": ("Đăng ký / Cavet xe máy", "VEHICLE_TITLE", 0),
    "CAR_REG": ("Đăng ký / Cavet ô tô", "VEHICLE_TITLE", 0),
    "MOTO_PHYS": ("Cầm cố xe máy (lưu kho)", "VEHICLE_PHYSICAL", 1),
    "GOLD_JEWELRY": ("Vàng / Trang sức", "PRECIOUS_METAL", 1),
    "ELECTRONICS": ("Điện thoại / Laptop cao cấp", "CONSUMER_ELECTRONICS", 1),
}

PRODUCT_CATALOG = {
    "LN_MOTO_CAVET": ("Vay bằng đăng ký xe máy", "EQUAL_INSTALLMENT", "MASS_RETAIL"),
    "LN_CAR_CAVET": ("Vay bằng đăng ký ô tô", "EQUAL_INSTALLMENT", "AFFLUENT_SME"),
    "LN_MOTO_HOLD": ("Cầm cố xe máy nhanh", "EQUAL_INSTALLMENT", "MASS_RETAIL"),
    "LN_GOLD_PAWN": ("Cầm cố vàng / trang sức", "EQUAL_INSTALLMENT", "SECURED_LIQUID"),
    "LN_DEVICE_PAWN": ("Cầm cố thiết bị công nghệ", "EQUAL_INSTALLMENT", "YOUNG_URBAN"),
}


def _populate_dim_date(conn: sqlite3.Connection, start_year: int = 2025, end_year: int = 2028) -> int:
    cur = date(start_year, 1, 1)
    end = date(end_year, 12, 31)
    rows = []
    while cur <= end:
        last_day = calendar.monthrange(cur.year, cur.month)[1]
        dow = cur.isoweekday()
        rows.append((
            int(cur.strftime("%Y%m%d")),
            cur.isoformat(),
            cur.year,
            (cur.month - 1) // 3 + 1,
            cur.month,
            cur.strftime("%Y-%m"),
            cur.day,
            dow,
            1 if dow >= 6 else 0,
            1 if cur.day == last_day else 0,
            1 if (cur.month, cur.day) in VN_FIXED_HOLIDAYS else 0,
        ))
        cur += timedelta(days=1)

    conn.executemany(
        """
        INSERT OR IGNORE INTO dim_date
            (date_key, full_date, year_num, quarter_num, month_num, year_month,
             day_of_month, day_of_week, is_weekend, is_month_end, is_vn_holiday)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)


def _month_end_dates(start_ym: str, end_dt: date) -> list[tuple[str, date]]:
    sy, sm = map(int, start_ym.split("-"))
    y, m = sy, sm
    res = []
    while (y, m) <= (end_dt.year, end_dt.month):
        last_day = calendar.monthrange(y, m)[1]
        snap_dt = min(date(y, m, last_day), end_dt)
        res.append((f"{y:04d}-{m:02d}", snap_dt))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return res


def _dpd_bucket(dpd: int) -> str:
    if dpd <= 0:
        return "B0_CURRENT"
    if dpd <= 30:
        return "B1_1_30"
    if dpd <= 60:
        return "B2_31_60"
    if dpd <= 90:
        return "B3_61_90"
    return "B4_NPL_90P"


def build_gold_warehouse(conn: sqlite3.Connection, batch_id: str, cfg: dict[str, Any]) -> dict[str, int]:
    """Rebuild/refresh Kimball Star Schema Dimensions, Facts, and Monthly Portfolio Snapshots."""
    as_of_dt = date.fromisoformat(cfg["snapshot_as_of_date"])
    counts: dict[str, int] = {}

    with etl_job_audit(conn, "gold_star_schema_build", batch_id, "GOLD") as metrics:
        # 1. Dimensions
        _populate_dim_date(conn)

        # Clear facts first (respecting FK order) for deterministic idempotent Gold rebuild
        conn.execute("DELETE FROM fact_collection_activities;")
        conn.execute("DELETE FROM fact_loan_monthly_snapshot;")
        conn.execute("DELETE FROM fact_repayments;")
        conn.execute("DELETE FROM fact_loan_disbursements;")

        # Sync SCD2 dimensions preserving surrogate keys from Silver
        conn.execute("DELETE FROM dim_branch;")
        conn.execute(
            """
            INSERT INTO dim_branch
                (branch_sk, branch_code, branch_name, region, province, manager_name,
                 opened_date, status, valid_from, valid_to, is_current)
            SELECT branch_sk, branch_code, branch_name, region, province, manager_name,
                   opened_date, status, valid_from, valid_to, is_current
              FROM silver_branches_scd2
            """
        )

        conn.execute("DELETE FROM dim_customer;")
        conn.execute(
            """
            INSERT INTO dim_customer
                (customer_sk, customer_id, full_name, national_id_masked, phone_e164,
                 age_band, gender, province, occupation, monthly_income_vnd,
                 credit_tier, acquisition_channel, valid_from, valid_to, is_current)
            SELECT customer_sk, customer_id, full_name, national_id_masked, phone_e164,
                   age_band, gender, province, occupation, monthly_income_vnd,
                   credit_tier, acquisition_channel, valid_from, valid_to, is_current
              FROM silver_customers_scd2
            """
        )

        # Collateral dimension enriched with latest external JSON benchmark
        latest_bm = conn.execute(
            """
            SELECT collateral_type, annual_depreciation_rate, max_policy_ltv, market_liquidity_score
              FROM silver_market_benchmarks
             WHERE as_of_month = (SELECT MAX(as_of_month) FROM silver_market_benchmarks)
            """
        ).fetchall()
        bm_map = {r["collateral_type"]: dict(r) for r in latest_bm}

        for ctype, (vn_name, category, custody) in COLLATERAL_CATALOG.items():
            bm = bm_map.get(ctype, {"annual_depreciation_rate": 0.15, "max_policy_ltv": 0.80, "market_liquidity_score": 85})
            conn.execute(
                """
                INSERT INTO dim_collateral_type
                    (collateral_type, collateral_name_vn, asset_category, physical_custody_req,
                     max_policy_ltv, annual_depreciation_rate, market_liquidity_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(collateral_type) DO UPDATE SET
                    max_policy_ltv = excluded.max_policy_ltv,
                    annual_depreciation_rate = excluded.annual_depreciation_rate,
                    market_liquidity_score = excluded.market_liquidity_score
                """,
                (
                    ctype, vn_name, category, custody,
                    bm["max_policy_ltv"], bm["annual_depreciation_rate"], bm["market_liquidity_score"],
                ),
            )

        for pcode, (pname, repay_struct, seg) in PRODUCT_CATALOG.items():
            conn.execute(
                """
                INSERT INTO dim_loan_product
                    (product_code, product_name, repayment_structure, target_segment)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(product_code) DO UPDATE SET
                    product_name = excluded.product_name
                """,
                (pcode, pname, repay_struct, seg),
            )

        collectors = conn.execute(
            "SELECT DISTINCT collector_id, collector_name, collector_team FROM silver_collections"
        ).fetchall()
        for c in collectors:
            conn.execute(
                """
                INSERT INTO dim_collector (collector_id, collector_name, collector_team)
                VALUES (?, ?, ?)
                ON CONFLICT(collector_id) DO UPDATE SET
                    collector_name = excluded.collector_name,
                    collector_team = excluded.collector_team
                """,
                (c["collector_id"], c["collector_name"], c["collector_team"]),
            )

        # 2. fact_loan_disbursements (Point-in-time SCD2 join!)
        conn.execute(
            """
            INSERT INTO fact_loan_disbursements
                (loan_id, disbursement_date_key, disbursement_date, origination_month,
                 branch_sk, customer_sk, collateral_sk, product_sk,
                 appraised_value_vnd, principal_vnd, ltv_ratio,
                 interest_rate_monthly, mgmt_fee_rate_monthly, tenor_months,
                 has_insurance, insurance_premium_vnd, current_loan_status)
            SELECT
                l.loan_id,
                CAST(REPLACE(l.disbursement_date, '-', '') AS INTEGER) AS disbursement_date_key,
                l.disbursement_date,
                SUBSTR(l.disbursement_date, 1, 7) AS origination_month,
                COALESCE(
                    (SELECT b.branch_sk FROM dim_branch b
                      WHERE b.branch_code = l.branch_code
                        AND l.disbursement_date BETWEEN b.valid_from AND b.valid_to
                      ORDER BY b.valid_from DESC LIMIT 1),
                    (SELECT b.branch_sk FROM dim_branch b
                      WHERE b.branch_code = l.branch_code
                      ORDER BY b.valid_from ASC LIMIT 1)
                ) AS branch_sk,
                COALESCE(
                    (SELECT c.customer_sk FROM dim_customer c
                      WHERE c.customer_id = l.customer_id
                        AND l.disbursement_date BETWEEN c.valid_from AND c.valid_to
                      ORDER BY c.valid_from DESC LIMIT 1),
                    (SELECT c.customer_sk FROM dim_customer c
                      WHERE c.customer_id = l.customer_id
                      ORDER BY c.valid_from ASC LIMIT 1)
                ) AS customer_sk,
                ct.collateral_sk,
                lp.product_sk,
                l.appraised_value_vnd,
                l.principal_vnd,
                l.ltv_ratio,
                l.interest_rate_monthly,
                l.mgmt_fee_rate_monthly,
                l.tenor_months,
                l.has_insurance,
                l.insurance_premium_vnd,
                l.loan_status
            FROM silver_loan_contracts l
            JOIN dim_collateral_type ct ON l.collateral_type = ct.collateral_type
            JOIN dim_loan_product lp ON l.product_code = lp.product_code
            """
        )
        counts["fact_loan_disbursements"] = conn.execute("SELECT COUNT(*) FROM fact_loan_disbursements").fetchone()[0]

        # 3. fact_repayments
        conn.execute(
            """
            INSERT INTO fact_repayments
                (payment_id, loan_id, branch_sk, customer_sk, due_date_key, payment_date_key,
                 due_date, payment_date, installment_no, days_late, scheduled_amount_vnd,
                 principal_paid_vnd, interest_paid_vnd, fee_paid_vnd, penalty_paid_vnd,
                 total_paid_vnd, payment_channel, payment_status)
            SELECT
                r.payment_id,
                r.loan_id,
                d.branch_sk,
                d.customer_sk,
                CAST(REPLACE(r.due_date, '-', '') AS INTEGER) AS due_date_key,
                CASE WHEN r.payment_date IS NOT NULL
                     THEN CAST(REPLACE(r.payment_date, '-', '') AS INTEGER)
                     ELSE NULL END AS payment_date_key,
                r.due_date,
                r.payment_date,
                r.installment_no,
                r.days_late,
                r.scheduled_amount_vnd,
                r.principal_paid_vnd,
                r.interest_paid_vnd,
                r.fee_paid_vnd,
                r.penalty_paid_vnd,
                r.total_paid_vnd,
                r.payment_channel,
                r.payment_status
            FROM silver_repayments r
            JOIN fact_loan_disbursements d ON r.loan_id = d.loan_id
            """
        )
        counts["fact_repayments"] = conn.execute("SELECT COUNT(*) FROM fact_repayments").fetchone()[0]

        # 4. fact_collection_activities
        conn.execute(
            """
            INSERT INTO fact_collection_activities
                (activity_id, loan_id, branch_sk, customer_sk, collector_sk,
                 activity_date_key, activity_date, channel, dpd_at_contact,
                 outcome, promise_amount_vnd, promise_date)
            SELECT
                c.activity_id,
                c.loan_id,
                d.branch_sk,
                d.customer_sk,
                dc.collector_sk,
                CAST(REPLACE(c.activity_date, '-', '') AS INTEGER) AS activity_date_key,
                c.activity_date,
                c.channel,
                c.dpd_at_contact,
                c.outcome,
                c.promise_amount_vnd,
                c.promise_date
            FROM silver_collections c
            JOIN fact_loan_disbursements d ON c.loan_id = d.loan_id
            JOIN dim_collector dc ON c.collector_id = dc.collector_id
            """
        )
        counts["fact_collection_activities"] = conn.execute("SELECT COUNT(*) FROM fact_collection_activities").fetchone()[0]

        # 5. fact_loan_monthly_snapshot (Periodic Snapshot Grain: Loan x Month-End)
        # Compute accurate historical DPD & remaining principal at every month-end
        loans = conn.execute(
            """
            SELECT loan_id, disbursement_date, origination_month, branch_sk, customer_sk,
                   collateral_sk, principal_vnd
              FROM fact_loan_disbursements
            """
        ).fetchall()

        pays_by_loan: dict[str, list[tuple[date, date | None, int, int, str]]] = {}
        for pr in conn.execute(
            """
            SELECT loan_id, due_date, payment_date, principal_paid_vnd, total_paid_vnd, payment_status
              FROM fact_repayments
             ORDER BY loan_id, due_date
            """
        ).fetchall():
            pays_by_loan.setdefault(pr["loan_id"], []).append((
                date.fromisoformat(pr["due_date"]),
                date.fromisoformat(pr["payment_date"]) if pr["payment_date"] else None,
                int(pr["principal_paid_vnd"]),
                int(pr["total_paid_vnd"]),
                pr["payment_status"],
            ))

        snap_rows = []
        for ln in loans:
            lid = ln["loan_id"]
            orig_ym = ln["origination_month"]
            orig_y, orig_m = map(int, orig_ym.split("-"))
            principal = int(ln["principal_vnd"])
            loan_pays = pays_by_loan.get(lid, [])

            for ym, snap_dt in _month_end_dates(orig_ym, as_of_dt):
                sy, sm = map(int, ym.split("-"))
                mob = (sy - orig_y) * 12 + (sm - orig_m)

                paid_principal = 0
                cum_total_paid = 0
                earliest_overdue_due: date | None = None

                for due_dt, pay_dt, p_paid, tot_paid, p_status in loan_pays:
                    if pay_dt is not None and pay_dt <= snap_dt:
                        paid_principal += p_paid
                        cum_total_paid += tot_paid

                    # Was this installment due on or before snap_dt AND still unpaid as of snap_dt?
                    if due_dt <= snap_dt:
                        settled_by_snap = (
                            p_status == "PAID" and pay_dt is not None and pay_dt <= snap_dt
                        )
                        if not settled_by_snap:
                            if earliest_overdue_due is None or due_dt < earliest_overdue_due:
                                earliest_overdue_due = due_dt

                outstanding = max(0, principal - paid_principal)
                dpd = 0 if (outstanding == 0 or earliest_overdue_due is None) else max(0, (snap_dt - earliest_overdue_due).days)
                bucket = _dpd_bucket(dpd)
                is_par30 = 1 if (outstanding > 0 and dpd >= 31) else 0
                is_npl = 1 if (outstanding > 0 and dpd >= 91) else 0

                if outstanding == 0:
                    eom_status = "CLOSED"
                elif dpd >= 180:
                    eom_status = "WRITTEN_OFF"
                elif dpd > 90:
                    eom_status = "NPL"
                elif dpd >= 1:
                    eom_status = "DELINQUENT"
                else:
                    eom_status = "ACTIVE"

                snap_rows.append((
                    ym, snap_dt.isoformat(), lid, ln["branch_sk"], ln["customer_sk"],
                    ln["collateral_sk"], mob, outstanding, cum_total_paid, dpd,
                    bucket, is_par30, is_npl, eom_status,
                ))

        conn.executemany(
            """
            INSERT INTO fact_loan_monthly_snapshot
                (snapshot_month, snapshot_date, loan_id, branch_sk, customer_sk, collateral_sk,
                 months_on_book, outstanding_principal_vnd, cumulative_paid_vnd, dpd,
                 dpd_bucket, is_par30, is_par90_npl, loan_status_eom)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            snap_rows,
        )
        counts["fact_loan_monthly_snapshot"] = len(snap_rows)

        # Update query planner statistics
        conn.execute("ANALYZE;")

        metrics["rows_read"] = len(loans) + counts["fact_repayments"] + counts["fact_collection_activities"]
        metrics["rows_written"] = sum(counts.values())

    LOGGER.info("Gold Star Schema build complete: %s", counts)
    return counts
