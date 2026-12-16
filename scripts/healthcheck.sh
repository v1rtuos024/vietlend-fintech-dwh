#!/usr/bin/env bash
# =============================================================================
# Linux Data Warehouse & Data Quality Healthcheck Script
# Verifies DB integrity, DQ pass status, latest ETL job status, and report files
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
DB_PATH="${PROJECT_ROOT}/data/warehouse/vietlend_dwh.db"
DQ_REPORT="${PROJECT_ROOT}/reports/dq_report.json"

if [[ ! -f "${DB_PATH}" ]]; then
    echo "[FAIL] Warehouse database missing at ${DB_PATH}"
    exit 2
fi

if [[ ! -f "${DQ_REPORT}" ]]; then
    echo "[FAIL] Data Quality report missing at ${DQ_REPORT}"
    exit 3
fi

python3 - "${DB_PATH}" "${DQ_REPORT}" <<'PY'
import json
import sqlite3
import sys

db_path, dq_path = sys.argv[1], sys.argv[2]

with open(dq_path, "r", encoding="utf-8") as f:
    dq = json.load(f)

if dq.get("overall_status") != "PASS":
    print(f"[FAIL] DQ status is {dq.get('overall_status')} ({dq.get('passed_checks')}/{dq.get('total_checks')})")
    sys.exit(4)

conn = sqlite3.connect(db_path)
integrity = conn.execute("PRAGMA quick_check;").fetchone()[0]
failed_jobs = conn.execute("SELECT COUNT(*) FROM etl_job_runs WHERE status = 'FAILED'").fetchone()[0]
loan_cnt = conn.execute("SELECT COUNT(*) FROM fact_loan_disbursements").fetchone()[0]
snap_cnt = conn.execute("SELECT COUNT(*) FROM fact_loan_monthly_snapshot").fetchone()[0]
conn.close()

if integrity != "ok" or failed_jobs > 0 or loan_cnt == 0:
    print(f"[FAIL] integrity={integrity}, failed_jobs={failed_jobs}, loans={loan_cnt}")
    sys.exit(5)

print(
    f"[OK] Warehouse healthy | SQLite={integrity} | DQ={dq['passed_checks']}/{dq['total_checks']} PASS "
    f"| Loans={loan_cnt:,} | MonthlySnapshots={snap_cnt:,} | FailedJobs={failed_jobs}"
)
PY
