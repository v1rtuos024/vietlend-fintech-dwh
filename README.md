# VietLend — Collateralized Lending Data Warehouse & SQL Optimization Platform

**Language:** **English** | [Tiếng Việt](README.vi.md)

An end-to-end Fintech Data Engineering and SQL Optimization platform modeled on Vietnam's secured consumer lending domain (vehicle-title loans, nationwide branch network operations, insurance cross-sell, delinquency/DPD roll-rate analytics, debt collection attribution, and anti-fraud monitoring).

Runs locally in ~4 seconds with zero external Python dependencies (Python 3.10+ stdlib + built-in SQLite), while shipping full production blueprints for **PostgreSQL 16**, **Apache Airflow**, **dbt**, **Docker Compose**, **Linux Shell Ops**, and **AWS Terraform IaC** (`ap-southeast-1`).

---

## Core Platform Capabilities

| Domain | Capabilities Implemented | Key Modules |
|---|---|---|
| **Medallion ETL & Kimball DWH** | Bronze (raw landing + SHA-256 `_row_hash` lineage) → Silver (`ROW_NUMBER()` dedup, E.164 phones, CCCD PII masking, dead-letter `dq_quarantine`, replay-safe **SCD Type 2**) → Gold (**Kimball Star Schema** + periodic month-end DPD snapshots) | [bronze_loader.py](src/etl/bronze_loader.py), [silver_transformer.py](src/etl/silver_transformer.py), [gold_warehouse.py](src/etl/gold_warehouse.py) |
| **Data Quality & Reconciliation** | 12 automated assertions (0 VND Silver-vs-Gold financial reconciliation drift, LTV policy cap, SCD2 single-active integrity, PII masking verification, quarantine SLA gate) | [data_quality.py](src/etl/data_quality.py), [dq_report.json](reports/dq_report.json) |
| **Advanced Analytical SQL** | 5 production SQL queries using CTEs, `WITH RECURSIVE`, window functions (`LAG`, `RANK`, `DENSE_RANK`, `ROW_NUMBER`, rolling frames): DPD Roll-Rate Matrix, Branch 80/20 Pareto, Early-Warning Delinquency Radar, 7-Day Last-Touch Collection Attribution, and Anti-Fraud Detection | [sql/analytics/](sql/analytics/01_vintage_cohort_roll_rate.sql) |
| **SQL Query Tuning & Execution Plans** | Automated 6-case benchmark lab comparing slow anti-patterns vs. optimized rewrites with `EXPLAIN QUERY PLAN`, median latency, and SHA-256 output equivalence (**1.76x – 64.4x speedup**) | [sql_tuning_lab.py](src/benchmark/sql_tuning_lab.py), [PERFORMANCE_BENCHMARK_REPORT.md](docs/PERFORMANCE_BENCHMARK_REPORT.md) |
| **Production RDBMS Engineering** | PostgreSQL 16 monthly `PARTITION BY RANGE`, partial/BRIN/`INCLUDE` covering indexes, ACID PL/pgSQL procedures (`sp_disburse_loan`, `sp_post_repayment_waterfall` with `SELECT ... FOR UPDATE`), audit triggers, and concurrent materialized views | [01_partitioned_schema.sql](sql/postgres/01_partitioned_schema.sql), [02_stored_procedures_triggers.sql](sql/postgres/02_stored_procedures_triggers.sql) |
| **Orchestration, dbt & AWS IaC** | Airflow 2.x TaskGroup DAG, dbt staging/incremental mart models + SCD2 snapshot, Docker Compose, `flock`-guarded Linux scripts, Terraform AWS stack (S3 + CloudFront OAC + ECR/ECS Fargate + EventBridge + RDS PG16), GitHub Actions OIDC CI/CD | [lending_dwh_daily_dag.py](orchestration/airflow/dags/lending_dwh_daily_dag.py), [dbt_project/](dbt_project/dbt_project.yml), [infra/terraform/](infra/terraform/versions.tf) |
| **Credit Risk & Executive Reporting** | ML-ready feature mart export (`mart_ml_default_features` → CSV), explainable PD risk scorecard, Markdown executive briefing, and zero-dependency static HTML dashboard | [risk_and_reporting.py](src/analytics/risk_and_reporting.py), [dashboard.html](reports/dashboard.html), [executive_briefing.md](reports/executive_briefing.md) |

