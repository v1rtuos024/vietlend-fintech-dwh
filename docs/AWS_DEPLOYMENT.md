# AWS Production Deployment Guide (`ap-southeast-1` Singapore)

**Language:** **English** | [Tiếng Việt](AWS_DEPLOYMENT.vi.md)

This guide deploys the **VietLend Collateralized Lending Data Warehouse & SQL Platform** onto **Amazon Web Services (AWS)** using **Terraform**, **Docker / Amazon ECR**, **ECS Fargate**, **EventBridge Scheduler**, **S3 Medallion Data Lake**, **Amazon RDS PostgreSQL 16**, **Secrets Manager**, and **CloudFront OAC**.

---

## 1. AWS Architecture

```mermaid
flowchart LR
    EB["EventBridge Scheduler<br/>(Daily 02:00 AM ICT)"] -->|RunTask| ECS["ECS Fargate Task<br/>(Docker Image from ECR)"]
    ECR["Amazon ECR<br/>(Scan-on-Push)"] -.->|Pull Image| ECS
    SM["AWS Secrets Manager<br/>(RDS Master Password)"] -.->|Read Secret| ECS

    ECS -->|Bronze / Gold / DQ / ML CSV| S3Lake["S3 Medallion Data Lake<br/>(SSE-S3 + Lifecycle Tiering)"]
    ECS -->|Partitioned DDL & Upsert| RDS["Amazon RDS PostgreSQL 16<br/>(Private SG, GP3 Encrypted)"]
    ECS -->|Publish dashboard.html| S3Dash["Private S3 Dashboard Bucket"]
    ECS -->|Structured Logs| CW["CloudWatch Logs (14d)"]

    S3Dash -->|Origin Access Control| CF["Amazon CloudFront<br/>(HTTPS Executive Dashboard URL)"]
    CW -.->|Alerts| SNS["SNS Alert Topic"]
```

---

## 2. Monthly Cost Estimate (AWS `ap-southeast-1`)

| Mode | Services Included | Estimated Cost (AWS Free Tier) | Estimated Cost (Post-Free Tier) |
|---|---|---:|---:|
| **Serverless Mode** (`--serverless`, `enable_rds=false`) | S3 Data Lake, CloudFront HTTPS Dashboard, ECR, ECS Fargate (1 min/day), EventBridge, CloudWatch | **~$0.00 – $0.50 / mo** | **~$1 – $2 / mo** |
| **Full Warehouse Mode** (`enable_rds=true`) | Everything above + **Amazon RDS PostgreSQL 16 (`db.t4g.micro`, 20 GB GP3)** + Secrets Manager | **~$0.50 – $1.00 / mo** (750 hrs RDS Free Tier) | **~$16 – $19 / mo** |

> **Cost Optimization Note:** Use `--serverless` for low-cost dev/staging deployments when an always-on RDS instance is not needed, or run `bash scripts/destroy_aws.sh` when tearing down ephemeral environments.

---

## 3. Prerequisites (On Your Local Machine or CI Runner)

1. An AWS account with IAM permissions for S3, CloudFront, ECR, ECS, EventBridge, IAM, Secrets Manager, and RDS.
2. Installed CLIs:
   - `aws` CLI v2 (`aws configure` or `aws sso login`)
   - `terraform` `>= 1.6`
   - `docker` (running daemon)
   - `python3` `>= 3.10`

Verify authentication first:
```bash
aws sts get-caller-identity --region ap-southeast-1
```

---

## 4. Option A: One-Command Local Deployment

### Serverless Mode (S3 + CloudFront + ECS Fargate Only)
```bash
bash scripts/deploy_aws.sh --serverless
```

### Full Stack Mode (Includes Amazon RDS PostgreSQL 16 + Secrets Manager)
```bash
bash scripts/deploy_aws.sh
```

What `deploy_aws.sh` executes automatically:
1. Validates AWS credentials (`aws sts get-caller-identity`).
2. Runs local pipeline (`python3 run.py all`) + full unit/idempotency/SQL test suite (`unittest`).
3. Provisions Amazon ECR via Terraform (`infra/terraform/`).
4. Builds the non-root `Dockerfile` and pushes versioned image to ECR.
5. Applies the full Terraform stack (S3 Data Lake, CloudFront OAC Dashboard, ECS Fargate Cluster & Task Definition, EventBridge daily schedule, CloudWatch Logs, SNS alerts, and optional RDS PostgreSQL 16).
6. Publishes initial reports & `dashboard.html` to S3, invalidates CloudFront, and prints your live **HTTPS Dashboard URL**.

---

## 5. Option B: Automated GitHub Actions CI/CD (OIDC — Zero Static Keys)

The workflow [.github/workflows/deploy-aws.yml](../.github/workflows/deploy-aws.yml) deploys automatically on every merge to `main` (or manually via **Actions -> Run workflow**):

1. Create an AWS IAM OIDC Identity Provider for `token.actions.githubusercontent.com` and a deploy role trusting your GitHub repository.
2. In your GitHub repo **Settings -> Secrets and variables -> Actions**, add:
   - `AWS_GITHUB_OIDC_ROLE_ARN`: ARN of your IAM role.
3. Push to `main` (or trigger `workflow_dispatch` with `enable_rds: false/true`).

---

## 6. Dry-Run Verification (No AWS Credentials Required)

You can inspect the exact S3 Medallion key layout and RDS payload counts locally without touching AWS:
```bash
python3 run.py aws-sync \
  --bucket vietlend-dwh-dev-datalake-demo \
  --dashboard-bucket vietlend-dwh-dev-dashboard-demo \
  --sync-rds \
  --dry-run
```

---

## 7. Teardown (Avoid Ongoing Charges)

```bash
# If deployed with RDS enabled:
bash scripts/destroy_aws.sh

# If deployed with --serverless:
ENABLE_RDS=false bash scripts/destroy_aws.sh
```
