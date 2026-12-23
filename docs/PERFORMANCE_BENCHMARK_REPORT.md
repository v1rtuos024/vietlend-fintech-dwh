# SQL Performance Tuning & Execution Plan Benchmark Report

> Generated automatically on `2026-12-23T14:38:10Z` using SQLite `3.54.1` (7 timed runs per query after warm-up).

## Warehouse Dataset Scale

| Table | Row Count |
|---|---:|
| `fact_loan_disbursements` | 5,000 |
| `fact_repayments` | 23,164 |
| `fact_loan_monthly_snapshot` | 30,887 |
| `fact_collection_activities` | 7,875 |
| `dim_customer` | 3,247 |

## Summary Results (100% Output Equivalence Verified)

| Case | Optimization Pattern | Slow Median (ms) | Fast Median (ms) | Speedup | Rows | Output Match |
|---|---|---:|---:|---:|---:|:---:|
| `CASE_01` | Non-SARGable Function Predicate vs. Indexed Date Range | 8.881 | 0.668 | **13.29x** | 36 | PASS |
| `CASE_02` | Correlated Subquery (O(N^2)) vs. Single-Pass CTE + Window Function | 12.279 | 1.292 | **9.50x** | 125 | PASS |
| `CASE_03` | Full Table Scan vs. Composite Covering Index (Index-Only Scan) | 0.977 | 0.091 | **10.74x** | 46 | PASS |
| `CASE_04` | Cross-Table OR Filter vs. Disjoint UNION ALL Index Seeks | 1.120 | 0.021 | **53.33x** | 5 | PASS |
| `CASE_05` | Deep OFFSET Pagination (OFFSET 15,848) vs. Row-Value Keyset Seek | 0.335 | 0.038 | **8.82x** | 50 | PASS |
| `CASE_06` | Exploding 1:N JOIN + DISTINCT vs. Indexed EXISTS Semi-Join | 3.580 | 1.839 | **1.95x** | 2,083 | PASS |

## Detailed Execution Plans (`EXPLAIN QUERY PLAN`)

### CASE_01: Non-SARGable Function Predicate vs. Indexed Date Range
- **Category:** SARGability & Index Seek
- **Measured Speedup:** **13.29x** (`8.881 ms` -> `0.668 ms`, checksum `e3b4f70642773d1f`)
- **Why it works:** Applying strftime('%Y-%m', payment_date) = '2026-09' disables B-Tree range seeks and forces a full scan of fact_repayments. Rewriting as a half-open range [2026-09-01, 2026-10-01) activates a covering index range scan.
- **PostgreSQL Production Note:** In PostgreSQL, replace DATE_TRUNC('month', payment_date) = '2026-09-01' with payment_date >= '2026-09-01' AND payment_date < '2026-10-01' (or create a functional/partitioned index).

**Unoptimized Plan:**
```text
[id=8, parent=0] SCAN fact_repayments USING INDEX idx_fact_repay_branch_due
```

**Optimized Plan:**
```text
[id=7, parent=0] SEARCH fact_repayments USING COVERING INDEX idx_fact_repay_paydate_status (payment_date>? AND payment_date<?)
[id=14, parent=0] USE TEMP B-TREE FOR GROUP BY
```

### CASE_02: Correlated Subquery (O(N^2)) vs. Single-Pass CTE + Window Function
- **Category:** Query Rewrite & Algorithmic Complexity
- **Measured Speedup:** **9.50x** (`12.279 ms` -> `1.292 ms`, checksum `5fc460ebd0f12a8c`)
- **Why it works:** Evaluating a correlated subquery per disbursement row re-aggregates repayments hundreds of times. Computing loan totals once in a CTE and applying AVG() OVER (PARTITION BY branch_sk) reduces execution to linear O(N) time.
- **PostgreSQL Production Note:** In PostgreSQL, HashAggregate + WindowAgg eliminates nested loop re-scans and drastically lowers Shared Hit buffer reads in EXPLAIN (ANALYZE, BUFFERS).

**Unoptimized Plan:**
```text
[id=4, parent=0] SEARCH d USING INDEX idx_fact_disb_month_branch (origination_month=?)
[id=10, parent=0] CORRELATED SCALAR SUBQUERY 1
[id=16, parent=10] SEARCH r USING INDEX idx_fact_repay_loan_inst (loan_id=?)
[id=33, parent=0] CORRELATED SCALAR SUBQUERY 3
[id=36, parent=33] CO-ROUTINE (subquery-2)
[id=45, parent=36] SEARCH d2 USING INDEX idx_fact_disb_month_branch (origination_month=? AND branch_sk=?)
[id=52, parent=36] SEARCH r2 USING INDEX idx_fact_repay_loan_inst (loan_id=?) LEFT-JOIN
[id=60, parent=36] USE TEMP B-TREE FOR GROUP BY
[id=106, parent=33] SCAN (subquery-2)
[id=123, parent=0] USE TEMP B-TREE FOR ORDER BY
```

**Optimized Plan:**
```text
[id=2, parent=0] CO-ROUTINE scored
[id=5, parent=2] CO-ROUTINE (subquery-4)
[id=7, parent=5] CO-ROUTINE loan_totals
[id=16, parent=7] SEARCH d USING INDEX idx_fact_disb_month_branch (origination_month=?)
[id=21, parent=7] SEARCH r USING INDEX idx_fact_repay_loan_inst (loan_id=?) LEFT-JOIN
[id=29, parent=7] USE TEMP B-TREE FOR GROUP BY
[id=80, parent=5] SCAN loan_totals
[id=92, parent=5] USE TEMP B-TREE FOR ORDER BY
[id=111, parent=2] SCAN (subquery-4)
[id=171, parent=0] SCAN scored
[id=183, parent=0] USE TEMP B-TREE FOR ORDER BY
```

