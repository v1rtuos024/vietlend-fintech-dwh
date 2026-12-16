-- =============================================================================
-- ANALYTICS 01: DPD BUCKET ROLL-RATE TRANSITION MATRIX (CREDIT RISK MIGRATION)
-- Techniques: Window Function LAG(), PARTITION BY loan_id, Conditional Aggregation
-- Business Value: Measures monthly probability of loans rolling forward into
--                 deeper delinquency vs. curing back to Current (B0).
-- =============================================================================

WITH loan_transitions AS (
    SELECT
        loan_id,
        snapshot_month,
        dpd_bucket AS curr_bucket,
        outstanding_principal_vnd AS curr_balance_vnd,
        LAG(dpd_bucket) OVER (
            PARTITION BY loan_id
            ORDER BY snapshot_month
        ) AS prev_bucket,
        LAG(outstanding_principal_vnd) OVER (
            PARTITION BY loan_id
            ORDER BY snapshot_month
        ) AS prev_balance_vnd
    FROM fact_loan_monthly_snapshot
),
active_transitions AS (
    SELECT *
    FROM loan_transitions
    WHERE prev_bucket IS NOT NULL
      AND prev_balance_vnd > 0
)
SELECT
    prev_bucket AS from_dpd_bucket,
    COUNT(*) AS loan_month_observations,
    ROUND(SUM(prev_balance_vnd) / 1e9, 2) AS opening_balance_bn_vnd,
    ROUND(100.0 * SUM(CASE WHEN curr_bucket = 'B0_CURRENT' THEN 1 ELSE 0 END) / COUNT(*), 2) AS to_b0_current_pct,
    ROUND(100.0 * SUM(CASE WHEN curr_bucket = 'B1_1_30'    THEN 1 ELSE 0 END) / COUNT(*), 2) AS to_b1_1_30_pct,
    ROUND(100.0 * SUM(CASE WHEN curr_bucket = 'B2_31_60'   THEN 1 ELSE 0 END) / COUNT(*), 2) AS to_b2_31_60_pct,
    ROUND(100.0 * SUM(CASE WHEN curr_bucket = 'B3_61_90'   THEN 1 ELSE 0 END) / COUNT(*), 2) AS to_b3_61_90_pct,
    ROUND(100.0 * SUM(CASE WHEN curr_bucket = 'B4_NPL_90P' THEN 1 ELSE 0 END) / COUNT(*), 2) AS to_b4_npl_pct
FROM active_transitions
GROUP BY prev_bucket
ORDER BY prev_bucket;
