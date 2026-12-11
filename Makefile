.PHONY: help lint format test test-integration dbt-vars up down logs clean \
	tf-init tf-check tf-plan tf-apply tf-destroy keys data profile backfill-prepare backfill-load replay

# make -C and recursive make print "Entering directory" to stdout, which would corrupt dbt-vars.
MAKEFLAGS += --no-print-directory

help: ## List the available targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-18s %s\n", $$1, $$2}'

lint: ## Check linting and formatting
	uv run ruff check .
	uv run ruff format --check .

format: ## Fix lint issues and format the code
	uv run ruff check --fix .
	uv run ruff format .

test: ## Run the unit tests (installs every component's dependency group)
	uv run --all-groups pytest

test-integration: ## Run the integration tests (needs Docker)
	uv run --all-groups pytest -m integration

KAGGLE_DATASET := mkechinov/ecommerce-events-history-in-cosmetics-shop

data: ## Download the source dataset into data/raw/ (needs a Kaggle token: ~/.kaggle/access_token or kaggle.json)
	uv run --group data kaggle datasets download $(KAGGLE_DATASET) --path data/raw --unzip

profile: ## Profile data/raw/ and write docs/data-profile.md (takes several minutes)
	uv run --group data python -m scripts.data_profile

# The bucket's backfill/ is made to match data/backfill/, deleting files whose source has gone,
# because backfill-load loads every file there.
backfill-prepare: tf-init ## Convert data/raw/ to Avro files in data/backfill/ and sync them to the data bucket
	uv run python -m backfill.prepare
	bucket=$$($(TF) output -raw data_bucket) && \
		gcloud storage rsync data/backfill "gs://$$bucket/backfill" \
			--delete-unmatched-destination-objects --exclude='.*\.partial$$'

backfill-load: tf-init ## Replace the backfill rows in bronze.events with the files from make backfill-prepare
	table=$$($(TF) output -raw bronze_events_table) && bucket=$$($(TF) output -raw data_bucket) && \
		uv run --group backfill python -m backfill.load --table "$$table" --files "gs://$$bucket/backfill/*.avro"

REPLAY_ARGS ?= --from 2019-10-01 --to 2019-10-02 --speed 60

replay: ## Replay history into local Kafka (make up first); options: REPLAY_ARGS='--from .. --to .. --speed|--fast [--max-rate N]'
	uv run --group replayer python -m replayer $(REPLAY_ARGS)

dbt-vars: ## Print config/pipeline.yaml as the JSON dbt takes through --vars
	@uv run --quiet python -m config.pipeline

COMPOSE := docker compose -f docker/compose.yaml

# Wait only for the long-running services, then run the one-shot topic creation on its own:
# `up --wait` on everything fails at random once kafka-init has exited.
up: ## Start Kafka, its topics, the exporter and Prometheus; waits until all are healthy
	$(COMPOSE) up --detach --wait kafka kafka-exporter prometheus
	$(COMPOSE) run --rm kafka-init

down: ## Stop local services, keeping topics, their records and metrics
	$(COMPOSE) down

logs: ## Show the local services' logs
	$(COMPOSE) logs

clean: ## Stop local services and delete their data
	$(COMPOSE) down --volumes

TF := terraform -chdir=infra/terraform

# Needs infra/terraform/backend.hcl and terraform.tfvars; copy them from the .example files.
tf-init: ## Initialise Terraform with the remote state bucket
	$(TF) init -input=false -backend-config=backend.hcl

tf-check: ## Check Terraform formatting, validity and the mocked Terraform tests (no credentials)
	$(TF) init -input=false -backend=false
	$(TF) fmt -check -recursive
	$(TF) validate
	$(TF) test

tf-plan: tf-init ## Show what Terraform would change in GCP
	$(TF) plan

tf-apply: tf-init ## Create or update the GCP resources (asks before changing anything)
	$(TF) apply

tf-destroy: tf-init ## Delete the GCP resources; refuses while the data bucket holds files
	$(TF) destroy

keys: tf-init ## Write a key file per service account to secrets/ (600); keeps existing ones
	uv run python -m scripts.service_account_keys
