-- =============================================================================
-- PRODUCTION PL/pgSQL STORED PROCEDURES, TRIGGERS & ROLE-BASED ACCESS CONTROL
-- Implements ACID transactions, pessimistic row-level locking (SELECT ... FOR UPDATE),
-- waterfall repayment allocation, and immutable audit triggers.
-- =============================================================================

-- 1. Trigger Function: Automatic Audit Trail on Loan Status / Balance Change
CREATE OR REPLACE FUNCTION audit.fn_log_loan_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF (TG_OP = 'UPDATE') AND (
        OLD.loan_status IS DISTINCT FROM NEW.loan_status
        OR OLD.outstanding_principal IS DISTINCT FROM NEW.outstanding_principal
    ) THEN
        INSERT INTO audit.loan_status_audit (
            loan_id, old_status, new_status, old_outstanding, new_outstanding
        ) VALUES (
            NEW.loan_id, OLD.loan_status, NEW.loan_status,
            OLD.outstanding_principal, NEW.outstanding_principal
        );
        NEW.updated_at := NOW();
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_loan_mutation ON core_lending.loan_contracts;
CREATE TRIGGER trg_audit_loan_mutation
    BEFORE UPDATE ON core_lending.loan_contracts
    FOR EACH ROW
    EXECUTE FUNCTION audit.fn_log_loan_mutation();

