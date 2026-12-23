#!/usr/bin/env bash
# =============================================================================
# Safe AWS Teardown Script (Destroys all Terraform-managed infrastructure cleanly)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TF_DIR="${SCRIPT_DIR}/../infra/terraform"
ENVIRONMENT="${ENVIRONMENT:-dev}"
AWS_REGION="${AWS_REGION:-ap-southeast-1}"
ENABLE_RDS="${ENABLE_RDS:-true}"

ACCOUNT_ID="$(aws sts get-caller-identity --region "${AWS_REGION}" --query Account --output text)"
STATE_BUCKET="${TF_STATE_BUCKET:-vietlend-terraform-state-${ACCOUNT_ID}}"

cd "${TF_DIR}"
terraform init -input=false \
    -backend-config="bucket=${STATE_BUCKET}" \
    -backend-config="key=${ENVIRONMENT}/terraform.tfstate"
terraform destroy -auto-approve \
    -var="environment=${ENVIRONMENT}" \
    -var="aws_region=${AWS_REGION}" \
    -var="enable_rds=${ENABLE_RDS}"

echo "[OK] All AWS resources destroyed cleanly."
