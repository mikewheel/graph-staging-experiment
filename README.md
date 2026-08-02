# Graph staging experiment

**The idea in one sentence:** keep your graph data as plain files in a git
repository, and turn `git diff` into your migration engine.

## What is this?

`graphstage` is a library that stages data from many sources into a graph
database (Neo4j first) by compiling **git history** into **reviewable,
oracle-verified openCypher migration plans**. Terraform's plan/apply
discipline; git as the state file; the full rebuild as the oracle.

The premise, in four steps:

1. You lay your graph data out on disk as small, human-readable files —
   "dehydrated" data, one YAML file per node.
2. Python manifest classes — versioned in the same repo, under `manifests/` —
   declare how files become graph data: a label predicate says which files a
   manifest matches, an identity strategy says what a node's key is (a field
   inside the file, or the file's path), and edge rules say which fields point
   at other nodes (those become edges).
3. When the files change, `git diff` tells us exactly what changed.
4. The compiler turns that diff into a plan — a set of Cypher statements —
   that applies only those changes to the live graph, under a
   compare-and-swap ledger so a stale plan physically cannot fire.

In other words: the graph database becomes a materialized view of a git
repository.

```
YAML data + Python rules, in git ──git diff──▶ compile ──▶ plan.json ──▶ apply ──▶ Neo4j
                                                              ▲
                                    the oracle: a from-scratch rebuild must
                                    equal the incremental result, every commit
```

The split matters: **YAML files are data** (one file = one node), **Python
files are rules**. Because the rules live in the same commit history as the
data, schema evolution and data evolution are one commit log — and the
compiler always reads the rules from the tree of the commit it compiles, never
your working directory.

What this buys you:

- **Declarative nodes and edges.** A manifest class says what its files mean;
  relationships come from fields inside files — declared rules
  (`team: analytics`) plus a convention layer that auto-hydrates path-like
  references (`mentor: people/alice.yaml`) when the target exists in the tree.
  There are no edge files to maintain.
- **Identity as policy.** Field-keyed or path-keyed is a declared choice with
  documented tradeoffs; conflicting proposals fail the compile loudly, and an
  in-place key edit compiles to a destroy+create with a loud warning — never a
  silent surprise.
- **The oracle invariant.** After every commit, applying the compiled diff to
  the previous state must equal wiping and rebuilding from the full tree.
  Every incremental shortcut is proven against that, in two identity regimes,
  in memory and against a live database. No expected graph is ever
  hand-written.
- **Reviewable migrations.** `gse plan` prints the changeset like a diff and
  writes a byte-deterministic `plan.json` with the Cypher inline. Two people
  compiling the same range get identical files.
- **Loud by default.** Unresolved references fail unless a rule says `defer`;
  deletes block unless a rule says `cascade`; duplicate keys and identity
  conflicts never resolve by coin flip; foreign edges make managed deletes
  fail (a free drift alarm). Quiet behavior is always an explicit, versioned
  line in a manifest.

## What exists today

The compiler exists and the whole contract is green. The three layers:

- **`graphstage/`** — the library: `materialize` (the oracle),
  `compile_delta` (the incremental compiler), the seven-op IR with five-phase
  design-time ordering, openCypher emission, byte-deterministic plans, and
  transactional apply with a compare-and-swap ledger.
  [graphstage/README.md](graphstage/README.md) is the module tour;
  [ARCHITECTURE.md](ARCHITECTURE.md) goes deep.
- **A fixture repo builder** that generates a small git repository whose
  commits each demonstrate one staging behavior, phases A–F, in two
  identity-regime variants with byte-reproducible SHAs. The commits are the
  test plan. ([tools/README.md](tools/README.md))
- **The test suite** — 172 tests. Green git-facts (`-m diff`, 29), the
  compiler contract (`-m compiler`, 142 of which 2 are strict xfail —
  including a regression suite born from an adversarial audit of the
  derived-view pass), and live-database apply tests (`-m neo4j`, 8; they
  **wipe the configured database** and skip politely when none is reachable).
  ([tests/README.md](tests/README.md))

The two expected xfails are fixture F2 — mass re-identification from a
one-line manifest edit. v0 refuses it loudly (`REIDENTIFICATION_UNSUPPORTED`,
a ratified decision, SPEC §0.1); the xfails pin the oracle-defined target
semantics and start failing the moment someone implements the real thing.

## Quick start

You need Docker and `make`. [SETUP.md](SETUP.md) has the full walkthrough.

```bash
make build        # build the dev image
make test         # run everything (DB tests skip if no Neo4j is configured)
make fixture      # build the demo repos under fixtures/ so you can browse them
make neo4j        # optional: start the bundled blank-slate Neo4j for apply tests
make hello        # print the raw DiffDeltas for every fixture commit
make shell        # a bash shell inside the container
```

Plan and apply, inside `make shell`:

