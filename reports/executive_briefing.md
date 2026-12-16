# VietLend Executive Portfolio & Data Platform Briefing

> As-of Snapshot: `2026-10` | Generated: `2026-12-20T16:36:33Z`

## 1. Portfolio Headline KPIs

| KPI | Value |
|---|---:|
| Total Originated Loans (12M) | 5,000 |
| Active Loans (2026-10) | 4,031 |
| Total Disbursed Volume | 341.93B VND |
| Active AUM (Outstanding Principal) | 222.05B VND |
| Gross Revenue (Interest + Fees + Penalties + Insurance) | 55.86B VND |
| Average Loan Ticket | 68,385,940 VND |
| Portfolio Average LTV | 61.95% |
| Insurance Cross-Sell Attach Rate | 51.78% |
| **PAR30 Rate (AUM > 30 DPD)** | **14.25%** |
| **NPL Rate (AUM > 90 DPD)** | **11.16%** |

## 2. Active Portfolio by DPD Bucket

| DPD Bucket | Active Loans | Outstanding AUM (Bn VND) |
|---|---:|---:|
| `B0_CURRENT` | 3,363 | 182.48 |
| `B1_1_30` | 144 | 7.93 |
| `B2_31_60` | 69 | 3.92 |
| `B3_61_90` | 64 | 2.94 |
| `B4_NPL_90P` | 391 | 24.78 |

## 3. Top 10 Branches by Active AUM

| Branch | Region | Loans | Active AUM (Bn) | PAR30 % | NPL % | Ins Attach % |
|---|---|---:|---:|---:|---:|---:|
| `MN05` PGD Long An - Tân An | Miền Nam | 251 | 14.14 | 17.94% | 13.29% | 54.18% |
| `MB03` PGD Quảng Ninh - Hạ Long | Miền Bắc | 227 | 12.01 | 8.34% | 6.86% | 51.10% |
| `MB04` PGD Thái Nguyên - Hoàng Văn Thụ | Miền Bắc | 234 | 11.78 | 30.84% | 24.10% | 51.71% |
| `MB02` PGD Bắc Ninh - Trần Hưng Đạo | Miền Bắc | 220 | 11.56 | 12.21% | 10.07% | 51.82% |
| `MT06` PGD Đắk Lắk - Buôn Ma Thuột | Miền Trung | 253 | 11.36 | 10.45% | 9.77% | 50.99% |
| `MN07` PGD Bà Rịa - Vũng Tàu | Miền Nam | 248 | 11.03 | 21.78% | 18.13% | 50.40% |
| `MN04` PGD Cần Thơ - Ninh Kiều | Miền Nam | 245 | 10.75 | 10.28% | 9.85% | 52.65% |
| `MB01` PGD Hải Phòng - Lạch Tray | Miền Bắc | 241 | 10.53 | 10.56% | 9.02% | 49.79% |
| `MT03` PGD Nghệ An - TP Vinh | Miền Trung | 237 | 10.34 | 18.09% | 16.44% | 52.74% |
| `MT05` PGD Khánh Hòa - Nha Trang | Miền Trung | 214 | 9.89 | 11.29% | 7.65% | 50.93% |

## 4. Debt Collection Last-Touch Channel ROI

| Channel | Touchpoints | Positive RPC % | 7d Cure Rate % | Recovered (Bn VND) | Recovery / Touch (k VND) |
|---|---:|---:|---:|---:|---:|
| `CALL` | 4,182 | 49.26% | 29.32% | 9.56 | 2,286.4 |
| `ZALO_OA` | 1,657 | 47.62% | 27.58% | 3.32 | 2,003.5 |
| `SMS` | 1,557 | 47.08% | 28.52% | 3.13 | 2,008.8 |
| `FIELD_VISIT` | 479 | 59.92% | 33.82% | 1.31 | 2,730.6 |

## 5. Anti-Fraud & Credit Policy Alerts

- Total automated SQL risk alerts detected: **100**
  - `APPROVAL_THRESHOLD_SPLITTING`: **43** flagged contracts
  - `CROSS_BRANCH_STACKING`: **39** flagged contracts
  - `HIGH_LTV_OUTLIER`: **18** flagged contracts

## 6. AI-Ready Credit Risk Scorecard Segmentation (Active Book)

| Predicted Risk Band | Active Loans | Exposed AUM (Bn VND) |
|---|---:|---:|
| `LOW` | 2,081 | 76.62 |
| `MEDIUM` | 1,221 | 89.19 |
| `HIGH` | 210 | 24.15 |
| `CRITICAL` | 519 | 32.09 |

## 7. Data Platform Governance & SQL Optimization Health

- **Data Quality Audit:** `PASS` (12/12 checks passed, 0 VND reconciliation drift)
- **SQL Tuning Benchmark:** Average **18.32x** latency speedup across 6 production query patterns (100% identical outputs verified)
- **ML Feature Store Export:** `5,000` loan feature vectors exported to `reports/ml_feature_store.csv`