---

## Quickstart

Requires only **Python 3.10+** for zero-dependency local execution:

```bash
# 1. Run full pipeline: Generate Data -> Medallion ETL -> DQ Gate -> SQL Analytics -> Tuning Lab -> Dashboard
python3 run.py all
# (or: make all)

# 2. Run automated unit, integration, idempotency, analytics, SQL equivalence & AWS asset tests
python3 -m unittest discover -s tests -v
# (or: make test)

# 3. Run Linux operational healthcheck
bash scripts/healthcheck.sh
```

Spin up the local **PostgreSQL 16 + pgAdmin + Apache Airflow** stack with Docker Compose:
```bash
docker compose up -d
```

Deploy to **AWS (`ap-southeast-1` Singapore: S3 Medallion Data Lake + CloudFront HTTPS Dashboard + ECR/ECS Fargate + EventBridge + optional RDS PostgreSQL 16)**:
```bash
# Preview exact S3/RDS upload manifest locally (no AWS credentials needed)
make aws-dry-run

# Deploy live to AWS (requires configured AWS CLI, Terraform >= 1.6, Docker)
bash scripts/deploy_aws.sh --serverless   # S3 + CloudFront + ECS Fargate (~$0-1/mo)
# or full stack including RDS PostgreSQL 16:
bash scripts/deploy_aws.sh
```
See [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md) for architecture, cost breakdown, GitHub Actions OIDC CI/CD, and teardown.

---

## Architecture Overview

```text
  [Raw CSV Batches: Historical + Delta]  +  [External SBV/Depreciation JSON]
                         │
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  BRONZE LAYER  (Idempotent Raw Landing + SHA-256 _row_hash + Audit)  │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │  ROW_NUMBER() Deduplication & Validation
                         ├──────────────────────────► [ dq_quarantine ] (11 corrupt rows isolated)
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  SILVER LAYER  (E.164 Phones, Masked CCCD PII, SCD Type 2 History)   │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │  Point-in-Time SCD2 Joins + Month-End DPD Engine
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  GOLD LAYER    (Kimball Star Schema: 6 Dims, 4 Facts, 4 Mart Views)  │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │
         ┌───────────────┼───────────────────┐
         ▼               ▼                   ▼
  [12/12 DQ Gate]  [5 Advanced SQL]   [6-Case SQL Tuning Lab]  ──► [Executive HTML Dashboard & ML CSV]
```

Full ERD & modeling decisions: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

---

## Pipeline & SQL Benchmark Results

### 1. Lending Portfolio & Data Quality Snapshot (As-of `2026-10`)
- **Dataset Scale:** 36 Vietnamese branches, 3,000 customers (+247 SCD2 historical updates), 5,000 collateralized loans (**341.93B VND** disbursed, **222.05B VND** active AUM), **23,164** repayments, **7,875** collection touchpoints, **30,887** month-end portfolio snapshots.
- **Data Quality Audit:** **12 / 12 PASS** — **0 VND** reconciliation drift between Silver & Gold; 11/11 corrupt records isolated in `dq_quarantine`; strict idempotency verified on repeat batch loads.
- **Risk & Anti-Fraud Detection:** Flagged **100** risk alerts (`39` cross-branch loan stacking, `43` approval-threshold splitting below 50M VND, `18` high-LTV outliers) plus 25 active escalating-lateness loans.

### 2. SQL Performance Tuning Benchmark (`EXPLAIN QUERY PLAN` Verified)

