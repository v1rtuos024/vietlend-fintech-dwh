# VietLend — Nền Tảng Kho Dữ Liệu Cho Vay Cầm Cố & Tối Ưu Hóa SQL

**Ngôn ngữ:** [English](README.md) | **Tiếng Việt**

Một nền tảng **Kỹ thuật Dữ liệu Fintech (Data Engineering)** và **Tối ưu Truy vấn SQL (SQL Optimization)** hoàn chỉnh, mô phỏng sát nghiệp vụ cho vay tiêu dùng có tài sản bảo đảm tại Việt Nam (vay đăng ký xe máy/ô tô, vận hành mạng lưới phòng giao dịch toàn quốc, bán chéo bảo hiểm, phân tích nợ quá hạn DPD / ma trận chuyển nhóm nợ Roll-Rate, đo lường hiệu quả thu hồi nợ theo kênh và giám sát chống gian lận).

Chạy cục bộ chỉ trong ~4 giây mà không cần cài đặt thư viện Python bên ngoài (chỉ dùng thư viện chuẩn Python 3.10+ và SQLite tích hợp sẵn), đồng thời đi kèm đầy đủ kiến trúc triển khai thực tế cho **PostgreSQL 16**, **Apache Airflow**, **dbt**, **Docker Compose**, **Linux Shell Ops** và **AWS Terraform IaC** (`ap-southeast-1`).

---

## Các Năng Lực Cốt Lõi Của Nền Tảng

| Lĩnh vực | Tính năng đã triển khai | Mô-đun chính |
|---|---|---|
| **Medallion ETL & Kho Dữ Liệu Kimball** | Bronze (nạp thô + mã băm SHA-256 `_row_hash` truy vết) → Silver (khử trùng lặp `ROW_NUMBER()`, chuẩn hóa SĐT E.164, ẩn danh CCCD, bảng cách ly lỗi `dq_quarantine`, **SCD Type 2** an toàn khi chạy lại) → Gold (**Mô hình Sao Kimball** + ảnh chụp DPD cuối tháng) | [bronze_loader.py](src/etl/bronze_loader.py), [silver_transformer.py](src/etl/silver_transformer.py), [gold_warehouse.py](src/etl/gold_warehouse.py) |
| **Kiểm Định Dữ Liệu & Đối Soát Tài Chính** | 12 kiểm tra tự động (0 VND sai lệch đối soát giữa Silver & Gold, trần tỷ lệ LTV, toàn vẹn một bản ghi hiệu lực SCD2, xác minh ẩn danh PII, cổng SLA cách ly dữ liệu lỗi) | [data_quality.py](src/etl/data_quality.py), [dq_report.json](reports/dq_report.json) |
| **SQL Phân Tích Nâng Cao** | 5 truy vấn SQL thực chiến sử dụng CTE, `WITH RECURSIVE`, hàm cửa sổ (`LAG`, `RANK`, `DENSE_RANK`, `ROW_NUMBER`, khung trượt): Ma trận Roll-Rate DPD, Pareto 80/20 phòng giao dịch, Radar cảnh báo sớm quá hạn, Phân bổ thu hồi nợ Last-Touch 7 ngày và Phát hiện gian lận | [sql/analytics/](sql/analytics/01_vintage_cohort_roll_rate.sql) |
| **Tối Ưu Truy Vấn SQL & Kế Hoạch Thực Thi** | Phòng lab benchmark tự động 6 tình huống so sánh anti-pattern chậm vs. truy vấn tối ưu kèm `EXPLAIN QUERY PLAN`, độ trễ trung vị và đối khớp SHA-256 kết quả (**tăng tốc 1.76x – 64.4x**) | [sql_tuning_lab.py](src/benchmark/sql_tuning_lab.py), [PERFORMANCE_BENCHMARK_REPORT.md](docs/PERFORMANCE_BENCHMARK_REPORT.md) |
| **Kỹ Thuật RDBMS Production** | PostgreSQL 16 phân vùng theo tháng `PARTITION BY RANGE`, chỉ mục partial/BRIN/covering `INCLUDE`, thủ tục PL/pgSQL chuẩn ACID (`sp_disburse_loan`, `sp_post_repayment_waterfall` với `SELECT ... FOR UPDATE`), audit trigger và materialized view cập nhật đồng thời | [01_partitioned_schema.sql](sql/postgres/01_partitioned_schema.sql), [02_stored_procedures_triggers.sql](sql/postgres/02_stored_procedures_triggers.sql) |
| **Điều Phối, dbt & AWS IaC** | Airflow 2.x TaskGroup DAG, dbt staging/incremental mart + SCD2 snapshot, Docker Compose, script Linux có khóa `flock`, hạ tầng Terraform AWS (S3 + CloudFront OAC + ECR/ECS Fargate + EventBridge + RDS PG16), GitHub Actions OIDC CI/CD | [lending_dwh_daily_dag.py](orchestration/airflow/dags/lending_dwh_daily_dag.py), [dbt_project/](dbt_project/dbt_project.yml), [infra/terraform/](infra/terraform/versions.tf) |
| **Rủi Ro Tín Dụng & Báo Cáo Điều Hành** | Xuất feature mart sẵn sàng cho ML (`mart_ml_default_features` → CSV), bảng chấm điểm xác suất vỡ nợ PD dễ giải thích, báo cáo điều hành Markdown và Dashboard HTML song ngữ **Việt / Anh** không cần CDN | [risk_and_reporting.py](src/analytics/risk_and_reporting.py), [dashboard.html](reports/dashboard.html), [executive_briefing.md](reports/executive_briefing.md) |

