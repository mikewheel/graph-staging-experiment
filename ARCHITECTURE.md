# Architecture

How `graphstage` actually works, and why it's shaped the way it is.

**Reading order.** If you're new, read the [overview](README.md) and do the
[tutorial](docs/tutorial.md) first — this document assumes you've seen a
plan and know the demo story's moments (the rename, the identity trap, the
refused delete). The [glossary](docs/glossary.md) defines every term used
here. The normative source of truth remains [SPEC.md](SPEC.md); where this
document and the spec disagree, the spec wins.

## 1. The system on one page

```
YAML data + Python rules, in git
        │
        │  git diff — raw adds/modifies/deletes, rename detection OFF   (gitio.py)
        ▼
   compile_delta ──── mode selection ────┐
        │  incremental:                  │  full-refresh (a rules file changed):
        │  changed files + derived views │  rebuild from the tree, diff against
        ▼                                ▼  the current state
   Changeset  =  a list of operations + annotations                     (ops.py)
        │
        │  five-phase ordering — fixed at design time                   (order.py)
        ▼
   plan.json  =  operations + annotations + the emitted Cypher    (plan.py, emit.py)
        │
        │  one transaction: ledger check-and-move, then the statements
        ▼
   Neo4j — managed nodes carry the :_Staged label and a _key property   (db.py)
```

Everything rests on one equation, checked after every commit of the demo
story — in both identity regimes, in memory, and again against a live
database:

```python
apply_changeset(prev, compile_delta(prev, repo, old_ref, new_ref, delta)) \
    == materialize(repo, new_ref)
```

In words: **taking the shortcut must land exactly where the long way lands.**
`materialize` is the long way — read the whole tree at a commit, apply all
the rules, produce the complete graph. `compile_delta` is the shortcut —
look only at what changed. The shortcut is the product; the long way is the
judge. We call the long way **the oracle**, and no expected result in the
test suite is ever written by hand: the files and the oracle do the judging.

Three design commitments follow from that equation, and the rest of this
document keeps returning to them:

- **State is a value.** A graph snapshot is a plain, frozen, comparable
  value; "correct" literally means `==`.
- **Everything is derived.** Labels, edges, pending obligations — all
  recomputed from (tree, state) rather than stored, so no bookkeeping can
  drift.
- **Loud by default.** Anything ambiguous or destructive stops the compile
  with a named error; softer behavior must be written into a manifest.

## 2. The state model (`model.py`)

```python
Scalar = str | int | float | bool
Key    = str
Edge   = tuple[Key, str, Key]          # (source key, RELATIONSHIP_TYPE, target key)

@dataclass(frozen=True)
class NodeRecord:
    labels: frozenset[str]             # derived adjectives — never identity
    props:  dict[str, Scalar]          # the file's fields, all of them

@dataclass(frozen=True)
class Snapshot:
    nodes: dict[Key, NodeRecord]
    edges: frozenset[Edge]
```

Three decisions here carry most of the design:

- **One global key namespace.** A key is just a string — no `(dataset, key)`
  pairs. If several manifests match the *same file* and agree on the key,
  that's one node with stacked labels (demo commit D1). If two *different
  files* produce the same key, that would be a silent merge inside the
  `nodes` dict — so it's a loud `DUPLICATE_KEY` error instead (demo branch
  b4). Authors who want namespacing prefix their ids.
- **Every field is a property, including reference fields** like `team` and
  `mentor`. Edges are *views over properties*. Keeping the raw datum on the
  node is what lets the compiler re-derive "which obligations are still
  open" from state alone (§6), and keeps the author's file the honest
  record.
- **Snapshots are values.** Frozen, compared with `==`. `materialize` and
  `apply_changeset` are just two producers of the same type.

## 3. Rules: manifests (`manifest.py`, `loader.py`)

A manifest is a small Python class committed *inside the data repository*:

