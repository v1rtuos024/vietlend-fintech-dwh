-- =============================================================================
-- ANALYTICS 04: DEBT COLLECTION LAST-TOUCH ATTRIBUTION & CHANNEL ROI
-- Techniques: Temporal Range Join + ROW_NUMBER() Last-Touch Deduplication
-- Business Value: Attributes each delinquent payment to the single most recent
--                 collection touchpoint within 7 days prior, preventing double-
--                 counting across Call / SMS / Zalo OA / Field Visit channels.
-- =============================================================================

WITH candidate_attributions AS (
    SELECT
        r.payment_id,
        r.loan_id,
        r.total_paid_vnd,
        r.payment_date,
        c.activity_id,
        c.channel,
        c.outcome,
        c.dpd_at_contact,
        CAST(julianday(r.payment_date) - julianday(c.activity_date) AS INTEGER) AS days_to_pay,
        ROW_NUMBER() OVER (
            PARTITION BY r.payment_id
            ORDER BY c.activity_date DESC, c.activity_id DESC
        ) AS rn_last_touch
    FROM fact_repayments r
    JOIN fact_collection_activities c
      ON r.loan_id = c.loan_id
     AND r.payment_date >= c.activity_date
     AND julianday(r.payment_date) - julianday(c.activity_date) <= 7
    WHERE r.payment_status IN ('PAID', 'PARTIAL')
      AND r.payment_date IS NOT NULL
),
last_touch AS (
    SELECT * FROM candidate_attributions WHERE rn_last_touch = 1
),
channel_contacts AS (
    SELECT
        channel,
        COUNT(*) AS total_touchpoints,
        ROUND(AVG(dpd_at_contact), 1) AS avg_dpd_at_contact,
        SUM(CASE WHEN outcome IN ('PROMISE_TO_PAY', 'PAID_ON_SPOT') THEN 1 ELSE 0 END) AS rpc_positive_cnt
    FROM fact_collection_activities
    GROUP BY channel
),
channel_recoveries AS (
    SELECT
        channel,
        COUNT(DISTINCT payment_id) AS attributed_payments_cnt,
        ROUND(AVG(days_to_pay), 2) AS avg_days_to_pay,
        SUM(total_paid_vnd) AS attributed_recovered_vnd
    FROM last_touch
    GROUP BY channel
)
SELECT
    cc.channel,
    cc.total_touchpoints,
    cc.avg_dpd_at_contact,
    ROUND(100.0 * cc.rpc_positive_cnt / NULLIF(cc.total_touchpoints, 0), 2) AS positive_outcome_pct,
    COALESCE(cr.attributed_payments_cnt, 0) AS attributed_payments_cnt,
    ROUND(100.0 * COALESCE(cr.attributed_payments_cnt, 0) / NULLIF(cc.total_touchpoints, 0), 2) AS last_touch_cure_rate_pct,
    COALESCE(cr.avg_days_to_pay, 0.0) AS avg_days_to_pay,
    ROUND(COALESCE(cr.attributed_recovered_vnd, 0) / 1e9, 2) AS attributed_recovered_bn_vnd,
    ROUND(COALESCE(cr.attributed_recovered_vnd, 0) / NULLIF(cc.total_touchpoints, 0) / 1e3, 1) AS recovery_k_vnd_per_touch
FROM channel_contacts cc
LEFT JOIN channel_recoveries cr ON cc.channel = cr.channel
ORDER BY attributed_recovered_bn_vnd DESC;