---

## Khởi Chạy Nhanh (Quickstart)

Chỉ cần **Python 3.10+** để chạy cục bộ không cần thư viện ngoài:

```bash
# 1. Chạy toàn bộ pipeline: Sinh dữ liệu -> Medallion ETL -> Kiểm định DQ -> SQL Phân tích -> Tuning Lab -> Dashboard
python3 run.py all
# (hoặc: make all)

# 2. Chạy bộ kiểm thử tự động (unit, tích hợp, idempotency, phân tích, đối khớp SQL & tài nguyên AWS)
python3 -m unittest discover -s tests -v
# (hoặc: make test)

# 3. Chạy kiểm tra sức khỏe vận hành trên Linux
bash scripts/healthcheck.sh
```

Dashboard `reports/dashboard.html` hỗ trợ song ngữ **Tiếng Việt / English** (mặc định hiển thị **Tiếng Việt**, chuyển nhanh qua nút **VI / EN** ở góc phải trên cùng hoặc tham số `?lang=vi` / `?lang=en`).

Khởi chạy cụm **PostgreSQL 16 + pgAdmin + Apache Airflow** cục bộ bằng Docker Compose:
```bash
docker compose up -d
```

Triển khai lên **AWS (`ap-southeast-1` Singapore: S3 Medallion Data Lake + CloudFront HTTPS Dashboard + ECR/ECS Fargate + EventBridge + tùy chọn RDS PostgreSQL 16)**:
```bash
# Xem trước danh sách tệp đồng bộ S3/RDS (không cần thông tin xác thực AWS)
make aws-dry-run

# Triển khai trực tiếp lên AWS (cần AWS CLI đã cấu hình, Terraform >= 1.6, Docker)
bash scripts/deploy_aws.sh --serverless   # S3 + CloudFront + ECS Fargate (~$0-1/tháng)
# hoặc đầy đủ kèm RDS PostgreSQL 16:
bash scripts/deploy_aws.sh
```
Xem [docs/AWS_DEPLOYMENT.vi.md](docs/AWS_DEPLOYMENT.vi.md) (hoặc bản tiếng Anh [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md)) để biết kiến trúc, chi phí, GitHub Actions OIDC CI/CD và cách gỡ bỏ tài nguyên.

---

## Tổng Quan Kiến Trúc

