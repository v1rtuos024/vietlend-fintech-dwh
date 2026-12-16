-- =============================================================================
-- LAYER 3: GOLD (KIMBALL STAR SCHEMA DATA WAREHOUSE & BUSINESS DATA MARTS)
-- Purpose: Analytics-optimized dimensions, transaction & periodic snapshot
--          facts, composite/covering indexes, and business-ready Data Marts.
-- =============================================================================

PRAGMA foreign_keys = ON;

-- -----------------------------------------------------------------------------
-- DIMENSION TABLES
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS dim_date (
    date_key            INTEGER PRIMARY KEY, -- YYYYMMDD
    full_date           TEXT NOT NULL UNIQUE,
    year_num            INTEGER NOT NULL,
    quarter_num         INTEGER NOT NULL,
    month_num           INTEGER NOT NULL,
    year_month          TEXT NOT NULL,       -- YYYY-MM
    day_of_month        INTEGER NOT NULL,
    day_of_week         INTEGER NOT NULL,    -- 1=Mon .. 7=Sun
    is_weekend          INTEGER NOT NULL CHECK (is_weekend IN (0, 1)),
    is_month_end        INTEGER NOT NULL CHECK (is_month_end IN (0, 1)),
    is_vn_holiday       INTEGER NOT NULL CHECK (is_vn_holiday IN (0, 1))
);

