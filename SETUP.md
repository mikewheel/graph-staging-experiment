# Setup

From `git clone` to green tests and an applied plan. Everything runs inside
a Docker container, so the only things you need on your machine are **Docker
Desktop** (or Docker Engine with Compose v2) and
**[`just`](https://just.systems)** — no Python installation, no virtualenv.
Install `just` with `brew install just`, `apt install just`,
`winget install --id Casey.Just --exact`, or
[another package](https://just.systems/man/en/packages.html). Run `just` with
no arguments to list the recipes.

## 1. Clone and build

```bash
git clone https://github.com/mikewheel/graph-staging-experiment.git
cd graph-staging-experiment
just build
```

`just build` creates the development image: Python 3.14 with git bindings
(pygit2), the Neo4j driver, Jupyter, and the docs toolchain. Every other
`just` recipe runs inside this container.

## 2. Run the tests

```bash
just test
```

No database needed for this — compiling and planning are pure git-and-Python,
and the database-touching tests skip politely (with a message saying why)
when nothing is reachable. Expected result: everything passes, and two tests
report **xfail** ("expected failure"). Those two are deliberate: they pin
the intended future behavior of a feature v0 refuses on purpose (mass
re-identification — see the [tutorial](docs/tutorial.md), commit F2), so
they'll start failing loudly the day someone implements it.

Useful narrower runs:

```bash
just test-diff      # only the facts-about-git suite
just test-compiler  # only the compiler's contract
just test-neo4j     # only the live-database tests — WIPES the configured database
```

## 3. Get a database (only needed to *apply* plans)

The `neo4j`-marked tests and `gse apply` **wipe and write the database they
point at**, so give them one that holds nothing you care about. Two ways:

**The bundled disposable instance — recommended.**

```bash
just neo4j          # starts a blank neo4j:5 container alongside the dev container
```

Then create your `.env` from the template and use the bundled credentials:

```bash
cp .env.example .env
```

```
LOCAL_NEO4J_USER=neo4j
LOCAL_NEO4J_PASSWORD=graphstage
LOCAL_NEO4J_URI=neo4j://neo4j:7687
```

`just neo4j-down` stops it and discards its data. The Neo4j browser is at
http://localhost:7474 while it runs.

**Your own local instance.** Put its details in `.env` instead. One wrinkle:
inside a container, `localhost` means the container itself — so graphstage
automatically rewrites local-host URIs to Docker's `host.docker.internal`
alias, which points back at your machine. Prove the whole path works with:

```bash
just check-neo4j
```

## 4. Do something with it

```bash
just fixture        # generate the demo repository (a tiny org chart with a story)
just shell          # open a shell inside the container
```

then, inside the shell:

```bash
cd fixtures/people-and-teams
git log --oneline                                        # pick two commits

python -m graphstage plan <from_sha> <to_sha> --repo .   # compile a reviewable plan
python -m graphstage apply --init <from_sha> --repo .    # cold-start a database at a commit
python -m graphstage apply plan.json                     # apply the plan, transactionally
```

`gse plan` prints the changes like a diff — phases, warnings, anything
deferred, anything refused — writes `plan.json`, and exits nonzero if the
plan can't be applied (so CI can gate on it). The
[tutorial](docs/tutorial.md) walks this exact flow with real output at every
step.

## 5. Installing the library elsewhere (pip, straight from git)

The container workflow needs no installation. To use `graphstage` from
another project or machine, install it directly from the repository:

```bash
# the compiler + planner (pure git-and-Python)
pip install "graphstage @ git+https://github.com/mikewheel/graph-staging-experiment.git@main"

# with the Neo4j driver, for `gse apply`
pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@main"

# a specific branch, tag, or commit: swap what follows the @
pip install "graphstage @ git+https://github.com/mikewheel/graph-staging-experiment.git@feat/docs-site"
```

Installing gives you a real `gse` command (`gse plan …`, `gse apply …`)
instead of the `python -m graphstage` spelling. To hack on the library
itself, clone and `pip install -e ".[apply,docs]"`.

## 6. Explore

```bash
just hello          # print the raw git diffs for every demo commit — the compiler's input
just notebook       # Jupyter Lab at http://localhost:8888 (token: graphstage)
just docs           # build the documentation site -> docs/_build/html/index.html
```

## 7. Debug from VS Code

Two routes, both with real breakpoints:

- **Dev Container (recommended).** Install the "Dev Containers" extension
  and run *Dev Containers: Reopen in Container*. VS Code now lives inside
  the image; pick a launch configuration (a good first one: **Hello
  DiffDelta**) and press F5.
- **Attach from outside.** `just debug scripts/hello_diffdelta.py`
  starts the file under a debug server and waits; attach with the
  **Attach to Docker (port 5678)** configuration. Path mappings translate
  container paths back to your checkout, so breakpoints land where you set
  them.

## 8. Regenerating generated things

Two kinds of generated files are pinned by the test suite, and both are
regenerated only on purpose:

```bash
just fixture                                                # the demo repos (gitignored)
docker compose run --rm dev python tools/regen_goldens.py   # tests/golden/ (committed)
```

The demo repos rebuild byte-identically — same commit ids on any machine —
which is what lets the docs quote real output. The golden files are
committed, reviewed artifacts: if regenerating changes them, the diff is the
review, and your commit message should say why they moved. Details in
[tools/README.md](tools/README.md).

## Troubleshooting

- **`just check-neo4j` fails.** Is the database actually running? Do the
  `.env` values match it? Remember the `localhost` wrinkle above — the
  rewrite only happens inside the container (`IN_CONTAINER=1`, which
  docker-compose sets).
- **The `neo4j`-marked tests skip.** That's the designed behavior with no
  reachable database; `just neo4j` starts one.
- **Permission trouble under `fixtures/`.** The demo repos are generated
  inside the container; `just fixture` wipes and rebuilds them cleanly.
