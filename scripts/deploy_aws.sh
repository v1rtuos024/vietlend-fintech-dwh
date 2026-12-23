#!/usr/bin/env bash
# =============================================================================
# One-Command AWS Deployment Script for VietLend Fintech DWH Platform
# Region: ap-southeast-1 (Singapore)
#
# Usage:
#   bash scripts/deploy_aws.sh                 # Full stack (S3 + CloudFront + ECR + ECS + RDS PG16)
#   bash scripts/deploy_aws.sh --serverless    # Low-cost (~$0-1/mo) mode (skip RDS, keep S3+CloudFront+ECS)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${PROJECT_ROOT}/infra/terraform"

ENVIRONMENT="${ENVIRONMENT:-dev}"
AWS_REGION="${AWS_REGION:-ap-southeast-1}"
ENABLE_RDS="true"
IMAGE_TAG="${IMAGE_TAG:-$(date +%Y%m%d%H%M%S)}"

for arg in "$@"; do
    case "${arg}" in
        --serverless) ENABLE_RDS="false" ;;
        --prod)       ENVIRONMENT="prod" ;;
        *)            echo "Unknown argument: ${arg}"; exit 1 ;;
    esac
done

# 1. Verify local prerequisites & AWS credentials
for bin in aws terraform docker python3; do
    if ! command -v "${bin}" >/dev/null 2>&1; then
        echo "[ERROR] Required CLI '${bin}' is not installed. See docs/AWS_DEPLOYMENT.md."
        exit 2
    fi
done

echo "[1/6] Verifying AWS caller identity..."
ACCOUNT_ID="$(aws sts get-caller-identity --region "${AWS_REGION}" --query Account --output text)" || {
    echo "[ERROR] AWS credentials not configured. Run 'aws configure' or 'aws sso login' first."
    exit 3
}
STATE_BUCKET="${TF_STATE_BUCKET:-vietlend-terraform-state-${ACCOUNT_ID}}"

# 2. Run local tests & pipeline verification before touching cloud infrastructure
echo "[2/6] Running local pipeline & automated tests..."
cd "${PROJECT_ROOT}"
python3 run.py all
python3 -m unittest discover -s tests -v

# 3. Bootstrap S3 remote state bucket & ECR repository via Terraform
echo "[3/6] Ensuring S3 state bucket (${STATE_BUCKET}) and provisioning ECR..."
if ! aws s3api head-bucket --bucket "${STATE_BUCKET}" 2>/dev/null; then
    aws s3api create-bucket \
        --bucket "${STATE_BUCKET}" \
        --region "${AWS_REGION}" \
        --create-bucket-configuration "LocationConstraint=${AWS_REGION}"
    aws s3api put-public-access-block \
        --bucket "${STATE_BUCKET}" \
        --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
    aws s3api put-bucket-versioning \
        --bucket "${STATE_BUCKET}" \
        --versioning-configuration Status=Enabled
    aws s3api put-bucket-encryption \
        --bucket "${STATE_BUCKET}" \
        --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
fi
cd "${TF_DIR}"
terraform init -input=false \
    -backend-config="bucket=${STATE_BUCKET}" \
    -backend-config="key=${ENVIRONMENT}/terraform.tfstate"
terraform apply -auto-approve -input=false \
    -target=aws_ecr_repository.etl \
    -var="environment=${ENVIRONMENT}" \
    -var="aws_region=${AWS_REGION}" \
    -var="enable_rds=${ENABLE_RDS}"

ECR_REPO="$(terraform output -raw ecr_repository_url)"
ECR_REGISTRY="${ECR_REPO%/*}"

# 4. Build & Push Docker image to ECR
echo "[4/6] Building and pushing ETL container to ${ECR_REPO}:${IMAGE_TAG}..."
aws ecr get-login-password --region "${AWS_REGION}" | docker login --username AWS --password-stdin "${ECR_REGISTRY}"
cd "${PROJECT_ROOT}"
docker build -t "${ECR_REPO}:${IMAGE_TAG}" -t "${ECR_REPO}:latest" .
docker push "${ECR_REPO}:${IMAGE_TAG}"
docker push "${ECR_REPO}:latest"

# 5. Apply full Terraform stack
echo "[5/6] Applying full AWS Terraform stack (env=${ENVIRONMENT}, enable_rds=${ENABLE_RDS})..."
cd "${TF_DIR}"
terraform apply -auto-approve -input=false \
    -var="environment=${ENVIRONMENT}" \
    -var="aws_region=${AWS_REGION}" \
    -var="enable_rds=${ENABLE_RDS}" \
    -var="image_tag=${IMAGE_TAG}"

LAKE_BUCKET="$(terraform output -raw data_lake_bucket_name)"
DASH_BUCKET="$(terraform output -raw dashboard_bucket_name)"
CF_DIST_ID="$(terraform output -raw cloudfront_distribution_id)"
DASH_URL="$(terraform output -raw dashboard_https_url)"
CLUSTER_NAME="$(terraform output -raw ecs_cluster_name)"
TASK_DEF_ARN="$(terraform output -raw ecs_task_definition_arn)"

# 6. Publish initial artifacts & trigger one-shot ECS Fargate job
echo "[6/6] Publishing initial Data Lake & Dashboard artifacts to S3..."
aws s3 cp "${PROJECT_ROOT}/reports/dashboard.html" "s3://${DASH_BUCKET}/index.html" \
    --content-type "text/html; charset=utf-8" --cache-control "max-age=60" --region "${AWS_REGION}"
aws s3 sync "${PROJECT_ROOT}/reports" "s3://${LAKE_BUCKET}/reports/initial/" --region "${AWS_REGION}"
aws cloudfront create-invalidation --distribution-id "${CF_DIST_ID}" --paths "/index.html" >/dev/null

echo ""
echo "============================================================================="
echo "  AWS DEPLOYMENT SUCCESSFUL"
echo "  Dashboard HTTPS URL : ${DASH_URL}"
echo "  S3 Data Lake Bucket : s3://${LAKE_BUCKET}"
echo "  ECS Cluster         : ${CLUSTER_NAME}"
echo "  ECS Task Definition : ${TASK_DEF_ARN}"
echo "============================================================================="
