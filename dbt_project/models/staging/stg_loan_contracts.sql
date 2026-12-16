{{ config(materialized='view') }}

WITH ranked AS (
    SELECT
        loan_id,
        customer_id,
        branch_code,
        collateral_type,
        appraised_value_vnd,
        principal_vnd,
        ROUND(principal_vnd::NUMERIC / NULLIF(appraised_value_vnd, 0), 4) AS ltv_ratio,
        interest_rate_monthly,
        mgmt_fee_rate_monthly,
        tenor_months,
        disbursement_date,
        DATE_TRUNC('month', disbursement_date)::DATE AS origination_month,
        maturity_date,
        dpd,
        loan_status,
        updated_at,
        ROW_NUMBER() OVER (PARTITION BY loan_id ORDER BY updated_at DESC) AS rn
    FROM {{ source('core_lending', 'loan_contracts') }}
    WHERE principal_vnd > 0
      AND appraised_value_vnd > 0
      AND principal_vnd <= appraised_value_vnd * 0.90
)
SELECT
    loan_id,
    customer_id,
    branch_code,
    collateral_type,
    appraised_value_vnd,
    principal_vnd,
    ltv_ratio,
    interest_rate_monthly,
    mgmt_fee_rate_monthly,
    tenor_months,
    disbursement_date,
    origination_month,
    maturity_date,
    dpd,
    loan_status,
    updated_at
FROM ranked
WHERE rn = 1
