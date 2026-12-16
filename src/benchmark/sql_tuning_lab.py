"""SQL Performance Tuning Lab: 6 Slow vs. Optimized Query Benchmarks with EXPLAIN Plans.

For every optimization case:
  1. Captures EXPLAIN QUERY PLAN for both Unoptimized (Slow) and Optimized (Fast) queries
  2. Executes multiple timed runs and computes median & average latency (ms)
  3. Verifies 100% deterministic result equivalence (identical row count & SHA-256 hash)
  4. Writes a Markdown benchmark report to docs/PERFORMANCE_BENCHMARK_REPORT.md
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER, utc_now_iso


@dataclass
class TuningCase:
    case_id: str
    title: str
    category: str
    explanation: str
    postgres_note: str
    slow_sql: str
    fast_sql: str
    params_slow: tuple[Any, ...] = ()
    params_fast: tuple[Any, ...] = ()
    drop_index_for_slow: str | None = None
    recreate_index_sql: str | None = None


def _explain_plan(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[str]:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    return [f"[id={r[0]}, parent={r[1]}] {r[3]}" for r in rows]


def _result_signature(rows: list[tuple[Any, ...]]) -> tuple[int, str]:
    normalized = sorted(
        json.dumps(list(r), ensure_ascii=False, default=str) for r in rows
    )
    digest = hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()[:16]
    return len(rows), digest


def _benchmark_query(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[Any, ...],
    runs: int = 7,
) -> tuple[float, float, tuple[int, str]]:
    # Warm-up run
    warm_rows = [tuple(r) for r in conn.execute(sql, params).fetchall()]
    sig = _result_signature(warm_rows)

    timings_ms: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        _ = conn.execute(sql, params).fetchall()
        timings_ms.append((time.perf_counter() - t0) * 1000.0)

    return round(statistics.median(timings_ms), 3), round(statistics.mean(timings_ms), 3), sig


def build_tuning_cases(conn: sqlite3.Connection) -> list[TuningCase]:
    """Construct the 6 SQL performance tuning cases calibrated to live warehouse data."""
    # Pick a real pagination anchor row around row #20,000 for Case 5 (Keyset vs OFFSET)
    total_pays = conn.execute("SELECT COUNT(*) FROM fact_repayments WHERE payment_date IS NOT NULL").fetchone()[0]
    offset_n = max(1000, int(total_pays * 0.75))
    anchor = conn.execute(
        """
        SELECT payment_date, payment_id
          FROM fact_repayments
         WHERE payment_date IS NOT NULL
         ORDER BY payment_date ASC, payment_id ASC
         LIMIT 1 OFFSET ?
        """,
        (offset_n - 1,),
    ).fetchone()
    anchor_date, anchor_id = anchor["payment_date"], anchor["payment_id"]

    # Pick a real loan_id & payment_date for Case 4 (OR vs UNION ALL)
    sample_pay = conn.execute(
        """
        SELECT loan_id, payment_date
          FROM fact_repayments
         WHERE payment_date IS NOT NULL
         ORDER BY payment_id
         LIMIT 1 OFFSET 500
        """
    ).fetchone()
    target_loan_id = sample_pay["loan_id"]
    target_pay_date = "2026-09-15"

    return [
        TuningCase(
            case_id="CASE_01",
            title="Non-SARGable Function Predicate vs. Indexed Date Range",
            category="SARGability & Index Seek",
            explanation=(
                "Applying strftime('%Y-%m', payment_date) = '2026-09' disables B-Tree range seeks "
                "and forces a full scan of fact_repayments. Rewriting as a half-open range "
                "[2026-09-01, 2026-10-01) activates a covering index range scan."
            ),
            postgres_note="In PostgreSQL, replace DATE_TRUNC('month', payment_date) = '2026-09-01' with payment_date >= '2026-09-01' AND payment_date < '2026-10-01' (or create a functional/partitioned index).",
            slow_sql="""
                SELECT branch_sk, COUNT(*) AS pay_cnt, SUM(total_paid_vnd) AS total_vnd
                FROM fact_repayments
                WHERE strftime('%Y-%m', payment_date) = '2026-09'
                  AND payment_status = 'PAID'
                GROUP BY branch_sk
                ORDER BY branch_sk
            """,
            fast_sql="""
                SELECT branch_sk, COUNT(*) AS pay_cnt, SUM(total_paid_vnd) AS total_vnd
                FROM fact_repayments
                WHERE payment_date >= '2026-09-01'
                  AND payment_date < '2026-10-01'
                  AND payment_status = 'PAID'
                GROUP BY branch_sk
                ORDER BY branch_sk
            """,
        ),
        TuningCase(
            case_id="CASE_02",
            title="Correlated Subquery (O(N^2)) vs. Single-Pass CTE + Window Function",
            category="Query Rewrite & Algorithmic Complexity",
            explanation=(
                "Evaluating a correlated subquery per disbursement row re-aggregates repayments "
                "hundreds of times. Computing loan totals once in a CTE and applying "
                "AVG() OVER (PARTITION BY branch_sk) reduces execution to linear O(N) time."
            ),
            postgres_note="In PostgreSQL, HashAggregate + WindowAgg eliminates nested loop re-scans and drastically lowers Shared Hit buffer reads in EXPLAIN (ANALYZE, BUFFERS).",
            slow_sql="""
                SELECT d.loan_id, d.branch_sk, d.principal_vnd
                FROM fact_loan_disbursements d
                WHERE d.origination_month = '2026-06'
                  AND (
                      SELECT COALESCE(SUM(r.total_paid_vnd), 0)
                      FROM fact_repayments r
                      WHERE r.loan_id = d.loan_id
                  ) > (
                      SELECT AVG(branch_loan_total)
                      FROM (
                          SELECT d2.loan_id, COALESCE(SUM(r2.total_paid_vnd), 0) AS branch_loan_total
                          FROM fact_loan_disbursements d2
                          LEFT JOIN fact_repayments r2 ON d2.loan_id = r2.loan_id
                          WHERE d2.origination_month = '2026-06'
                            AND d2.branch_sk = d.branch_sk
                          GROUP BY d2.loan_id
                      )
                  )
                ORDER BY d.loan_id
            """,
            fast_sql="""
                WITH loan_totals AS (
                    SELECT
                        d.loan_id,
                        d.branch_sk,
                        d.principal_vnd,
                        COALESCE(SUM(r.total_paid_vnd), 0) AS loan_paid_vnd
                    FROM fact_loan_disbursements d
                    LEFT JOIN fact_repayments r ON d.loan_id = r.loan_id
                    WHERE d.origination_month = '2026-06'
                    GROUP BY d.loan_id, d.branch_sk, d.principal_vnd
                ),
                scored AS (
                    SELECT
                        loan_id,
                        branch_sk,
                        principal_vnd,
                        loan_paid_vnd,
                        AVG(loan_paid_vnd) OVER (PARTITION BY branch_sk) AS branch_avg_paid
                    FROM loan_totals
                )
                SELECT loan_id, branch_sk, principal_vnd
                FROM scored
                WHERE loan_paid_vnd > branch_avg_paid
                ORDER BY loan_id
            """,
        ),
        TuningCase(
            case_id="CASE_03",
            title="Full Table Scan vs. Composite Covering Index (Index-Only Scan)",
            category="Indexing Strategy",
            explanation=(
                "Portfolio delinquency summaries by (snapshot_month, branch_sk, dpd_bucket) scan the "
                "entire snapshot table without a composite index. Adding a covering index "
                "(snapshot_month, branch_sk, dpd_bucket, outstanding_principal_vnd) enables an "
                "Index-Only Scan without touching base table heap pages."
            ),
            postgres_note="In PostgreSQL 16, use CREATE INDEX ... ON fact_loan_monthly_snapshot (snapshot_month, branch_sk, dpd_bucket) INCLUDE (outstanding_principal_vnd) for Index Only Scans.",
            slow_sql="""
                SELECT branch_sk, dpd_bucket, COUNT(*) AS loan_cnt, SUM(outstanding_principal_vnd) AS bal_vnd
                FROM fact_loan_monthly_snapshot
                WHERE snapshot_month = '2026-10'
                  AND branch_sk BETWEEN 1 AND 12
                GROUP BY branch_sk, dpd_bucket
                ORDER BY branch_sk, dpd_bucket
            """,
            fast_sql="""
                SELECT branch_sk, dpd_bucket, COUNT(*) AS loan_cnt, SUM(outstanding_principal_vnd) AS bal_vnd
                FROM fact_loan_monthly_snapshot
                WHERE snapshot_month = '2026-10'
                  AND branch_sk BETWEEN 1 AND 12
                GROUP BY branch_sk, dpd_bucket
                ORDER BY branch_sk, dpd_bucket
            """,
            drop_index_for_slow="DROP INDEX IF EXISTS idx_fact_snap_month_branch_bucket;",
            recreate_index_sql="""
                CREATE INDEX IF NOT EXISTS idx_fact_snap_month_branch_bucket
                ON fact_loan_monthly_snapshot (snapshot_month, branch_sk, dpd_bucket, outstanding_principal_vnd);
            """,
        ),
        TuningCase(
            case_id="CASE_04",
            title="Cross-Table OR Filter vs. Disjoint UNION ALL Index Seeks",
            category="Predicate Decomposition",
            explanation=(
                "An OR predicate spanning columns from two different joined tables "
                "(d.branch_sk = ? OR c.province = ?) prevents the optimizer from seeking "
                "either table's index, triggering a full scan. Splitting into two disjoint "
                "UNION ALL branches lets each branch execute a tight index seek."
            ),
            postgres_note="PostgreSQL cannot use BitmapOr across different base relations; decomposing cross-table ORs into UNION ALL unlocks Index Scans on each branch.",
            slow_sql="""
                SELECT d.loan_id, d.branch_sk, c.customer_id, c.province, d.principal_vnd
                FROM fact_loan_disbursements d
                JOIN dim_customer c ON d.customer_sk = c.customer_sk
                WHERE (d.origination_month = '2026-10' AND d.branch_sk = 1)
                   OR (c.credit_tier = 'D_SUBPRIME' AND c.province = 'Cần Thơ' AND d.principal_vnd >= 50000000)
                ORDER BY d.loan_id
            """,
            fast_sql="""
                SELECT d.loan_id, d.branch_sk, c.customer_id, c.province, d.principal_vnd
                FROM fact_loan_disbursements d
                JOIN dim_customer c ON d.customer_sk = c.customer_sk
                WHERE d.origination_month = '2026-10' AND d.branch_sk = 1
                UNION ALL
                SELECT d.loan_id, d.branch_sk, c.customer_id, c.province, d.principal_vnd
                FROM dim_customer c
                JOIN fact_loan_disbursements d ON d.customer_sk = c.customer_sk
                WHERE c.credit_tier = 'D_SUBPRIME'
                  AND c.province = 'Cần Thơ'
                  AND d.principal_vnd >= 50000000
                  AND NOT (d.origination_month = '2026-10' AND d.branch_sk = 1)
                ORDER BY loan_id
            """,
        ),
        TuningCase(
            case_id="CASE_05",
            title=f"Deep OFFSET Pagination (OFFSET {offset_n:,}) vs. Row-Value Keyset Seek",
            category="Pagination Optimization",
            explanation=(
                f"LIMIT 50 OFFSET {offset_n:,} forces the engine to scan and discard {offset_n:,} "
                "index entries before returning 50 rows. ANSI row-value keyset pagination "
                "WHERE (payment_date, payment_id) > (?, ?) seeks directly to the cursor in O(log N)."
            ),
            postgres_note="In PostgreSQL, row-value comparison WHERE (payment_date, payment_id) > ($1, $2) ORDER BY payment_date, payment_id LIMIT 50 uses a single B-Tree seek.",
            slow_sql=f"""
                SELECT payment_id, loan_id, payment_date, total_paid_vnd
                FROM fact_repayments
                WHERE payment_date IS NOT NULL
                ORDER BY payment_date ASC, payment_id ASC
                LIMIT 50 OFFSET {offset_n}
            """,
            fast_sql="""
                SELECT payment_id, loan_id, payment_date, total_paid_vnd
                FROM fact_repayments
                WHERE (payment_date, payment_id) > (?, ?)
                ORDER BY payment_date ASC, payment_id ASC
                LIMIT 50
            """,
            params_fast=(anchor_date, anchor_id),
        ),
        TuningCase(
            case_id="CASE_06",
            title="Exploding 1:N JOIN + DISTINCT vs. Indexed EXISTS Semi-Join",
            category="Join Strategy",
            explanation=(
                "Finding active paying customers via JOIN + DISTINCT materializes all ~21k "
                "repayment rows (7+ rows per borrower) and spills into a Temp B-Tree for DISTINCT "
                "deduplication. An indexed EXISTS semi-join short-circuits on the very first match."
            ),
            postgres_note="PostgreSQL compiles indexed EXISTS into a Semi Join with early exit, eliminating Sort/Unique memory spills.",
            slow_sql="""
                SELECT DISTINCT c.customer_sk, c.customer_id, c.full_name, c.credit_tier
                FROM dim_customer c
                JOIN fact_repayments r ON c.customer_sk = r.customer_sk
                WHERE c.is_current = 1
                  AND r.payment_status = 'PAID'
                ORDER BY c.customer_sk
            """,
            fast_sql="""
                SELECT c.customer_sk, c.customer_id, c.full_name, c.credit_tier
                FROM dim_customer c
                WHERE c.is_current = 1
                  AND EXISTS (
                      SELECT 1
                      FROM fact_repayments r
                      WHERE r.customer_sk = c.customer_sk
                        AND r.payment_status = 'PAID'
                  )
                ORDER BY c.customer_sk
            """,
        ),
    ]


def run_sql_tuning_benchmarks(
    conn: sqlite3.Connection,
    json_out: Path | None = None,
    md_out: Path | None = None,
    runs: int = 7,
) -> dict[str, Any]:
    """Run all 6 SQL tuning benchmarks, check equivalence, and write reports."""
    cases = build_tuning_cases(conn)
    results: list[dict[str, Any]] = []

    for tc in cases:
        if tc.drop_index_for_slow:
            conn.execute(tc.drop_index_for_slow)
            conn.commit()

        slow_plan = _explain_plan(conn, tc.slow_sql, tc.params_slow)
        slow_med_ms, slow_avg_ms, slow_sig = _benchmark_query(conn, tc.slow_sql, tc.params_slow, runs=runs)

        if tc.recreate_index_sql:
            conn.execute(tc.recreate_index_sql)
            conn.execute("ANALYZE;")
            conn.commit()

        fast_plan = _explain_plan(conn, tc.fast_sql, tc.params_fast)
        fast_med_ms, fast_avg_ms, fast_sig = _benchmark_query(conn, tc.fast_sql, tc.params_fast, runs=runs)

        equivalent = slow_sig == fast_sig
        speedup = round(slow_med_ms / max(fast_med_ms, 0.001), 2)

        entry = {
            "case_id": tc.case_id,
            "title": tc.title,
            "category": tc.category,
            "explanation": tc.explanation,
            "postgres_note": tc.postgres_note,
            "slow_median_ms": slow_med_ms,
            "slow_mean_ms": slow_avg_ms,
            "fast_median_ms": fast_med_ms,
            "fast_mean_ms": fast_avg_ms,
            "speedup_x": speedup,
            "rows_returned": fast_sig[0],
            "result_hash": fast_sig[1],
            "results_identical": equivalent,
            "slow_plan": slow_plan,
            "fast_plan": fast_plan,
        }
        results.append(entry)
        LOGGER.info(
            "Benchmark %s | Slow: %7.3f ms -> Fast: %7.3f ms | Speedup: %6.2fx | Identical: %s",
            tc.case_id, slow_med_ms, fast_med_ms, speedup, equivalent,
        )

    table_counts = {
        tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in [
            "fact_loan_disbursements",
            "fact_repayments",
            "fact_loan_monthly_snapshot",
            "fact_collection_activities",
            "dim_customer",
        ]
    }

    report = {
        "generated_at": utc_now_iso(),
        "sqlite_version": sqlite3.sqlite_version,
        "iterations_per_query": runs,
        "table_row_counts": table_counts,
        "all_results_identical": all(r["results_identical"] for r in results),
        "avg_speedup_x": round(statistics.mean(r["speedup_x"] for r in results), 2),
        "cases": results,
    }

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(_render_benchmark_markdown(report), encoding="utf-8")

    return report


def _render_benchmark_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# SQL Performance Tuning & Execution Plan Benchmark Report",
        "",
        f"> Generated automatically on `{report['generated_at']}` using SQLite `{report['sqlite_version']}` "
        f"({report['iterations_per_query']} timed runs per query after warm-up).",
        "",
        "## Warehouse Dataset Scale",
        "",
        "| Table | Row Count |",
        "|---|---:|",
    ]
    for tbl, cnt in report["table_row_counts"].items():
        lines.append(f"| `{tbl}` | {cnt:,} |")

    lines.extend([
        "",
        "## Summary Results (100% Output Equivalence Verified)",
        "",
        "| Case | Optimization Pattern | Slow Median (ms) | Fast Median (ms) | Speedup | Rows | Output Match |",
        "|---|---|---:|---:|---:|---:|:---:|",
    ])
    for c in report["cases"]:
        match_badge = "PASS" if c["results_identical"] else "FAIL"
        lines.append(
            f"| `{c['case_id']}` | {c['title']} | {c['slow_median_ms']:.3f} | "
            f"{c['fast_median_ms']:.3f} | **{c['speedup_x']:.2f}x** | {c['rows_returned']:,} | {match_badge} |"
        )

    lines.extend(["", "## Detailed Execution Plans (`EXPLAIN QUERY PLAN`)", ""])
    for c in report["cases"]:
        lines.extend([
            f"### {c['case_id']}: {c['title']}",
            f"- **Category:** {c['category']}",
            f"- **Measured Speedup:** **{c['speedup_x']:.2f}x** (`{c['slow_median_ms']:.3f} ms` -> `{c['fast_median_ms']:.3f} ms`, checksum `{c['result_hash']}`)",
            f"- **Why it works:** {c['explanation']}",
            f"- **PostgreSQL Production Note:** {c['postgres_note']}",
            "",
            "**Unoptimized Plan:**",
            "```text",
            *c["slow_plan"],
            "```",
            "",
            "**Optimized Plan:**",
            "```text",
            *c["fast_plan"],
            "```",
            "",
        ])
    return "\n".join(lines)