### CASE_03: Full Table Scan vs. Composite Covering Index (Index-Only Scan)
- **Category:** Indexing Strategy
- **Measured Speedup:** **10.74x** (`0.977 ms` -> `0.091 ms`, checksum `a8dc31c4a964deb8`)
- **Why it works:** Portfolio delinquency summaries by (snapshot_month, branch_sk, dpd_bucket) scan the entire snapshot table without a composite index. Adding a covering index (snapshot_month, branch_sk, dpd_bucket, outstanding_principal_vnd) enables an Index-Only Scan without touching base table heap pages.
- **PostgreSQL Production Note:** In PostgreSQL 16, use CREATE INDEX ... ON fact_loan_monthly_snapshot (snapshot_month, branch_sk, dpd_bucket) INCLUDE (outstanding_principal_vnd) for Index Only Scans.

**Unoptimized Plan:**
```text
[id=8, parent=0] SEARCH fact_loan_monthly_snapshot USING INDEX sqlite_autoindex_fact_loan_monthly_snapshot_1 (snapshot_month=?)
[id=16, parent=0] USE TEMP B-TREE FOR GROUP BY
```

**Optimized Plan:**
```text
[id=7, parent=0] SEARCH fact_loan_monthly_snapshot USING COVERING INDEX idx_fact_snap_month_branch_bucket (snapshot_month=? AND branch_sk>? AND branch_sk<?)
```

### CASE_04: Cross-Table OR Filter vs. Disjoint UNION ALL Index Seeks
- **Category:** Predicate Decomposition
- **Measured Speedup:** **53.33x** (`1.120 ms` -> `0.021 ms`, checksum `550d3f8ed586154f`)
- **Why it works:** An OR predicate spanning columns from two different joined tables (d.branch_sk = ? OR c.province = ?) prevents the optimizer from seeking either table's index, triggering a full scan. Splitting into two disjoint UNION ALL branches lets each branch execute a tight index seek.
- **PostgreSQL Production Note:** PostgreSQL cannot use BitmapOr across different base relations; decomposing cross-table ORs into UNION ALL unlocks Index Scans on each branch.

**Unoptimized Plan:**
```text
[id=5, parent=0] SCAN d USING INDEX sqlite_autoindex_fact_loan_disbursements_1
[id=8, parent=0] SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
```

**Optimized Plan:**
```text
[id=1, parent=0] MERGE (UNION ALL)
[id=3, parent=1] LEFT
[id=8, parent=3] SEARCH d USING INDEX idx_fact_disb_month_branch (origination_month=? AND branch_sk=?)
[id=14, parent=3] SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
[id=25, parent=3] USE TEMP B-TREE FOR ORDER BY
[id=38, parent=1] RIGHT
[id=44, parent=38] SEARCH c USING INDEX idx_dim_customer_tier (credit_tier=? AND province=?)
[id=50, parent=38] SEARCH d USING INDEX idx_fact_disb_customer (customer_sk=?)
[id=70, parent=38] USE TEMP B-TREE FOR ORDER BY
```

### CASE_05: Deep OFFSET Pagination (OFFSET 15,848) vs. Row-Value Keyset Seek
- **Category:** Pagination Optimization
- **Measured Speedup:** **8.82x** (`0.335 ms` -> `0.038 ms`, checksum `4fe10d626280b929`)
- **Why it works:** LIMIT 50 OFFSET 15,848 forces the engine to scan and discard 15,848 index entries before returning 50 rows. ANSI row-value keyset pagination WHERE (payment_date, payment_id) > (?, ?) seeks directly to the cursor in O(log N).
- **PostgreSQL Production Note:** In PostgreSQL, row-value comparison WHERE (payment_date, payment_id) > ($1, $2) ORDER BY payment_date, payment_id LIMIT 50 uses a single B-Tree seek.

**Unoptimized Plan:**
```text
[id=8, parent=0] SEARCH fact_repayments USING INDEX idx_fact_repay_keyset (payment_date>?)
```

**Optimized Plan:**
```text
[id=5, parent=0] SEARCH fact_repayments USING INDEX idx_fact_repay_keyset ((payment_date,payment_id)>(?,?))
```

### CASE_06: Exploding 1:N JOIN + DISTINCT vs. Indexed EXISTS Semi-Join
- **Category:** Join Strategy
- **Measured Speedup:** **1.95x** (`3.580 ms` -> `1.839 ms`, checksum `989271ab29ca8f51`)
- **Why it works:** Finding active paying customers via JOIN + DISTINCT materializes all ~21k repayment rows (7+ rows per borrower) and spills into a Temp B-Tree for DISTINCT deduplication. An indexed EXISTS semi-join short-circuits on the very first match.
- **PostgreSQL Production Note:** PostgreSQL compiles indexed EXISTS into a Semi Join with early exit, eliminating Sort/Unique memory spills.

**Unoptimized Plan:**
```text
[id=5, parent=0] SCAN c
[id=9, parent=0] SEARCH r USING COVERING INDEX idx_fact_repay_cust_status (customer_sk=? AND payment_status=?)
```

**Optimized Plan:**
```text
[id=5, parent=0] SCAN c
[id=9, parent=0] SEARCH r EXISTS USING COVERING INDEX idx_fact_repay_cust_status (customer_sk=? AND payment_status=?)
```
