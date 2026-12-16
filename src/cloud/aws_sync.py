"""AWS S3 Data Lake & CloudFront Dashboard Publisher.

Publishes Medallion artifacts to Amazon S3:
  - s3://<data_lake_bucket>/bronze/batch_date=YYYY-MM-DD/...
  - s3://<data_lake_bucket>/gold/exports/ml_feature_store.csv
  - s3://<data_lake_bucket>/reports/dq_report.json, executive_briefing.md, benchmark_results.json
  - s3://<dashboard_bucket>/index.html (served via CloudFront OAC)

Supports dry-run mode and injected mock clients so all upload manifests,
content-types, and S3 key layouts are unit-testable without live AWS credentials.
"""

from __future__ import annotations

import json
import mimetypes
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from src.utils.db import LOGGER


@dataclass(frozen=True)
class S3UploadItem:
    local_path: Path
    bucket: str
    s3_key: str
    content_type: str
    cache_control: str


def build_s3_upload_manifest(
    cfg: dict[str, Any],
    data_lake_bucket: str,
    dashboard_bucket: str | None = None,
    run_date: str | None = None,
) -> list[S3UploadItem]:
    """Build deterministic list of local artifacts mapped to S3 Medallion prefixes."""
    paths = cfg["resolved_paths"]
    raw_dir: Path = paths["raw_dir"]
    reports_dir: Path = paths["reports_dir"]
    docs_dir: Path = paths["project_root"] / "docs"
    partition_dt = run_date or date.today().isoformat()

    items: list[S3UploadItem] = []

    # 1. Bronze raw batch extracts (Hive-style partition prefix for Athena / Glue / Spark)
    for batch_name in ("batch_01_historical", "batch_02_daily_delta"):
        batch_dir = raw_dir / batch_name
        if not batch_dir.exists():
            continue
        for file_path in sorted(batch_dir.iterdir()):
            if file_path.is_file():
                ctype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
                items.append(
                    S3UploadItem(
                        local_path=file_path,
                        bucket=data_lake_bucket,
                        s3_key=f"bronze/load_date={partition_dt}/{batch_name}/{file_path.name}",
                        content_type=ctype,
                        cache_control="no-cache",
                    )
                )

    # 2. Gold ML Feature Store & Governance Reports
    gold_exports = [
        (reports_dir / "ml_feature_store.csv", f"gold/ml_features/snapshot_date={partition_dt}/ml_feature_store.csv", "text/csv"),
        (reports_dir / "dq_report.json", f"governance/dq_reports/run_date={partition_dt}/dq_report.json", "application/json"),
        (reports_dir / "analytics_results.json", f"gold/analytics/run_date={partition_dt}/analytics_results.json", "application/json"),
        (reports_dir / "benchmark_results.json", f"governance/benchmarks/run_date={partition_dt}/benchmark_results.json", "application/json"),
        (reports_dir / "executive_briefing.md", f"reports/run_date={partition_dt}/executive_briefing.md", "text/markdown; charset=utf-8"),
        (docs_dir / "PERFORMANCE_BENCHMARK_REPORT.md", f"reports/run_date={partition_dt}/PERFORMANCE_BENCHMARK_REPORT.md", "text/markdown; charset=utf-8"),
    ]
    for local_p, key, ctype in gold_exports:
        if local_p.exists():
            items.append(
                S3UploadItem(
                    local_path=local_p,
                    bucket=data_lake_bucket,
                    s3_key=key,
                    content_type=ctype,
                    cache_control="max-age=300",
                )
            )

    # 3. Static Executive HTML Dashboard -> CloudFront-backed S3 bucket
    dash_path = reports_dir / "dashboard.html"
    if dash_path.exists():
        target_bucket = dashboard_bucket or data_lake_bucket
        target_key = "index.html" if dashboard_bucket else f"dashboard/index.html"
        items.append(
            S3UploadItem(
                local_path=dash_path,
                bucket=target_bucket,
                s3_key=target_key,
                content_type="text/html; charset=utf-8",
                cache_control="max-age=60",
            )
        )

    return items


