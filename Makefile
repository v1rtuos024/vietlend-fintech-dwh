.PHONY: all generate etl analytics benchmark report aws-dry-run deploy-aws deploy-aws-serverless destroy-aws test healthcheck clean

PYTHON := python3

all:
	$(PYTHON) run.py all

generate:
	$(PYTHON) run.py generate

etl:
	$(PYTHON) run.py etl

analytics:
	$(PYTHON) run.py analytics

benchmark:
	$(PYTHON) run.py benchmark

report:
	$(PYTHON) run.py report

aws-dry-run:
	$(PYTHON) run.py aws-sync --bucket vietlend-dwh-dev-datalake-demo --dashboard-bucket vietlend-dwh-dev-dashboard-demo --sync-rds --dry-run

deploy-aws:
	bash scripts/deploy_aws.sh

deploy-aws-serverless:
	bash scripts/deploy_aws.sh --serverless

destroy-aws:
	bash scripts/destroy_aws.sh

test:
	$(PYTHON) -m unittest discover -s tests -v

healthcheck:
	bash scripts/healthcheck.sh

clean:
	rm -rf data/raw/* data/warehouse/*.db* logs/*.log reports/*.html reports/*.json reports/*.md
