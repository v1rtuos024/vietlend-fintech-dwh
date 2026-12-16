-- =============================================================================
-- PRODUCTION POSTGRESQL 16 SCHEMA: PARTITIONING, COVERING INDEXES & GOVERNANCE
-- Core Lending OLTP & Data Warehouse Schema (Vietnam Secured Consumer Lending)
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS core_lending;
CREATE SCHEMA IF NOT EXISTS dwh_gold;
CREATE SCHEMA IF NOT EXISTS audit;

-- 1. Core Loan Contracts Table with Strict Financial Constraints
CREATE TABLE IF NOT EXISTS core_lending.loan_contracts (
    loan_id                 VARCHAR(24) PRIMARY KEY,
    customer_id             VARCHAR(24) NOT NULL,
    branch_code             VARCHAR(16) NOT NULL,
    collateral_type         VARCHAR(32) NOT NULL,
    appraised_value_vnd     BIGINT NOT NULL CHECK (appraised_value_vnd > 0),
    principal_vnd           BIGINT NOT NULL CHECK (principal_vnd > 0),
    outstanding_principal   BIGINT NOT NULL CHECK (outstanding_principal >= 0),
    ltv_ratio               NUMERIC(5,4) GENERATED ALWAYS AS (
                                ROUND(principal_vnd::NUMERIC / appraised_value_vnd, 4)
                            ) STORED,
    interest_rate_monthly   NUMERIC(6,4) NOT NULL,
    mgmt_fee_rate_monthly   NUMERIC(6,4) NOT NULL,
    tenor_months            SMALLINT NOT NULL CHECK (tenor_months BETWEEN 1 AND 60),
    disbursement_date       DATE NOT NULL,
    maturity_date           DATE NOT NULL CHECK (maturity_date > disbursement_date),
    dpd                     INTEGER NOT NULL DEFAULT 0 CHECK (dpd >= 0),
    loan_status             VARCHAR(16) NOT NULL
                            CHECK (loan_status IN ('ACTIVE','CLOSED','DELINQUENT','NPL','WRITTEN_OFF')),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_ltv_policy CHECK (principal_vnd <= appraised_value_vnd * 0.90)
);

-- Partial Index: Only indexes active/delinquent loans (fast daily DPD batch & collection queue)
CREATE INDEX IF NOT EXISTS idx_pg_loans_active_branch
    ON core_lending.loan_contracts (branch_code, dpd DESC)
    INCLUDE (principal_vnd, outstanding_principal, loan_status)
    WHERE loan_status IN ('ACTIVE', 'DELINQUENT', 'NPL');

-- 2. Range-Partitioned Repayment Ledger by payment_date (Monthly Partitions)
CREATE TABLE IF NOT EXISTS core_lending.payment_transactions (
    payment_id              VARCHAR(24) NOT NULL,
    loan_id                 VARCHAR(24) NOT NULL REFERENCES core_lending.loan_contracts(loan_id),
    branch_code             VARCHAR(16) NOT NULL,
    installment_no          SMALLINT NOT NULL,
    due_date                DATE NOT NULL,
    payment_date            DATE NOT NULL,
    principal_paid_vnd      BIGINT NOT NULL DEFAULT 0 CHECK (principal_paid_vnd >= 0),
    interest_paid_vnd       BIGINT NOT NULL DEFAULT 0 CHECK (interest_paid_vnd >= 0),
    fee_paid_vnd            BIGINT NOT NULL DEFAULT 0 CHECK (fee_paid_vnd >= 0),
    penalty_paid_vnd        BIGINT NOT NULL DEFAULT 0 CHECK (penalty_paid_vnd >= 0),
    total_paid_vnd          BIGINT GENERATED ALWAYS AS (
                                principal_paid_vnd + interest_paid_vnd + fee_paid_vnd + penalty_paid_vnd
                            ) STORED,
    payment_channel         VARCHAR(32) NOT NULL,
    payment_status          VARCHAR(16) NOT NULL DEFAULT 'PAID',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (payment_date, payment_id)
) PARTITION BY RANGE (payment_date);

-- Monthly Partitions (enables Partition Pruning & instant archive via DETACH PARTITION)
CREATE TABLE IF NOT EXISTS core_lending.payment_transactions_2026_09
    PARTITION OF core_lending.payment_transactions
    FOR VALUES FROM ('2026-09-01') TO ('2026-10-01');

CREATE TABLE IF NOT EXISTS core_lending.payment_transactions_2026_10
    PARTITION OF core_lending.payment_transactions
    FOR VALUES FROM ('2026-10-01') TO ('2026-11-01');

CREATE TABLE IF NOT EXISTS core_lending.payment_transactions_default
    PARTITION OF core_lending.payment_transactions DEFAULT;

-- BRIN index for append-only time-series scans (tiny footprint vs B-Tree)
CREATE INDEX IF NOT EXISTS idx_pg_pay_created_brin
    ON core_lending.payment_transactions USING BRIN (created_at);

-- Covering B-Tree index for branch revenue reporting (Index-Only Scan)
CREATE INDEX IF NOT EXISTS idx_pg_pay_branch_date_cov
    ON core_lending.payment_transactions (branch_code, payment_date, payment_status)
    INCLUDE (principal_paid_vnd, interest_paid_vnd, fee_paid_vnd, penalty_paid_vnd);

-- 3. Immutable Audit Log for Loan Status & Balance Mutations
CREATE TABLE IF NOT EXISTS audit.loan_status_audit (
    audit_id        BIGSERIAL PRIMARY KEY,
    loan_id         VARCHAR(24) NOT NULL,
    old_status      VARCHAR(16),
    new_status      VARCHAR(16) NOT NULL,
    old_outstanding BIGINT,
    new_outstanding BIGINT,
    changed_by      TEXT NOT NULL DEFAULT CURRENT_USER,
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
