# graphstage

graphstage keeps a graph database in step with a git repository of data files. The files are the source of truth, and every commit compiles to a plan of the exact changes the graph needs.

| In the repository | In the graph |
|---|---|
| A YAML or JSON file | One node, with the file's fields as its properties |
| A Python class under `manifests/` | The rules: which files the class claims, the label their nodes get, what identifies a node, and which fields refer to other nodes |
| A field that names another node | A relationship |
| The difference between two commits | A plan: the nodes, properties, labels and relationships to create, change and delete |

![Data files and manifests in a git repository are compiled into a plan, which is applied to Neo4j in one transaction](docs/diagrams/overview.svg)

Two commands do the work:

- `gse plan <from> <to>` compiles the difference between two commits. It prints the plan for review and writes it to `plan.json` together with the openCypher statements it runs.
- `gse apply plan.json` runs the plan against Neo4j in one transaction. The database records the commit its graph reflects, and `apply` refuses a plan that starts from any other commit.

## An example

Two data files and the manifests that govern them compile to two nodes and the relationship between them:

![Two YAML files and two manifests in the repository, and the two nodes and one relationship they compile to](docs/diagrams/files-to-graph.svg)

`gse plan` prints the plan for the commit that adds the two files:

```
$ gse plan f678f65 6ca9758
Plan: f678f65 -> 6ca9758
Phase 1 — create nodes:
  + (alice :Person) props: email, id, name, team
  + (analytics :Team) props: id, name
Phase 3 — create edges:
  + (alice)-[MEMBER_OF]->(analytics)
Summary: 3 op(s), 0 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

## Setup

All development runs in a Docker container. The host needs three tools:

| Tool | Used for | Install |
|---|---|---|
| Docker with Compose v2 | the dev container and the bundled Neo4j | Docker Desktop, or Docker Engine with the Compose plugin |
| [`just`](https://just.systems) | the recipes that drive the container | `brew install just`, `apt install just`, `winget install --id Casey.Just --exact` |
| git | cloning the repository | |

### 1. Build the dev image

```bash
git clone https://github.com/mikewheel/graph-staging-experiment.git
cd graph-staging-experiment
just build
```

The image holds Python 3.14 and the packages in `requirements.txt`. The repository is mounted into the container at `/workspace`, so the image needs a rebuild only when `requirements.txt` or the `Dockerfile` changes.

![just starts a dev container from the image, with the repository mounted, next to an optional Neo4j container](docs/diagrams/dev-environment.svg)

### 2. Choose a database

`gse plan` needs no database. `gse apply` and the database tests need Neo4j 5.

The database tests delete every node and relationship in the database that `LOCAL_NEO4J_URI` names, so point them at one that holds nothing else.

| Database | Start | Values for `.env` |
|---|---|---|
| The bundled Neo4j | `just neo4j`; `just neo4j-down` stops it and discards its data | `LOCAL_NEO4J_URI=neo4j://neo4j:7687`, `LOCAL_NEO4J_USER=neo4j`, `LOCAL_NEO4J_PASSWORD=graphstage` |
| A Neo4j on the host | your own instance | `LOCAL_NEO4J_URI=neo4j://127.0.0.1:7687` with its user and password |

```bash
cp .env.example .env     # then set the three values
just check-neo4j         # connects and reports what it finds
```

`.env` is gitignored. Inside the container a `localhost` or `127.0.0.1` address is rewritten to `host.docker.internal`, which reaches the host machine. The bundled Neo4j serves its browser at http://localhost:7474.

### 3. Run the tests

```bash
just test                # every test
just test-diff           # what git reports for the demo commits
just test-compiler       # the compiler, the planner and the command line
just test-neo4j          # the tests that need a database
```

The database tests are skipped when `LOCAL_NEO4J_URI` is not set, and when no database answers. Two tests are expected failures: they describe the graph that a change of identity rule should produce, which the compiler refuses to plan.

`just test` and `just test-compiler` include database tests, so they also wipe the database that `.env` names.

### 4. Plan and apply on the demo repository

```bash
just fixture             # builds the demo repositories under fixtures/
just shell               # a shell inside the container
```

Inside the container, `python -m graphstage` is the `gse` command:

