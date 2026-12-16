# =============================================================================
# NETWORKING, SECRETS MANAGER & AMAZON RDS POSTGRESQL 16
# Uses default VPC subnets to minimize NAT Gateway cost in dev environments
# while isolating RDS behind strict ECS-only Security Group ingress rules.
# =============================================================================

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_security_group" "ecs_tasks" {
  name        = "${local.name_prefix}-ecs-sg"
  description = "Outbound-only SG for VietLend ECS Fargate ETL tasks"
  vpc_id      = data.aws_vpc.default.id

  egress {
    description = "Allow HTTPS to AWS APIs (S3/ECR/SecretsManager) and PostgreSQL to RDS"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "rds" {
  count       = var.enable_rds ? 1 : 0
  name        = "${local.name_prefix}-rds-sg"
  description = "Restrict PostgreSQL 5432 ingress strictly to ECS Fargate ETL tasks"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "PostgreSQL from ECS Fargate ETL tasks only"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.ecs_tasks.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_subnet_group" "rds" {
  count      = var.enable_rds ? 1 : 0
  name       = "${local.name_prefix}-rds-subnets"
  subnet_ids = data.aws_subnets.default.ids
}

resource "random_password" "rds_master" {
  count            = var.enable_rds ? 1 : 0
  length           = 24
  special          = true
  override_special = "!#$%^&*()-_=+"
}

resource "aws_db_instance" "postgres" {
  count                   = var.enable_rds ? 1 : 0
  identifier              = "${local.name_prefix}-pg16"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = var.rds_instance_class
  allocated_storage       = var.rds_allocated_storage_gb
  storage_type            = "gp3"
  storage_encrypted       = true
  db_name                 = "vietlend_dwh"
  username                = "vietlend_admin"
  password                = random_password.rds_master[0].result
  db_subnet_group_name    = aws_db_subnet_group.rds[0].name
  vpc_security_group_ids  = [aws_security_group.rds[0].id]
  publicly_accessible     = false
  multi_az                = false
  backup_retention_period = 7
  skip_final_snapshot     = var.environment != "prod"
  deletion_protection     = var.environment == "prod"
  auto_minor_version_upgrade = true
}

resource "aws_secretsmanager_secret" "rds_credentials" {
  count                   = var.enable_rds ? 1 : 0
  name_prefix             = "${local.name_prefix}-rds-creds-"
  description             = "Master credentials for VietLend RDS PostgreSQL 16 warehouse"
  recovery_window_in_days = var.environment == "prod" ? 7 : 0
}

resource "aws_secretsmanager_secret_version" "rds_credentials" {
  count     = var.enable_rds ? 1 : 0
  secret_id = aws_secretsmanager_secret.rds_credentials[0].id
  secret_string = jsonencode({
    username = aws_db_instance.postgres[0].username
    password = random_password.rds_master[0].result
    host     = aws_db_instance.postgres[0].address
    port     = aws_db_instance.postgres[0].port
    dbname   = aws_db_instance.postgres[0].db_name
  })
}
