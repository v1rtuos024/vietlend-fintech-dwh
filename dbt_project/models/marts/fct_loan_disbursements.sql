{{
    config(
        materialized='incremental',
        unique_key='loan_id',
        incremental_strategy='merge'
    )
}}

WITH loans AS (
    SELECT * FROM {{ ref('stg_loan_contracts') }}
    {% if is_incremental() %}
    WHERE updated_at >= (SELECT COALESCE(MAX(updated_at), '1900-01-01'::TIMESTAMPTZ) FROM {{ this }})
    {% endif %}
),
repay_agg AS (
    SELECT
        loan_id,
        COUNT(*) AS paid_installments,
        SUM(principal_paid_vnd) AS total_principal_paid_vnd,
        SUM(interest_paid_vnd + fee_paid_vnd + penalty_paid_vnd) AS total_revenue_collected_vnd,
        MAX(days_late) AS max_days_late
    FROM {{ ref('stg_repayments') }}
    WHERE payment_status IN ('PAID', 'PARTIAL')
    GROUP BY loan_id
)
SELECT
    l.loan_id,
    l.customer_id,
    l.branch_code,
    l.collateral_type,
    l.origination_month,
    l.disbursement_date,
    l.principal_vnd,
    l.appraised_value_vnd,
    l.ltv_ratio,
    GREATEST(0, l.principal_vnd - COALESCE(r.total_principal_paid_vnd, 0)) AS outstanding_principal_vnd,
    COALESCE(r.total_revenue_collected_vnd, 0) AS total_revenue_collected_vnd,
    COALESCE(r.paid_installments, 0) AS paid_installments,
    COALESCE(r.max_days_late, 0) AS max_days_late,
    l.dpd,
    CASE WHEN l.dpd > 30 THEN 1 ELSE 0 END AS is_par30,
    CASE WHEN l.dpd > 90 THEN 1 ELSE 0 END AS is_npl,
    l.loan_status,
    l.updated_at
FROM loans l
LEFT JOIN repay_agg r ON l.loan_id = r.loan_id