def publish_artifacts_to_s3(
    cfg: dict[str, Any],
    data_lake_bucket: str | None = None,
    dashboard_bucket: str | None = None,
    cloudfront_distribution_id: str | None = None,
    run_date: str | None = None,
    dry_run: bool = False,
    s3_client: Any = None,
    cf_client: Any = None,
) -> dict[str, Any]:
    """Upload pipeline outputs to AWS S3 and optionally invalidate CloudFront cache."""
    lake_bucket = data_lake_bucket or os.getenv("AWS_S3_DATA_LAKE_BUCKET", "")
    dash_bucket = dashboard_bucket or os.getenv("AWS_S3_DASHBOARD_BUCKET", "") or None
    cf_dist_id = cloudfront_distribution_id or os.getenv("AWS_CLOUDFRONT_DISTRIBUTION_ID", "") or None

    if not lake_bucket:
        raise ValueError("Missing S3 target bucket. Set --bucket or AWS_S3_DATA_LAKE_BUCKET.")

    manifest = build_s3_upload_manifest(cfg, lake_bucket, dash_bucket, run_date=run_date)

    if not dry_run and s3_client is None:
        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "boto3 is required for live AWS uploads. Install via `pip install -r requirements-aws.txt`."
            ) from exc
        region = os.getenv("AWS_REGION", "ap-southeast-1")
        s3_client = boto3.client("s3", region_name=region)
        if cf_dist_id and cf_client is None:
            cf_client = boto3.client("cloudfront", region_name=region)

    uploaded = []
    total_bytes = 0
    for item in manifest:
        size = item.local_path.stat().st_size
        total_bytes += size
        if not dry_run:
            s3_client.upload_file(
                str(item.local_path),
                item.bucket,
                item.s3_key,
                ExtraArgs={
                    "ContentType": item.content_type,
                    "CacheControl": item.cache_control,
                    "ServerSideEncryption": "AES256",
                },
            )
        uploaded.append({
            "bucket": item.bucket,
            "key": item.s3_key,
            "bytes": size,
            "content_type": item.content_type,
        })

    invalidation_id = None
    if cf_dist_id and not dry_run and cf_client is not None:
        resp = cf_client.create_invalidation(
            DistributionId=cf_dist_id,
            InvalidationBatch={
                "Paths": {"Quantity": 1, "Items": ["/index.html"]},
                "CallerReference": f"vietlend-{run_date or date.today().isoformat()}",
            },
        )
        invalidation_id = resp.get("Invalidation", {}).get("Id")

    result = {
        "mode": "DRY_RUN" if dry_run else "LIVE_UPLOAD",
        "files_count": len(uploaded),
        "total_bytes": total_bytes,
        "cloudfront_invalidation_id": invalidation_id,
        "objects": uploaded,
    }
    LOGGER.info(
        "AWS S3 publish (%s): %d objects (%.2f KB) -> %s",
        result["mode"],
        len(uploaded),
        total_bytes / 1024.0,
        lake_bucket,
    )
    return result


def resolve_rds_connection_params(secrets_client: Any = None) -> dict[str, Any]:
    """Resolve Amazon RDS PostgreSQL credentials from Secrets Manager or PG* env vars."""
    secret_arn = os.getenv("AWS_RDS_SECRET_ARN", "").strip()
    if secret_arn:
        if secrets_client is None:
            import boto3  # type: ignore[import-not-found]
            secrets_client = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "ap-southeast-1"))
        secret_resp = secrets_client.get_secret_value(SecretId=secret_arn)
        secret_data = json.loads(secret_resp["SecretString"])
        return {
            "host": secret_data["host"],
            "port": int(secret_data.get("port", 5432)),
            "dbname": secret_data.get("dbname", "vietlend_dwh"),
            "user": secret_data["username"],
            "password": secret_data["password"],
            "sslmode": "require",
        }

    return {
        "host": os.getenv("PGHOST", "localhost"),
        "port": int(os.getenv("PGPORT", "5432")),
        "dbname": os.getenv("PGDATABASE", "vietlend_dwh"),
        "user": os.getenv("PGUSER", "vietlend_admin"),
        "password": os.getenv("PGPASSWORD", ""),
        "sslmode": os.getenv("PGSSLMODE", "prefer"),
    }
