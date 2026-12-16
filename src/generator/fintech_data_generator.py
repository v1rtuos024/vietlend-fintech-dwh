"""Realistic Vietnamese Collateralized Lending Dataset Generator.

Generates two realistic OLTP extraction batches:
  - batch_01_historical (2025-11-01 to 2026-10-15)
  - batch_02_daily_delta (2026-10-16 to 2026-10-31)

Intentionally embeds real-world Data Engineering challenges:
  1. Dirty phone formats (+84, 84, dots, dashes, whitespace)
  2. Exact & late-updated duplicate rows (~2%)
  3. Corrupt records destined for dq_quarantine (negative principal, bad dates,
     LTV > 100%, orphan loan IDs, missing customer IDs)
  4. SCD Type 2 attribute changes across batches (branch manager reassignments,
     customer credit tier & income changes)
  5. Embedded fraud/risk anomalies (cross-branch rapid repeat loans within 48h,
     loans clustered just below the 50M VND manager approval threshold)
  6. External JSON market benchmark feed (collateral depreciation + SBV rates)
"""

from __future__ import annotations

import csv
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER

VN_SURNAMES = [
    "Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ",
    "Đặng", "Bùi", "Đỗ", "Hồ", "Ngô", "Dương", "Lý", "Đinh", "Trịnh",
]
VN_MIDDLE_NAMES = [
    "Văn", "Thị", "Minh", "Hoàng", "Quốc", "Thanh", "Ngọc", "Đức", "Gia",
    "Anh", "Hồng", "Thu", "Hữu", "Tuấn", "Phương", "Khánh",
]
VN_GIVEN_NAMES = [
    "An", "Bình", "Cường", "Dũng", "Giang", "Hà", "Hải", "Hạnh", "Hiếu",
    "Hùng", "Hương", "Khang", "Lan", "Linh", "Long", "Mai", "Nam", "Nga",
    "Ngọc", "Nhung", "Phong", "Phúc", "Quân", "Quỳnh", "Sơn", "Tâm",
    "Thảo", "Thịnh", "Trang", "Trung", "Tú", "Tuấn", "Vân", "Việt", "Yến",
]

OCCUPATIONS = [
    "Tài xế công nghệ", "Tiểu thương", "Công nhân KCN", "Nhân viên văn phòng",
    "Kinh doanh tự do", "Kỹ thuật viên", "Chủ cửa hàng tạp hóa", "Nhân viên bán hàng",
    "Thợ cơ khí", "Nhân viên giao hàng",
]

ACQ_CHANNELS = ["WALK_IN_STORE", "MOBILE_APP", "WEBSITE", "ZALO_OA", "TELESALES", "PARTNER_REFERRAL"]
PAYMENT_CHANNELS = ["BANK_TRANSFER_NAPAS", "STORE_CASH", "MOMO_EWALLET", "ZALOPAY", "VNPOST_PARTNER"]