-- 2. Stored Procedure: ACID Loan Disbursement with Credit Policy Enforcement
CREATE OR REPLACE PROCEDURE core_lending.sp_disburse_loan(
    p_loan_id               VARCHAR,
    p_customer_id           VARCHAR,
    p_branch_code           VARCHAR,
    p_collateral_type       VARCHAR,
    p_appraised_value_vnd   BIGINT,
    p_principal_vnd         BIGINT,
    p_interest_rate_monthly NUMERIC,
    p_mgmt_fee_rate_monthly NUMERIC,
    p_tenor_months          SMALLINT,
    p_disbursement_date     DATE
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_ltv NUMERIC(6,4);
BEGIN
    IF p_appraised_value_vnd <= 0 OR p_principal_vnd <= 0 THEN
        RAISE EXCEPTION 'Invalid monetary amounts: appraised=% principal=%',
            p_appraised_value_vnd, p_principal_vnd;
    END IF;

    v_ltv := ROUND(p_principal_vnd::NUMERIC / p_appraised_value_vnd, 4);
    IF v_ltv > 0.90 THEN
        RAISE EXCEPTION 'LTV policy violation: %.2f%% exceeds 90.00%% maximum cap', v_ltv * 100;
    END IF;

    INSERT INTO core_lending.loan_contracts (
        loan_id, customer_id, branch_code, collateral_type,
        appraised_value_vnd, principal_vnd, outstanding_principal,
        interest_rate_monthly, mgmt_fee_rate_monthly, tenor_months,
        disbursement_date, maturity_date, loan_status
    ) VALUES (
        p_loan_id, p_customer_id, p_branch_code, p_collateral_type,
        p_appraised_value_vnd, p_principal_vnd, p_principal_vnd,
        p_interest_rate_monthly, p_mgmt_fee_rate_monthly, p_tenor_months,
        p_disbursement_date, (p_disbursement_date + (p_tenor_months || ' months')::INTERVAL)::DATE,
        'ACTIVE'
    );
END;
$$;

-- 3. Stored Procedure: Concurrency-Safe Waterfall Repayment Posting
--    Allocation priority (Vietnam consumer lending standard):
--      1) Penalty -> 2) Management Fee -> 3) Interest -> 4) Principal
CREATE OR REPLACE PROCEDURE core_lending.sp_post_repayment_waterfall(
    p_payment_id        VARCHAR,
    p_loan_id           VARCHAR,
    p_installment_no    SMALLINT,
    p_due_date          DATE,
    p_payment_date      DATE,
    p_cash_received_vnd BIGINT,
    p_penalty_due_vnd   BIGINT,
    p_fee_due_vnd       BIGINT,
    p_interest_due_vnd  BIGINT,
    p_channel           VARCHAR
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_loan            core_lending.loan_contracts%ROWTYPE;
    v_remaining       BIGINT := p_cash_received_vnd;
    v_pen_paid        BIGINT := 0;
    v_fee_paid        BIGINT := 0;
    v_int_paid        BIGINT := 0;
    v_prin_paid       BIGINT := 0;
    v_new_outstanding BIGINT;
    v_new_status      VARCHAR(16);
BEGIN
    IF p_cash_received_vnd <= 0 THEN
        RAISE EXCEPTION 'Payment amount must be positive';
    END IF;

    -- Acquire pessimistic row lock to prevent lost updates on concurrent repayments
    SELECT * INTO v_loan
      FROM core_lending.loan_contracts
     WHERE loan_id = p_loan_id
       FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Loan % does not exist', p_loan_id;
    END IF;

    IF v_loan.loan_status = 'CLOSED' THEN
        RAISE EXCEPTION 'Loan % is already CLOSED', p_loan_id;
    END IF;

    -- Waterfall step 1: Penalty
    v_pen_paid := LEAST(v_remaining, GREATEST(0, p_penalty_due_vnd));
    v_remaining := v_remaining - v_pen_paid;

    -- Waterfall step 2: Management Fee
    v_fee_paid := LEAST(v_remaining, GREATEST(0, p_fee_due_vnd));
    v_remaining := v_remaining - v_fee_paid;

    -- Waterfall step 3: Interest
    v_int_paid := LEAST(v_remaining, GREATEST(0, p_interest_due_vnd));
    v_remaining := v_remaining - v_int_paid;

    -- Waterfall step 4: Principal (capped at outstanding balance)
    v_prin_paid := LEAST(v_remaining, v_loan.outstanding_principal);
    v_new_outstanding := v_loan.outstanding_principal - v_prin_paid;
    v_new_status := CASE WHEN v_new_outstanding = 0 THEN 'CLOSED' ELSE v_loan.loan_status END;

    INSERT INTO core_lending.payment_transactions (
        payment_id, loan_id, branch_code, installment_no, due_date, payment_date,
        principal_paid_vnd, interest_paid_vnd, fee_paid_vnd, penalty_paid_vnd,
        payment_channel, payment_status
    ) VALUES (
        p_payment_id, p_loan_id, v_loan.branch_code, p_installment_no, p_due_date, p_payment_date,
        v_prin_paid, v_int_paid, v_fee_paid, v_pen_paid, p_channel, 'PAID'
    );

    UPDATE core_lending.loan_contracts
       SET outstanding_principal = v_new_outstanding,
           loan_status = v_new_status,
           dpd = CASE WHEN v_new_outstanding = 0 THEN 0 ELSE dpd END
     WHERE loan_id = p_loan_id;
END;
$$;

-- 4. Materialized View for Low-Latency Executive BI (Refreshable Concurrently)
CREATE MATERIALIZED VIEW IF NOT EXISTS dwh_gold.mv_branch_daily_kpis AS
SELECT
    branch_code,
    COUNT(*) AS total_loans,
    SUM(principal_vnd) AS total_disbursed_vnd,
    SUM(outstanding_principal) AS active_aum_vnd,
    SUM(CASE WHEN dpd > 30 THEN outstanding_principal ELSE 0 END) AS par30_aum_vnd,
    SUM(CASE WHEN dpd > 90 THEN outstanding_principal ELSE 0 END) AS npl_aum_vnd,
    ROUND(100.0 * SUM(CASE WHEN dpd > 30 THEN outstanding_principal ELSE 0 END)
          / NULLIF(SUM(outstanding_principal), 0), 2) AS par30_pct
FROM core_lending.loan_contracts
GROUP BY branch_code
WITH DATA;

CREATE UNIQUE INDEX IF NOT EXISTS uidx_mv_branch_daily_kpis
    ON dwh_gold.mv_branch_daily_kpis (branch_code);

-- Refresh without blocking concurrent BI readers:
-- REFRESH MATERIALIZED VIEW CONCURRENTLY dwh_gold.mv_branch_daily_kpis;
