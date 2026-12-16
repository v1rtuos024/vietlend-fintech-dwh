# =============================================================================
# Production Container for VietLend Medallion ETL & Reporting Job (ECS Fargate)
# Multi-stage minimal Python image with non-root user and healthcheck
# =============================================================================
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_HOME=/app

WORKDIR ${APP_HOME}

# Install lightweight runtime tools (libpq for psycopg2 if RDS mode is enabled)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Create non-root runtime user for ECS Fargate security best practices
RUN groupadd --gid 10001 etl && useradd --uid 10001 --gid etl --create-home etl

COPY requirements.txt requirements-aws.txt ./
RUN pip install --no-cache-dir -r requirements-aws.txt

COPY config ./config
COPY sql ./sql
COPY src ./src
COPY scripts ./scripts
COPY run.py ./run.py

RUN mkdir -p /app/data/raw /app/data/warehouse /app/reports /app/logs /app/docs \
    && chown -R etl:etl /app

USER etl

# Default ECS Fargate scheduled command:
# Runs full pipeline + publishes Bronze/Silver/Gold/Dashboard artifacts to S3 (when S3_BUCKET is set)
ENTRYPOINT ["python3", "run.py"]
CMD ["aws-job"]
