"""Tests for SQL Performance Tuning Lab: Equivalence & Plan Verification."""

from __future__ import annotations

import unittest

from src.benchmark.sql_tuning_lab import run_sql_tuning_benchmarks
from src.utils.config import load_config
from src.utils.db import get_connection


class TestSQLTuningBenchmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = load_config()
        cls.db_path = cls.cfg["resolved_paths"]["db_path"]
        if not cls.db_path.exists():
            raise unittest.SkipTest("Run `python3 run.py all` before running benchmark tests.")
        cls.conn = get_connection(cls.db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_all_six_tuning_cases_produce_identical_outputs(self) -> None:
        report = run_sql_tuning_benchmarks(self.conn, runs=3)
        self.assertEqual(len(report["cases"]), 6)
        self.assertTrue(report["all_results_identical"])
        for case in report["cases"]:
            self.assertTrue(case["results_identical"], f"{case['case_id']} output mismatch!")
            self.assertGreater(case["rows_returned"], 0, f"{case['case_id']} returned empty set")
            self.assertGreater(len(case["fast_plan"]), 0)


if __name__ == "__main__":
    unittest.main()
