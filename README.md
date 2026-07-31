# Graph staging experiment

**The idea in one sentence:** keep your graph data as plain files in a git repository, and turn `git diff` into your migration engine.

## What is this?

This repo is a design experiment for a reusable library that stages data from many different sources into a graph database (Neo4j first). The working name for the library is `graphstage`. That name is provisional.

The core premise, in four steps:

1. You lay your graph data out on disk as small, human-readable files — "dehydrated" data, one YAML file per node.
2. A manifest file declares how files become graph data: which folder holds which kind of node, which field inside a file is its identity, and which fields point at other nodes (those become edges).
3. When the files change, `git diff` tells us exactly what changed.
4. A compiler turns that diff into a set of Cypher queries — a migration — that applies only those changes to the live graph.

In other words: the graph database becomes a materialized view of a git repository.

```
YAML files in git ──git diff──▶ changed files ──compile──▶ Cypher migration ──apply──▶ Neo4j
```

What this buys you, all on top of tools that are already battle-tested:

- **Declarative nodes.** The manifest says what each file means. Adding a whole new dataset means adding manifest lines, not writing staging code.
- **Declarative edges.** Relationships come from fields inside files (`team: analytics`) and from where files sit in the tree. There are no edge files to maintain.
- **Auditability.** The git history *is* the load history. `git log` answers "who changed the graph, when, and why."
- **Transparency.** Every graph change is reviewable as an ordinary diff before it ships.
- **Incremental updates from day one.** No full reloads, no hand-rolled delta logic. Batch and streaming loads both reduce to "apply this diff."

## What exists today — and what deliberately doesn't

This is the exploration phase. **There is no compiler yet.** Everything here exists so we can study the raw material first: the `DiffDelta` objects that pygit2 produces when you diff two commits.

What's in the box:

- A Docker dev environment: latest Python, pygit2, the Neo4j driver, Jupyter.
- A **fixture repo builder** that generates a small git repository whose commits each demonstrate one staging behavior (adds, dangling references, renames, cascading deletes, and one trap). The test suite, the demo script, and the notebook all study this repo.
- A **green test suite** (`pytest -m diff`) that pins down what git actually reports for each of those commits. These pass today. They are facts, not goals.
- A **red test suite** (`pytest -m compiler`) that states what the compiler must eventually do. These fail today, on purpose. They are the design contract.
- A script (`scripts/hello_diffdelta.py`) and a notebook (`notebooks/explore_diffdeltas.ipynb`) for inspecting DiffDeltas by hand, plus VS Code configurations for stepping through with a real debugger.

## Quick start

You need Docker Desktop running, and a `.env` file (copy `.env.example` and fill in your local Neo4j details). Then:

```bash
make build        # build the dev image
make test         # run everything: green facts pass, red contract fails (by design)
make hello        # print the DiffDeltas for every fixture commit
make fixture      # build the demo repo at fixtures/people-and-teams so you can browse it
make notebook     # Jupyter Lab at http://localhost:8888 (token: graphstage)
make check-neo4j  # confirm the container can reach your local Neo4j
make shell        # a bash shell inside the container
```

`make help` lists everything.

## Debugging from VS Code

There are two routes. Both give you breakpoints, stack traces, variable inspection, and the debug console.

**Route 1 — Dev Container (recommended).** Install the "Dev Containers" extension. Open this folder and run **Dev Containers: Reopen in Container** from the command palette. VS Code now lives inside the Docker image. Set a breakpoint (a good first one: the delta loop in `scripts/hello_diffdelta.py`), open Run and Debug, pick **Hello DiffDelta**, and press F5. The Jupyter extension runs the notebook on the container's kernel, too.

**Route 2 — attach from outside.** If you'd rather keep VS Code on your machine:

```bash
make debug FILE=scripts/hello_diffdelta.py
```

The container starts, listens on port 5678, and waits. In VS Code, pick **Attach to Docker (port 5678)** and press F5. Path mappings in `.vscode/launch.json` translate container paths back to your local files, so breakpoints land where you set them.

## Connecting to your local Neo4j

Your credentials live in `.env` (gitignored) as `LOCAL_NEO4J_USER`, `LOCAL_NEO4J_PASSWORD`, and `LOCAL_NEO4J_URI`. One wrinkle worth knowing: inside a container, `localhost` means the container itself, not your machine. The helper in `tests/support/neo4j_env.py` notices when it's running inside Docker and rewrites the URI host to `host.docker.internal`, which Docker points back at your machine. `make check-neo4j` proves the whole path works.

Nothing writes to your database today. The red tests describe a future that will (the oracle wipes and rebuilds the graph), which is why this project wants a dedicated, blank-slate instance.

## The fixture repo: nine commits, one behavior each

The demo repository (`make fixture`, then look in `fixtures/people-and-teams`) holds a tiny org chart: people and teams, one YAML file per node, plus a manifest that declares how files become graph data:

```
manifest.yaml
people/alice.yaml    # id: alice, name, team: analytics
people/bob.yaml      # id: bob, team: mna
teams/analytics.yaml # id: analytics
teams/mna.yaml       # id: mna
```

The commit sequence is the actual test plan. Linear history on `main`, one behavior per commit:

