#!/usr/bin/env bash
# =============================================================================
# Production-grade Linux ETL Wrapper Script (Cron / Systemd safe)
# Features: strict mode, flock concurrency guard, structured log rotation hook
# Example crontab (02:00 AM daily):
#   0 2 * * * /home/agent/workspace/scripts/run_daily_etl.sh >> /home/agent/workspace/logs/cron.log 2>&1
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_ROOT}/logs"
LOCK_FILE="/tmp/vietlend_dwh_etl.lock"
RUN_DATE="${1:-$(date +%Y-%m-%d)}"

mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/etl_${RUN_DATE}.log"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | [SHELL-OPS] | $*" | tee -a "${LOG_FILE}"
}

# Prevent overlapping executions using flock (if installed)
if command -v flock >/dev/null 2>&1; then
    exec 200>"${LOCK_FILE}"
    if ! flock -n 200; then
        log "ERROR: Another ETL instance is already running (lock: ${LOCK_FILE}). Exiting."
        exit 1
    fi
fi

log "Starting VietLend Daily DWH Pipeline for run_date=${RUN_DATE}"
cd "${PROJECT_ROOT}"

python3 run.py all 2>&1 | tee -a "${LOG_FILE}"
EXIT_CODE="${PIPESTATUS[0]}"

if [[ "${EXIT_CODE}" -ne 0 ]]; then
    log "CRITICAL: Pipeline exited with non-zero code ${EXIT_CODE}"
    exit "${EXIT_CODE}"
fi

log "Pipeline completed successfully. Running post-load healthcheck..."
"${SCRIPT_DIR}/healthcheck.sh" 2>&1 | tee -a "${LOG_FILE}"
log "Daily ETL & healthcheck finished cleanly."
