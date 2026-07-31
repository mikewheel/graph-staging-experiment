# Everything runs inside the Docker container. Run `make build` once, then anything else.

COMPOSE = docker compose
RUN     = $(COMPOSE) run --rm dev
FILE   ?= scripts/hello_diffdelta.py

.PHONY: help build shell test test-diff test-red fixture hello check-neo4j notebook nb-exec debug

help:  ## List available targets
	@grep -E '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

build:  ## Build the dev image (Python + pygit2 + neo4j driver + jupyter)
	$(COMPOSE) build

shell:  ## Open a bash shell inside the container
	$(RUN) bash

test:  ## Run all tests: green facts pass, red contract fails (by design)
	$(RUN) pytest

test-diff:  ## Only the green suite — facts about what git reports
	$(RUN) pytest -m diff

test-red:  ## Only the red suite — the unwritten compiler's contract
	$(RUN) pytest -m compiler

fixture:  ## (Re)build the demo repo at fixtures/people-and-teams
	$(RUN) python -m tests.support.fixture_repo

hello:  ## Print every fixture commit's DiffDeltas
	$(RUN) python scripts/hello_diffdelta.py

check-neo4j:  ## Confirm the container can reach your local Neo4j
	$(RUN) python scripts/check_neo4j.py

notebook:  ## Jupyter Lab at http://localhost:8888 (token: graphstage)
	$(COMPOSE) run --rm --service-ports -e JUPYTER_TOKEN=graphstage dev \
		jupyter lab --ip 0.0.0.0 --port 8888 --no-browser --allow-root

nb-exec:  ## Execute the notebook top to bottom, saving outputs in place
	$(RUN) jupyter nbconvert --to notebook --execute --inplace notebooks/explore_diffdeltas.ipynb

debug:  ## Start FILE under debugpy and wait for VS Code to attach on :5678
	@echo "Waiting for VS Code to attach (Run and Debug -> 'Attach to Docker (port 5678)')..."
	$(COMPOSE) run --rm --service-ports dev \
		python -m debugpy --listen 0.0.0.0:5678 --wait-for-client $(FILE)
