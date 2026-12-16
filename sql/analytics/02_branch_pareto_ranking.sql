-- =============================================================================
-- ANALYTICS 02: BRANCH LEADERBOARD, REGIONAL RANKING, MoM GROWTH & 80/20 PARETO
-- Techniques: Multi-CTE, RANK(), DENSE_RANK(), LAG() MoM Growth, Running Sum
--             Window Frame (ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
-- Business Value: Identifies top-performing branches driving 80% of AUM while
--                 flagging branches with deteriorating PAR30/NPL risk profiles.
-- =============================================================================

WITH monthly_branch_disb AS (
    SELECT
        b.branch_code,
        d.origination_month,
        SUM(d.principal_vnd) AS monthly_disb_vnd
    FROM fact_loan_disbursements d
    JOIN dim_branch b ON d.branch_sk = b.branch_sk
    GROUP BY b.branch_code, d.origination_month
),
latest_mom AS (
    SELECT
        branch_code,
        origination_month,
        monthly_disb_vnd,
        LAG(monthly_disb_vnd) OVER (
            PARTITION BY branch_code
            ORDER BY origination_month
        ) AS prev_month_disb_vnd,
        ROW_NUMBER() OVER (
            PARTITION BY branch_code
            ORDER BY origination_month DESC
        ) AS rn_latest
    FROM monthly_branch_disb
),
ranked_branches AS (
    SELECT
        mp.branch_code,
        mp.branch_name,
        mp.region,
        mp.total_loans_disbursed,
        ROUND(mp.active_aum_vnd / 1e9, 2) AS active_aum_bn_vnd,
        ROUND(mp.total_gross_revenue_vnd / 1e9, 2) AS gross_rev_bn_vnd,
        mp.insurance_attach_pct,
        mp.par30_rate_pct,
        mp.npl_rate_pct,
        ROUND(
            100.0 * (lm.monthly_disb_vnd - lm.prev_month_disb_vnd)
            / NULLIF(lm.prev_month_disb_vnd, 0),
            2
        ) AS latest_mom_disb_growth_pct,
        DENSE_RANK() OVER (
            PARTITION BY mp.region
            ORDER BY mp.active_aum_vnd DESC
        ) AS regional_aum_rank,
        SUM(mp.active_aum_vnd) OVER (
            ORDER BY mp.active_aum_vnd DESC
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_aum_vnd,
        SUM(mp.active_aum_vnd) OVER () AS total_portfolio_aum_vnd
    FROM mart_branch_performance mp
    LEFT JOIN latest_mom lm
      ON mp.branch_code = lm.branch_code AND lm.rn_latest = 1
)
SELECT
    branch_code,
    branch_name,
    region,
    regional_aum_rank,
    total_loans_disbursed,
    active_aum_bn_vnd,
    gross_rev_bn_vnd,
    insurance_attach_pct,
    par30_rate_pct,
    npl_rate_pct,
    latest_mom_disb_growth_pct,
    ROUND(100.0 * cumulative_aum_vnd / NULLIF(total_portfolio_aum_vnd, 0), 2) AS cum_aum_pareto_pct,
    CASE
        WHEN 100.0 * cumulative_aum_vnd / NULLIF(total_portfolio_aum_vnd, 0) <= 80.0 THEN 'TOP_80_CORE'
        ELSE 'LONG_TAIL_20'
    END AS pareto_tier
FROM ranked_branches
ORDER BY active_aum_bn_vnd DESC
LIMIT 20;
