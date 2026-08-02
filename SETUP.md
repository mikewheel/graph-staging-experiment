# Setup

Everything runs inside Docker for runtime consistency — no system Python, no
virtualenv. The only host prerequisites are **Docker Desktop** (or Docker
Engine + Compose v2) and `make`.

## 1. Clone and build

```bash
git clone <this-repo>
cd graph-staging-experiment
make build          # builds the dev image: Python 3.14 + pygit2 + neo4j driver + jupyter
```

## 2. Configure the database connection (optional at first)

Compiling and planning are pure git-and-Python — you only need a database to
*apply* plans and to run the `neo4j`-marked tests. Those tests **wipe the
configured database**, so point them at a dedicated, blank-slate instance.

```bash
cp .env.example .env
```

Two routes:

- **Bundled instance (recommended):**

  ```bash
  make neo4j          # starts a blank neo4j:5 in compose (profile "db")
  ```

  and set in `.env`:

  ```
  LOCAL_NEO4J_USER=neo4j
  LOCAL_NEO4J_PASSWORD=graphstage
  LOCAL_NEO4J_URI=neo4j://neo4j:7687
  ```

  `make neo4j-down` stops it and discards its data.

- **Your own local instance:** fill `.env` with its credentials. Inside the
  container, `localhost` means the container itself, so a `127.0.0.1`/
  `localhost` URI is automatically rewritten to `host.docker.internal`
  (see `graphstage/db.py`). Verify with:

  ```bash
  make check-neo4j
  ```

## 3. Run the tests

```bash
make test           # the whole suite
make test-diff      # only the green git-facts suite (no library involved)
make test-red       # only the compiler-contract suite
```

Expected: everything passes; two tests report **xfail** (F2's oracle-defined
target semantics — v0 refuses mass re-identification on purpose, see
SPEC §0.1/§3.3). The `neo4j`-marked tests skip politely, with an explanation,
when no database is reachable.

## 4. Try the CLI

`gse` runs as `python -m graphstage` inside the container (the bind mount makes
the repo importable without installation):

```bash
make fixture        # build the demo repos under fixtures/
make shell          # a bash shell inside the container
```

then, inside the shell:

```bash
cd fixtures/people-and-teams
git log --oneline           # pick two SHAs, e.g. A0 -> D2

python -m graphstage plan <from_sha> <to_sha> --repo . --out plan.json
python -m graphstage apply --init <from_sha> --repo .     # cold start (needs Neo4j)
python -m graphstage apply plan.json                      # CAS + transaction
```

`gse plan` prints the changeset like a reviewable diff (phases, pending
obligations, warnings, errors) and exits nonzero if the plan is unappliable.
Installing the package (`pip install -e .`) gives you a real `gse` entry point
outside the container, if you want one.

## 5. Installing the library elsewhere (pip, straight from git)

The container workflow above needs no installation. To use `graphstage` from
another project or machine, install it directly from the git repository:

```bash
# the compiler + planner (pure git-and-Python)
pip install "graphstage @ git+https://github.com/mikewheel/graph-staging-experiment.git@main"

# with the Neo4j driver, for `gse apply`
pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@main"

# a specific branch, tag, or commit: swap what follows the @
pip install "graphstage @ git+https://github.com/mikewheel/graph-staging-experiment.git@feat/docs-site"
```

Installation gives you a real `gse` entry point (`gse plan …`, `gse apply …`)
instead of the `python -m graphstage` spelling. For hacking on the library
itself, clone and `pip install -e ".[apply,docs]"`.

## 6. Explore

```bash
make hello          # print the raw DiffDeltas for every fixture commit
make notebook       # Jupyter Lab at http://localhost:8888 (token: graphstage)
make docs           # build the Sphinx docs site -> docs/_build/html/index.html
```

## 7. Debug from VS Code

Two routes, both with real breakpoints:

- **Dev Container (recommended):** install the "Dev Containers" extension,
  run *Dev Containers: Reopen in Container*, pick a launch config (e.g.
  **Hello DiffDelta**), F5.
- **Attach from outside:** `make debug FILE=scripts/hello_diffdelta.py`, then
  the **Attach to Docker (port 5678)** config. Path mappings in
  `.vscode/launch.json` translate container paths back to your checkout.

## 8. Regenerating generated artifacts

Two kinds of generated files are checked against, and both are regenerated
only deliberately:

```bash
make fixture                       # rebuild fixtures/ (gitignored; byte-reproducible SHAs)
docker compose run --rm dev python tools/regen_goldens.py   # rewrite tests/golden/
```

Golden plan files are reviewed artifacts: regenerate, read the diff, and say
in your commit message why the wire format or the compiled plans changed. If
fixture *content* changes, the pinned SHAs in `tests/test_diff_layer.py` and
the README's commit graph must be updated in the same commit, and the commit
message must say so.

## Troubleshooting

- **`make check-neo4j` fails** — is the database running? Do `.env` values
  match? From inside Docker, `localhost` cannot reach your host: the rewrite
  to `host.docker.internal` only happens when `IN_CONTAINER=1` is set
  (docker-compose.yml sets it).
- **`neo4j`-marked tests skip** — that's the designed behavior when the
  database is unreachable; start one (`make neo4j`) to run them.
- **Permission errors on fixtures/** — the fixture repos are generated inside
  the container as root; `make fixture` wipes and rebuilds them, or remove the
  directory and rebuild.
