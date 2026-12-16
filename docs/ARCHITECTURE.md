# System Architecture & Data Modeling Guide

## 1. End-to-End Medallion Data Flow

The platform implements a production-style **Medallion Architecture** tailored for Vietnam's collateralized retail lending domain (loan origination, repayments, delinquency snapshots, debt recovery, and insurance cross-sell):

```mermaid
flowchart LR
    subgraph Sources["Source Systems"]
        S1["Core Lending OLTP<br/>(Batch 1 Hist + Batch 2 Delta CSV)"]
        S2["External Market Feed<br/>(SBV & Asset Depreciation JSON)"]
    end

    subgraph Bronze["Bronze Layer (Raw Landing)"]
        B1["bronze_* tables<br/>SHA-256 _row_hash dedup"]
        B2["etl_job_runs & etl_watermarks"]
    end

    subgraph Silver["Silver Layer (Conformed & Governed)"]
        Q["dq_quarantine<br/>(Dead-Letter Isolation)"]
        SV1["silver_customers_scd2<br/>silver_branches_scd2<br/>(PII Masked + E.164)"]
        SV2["silver_loan_contracts<br/>silver_repayments<br/>silver_collections"]
    end

    subgraph Gold["Gold Layer (Kimball Star Schema)"]
        D["Dimensions:<br/>dim_date, dim_branch, dim_customer,<br/>dim_collateral_type, dim_loan_product, dim_collector"]
        F["Facts:<br/>fact_loan_disbursements, fact_repayments,<br/>fact_loan_monthly_snapshot, fact_collection_activities"]
    end

    subgraph Serving["Serving & Governance"]
        DQ["12-Point Automated DQ Gate<br/>(0 VND Reconciliation Drift)"]
        M["Data Marts & Advanced SQL<br/>(PAR30/NPL, Roll-Rate, Fraud)"]
        AI["ML Feature Store &<br/>Executive HTML Dashboard"]
    end

    S1 --> B1
    S2 --> B1
    B1 --> B2
    B1 -->|Invalid / Policy Breach| Q
    B1 -->|ROW_NUMBER Dedup| SV1
    B1 -->|ROW_NUMBER Dedup| SV2
    SV1 --> D
    SV2 --> F
    D --> F
    F --> DQ
    DQ -->|PASS| M
    M --> AI
```

---

## 2. Kimball Star Schema ERD (Gold Layer)

```mermaid
erDiagram
    dim_date ||--o{ fact_loan_disbursements : "disbursement_date_key"
    dim_branch ||--o{ fact_loan_disbursements : "branch_sk (SCD2)"
    dim_customer ||--o{ fact_loan_disbursements : "customer_sk (SCD2)"
    dim_collateral_type ||--o{ fact_loan_disbursements : "collateral_sk"
    dim_loan_product ||--o{ fact_loan_disbursements : "product_sk"

    fact_loan_disbursements ||--o{ fact_repayments : "loan_id"
    fact_loan_disbursements ||--o{ fact_loan_monthly_snapshot : "loan_id"
    fact_loan_disbursements ||--o{ fact_collection_activities : "loan_id"
    dim_collector ||--o{ fact_collection_activities : "collector_sk"

    dim_branch {
        int branch_sk PK
        text branch_code
        text region
        text manager_name
        text valid_from
        text valid_to
        int is_current
    }
    dim_customer {
        int customer_sk PK
        text customer_id
        text national_id_masked
        text phone_e164
        text credit_tier
        int monthly_income_vnd
        text valid_from
        text valid_to
        int is_current
    }
    fact_loan_disbursements {
        text loan_id PK
        int branch_sk FK
        int customer_sk FK
        int collateral_sk FK
        int principal_vnd
        real ltv_ratio
        int has_insurance
    }
    fact_loan_monthly_snapshot {
        text snapshot_month PK
        text loan_id PK
        int months_on_book
        int outstanding_principal_vnd
        int dpd
        text dpd_bucket
        int is_par30
        int is_par90_npl
    }
```

---

## 3. Core Engineering Design Decisions

### 3.1 Idempotency & Safe Re-Runs
- **Bronze**: Enforces `UNIQUE (_batch_id, _source_file, _row_hash)` with `INSERT OR IGNORE`. Re-running a failed or already-processed batch produces zero duplicate landings.
- **Silver**: Deduplicates incoming batches using `ROW_NUMBER() OVER (PARTITION BY <natural_key> ORDER BY updated_at DESC, _ingestion_id DESC)` and upserts via `ON CONFLICT DO UPDATE WHERE excluded.updated_at >= existing.updated_at`.
- **Quarantine**: Checks `(batch_id, source_table, record_key, rule_violated)` before inserting into `dq_quarantine`, ensuring re-runs never double-count bad rows.
- **SCD Type 2**: Compares SHA-256 `attr_hash` of tracked business columns (`credit_tier`, `monthly_income_vnd`, `manager_name`, etc.). Unchanged rows are skipped; changed rows expire the prior version (`is_current = 0`, `valid_to = new_effective_date - 1 day`) and insert a new active row.

### 3.2 Point-in-Time SCD Type 2 Fact Attribution
When `fact_loan_disbursements` joins `dim_customer` and `dim_branch`, it resolves the surrogate key active **at the loan's `disbursement_date`** (`disbursement_date BETWEEN valid_from AND valid_to`). This preserves historical underwriting accuracy—e.g., if a customer was `B_NEAR_PRIME` when the loan was originated and later downgraded to `D_SUBPRIME`, vintage credit-risk cohorts accurately reflect the origination-time underwriting tier.

### 3.3 Why Both Transaction Facts AND Periodic Snapshot Facts?
- **Transaction Fact (`fact_repayments`)**: Answers cashflow, collection attribution, and payment-channel analytics at exact event grain.
- **Periodic Snapshot Fact (`fact_loan_monthly_snapshot`)**: Pre-computes month-end `outstanding_principal_vnd`, `months_on_book (MOB)`, and exact historical `dpd` / `dpd_bucket`. Without a snapshot fact, computing historical PAR30 or Roll-Rate matrices across millions of loans would require expensive point-in-time repayment replays on every BI dashboard refresh.

### 3.4 Scaling to Production (PostgreSQL 16 + Airflow + dbt)
While the local demo runs on Python stdlib + SQLite in ~3.5 seconds with zero setup friction, the repository ships full production blueprints:
- **PostgreSQL 16 ([01_partitioned_schema.sql](../sql/postgres/01_partitioned_schema.sql))**: Monthly declarative range partitioning on `payment_transactions(payment_date)` for partition pruning & instant archival, BRIN indexes on append-only timestamps, partial indexes on active/delinquent loans, and `INCLUDE` covering indexes.
- **PL/pgSQL Concurrency ([02_stored_procedures_triggers.sql](../sql/postgres/02_stored_procedures_triggers.sql))**: Pessimistic row locking (`SELECT ... FOR UPDATE`) inside `sp_post_repayment_waterfall` prevents lost updates during concurrent cash/NAPAS/e-wallet repayments, enforcing strict penalty -> fee -> interest -> principal allocation.
- **Orchestration & Transformation**: Apache Airflow 2.x DAG ([lending_dwh_daily_dag.py](../orchestration/airflow/dags/lending_dwh_daily_dag.py)) with `TaskGroup`s, SLAs, retries, and dbt incremental models + snapshots ([dbt_project/](../dbt_project/dbt_project.yml)).