CREATE TABLE IF NOT EXISTS dim_branch (
    branch_sk           INTEGER PRIMARY KEY,
    branch_code         TEXT NOT NULL,
    branch_name         TEXT NOT NULL,
    region              TEXT NOT NULL,
    province            TEXT NOT NULL,
    manager_name        TEXT NOT NULL,
    opened_date         TEXT NOT NULL,
    status              TEXT NOT NULL,
    valid_from          TEXT NOT NULL,
    valid_to            TEXT NOT NULL,
    is_current          INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dim_branch_code_curr
    ON dim_branch (branch_code, is_current);
CREATE INDEX IF NOT EXISTS idx_dim_branch_region
    ON dim_branch (region, province);

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_sk         INTEGER PRIMARY KEY,
    customer_id         TEXT NOT NULL,
    full_name           TEXT NOT NULL,
    national_id_masked  TEXT NOT NULL,
    phone_e164          TEXT NOT NULL,
    age_band            TEXT NOT NULL,
    gender              TEXT NOT NULL,
    province            TEXT NOT NULL,
    occupation          TEXT NOT NULL,
    monthly_income_vnd  INTEGER NOT NULL,
    credit_tier         TEXT NOT NULL,
    acquisition_channel TEXT NOT NULL,
    valid_from          TEXT NOT NULL,
    valid_to            TEXT NOT NULL,
    is_current          INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dim_customer_id_curr
    ON dim_customer (customer_id, is_current);
CREATE INDEX IF NOT EXISTS idx_dim_customer_tier
    ON dim_customer (credit_tier, province);

CREATE TABLE IF NOT EXISTS dim_collateral_type (
    collateral_sk           INTEGER PRIMARY KEY AUTOINCREMENT,
    collateral_type         TEXT NOT NULL UNIQUE,
    collateral_name_vn      TEXT NOT NULL,
    asset_category          TEXT NOT NULL,
    physical_custody_req    INTEGER NOT NULL CHECK (physical_custody_req IN (0, 1)),
    max_policy_ltv          REAL NOT NULL,
    annual_depreciation_rate REAL NOT NULL,
    market_liquidity_score  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_loan_product (
    product_sk          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_code        TEXT NOT NULL UNIQUE,
    product_name        TEXT NOT NULL,
    repayment_structure TEXT NOT NULL,
    target_segment      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_collector (
    collector_sk        INTEGER PRIMARY KEY AUTOINCREMENT,
    collector_id        TEXT NOT NULL UNIQUE,
    collector_name      TEXT NOT NULL,
    collector_team      TEXT NOT NULL
);

-- -----------------------------------------------------------------------------
-- FACT TABLES
-- -----------------------------------------------------------------------------

-- 1. Transaction Fact: Loan Originations / Disbursements
CREATE TABLE IF NOT EXISTS fact_loan_disbursements (
    loan_id                 TEXT PRIMARY KEY,
    disbursement_date_key   INTEGER NOT NULL,
    disbursement_date       TEXT NOT NULL,
    origination_month       TEXT NOT NULL,
    branch_sk               INTEGER NOT NULL,
    customer_sk             INTEGER NOT NULL,
    collateral_sk           INTEGER NOT NULL,
    product_sk              INTEGER NOT NULL,
    appraised_value_vnd     INTEGER NOT NULL,
    principal_vnd           INTEGER NOT NULL,
    ltv_ratio               REAL NOT NULL,
    interest_rate_monthly   REAL NOT NULL,
    mgmt_fee_rate_monthly   REAL NOT NULL,
    tenor_months            INTEGER NOT NULL,
    has_insurance           INTEGER NOT NULL,
    insurance_premium_vnd   INTEGER NOT NULL,
    current_loan_status     TEXT NOT NULL,
    FOREIGN KEY (disbursement_date_key) REFERENCES dim_date(date_key),
    FOREIGN KEY (branch_sk) REFERENCES dim_branch(branch_sk),
    FOREIGN KEY (customer_sk) REFERENCES dim_customer(customer_sk),
    FOREIGN KEY (collateral_sk) REFERENCES dim_collateral_type(collateral_sk),
    FOREIGN KEY (product_sk) REFERENCES dim_loan_product(product_sk)
);

CREATE INDEX IF NOT EXISTS idx_fact_disb_month_branch
    ON fact_loan_disbursements (origination_month, branch_sk, principal_vnd);
CREATE INDEX IF NOT EXISTS idx_fact_disb_customer
    ON fact_loan_disbursements (customer_sk, disbursement_date);
CREATE INDEX IF NOT EXISTS idx_fact_disb_status
    ON fact_loan_disbursements (current_loan_status, branch_sk);

-- 2. Transaction Fact: Repayment Events
CREATE TABLE IF NOT EXISTS fact_repayments (
    payment_id              TEXT PRIMARY KEY,
    loan_id                 TEXT NOT NULL,
    branch_sk               INTEGER NOT NULL,
    customer_sk             INTEGER NOT NULL,
    due_date_key            INTEGER NOT NULL,
    payment_date_key        INTEGER,
    due_date                TEXT NOT NULL,
    payment_date            TEXT,
    installment_no          INTEGER NOT NULL,
    days_late               INTEGER NOT NULL,
    scheduled_amount_vnd    INTEGER NOT NULL,
    principal_paid_vnd      INTEGER NOT NULL,
    interest_paid_vnd       INTEGER NOT NULL,
    fee_paid_vnd            INTEGER NOT NULL,
    penalty_paid_vnd        INTEGER NOT NULL,
    total_paid_vnd          INTEGER NOT NULL,
    payment_channel         TEXT NOT NULL,
    payment_status          TEXT NOT NULL,
    FOREIGN KEY (loan_id) REFERENCES fact_loan_disbursements(loan_id),
    FOREIGN KEY (branch_sk) REFERENCES dim_branch(branch_sk),
    FOREIGN KEY (customer_sk) REFERENCES dim_customer(customer_sk)
);

CREATE INDEX IF NOT EXISTS idx_fact_repay_paydate_status
    ON fact_repayments (payment_date, payment_status, branch_sk, total_paid_vnd);
CREATE INDEX IF NOT EXISTS idx_fact_repay_loan_inst
    ON fact_repayments (loan_id, installment_no);
CREATE INDEX IF NOT EXISTS idx_fact_repay_branch_due
    ON fact_repayments (branch_sk, due_date, payment_status);
CREATE INDEX IF NOT EXISTS idx_fact_repay_keyset
    ON fact_repayments (payment_date, payment_id);
CREATE INDEX IF NOT EXISTS idx_fact_repay_cust_status
    ON fact_repayments (customer_sk, payment_status, days_late);

-- 3. Periodic Snapshot Fact: Month-End Loan Portfolio & Delinquency State
CREATE TABLE IF NOT EXISTS fact_loan_monthly_snapshot (
    snapshot_month          TEXT NOT NULL,      -- YYYY-MM
    snapshot_date           TEXT NOT NULL,      -- YYYY-MM-DD
    loan_id                 TEXT NOT NULL,
    branch_sk               INTEGER NOT NULL,
    customer_sk             INTEGER NOT NULL,
    collateral_sk           INTEGER NOT NULL,
    months_on_book          INTEGER NOT NULL,   -- MOB (0..12+)
    outstanding_principal_vnd INTEGER NOT NULL,
    cumulative_paid_vnd     INTEGER NOT NULL,
    dpd                     INTEGER NOT NULL,   -- Days Past Due
    dpd_bucket              TEXT NOT NULL,      -- B0_CURRENT, B1_1_30, B2_31_60, B3_61_90, B4_NPL_90P
    is_par30                INTEGER NOT NULL CHECK (is_par30 IN (0, 1)),
    is_par90_npl            INTEGER NOT NULL CHECK (is_par90_npl IN (0, 1)),
    loan_status_eom         TEXT NOT NULL,
    PRIMARY KEY (snapshot_month, loan_id),
    FOREIGN KEY (loan_id) REFERENCES fact_loan_disbursements(loan_id),
    FOREIGN KEY (branch_sk) REFERENCES dim_branch(branch_sk),
    FOREIGN KEY (customer_sk) REFERENCES dim_customer(customer_sk),
    FOREIGN KEY (collateral_sk) REFERENCES dim_collateral_type(collateral_sk)
);

CREATE INDEX IF NOT EXISTS idx_fact_snap_month_branch_bucket
    ON fact_loan_monthly_snapshot (snapshot_month, branch_sk, dpd_bucket, outstanding_principal_vnd);
CREATE INDEX IF NOT EXISTS idx_fact_snap_loan_mob
    ON fact_loan_monthly_snapshot (loan_id, months_on_book);

-- 4. Transaction Fact: Debt Collection Activities
CREATE TABLE IF NOT EXISTS fact_collection_activities (
    activity_id             TEXT PRIMARY KEY,
    loan_id                 TEXT NOT NULL,
    branch_sk               INTEGER NOT NULL,
    customer_sk             INTEGER NOT NULL,
    collector_sk            INTEGER NOT NULL,
    activity_date_key       INTEGER NOT NULL,
    activity_date           TEXT NOT NULL,
    channel                 TEXT NOT NULL,
    dpd_at_contact          INTEGER NOT NULL,
    outcome                 TEXT NOT NULL,
    promise_amount_vnd      INTEGER NOT NULL,
    promise_date            TEXT,
    FOREIGN KEY (loan_id) REFERENCES fact_loan_disbursements(loan_id),
    FOREIGN KEY (collector_sk) REFERENCES dim_collector(collector_sk)
);

CREATE INDEX IF NOT EXISTS idx_fact_coll_loan_date
    ON fact_collection_activities (loan_id, activity_date);
CREATE INDEX IF NOT EXISTS idx_fact_coll_collector
    ON fact_collection_activities (collector_sk, activity_date, outcome);

-- -----------------------------------------------------------------------------
-- DATA MART VIEWS (SERVING LAYER FOR BI / EXECUTIVE REPORTING / ML)
-- -----------------------------------------------------------------------------

DROP VIEW IF EXISTS mart_branch_performance;
CREATE VIEW mart_branch_performance AS
WITH latest_snap AS (
    SELECT MAX(snapshot_month) AS max_month FROM fact_loan_monthly_snapshot
),
branch_disb AS (
    SELECT
        b.branch_code,
        b.branch_name,
        b.region,
        b.province,
        COUNT(d.loan_id) AS total_loans_disbursed,
        SUM(d.principal_vnd) AS total_disbursed_vnd,
        ROUND(AVG(d.principal_vnd), 0) AS avg_ticket_vnd,
        ROUND(AVG(d.ltv_ratio) * 100.0, 2) AS avg_ltv_pct,
        ROUND(100.0 * SUM(d.has_insurance) / COUNT(d.loan_id), 2) AS insurance_attach_pct,
        SUM(d.insurance_premium_vnd) AS total_insurance_premium_vnd
    FROM fact_loan_disbursements d
    JOIN dim_branch b ON d.branch_sk = b.branch_sk
    GROUP BY b.branch_code, b.branch_name, b.region, b.province
),
branch_aum AS (
    SELECT
        b.branch_code,
        SUM(s.outstanding_principal_vnd) AS active_aum_vnd,
        SUM(CASE WHEN s.is_par30 = 1 THEN s.outstanding_principal_vnd ELSE 0 END) AS par30_aum_vnd,
        SUM(CASE WHEN s.is_par90_npl = 1 THEN s.outstanding_principal_vnd ELSE 0 END) AS npl_aum_vnd,
        COUNT(CASE WHEN s.outstanding_principal_vnd > 0 THEN 1 END) AS active_loan_count
    FROM fact_loan_monthly_snapshot s
    JOIN latest_snap ls ON s.snapshot_month = ls.max_month
    JOIN dim_branch b ON s.branch_sk = b.branch_sk
    GROUP BY b.branch_code
),
branch_rev AS (
    SELECT
        b.branch_code,
        SUM(r.interest_paid_vnd + r.fee_paid_vnd + r.penalty_paid_vnd) AS collected_revenue_vnd
    FROM fact_repayments r
    JOIN dim_branch b ON r.branch_sk = b.branch_sk
    WHERE r.payment_status IN ('PAID', 'PARTIAL')
    GROUP BY b.branch_code
)
SELECT
    bd.branch_code,
    bd.branch_name,
    bd.region,
    bd.province,
    bd.total_loans_disbursed,
    COALESCE(ba.active_loan_count, 0) AS active_loan_count,
    bd.total_disbursed_vnd,
    COALESCE(ba.active_aum_vnd, 0) AS active_aum_vnd,
    bd.avg_ticket_vnd,
    bd.avg_ltv_pct,
    bd.insurance_attach_pct,
    COALESCE(br.collected_revenue_vnd, 0) + bd.total_insurance_premium_vnd AS total_gross_revenue_vnd,
    ROUND(100.0 * COALESCE(ba.par30_aum_vnd, 0) / NULLIF(ba.active_aum_vnd, 0), 2) AS par30_rate_pct,
    ROUND(100.0 * COALESCE(ba.npl_aum_vnd, 0) / NULLIF(ba.active_aum_vnd, 0), 2) AS npl_rate_pct
FROM branch_disb bd
LEFT JOIN branch_aum ba ON bd.branch_code = ba.branch_code
LEFT JOIN branch_rev br ON bd.branch_code = br.branch_code;

DROP VIEW IF EXISTS mart_vintage_cohort_analysis;
CREATE VIEW mart_vintage_cohort_analysis AS
WITH cohort_size AS (
    SELECT
        origination_month,
        COUNT(*) AS cohort_loan_count,
        SUM(principal_vnd) AS cohort_orig_principal_vnd
    FROM fact_loan_disbursements
    GROUP BY origination_month
)
SELECT
    d.origination_month,
    s.months_on_book AS mob,
    cs.cohort_loan_count,
    cs.cohort_orig_principal_vnd,
    SUM(s.outstanding_principal_vnd) AS remaining_principal_vnd,
    SUM(CASE WHEN s.is_par30 = 1 THEN s.outstanding_principal_vnd ELSE 0 END) AS par30_principal_vnd,
    SUM(CASE WHEN s.is_par90_npl = 1 THEN s.outstanding_principal_vnd ELSE 0 END) AS npl_principal_vnd,
    ROUND(100.0 * SUM(CASE WHEN s.is_par30 = 1 THEN s.outstanding_principal_vnd ELSE 0 END)
          / NULLIF(cs.cohort_orig_principal_vnd, 0), 2) AS vintage_par30_pct,
    ROUND(100.0 * SUM(CASE WHEN s.is_par90_npl = 1 THEN s.outstanding_principal_vnd ELSE 0 END)
          / NULLIF(cs.cohort_orig_principal_vnd, 0), 2) AS vintage_npl_pct
FROM fact_loan_monthly_snapshot s
JOIN fact_loan_disbursements d ON s.loan_id = d.loan_id
JOIN cohort_size cs ON d.origination_month = cs.origination_month
GROUP BY d.origination_month, s.months_on_book, cs.cohort_loan_count, cs.cohort_orig_principal_vnd;

DROP VIEW IF EXISTS mart_collection_efficiency;
CREATE VIEW mart_collection_efficiency AS
WITH attributed AS (
    SELECT
        c.activity_id,
        c.collector_sk,
        c.channel,
        c.outcome,
        c.promise_amount_vnd,
        CASE
            WHEN EXISTS (
                SELECT 1
                FROM fact_repayments r
                WHERE r.loan_id = c.loan_id
                  AND r.payment_status IN ('PAID', 'PARTIAL')
                  AND r.payment_date IS NOT NULL
                  AND r.payment_date >= c.activity_date
                  AND julianday(r.payment_date) - julianday(c.activity_date) <= 7
            ) THEN 1 ELSE 0
        END AS cured_within_7d,
        COALESCE((
            SELECT SUM(r.total_paid_vnd)
            FROM fact_repayments r
            WHERE r.loan_id = c.loan_id
              AND r.payment_status IN ('PAID', 'PARTIAL')
              AND r.payment_date IS NOT NULL
              AND r.payment_date >= c.activity_date
              AND julianday(r.payment_date) - julianday(c.activity_date) <= 7
        ), 0) AS attributed_recovery_vnd
    FROM fact_collection_activities c
)
SELECT
    col.collector_id,
    col.collector_name,
    col.collector_team,
    COUNT(*) AS total_touchpoints,
    SUM(CASE WHEN a.outcome IN ('PROMISE_TO_PAY', 'PAID_ON_SPOT') THEN 1 ELSE 0 END) AS contact_success_cnt,
    SUM(CASE WHEN a.outcome = 'PROMISE_TO_PAY' THEN 1 ELSE 0 END) AS ptp_cnt,
    SUM(CASE WHEN a.outcome = 'PROMISE_TO_PAY' AND a.cured_within_7d = 1 THEN 1 ELSE 0 END) AS ptp_kept_cnt,
    ROUND(100.0 * SUM(CASE WHEN a.outcome = 'PROMISE_TO_PAY' AND a.cured_within_7d = 1 THEN 1 ELSE 0 END)
          / NULLIF(SUM(CASE WHEN a.outcome = 'PROMISE_TO_PAY' THEN 1 ELSE 0 END), 0), 2) AS ptp_kept_rate_pct,
    ROUND(100.0 * SUM(a.cured_within_7d) / COUNT(*), 2) AS overall_7d_cure_rate_pct,
    SUM(a.attributed_recovery_vnd) AS total_attributed_recovery_vnd
FROM attributed a
JOIN dim_collector col ON a.collector_sk = col.collector_sk
GROUP BY col.collector_id, col.collector_name, col.collector_team;

DROP VIEW IF EXISTS mart_ml_default_features;
CREATE VIEW mart_ml_default_features AS
WITH latest_snap AS (
    SELECT MAX(snapshot_month) AS max_month FROM fact_loan_monthly_snapshot
),
pay_stats AS (
    SELECT
        loan_id,
        COUNT(*) AS total_installments_due,
        SUM(CASE WHEN payment_status = 'PAID' THEN 1 ELSE 0 END) AS paid_installments,
        SUM(CASE WHEN payment_status = 'UNPAID' THEN 1 ELSE 0 END) AS unpaid_installments,
        ROUND(AVG(CASE WHEN days_late > 0 THEN days_late ELSE 0 END), 2) AS avg_days_late,
        MAX(days_late) AS max_days_late
    FROM fact_repayments
    GROUP BY loan_id
),
coll_stats AS (
    SELECT
        loan_id,
        COUNT(*) AS collection_contacts_cnt,
        SUM(CASE WHEN outcome = 'REFUSED' THEN 1 ELSE 0 END) AS refused_contacts_cnt
    FROM fact_collection_activities
    GROUP BY loan_id
),
cust_history AS (
    SELECT
        customer_sk,
        COUNT(*) AS customer_loan_count
    FROM fact_loan_disbursements
    GROUP BY customer_sk
)
SELECT
    d.loan_id,
    c.customer_id,
    c.credit_tier,
    c.age_band,
    c.monthly_income_vnd,
    b.branch_code,
    b.region,
    ct.collateral_type,
    ct.annual_depreciation_rate,
    d.principal_vnd,
    d.appraised_value_vnd,
    d.ltv_ratio,
    ROUND(1.0 * d.principal_vnd / NULLIF(c.monthly_income_vnd, 0), 2) AS loan_to_monthly_income_ratio,
    d.tenor_months,
    d.has_insurance,
    COALESCE(ch.customer_loan_count, 1) AS customer_loan_count,
    COALESCE(ps.total_installments_due, 0) AS total_installments_due,
    COALESCE(ps.unpaid_installments, 0) AS unpaid_installments,
    COALESCE(ps.avg_days_late, 0.0) AS avg_days_late,
    COALESCE(ps.max_days_late, 0) AS max_days_late,
    COALESCE(cs.collection_contacts_cnt, 0) AS collection_contacts_cnt,
    COALESCE(cs.refused_contacts_cnt, 0) AS refused_contacts_cnt,
    s.outstanding_principal_vnd,
    s.dpd AS current_dpd,
    s.dpd_bucket AS current_dpd_bucket,
    s.is_par30 AS target_is_par30,
    s.is_par90_npl AS target_is_npl
FROM fact_loan_disbursements d
JOIN dim_customer c ON d.customer_sk = c.customer_sk
JOIN dim_branch b ON d.branch_sk = b.branch_sk
JOIN dim_collateral_type ct ON d.collateral_sk = ct.collateral_sk
JOIN fact_loan_monthly_snapshot s ON d.loan_id = s.loan_id
JOIN latest_snap ls ON s.snapshot_month = ls.max_month
LEFT JOIN pay_stats ps ON d.loan_id = ps.loan_id
LEFT JOIN coll_stats cs ON d.loan_id = cs.loan_id
LEFT JOIN cust_history ch ON d.customer_sk = ch.customer_sk;
