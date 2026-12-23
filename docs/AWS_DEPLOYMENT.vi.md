# Hướng Dẫn Triển Khai AWS Production (`ap-southeast-1` Singapore)

**Ngôn ngữ:** [English](AWS_DEPLOYMENT.md) | **Tiếng Việt**

Tài liệu này hướng dẫn triển khai **Nền tảng Kho Dữ liệu Cho Vay Cầm Cố & Phân Tích SQL VietLend** lên **Amazon Web Services (AWS)** bằng **Terraform**, **Docker / Amazon ECR**, **ECS Fargate**, **EventBridge Scheduler**, **S3 Medallion Data Lake**, **Amazon RDS PostgreSQL 16**, **Secrets Manager** và **CloudFront OAC**.

---

## 1. Kiến Trúc AWS

```mermaid
flowchart LR
    EB["EventBridge Scheduler<br/>(Hàng ngày 02:00 sáng ICT)"] -->|RunTask| ECS["ECS Fargate Task<br/>(Docker Image từ ECR)"]
    ECR["Amazon ECR<br/>(Quét lỗ hổng khi push)"] -.->|Pull Image| ECS
    SM["AWS Secrets Manager<br/>(Mật khẩu chủ RDS)"] -.->|Đọc Secret| ECS

    ECS -->|Bronze / Gold / DQ / ML CSV| S3Lake["S3 Medallion Data Lake<br/>(SSE-S3 + Vòng đời lưu trữ)"]
    ECS -->|DDL Phân vùng & Upsert| RDS["Amazon RDS PostgreSQL 16<br/>(SG nội bộ, mã hóa GP3)"]
    ECS -->|Xuất bản dashboard.html| S3Dash["S3 Bucket riêng tư cho Dashboard"]
    ECS -->|Nhật ký có cấu trúc| CW["CloudWatch Logs (14 ngày)"]

    S3Dash -->|Origin Access Control| CF["Amazon CloudFront<br/>(Link HTTPS Dashboard VI/EN)"]
    CW -.->|Cảnh báo lỗi| SNS["SNS Alert Topic"]
```

---

## 2. Ước Tính Chi Phí Hàng Tháng (AWS `ap-southeast-1`)

| Chế độ triển khai | Dịch vụ đi kèm | Chi phí (AWS Free Tier) | Chi phí (Sau Free Tier) |
|---|---|---:|---:|
| **Chế độ Serverless** (`--serverless`, `enable_rds=false`) | S3 Data Lake, CloudFront HTTPS Dashboard, ECR, ECS Fargate (chạy ~1 phút/ngày), EventBridge, CloudWatch | **~\$0.00 – \$0.50 / tháng** | **~\$1 – \$2 / tháng** |
| **Chế độ Đầy đủ Warehouse** (`enable_rds=true`) | Toàn bộ dịch vụ trên + **Amazon RDS PostgreSQL 16 (`db.t4g.micro`, 20 GB GP3)** + Secrets Manager | **~\$0.50 – \$1.00 / tháng** (750 giờ Free Tier RDS) | **~\$16 – \$19 / tháng** |

> **Lưu ý tối ưu chi phí:** Sử dụng `--serverless` cho môi trường dev/staging khi không cần chạy RDS liên tục 24/7, hoặc chạy `bash scripts/destroy_aws.sh` để gỡ bỏ tài nguyên khi không còn dùng.

---

## 3. Yêu Cầu Trước Khi Triển Khai

1. Tài khoản AWS có quyền IAM cho S3, CloudFront, ECR, ECS, EventBridge, IAM, CloudWatch Logs, SNS (cùng RDS và Secrets Manager nếu bật RDS).
2. Các công cụ CLI (khi triển khai từ máy cá nhân):
   - `aws` CLI v2 (`aws configure` hoặc `aws sso login`)
   - `terraform` `>= 1.6`
   - `docker` (đang chạy)
   - `python3` `>= 3.10`

Kiểm tra xác thực AWS:
```bash
aws sts get-caller-identity --region ap-southeast-1
```

---

## 4. Cách A: Triển Khai Một Lệnh Từ Máy Cá Nhân

### Chế độ Serverless (Chi phí thấp)
```bash
bash scripts/deploy_aws.sh --serverless
```

### Chế độ Đầy đủ (Bao gồm Amazon RDS PostgreSQL 16 + Secrets Manager)
```bash
bash scripts/deploy_aws.sh
```

Các bước `deploy_aws.sh` tự động thực hiện:
1. Kiểm tra thông tin xác thực AWS (`aws sts get-caller-identity`).
2. Chạy pipeline cục bộ (`python3 run.py all`) + toàn bộ bộ kiểm thử tự động (`unittest`).
3. Khởi tạo kho Amazon ECR qua Terraform (`infra/terraform/`).
4. Build `Dockerfile` (non-root) và push Docker image có gắn phiên bản lên ECR.
5. Triển khai toàn bộ stack Terraform (S3 Data Lake, CloudFront OAC Dashboard, ECS Fargate Cluster & Task Definition, lịch chạy EventBridge hàng ngày, CloudWatch Logs, cảnh báo SNS và tùy chọn RDS PostgreSQL 16).
6. Đồng bộ báo cáo & `dashboard.html` (song ngữ VI/EN) lên S3, làm mới bộ nhớ đệm CloudFront và in ra đường dẫn **HTTPS Dashboard** trực tiếp.

---

## 5. Cách B: Triển Khai Tự Động Qua GitHub Actions CI/CD (OIDC — Không Dùng Access Key Tĩnh)

Workflow [.github/workflows/deploy-aws.yml](../.github/workflows/deploy-aws.yml) tự động kiểm thử và triển khai mỗi khi merge vào `main` hoặc chạy thủ công tại **Actions → Run workflow**:

1. Tạo **IAM OIDC Identity Provider** trong AWS với URL `https://token.actions.githubusercontent.com` và Audience `sts.amazonaws.com`.
2. Tạo **IAM Role** với Trust Policy dùng `StringLike` trên `token.actions.githubusercontent.com:sub` khớp kho GitHub của bạn (lưu ý định dạng claim có thể kèm ID bất biến dạng `repo:<owner>@<owner_id>/<repo>@<repo_id>:*`).
3. Trong GitHub repo → **Settings → Secrets and variables → Actions**, thêm repository secret:
   - `AWS_GITHUB_OIDC_ROLE_ARN`: ARN của IAM Role vừa tạo.
4. *(Khuyến nghị cho các lần deploy lặp lại)* Bỏ chú thích khối `backend "s3"` trong [infra/terraform/versions.tf](../infra/terraform/versions.tf) để lưu trạng thái Terraform từ xa trên S3.
5. Push lên `main` hoặc chạy `workflow_dispatch` với tùy chọn `environment` và `enable_rds: false/true`.

---

## 6. Kiểm Tra Chạy Thử (Dry-Run, Không Cần Quyền AWS)

```bash
python3 run.py aws-sync \
  --bucket vietlend-dwh-dev-datalake-demo \
  --dashboard-bucket vietlend-dwh-dev-dashboard-demo \
  --sync-rds \
  --dry-run
```

---

## 7. Gỡ Bỏ Hạ Tầng (Tránh Phát Sinh Chi Phí)

```bash
# Nếu đã triển khai kèm RDS:
bash scripts/destroy_aws.sh

# Nếu triển khai bằng --serverless:
ENABLE_RDS=false bash scripts/destroy_aws.sh
```
