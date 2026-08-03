# Everything runs inside the Docker container. Run `make build` once, then anything else.

COMPOSE = docker compose
RUN     = $(COMPOSE) run --rm dev
FILE   ?= scripts/hello_diffdelta.py

.PHONY: help build shell test test-diff test-compiler test-neo4j fixture hello check-neo4j neo4j neo4j-down notebook nb-exec docs debug

help:  ## List available targets
	@grep -E '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

build:  ## Build the dev image (Python + pygit2 + neo4j driver + jupyter)
	$(COMPOSE) build

shell:  ## Open a bash shell inside the container
	$(RUN) bash

test:  ## Run all tests (DB tests skip politely when no Neo4j is reachable)
	$(RUN) pytest

test-diff:  ## Only the git-facts suite — what the diff layer reports
	$(RUN) pytest -m diff

test-compiler:  ## Only the compiler contract (formerly the red suite)
	$(RUN) pytest -m compiler

test-neo4j:  ## Only the live-database tests — WIPES the configured database
	$(RUN) pytest -m neo4j

fixture:  ## (Re)build both demo repo variants under fixtures/
	$(RUN) python tools/make_fixture.py

hello:  ## Print every fixture commit's DiffDeltas
	$(RUN) python scripts/hello_diffdelta.py

check-neo4j:  ## Confirm the container can reach your local Neo4j
	$(RUN) python scripts/check_neo4j.py

neo4j:  ## Start the bundled blank-slate Neo4j (for apply tests / gse apply)
	$(COMPOSE) --profile db up -d --wait neo4j

neo4j-down:  ## Stop the bundled Neo4j and discard its data
	$(COMPOSE) --profile db down -v

notebook:  ## Jupyter Lab at http://localhost:8888 (token: graphstage)
	$(COMPOSE) run --rm --service-ports -e JUPYTER_TOKEN=graphstage dev \
		jupyter lab --ip 0.0.0.0 --port 8888 --no-browser --allow-root

nb-exec:  ## Execute the notebook top to bottom, saving outputs in place
	$(RUN) jupyter nbconvert --to notebook --execute --inplace notebooks/explore_diffdeltas.ipynb

docs:  ## Build the Sphinx docs site into docs/_build/html
	$(RUN) sphinx-build -b html -c docs . docs/_build/html
	@echo "open docs/_build/html/index.html"

debug:  ## Start FILE under debugpy and wait for VS Code to attach on :5678
	@echo "Waiting for VS Code to attach (Run and Debug -> 'Attach to Docker (port 5678)')..."
	$(COMPOSE) run --rm --service-ports dev \
		python -m debugpy --listen 0.0.0.0:5678 --wait-for-client $(FILE)
