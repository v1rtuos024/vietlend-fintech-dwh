# =============================================================================
# ECR REPOSITORY, ECS FARGATE SCHEDULED ETL, EVENTBRIDGE & CLOUDWATCH ALERTS
# =============================================================================

resource "aws_ecr_repository" "etl" {
  name                 = "${local.name_prefix}-etl"
  image_tag_mutability = "MUTABLE"
  force_delete         = var.environment != "prod"

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "etl" {
  repository = aws_ecr_repository.etl.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep last 5 container images to minimize ECR storage cost"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_cloudwatch_log_group" "etl" {
  name              = "/ecs/${local.name_prefix}-etl"
  retention_in_days = 14
}

# Least-Privilege IAM Role: ECS Task Execution (pull from ECR, emit CloudWatch Logs)
resource "aws_iam_role" "ecs_execution" {
  name = "${local.name_prefix}-ecs-exec-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ecs_execution_managed" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# Least-Privilege IAM Role: ECS Application Task (S3 Data Lake + Dashboard + CloudFront + RDS Secret)
resource "aws_iam_role" "ecs_task" {
  name = "${local.name_prefix}-ecs-task-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

data "aws_iam_policy_document" "ecs_task_permissions" {
  statement {
    sid = "S3MedallionAndDashboardWrite"
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:ListBucket",
    ]
    resources = [
      aws_s3_bucket.data_lake.arn,
      "${aws_s3_bucket.data_lake.arn}/*",
      aws_s3_bucket.dashboard.arn,
      "${aws_s3_bucket.dashboard.arn}/*",
    ]
  }

  statement {
    sid       = "CloudFrontDashboardInvalidation"
    actions   = ["cloudfront:CreateInvalidation"]
    resources = [aws_cloudfront_distribution.dashboard.arn]
  }

  dynamic "statement" {
    for_each = var.enable_rds ? [1] : []
    content {
      sid       = "ReadRDSSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [aws_secretsmanager_secret.rds_credentials[0].arn]
    }
  }
}

resource "aws_iam_role_policy" "ecs_task_inline" {
  name   = "${local.name_prefix}-ecs-task-policy"
  role   = aws_iam_role.ecs_task.id
  policy = data.aws_iam_policy_document.ecs_task_permissions.json
}

# ECS Cluster & Fargate Task Definition
resource "aws_ecs_cluster" "dwh" {
  name = "${local.name_prefix}-cluster"

  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_ecs_task_definition" "etl_job" {
  family                   = "${local.name_prefix}-etl-job"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = tostring(var.ecs_task_cpu)
  memory                   = tostring(var.ecs_task_memory)
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "vietlend-etl"
    image     = "${aws_ecr_repository.etl.repository_url}:${var.image_tag}"
    essential = true
    command   = ["aws-job"]
    environment = concat(
      [
        { name = "AWS_REGION", value = var.aws_region },
        { name = "AWS_S3_DATA_LAKE_BUCKET", value = aws_s3_bucket.data_lake.bucket },
        { name = "AWS_S3_DASHBOARD_BUCKET", value = aws_s3_bucket.dashboard.bucket },
        { name = "AWS_CLOUDFRONT_DISTRIBUTION_ID", value = aws_cloudfront_distribution.dashboard.id },
      ],
      var.enable_rds ? [{ name = "AWS_RDS_SECRET_ARN", value = aws_secretsmanager_secret.rds_credentials[0].arn }] : []
    )
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.etl.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "etl"
      }
    }
  }])
}

# EventBridge Scheduler (Daily 02:00 AM Vietnam ICT / 19:00 UTC)
resource "aws_iam_role" "scheduler" {
  name = "${local.name_prefix}-scheduler-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "scheduler_run_task" {
  name = "${local.name_prefix}-scheduler-run-ecs"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecs:RunTask"]
        Resource = [aws_ecs_task_definition.etl_job.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = [aws_iam_role.ecs_execution.arn, aws_iam_role.ecs_task.arn]
      }
    ]
  })
}

resource "aws_scheduler_schedule" "daily_etl" {
  name                = "${local.name_prefix}-daily-etl"
  schedule_expression = var.etl_schedule_expression
  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_ecs_cluster.dwh.arn
    role_arn = aws_iam_role.scheduler.arn

    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.etl_job.arn
      launch_type         = "FARGATE"
      task_count          = 1

      network_configuration {
        subnets          = data.aws_subnets.default.ids
        security_groups  = [aws_security_group.ecs_tasks.id]
        assign_public_ip = true
      }
    }
  }
}

# SNS Failure Alerting Topic + EventBridge Rule for Non-Zero ECS Task Exits
resource "aws_sns_topic" "pipeline_alerts" {
  name = "${local.name_prefix}-pipeline-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.pipeline_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_event_rule" "ecs_etl_failure" {
  name        = "${local.name_prefix}-ecs-etl-failure"
  description = "Triggers SNS alert whenever a VietLend ECS Fargate ETL task exits with non-zero status"
  event_pattern = jsonencode({
    source      = ["aws.ecs"]
    detail-type = ["ECS Task State Change"]
    detail = {
      clusterArn = [aws_ecs_cluster.dwh.arn]
      lastStatus = ["STOPPED"]
      containers = {
        exitCode = [{ "anything-but" : [0] }]
      }
    }
  })
}

resource "aws_cloudwatch_event_target" "ecs_failure_to_sns" {
  rule      = aws_cloudwatch_event_rule.ecs_etl_failure.name
  target_id = "send-to-sns"
  arn       = aws_sns_topic.pipeline_alerts.arn
}

data "aws_iam_policy_document" "sns_eventbridge_publish" {
  statement {
    sid       = "AllowEventBridgePublishAlerts"
    actions   = ["SNS:Publish"]
    resources = [aws_sns_topic.pipeline_alerts.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
  }
}

resource "aws_sns_topic_policy" "pipeline_alerts" {
  arn    = aws_sns_topic.pipeline_alerts.arn
  policy = data.aws_iam_policy_document.sns_eventbridge_publish.json
}
