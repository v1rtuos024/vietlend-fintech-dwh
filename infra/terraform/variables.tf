variable "project_name" {
  description = "Short lowercase project identifier used for AWS resource naming"
  type        = string
  default     = "vietlend-dwh"
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
  default     = "dev"
}

variable "aws_region" {
  description = "AWS region (ap-southeast-1 Singapore is lowest-latency for Vietnam)"
  type        = string
  default     = "ap-southeast-1"
}

variable "enable_rds" {
  description = "Provision Amazon RDS PostgreSQL 16 (db.t4g.micro). Set false for ultra-low-cost S3+ECS serverless mode."
  type        = bool
  default     = true
}

variable "rds_instance_class" {
  description = "RDS instance class (db.t4g.micro is AWS Free Tier eligible)"
  type        = string
  default     = "db.t4g.micro"
}

variable "rds_allocated_storage_gb" {
  description = "Allocated GP3 storage in GB for RDS PostgreSQL"
  type        = number
  default     = 20
}

variable "ecs_task_cpu" {
  description = "Fargate task CPU units (256 = 0.25 vCPU, 512 = 0.5 vCPU)"
  type        = number
  default     = 512
}

variable "ecs_task_memory" {
  description = "Fargate task memory in MiB"
  type        = number
  default     = 1024
}

variable "etl_schedule_expression" {
  description = "EventBridge cron in UTC (19:00 UTC = 02:00 AM Vietnam ICT)"
  type        = string
  default     = "cron(0 19 * * ? *)"
}

variable "image_tag" {
  description = "Docker image tag in ECR to run on ECS Fargate"
  type        = string
  default     = "latest"
}

variable "alert_email" {
  description = "Optional email subscribed to SNS pipeline failure alerts"
  type        = string
  default     = ""
}
