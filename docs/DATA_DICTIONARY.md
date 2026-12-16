# Data Dictionary & Fintech KPI Definitions

## 1. Domain KPI Formulas (Collateralized Consumer Lending)

| Metric | Vietnamese Term | Formula / Business Definition |
|---|---|---|
| **Disbursed Volume** | Doanh số giải ngân | `SUM(fact_loan_disbursements.principal_vnd)` |
| **Active AUM** | Dư nợ gốc đang hoạt động | `SUM(fact_loan_monthly_snapshot.outstanding_principal_vnd)` at latest `snapshot_month` |
| **LTV Ratio** | Tỷ lệ cho vay / giá trị tài sản | `principal_vnd / appraised_value_vnd` (Hard policy cap: `<= 90%`) |
| **DPD** | Số ngày quá hạn | Days elapsed since the earliest unpaid installment `due_date` as of `snapshot_date` |
| **PAR30 Rate** | Tỷ lệ nợ quá hạn trên 30 ngày | `SUM(outstanding WHERE dpd >= 31) / SUM(outstanding)` |
| **NPL Rate (PAR90)** | Tỷ lệ nợ xấu (Nhóm 3-5 / >90 ngày) | `SUM(outstanding WHERE dpd >= 91) / SUM(outstanding)` |
| **Roll Rate** | Tỷ lệ chuyển nhóm nợ | `% of loans in Bucket X at month T-1 moving to Bucket Y at month T` |
| **Vintage MOB Curve** | Đường cong nợ xấu theo tuổi khoản vay | `PAR30 or NPL balance at MOB k / Cohort Origination Principal` |
| **Insurance Attach Rate** | Tỷ lệ bán kèm bảo hiểm | `SUM(has_insurance) / COUNT(loan_id)` |
| **7-Day Last-Touch Cure Rate** | Tỷ lệ thu hồi trong 7 ngày (Last-Touch) | `% of collection touchpoints attributed as the most recent contact <= 7 days before a payment` |
| **PTP Kept Rate** | Tỷ lệ giữ lời hứa thanh toán | `SUM(outcome = 'PROMISE_TO_PAY' AND paid within 7d) / SUM(outcome = 'PROMISE_TO_PAY')` |

---

## 2. DPD Bucket Taxonomy

| Bucket Code | DPD Range | Operational Ownership |
|---|---|---|
| `B0_CURRENT` | `0` | Branch Servicing / Auto-Reminders |
| `B1_1_30` | `1 – 30` | `TEAM_EARLY_CALL` (Call / SMS / Zalo OA) |
| `B2_31_60` | `31 – 60` | `TEAM_MID_RECOVERY` (Call + Early Field Visit) |
| `B3_61_90` | `61 – 90` | `TEAM_FIELD_NORTH` / `TEAM_FIELD_SOUTH` |
| `B4_NPL_90P` | `91+` | `TEAM_LEGAL_NPL` (Field Recovery & Asset Liquidation) |

---

## 3. Warehouse Table Catalog

### Bronze Layer (Raw Landing & Observability)
- `bronze_branches`, `bronze_customers`, `bronze_loan_contracts`, `bronze_repayments`, `bronze_collections`, `bronze_market_benchmarks`: Verbatim source text columns + `_batch_id`, `_source_file`, `_ingested_at`, `_row_hash`.
- `dq_quarantine`: Rejected rows with `source_table`, `record_key`, `rule_violated`, and raw JSON payload.
- `etl_job_runs`: Per-stage execution timestamps, row counts (`rows_read`, `rows_written`, `rows_quarantined`), and `status`.
- `etl_watermarks`: Incremental processing state per pipeline.

### Silver Layer (Cleansed, Conformed & SCD Type 2)
- `silver_branches_scd2`: SCD Type 2 branch master (`branch_sk`, `branch_code`, `manager_name`, `valid_from`, `valid_to`, `is_current`, `attr_hash`).
- `silver_customers_scd2`: SCD Type 2 customer master with E.164 normalized `phone_e164` (`+84...`), masked `national_id_masked`, SHA-256 `national_id_hash`, derived `age_band`, and tracked `credit_tier` / `monthly_income_vnd`.
- `silver_loan_contracts`: Deduplicated, policy-validated loan contracts (`CHECK (ltv_ratio <= 1.0)`).
- `silver_repayments`: Deduplicated repayment installments with calculated `days_late` and `total_paid_vnd`.
- `silver_collections`: Validated collection activities (`CALL`, `SMS`, `ZALO_OA`, `FIELD_VISIT`).
- `silver_market_benchmarks`: Monthly SBV benchmark rate and collateral depreciation / liquidity indices ingested from JSON.

### Gold Layer (Kimball Star Schema & Data Marts)
- **Dimensions**: `dim_date`, `dim_branch`, `dim_customer`, `dim_collateral_type`, `dim_loan_product`, `dim_collector`.
- **Facts**:
  - `fact_loan_disbursements` (Grain: 1 row per originated loan)
  - `fact_repayments` (Grain: 1 row per scheduled/paid installment)
  - `fact_loan_monthly_snapshot` (Grain: 1 row per loan × month-end)
  - `fact_collection_activities` (Grain: 1 row per collection touchpoint)
- **Serving Views (Data Marts)**:
  - `mart_branch_performance`: Branch AUM, Gross Revenue, Avg Ticket, LTV, Insurance Attach %, PAR30 %, NPL %.
  - `mart_vintage_cohort_analysis`: Origination Month × MOB Vintage PAR30/NPL curves.
  - `mart_collection_efficiency`: Collector-level touchpoints, PTP Kept Rate, 7-Day Cure Rate, Attributed Recovery.
  - `mart_ml_default_features`: 27-column ML-ready feature matrix bridging Data Engineering to Data Science.
