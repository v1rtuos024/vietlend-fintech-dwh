"""Unit & Static Validation Tests for AWS Deployment Stack (S3, RDS, Terraform, CI/CD, Docker)."""

from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.cloud.aws_sync import (
    build_s3_upload_manifest,
    publish_artifacts_to_s3,
    resolve_rds_connection_params,
)
from src.cloud.postgres_loader import sync_gold_to_postgres
from src.utils.config import load_config
from src.utils.db import get_connection


class TestAWSDeploymentAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = load_config()
        cls.root: Path = cls.cfg["resolved_paths"]["project_root"]
        cls.db_path: Path = cls.cfg["resolved_paths"]["db_path"]

    def test_s3_upload_manifest_and_mock_publish(self) -> None:
        manifest = build_s3_upload_manifest(
            self.cfg,
            data_lake_bucket="vietlend-lake-test",
            dashboard_bucket="vietlend-dash-test",
            run_date="2026-10-31",
        )
        self.assertGreaterEqual(len(manifest), 12)
        keys = {m.s3_key for m in manifest}
        self.assertIn("index.html", keys)
        self.assertTrue(any(k.startswith("bronze/load_date=2026-10-31/batch_01_historical/") for k in keys))
        self.assertTrue(any(k.startswith("gold/ml_features/snapshot_date=2026-10-31/") for k in keys))
        self.assertTrue(any(k.startswith("governance/dq_reports/run_date=2026-10-31/") for k in keys))

        mock_s3 = MagicMock()
        mock_cf = MagicMock()
        mock_cf.create_invalidation.return_value = {"Invalidation": {"Id": "INV12345"}}

        res = publish_artifacts_to_s3(
            self.cfg,
            data_lake_bucket="vietlend-lake-test",
            dashboard_bucket="vietlend-dash-test",
            cloudfront_distribution_id="EDIST123",
            run_date="2026-10-31",
            dry_run=False,
            s3_client=mock_s3,
            cf_client=mock_cf,
        )
        self.assertEqual(res["mode"], "LIVE_UPLOAD")
        self.assertEqual(res["files_count"], len(manifest))
        self.assertEqual(res["cloudfront_invalidation_id"], "INV12345")
        self.assertEqual(mock_s3.upload_file.call_count, len(manifest))
        # Verify SSE-S3 encryption enforced on every upload
        for call in mock_s3.upload_file.call_args_list:
            extra = call.kwargs["ExtraArgs"]
            self.assertEqual(extra["ServerSideEncryption"], "AES256")
        mock_cf.create_invalidation.assert_called_once()

    def test_rds_secrets_manager_resolution(self) -> None:
        fake_secret = {
            "username": "vietlend_admin",
            "password": "super-secret-generated",
            "host": "vietlend-pg16.abcdef.ap-southeast-1.rds.amazonaws.com",
            "port": 5432,
            "dbname": "vietlend_dwh",
        }
        mock_sm = MagicMock()
        mock_sm.get_secret_value.return_value = {"SecretString": json.dumps(fake_secret)}
        with patch.dict(os.environ, {"AWS_RDS_SECRET_ARN": "arn:aws:secretsmanager:ap-southeast-1:123456789012:secret:rds"}):
            params = resolve_rds_connection_params(secrets_client=mock_sm)
        self.assertEqual(params["host"], fake_secret["host"])
        self.assertEqual(params["user"], "vietlend_admin")
        self.assertEqual(params["sslmode"], "require")

    def test_postgres_rds_sync_dry_run(self) -> None:
        if not self.db_path.exists():
            self.skipTest("Warehouse DB not generated yet.")
        conn = get_connection(self.db_path)
        try:
            summary = sync_gold_to_postgres(conn, self.cfg["resolved_paths"]["sql_dir"], dry_run=True)
            self.assertEqual(summary["ddl_files"], 2)
            self.assertEqual(summary["contracts_prepared"], 5000)
            self.assertGreater(summary["repayments_prepared"], 15000)
        finally:
            conn.close()

    def test_terraform_iac_structure_and_security_hygiene(self) -> None:
        tf_dir = self.root / "infra" / "terraform"
        tf_files = sorted(tf_dir.glob("*.tf"))
        self.assertEqual(len(tf_files), 6)

        combined = ""
        for tf_file in tf_files:
            content = tf_file.read_text(encoding="utf-8")
            combined += "\n" + content
            # Basic HCL brace balance check
            self.assertEqual(content.count("{"), content.count("}"), f"Unbalanced braces in {tf_file.name}")
            # Ensure zero hardcoded AWS access keys
            self.assertIsNone(re.search(r"AKIA[0-9A-Z]{16}", content), f"Hardcoded AWS key in {tf_file.name}")

        for expected_resource in (
            'resource "aws_s3_bucket" "data_lake"',
            'resource "aws_s3_bucket_public_access_block" "data_lake"',
            'resource "aws_cloudfront_distribution" "dashboard"',
            'resource "aws_cloudfront_origin_access_control" "dashboard"',
            'resource "aws_ecr_repository" "etl"',
            'resource "aws_ecs_cluster" "dwh"',
            'resource "aws_ecs_task_definition" "etl_job"',
            'resource "aws_scheduler_schedule" "daily_etl"',
            'resource "aws_db_instance" "postgres"',
            'resource "aws_secretsmanager_secret" "rds_credentials"',
        ):
            self.assertIn(expected_resource, combined)

    def test_dockerfile_and_github_actions_workflow_security(self) -> None:
        dockerfile = (self.root / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER etl", dockerfile)
        self.assertIn('ENTRYPOINT ["python3", "run.py"]', dockerfile)

        workflow = (self.root / ".github" / "workflows" / "deploy-aws.yml").read_text(encoding="utf-8")
        self.assertIn("id-token: write", workflow)
        self.assertIn("aws-actions/configure-aws-credentials@v4", workflow)
        self.assertIn("ap-southeast-1", workflow)


if __name__ == "__main__":
    unittest.main()
