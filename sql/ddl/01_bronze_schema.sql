-- =============================================================================
-- LAYER 1: BRONZE (RAW LANDING, QUARANTINE & ETL OBSERVABILITY METADATA)
-- Purpose: Land raw source records verbatim with ingestion lineage metadata.
--          Supports idempotent re-runs via (_batch_id, _source_file, _row_hash).
-- =============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS etl_job_runs (
    run_id              TEXT PRIMARY KEY,
    job_name            TEXT NOT NULL,
    batch_id            TEXT NOT NULL,
    layer               TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    started_at          TEXT NOT NULL,
    finished_at         TEXT,
    rows_read           INTEGER DEFAULT 0,
    rows_written        INTEGER DEFAULT 0,
    rows_quarantined    INTEGER DEFAULT 0,
    error_message       TEXT
);

CREATE TABLE IF NOT EXISTS etl_watermarks (
    pipeline_name       TEXT PRIMARY KEY,
    last_watermark      TEXT NOT NULL,
    last_batch_id       TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dq_quarantine (
    quarantine_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id            TEXT NOT NULL,
    source_table        TEXT NOT NULL,
    record_key          TEXT,
    rule_violated       TEXT NOT NULL,
    raw_payload         TEXT NOT NULL,
    quarantined_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quarantine_batch_table
    ON dq_quarantine (batch_id, source_table);

-- Raw landing tables (all text/nullable to avoid breaking ingestion on dirty data)
CREATE TABLE IF NOT EXISTS bronze_branches (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    branch_code         TEXT,
    branch_name         TEXT,
    region              TEXT,
    province            TEXT,
    manager_name        TEXT,
    opened_date         TEXT,
    status              TEXT,
    updated_at          TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);

CREATE TABLE IF NOT EXISTS bronze_customers (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    customer_id         TEXT,
    full_name           TEXT,
    national_id         TEXT,
    phone_raw           TEXT,
    dob                 TEXT,
    gender              TEXT,
    province            TEXT,
    occupation          TEXT,
    monthly_income_vnd  TEXT,
    credit_tier         TEXT,
    acquisition_channel TEXT,
    updated_at          TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);

CREATE TABLE IF NOT EXISTS bronze_loan_contracts (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    loan_id             TEXT,
    customer_id         TEXT,
    branch_code         TEXT,
    product_code        TEXT,
    collateral_type     TEXT,
    collateral_desc     TEXT,
    appraised_value_vnd TEXT,
    principal_vnd       TEXT,
    interest_rate_monthly TEXT,
    mgmt_fee_rate_monthly TEXT,
    tenor_months        TEXT,
    disbursement_date   TEXT,
    maturity_date       TEXT,
    loan_status         TEXT,
    has_insurance       TEXT,
    insurance_premium_vnd TEXT,
    updated_at          TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);

CREATE TABLE IF NOT EXISTS bronze_repayments (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    payment_id          TEXT,
    loan_id             TEXT,
    installment_no      TEXT,
    due_date            TEXT,
    payment_date        TEXT,
    scheduled_amount_vnd TEXT,
    principal_paid_vnd  TEXT,
    interest_paid_vnd   TEXT,
    fee_paid_vnd        TEXT,
    penalty_paid_vnd    TEXT,
    payment_channel     TEXT,
    payment_status      TEXT,
    updated_at          TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);

CREATE TABLE IF NOT EXISTS bronze_collections (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    activity_id         TEXT,
    loan_id             TEXT,
    collector_id        TEXT,
    collector_name      TEXT,
    collector_team      TEXT,
    activity_date       TEXT,
    channel             TEXT,
    dpd_at_contact      TEXT,
    outcome             TEXT,
    promise_amount_vnd  TEXT,
    promise_date        TEXT,
    updated_at          TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);

CREATE TABLE IF NOT EXISTS bronze_market_benchmarks (
    _ingestion_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    _batch_id           TEXT NOT NULL,
    _source_file        TEXT NOT NULL,
    _ingested_at        TEXT NOT NULL,
    _row_hash           TEXT NOT NULL,
    as_of_month         TEXT,
    collateral_type     TEXT,
    annual_depreciation_rate TEXT,
    sbv_ref_rate_annual TEXT,
    max_policy_ltv      TEXT,
    market_liquidity_score TEXT,
    UNIQUE (_batch_id, _source_file, _row_hash)
);