| Case | Optimization Pattern | Slow (ms) | Fast (ms) | Speedup | Output Match |
|---|---|---:|---:|---:|:---:|
| `CASE_01` | Non-SARGable `strftime()` → Indexed Date Range `[start, end)` | 12.819 | 0.922 | **13.90x** | PASS |
| `CASE_02` | Correlated Subquery `O(N^2)` → Single-Pass CTE + `AVG() OVER` | 17.794 | 1.876 | **9.49x** | PASS |
| `CASE_03` | Scan + Temp B-Tree → Composite Covering Index (Index-Only) | 1.533 | 0.138 | **11.11x** | PASS |
| `CASE_04` | Cross-Table `OR` Filter → Disjoint `UNION ALL` Index Seeks | 1.740 | 0.027 | **64.44x** | PASS |
| `CASE_05` | Deep `OFFSET 15,848` → ANSI Row-Value Keyset Seek Pagination | 0.552 | 0.060 | **9.20x** | PASS |
| `CASE_06` | Exploding 1:N `JOIN + DISTINCT` → Indexed `EXISTS` Semi-Join | 5.316 | 3.018 | **1.76x** | PASS |

Full execution plans & PostgreSQL production notes: [docs/PERFORMANCE_BENCHMARK_REPORT.md](docs/PERFORMANCE_BENCHMARK_REPORT.md)

---

## Project Structure

```text
├── run.py                                  # Single-entry CLI (generate, etl, analytics, benchmark, report, aws-sync, aws-job, all)
├── Makefile                                # Automation targets
├── Dockerfile                              # Non-root ECS Fargate container
├── docker-compose.yml                      # Local PostgreSQL 16 + pgAdmin + Airflow standalone
├── config/pipeline_config.json             # Business rules (LTV cap, DPD buckets, DQ SLAs)
├── src/
│   ├── generator/fintech_data_generator.py # Historical + Delta synthetic lending data generator
│   ├── etl/                                # bronze_loader, silver_transformer, gold_warehouse, data_quality
│   ├── analytics/                          # sql_runner, risk_and_reporting (ML CSV + HTML Dashboard)
│   ├── benchmark/sql_tuning_lab.py         # 6-case SQL optimization benchmark & EXPLAIN capture
│   └── cloud/                              # aws_sync (S3 + CloudFront + Secrets Manager) & postgres_loader
├── sql/
│   ├── ddl/                                # 01_bronze_schema, 02_silver_schema, 03_gold_star_schema
│   ├── analytics/                          # 5 analytical SQL scripts (Roll-Rate, Pareto, Early Warning, Attribution, Fraud)
│   ├── optimization/tuning_cases.sql       # Side-by-side slow vs. fast SQL reference
│   └── postgres/                           # Partitioned PG16 DDL + PL/pgSQL procedures & audit triggers
├── infra/terraform/                        # Modular AWS IaC (S3, CloudFront OAC, ECR, ECS Fargate, EventBridge, RDS PG16)
├── orchestration/airflow/dags/             # Production Airflow 2.x TaskGroup DAG
├── dbt_project/                            # dbt staging/mart incremental models, tests & SCD2 snapshot
├── scripts/                                # Linux ops: run_daily_etl.sh, healthcheck.sh, deploy_aws.sh, destroy_aws.sh
├── tests/                                  # Unit, integration, idempotency, analytics, SQL equivalence & AWS asset tests
├── docs/                                   # ARCHITECTURE, AWS_DEPLOYMENT, DATA_DICTIONARY, OPERATIONS_RUNBOOK, PERFORMANCE_BENCHMARK
└── reports/                                # Generated dashboard.html, executive_briefing.md, dq_report.json, ml_feature_store.csv
```

---

## Documentation
- [Architecture & Star Schema ERD](docs/ARCHITECTURE.md)
- [AWS Production Deployment Guide](docs/AWS_DEPLOYMENT.md)
- [Data Dictionary & Fintech KPIs](docs/DATA_DICTIONARY.md)
- [SQL Performance Benchmark Report](docs/PERFORMANCE_BENCHMARK_REPORT.md)
- [Operations & Engineering Runbook](docs/OPERATIONS_RUNBOOK.md)
- [Executive Portfolio Briefing](reports/executive_briefing.md)
- [Executive HTML Dashboard](reports/dashboard.html)
