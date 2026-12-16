-- =============================================================================
-- LAYER 2: SILVER (CLEANSED, CONFORMED, DEDUPLICATED & SCD TYPE 2)
-- Purpose: Enforced types, normalized phone/date formats, deduplicated natural
--          keys, and Slowly Changing Dimension Type 2 history preservation.
-- =============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS silver_branches_scd2 (
    branch_sk           INTEGER PRIMARY KEY AUTOINCREMENT,
    branch_code         TEXT NOT NULL,
    branch_name         TEXT NOT NULL,
    region              TEXT NOT NULL,
    province            TEXT NOT NULL,
    manager_name        TEXT NOT NULL,
    opened_date         TEXT NOT NULL,
    status              TEXT NOT NULL,
    attr_hash           TEXT NOT NULL,
    valid_from          TEXT NOT NULL,
    valid_to            TEXT NOT NULL DEFAULT '9999-12-31',
    is_current          INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1)),
    _batch_id           TEXT NOT NULL,
    _updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_silver_branches_nk_curr
    ON silver_branches_scd2 (branch_code, is_current);

CREATE TABLE IF NOT EXISTS silver_customers_scd2 (
    customer_sk         INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id         TEXT NOT NULL,
    full_name           TEXT NOT NULL,
    national_id_masked  TEXT NOT NULL,
    national_id_hash    TEXT NOT NULL,
    phone_e164          TEXT NOT NULL,
    dob                 TEXT NOT NULL,
    age_band            TEXT NOT NULL,
    gender              TEXT NOT NULL,
    province            TEXT NOT NULL,
    occupation          TEXT NOT NULL,
    monthly_income_vnd  INTEGER NOT NULL CHECK (monthly_income_vnd >= 0),
    credit_tier         TEXT NOT NULL CHECK (credit_tier IN ('A_PRIME', 'B_NEAR_PRIME', 'C_STANDARD', 'D_SUBPRIME')),
    acquisition_channel TEXT NOT NULL,
    attr_hash           TEXT NOT NULL,
    valid_from          TEXT NOT NULL,
    valid_to            TEXT NOT NULL DEFAULT '9999-12-31',
    is_current          INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1)),
    _batch_id           TEXT NOT NULL,
    _updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_silver_customers_nk_curr
    ON silver_customers_scd2 (customer_id, is_current);

CREATE TABLE IF NOT EXISTS silver_loan_contracts (
    loan_id               TEXT PRIMARY KEY,
    customer_id           TEXT NOT NULL,
    branch_code           TEXT NOT NULL,
    product_code          TEXT NOT NULL,
    collateral_type       TEXT NOT NULL,
    collateral_desc       TEXT NOT NULL,
    appraised_value_vnd   INTEGER NOT NULL CHECK (appraised_value_vnd > 0),
    principal_vnd         INTEGER NOT NULL CHECK (principal_vnd > 0),
    ltv_ratio             REAL NOT NULL CHECK (ltv_ratio > 0 AND ltv_ratio <= 1.0),
    interest_rate_monthly REAL NOT NULL CHECK (interest_rate_monthly >= 0),
    mgmt_fee_rate_monthly REAL NOT NULL CHECK (mgmt_fee_rate_monthly >= 0),
    tenor_months          INTEGER NOT NULL CHECK (tenor_months > 0),
    disbursement_date     TEXT NOT NULL,
    maturity_date         TEXT NOT NULL,
    loan_status           TEXT NOT NULL CHECK (loan_status IN ('ACTIVE', 'CLOSED', 'DELINQUENT', 'NPL', 'WRITTEN_OFF')),
    has_insurance         INTEGER NOT NULL CHECK (has_insurance IN (0, 1)),
    insurance_premium_vnd INTEGER NOT NULL CHECK (insurance_premium_vnd >= 0),
    updated_at            TEXT NOT NULL,
    _batch_id             TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_silver_loans_disb_date
    ON silver_loan_contracts (disbursement_date, branch_code);
CREATE INDEX IF NOT EXISTS idx_silver_loans_customer
    ON silver_loan_contracts (customer_id);

CREATE TABLE IF NOT EXISTS silver_repayments (
    payment_id           TEXT PRIMARY KEY,
    loan_id              TEXT NOT NULL,
    installment_no       INTEGER NOT NULL CHECK (installment_no > 0),
    due_date             TEXT NOT NULL,
    payment_date         TEXT,
    days_late            INTEGER NOT NULL DEFAULT 0,
    scheduled_amount_vnd INTEGER NOT NULL CHECK (scheduled_amount_vnd >= 0),
    principal_paid_vnd   INTEGER NOT NULL CHECK (principal_paid_vnd >= 0),
    interest_paid_vnd    INTEGER NOT NULL CHECK (interest_paid_vnd >= 0),
    fee_paid_vnd         INTEGER NOT NULL CHECK (fee_paid_vnd >= 0),
    penalty_paid_vnd     INTEGER NOT NULL CHECK (penalty_paid_vnd >= 0),
    total_paid_vnd       INTEGER NOT NULL CHECK (total_paid_vnd >= 0),
    payment_channel      TEXT NOT NULL,
    payment_status       TEXT NOT NULL CHECK (payment_status IN ('PAID', 'PARTIAL', 'UNPAID', 'WAIVED')),
    updated_at           TEXT NOT NULL,
    _batch_id            TEXT NOT NULL,
    FOREIGN KEY (loan_id) REFERENCES silver_loan_contracts(loan_id)
);

CREATE INDEX IF NOT EXISTS idx_silver_repayments_loan_due
    ON silver_repayments (loan_id, due_date);
CREATE INDEX IF NOT EXISTS idx_silver_repayments_pay_date
    ON silver_repayments (payment_date);

CREATE TABLE IF NOT EXISTS silver_collections (
    activity_id         TEXT PRIMARY KEY,
    loan_id             TEXT NOT NULL,
    collector_id        TEXT NOT NULL,
    collector_name      TEXT NOT NULL,
    collector_team      TEXT NOT NULL,
    activity_date       TEXT NOT NULL,
    channel             TEXT NOT NULL CHECK (channel IN ('CALL', 'SMS', 'ZALO_OA', 'FIELD_VISIT')),
    dpd_at_contact      INTEGER NOT NULL CHECK (dpd_at_contact >= 0),
    outcome             TEXT NOT NULL CHECK (outcome IN ('PROMISE_TO_PAY', 'PAID_ON_SPOT', 'NO_ANSWER', 'REFUSED', 'WRONG_NUMBER', 'RESTRUCTURE_REQ')),
    promise_amount_vnd  INTEGER NOT NULL DEFAULT 0 CHECK (promise_amount_vnd >= 0),
    promise_date        TEXT,
    updated_at          TEXT NOT NULL,
    _batch_id           TEXT NOT NULL,
    FOREIGN KEY (loan_id) REFERENCES silver_loan_contracts(loan_id)
);

CREATE INDEX IF NOT EXISTS idx_silver_collections_loan_date
    ON silver_collections (loan_id, activity_date);

CREATE TABLE IF NOT EXISTS silver_market_benchmarks (
    as_of_month              TEXT NOT NULL,
    collateral_type          TEXT NOT NULL,
    annual_depreciation_rate REAL NOT NULL,
    sbv_ref_rate_annual      REAL NOT NULL,
    max_policy_ltv           REAL NOT NULL,
    market_liquidity_score   INTEGER NOT NULL,
    _batch_id                TEXT NOT NULL,
    PRIMARY KEY (as_of_month, collateral_type)
);
