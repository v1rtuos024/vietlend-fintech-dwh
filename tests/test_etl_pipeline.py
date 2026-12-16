"""Integration & Idempotency Tests for the Medallion ETL Pipeline."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.etl.bronze_loader import load_batch_to_bronze
from src.etl.data_quality import run_data_quality_checks
from src.etl.gold_warehouse import build_gold_warehouse
from src.etl.silver_transformer import (
    mask_national_id,
    normalize_vn_phone,
    transform_batch_to_silver,
)
from src.generator.fintech_data_generator import generate_dataset
from src.utils.config import load_config
from src.utils.db import get_connection, init_schemas


class TestMedallionETLPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        tmp_path = Path(cls.tmpdir.name)
        cls.cfg = load_config()
        cls.cfg["resolved_paths"]["raw_dir"] = tmp_path / "raw"
        cls.cfg["resolved_paths"]["db_path"] = tmp_path / "test_dwh.db"
        cls.cfg["resolved_paths"]["reports_dir"] = tmp_path / "reports"

        cls.gen_summary = generate_dataset(cls.cfg)
        cls.conn = get_connection(cls.cfg["resolved_paths"]["db_path"])
        init_schemas(cls.conn, cls.cfg["resolved_paths"]["sql_dir"])

        raw_dir = cls.cfg["resolved_paths"]["raw_dir"]
        for batch_id in ("batch_01_historical", "batch_02_daily_delta"):
            load_batch_to_bronze(cls.conn, raw_dir / batch_id, batch_id)
            transform_batch_to_silver(cls.conn, batch_id, cls.cfg)

        build_gold_warehouse(cls.conn, "batch_02_daily_delta", cls.cfg)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmpdir.cleanup()

    def test_phone_normalization_and_pii_masking(self) -> None:
        self.assertEqual(normalize_vn_phone("0912.345.678"), "+84912345678")
        self.assertEqual(normalize_vn_phone("+84 912-345-678"), "+84912345678")
        self.assertEqual(normalize_vn_phone("84912345678"), "+84912345678")
        masked, hashed = mask_national_id("079095001234")
        self.assertEqual(masked, "079*****1234")
        self.assertEqual(len(hashed), 64)

    def test_corrupt_records_isolated_in_quarantine(self) -> None:
        q_cnt = self.conn.execute("SELECT COUNT(*) FROM dq_quarantine").fetchone()[0]
        self.assertEqual(q_cnt, self.gen_summary["injected_corrupt_records"])
        # Ensure none of the bad loan IDs leaked into Silver or Gold
        leaked = self.conn.execute(
            "SELECT COUNT(*) FROM fact_loan_disbursements WHERE loan_id LIKE 'LN_BAD_%'"
        ).fetchone()[0]
        self.assertEqual(leaked, 0)

    def test_scd_type_2_history_preserved(self) -> None:
        branch_hist = self.conn.execute("SELECT COUNT(*) FROM dim_branch WHERE is_current = 0").fetchone()[0]
        cust_hist = self.conn.execute("SELECT COUNT(*) FROM dim_customer WHERE is_current = 0").fetchone()[0]
        self.assertEqual(branch_hist, 6)
        self.assertGreater(cust_hist, 150)

        # Every natural key must have exactly 1 active row
        bad_cust = self.conn.execute(
            "SELECT COUNT(*) FROM (SELECT customer_id FROM dim_customer WHERE is_current = 1 GROUP BY customer_id HAVING COUNT(*) != 1)"
        ).fetchone()[0]
        self.assertEqual(bad_cust, 0)

    def test_data_quality_audit_passes_all_checks(self) -> None:
        report = run_data_quality_checks(self.conn, self.cfg)
        self.assertEqual(report["overall_status"], "PASS")
        self.assertEqual(report["passed_checks"], report["total_checks"])
        self.assertGreaterEqual(report["total_checks"], 12)

    def test_pipeline_is_strictly_idempotent_on_rerun(self) -> None:
        """Re-running both batches must produce zero duplicate rows and identical financial totals."""
        before = {
            "loans": self.conn.execute("SELECT COUNT(*), SUM(principal_vnd) FROM fact_loan_disbursements").fetchone(),
            "repay": self.conn.execute("SELECT COUNT(*), SUM(total_paid_vnd) FROM fact_repayments").fetchone(),
            "cust_scd2": self.conn.execute("SELECT COUNT(*) FROM dim_customer").fetchone()[0],
            "branch_scd2": self.conn.execute("SELECT COUNT(*) FROM dim_branch").fetchone()[0],
            "quarantine": self.conn.execute("SELECT COUNT(*) FROM dq_quarantine").fetchone()[0],
        }

        raw_dir = self.cfg["resolved_paths"]["raw_dir"]
        for batch_id in ("batch_01_historical", "batch_02_daily_delta"):
            load_batch_to_bronze(self.conn, raw_dir / batch_id, batch_id)
            transform_batch_to_silver(self.conn, batch_id, self.cfg)
        build_gold_warehouse(self.conn, "batch_02_daily_delta", self.cfg)

        after = {
            "loans": self.conn.execute("SELECT COUNT(*), SUM(principal_vnd) FROM fact_loan_disbursements").fetchone(),
            "repay": self.conn.execute("SELECT COUNT(*), SUM(total_paid_vnd) FROM fact_repayments").fetchone(),
            "cust_scd2": self.conn.execute("SELECT COUNT(*) FROM dim_customer").fetchone()[0],
            "branch_scd2": self.conn.execute("SELECT COUNT(*) FROM dim_branch").fetchone()[0],
            "quarantine": self.conn.execute("SELECT COUNT(*) FROM dq_quarantine").fetchone()[0],
        }

        self.assertEqual(tuple(before["loans"]), tuple(after["loans"]))
        self.assertEqual(tuple(before["repay"]), tuple(after["repay"]))
        self.assertEqual(before["cust_scd2"], after["cust_scd2"])
        self.assertEqual(before["branch_scd2"], after["branch_scd2"])
        self.assertEqual(before["quarantine"], after["quarantine"])


if __name__ == "__main__":
    unittest.main()