```text
  [Các lô CSV thô: Lịch sử + Delta]  +  [JSON tỷ giá/khấu hao ngoài]
                         │
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  TẦNG BRONZE  (Nạp thô Idempotent + mã băm SHA-256 + Nhật ký kiểm soát) │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │  Khử trùng lặp ROW_NUMBER() & Kiểm tra hợp lệ
                         ├──────────────────────────► [ dq_quarantine ] (11 dòng lỗi bị cách ly)
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  TẦNG SILVER  (SĐT E.164, Ẩn danh CCCD, Lịch sử SCD Type 2)           │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │  Kết nối SCD2 theo mốc thời gian + Động cơ tính DPD cuối tháng
                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │  TẦNG GOLD    (Mô hình Sao Kimball: 6 Dim, 4 Fact, 4 Mart View)       │
   └─────────────────────┬────────────────────────────────────────────────┘
                         │
         ┌───────────────┼───────────────────┐
         ▼               ▼                   ▼
 [12/12 Cổng DQ]  [5 SQL Nâng cao]   [6 Tình huống SQL Lab] ──► [Dashboard HTML VI/EN & ML CSV]
```

Chi tiết sơ đồ ERD và quyết định thiết kế mô hình: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

---

## Kết Quả Pipeline & Benchmark SQL

### 1. Ảnh Chụp Danh Mục Cho Vay & Chất Lượng Dữ Liệu (Kỳ chốt `2026-10`)
- **Quy mô dữ liệu:** 36 phòng giao dịch tại Việt Nam, 3.000 khách hàng (+247 bản ghi cập nhật lịch sử SCD2), 5.000 khoản vay cầm cố (**341,93 tỷ VND** giải ngân, **222,05 tỷ VND** dư nợ gốc đang hoạt động), **23.164** giao dịch trả nợ, **7.875** lượt tương tác thu hồi nợ, **30.887** bản ghi ảnh chụp danh mục cuối tháng.
- **Kiểm định chất lượng dữ liệu (DQ Audit):** **12 / 12 ĐẠT** — **0 VND** sai lệch đối soát giữa Silver & Gold; cách ly 11/11 bản ghi lỗi trong `dq_quarantine`; kiểm chứng tính bất biến (idempotency) tuyệt đối khi nạp lại batch.
- **Phát hiện rủi ro & chống gian lận:** Ghi nhận **100** cảnh báo rủi ro (`39` vay chồng chéo liên phòng giao dịch, `43` chia nhỏ khoản vay sát ngưỡng phê duyệt 50 triệu VND, `18` tỷ lệ LTV vượt ngưỡng bất thường) cùng 25 khoản vay đang có xu hướng trễ hạn leo thang.

### 2. Benchmark Tối Ưu Hiệu Năng SQL (Kiểm chứng `EXPLAIN QUERY PLAN`)

| Bài toán | Kỹ thuật tối ưu | Chậm (ms) | Nhanh (ms) | Tăng tốc | Khớp kết quả |
|---|---|---:|---:|---:|:---:|
| `CASE_01` | Hàm `strftime()` không dùng Index → Khoảng ngày `[start, end)` có Index | 12.819 | 0.922 | **13.90x** | ĐẠT |
| `CASE_02` | Truy vấn con tương quan `O(N^2)` → CTE một lượt + `AVG() OVER` | 17.794 | 1.876 | **9.49x** | ĐẠT |
| `CASE_03` | Quét bảng + Temp B-Tree → Chỉ mục bao phủ tổ hợp (Index-Only) | 1.533 | 0.138 | **11.11x** | ĐẠT |
| `CASE_04` | Bộ lọc `OR` liên bảng → Tách `UNION ALL` dùng Index Seek độc lập | 1.740 | 0.027 | **64.44x** | ĐẠT |
| `CASE_05` | Phân trang sâu `OFFSET 15,848` → Keyset Seek theo cặp khóa chuẩn ANSI | 0.552 | 0.060 | **9.20x** | ĐẠT |
| `CASE_06` | `JOIN 1:N` phình dữ liệu + `DISTINCT` → Bán kết nối `EXISTS` có Index | 5.316 | 3.018 | **1.76x** | ĐẠT |

