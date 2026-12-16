"""Tests for Advanced SQL Analytics Queries & Gold Data Mart Views."""

from __future__ import annotations

import unittest

from src.analytics.sql_runner import run_analytics_suite
from src.utils.config import load_config
from src.utils.db import get_connection


class TestSQLAnalyticsAndMarts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = load_config()
        cls.db_path = cls.cfg["resolved_paths"]["db_path"]
        cls.sql_dir = cls.cfg["resolved_paths"]["sql_dir"]
        if not cls.db_path.exists():
            raise unittest.SkipTest("Run `python3 run.py all` before running analytics tests.")
        cls.conn = get_connection(cls.db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_all_five_analytics_sql_scripts_execute_and_return_rows(self) -> None:
        res = run_analytics_suite(self.conn, self.sql_dir)
        queries = res["queries"]
        self.assertEqual(len(queries), 5)
        for name, payload in queries.items():
            self.assertGreater(payload["row_count"], 0, f"Query {name} returned 0 rows")

    def test_fraud_query_catches_all_three_embedded_patterns(self) -> None:
        res = run_analytics_suite(self.conn, self.sql_dir)
        fraud_rows = res["queries"]["05_fraud_anomaly_detection"]["rows"]
        alert_types = {r["alert_type"] for r in fraud_rows}
        self.assertIn("CROSS_BRANCH_STACKING", alert_types)
        self.assertIn("APPROVAL_THRESHOLD_SPLITTING", alert_types)
        self.assertIn("HIGH_LTV_OUTLIER", alert_types)

    def test_gold_data_mart_views_populated(self) -> None:
        for view_name in (
            "mart_branch_performance",
            "mart_vintage_cohort_analysis",
            "mart_collection_efficiency",
            "mart_ml_default_features",
        ):
            cnt = self.conn.execute(f"SELECT COUNT(*) FROM {view_name}").fetchone()[0]
            self.assertGreater(cnt, 0, f"View {view_name} should not be empty")

        # Pareto cum_aum_pareto_pct must be monotonically non-decreasing
        res = run_analytics_suite(self.conn, self.sql_dir)
        pareto = [r["cum_aum_pareto_pct"] for r in res["queries"]["02_branch_pareto_ranking"]["rows"]]
        self.assertEqual(pareto, sorted(pareto))


if __name__ == "__main__":
    unittest.main()