```bash
cd fixtures/people-and-teams
git log --oneline
python -m graphstage plan f678f65 6ca9758      # prints the plan, writes plan.json
python -m graphstage apply --init f678f65      # starts an empty database at a commit
python -m graphstage apply plan.json           # applies the plan
```

The demo repository has the same commit ids on every machine. The [tutorial](docs/tutorial.md) walks through its history.

### 5. Use it on another repository

```bash
pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.2.2"
gse plan <from> <to> --repo path/to/data-repository
```

The line installs the newest release, and the [release notes](graphstage/README.md#releases) list what each one changes.

[AGENTS.md](AGENTS.md) is the whole procedure for building a graph from a new repository, written for a coding agent to follow unattended.

The `apply` extra adds the Neo4j driver, which only `gse apply` needs. `gse apply` reads `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD` from the environment, and from a `.env` file in the current folder for any that are unset. With no address given it connects to `neo4j://127.0.0.1:7687`. To work on the package itself, install a checkout with `pip install -e ".[apply,docs]"`.

### Recipes

`just` with no arguments lists every recipe.

| Recipe | What it does |
|---|---|
| `just build` | Builds the dev image |
| `just shell` | Opens a shell in the container |
| `just test`, `test-diff`, `test-compiler`, `test-neo4j` | Run the tests; extra arguments go to pytest |
| `just fixture` | Rebuilds the demo repositories under `fixtures/` |
| `just neo4j`, `just neo4j-down` | Start and remove the bundled Neo4j. After `just neo4j-down`, `just neo4j 5.1.0` starts that release |
| `just check-neo4j` | Checks the connection to the database named in `.env` |
| `just driver-wait` | Shows whether the installed neo4j driver leaves a thread waiting after a refused statement |
| `just hello` | Prints what git reports for each demo commit |
| `just notebook`, `just nb-exec` | Start Jupyter Lab on port 8888; run the notebook and save its outputs |
| `just docs` | Builds the docs site into `docs/_build/html` |
| `just diagrams` | Redraws the diagrams under `docs/diagrams/` |
| `just layout`, `just layout-fix` | Check and fix the layout of the Python files |
| `just debug <file>` | Runs a file under debugpy and waits for VS Code on port 5678 |

### Debug in VS Code

| Route | Steps |
|---|---|
| Dev container | Install the Dev Containers extension, run "Dev Containers: Reopen in Container", pick a launch configuration and press F5 |
| Attach | Run `just debug <file>`, then start the "Attach to Docker (port 5678)" configuration |

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `just check-neo4j` fails | The database is stopped, or `.env` names another address, user or password. A shell opened with `just shell` before `.env` was edited keeps the old values. |
| On Linux, `just check-neo4j` cannot reach a Neo4j on the host | It listens on the loopback address only, which is its default. Set its `server.bolt.listen_address` to the address of Docker's bridge, usually `172.17.0.1:7687`. To use the bundled one instead, set `LOCAL_NEO4J_URI` to `neo4j://neo4j:7687`. |
| The database tests are skipped | `.env` names no database, or the one it names did not answer or refused the password. `just neo4j` starts the bundled one. |
| `gse apply` reports that the ledger is at another commit | The plan was compiled from a commit the database has moved past. Plan again from the commit the message names. |
| Files under `fixtures/` cannot be edited or removed | On Linux the container writes them as root. `just fixture` deletes and rebuilds them. |

## Where things are

| Path | Holds |
|---|---|
| [graphstage/](graphstage/README.md) | The package: the compiler, the planner, the database apply and the `gse` command |
| [tests/](tests/README.md) | The test suite, the demo repository it is built on, and the golden plans |
| [tools/](tools/README.md) | Generators for the demo repository, the golden plans and the diagrams, and the layout checker |
| [scripts/](scripts/README.md) | Three programs to run by hand |
| [notebooks/](notebooks/README.md) | A notebook on the diff records git produces |
| [docs/](docs/README.md) | The docs site: tutorial, glossary, API reference and diagrams |
| [SPEC.md](SPEC.md) | The reference for what the compiler accepts and produces |
| [AGENTS.md](AGENTS.md) | How a coding agent builds a knowledge graph with graphstage |
| [plans/](plans/README.md) | What graphstage lacks, with options and a recommendation for each part |
| `TODO.md` | Pending work, in priority order, and what was finished recently |
