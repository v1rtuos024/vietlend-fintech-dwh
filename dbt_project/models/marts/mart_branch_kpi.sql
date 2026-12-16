{{ config(materialized='table') }}

SELECT
    branch_code,
    COUNT(*) AS total_loans,
    SUM(principal_vnd) AS total_disbursed_vnd,
    SUM(outstanding_principal_vnd) AS active_aum_vnd,
    SUM(total_revenue_collected_vnd) AS total_revenue_collected_vnd,
    ROUND(AVG(ltv_ratio) * 100.0, 2) AS avg_ltv_pct,
    ROUND(
        100.0 * SUM(CASE WHEN is_par30 = 1 THEN outstanding_principal_vnd ELSE 0 END)
        / NULLIF(SUM(outstanding_principal_vnd), 0),
        2
    ) AS par30_rate_pct,
    ROUND(
        100.0 * SUM(CASE WHEN is_npl = 1 THEN outstanding_principal_vnd ELSE 0 END)
        / NULLIF(SUM(outstanding_principal_vnd), 0),
        2
    ) AS npl_rate_pct
FROM {{ ref('fct_loan_disbursements') }}
GROUP BY branch_code