```bash
cd fixtures/people-and-teams
python -m graphstage plan <from_sha> <to_sha> --repo . --out plan.json
python -m graphstage apply --init <from_sha> --repo .    # cold start
python -m graphstage apply plan.json                     # CAS + transaction
```

## The fixture repo: six phases, one behavior per commit

The demo repository (`make fixture`, then `fixtures/people-and-teams`) holds a
tiny org chart. YAML files are the data; Python classes under `manifests/` are
the rules:

```
manifests/
  people.py        # label Person — matches files under people/ OR with an 'email' field;
                   #   proposes FieldIdentity("id"); declares team -> MEMBER_OF -> teams
  teams.py         # label Team — matches files under teams/; on_delete policy lives here
  employees.py     # label Employee — matches files with 'employee_no'; STACKS with Person
people/*.yaml      # data: alice, bob, carol, dave, erin, frank...
teams/*.yaml       # data: analytics, mna
```

Two reference styles appear inside the data, on purpose. `team: analytics` is
a **key** reference — meaningful only because an `EdgeRule` in `people.py`
says so. `mentor: people/alice.yaml` is a **path** string — picked up by the
auto-hydration convention layer only because it resolves to a real file in the
same tree.

The commit sequence is the actual test plan. Linear history on `main`, phases
A–F, one behavior per commit:

| Commit | What changes | What it proves |
|---|---|---|
| A0 | manifests only, no data | The base case: an empty graph — and that rules are loaded from the commit's own tree. |
| A1 | add alice + analytics | Adds, and edge stitching — alice's file names her team; no edge file exists anywhere. |
| A2 | add bob, whose team `mna` doesn't exist yet | The dangling reference. `on_missing: defer` means bob's node lands and the edge waits, as a *visible* pending obligation. |
| A3 | add teams/mna.yaml | The pending edge materializes — although the diff only mentions the team file. The first commutation-forcer. |
| A4 | change alice's name | A property update touches no edges. |
| B1 | rename bob.yaml → robert.yaml, same `id` inside | FieldIdentity: the graph doesn't move (an empty plan). PathIdentity: delete + create. Identity is a declared policy; the regimes differ *by design*. |
| B2 | alice's `id` changes *in place*, same file | **The trap.** Git says "modified"; under FieldIdentity a node dies and another is born — with a loud warning. Under PathIdentity it's a plain update. |
| C1 | add carol, whose `mentor:` names alice's file | Auto-hydration: a path that resolves becomes a `MENTOR` edge. Zero configuration. |
| C2 | add dave, whose `buddy:` names a file that doesn't exist | No edge, no pending obligation — the string stays inert. The compiler doesn't gamble on guesses. |
| C3 | add erin | Dave's `BUDDY` edge appears, though dave's file isn't in the diff. The second commutation-forcer — what makes existence-gating honest. |
| C4 | carol's mentor moves to robert's file | A reference update is edge churn: one auto-edge deleted, one created. |
| D1 | add frank, who has `email` *and* `employee_no` | One node, labels `:Person:Employee` stacked; the two identity proposals agree, so the compile stays silent. |
| D2 | frank loses `employee_no` | The `:Employee` label comes off the existing node — and the prop removal is what forces `SetProps.unset`. Labels are adjectives, not tattoos. |
| E1 | delete teams/analytics.yaml | The cascade decision: `on_delete: cascade` removes the node and edges into it; members remain. |
| F1 | add manifests/contractors.py — zero data files change | Manifest evolution: full-refresh mode recomputes from the tree but emits a minimal delta — two `:Contractor` labels, for people whose `agency` fields predate the rule. |
| F2 | people.py switches identity to `FieldIdentity("email")` | Mass re-identification of a whole dataset from a one-line schema diff. v0 refuses loudly; the target semantics are pinned as strict xfail. |

And side branches for behaviors that don't fit on the main line:

| Branch | What it stages | Why |
|---|---|---|
| `b3-conflict` | grace matches People (`FieldIdentity("id")`) *and* a probe manifest proposing `FieldIdentity("email")` — keys differ | The unanimity rule: conflicting identity proposals fail the compile, naming the file and both strategies. Never a coin flip. |
| `b3-agree` | same two files, but the probe proposes `FieldIdentity("id")` too | Agreement is the common case and must compile in silence. Same delta shapes as `b3-conflict` — the difference is one line of rule content. |
| `e2-block` | flip teams to `on_delete: block`, then delete analytics | The same delete delta as E1, but compiling it must *fail*, listing the dependent edges. A failing compile is a feature. |
| `b4-duplicate-key` | add ivan, whose `id: bob` collides with robert's | One global key namespace: two DIFFERENT files, one key → `DUPLICATE_KEY` naming both files and both strategies (under FieldIdentity; the PathIdentity variant compiles clean — paths are tree-unique). Ratified in SPEC §0.1. |