# Realistic Vietnamese branch footprint across 5 macro regions
BRANCH_TEMPLATES = [
    ("HN01", "PGD Cầu Giấy - Nguyễn Thị Duệ", "Hà Nội", "Hà Nội"),
    ("HN02", "PGD Đống Đa - Thái Hà", "Hà Nội", "Hà Nội"),
    ("HN03", "PGD Hà Đông - Quang Trung", "Hà Nội", "Hà Nội"),
    ("HN04", "PGD Thanh Xuân - Nguyễn Trãi", "Hà Nội", "Hà Nội"),
    ("HN05", "PGD Long Biên - Nguyễn Văn Cừ", "Hà Nội", "Hà Nội"),
    ("HN06", "PGD Hai Bà Trưng - Minh Khai", "Hà Nội", "Hà Nội"),
    ("HN07", "PGD Hoàng Mai - Giải Phóng", "Hà Nội", "Hà Nội"),
    ("HN08", "PGD Nam Từ Liêm - Mỹ Đình", "Hà Nội", "Hà Nội"),
    ("HCM01", "PGD Thủ Đức - Sala An Khánh", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM02", "PGD Bình Thạnh - Xô Viết Nghệ Tĩnh", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM03", "PGD Gò Vấp - Quang Trung", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM04", "PGD Tân Bình - Cộng Hòa", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM05", "PGD Quận 7 - Nguyễn Thị Thập", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM06", "PGD Quận 12 - Trường Chinh", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM07", "PGD Bình Tân - Tên Lửa", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("HCM08", "PGD Tân Phú - Lũy Bán Bích", "TP. Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("MB01", "PGD Hải Phòng - Lạch Tray", "Miền Bắc", "Hải Phòng"),
    ("MB02", "PGD Bắc Ninh - Trần Hưng Đạo", "Miền Bắc", "Bắc Ninh"),
    ("MB03", "PGD Quảng Ninh - Hạ Long", "Miền Bắc", "Quảng Ninh"),
    ("MB04", "PGD Thái Nguyên - Hoàng Văn Thụ", "Miền Bắc", "Thái Nguyên"),
    ("MB05", "PGD Hải Dương - Trường Chinh", "Miền Bắc", "Hải Dương"),
    ("MB06", "PGD Vĩnh Phúc - Vĩnh Yên", "Miền Bắc", "Vĩnh Phúc"),
    ("MT01", "PGD Đà Nẵng - Hải Châu", "Miền Trung", "Đà Nẵng"),
    ("MT02", "PGD Đà Nẵng - Thanh Khê", "Miền Trung", "Đà Nẵng"),
    ("MT03", "PGD Nghệ An - TP Vinh", "Miền Trung", "Nghệ An"),
    ("MT04", "PGD Thanh Hóa - Lê Lợi", "Miền Trung", "Thanh Hóa"),
    ("MT05", "PGD Khánh Hòa - Nha Trang", "Miền Trung", "Khánh Hòa"),
    ("MT06", "PGD Đắk Lắk - Buôn Ma Thuột", "Miền Trung", "Đắk Lắk"),
    ("MN01", "PGD Bình Dương - Thủ Dầu Một", "Miền Nam", "Bình Dương"),
    ("MN02", "PGD Bình Dương - Dĩ An", "Miền Nam", "Bình Dương"),
    ("MN03", "PGD Đồng Nai - Biên Hòa", "Miền Nam", "Đồng Nai"),
    ("MN04", "PGD Cần Thơ - Ninh Kiều", "Miền Nam", "Cần Thơ"),
    ("MN05", "PGD Long An - Tân An", "Miền Nam", "Long An"),
    ("MN06", "PGD Tiền Giang - Mỹ Tho", "Miền Nam", "Tiền Giang"),
    ("MN07", "PGD Bà Rịa - Vũng Tàu", "Miền Nam", "Bà Rịa - Vũng Tàu"),
    ("MN08", "PGD An Giang - Long Xuyên", "Miền Nam", "An Giang"),
]

COLLATERAL_SPECS = {
    "MOTO_REG": {
        "weight": 0.56,
        "product_code": "LN_MOTO_CAVET",
        "min_val": 14_000_000,
        "max_val": 65_000_000,
        "ltv_range": (0.45, 0.78),
        "tenors": [6, 9, 12, 18],
        "interest_m": 0.011,
        "mgmt_fee_m": 0.025,
        "samples": ["Honda Vision 2023", "Honda SH Mode 2024", "Honda Wave Alpha 2022", "Yamaha Exciter 155", "Honda Air Blade 160", "Honda Lead 2023"],
    },
    "CAR_REG": {
        "weight": 0.16,
        "product_code": "LN_CAR_CAVET",
        "min_val": 260_000_000,
        "max_val": 850_000_000,
        "ltv_range": (0.40, 0.72),
        "tenors": [12, 18, 24],
        "interest_m": 0.011,
        "mgmt_fee_m": 0.018,
        "samples": ["Toyota Vios 2022", "Hyundai Accent 2023", "Mazda 3 2022", "Mitsubishi Xpander 2023", "VinFast VF5 2024", "Kia Seltos 2023"],
    },
    "MOTO_PHYS": {
        "weight": 0.12,
        "product_code": "LN_MOTO_HOLD",
        "min_val": 12_000_000,
        "max_val": 50_000_000,
        "ltv_range": (0.50, 0.80),
        "tenors": [3, 6, 9, 12],
        "interest_m": 0.011,
        "mgmt_fee_m": 0.028,
        "samples": ["Honda Winner X", "Yamaha Janus", "Honda SH 150i", "Honda Future 125"],
    },
    "GOLD_JEWELRY": {
        "weight": 0.09,
        "product_code": "LN_GOLD_PAWN",
        "min_val": 10_000_000,
        "max_val": 120_000_000,
        "ltv_range": (0.60, 0.85),
        "tenors": [3, 6, 9],
        "interest_m": 0.011,
        "mgmt_fee_m": 0.016,
        "samples": ["Nhẫn vàng 9999 SJC", "Dây chuyền vàng 24K", "Lắc tay vàng 18K", "Vàng miếng PNJ"],
    },
    "ELECTRONICS": {
        "weight": 0.07,
        "product_code": "LN_DEVICE_PAWN",
        "min_val": 8_000_000,
        "max_val": 35_000_000,
        "ltv_range": (0.45, 0.70),
        "tenors": [3, 6],
        "interest_m": 0.011,
        "mgmt_fee_m": 0.030,
        "samples": ["iPhone 15 Pro Max", "MacBook Pro M3", "Samsung Galaxy S24 Ultra", "iPad Pro M2"],
    },
}

COLLECTOR_ROSTER = [
    ("COL001", "Nguyễn Minh Quân", "TEAM_EARLY_CALL"),
    ("COL002", "Trần Thị Lan Anh", "TEAM_EARLY_CALL"),
    ("COL003", "Lê Hoàng Nam", "TEAM_EARLY_CALL"),
    ("COL004", "Phạm Thu Hằng", "TEAM_EARLY_CALL"),
    ("COL005", "Hoàng Đức Thịnh", "TEAM_MID_RECOVERY"),
    ("COL006", "Vũ Ngọc Diệp", "TEAM_MID_RECOVERY"),
    ("COL007", "Đặng Quốc Bảo", "TEAM_MID_RECOVERY"),
    ("COL008", "Bùi Thanh Tùng", "TEAM_MID_RECOVERY"),
    ("COL009", "Đỗ Văn Hùng", "TEAM_FIELD_NORTH"),
    ("COL010", "Ngô Minh Hải", "TEAM_FIELD_NORTH"),
    ("COL011", "Huỳnh Tấn Phát", "TEAM_FIELD_SOUTH"),
    ("COL012", "Võ Thị Kim Ngân", "TEAM_FIELD_SOUTH"),
    ("COL013", "Phan Gia Huy", "TEAM_LEGAL_NPL"),
    ("COL014", "Lý Hồng Nhung", "TEAM_LEGAL_NPL"),
]


def _rand_vn_name(rng: random.Random) -> str:
    return f"{rng.choice(VN_SURNAMES)} {rng.choice(VN_MIDDLE_NAMES)} {rng.choice(VN_GIVEN_NAMES)}"


def _format_dirty_phone(rng: random.Random, core_digits: str) -> str:
    """Emit realistic messy Vietnamese mobile phone formats."""
    style = rng.random()
    if style < 0.45:
        return f"0{core_digits}"
    if style < 0.65:
        return f"+84 {core_digits[:3]}-{core_digits[3:6]}-{core_digits[6:]}"
    if style < 0.80:
        return f"84{core_digits}"
    if style < 0.92:
        return f"0{core_digits[:3]}.{core_digits[3:6]}.{core_digits[6:]}"
    return f"  0{core_digits[:3]} {core_digits[3:6]} {core_digits[6:]}  "


def _add_months(d: date, months: int) -> date:
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    # Cap day to month length
    days_in_month = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
                     31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return date(y, m, min(d.day, days_in_month))


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generate_dataset(cfg: dict[str, Any]) -> dict[str, Any]:
    """Generate full historical + delta CSV and JSON raw source files."""
    rng = random.Random(cfg["seed"])
    gen_cfg = cfg["generation"]
    raw_dir: Path = cfg["resolved_paths"]["raw_dir"]
    raw_dir.mkdir(parents=True, exist_ok=True)

    start_dt = date.fromisoformat(gen_cfg["start_date"])
    end_dt = date.fromisoformat(gen_cfg["end_date"])
    delta_cutoff = date.fromisoformat(gen_cfg["delta_cutoff_date"])
    total_days = (end_dt - start_dt).days

    # -------------------------------------------------------------------------
    # 1. Branches (36 branches + 6 SCD2 manager updates in delta batch)
    # -------------------------------------------------------------------------
    branches_hist: list[dict[str, Any]] = []
    branches_delta: list[dict[str, Any]] = []
    branch_codes: list[str] = []
    branch_risk_factor: dict[str, float] = {}

    for idx, (code, name, region, province) in enumerate(BRANCH_TEMPLATES[: gen_cfg["num_branches"]]):
        branch_codes.append(code)
        # Regional/branch slight risk variance for realistic leaderboard dispersion
        branch_risk_factor[code] = rng.uniform(0.70, 1.45)
        opened = date(2019 + (idx % 6), 1 + (idx % 12), 1 + (idx % 25))
        row = {
            "branch_code": code,
            "branch_name": name,
            "region": region,
            "province": province,
            "manager_name": _rand_vn_name(rng),
            "opened_date": opened.isoformat(),
            "status": "ACTIVE",
            "updated_at": f"{start_dt.isoformat()}T08:00:00Z",
        }
        branches_hist.append(row)

        # Simulate 6 branch manager transfers in delta batch (SCD Type 2 test)
        if idx in (0, 5, 8, 16, 22, 28):
            delta_row = dict(row)
            delta_row["manager_name"] = _rand_vn_name(rng)
            delta_row["updated_at"] = f"{delta_cutoff.isoformat()}T09:30:00Z"
            branches_delta.append(delta_row)

    # -------------------------------------------------------------------------
    # 2. Customers (3,000 customers + ~240 SCD2 updates in delta batch)
    # -------------------------------------------------------------------------
    num_customers = gen_cfg["num_customers"]
    customers_hist: list[dict[str, Any]] = []
    customers_delta: list[dict[str, Any]] = []
    customer_meta: dict[str, dict[str, Any]] = {}

    tiers = ["A_PRIME", "B_NEAR_PRIME", "C_STANDARD", "D_SUBPRIME"]
    tier_weights = [0.22, 0.34, 0.30, 0.14]
    tier_default_mult = {"A_PRIME": 0.45, "B_NEAR_PRIME": 0.85, "C_STANDARD": 1.30, "D_SUBPRIME": 2.10}
    provinces = sorted({b["province"] for b in branches_hist})

    for i in range(1, num_customers + 1):
        cid = f"CUST{i:06d}"
        tier = rng.choices(tiers, weights=tier_weights, k=1)[0]
        income_base = {
            "A_PRIME": rng.randint(18, 45),
            "B_NEAR_PRIME": rng.randint(12, 26),
            "C_STANDARD": rng.randint(8, 18),
            "D_SUBPRIME": rng.randint(6, 13),
        }[tier] * 1_000_000
        dob_year = rng.randint(1972, 2003)
        dob = date(dob_year, rng.randint(1, 12), rng.randint(1, 28))
        phone_core = f"{rng.choice(['90', '91', '93', '94', '96', '97', '98', '86', '38', '70'])}{rng.randint(1000000, 9999999)}"
        nat_id = f"0{rng.randint(10, 96)}{rng.randint(0, 3)}{dob_year % 100:02d}{rng.randint(100000, 999999)}"
        created_offset = rng.randint(0, max(1, total_days - 20))
        created_dt = start_dt + timedelta(days=created_offset)

        cust = {
            "customer_id": cid,
            "full_name": _rand_vn_name(rng),
            "national_id": nat_id,
            "phone_raw": _format_dirty_phone(rng, phone_core),
            "dob": dob.isoformat(),
            "gender": rng.choice(["M", "F"]),
            "province": rng.choice(provinces),
            "occupation": rng.choice(OCCUPATIONS),
            "monthly_income_vnd": income_base,
            "credit_tier": tier,
            "acquisition_channel": rng.choices(ACQ_CHANNELS, weights=[0.36, 0.24, 0.14, 0.12, 0.08, 0.06], k=1)[0],
            "updated_at": f"{created_dt.isoformat()}T10:15:00Z",
        }
        customers_hist.append(cust)
        customer_meta[cid] = {
            "tier": tier,
            "risk_mult": tier_default_mult[tier],
            "province": cust["province"],
            "income": income_base,
        }

        # ~8% of customers experience an SCD2 change in batch_02 (credit tier or income)
        if rng.random() < 0.08:
            updated = dict(cust)
            tier_idx = tiers.index(tier)
            new_tier_idx = max(0, min(len(tiers) - 1, tier_idx + rng.choice([-1, 1])))
            updated["credit_tier"] = tiers[new_tier_idx]
            updated["monthly_income_vnd"] = int(income_base * rng.uniform(0.85, 1.25) // 500_000 * 500_000)
            change_day = delta_cutoff + timedelta(days=rng.randint(0, (end_dt - delta_cutoff).days))
            updated["updated_at"] = f"{change_day.isoformat()}T14:20:00Z"
            customers_delta.append(updated)

    # -------------------------------------------------------------------------
    # 3. Loan Contracts, Repayments & Debt Collection Activities
    # -------------------------------------------------------------------------
    num_loans = gen_cfg["num_loans"]
    coll_keys = list(COLLATERAL_SPECS.keys())
    coll_weights = [COLLATERAL_SPECS[k]["weight"] for k in coll_keys]

    loans_hist: list[dict[str, Any]] = []
    loans_delta: list[dict[str, Any]] = []
    repayments_hist: list[dict[str, Any]] = []
    repayments_delta: list[dict[str, Any]] = []
    collections_hist: list[dict[str, Any]] = []
    collections_delta: list[dict[str, Any]] = []

    pay_seq = 1
    coll_seq = 1

    # Reserve 15 customers for deliberate "cross-branch rapid repeat borrowing" anomaly
    stacking_customers = [f"CUST{i:06d}" for i in range(10, 25)]
    stacking_schedule: list[tuple[str, date, str]] = []
    for idx, scid in enumerate(stacking_customers):
        base_d = start_dt + timedelta(days=40 + idx * 18)
        b1 = branch_codes[idx % len(branch_codes)]
        b2 = branch_codes[(idx + 7) % len(branch_codes)]
        stacking_schedule.append((scid, base_d, b1))
        stacking_schedule.append((scid, base_d + timedelta(days=1), b2))

    # Map province -> branches for realistic customer-branch locality
    prov_to_branches: dict[str, list[str]] = {}
    for b in branches_hist:
        prov_to_branches.setdefault(b["province"], []).append(b["branch_code"])

    for loan_idx in range(1, num_loans + 1):
        loan_id = f"LN26{loan_idx:06d}"

        if loan_idx <= len(stacking_schedule):
            cid, disb_date, bcode = stacking_schedule[loan_idx - 1]
        else:
            cid = f"CUST{rng.randint(1, num_customers):06d}"
            # Slight upward growth trend over the 12 months
            u = rng.random() ** 0.88
            disb_date = start_dt + timedelta(days=int(u * total_days))
            cust_prov = customer_meta[cid]["province"]
            if cust_prov in prov_to_branches and rng.random() < 0.78:
                bcode = rng.choice(prov_to_branches[cust_prov])
            else:
                bcode = rng.choice(branch_codes)

        ctype = rng.choices(coll_keys, weights=coll_weights, k=1)[0]
        spec = COLLATERAL_SPECS[ctype]
        appraised = rng.randint(spec["min_val"] // 1_000_000, spec["max_val"] // 1_000_000) * 1_000_000
        ltv = round(rng.uniform(*spec["ltv_range"]), 4)
        principal = int(round((appraised * ltv) / 500_000.0) * 500_000)
        principal = max(2_000_000, min(principal, int(appraised * 0.89)))

        # Embed 14 deliberate "threshold splitting" loans just below 50M VND approval cap
        if 100 <= loan_idx <= 113:
            ctype = "CAR_REG"
            spec = COLLATERAL_SPECS[ctype]
            appraised = rng.randint(90, 140) * 1_000_000
            principal = rng.choice([48_500_000, 49_000_000, 49_500_000, 49_800_000, 49_900_000])
            ltv = round(principal / appraised, 4)
        # Embed 18 high-LTV outliers (still <= 0.90 policy max, but statistical outlier)
        elif 200 <= loan_idx <= 217:
            ltv = round(rng.uniform(0.86, 0.895), 4)
            principal = int(round((appraised * ltv) / 500_000.0) * 500_000)

        ltv = round(principal / appraised, 4)
        tenor = rng.choice(spec["tenors"])
        maturity = _add_months(disb_date, tenor)

        has_ins = 1 if rng.random() < 0.52 else 0
        ins_premium = int(round(principal * rng.uniform(0.032, 0.048) / 10_000) * 10_000) if has_ins else 0

        # Simulate borrower repayment trajectory based on customer tier + branch risk + LTV
        risk_score = (
            0.09
            * customer_meta[cid]["risk_mult"]
            * branch_risk_factor[bcode]
            * (1.0 + max(0.0, ltv - 0.65) * 1.8)
        )
        # Classify behavioral archetype for this loan
        roll = rng.random()
        if roll < min(0.16, risk_score * 0.72):
            archetype = "HARD_DEFAULT"   # Goes delinquent & stops paying -> NPL
        elif roll < min(0.32, risk_score * 1.45):
            archetype = "CHRONIC_LATE"   # Escalating lateness (early warning signal!)
        elif roll < min(0.46, risk_score * 2.1):
            archetype = "OCCASIONAL_LATE"
        else:
            archetype = "GOOD_PAYER"

        monthly_principal = principal // tenor
        monthly_interest = int(round(principal * spec["interest_m"]))
        monthly_fee = int(round(principal * spec["mgmt_fee_m"]))

        default_start_inst = rng.randint(1, min(tenor, 5)) if archetype == "HARD_DEFAULT" else 999
        unpaid_count = 0
        max_open_dpd = 0
        paid_all_installments = True
        remaining_principal = principal

        for inst in range(1, tenor + 1):
            due_dt = _add_months(disb_date, inst)
            if due_dt > end_dt:
                paid_all_installments = False
                break

            inst_principal = remaining_principal if inst == tenor else min(remaining_principal, monthly_principal)
            sched_amt = inst_principal + monthly_interest + monthly_fee

            pay_dt: date | None = None
            days_late = 0
            p_paid = 0
            i_paid = 0
            f_paid = 0
            pen_paid = 0
            p_status = "UNPAID"

            if archetype == "GOOD_PAYER":
                days_late = rng.choice([-3, -2, -1, 0, 0, 0, 1, 2])
                pay_dt = min(end_dt, due_dt + timedelta(days=days_late))
                p_paid, i_paid, f_paid = inst_principal, monthly_interest, monthly_fee
                p_status = "PAID"
            elif archetype == "OCCASIONAL_LATE":
                if rng.random() < 0.45:
                    days_late = rng.randint(3, 18)
                else:
                    days_late = rng.choice([-1, 0, 0, 1])
                cand_dt = due_dt + timedelta(days=days_late)
                if cand_dt <= end_dt:
                    pay_dt = cand_dt
                    p_paid, i_paid, f_paid = inst_principal, monthly_interest, monthly_fee
                    pen_paid = int(round(sched_amt * 0.0015 * max(0, days_late - 3)))
                    p_status = "PAID"
                else:
                    p_status = "UNPAID"
                    days_late = (end_dt - due_dt).days
            elif archetype == "CHRONIC_LATE":
                # Escalating lateness: inst 1 -> ~5d, inst 2 -> ~12d, inst 3 -> ~24d, etc.
                days_late = min(65, inst * rng.randint(5, 9) + rng.randint(0, 5))
                cand_dt = due_dt + timedelta(days=days_late)
                if cand_dt <= end_dt and rng.random() < 0.78:
                    pay_dt = cand_dt
                    if rng.random() < 0.25:
                        p_status = "PARTIAL"
                        p_paid = int(inst_principal * 0.5)
                        i_paid = monthly_interest
                        f_paid = int(monthly_fee * 0.7)
                    else:
                        p_status = "PAID"
                        p_paid, i_paid, f_paid = inst_principal, monthly_interest, monthly_fee
                    pen_paid = int(round(sched_amt * 0.002 * max(0, days_late - 2)))
                else:
                    p_status = "UNPAID"
                    days_late = (end_dt - due_dt).days
            else:  # HARD_DEFAULT
                if inst < default_start_inst:
                    days_late = rng.randint(0, 10)
                    cand_dt = due_dt + timedelta(days=days_late)
                    if cand_dt <= end_dt:
                        pay_dt = cand_dt
                        p_paid, i_paid, f_paid = inst_principal, monthly_interest, monthly_fee
                        pen_paid = int(round(sched_amt * 0.0015 * max(0, days_late - 2)))
                        p_status = "PAID"
                    else:
                        p_status = "UNPAID"
                        days_late = (end_dt - due_dt).days
                else:
                    p_status = "UNPAID"
                    days_late = (end_dt - due_dt).days

            remaining_principal = max(0, remaining_principal - p_paid)
            if p_status == "UNPAID":
                unpaid_count += 1
                paid_all_installments = False
                max_open_dpd = max(max_open_dpd, max(0, days_late))

            pay_id = f"PAY{pay_seq:07d}"
            pay_seq += 1
            event_dt = pay_dt if pay_dt is not None else due_dt
            pay_row = {
                "payment_id": pay_id,
                "loan_id": loan_id,
                "installment_no": inst,
                "due_date": due_dt.isoformat(),
                "payment_date": pay_dt.isoformat() if pay_dt else "",
                "scheduled_amount_vnd": sched_amt,
                "principal_paid_vnd": p_paid,
                "interest_paid_vnd": i_paid,
                "fee_paid_vnd": f_paid,
                "penalty_paid_vnd": pen_paid,
                "payment_channel": rng.choice(PAYMENT_CHANNELS) if pay_dt else "NONE",
                "payment_status": p_status,
                "updated_at": f"{event_dt.isoformat()}T16:45:00Z",
            }
            if event_dt >= delta_cutoff:
                repayments_delta.append(pay_row)
            else:
                repayments_hist.append(pay_row)

            # Generate debt collection touchpoints whenever an installment goes >= 4 days late
            if days_late >= 4:
                num_contacts = 1 if days_late < 20 else (2 if days_late < 55 else 3)
                for c_idx in range(num_contacts):
                    # Place contact shortly before payment (to allow realistic 7-day cure attribution)
                    if pay_dt is not None and c_idx == num_contacts - 1:
                        contact_dt = max(due_dt + timedelta(days=2), pay_dt - timedelta(days=rng.randint(1, 5)))
                    else:
                        contact_dt = min(end_dt, due_dt + timedelta(days=3 + c_idx * rng.randint(6, 14)))

                    dpd_at_contact = max(1, (contact_dt - due_dt).days)
                    if dpd_at_contact <= 20:
                        team_pool = [c for c in COLLECTOR_ROSTER if c[2] == "TEAM_EARLY_CALL"]
                        channel = rng.choices(["CALL", "SMS", "ZALO_OA"], weights=[0.55, 0.25, 0.20], k=1)[0]
                    elif dpd_at_contact <= 60:
                        team_pool = [c for c in COLLECTOR_ROSTER if c[2] in ("TEAM_MID_RECOVERY", "TEAM_FIELD_NORTH", "TEAM_FIELD_SOUTH")]
                        channel = rng.choices(["CALL", "ZALO_OA", "FIELD_VISIT"], weights=[0.45, 0.20, 0.35], k=1)[0]
                    else:
                        team_pool = [c for c in COLLECTOR_ROSTER if c[2] in ("TEAM_FIELD_NORTH", "TEAM_FIELD_SOUTH", "TEAM_LEGAL_NPL")]
                        channel = rng.choices(["FIELD_VISIT", "CALL"], weights=[0.68, 0.32], k=1)[0]

                    col_id, col_name, col_team = rng.choice(team_pool)
                    if pay_dt is not None and 0 <= (pay_dt - contact_dt).days <= 7:
                        outcome = rng.choices(["PROMISE_TO_PAY", "PAID_ON_SPOT"], weights=[0.72, 0.28], k=1)[0]
                        promise_amt = sched_amt
                        promise_dt = (contact_dt + timedelta(days=rng.randint(1, 5))).isoformat()
                    else:
                        outcome = rng.choices(
                            ["PROMISE_TO_PAY", "NO_ANSWER", "REFUSED", "WRONG_NUMBER", "RESTRUCTURE_REQ"],
                            weights=[0.28, 0.38, 0.18, 0.08, 0.08],
                            k=1,
                        )[0]
                        promise_amt = sched_amt if outcome == "PROMISE_TO_PAY" else 0
                        promise_dt = (contact_dt + timedelta(days=4)).isoformat() if outcome == "PROMISE_TO_PAY" else ""

                    coll_row = {
                        "activity_id": f"ACT{coll_seq:07d}",
                        "loan_id": loan_id,
                        "collector_id": col_id,
                        "collector_name": col_name,
                        "collector_team": col_team,
                        "activity_date": contact_dt.isoformat(),
                        "channel": channel,
                        "dpd_at_contact": dpd_at_contact,
                        "outcome": outcome,
                        "promise_amount_vnd": promise_amt,
                        "promise_date": promise_dt,
                        "updated_at": f"{contact_dt.isoformat()}T18:00:00Z",
                    }
                    coll_seq += 1
                    if contact_dt >= delta_cutoff:
                        collections_delta.append(coll_row)
                    else:
                        collections_hist.append(coll_row)

        # Derive current loan status as of end_dt
        if remaining_principal == 0 and paid_all_installments:
            loan_status = "CLOSED"
        elif max_open_dpd >= 180:
            loan_status = "WRITTEN_OFF"
        elif max_open_dpd > 90:
            loan_status = "NPL"
        elif max_open_dpd >= 1:
            loan_status = "DELINQUENT"
        else:
            loan_status = "ACTIVE"

        loan_row = {
            "loan_id": loan_id,
            "customer_id": cid,
            "branch_code": bcode,
            "product_code": spec["product_code"],
            "collateral_type": ctype,
            "collateral_desc": rng.choice(spec["samples"]),
            "appraised_value_vnd": appraised,
            "principal_vnd": principal,
            "interest_rate_monthly": spec["interest_m"],
            "mgmt_fee_rate_monthly": spec["mgmt_fee_m"],
            "tenor_months": tenor,
            "disbursement_date": disb_date.isoformat(),
            "maturity_date": maturity.isoformat(),
            "loan_status": loan_status,
            "has_insurance": has_ins,
            "insurance_premium_vnd": ins_premium,
            "updated_at": f"{disb_date.isoformat()}T11:00:00Z",
        }
        if disb_date >= delta_cutoff:
            loans_delta.append(loan_row)
        else:
            loans_hist.append(loan_row)

    # -------------------------------------------------------------------------
    # 4. Inject realistic Data Engineering anomalies (Duplicates & Corrupt Rows)
    # -------------------------------------------------------------------------
    dup_loans = rng.sample(loans_hist, k=int(len(loans_hist) * gen_cfg["duplicate_rate"]))
    for dl in dup_loans:
        dup_copy = dict(dl)
        # Half exact duplicates, half stale/earlier duplicates to test ROW_NUMBER() dedup
        if rng.random() < 0.5:
            dup_copy["updated_at"] = dup_copy["updated_at"].replace("T11:00:00Z", "T09:00:00Z")
        loans_hist.append(dup_copy)

    dup_pays = rng.sample(repayments_hist, k=int(len(repayments_hist) * gen_cfg["duplicate_rate"]))
    for dp in dup_pays:
        repayments_hist.append(dict(dp))

    # Corrupt records that MUST be routed to dq_quarantine (never entering Silver/Gold)
    corrupt_loans = [
        {**loans_hist[0], "loan_id": "LN_BAD_NEG_001", "principal_vnd": -15_000_000},
        {**loans_hist[1], "loan_id": "LN_BAD_LTV_002", "appraised_value_vnd": 10_000_000, "principal_vnd": 18_000_000},
        {**loans_hist[2], "loan_id": "LN_BAD_DATE_003", "disbursement_date": "2026-13-45"},
        {**loans_hist[3], "loan_id": "LN_BAD_CUST_004", "customer_id": ""},
        {**loans_hist[4], "loan_id": "LN_BAD_BRCH_005", "branch_code": "INVALID_BR"},
        {**loans_hist[5], "loan_id": "LN_BAD_ZERO_006", "appraised_value_vnd": 0},
    ]
    loans_hist.extend(corrupt_loans)

    corrupt_repayments = [
        {**repayments_hist[0], "payment_id": "PAY_BAD_ORPHAN_01", "loan_id": "LN_DOES_NOT_EXIST"},
        {**repayments_hist[1], "payment_id": "PAY_BAD_NEG_02", "principal_paid_vnd": -500_000},
        {**repayments_hist[2], "payment_id": "PAY_BAD_DATE_03", "due_date": "not-a-date"},
    ]
    repayments_delta.extend(corrupt_repayments)

    corrupt_customers = [
        {**customers_hist[0], "customer_id": "CUST_BAD_01", "monthly_income_vnd": -5_000_000},
        {**customers_hist[1], "customer_id": "CUST_BAD_02", "credit_tier": "UNKNOWN_TIER"},
    ]
    customers_hist.extend(corrupt_customers)

    # -------------------------------------------------------------------------
    # 5. External JSON Market Benchmarks Feed
    # -------------------------------------------------------------------------
    market_benchmarks = []
    cur_m = date(start_dt.year, start_dt.month, 1)
    while cur_m <= end_dt:
        ym = cur_m.strftime("%Y-%m")
        sbv_rate = round(0.045 + 0.001 * math.sin(cur_m.month / 2.0), 4)
        for ctype, dep, max_ltv, liq in [
            ("MOTO_REG", 0.14, 0.80, 92),
            ("CAR_REG", 0.11, 0.75, 86),
            ("MOTO_PHYS", 0.15, 0.82, 90),
            ("GOLD_JEWELRY", 0.01, 0.88, 98),
            ("ELECTRONICS", 0.28, 0.72, 74),
        ]:
            market_benchmarks.append({
                "as_of_month": ym,
                "collateral_type": ctype,
                "annual_depreciation_rate": dep,
                "sbv_ref_rate_annual": sbv_rate,
                "max_policy_ltv": max_ltv,
                "market_liquidity_score": liq,
            })
        cur_m = _add_months(cur_m, 1)

    # -------------------------------------------------------------------------
    # 6. Write CSV & JSON artifacts partitioned by batch folder
    # -------------------------------------------------------------------------
    batch1_dir = raw_dir / "batch_01_historical"
    batch2_dir = raw_dir / "batch_02_daily_delta"

    _write_csv(batch1_dir / "branches.csv", list(branches_hist[0].keys()), branches_hist)
    _write_csv(batch1_dir / "customers.csv", list(customers_hist[0].keys()), customers_hist)
    _write_csv(batch1_dir / "loan_contracts.csv", list(loans_hist[0].keys()), loans_hist)
    _write_csv(batch1_dir / "repayments.csv", list(repayments_hist[0].keys()), repayments_hist)
    _write_csv(batch1_dir / "collections.csv", list(collections_hist[0].keys()), collections_hist)

    _write_csv(batch2_dir / "branches.csv", list(branches_hist[0].keys()), branches_delta)
    _write_csv(batch2_dir / "customers.csv", list(customers_hist[0].keys()), customers_delta)
    _write_csv(batch2_dir / "loan_contracts.csv", list(loans_hist[0].keys()), loans_delta)
    _write_csv(batch2_dir / "repayments.csv", list(repayments_hist[0].keys()), repayments_delta)
    _write_csv(batch2_dir / "collections.csv", list(collections_hist[0].keys()), collections_delta)

    with (batch1_dir / "external_market_benchmarks.json").open("w", encoding="utf-8") as f:
        json.dump({"source": "SBV_AND_VN_ASSET_INDEX_FEED", "records": market_benchmarks}, f, indent=2)

    summary = {
        "batch_01_historical": {
            "branches": len(branches_hist),
            "customers": len(customers_hist),
            "loans": len(loans_hist),
            "repayments": len(repayments_hist),
            "collections": len(collections_hist),
            "market_benchmarks": len(market_benchmarks),
        },
        "batch_02_daily_delta": {
            "branches": len(branches_delta),
            "customers": len(customers_delta),
            "loans": len(loans_delta),
            "repayments": len(repayments_delta),
            "collections": len(collections_delta),
        },
        "injected_corrupt_records": len(corrupt_loans) + len(corrupt_repayments) + len(corrupt_customers),
    }
    LOGGER.info("Synthetic dataset generated successfully: %s", json.dumps(summary))
    return summary
