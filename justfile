# Every recipe runs its work inside the dev container. Run `just build` once first.

set positional-arguments

compose := "docker compose"
run := compose + " run --rm dev"

# List the recipes
help:
    @just --list --unsorted

# Build the dev image (Python, pygit2, the Neo4j driver, Jupyter, Sphinx)
build:
    {{ compose }} build

# Open a bash shell inside the container
shell:
    {{ run }} bash

# Run every test; with a database reachable, the database tests WIPE it
test *args:
    {{ run }} pytest "$@"

# Run the tests of what git reports for the demo commits
test-diff *args:
    {{ run }} pytest -m diff "$@"

# Run the compiler tests; with a database reachable, some of them WIPE it
test-compiler *args:
    {{ run }} pytest -m compiler "$@"

# Run the live-database tests, which WIPE the configured database
test-neo4j *args:
    {{ run }} pytest -m neo4j "$@"

# Build both demo repositories under fixtures/
fixture:
    {{ run }} python tools/make_fixture.py

# Print the raw git deltas of every demo commit
hello:
    {{ run }} python scripts/hello_diffdelta.py

# Check that the container can reach the Neo4j named in .env
check-neo4j:
    {{ run }} python scripts/check_neo4j.py

# Show whether the neo4j driver leaves a thread waiting after a refused statement
driver-wait *args:
    {{ run }} python scripts/driver_wait.py "$@"

# Start the bundled empty Neo4j; after `just neo4j-down`, `just neo4j 5.1.0` starts that release
neo4j tag="5":
    NEO4J_TAG={{ tag }} {{ compose }} --profile db up -d --wait neo4j

# Stop the bundled Neo4j and discard its data
neo4j-down:
    {{ compose }} --profile db down -v

# Start Jupyter Lab at http://localhost:8888 (token: graphstage)
notebook:
    {{ compose }} run --rm --service-ports -e JUPYTER_TOKEN=graphstage dev \
        jupyter lab --ip 0.0.0.0 --port 8888 --no-browser --allow-root

# Run the notebook top to bottom and save its outputs in place
nb-exec:
    {{ run }} jupyter nbconvert --to notebook --execute --inplace notebooks/explore_diffdeltas.ipynb

# Build the docs site into docs/_build/html
docs:
    {{ run }} sphinx-build -b html -c docs . docs/_build/html
    @echo "open docs/_build/html/index.html"

# Draw the documentation's diagrams into docs/diagrams/
diagrams:
    {{ run }} python tools/make_diagrams.py

# Check the layout of the Python files and notebooks
layout *paths:
    {{ run }} python tools/check_layout.py "$@"

# Fix the layout of the Python files and notebooks
layout-fix *paths:
    {{ run }} python tools/check_layout.py --fix "$@"

# Start a file under debugpy and wait for VS Code to attach on port 5678
debug file="scripts/hello_diffdelta.py":
    @echo "Waiting for VS Code to attach (Run and Debug -> 'Attach to Docker (port 5678)')..."
    {{ compose }} run --rm --service-ports dev \
        python -m debugpy --listen 0.0.0.0:5678 --wait-for-client {{ file }}