```python
class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams",
                      on_missing="defer")]

    def matches(self, ctx):                      # ctx is a FileContext
        return ctx.path.startswith("people/") or "email" in ctx.data()
```

What rule code gets to see is deliberately tiny: a `FileContext` — the
file's repo-relative `path`, its parsed `data()`, its `raw()` bytes, and two
tree-level queries (`exists`, `children`) for predicates on structure.
Every read is of one git tree. **The purity rule (SPEC §2):** predicates,
identity strategies, and edge logic are pure functions of that context — no
filesystem, no clock, no network, no randomness. Enforced by review, not
machinery, in v0.

The pieces of a manifest:

- **The predicate** (`matches`) decides which files are this manifest's
  business, by path, by content, or both. Predicates stack: one file can
  match several manifests and carries every matching label.
- **Identity** is a declared strategy: `FieldIdentity("id")` (the key lives
  inside the file; renames are free, but editing the field re-keys the
  node) or `PathIdentity()` (the key is the path; zero configuration, but a
  rename is a delete plus a create). **The unanimity rule:** all proposals
  for one file must agree or the compile fails naming everyone involved;
  zero proposals fall back to the repo-wide default, `PathIdentity`. There
  is no precedence ordering anywhere — ambiguity is never resolved by
  position.
- **Edge rules** declare which fields are references, and with what policy.
  The framework defaults are the loud ones — `on_missing="fail"`,
  `on_delete="block"` — so the demo's gentler choices (`defer`, `cascade`)
  are always visible lines in its manifests.
- **`data()` enforces the input discipline** (SPEC §1.3): a flat mapping
  with string field names and scalar values; lists, nested maps, nulls,
  non-finite floats, and the reserved `_key` field are all `PARSE_ERROR`.
  Loud beats lossy.

**Loading is from the git tree of the commit being compiled — never your
checkout** (`loader.load_manifests`). Blob text is executed in an isolated
module namespace and `NodeManifest` subclasses are collected in sorted-path
order. This is load-bearing, not a nicety: the demo's `e2-block` branch
gives the *same file deletion* a different outcome purely through rule
content at the target commit, and the F commits are rules-only changes.
The flip side: manifest code runs with the compiler's privileges, which is
why v0 calls itself a single-author tool and runs compiles inside the
container.

## 4. The instruction set (`ops.py`, `order.py`)

A compile produces a **changeset**: a plain list of operations. Seven
*state operations* — one elementary move per degree of freedom of the state
model:

```python
CreateNode(key, labels, props)    DeleteNode(key)
SetProps(key, set, unset)         # both directions: write fields, remove fields
AddLabel(key, label)              RemoveLabel(key, label)
CreateEdge(src, type, dst)        DeleteEdge(src, type, dst)
```

and three *annotations*, which change nothing and emit no Cypher but make
the plan honest to read:

```python
PendingEdge(src, type, dst_ref)   # a visible deferred obligation
CompileWarning(code, subject, detail)   # loud but non-blocking (the rekey warning)
CompileError(code, subject, detail)     # any present -> the plan cannot be applied
```

Worth noticing:

- `SetProps` carries an `unset` list because properties can *leave* a file
  (demo commit D2 removes `employee_no`); a props-only update op cannot
  express that, and the oracle equation fails without it.
- Label operations are first-class, not property tricks, because labels are
  derived adjectives with their own Cypher syntax, and D1/D2 flip them
  independently of everything else.
- Policies live in *compile*, never in ops: a cascade is expanded into
  explicit `DeleteEdge`s in the plan you review; a block becomes a
  `BLOCKED_DELETE` error listing the dependent edges. No operation carries
  hidden behavior.
- Per key, a changeset contains exactly one of {create | delete |
  mutations | nothing} — asserted over every demo changeset, not assumed.
- The keyed differ (§6) is a constructive proof that these seven ops can
  express *any* snapshot-to-snapshot transition.

### Ordering: five phases, no runtime dependency graph

Every plan executes in a fixed order:

```
P1 create nodes → P2 set props / flip labels → P3 create edges
→ P4 delete edges → P5 delete nodes
```

Why this works with no per-plan analysis: our operations have *existence
preconditions* ("both endpoints must exist") but never *data dependencies*
("use the id that operation produced") — no op consumes another op's
output. Existence needs stratify exactly by operation type, so the
topological sort was done **once, at design time, on five types** rather
than at runtime on every plan. Terraform has to walk a dependency graph per
plan because its resources pass values to each other; we proved once what
it re-derives every run. The tripwire is named in `order.py`: the first
future op that consumes another op's output (database-generated ids,
computed cross-record fields) ends this regime, and then you hire the DAG
walker.

Within each phase, operations sort by their canonical serialized form — a
total, iteration-order-proof tiebreak — so plans are deterministic to the
byte.

## 5. The oracle: `materialize` (`compile.py`)

The from-scratch compiler, and the definition of correctness. For one
commit: load the manifests from its tree, evaluate every candidate data
file (anything matching `.yaml/.yml/.json` outside `manifests/` — all other
files are invisible, so a stray README can't detonate a path predicate),
and for each file derive its **facts**: matched manifests, stacked labels,
unanimous key, properties. Then resolve every edge:

- **Declared references** (SPEC §1.1): the field value is a KEY, and it
  resolves only against a node *of the target dataset* — the resolution is
  gated on the target's label, so a global key of the wrong kind can never
  cross-stitch datasets together.
- **Auto-hydration**: a field value that looks like a repo path resolves
  only if that exact path is a data file *in this tree* and that file is a
  node; the edge's target key comes from running identity resolution on the
  target's own file, and its type from canonicalizing the field name
  (`mentor` → `MENTOR`, `reportsTo` → `REPORTS_TO` — one fixed mapping,
  frozen forever). Anything unresolved stays inert data: the compiler
  doesn't gamble on guesses it can't verify against the tree.

Errors — parse failures, identity conflicts, missing identity fields,
duplicate keys, dangling `fail`-policy references, broken manifests — are
collected (not first-one-wins) and raised together as `CompileFailed`.
Pure: `(repo, ref)` fully determine the output. `materialize` is also the
engine behind cold starts (`gse apply --init`) and full-refresh mode.

## 6. The product: `compile_delta` (`compile.py`)

The incremental compiler — "the system under test", as the test suite
calls it. First, **mode selection** (SPEC §3.3): an empty diff returns an
empty changeset; any change under `manifests/` (or a cold compile with no
old commit) routes to **full-refresh mode**; everything else compiles
incrementally. That split buys a guarantee the incremental path leans on:
in incremental mode, the manifests are identical at both commits, so they
are loaded once.

**Full-refresh mode** is honest about what a rules change means: any file's
meaning may have changed, so run the oracle at the new commit and let the
keyed differ emit the minimal delta against the current state — demo commit
F1 (a new manifest, zero data changes) compiles to exactly two `AddLabel`
operations this way. One refusal lives here: if a manifest present at both
commits *changed its identity strategy*, every node in that dataset would
re-key, and v0 stops with `REIDENTIFICATION_UNSUPPORTED` rather than
perform silent surgery (demo commit F2; the intended semantics are pinned
as expected-failure tests).

**Incremental mode** is a pipeline of six steps:

1. **Keyed reconciliation.** For every modified or deleted file, compute
   the OLD key by running identity resolution on the file's *old content*;
   for added and modified files, the NEW key from the new content. Then
   reconcile per *key*, not per path. This one move is what makes the demo's
   B phase fall out naturally: a rename (delete+add, same `id`) meets
   itself on the key and compiles to nothing; an in-place `id` edit
   splits into destroy-plus-create and picks up the loud
   `REIDENTIFICATION` warning. Old *property values* for updates come from
   the previous state — the ledger is authoritative — never from re-parsing
   old blobs.
2. **Duplicate-key detection.** A new key colliding with another delta file,
   or with an untouched file's key, is `DUPLICATE_KEY` — including the one
   tree scan it takes to *name* the other claimant (error path only).
3. **Node operations.** Surviving keys diff against their previous record
   (property sets/unsets, label flips); new keys become `CreateNode`;
   vacated keys expand by policy — dependent incoming edges either block
   the delete or cascade as explicit `DeleteEdge`s, and a node's own
   outgoing edges always follow it.
4. **Edge reconciliation for changed nodes.** Each arriving node's full
   outgoing edge set is recomputed against the *effective view* (previous
   state minus everything withdrawn, plus everything arriving) and diffed
   against its previous edges. A name-only change yields zero edge ops; a
   repointed reference yields exactly one delete and one create.
5. **The derived views** (SPEC §1.2) — the step that earns the oracle
   equation. Nodes whose files are *not* in the diff can still be affected:
   their deferred target may have just arrived (A3), their path-reference
   may finally resolve (C3), their target may have re-keyed or lost the
   label that made the reference valid, their `fail`-policy reference may
   have just gone dangling. So every untouched file is re-evaluated against
   the new tree (one cached parse per file) and its desired edge set is
   diffed exactly like an arriving node's. Nothing is stored between
   compiles — these views are recomputed from scratch each time, which is
   why they cannot drift.
6. **Assembly.** Deterministic order throughout (every loop sorted), edge
   ops deduplicated, and one rule with teeth: **a changeset containing an
   error carries no state operations at all.** There is no such thing as a
   partially-appliable failed plan.

### The other two functions

`apply_changeset(prev, changeset)` is the pure fold that advances a
snapshot — and it is deliberately strict: creating a key that exists,
unsetting a property that isn't there, deleting a node that still has
edges — any violated precondition raises, because a violation is a
*compiler* bug, and this strictness is what gives the oracle tests teeth.

`diff_snapshots(prev, new)` is the keyed differ: create what's only in
`new`, fix the overlap, delete what's only in `prev`. It's simultaneously
the full-refresh engine, the cold-start plan builder, and the constructive
proof that the seven ops are complete.

## 7. Plans and Cypher (`plan.py`, `emit.py`)

`build_plan(repo, from_ref, to_ref)` packages a compile: previous state =
`materialize(from_ref)` (legitimate *because* of the oracle equation —
the ledger state at a commit and the rebuild of that commit are the same
value), then `compile_delta` over the whole range. Multi-commit ranges are
the expected production pattern, and the suite proves **squash ≡ fold**:
planning A0→D2 in one bite, folding the sixteen per-commit plans, and
rebuilding from scratch all land on the same snapshot.

`plan.json` is the reviewable artifact: format version, the two commit ids,
operations in execution order, annotations, and the emitted Cypher
statements — all sorted, all byte-deterministic. The golden files under
`tests/golden/` pin complete serialized plans, so the wire format and the
Cypher text can't drift unreviewed.

Emission is deliberately the dumbest code in the repository. Managed nodes
are addressed uniformly as `(n:_Staged {_key: $key})`:

```
CreateNode : MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key
             SET n:{Label1}:{Label2}
SetProps   : MATCH … SET n += $set     (a removed property is null in $set)
AddLabel   : MATCH … SET n:{L}         RemoveLabel: MATCH … REMOVE n:{L}
CreateEdge : MATCH (a…), (b…) MERGE (a)-[:{TYPE}]->(b)
DeleteEdge : MATCH (a…)-[r:{TYPE}]->(b…) DELETE r
DeleteNode : MATCH (n:_Staged {_key: $key}) DELETE n      ← never DETACH
```

Values always travel as query parameters. Only labels, relationship types,
and REMOVEd property names are interpolated into the text — rendered bare
when they're plain identifiers, backtick-quoted otherwise, refused only
when empty — so legal data can never crash plan emission. One statement per
operation keeps error attribution 1:1. Portability: `SET n += $map` is the
one dialect risk (the fallback is per-property statements — a one-function
swap); UNWIND batching is both the future performance path and the Neptune
compatibility path. openCypher-targeted, Neo4j-verified, Neptune-intended.

## 8. Apply and the ledger (`db.py`)

A single bookkeeping node, `(:_StagingMeta {applied_ref})`, records which
commit the graph currently reflects. Applying a plan is one transaction:

1. **Compare-and-swap the ledger**: write-lock the ledger node, read
   `applied_ref`, and move it to the plan's `to_ref` only if it equals the
   plan's `from_ref`. Otherwise the graph has moved since the plan was
   compiled — abort. The lock is taken before the read, so of two applies
   that start together the second waits and then sees the moved ledger; a
   stale plan physically cannot fire.
2. **Run the statements** in phase order, each executed eagerly so a
   failure aborts at its own statement.
3. **Commit** — the graph and the ledger move together, or neither moves.

`gse apply --init <ref>` bootstraps a cold start: two uniqueness constraints
(`_key` on `:_Staged`, which the design assumes, and `singleton` on
`:_StagingMeta`, which holds the ledger to one node — both created outside
the transaction, as Neo4j requires), a refusal if the database already has a
ledger or managed nodes, then the ledger and the materialized graph in one
transaction.

**The foreign-data contract** is deliberately asymmetric. Properties the
compiler never wrote are *preserved and ignored* — updates merge (`SET n +=
$set`), so enrichment pipelines can decorate managed nodes freely. But
foreign *relationships* **block managed deletes loudly**: plans use plain
`DELETE`, never `DETACH DELETE`, so an edge graphstage doesn't know about
fails the transaction and rolls everything back. That failure is a feature —
a free drift alarm telling you the graph and the repository have diverged.

## 9. How the testing works

Four kinds of truth, kept deliberately separate — the full guide is
[tests/README.md](tests/README.md):

- **Facts about git** (`pytest -m diff`): what the diff layer actually
  reports for every demo commit, including what git *cannot* see (a name
  change, an identity change, an edge repoint, and a label change are all
  just "one modified file" to git — everything that distinguishes them
  lives in file content, which is where the compiler's job begins).
- **The oracle** (`pytest -m compiler`): the headline equation after every
  demo commit, in both identity regimes, on plain snapshot values.
- **Hand-written goldens**, allowed in exactly three places: error and
  warning *wording*, Cypher *text*, and three direct spot-checks (A1, C1,
  D1) that keep the oracle from only ever agreeing with itself.
- **The database restatement** (`pytest -m neo4j`): cold start equals
  rebuild; the incremental chain equals wipe-and-rebuild after every
  commit *in the database*; stale and broken plans are refused with full
  rollback; both halves of the foreign-data contract hold. These wipe the
  configured database and skip politely when none is reachable.

The demo repository itself is code (`tests/support/fixture_repo.py`):
every commit declared as a complete file-tree snapshot, committed with
fixed timestamps so the SHAs are byte-reproducible on any machine. The
commits *are* the test plan — and the reason this documentation can quote
real output.

## 10. What we learned the hard way

After the first fully-green implementation, an adversarial audit — five
independent reviewers hunting for oracle violations, each confirmed finding
re-verified by a skeptic running reproductions — found **four real ways the
incremental compiler could silently drift from the rebuild.** All four hid
in the same place: nodes *outside* the diff, whose world changed around
them (a target re-keyed, a gating label lost, a `fail`-policy target
vacated, and rules leaking between manifests that shared a label). The
shared root cause was an optimization that derived "which rules govern this
untouched node" from stored state instead of re-evaluating its file.

The fix is §6 step 5 as described above — re-evaluate every untouched file
against the new tree, every compile — and each finding became a permanent
regression test (`tests/test_derived_views.py`). Two morals worth keeping:
the oracle equation is the safety net that makes optimizations *provably*
safe or provably wrong, nothing in between; and every cheaper approximation
of the derived views that was tried broke on legal inputs. O(tree) per
compile is the price of soundness in v0, exactly as SPEC §1.2 budgets it;
persisted indexes are a future optimization to be adopted *behind* the
oracle, not instead of it.

## 11. Why this design — the selling points

- **Incrementality that's safe to optimize.** Every shortcut is proven
  equal to a from-scratch rebuild at every commit of the story, in two
  identity regimes, in memory and against a live database. Future
  optimizations inherit the same net.
- **Identity as policy, not accident.** Renames, in-place key edits, and
  conflicting proposals each have a *declared* outcome — empty plan, loud
  destroy-and-create, refusal — instead of an emergent one.
- **Reviewable migrations.** A plan is a small deterministic artifact with
  the Cypher inline; the human rendering reads like a diff; two people
  compiling the same range get byte-identical files.
- **Derived everything.** No sidecar stores, no caches to invalidate, no
  bookkeeping that can lie. State is nodes and edges; everything else is
  recomputed.
- **Loud by default.** Ambiguity and destruction are plan-time errors that
  name the files involved; quiet behavior is always a visible, versioned
  choice in a manifest; even at the database, foreign edges make deletes
  fail rather than letting drift pass silently.
- **One commit log for schema and data.** The rules travel with the data
  they govern, the compiler reads rules from the commit it compiles, and
  `git log` answers "who changed the graph, when, and why" for both.
- **Design-time ordering.** Five fixed phases replace a per-plan dependency
  walk, with the regime's end condition named in the code.

## 12. Tradeoffs and sharp edges, in the open

- **Re-keying a node that others point at refuses under the default
  policy.** An in-place key edit deletes the old node; if other nodes hold
  edges into it and its manifest's `on_delete` is the default `block`, the
  compile refuses. v0 chooses loud refusal over silent history surgery.
  Under an explicit `cascade`, incoming references from untouched files
  re-point correctly (regression-tested).
- **Untouched files are re-evaluated every compile.** O(tree) per compile —
  one cached parse per file — is the declared v0 price of the soundness
  story in §10. Persisted incremental indexes come later, behind the
  oracle.
- **`materialize(from_ref)` is the plan baseline.** Correct by the oracle
  equation, O(tree) per plan; a persisted ledger snapshot is an
  optimization the CAS design already accommodates.
- **Manifest code is trusted.** It executes with the compiler's privileges;
  v0 is a single-author tool, run inside the container. Multi-tenant
  sandboxing is roadmap, not a promise.
- **Scalars only; no edge properties; no parallel duplicate edges.**
  Declared boundaries, enforced loudly at parse time rather than serialized
  lossily. Edge properties arrive later via reification.
- **Single-writer ledger.** The CAS serializes appliers; two concurrent
  applies race benignly — one loses, loudly.
- **Linear history.** Merge commits are out of scope in v0; ranges assume
  the demo's kind of linear story.

## 13. Next steps, in rough order of leverage

1. **Real re-identification (F2)**: an explicit migration file — a
   Terraform-`moved` analog for identity changes — turning today's refusal
   into a reviewed rename map. The expected-failure tests are already
   waiting to flip.
2. **Incoming-edge re-pointing under `block`** — subsumed by (1).
3. **Scoped full-refresh**: recompute only the datasets whose manifests
   changed.
4. **Persisted incremental indexes** for the derived views, behind the
   oracle, when profiling demands them.
5. **UNWIND batching** in emit — the performance path and the Neptune
   transaction-model path in one change.
6. **Streaming**: batch and streaming both reduce to "a sequence of tree
   states"; a stream source is a producer of (old_ref, new_ref) pairs.
7. **Key namespacing conventions** and prefix tooling for multi-dataset
   field-identity repositories.
8. **Merge-commit semantics** and `plan` ref sugar (`gse plan HEAD~3..HEAD`).
