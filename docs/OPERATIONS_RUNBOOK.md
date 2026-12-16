# Operations & Engineering Runbook

Operational procedures, query optimization guidelines, data-recovery workflows, and scaling architecture for the **VietLend Collateralized Lending Data Platform**.

---

## 1. Pipeline Operations & Failure Recovery

### 1.1 Idempotent Re-Runs & Backfills
Every stage of the Medallion pipeline is designed for safe replay after partial failures or upstream corrections:
- **Bronze Layer:** Enforces `UNIQUE (_batch_id, _source_file, _row_hash)` using `INSERT OR IGNORE`. Re-running an already-ingested batch results in zero duplicate rows.
- **Silver Layer:**
  - Deduplicates incoming rows via `ROW_NUMBER() OVER (PARTITION BY <natural_key> ORDER BY updated_at DESC, _ingestion_id DESC)`.
  - Upserts transactional entities (`silver_loan_contracts`, `silver_repayments`, `silver_collections`) with `ON CONFLICT DO UPDATE WHERE excluded.updated_at >= existing.updated_at`.
  - Guards SCD Type 2 dimensions (`silver_branches_scd2`, `silver_customers_scd2`) against historical replay regressions by verifying `upd_dt >= curr.valid_from` and checking `(natural_key, attr_hash, valid_from)` before expiring active rows.
- **Gold Layer:** Rebuilds conformed facts and month-end portfolio snapshots deterministically from Silver and executes `ANALYZE` to keep query planner statistics fresh.

To trigger a clean full rebuild locally:
```bash
python3 run.py etl --full-refresh
bash scripts/healthcheck.sh
```

### 1.2 Dead-Letter Quarantine Triage (`dq_quarantine`)
Invalid records (negative principal, LTV exceeding the 90% policy cap, malformed dates, orphan foreign keys, unknown credit tiers) are routed to `dq_quarantine` instead of failing the entire batch or corrupting financial totals.

Inspect quarantined rows by rule:
```sql
SELECT batch_id, source_table, rule_violated, COUNT(*) AS rejected_rows
FROM dq_quarantine
GROUP BY batch_id, source_table, rule_violated
ORDER BY rejected_rows DESC;
```
The automated Data Quality gate ([data_quality.py](../src/etl/data_quality.py)) fails the pipeline if the quarantine rate breaches `data_quality.max_quarantine_rate` (`3%`) or if Silver-to-Gold principal/repayment reconciliation drifts by more than `1 VND`.

### 1.3 Linux Cron & Concurrency Locking
Production batch execution on Linux hosts uses [run_daily_etl.sh](../scripts/run_daily_etl.sh), which wraps the CLI in `flock -n` (`/tmp/vietlend_dwh_etl.lock`) to prevent overlapping cron invocations and chains [healthcheck.sh](../scripts/healthcheck.sh) before returning exit status `0`.

---

## 2. SQL Query Performance Guidelines

1. **Preserve SARGability on Indexed Columns:** Never wrap indexed date/timestamp columns in functions (`strftime()`, `DATE_TRUNC()`) inside `WHERE` clauses. Prefer half-open ranges (`payment_date >= '2026-09-01' AND payment_date < '2026-10-01'`).
2. **Eliminate Correlated Subqueries:** Replace per-row correlated aggregations with single-pass CTEs + window functions (`AVG() OVER (PARTITION BY branch_sk)`).
3. **Design Composite Covering Indexes:** Order B-Tree columns by **Equality → Range → Covering/Included** columns (e.g., PostgreSQL `INCLUDE (outstanding_principal_vnd)` or SQLite trailing columns) so analytical aggregations execute as Index-Only Scans without heap lookups.
4. **Decompose Cross-Table `OR` Predicates:** Split `OR` conditions spanning multiple joined tables into disjoint `UNION ALL` branches so each branch executes an index seek.
5. **Use Keyset Pagination for Deep Cursors:** Replace `OFFSET N` with ANSI row-value comparisons (`WHERE (payment_date, payment_id) > (?, ?) ORDER BY payment_date, payment_id LIMIT 50`) for `O(log N)` seek latency.
6. **Prefer Indexed `EXISTS` over `JOIN + DISTINCT`:** When checking existence across 1:N relationships, pair `EXISTS` with a leading composite index on the join + filter columns to short-circuit on the first match.

See measured execution plans across all 6 patterns in [PERFORMANCE_BENCHMARK_REPORT.md](PERFORMANCE_BENCHMARK_REPORT.md).

---

## 3. Concurrency & Transactional Integrity (PostgreSQL 16)

- **Row-Level Locking:** `core_lending.sp_post_repayment_waterfall` ([02_stored_procedures_triggers.sql](../sql/postgres/02_stored_procedures_triggers.sql)) acquires a pessimistic lock (`SELECT ... FOR UPDATE`) on `loan_contracts` prior to computing the repayment waterfall (Penalty → Management Fee → Interest → Principal), preventing lost updates under concurrent cash/NAPAS/e-wallet postings.
- **Immutable Audit Trail:** `trg_audit_loan_mutation` records every `loan_status` and `outstanding_principal` mutation to `audit.loan_status_audit`.
- **Non-Blocking BI Refreshes:** `dwh_gold.mv_branch_daily_kpis` defines a unique index (`uidx_mv_branch_daily_kpis`) to support `REFRESH MATERIALIZED VIEW CONCURRENTLY` without blocking dashboard readers.

---

## 4. Horizontal Scaling Roadmap (100M+ Rows)

| Layer | Current Local / Small-Cloud Footprint | High-Scale Production Evolution |
|---|---|---|
| **Storage** | SQLite / Amazon S3 (CSV/JSON) + RDS PG16 | S3 Parquet / Apache Iceberg partitioned by `origination_month` & `payment_month` |
| **Compute** | Python ETL on ECS Fargate | PySpark / AWS Glue or EMR Serverless for Silver/Gold transformations |
| **Warehouse** | Partitioned PostgreSQL 16 + dbt incremental | PostgreSQL 16 (monthly `PARTITION BY RANGE` + BRIN) or Redshift / ClickHouse |
| **Orchestration** | EventBridge Scheduler / Airflow LocalExecutor | Managed Airflow (MWAA) or KubernetesExecutor with dataset-aware scheduling |
| **Observability** | `etl_job_runs`, `dq_report.json`, CloudWatch + SNS | Great Expectations / Elementary + Prometheus/Grafana + PagerDuty SLA alerts |
