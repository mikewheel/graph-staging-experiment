# Graph staging experiment

**The idea in one sentence:** keep your graph data as plain files in a git repository, and turn `git diff` into your migration engine.

## What is this?

This repo is a design experiment for a reusable library that stages data from many different sources into a graph database (Neo4j first). The working name for the library is `graphstage`. That name is provisional.

The core premise, in four steps:

1. You lay your graph data out on disk as small, human-readable files — "dehydrated" data, one YAML file per node.
2. Python manifest classes — versioned in the same repo, under `manifests/` — declare how files become graph data: a label predicate says which files a manifest matches, an identity strategy says what a node's key is (a field inside the file, or the file's path), and edge rules say which fields point at other nodes (those become edges).
3. When the files change, `git diff` tells us exactly what changed.
4. A compiler turns that diff into a set of Cypher queries — a migration — that applies only those changes to the live graph.

In other words: the graph database becomes a materialized view of a git repository.

```
YAML data + Python rules, in git ──git diff──▶ changed files ──compile──▶ Cypher migration ──apply──▶ Neo4j
```

The split matters: **YAML files are data** (one file = one node), **Python files are rules**. Because the rules are classes, they compose by the strategy pattern — a manifest carries up to three strategies (label predicate, identity, edge rules), every one a pure function of one git tree. And because the rules live in the same commit history as the data, schema evolution and data evolution are one commit log.

What this buys you, all on top of tools that are already battle-tested:

- **Declarative nodes.** A manifest class says what its files mean. Adding a whole new dataset means adding a small class, not writing staging code.
- **Declarative edges.** Relationships come from fields inside files — declared rules (`team: analytics`) plus a convention layer that auto-hydrates path-like references (`mentor: people/alice.yaml`) when the target exists. There are no edge files to maintain.
- **Identity as policy.** Whether a node is keyed by a field or by its path is a declared choice with documented tradeoffs, not an accident of implementation. Conflicting proposals fail the compile loudly.
- **Auditability.** The git history *is* the load history — for the schema too. `git log` answers "who changed the graph, when, and why."
- **Transparency.** Every graph change is reviewable as an ordinary diff before it ships.
- **Incremental updates from day one.** No full reloads, no hand-rolled delta logic. Batch and streaming loads both reduce to "apply this diff."

## What exists today — and what deliberately doesn't

This is the exploration phase. **There is no compiler yet.** Everything here exists so we can study the raw material first: the `DiffDelta` objects that pygit2 produces when you diff two commits.

What's in the box:

- A Docker dev environment: latest Python, pygit2, the Neo4j driver, Jupyter.
- A **fixture repo builder** that generates a small git repository whose commits each demonstrate one staging behavior, organized as phases A–F: adds and edge stitching, identity regimes, auto-hydrated edges, label stacking, delete policy, and manifest evolution. The test suite, the demo script, and the notebook all study this repo.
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

`make help` lists everything. Right now, `make test` should end with exactly:

```
======================== 40 failed, 29 passed ========================
```

The 29 passing are the green suite (facts about git) plus the Neo4j round-trip. The 40 failing are the red suite, every one with `ModuleNotFoundError: No module named 'graphstage'` — the library that doesn't exist yet. When that line changes, it should be because red is turning green.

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

## The fixture repo: six phases, one behavior per commit

The demo repository (`make fixture`, then look in `fixtures/people-and-teams`) holds a tiny org chart. YAML files are the data, one node per file; Python classes under `manifests/` are the rules:

```
manifests/
  people.py        # label Person — matches files under people/ OR with an 'email' field;
                   #   proposes FieldIdentity("id"); declares team -> MEMBER_OF -> teams
  teams.py         # label Team — matches files under teams/; on_delete policy lives here
  employees.py     # label Employee — matches files with 'employee_no'; STACKS with Person
people/*.yaml      # data: alice, bob, carol, dave, erin, frank...
teams/*.yaml       # data: analytics, mna
```

Two reference styles appear inside the data, on purpose. `team: analytics` is a **key** reference — meaningful only because an `EdgeRule` in `people.py` says so. `mentor: people/alice.yaml` is a **path** string — picked up by the auto-hydration convention layer only because it resolves to a real file in the same tree.

The commit sequence is the actual test plan. Linear history on `main`, phases A–F, one behavior per commit:

| Commit | What changes | What it proves |
|---|---|---|
| A0 | manifests only, no data | The base case: an empty graph — and that rules are loaded from the commit's own tree. |
| A1 | add alice + analytics | Adds, and edge stitching — alice's file names her team; no edge file exists anywhere. |
| A2 | add bob, whose team `mna` doesn't exist yet | The dangling reference. `on_missing: defer` means bob's node lands and the edge waits, as a *visible* pending obligation. |
| A3 | add teams/mna.yaml | The pending edge materializes — although the diff only mentions the team file. The first commutation-forcer. |
| A4 | change alice's name | A property update touches no edges. |
| B1 | rename bob.yaml → robert.yaml, same `id` inside | FieldIdentity: the graph doesn't move. PathIdentity: delete + create. Identity is a declared policy; the regimes differ *by design*. |
| B2 | alice's `id` changes *in place*, same file | **The trap.** Git says "modified"; under FieldIdentity a node dies and another is born — with a loud warning. Under PathIdentity it's a plain update. |
| C1 | add carol, whose `mentor:` names alice's file | Auto-hydration: a path that resolves becomes a `MENTOR` edge. Zero configuration. |
| C2 | add dave, whose `buddy:` names a file that doesn't exist | No edge, no pending obligation — the string stays inert. The compiler doesn't gamble on guesses. |
| C3 | add erin | Dave's `BUDDY` edge appears, though dave's file isn't in the diff. The second commutation-forcer — what makes existence-gating honest. |
| C4 | carol's mentor moves to robert's file | A reference update is edge churn: one auto-edge deleted, one created. |
| D1 | add frank, who has `email` *and* `employee_no` | One node, labels `:Person:Employee` stacked; the two identity proposals agree, so the compile stays silent. |
| D2 | frank loses `employee_no` | The `:Employee` label comes off the existing node. Labels are adjectives, not tattoos. |
| E1 | delete teams/analytics.yaml | The cascade decision: `on_delete: cascade` removes the node and edges into it; members remain. |
| F1 | add manifests/contractors.py — zero data files change | Manifest evolution: full-refresh mode recomputes from the tree but emits a minimal delta — two `:Contractor` labels, for people whose `agency` fields predate the rule. |
| F2 | people.py switches identity to `FieldIdentity("email")` | Mass re-identification of a whole dataset from a one-line schema diff. The stretch goal — naming the trap is worth nearly as much as passing it. |

And a few side branches for behaviors that don't fit on the main line:

| Branch | What it stages | Why |
|---|---|---|
| `b3-conflict` | grace matches People (`FieldIdentity("id")`) *and* a probe manifest proposing `FieldIdentity("email")` — keys differ | The unanimity rule: conflicting identity proposals must fail the compile, naming the file and both strategies. Never a coin flip. |
| `b3-agree` | same two files, but the probe proposes `FieldIdentity("id")` too | Agreement is the common case and must compile in silence. Same delta shapes as `b3-conflict` — the difference is one line of rule content. |
| `e2-block` | flip teams to `on_delete: block`, then delete analytics | The same delete delta as E1, but compiling it must *fail*, listing the dependent edges. A failing compile is a feature. |

**The identity-regime variants.** Phase B runs twice. `build_fixture_repo` takes a knob: in the default variant `people.py` proposes `FieldIdentity("id")`; in the second variant it proposes nothing, so people fall to the repo-wide default, `PathIdentity`. Both variants stage the same commit plan, and at every commit the only blob that differs is `manifests/people.py` (a green test pins this). Expected graph outcomes for B1/B2 differ between regimes on purpose — the comparison table is the artifact.

## How the fixture commits are staged

This matters enough to spell out, because the commits *are* the test cases.

Every commit is declared in [tests/support/fixture_repo.py](tests/support/fixture_repo.py) as a **complete snapshot of the file tree** — a plain Python dict mapping file paths to file contents. The builder turns each snapshot into a git tree and commits it, one snapshot per commit, parents wired up explicitly. We never tell git "this was a rename" or "this file was deleted" — git *derives* that by comparing trees, exactly the way it will derive diffs from real data drops later. What we stage is states; what git gives back is deltas. That's the whole thesis in miniature.

Three details worth knowing:

- **No working directory, no `git add`.** Commits are built straight from in-memory trees (pygit2's `TreeBuilder`). The files you see after `make fixture` come from a single checkout done at the end, purely so you can browse.
- **The commit ids are reproducible.** Author, email, and timestamps are fixed constants, so rebuilding produces byte-identical commits — same SHAs on any machine, any day, in both identity-regime variants. A green test pins this.
- **Never edit `fixtures/` by hand.** It's generated and gitignored. Edit the builder and rerun `make fixture`.

To browse the story:

```bash
make fixture
cd fixtures/people-and-teams
git log --oneline --graph --all
```

Because the builds are deterministic, you will see precisely this — same SHAs and all:

```
* 1782eae e2-block 2/2: delete analytics — compile must refuse
* 247ca62 e2-block 1/2: switch teams to on_delete: block
| * c5379bd b3-agree: grace matches two manifests that agree on identity
| | * 0f9d557 b3-conflict: grace matches two manifests that disagree on identity
| |/  
| | * 9b3dd74 F2: people.py switches identity to email — mass re-identification
| | * 41aa24c F1: add manifests/contractors.py — schema change, zero data files
| | * 3577758 E1: delete teams/analytics.yaml — cascade
| |/  
|/|   
* | 2e0a503 D2: frank loses employee_no — a label comes off
* | 678ac64 D1: frank has email and employee_no — labels stack
* | 6187f86 C4: carol's mentor moves to people/robert.yaml — edge churn
* | 4b56006 C3: add erin — dave's auto-edge can now land
* | b43cf94 C2: dave's buddy names a file that does not exist
* | 1957588 C1: carol's mentor names people/alice.yaml — an auto-edge
|/  
* 88480e1 B2: alice's id becomes alicia in place — the identity trap
* a556a6c B1: rename bob.yaml to robert.yaml, same id inside
* 747d650 A4: change alice's name — a property update, nothing else
* f944a7f A3: add teams/mna.yaml — the pending edge can now land
* 773115c A2: add bob, whose team mna does not exist yet
* 6ca9758 A1: add alice and analytics — two nodes, one declared edge
* f678f65 A0: manifests only — empty graph
```

And here is what the diff layer hands us for B1, the rename commit (from `make hello`):

```
a556a6c  B1: rename bob.yaml to robert.yaml, same id inside
    D  DELETED    similarity=0    old=people/bob.yaml (5ee01cc)  new=people/bob.yaml (0000000)
    A  ADDED      similarity=0    old=people/robert.yaml (0000000)  new=people/robert.yaml (5ee01cc)
    ...but after diff.find_similar() — rename detection:
    R  RENAMED    similarity=100  old=people/bob.yaml (5ee01cc)  new=people/robert.yaml (5ee01cc)
```

Renames don't exist until you ask for them: git stores states, and everything else is derived. That's the raw material the compiler gets to work with.

## The two test suites

**Green — facts (`pytest -m diff`, 28 tests, all passing).** These pin down what pygit2 reports for every fixture commit: which deltas appear, their status letters, what rename detection (`diff.find_similar()`) changes, and — most importantly — what git *cannot* see. Example: A4 (a name change), B2 (an identity change), C4 (an edge move), and D2 (a label change) are all just "one modified file" to git. Everything that makes them different lives in file content. That boundary line is where the compiler's job begins, and the green suite draws it precisely. The suite also pins the v2 split itself: every manifest blob ever staged is syntactically valid Python, the two regime variants differ in exactly one blob, and the `b3-*` branches are indistinguishable by delta shape. (A 29th green test, marked `neo4j`, round-trips against your local database and skips politely when it's down.)

**Red — the contract (`pytest -m compiler`, 40 tests, all failing on purpose).** Every red test fails today with `ModuleNotFoundError: graphstage`, because the first line of each test imports the library that doesn't exist. Each docstring states one behavior the compiler must have, in plain language — phase by phase, A through F. The heart of the suite is the **oracle**: for any commit, wiping the database and loading the full tree from scratch must produce exactly the same graph as incrementally applying each compiled diff up to that commit — sixteen main-line commits in the default regime, plus the Phase B commits again in the PathIdentity regime. So we never hand-write an expected graph — we only hand-write fixture files, and the oracle does the judging. `tests/support/graph_snapshot.py` is the measuring instrument.

When implementation starts, the red suite is the to-do list, and progress is literally red turning green. If the week collapses, Phase A alone is the POC floor; each later phase is independently demoable.

## Repo layout

There is no library code yet — that's the point of this phase. What there is:

```
.devcontainer/               VS Code "Reopen in Container" definition
.vscode/                     launch configs (debugging), test integration, extension picks
notebooks/
  explore_diffdeltas.ipynb   the guided tour, committed with its outputs
scripts/
  hello_diffdelta.py         the first debug target
  check_neo4j.py             connectivity proof
tests/
  support/
    fixture_repo.py          the commit stager — every test-case commit is declared here
    neo4j_env.py             .env reader + Docker host rewrite
    graph_snapshot.py        whole-graph snapshots, for the future oracle
  test_diff_layer.py         green: what git actually reports
  test_neo4j_connectivity.py green: the database is reachable
  test_compiler_contract.py  red: what the compiler must do
Dockerfile, docker-compose.yml, Makefile, requirements.txt, pyproject.toml
```

## Questions the red tests are asking

Good whiteboard prompts, straight from the failing cases:

- Where do **deferred edges** live while their target doesn't exist — in the graph as properties, in a sidecar store, or recomputed from the tree every time? And where does auto-hydration's **reverse index of unresolved candidates** (C3) live — same place, or somewhere else, since it explicitly carries no obligation?
- The compiler needs the **rules as of the target commit** (the `e2-block` branch: same delta, different law; F1/F2: the rules *are* the diff). That means loading and executing Python manifest classes from a git tree, never the working directory. What else is "context" rather than "delta"?
- B2 proves node identity is a declared strategy's output, never the file path by accident. What's the cheapest way to notice an in-place key change — always parse both sides of every modified file?
- Is a migration a **transaction**? (The `b3-conflict` and `e2-block` cases say compile-time failures must leave the graph untouched.)
- F1's **full-refresh mode** recomputes wholesale but must emit a minimal delta. Is refresh a different compiler, or the same compiler pointed at a synthetic "everything changed" diff?
- What does the **streaming story** (Flink someday) share with the batch story? Both should reduce to "a sequence of tree states."
