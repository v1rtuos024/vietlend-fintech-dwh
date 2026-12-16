-- =============================================================================
-- ANALYTICS 05: ANTI-FRAUD & CREDIT POLICY ANOMALY DETECTION
-- Techniques: LAG() Temporal Proximity Check, Statistical Z-Score Approximation,
--             Policy-Threshold Clustering Detection, UNION ALL Consolidated Alerts
-- Business Value: Detects 3 real operational fraud/risk patterns in branch lending:
--   1) CROSS_BRANCH_STACKING: Same customer borrows at 2 different branches <= 48h
--   2) APPROVAL_THRESHOLD_SPLITTING: Loans clustered in 48.0M-49.99M (<50M cap)
--   3) HIGH_LTV_OUTLIER: Loans exceeding collateral-type mean LTV by > 2.0 SD
-- =============================================================================

WITH customer_loan_seq AS (
    SELECT
        d.loan_id,
        c.customer_id,
        c.full_name,
        b.branch_code,
        d.disbursement_date,
        d.principal_vnd,
        LAG(b.branch_code) OVER (PARTITION BY c.customer_id ORDER BY d.disbursement_date, d.loan_id) AS prev_branch,
        LAG(d.disbursement_date) OVER (PARTITION BY c.customer_id ORDER BY d.disbursement_date, d.loan_id) AS prev_disb_date,
        LAG(d.loan_id) OVER (PARTITION BY c.customer_id ORDER BY d.disbursement_date, d.loan_id) AS prev_loan_id
    FROM fact_loan_disbursements d
    JOIN dim_customer c ON d.customer_sk = c.customer_sk
    JOIN dim_branch b ON d.branch_sk = b.branch_sk
),
stacking_alerts AS (
    SELECT
        'CROSS_BRANCH_STACKING' AS alert_type,
        'HIGH' AS severity,
        loan_id,
        customer_id,
        branch_code,
        disbursement_date,
        principal_vnd,
        'Borrowed at ' || prev_branch || ' (' || prev_loan_id || ') and ' || branch_code ||
        ' within ' || CAST(julianday(disbursement_date) - julianday(prev_disb_date) AS INTEGER) || ' day(s)' AS alert_detail
    FROM customer_loan_seq
    WHERE prev_branch IS NOT NULL
      AND prev_branch <> branch_code
      AND julianday(disbursement_date) - julianday(prev_disb_date) <= 2
),
threshold_splitting AS (
    SELECT
        'APPROVAL_THRESHOLD_SPLITTING' AS alert_type,
        'MEDIUM' AS severity,
        d.loan_id,
        c.customer_id,
        b.branch_code,
        d.disbursement_date,
        d.principal_vnd,
        'Principal ' || printf('%,d', d.principal_vnd) || ' VND clustered just below 50,000,000 VND manager cap' AS alert_detail
    FROM fact_loan_disbursements d
    JOIN dim_customer c ON d.customer_sk = c.customer_sk
    JOIN dim_branch b ON d.branch_sk = b.branch_sk
    WHERE d.principal_vnd BETWEEN 48000000 AND 49999999
),
ltv_stats AS (
    SELECT
        collateral_sk,
        AVG(ltv_ratio) AS mean_ltv,
        SQRT(AVG(ltv_ratio * ltv_ratio) - AVG(ltv_ratio) * AVG(ltv_ratio)) AS std_ltv
    FROM fact_loan_disbursements
    GROUP BY collateral_sk
),
ltv_outliers AS (
    SELECT
        'HIGH_LTV_OUTLIER' AS alert_type,
        'MEDIUM' AS severity,
        d.loan_id,
        c.customer_id,
        b.branch_code,
        d.disbursement_date,
        d.principal_vnd,
        'LTV ' || ROUND(d.ltv_ratio * 100, 1) || '% vs ' || ct.collateral_type ||
        ' mean ' || ROUND(ls.mean_ltv * 100, 1) || '% (z=' ||
        ROUND((d.ltv_ratio - ls.mean_ltv) / NULLIF(ls.std_ltv, 0), 2) || ')' AS alert_detail
    FROM fact_loan_disbursements d
    JOIN ltv_stats ls ON d.collateral_sk = ls.collateral_sk
    JOIN dim_collateral_type ct ON d.collateral_sk = ct.collateral_sk
    JOIN dim_customer c ON d.customer_sk = c.customer_sk
    JOIN dim_branch b ON d.branch_sk = b.branch_sk
    WHERE (d.ltv_ratio - ls.mean_ltv) / NULLIF(ls.std_ltv, 0) >= 2.1
),
combined_alerts AS (
    SELECT * FROM stacking_alerts
    UNION ALL
    SELECT * FROM threshold_splitting
    UNION ALL
    SELECT * FROM ltv_outliers
)
SELECT *
FROM combined_alerts
ORDER BY
    CASE severity WHEN 'HIGH' THEN 1 ELSE 2 END,
    alert_type,
    disbursement_date DESC;
