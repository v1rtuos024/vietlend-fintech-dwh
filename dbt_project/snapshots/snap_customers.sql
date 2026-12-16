{% snapshot snap_customers %}

{{
    config(
      target_schema='dwh_silver',
      unique_key='customer_id',
      strategy='check',
      check_cols=['credit_tier', 'monthly_income_vnd', 'province', 'occupation'],
      invalidate_hard_deletes=True
    )
}}

SELECT
    customer_id,
    full_name,
    province,
    occupation,
    monthly_income_vnd,
    credit_tier,
    updated_at
FROM {{ source('core_lending', 'customers') }}

{% endsnapshot %}
