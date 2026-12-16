-- =============================================================================
-- SQL PERFORMANCE TUNING REFERENCE (6 PRODUCTION OPTIMIZATION PATTERNS)
-- Run live benchmark & EXPLAIN QUERY PLAN comparison via:
--   python3 run.py benchmark
-- =============================================================================

-- -----------------------------------------------------------------------------
-- CASE 1: Non-SARGable Predicate vs. Indexed Date Range Predicate
-- -----------------------------------------------------------------------------
-- [SLOW - Disables B-Tree seek]
SELECT branch_sk, COUNT(*) AS pay_cnt, SUM(total_paid_vnd) AS total_vnd
FROM fact_repayments
WHERE strftime('%Y-%m', payment_date) = '2026-09'
  AND payment_status = 'PAID'
GROUP BY branch_sk;

-- [FAST - Half-open range activates Covering Index idx_fact_repay_paydate_status]
SELECT branch_sk, COUNT(*) AS pay_cnt, SUM(total_paid_vnd) AS total_vnd
FROM fact_repayments
WHERE payment_date >= '2026-09-01'
  AND payment_date < '2026-10-01'
  AND payment_status = 'PAID'
GROUP BY branch_sk;

-- -----------------------------------------------------------------------------
-- CASE 2: Correlated Subquery (O(N^2)) vs. Single-Pass CTE + Window Function
-- -----------------------------------------------------------------------------
-- [FAST - Computes loan totals once and partitions AVG() OVER (branch_sk)]
WITH loan_totals AS (
    SELECT d.loan_id, d.branch_sk, d.principal_vnd,
           COALESCE(SUM(r.total_paid_vnd), 0) AS loan_paid_vnd
    FROM fact_loan_disbursements d
    LEFT JOIN fact_repayments r ON d.loan_id = r.loan_id
    WHERE d.origination_month = '2026-06'
    GROUP BY d.loan_id, d.branch_sk, d.principal_vnd
),
scored AS (
    SELECT *, AVG(loan_paid_vnd) OVER (PARTITION BY branch_sk) AS branch_avg_paid
    FROM loan_totals
)
SELECT loan_id, branch_sk, principal_vnd
FROM scored
WHERE loan_paid_vnd > branch_avg_paid
ORDER BY loan_id;

-- -----------------------------------------------------------------------------
-- CASE 3: Full Scan vs. Composite Covering Index (Index-Only Scan)
-- Index: idx_fact_snap_month_branch_bucket(snapshot_month, branch_sk, dpd_bucket, outstanding_principal_vnd)
-- PostgreSQL 16 equivalent: CREATE INDEX ... (snapshot_month, branch_sk, dpd_bucket) INCLUDE (outstanding_principal_vnd);
-- -----------------------------------------------------------------------------
SELECT branch_sk, dpd_bucket, COUNT(*) AS loan_cnt, SUM(outstanding_principal_vnd) AS bal_vnd
FROM fact_loan_monthly_snapshot
WHERE snapshot_month = '2026-10'
  AND branch_sk BETWEEN 1 AND 12
GROUP BY branch_sk, dpd_bucket
ORDER BY branch_sk, dpd_bucket;

-- -----------------------------------------------------------------------------
-- CASE 4: Cross-Table OR Filter vs. Disjoint UNION ALL Index Seeks
-- -----------------------------------------------------------------------------
-- [FAST - Each branch seeks its own optimal index]
SELECT d.loan_id, d.branch_sk, c.customer_id, c.province, d.principal_vnd
FROM fact_loan_disbursements d
JOIN dim_customer c ON d.customer_sk = c.customer_sk
WHERE d.origination_month = '2026-10' AND d.branch_sk = 1
UNION ALL
SELECT d.loan_id, d.branch_sk, c.customer_id, c.province, d.principal_vnd
FROM dim_customer c
JOIN fact_loan_disbursements d ON d.customer_sk = c.customer_sk
WHERE c.credit_tier = 'D_SUBPRIME'
  AND c.province = 'Cần Thơ'
  AND d.principal_vnd >= 50000000
  AND NOT (d.origination_month = '2026-10' AND d.branch_sk = 1)
ORDER BY loan_id;

-- -----------------------------------------------------------------------------
-- CASE 5: Deep OFFSET Pagination vs. ANSI Row-Value Keyset Seek Pagination
-- -----------------------------------------------------------------------------
-- [FAST - Jumps directly to cursor via idx_fact_repay_keyset(payment_date, payment_id)]
SELECT payment_id, loan_id, payment_date, total_paid_vnd
FROM fact_repayments
WHERE (payment_date, payment_id) > ('2026-09-15', 'PAY0016077')
ORDER BY payment_date ASC, payment_id ASC
LIMIT 50;

-- -----------------------------------------------------------------------------
-- CASE 6: Exploding 1:N JOIN + DISTINCT vs. Indexed EXISTS Semi-Join
-- -----------------------------------------------------------------------------
-- [FAST - Short-circuits on first matching repayment via idx_fact_repay_cust_status]
SELECT c.customer_sk, c.customer_id, c.full_name, c.credit_tier
FROM dim_customer c
WHERE c.is_current = 1
  AND EXISTS (
      SELECT 1
      FROM fact_repayments r
      WHERE r.customer_sk = c.customer_sk
        AND r.payment_status = 'PAID'
  )
ORDER BY c.customer_sk;
