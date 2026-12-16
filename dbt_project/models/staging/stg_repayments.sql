{{ config(materialized='view') }}

SELECT
    payment_id,
    loan_id,
    branch_code,
    installment_no,
    due_date,
    payment_date,
    GREATEST(0, (payment_date - due_date)) AS days_late,
    principal_paid_vnd,
    interest_paid_vnd,
    fee_paid_vnd,
    penalty_paid_vnd,
    (principal_paid_vnd + interest_paid_vnd + fee_paid_vnd + penalty_paid_vnd) AS total_paid_vnd,
    payment_channel,
    payment_status,
    created_at
FROM {{ source('core_lending', 'payment_transactions') }}
WHERE principal_paid_vnd >= 0
  AND interest_paid_vnd >= 0
