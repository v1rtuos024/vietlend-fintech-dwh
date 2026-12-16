-- =============================================================================
-- ANALYTICS 03: EARLY-WARNING DELINQUENCY RADAR & RECURSIVE PAYMENT VELOCITY
-- Techniques: WITH RECURSIVE (month spine), LAG() x2 consecutive trend detection,
--             Rolling 3-Installment Moving Average Window Frame
-- Business Value: Proactively catches active borrowers whose payment lateness is
--                 escalating across 3 consecutive installments BEFORE they hit NPL.
-- =============================================================================

WITH RECURSIVE risk_tier_scale(level_num, min_slope_days, alert_label) AS (
    SELECT 1, 3, 'WATCHLIST_EARLY'
    UNION ALL
    SELECT level_num + 1, min_slope_days + 5,
           CASE WHEN level_num + 1 = 2 THEN 'HIGH_RISK_PRE_PAR30' ELSE 'CRITICAL_IMMINENT_DEFAULT' END
    FROM risk_tier_scale
    WHERE level_num < 3
),
installment_trend AS (
    SELECT
        r.loan_id,
        r.installment_no,
        r.due_date,
        r.payment_status,
        r.days_late,
        LAG(r.days_late, 1) OVER (PARTITION BY r.loan_id ORDER BY r.installment_no) AS prev1_days_late,
        LAG(r.days_late, 2) OVER (PARTITION BY r.loan_id ORDER BY r.installment_no) AS prev2_days_late,
        ROUND(
            AVG(r.days_late) OVER (
                PARTITION BY r.loan_id
                ORDER BY r.installment_no
                ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
            ),
            1
        ) AS rolling_3inst_avg_late,
        ROW_NUMBER() OVER (PARTITION BY r.loan_id ORDER BY r.installment_no DESC) AS rn_latest
    FROM fact_repayments r
),
deteriorating_loans AS (
    SELECT
        t.loan_id,
        t.installment_no AS latest_installment_no,
        t.prev2_days_late,
        t.prev1_days_late,
        t.days_late AS latest_days_late,
        (t.days_late - t.prev2_days_late) AS two_period_deterioration_days,
        t.rolling_3inst_avg_late
    FROM installment_trend t
    WHERE t.rn_latest = 1
      AND t.prev1_days_late IS NOT NULL
      AND t.prev2_days_late IS NOT NULL
      AND t.days_late > t.prev1_days_late
      AND t.prev1_days_late > t.prev2_days_late
      AND t.days_late >= 8
)
SELECT
    dl.loan_id,
    c.customer_id,
    c.full_name,
    c.credit_tier,
    b.branch_code,
    b.region,
    ROUND(d.principal_vnd / 1e6, 1) AS principal_m_vnd,
    dl.prev2_days_late,
    dl.prev1_days_late,
    dl.latest_days_late,
    dl.two_period_deterioration_days,
    dl.rolling_3inst_avg_late,
    (
        SELECT rts.alert_label
        FROM risk_tier_scale rts
        WHERE dl.two_period_deterioration_days >= rts.min_slope_days
        ORDER BY rts.level_num DESC
        LIMIT 1
    ) AS early_warning_tier
FROM deteriorating_loans dl
JOIN fact_loan_disbursements d ON dl.loan_id = d.loan_id
JOIN dim_customer c ON d.customer_sk = c.customer_sk
JOIN dim_branch b ON d.branch_sk = b.branch_sk
WHERE d.current_loan_status IN ('ACTIVE', 'DELINQUENT')
ORDER BY dl.two_period_deterioration_days DESC, d.principal_vnd DESC
LIMIT 25;