Chi tiết kế hoạch thực thi và ghi chú PostgreSQL: [docs/PERFORMANCE_BENCHMARK_REPORT.md](docs/PERFORMANCE_BENCHMARK_REPORT.md)

---

## Cấu Trúc Dự Án

```text
├── run.py                                  # CLI duy nhất (generate, etl, analytics, benchmark, report, aws-sync, aws-job, all)
├── Makefile                                # Các lệnh tự động hóa
├── Dockerfile                              # Container ECS Fargate chạy quyền non-root
├── docker-compose.yml                      # PostgreSQL 16 + pgAdmin + Airflow cục bộ
├── config/pipeline_config.json             # Quy tắc nghiệp vụ (trần LTV, nhóm DPD, SLA kiểm định DQ)
├── src/
│   ├── generator/fintech_data_generator.py # Bộ sinh dữ liệu cho vay giả lập (lịch sử + delta)
│   ├── etl/                                # bronze_loader, silver_transformer, gold_warehouse, data_quality
│   ├── analytics/                          # sql_runner, risk_and_reporting (ML CSV + Dashboard HTML VI/EN)
│   ├── benchmark/sql_tuning_lab.py         # Phòng lab 6 tình huống tối ưu SQL & ghi nhận EXPLAIN
│   └── cloud/                              # aws_sync (S3 + CloudFront + Secrets Manager) & postgres_loader
├── sql/
│   ├── ddl/                                # 01_bronze_schema, 02_silver_schema, 03_gold_star_schema
│   ├── analytics/                          # 5 truy vấn SQL phân tích (Roll-Rate, Pareto, Cảnh báo sớm, Thu hồi nợ, Gian lận)
│   ├── optimization/tuning_cases.sql       # Mã SQL đối chiếu chậm vs. nhanh
│   └── postgres/                           # DDL phân vùng PG16 + thủ tục PL/pgSQL & trigger kiểm toán
├── infra/terraform/                        # Hạ tầng AWS IaC mô-đun hóa (S3, CloudFront OAC, ECR, ECS Fargate, EventBridge, RDS PG16)
├── orchestration/airflow/dags/             # Airflow 2.x TaskGroup DAG
├── dbt_project/                            # Các model dbt staging/mart incremental, tests & SCD2 snapshot
├── scripts/                                # Script Linux: run_daily_etl.sh, healthcheck.sh, deploy_aws.sh, destroy_aws.sh
├── tests/                                  # Kiểm thử unit, tích hợp, idempotency, phân tích, đối khớp SQL & tài nguyên AWS
├── docs/                                   # ARCHITECTURE, AWS_DEPLOYMENT (EN/VI), DATA_DICTIONARY, OPERATIONS_RUNBOOK, PERFORMANCE_BENCHMARK
└── reports/                                # dashboard.html (VI/EN), executive_briefing.md, dq_report.json, ml_feature_store.csv
```

---

## Tài Liệu
- [Kiến trúc & Sơ đồ Star Schema ERD](docs/ARCHITECTURE.md)
- [Hướng dẫn Triển khai AWS Production (Tiếng Việt)](docs/AWS_DEPLOYMENT.vi.md) | [English](docs/AWS_DEPLOYMENT.md)
- [Từ điển Dữ liệu & Chỉ số KPI Fintech](docs/DATA_DICTIONARY.md)
- [Báo cáo Benchmark Tối ưu SQL](docs/PERFORMANCE_BENCHMARK_REPORT.md)
- [Sổ tay Vận hành & Kỹ thuật (Operations Runbook)](docs/OPERATIONS_RUNBOOK.md)
- [Báo cáo Điều hành Danh mục](reports/executive_briefing.md)
- [Dashboard Điều hành HTML (VI / EN)](reports/dashboard.html)
