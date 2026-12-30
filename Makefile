.PHONY: install install-gcp lint test eval eval-online run-web run-cli run-http tf-init tf-validate deploy-cloud-run deploy-agent-engine

PYTHON ?= python3
PROJECT_ID ?= $(GCP_PROJECT_ID)
REGION ?= us-central1

install:
	$(PYTHON) -m pip install -e ".[dev]"

install-gcp:
	$(PYTHON) -m pip install -e ".[dev,gcp]"

lint:
	ruff check travel_budget_agent evals tests server.py deploy

test:
	pytest tests/

eval:
	$(PYTHON) evals/run_evals.py --mode offline

eval-online:
	adk eval travel_budget_agent evals/golden_dataset.evalset.json --config_file_path evals/test_config.json --print_detailed_results

run-web:
	adk web .

run-cli:
	$(PYTHON) server.py --mode cli

run-http:
	$(PYTHON) server.py --mode http --port 8080

tf-init:
	terraform -chdir=terraform init -backend=false

tf-validate:
	terraform -chdir=terraform fmt -check -recursive
	terraform -chdir=terraform validate

deploy-cloud-run:
	adk deploy cloud_run travel_budget_agent \
		--project $(PROJECT_ID) \
		--region $(REGION) \
		--service_name tripledger-travel-agent

deploy-agent-engine:
	adk deploy agent_engine travel_budget_agent \
		--project $(PROJECT_ID) \
		--region $(REGION) \
		--staging_bucket gs://$(PROJECT_ID)-tripledger-travel-agent-staging \
		--display_name "TripLedger Travel & Budget Planner"
