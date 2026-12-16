output "dashboard_https_url" {
  description = "Live HTTPS URL of the VietLend Executive Dashboard served via CloudFront"
  value       = "https://${aws_cloudfront_distribution.dashboard.domain_name}"
}

output "cloudfront_distribution_id" {
  description = "CloudFront Distribution ID for cache invalidation"
  value       = aws_cloudfront_distribution.dashboard.id
}

output "data_lake_bucket_name" {
  description = "S3 Medallion Data Lake bucket name"
  value       = aws_s3_bucket.data_lake.bucket
}

output "dashboard_bucket_name" {
  description = "Private S3 Dashboard bucket name"
  value       = aws_s3_bucket.dashboard.bucket
}

output "ecr_repository_url" {
  description = "ECR Docker repository URL for the ETL container"
  value       = aws_ecr_repository.etl.repository_url
}

output "ecs_cluster_name" {
  description = "ECS Fargate Cluster name"
  value       = aws_ecs_cluster.dwh.name
}

output "ecs_task_definition_arn" {
  description = "ECS Task Definition ARN for manual or scheduled runs"
  value       = aws_ecs_task_definition.etl_job.arn
}

output "rds_endpoint" {
  description = "Amazon RDS PostgreSQL 16 endpoint (null if enable_rds = false)"
  value       = var.enable_rds ? aws_db_instance.postgres[0].endpoint : null
}

output "rds_secret_arn" {
  description = "Secrets Manager ARN storing RDS credentials"
  value       = var.enable_rds ? aws_secretsmanager_secret.rds_credentials[0].arn : null
}