**The identity-regime variants.** Phase B runs twice. `make fixture` builds
both: in the default variant `people.py` proposes `FieldIdentity("id")`; in
the second it proposes nothing, so people fall to the repo-wide default,
`PathIdentity`. Both variants stage the same commit plan, and at every commit
the only blob that differs is `manifests/people.py` (a green test pins this).
Expected outcomes for B1/B2 differ between regimes on purpose — the
comparison table is executable (`test_b1_*` / `test_b2_*`, both regimes).

## How the fixture commits are staged

Every commit is declared in
[tests/support/fixture_repo.py](tests/support/fixture_repo.py) as a **complete
snapshot of the file tree**. The builder turns each snapshot into a git tree
and commits it — no working directory, no `git add`. We never tell git "this
was a rename"; git *derives* deltas by comparing trees, exactly as it will for
real data drops. Fixed author and timestamps make the SHAs byte-reproducible
on any machine (a green test pins them). Never edit `fixtures/` by hand — it's
generated and gitignored; edit the builder and rerun `make fixture`.

Because the builds are deterministic, `git log --oneline --graph --all` in the
generated repo shows precisely this, same SHAs and all:

```
* b11d59d b4: ivan claims id bob — two files, one key under FieldIdentity
| * 1782eae e2-block 2/2: delete analytics — compile must refuse
| * 247ca62 e2-block 1/2: switch teams to on_delete: block
| | * c5379bd b3-agree: grace matches two manifests that agree on identity
| |/
|/|
| | * 0f9d557 b3-conflict: grace matches two manifests that disagree on identity
| |/
|/|
| | * 9b3dd74 F2: people.py switches identity to email — mass re-identification
| | * 41aa24c F1: add manifests/contractors.py — schema change, zero data files
| | * 3577758 E1: delete teams/analytics.yaml — cascade
| |/
| * 2e0a503 D2: frank loses employee_no — a label comes off
| * 678ac64 D1: frank has email and employee_no — labels stack
| * 6187f86 C4: carol's mentor moves to people/robert.yaml — edge churn
| * 4b56006 C3: add erin — dave's auto-edge can now land
| * b43cf94 C2: dave's buddy names a file that does not exist
| * 1957588 C1: carol's mentor names people/alice.yaml — an auto-edge
|/
* 88480e1 B2: alice's id becomes alicia in place — the identity trap
* a556a6c B1: rename bob.yaml to robert.yaml, same id inside
* 747d650 A4: change alice's name — a property update, nothing else
* f944a7f A3: add teams/mna.yaml — the pending edge can now land
* 773115c A2: add bob, whose team mna does not exist yet
* 6ca9758 A1: add alice and analytics — two nodes, one declared edge
* f678f65 A0: manifests only — empty graph
```

## Connecting to a database

Compiling and planning are pure git-and-Python. To apply plans (and run the
`neo4j`-marked tests, which **wipe the database**), either start the bundled
blank-slate instance with `make neo4j`, or point `.env` at your own dedicated
instance — see [SETUP.md](SETUP.md). Inside the container, `localhost` is
rewritten to `host.docker.internal` automatically; `make check-neo4j` proves
the path works.

## Repo layout

```
SPEC.md                      the normative spec (v2)
ARCHITECTURE.md              system design, data structures, tradeoffs, roadmap
SETUP.md                     from git clone to green tests and an applied plan
graphstage/                  the library (see graphstage/README.md)
tests/                       four kinds of truth (see tests/README.md)
  support/fixture_repo.py    the commit stager — every test-case commit lives here
  golden/                    serialized plans: IR + Cypher, pinned to the byte
tools/                       fixture + golden regenerators (see tools/README.md)
scripts/                     hello_diffdelta.py, check_neo4j.py (see scripts/README.md)
notebooks/                   the DiffDelta guided tour, with outputs
Dockerfile, docker-compose.yml, Makefile, requirements.txt, pyproject.toml
```

## Design questions, answered by tests

The questions this repo set out to answer are now assertions:

- Where do **deferred edges** live? Nowhere — the pending index and the
  reverse candidate index are derived views over state + manifests, recomputed
  per compile (A3, C3). State can't drift from bookkeeping it doesn't keep.
- What is "context" rather than "delta"? The **rules at the target commit**
  (e2-block: same delta, different law) and the **previous state** (the ledger
  is authoritative for old props).
- How do you notice an in-place key change? **Old-key resolution**: identity
  runs on the old content of every M/D file — delta files only, so it stays
  cheap (B1/B2).
- Is a migration a transaction? Yes — CAS on the ledger plus statements,
  committed together or not at all; and compile-time failures (b3-conflict,
  e2-block, b4) never touch the database at all.
- Is full refresh a different compiler? No — it's `materialize` (the oracle
  itself) plus the keyed differ, emitting a minimal delta (F1).
- The streaming story? Batch and streaming both reduce to "a sequence of tree
  states" — a stream source is just a producer of (old_ref, new_ref) pairs.