| Commit | What changes | What it proves |
|---|---|---|
| C0 | manifest only | The base case: an empty graph. |
| C1 | add alice + analytics | Adds, and edge stitching — alice's file names her team; no edge file exists anywhere. |
| C2 | add bob, whose team `mna` doesn't exist yet | The dangling reference. `on_missing: defer` means bob's node lands and the edge waits. This is the out-of-order-arrival story. |
| C3 | add teams/mna.yaml | The pending edge from C2 materializes — although the diff only mentions the team file. Catches naive implementations. |
| C4 | change alice's name | A property update touches no edges. |
| C5 | rename bob.yaml → robert.yaml, same `id` inside | Git sees a rename; the graph sees nothing. Identity belongs to the key field, not the filename. |
| C6 | alice's team: analytics → mna | A reference update is edge churn: one edge deleted, one created. |
| C7 | delete teams/analytics.yaml | The cascade decision: `on_delete: cascade` removes the node and edges into it. |
| C8 | bob's `id` changes *in place*, same file | **The trap.** Git says "modified"; semantically it's delete + create. Path-keyed implementations silently corrupt here. |

And a few side branches for behaviors that don't fit on the main line:

| Branch | What it stages | Why |
|---|---|---|
| `c7-block` | flip teams to `on_delete: block`, then delete analytics | The same delete delta as C7, but compiling it must *fail*. A failing compile is a feature. |
| `extras/mixed-commit` | add carol + edit alice + rename a team file, in one commit | Real commits touch many files at once; behaviors must compose. |
| `extras/key-collision` | a second file claims `id: alice` | Two files, one identity — compile must refuse. |
| `extras/invalid-yaml` | a file that won't parse | Broken input fails the compile before anything touches the graph. |
| `extras/unmatched-file` | add docs/notes.md | Files outside the manifest's globs are not graph data. The migration is empty. |

## How the fixture commits are staged

This matters enough to spell out, because the commits *are* the test cases.

Every commit is declared in [tests/support/fixture_repo.py](tests/support/fixture_repo.py) as a **complete snapshot of the file tree** — a plain Python dict mapping file paths to file contents. The builder turns each snapshot into a git tree and commits it, one snapshot per commit, parents wired up explicitly. We never tell git "this was a rename" or "this file was deleted" — git *derives* that by comparing trees, exactly the way it will derive diffs from real data drops later. What we stage is states; what git gives back is deltas. That's the whole thesis in miniature.

Three details worth knowing:

- **No working directory, no `git add`.** Commits are built straight from in-memory trees (pygit2's `TreeBuilder`). The files you see after `make fixture` come from a single checkout done at the end, purely so you can browse.
- **The commit ids are reproducible.** Author, email, and timestamps are fixed constants, so rebuilding produces byte-identical commits — same SHAs on any machine, any day. A green test pins this.
- **Never edit `fixtures/` by hand.** It's generated and gitignored. Edit the builder and rerun `make fixture`.

To browse the story:

```bash
make fixture
cd fixtures/people-and-teams
git log --oneline --graph --all
git show C5_SHA        # for example: the rename commit
```

## The two test suites

**Green — facts (`pytest -m diff`).** These pin down what pygit2 reports for every fixture commit: which deltas appear, their status letters, what rename detection (`diff.find_similar()`) changes, and — most importantly — what git *cannot* see. Example: C4 (a name change), C6 (an edge move), and C8 (an identity change) are all just "one modified file" to git. Everything that makes them different lives in file content. That boundary line is where the compiler's job begins, and the green suite draws it precisely.

**Red — the contract (`pytest -m compiler`).** Every red test fails today with `ModuleNotFoundError: graphstage`, because the first line of each test imports the library that doesn't exist. Each docstring states one behavior the compiler must have, in plain language. The heart of the suite is the **oracle**: for any commit, wiping the database and loading the full tree from scratch must produce exactly the same graph as incrementally applying each compiled diff up to that commit. So we never hand-write an expected graph — we only hand-write fixture files, and the oracle does the judging. `tests/support/graph_snapshot.py` is the measuring instrument.

When implementation starts, the red suite is the to-do list, and progress is literally red turning green.

## Repo layout

```
manifest-less so far — the library doesn't exist yet. What does:
.devcontainer/        VS Code "Reopen in Container" definition
.vscode/              launch configs (debug), test integration, extension picks
notebooks/            explore_diffdeltas.ipynb — the guided tour, with outputs
scripts/              hello_diffdelta.py (the debug target), check_neo4j.py
tests/
  support/            fixture_repo.py (the commit stager), neo4j_env.py, graph_snapshot.py
  test_diff_layer.py  green: what git actually reports
  test_compiler_contract.py  red: what the compiler must do
Dockerfile, docker-compose.yml, Makefile, requirements.txt
```

## Questions the red tests are asking

Good whiteboard prompts, straight from the failing cases:

- Where do **deferred edges** live while their target doesn't exist — in the graph as properties, in a sidecar store, or recomputed from the tree every time?
- The compiler needs the **manifest as of the target commit** (see the `c7-block` branch: same delta, different policy). What else is "context" rather than "delta"?
- C8 proves node identity is `(dataset, key value)`, never the file path. What's the cheapest way to notice an in-place key change — always parse both sides of every modified file?
- Is a migration a **transaction**? (The invalid-YAML and key-collision cases say compile-time failures must leave the graph untouched.)
- What does the **streaming story** (Flink someday) share with the batch story? Both should reduce to "a sequence of tree states."
