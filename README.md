# graphstage

**Keep your graph data as plain text files in a git repository. Let git
history drive your graph database.**

`graphstage` is a compiler. It reads the difference between two commits of a
repository full of small YAML files, and produces a *migration plan* — the
exact set of graph-database changes (in openCypher, Neo4j's query language)
that brings the database in line with the new commit. You review the plan
like you'd review a diff, then apply it. That's the whole loop:

```
YAML data + Python rules, in git ──git diff──▶ compile ──▶ plan.json ──▶ apply ──▶ Neo4j
```

If you have used Terraform: it's that workflow, for graph data. Git is the
source of truth, the plan is the reviewable artifact, and applying is
transactional. If you haven't used Terraform: the point is that **nobody
writes migration scripts.** You edit data files, commit, and the tool works
out what changed and what to do about it.

## The idea in one example

One file is one node. Here is a person:

```yaml
# people/alice.yaml
id: alice
name: Alice Nguyen
email: alice@acme.example
team: analytics
```

Files say *what*; small Python classes called **manifests** — versioned in
the same repository, under `manifests/` — say *what it means*:

```python
# manifests/people.py
class People(NodeManifest):
    label = "Person"                      # files I match become :Person nodes
    identity = FieldIdentity("id")        # a node's key is its `id` field
    edges = [EdgeRule(field="team", type="MEMBER_OF",
                      target="teams", on_missing="defer")]

    def matches(self, ctx):
        return ctx.path.startswith("people/") or "email" in ctx.data()
```

Three declarations, three questions answered: which files are mine
(`matches`), what is a node's identity (`identity`), and which fields point
at other nodes (`edges` — alice's `team: analytics` line becomes a
`MEMBER_OF` relationship; there is no separate "edges file" to maintain).

Now commit alice and her team, and ask for a plan. This is real output:

```
$ gse plan f678f65 6ca9758
Plan: f678f65 -> 6ca9758
Phase 1 — create nodes:
  + (alice :Person) props: email, id, name, team
  + (analytics :Team) props: id, name
Phase 3 — create edges:
  + (alice)-[MEMBER_OF]->(analytics)
Summary: 3 op(s), 0 pending, 0 warning(s), 0 error(s)
```

Rename a file? Nothing happens to the graph — identity lives in the `id`
field, not the filename, because the manifest said so. Change a reference?
The plan is exactly one edge deleted and one created. Delete a team that
still has members, under a manifest that forbids it? **The compile refuses,**
and tells you why — again, real output:

```
Errors (plan is UNAPPLIABLE):
  x BLOCKED_DELETE analytics: teams/analytics.yaml: on_delete=block refuses
    the delete; dependent edges: (alicia)-[MEMBER_OF]->(analytics)
```

A failing compile is a feature. Nothing has touched the database yet.

## Why you might want this

- **Every graph change is reviewable.** A plan is a small, deterministic,
  human-readable artifact. Two people compiling the same commits get
  byte-identical files.
- **The git history *is* the load history.** `git log` answers who changed
  the graph, when, and why — for the schema too, because the rules live in
  the same commits as the data.
- **Incremental from day one.** No full reloads and no hand-rolled delta
  logic; batch and streaming both reduce to "apply what changed between two
  trees."
- **Nothing quiet ever goes wrong.** Unresolved references, ambiguous
  identities, duplicate keys, and destructive deletes all stop the compile
  with an error that names the files involved. Quieter behavior (defer the
  edge, cascade the delete) is always an explicit, versioned line in a
  manifest.
- **It is provably correct — in a specific, checkable sense.** After every
  commit of the test story, rebuilding the whole graph from scratch and
  updating it incrementally must produce *identical* results. That check —
  we call it **the oracle** — runs after all 16 story commits, in two
  identity configurations, in memory and against a live Neo4j. No expected
  result in the test suite is ever written by hand.

## Try it in five minutes

You need Docker and [`just`](https://just.systems). [SETUP.md](SETUP.md) is the full walkthrough;
the short version:

```bash
just build          # build the dev container
just test           # everything green (172 tests; 2 expected-fail markers)
just fixture        # generate the demo repo: a tiny org chart with a story
just shell          # then, inside the container:

cd fixtures/people-and-teams
python -m graphstage plan <sha1> <sha2> --repo .   # pick any two SHAs from git log
```

The demo repository is a twenty-one-commit story in which every commit
demonstrates one behavior — renames, deferred references, label changes,
refused deletes, schema evolution. The [tutorial](docs/tutorial.md) walks it
commit by commit, with real output at every step. To apply plans to an
actual database, `just neo4j` starts a disposable one.

You can also install the library straight from git, no clone needed:

```bash
pip install "graphstage @ git+https://github.com/mikewheel/graph-staging-experiment.git@main"
```

## What's in the box

| Piece | What it does |
|---|---|
| `graphstage/` | The library: the compiler, the plan format, the Cypher emitter, and the transactional apply step. [Tour](graphstage/README.md), [deep design](ARCHITECTURE.md). |
| `gse` (CLI) | `gse plan <from> <to>` writes a reviewable plan; `gse apply plan.json` applies it under a ledger check so a stale plan physically cannot fire; `gse apply --init <ref>` cold-starts an empty database. |
| The demo repo | A generated git repository whose commits are the test cases, in two identity configurations. Byte-reproducible: same SHAs on any machine. |
| The test suite | 172 tests in three bands: facts about git, the compiler's contract, and live-database checks. [How the testing works](tests/README.md). |
| The docs site | Everything you're reading, plus an API reference generated from the code, as a website. [Building and deploying it](docs/README.md). |

## How it stays honest

Two design commitments do most of the work, and the rest of the
documentation keeps coming back to them:

1. **One equation.** `apply(previous_state, compile(diff))` must equal
   `rebuild_from_scratch(new_commit)` — after *every* commit. The incremental
   path is only ever a shortcut for a full rebuild, and the test suite holds
   it to that.
2. **Loud by default.** The compiler never guesses. Anything ambiguous or
   destructive is a named error at *plan* time, before the database is
   involved; softer behavior must be written down in a manifest, where it is
   versioned and reviewable like everything else.

When an adversarial audit of this codebase found four ways the incremental
compiler could silently drift from the rebuild, each became a regression
test and a fix — the full story is in
[ARCHITECTURE.md](ARCHITECTURE.md) and [tests/README.md](tests/README.md).

## Status and boundaries

Version 0.1. The full specified feature set is implemented and green;
deliberate v0 boundaries are documented rather than hidden:

- Node properties are scalars (strings, numbers, booleans) — no lists or
  nested maps yet, and edges don't carry properties.
- Changing a manifest's *identity rule* re-keys a whole dataset; v0 refuses
  this loudly rather than doing silent surgery (the intended future
  semantics are pinned as expected-failure tests).
- Targets openCypher: verified against Neo4j 5, written with Neptune in
  mind.
- Manifests are executed as trusted code from your own repository — this is
  a single-author tool for now.

The design documents that produced all this are in the repo and on the docs
site: [SPEC.md](SPEC.md) (normative), plus the
[manifest/interface spec](git-graph-manifest-spec.md) and the
[fixture story](git-graph-fixture-v2.md) it builds on.

## Repository map

```
README.md                    you are here
SETUP.md                     from git clone to an applied plan
ARCHITECTURE.md              the design, in depth: structures, algorithms, tradeoffs
docs/                        the Sphinx site: landing page, tutorial, glossary, API reference
graphstage/                  the library
tests/                       the suite and its support machinery (incl. the fixture builder)
tools/                       generators for the demo repo and the golden test files
scripts/                     small hands-on entry points (diff explorer, DB check)
notebooks/                   a guided Jupyter tour of the raw git diffs
SPEC.md + companions         the normative design documents
Dockerfile, docker-compose.yml, justfile     the dev environment
```
