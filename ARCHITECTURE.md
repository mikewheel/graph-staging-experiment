# Architecture

**graphstage** compiles the git history of YAML data files, interpreted by Python
strategy manifests, into reviewable, oracle-verified openCypher migration plans.
Terraform's plan/apply discipline; git as the state file; the full rebuild as the
oracle.

This document explains how the implementation works and why it is shaped the way
it is. The normative source remains [SPEC.md](SPEC.md); where this document and
the spec disagree, the spec wins.

```
YAML data + Python rules, in git
        │
        │  git diff (raw A/M/D, rename detection OFF)        gitio.py
        ▼
   compile_delta ──── mode selection ────┐
        │  incremental                   │  full-refresh (any manifests/ change)
        │  (delta files + derived views) │  materialize(new) ⋄ keyed differ
        ▼                                ▼
   Changeset = [state ops + annotations]                     ops.py
        │
        │  five-phase ordering (design-time topological sort) order.py
        ▼
   plan.json  =  ops + annotations + emitted Cypher          plan.py / emit.py
        │
        │  one transaction: CAS on (:_StagingMeta) + statements
        ▼
   Neo4j  (managed nodes: :_Staged {_key})                   db.py
```

Correctness is a single equation, checked after every fixture commit and again
at the database level:

```
apply_changeset(state_{n-1}, compile_delta(prev, repo, ref_{n-1}, ref_n, delta))
    == materialize(repo, ref_n)
```

The incremental compiler (the local train) must land where the from-scratch
rebuild (the express) lands, at every station. No expected graph state is ever
hand-written; the fixture files plus the oracle do the judging.

---

## 1. The state model (`model.py`)

```python
Scalar = str | int | float | bool
Key    = str
Edge   = tuple[Key, str, Key]          # (src_key, REL_TYPE, dst_key)

@dataclass(frozen=True)
class NodeRecord:
    labels: frozenset[str]             # derived adjectives, never identity
    props:  dict[str, Scalar]          # the totality of the file's fields

@dataclass(frozen=True)
class Snapshot:
    nodes: dict[Key, NodeRecord]
    edges: frozenset[Edge]
```

Three decisions carry most of the design:

- **One global key namespace.** `Key = str`, no `(dataset, key)` tuples. The
  same key proposed for one file by several manifests is one node with stacked
  labels (fixture D1). The same key from *different* files would be a silent
  merge in the `nodes` dict — so it is a loud `DUPLICATE_KEY` compile error
  instead (fixture B4). Authors who want namespacing prefix their ids.
- **Every YAML field is a property, including reference fields** like `team`
  and `mentor`. Edges are *views over props*. Because the raw datum is
  retained, the pending index and the reverse candidate index can be recomputed
  from state alone (§4 below) — state can never drift from its own bookkeeping,
  because there is no bookkeeping to drift.
- **Snapshots are values.** Frozen, compared with `==`. `materialize` and
  `apply_changeset` are two producers of the same type; the oracle invariant is
  literally value equality.

## 2. Rules: manifests (`manifest.py`, `loader.py`)

A manifest is a Python class staged *inside the data repository*:

```python
class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="defer")]

    def matches(self, ctx):                      # ctx: FileContext
        return ctx.path.startswith("people/") or "email" in ctx.data()
```

- `FileContext(path, text)` is the only lens rule code gets: `ctx.path` and
  `ctx.data()` (parsed, validated, cached). `data()` enforces the input
  discipline (SPEC §1.3): flat string-keyed mapping, scalar values only, the
  reserved `_key` refused — violations become `PARSE_ERROR`.
- **Identity strategies**: `FieldIdentity(field)` (key = a field inside the
  file; survives renames, but editing the field re-keys the node) and
  `PathIdentity()` (key = the tree path; rename = delete+create). The
  **unanimity rule**: every matching manifest that proposes an identity must
  yield the same key, or the compile fails `IDENTITY_CONFLICT` naming the file
  and all strategies. Zero proposals fall to the repo default, `PathIdentity`.
  There is no precedence ordering anywhere.
- **Framework defaults are loud** (SPEC §0.1): `EdgeRule.on_missing="fail"`,
  `NodeManifest.on_delete="block"`. The fixture's quiet policies (`defer`,
  `cascade`) are always written explicitly in the manifest.
- **Loading is from the git tree, never the working directory**
  (`loader.load_manifests(repo, ref)`): blob text is exec'd into an isolated
  module namespace, `NodeManifest` subclasses are collected in sorted-path,
  then definition order. This is load-bearing: the e2-block branch gives the
  same file delta a different meaning purely through rule content at the target
  commit, and F1/F2 are commits that touch *only* rules.
- **R-purity** (SPEC §2): predicates, identity strategies, and edge logic are
  pure functions of FileContext. Enforced by review, not machinery, in v0.
  Manifest code runs with the compiler's privileges — v0's security posture is
  single-author repos, compiles inside the container (SPEC §2).

## 3. The IR (`ops.py`, `order.py`)

Seven **state ops** — one elementary move per degree of freedom:

```python
CreateNode(key, labels, props)   DeleteNode(key)
SetProps(key, set, unset)        # delta in BOTH directions (D2 forces unset)
AddLabel(key, label)             RemoveLabel(key, label)
CreateEdge(src, type, dst)       DeleteEdge(src, type, dst)
```

Three **annotation ops** — no state change, no Cypher:

```python
PendingEdge(src_key, type, dst_key_ref)   # visible deferred obligation (A2)
CompileWarning(code, subject, detail)     # loud, non-blocking (B2)
CompileError(code, subject, detail)       # any present -> plan unappliable
```

A `Changeset` is a plain `list[Op]` — unordered facts straight from compile.
**Exclusivity** holds by construction (asserted over every fixture changeset in
`tests/test_ir_and_ordering.py`): per key, exactly one of {CreateNode |
DeleteNode | mutations | nothing}; edge ops arise from disjoint set
differences. **Completeness**: any Snapshot→Snapshot transition is expressible
— the constructive proof is `diff_snapshots` itself.

Policies live in **compile, not ops**: `cascade` expands to explicit
`DeleteEdge`+`DeleteNode` in the plan; `block` replaces the delete with a
`BLOCKED_DELETE` error listing the dependent edges. An op never carries policy.

### Ordering: five phases, no runtime DAG

```
P1 CreateNode → P2 SetProps/AddLabel/RemoveLabel → P3 CreateEdge
→ P4 DeleteEdge → P5 DeleteNode
```

Ops carry *existence preconditions*, never *data-value dependencies* — no op
consumes another op's output. Existence stratifies exactly by op type, so the
five phases are a **topological sort performed at design time on five types**,
instead of at runtime on N ops. (Terraform walks a DAG per plan because its
resources pass values to each other; we proved once what it must re-derive
every run.) Within a phase, ops sort lexicographically by their canonical
serialized form — a total, iteration-order-immune tiebreak — so plans are
deterministic to the byte.

**Tripwire** (documented in `order.py`): the first future op that consumes
another op's output — DB-generated IDs, computed cross-record fields — ends
this regime; hire the DAG walker.

## 4. Compilation (`compile.py`)

### Shared machinery

- `FileFacts` — what one data file contributes: `path`, unanimous `key`,
  stacked `labels`, `props`, and the matched manifests (edge rules and delete
  policy live there). Produced by `_facts_for(manifests, ctx)`, a pure
  function used by every compile mode.
- `_EdgeResolver` — resolution context for one target tree: the
  dataset→labels map for declared-rule gating, plus cached identity resolution
  of auto-hydration target files (`facts_at(path)` — one file read; pure).
- `_resolve_edges(facts, nodes_view, resolver)` — SPEC §1.1 verbatim:
  - **Declared rules**: the field value is a KEY; it resolves iff a node with
    that key exists in the view AND carries the target dataset's label —
    global keys must not cross-stitch types. Unresolved → `PendingEdge`
    (defer) or `DANGLING_REF` (fail).
  - **Auto-hydration**: the field value is a PATH-LIKE string (`PATH_REF_RE`);
    it resolves iff that path is a data file in the new tree *and* that file is
    a node; the edge target key comes from identity resolution on the target's
    own FileContext, and the type from `canon(field)` (mentor → MENTOR,
    reportsTo → REPORTS_TO, works-with → WORKS_WITH; frozen forever).
    Unresolved → inert prop, no obligation — the compiler doesn't gamble on
    guesses it cannot verify against the tree.

### `materialize(repo, ref) -> Snapshot` — the oracle

Full walk: load manifests at ref, evaluate every candidate data file to
FileFacts (collecting errors rather than fail-fast), detect cross-file key
collisions in the very dict a silent merge would corrupt, then resolve all
edges. Raises `CompileFailed` (carrying sorted `CompileError` ops) for a tree
that cannot compile. Pure: `(repo, ref)` fully determine the output — also the
full-refresh engine and the cold-start path.

### `compile_delta(prev, repo, old_ref, new_ref, delta) -> Changeset`

**Mode selection** (SPEC §3.3): an empty delta returns `[]`; any `manifests/`
path in the delta — or a cold compile with `old_ref=None` — routes to
full-refresh; everything else compiles incrementally. In incremental mode the
manifests are therefore guaranteed identical at both refs and are loaded once,
from `new_ref`.

**Full-refresh mode**: if an identity strategy changed on a manifest present at
both refs (compared by qualname), v0 refuses with
`REIDENTIFICATION_UNSUPPORTED` (F2) — the strict-xfail oracle test documents
the target semantics. Otherwise: `materialize(new_ref)`, and the keyed differ
emits the minimal delta against `prev` (F1: two `AddLabel` ops from a
rules-only commit). A `CompileFailed` from materialize converts to in-band
errors (this is how the b3-conflict branch reports `IDENTITY_CONFLICT`).

**Incremental mode**, step by step:

1. **Keyed reconciliation.** For every M/D entry, the OLD key comes from
   identity resolution on the file's *old content* (delta files only — cheap);
   for A/M, the NEW key from new content. Old and new sides then meet per KEY,
   not per path — which is why B1's rename (D+A, same `id`) compiles to
   *nothing* under FieldIdentity, and why an M whose keys differ compiles to
   destroy+create plus a loud `REIDENTIFICATION` warning (B2). Old PROPS for
   SetProps come from `prev` — **the ledger is authoritative** — never from
   re-parsing the old blob.
2. **Duplicate keys** (B4): collisions between two delta files, or between a
   delta file and an unchanged claimant (`key ∈ prev.nodes` but not vacated by
   this delta). Naming the other claimant costs one tree scan — error path
   only.
3. **Node ops.** Arriving keys diff against `prev` (SetProps/label flips for
   survivors, CreateNode for new keys). Vacated keys expand by policy:
   dependent incoming edges (those whose source survives this changeset)
   either block the delete or cascade as explicit DeleteEdges; a node's own
   outgoing edges always follow the node.
4. **Edge reconciliation.** Each arriving node's full outgoing edge set is
   recomputed against the *effective view* (prev − vacated + arriving) and
   diffed against its previous outgoing edges — A4 yields no edge ops, C4
   yields exactly one delete and one create.
5. **Derived views** (SPEC §1.2) — the commutation-forcers, recomputed each
   compile, never stored. Every untouched file is re-evaluated against the
   new tree (one cached parse per file; manifests are identical at both refs
   in this mode) and its full desired outgoing edge set is recomputed against
   the effective view, then diffed against its previous edges — the same
   treatment arriving nodes get. This subsumes the pending index (A3: a
   deferred obligation's target arrives → CreateEdge) and the reverse
   candidate index (C3: an unresolved path-like prop starts resolving →
   CreateEdge), *and* their inverses, which an adversarial audit proved
   necessary: an edge is **dropped** when its target is re-keyed or loses the
   gating label, the obligation visibly reopens as a PendingEdge, and a
   fail-policy reference whose target vacated refuses the compile exactly as
   the oracle does. (An earlier draft derived "which rules govern this node"
   from its labels alone; that is unsound — labels are not injective to
   manifests — so predicates are re-run on real FileContexts.)
6. **Assembly.** An erroring changeset carries *no state ops* — there is no
   partial plan to mis-apply. Every loop iterates in sorted order; edge ops
   are deduped; output order is deterministic.

### `apply_changeset(prev, cs) -> Snapshot` — the fold with teeth

Refuses changesets containing errors (`PlanUnappliable`), applies state ops in
phase order, and checks every existence precondition (create of an existing
key, unset of an absent prop, delete leaving dangling edges…) — a violation is
a *compiler* bug, and the fold raising loudly is what makes the oracle tests
able to catch it.

### `diff_snapshots(prev, new) -> list[Op]` — the keyed differ

v1's two-snapshot diff, alive and well: create B-only nodes, fix overlap
props/labels, create B-only edges, delete A-only edges, delete A-only nodes.
It is simultaneously the full-refresh engine, the cold-start plan builder, and
the constructive completeness proof for the IR.

## 5. Plans and emission (`plan.py`, `emit.py`)

`build_plan(repo, from_ref, to_ref)` compiles a range: `prev =
materialize(from_ref)` (legitimate because the oracle invariant makes the
ledger state at a ref and the full rebuild the same value), then
`compile_delta` over the raw range delta. Multi-commit ranges are the
production usage pattern and are tested (**squash ≡ fold**, SPEC §8): the plan
for A0→D2 applied from empty equals the fold of per-commit plans equals
`materialize(D2)` — over both an incremental and a manifest-touching range.

`plan.json` is byte-deterministic and self-contained: format version, refs,
ops in five-phase order, sorted annotations, and the emitted Cypher — so one
golden file pins the IR *and* the §6 harness contract at once. Golden files in
`tests/golden/` are regenerated only by `tools/regen_goldens.py`; regenerating
is a reviewed act, like editing a fixture.

Emission is deliberately the dumbest code in the repo. Managed nodes are
addressed uniformly as `(n:_Staged {_key: $key})`:

```
CreateNode : MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key
             SET n:{L1}:{L2}...
SetProps   : MATCH … SET n += $set            / MATCH … REMOVE n.{p1}, n.{p2}
AddLabel   : MATCH … SET n:{L}                RemoveLabel: MATCH … REMOVE n:{L}
CreateEdge : MATCH (a…), (b…) MERGE (a)-[:{T}]->(b)
DeleteEdge : MATCH (a…)-[r:{T}]->(b…) DELETE r
DeleteNode : MATCH (n:_Staged {_key: $key}) DELETE n      # never DETACH
```

Values travel as parameters; only labels, relationship types, and REMOVEd
property names are interpolated — bare when identifier-safe, backtick-quoted
otherwise, refused (`EmitError`) only when empty, so legal data can never
crash plan emission. One statement per op (SetProps: its SET and REMOVE halves)
gives 1:1 error attribution. Portability: `SET n += $map` is the one dialect
risk (fallback: per-property statements — a one-function swap); UNWIND
batching is both the performance roadmap and the Neptune transaction-model
path. openCypher-targeted, Neo4j-verified, Neptune-intended.

## 6. Apply: the ledger (`db.py`)

A singleton `(:_StagingMeta {applied_ref})` is the deployment ledger. Apply is
one transaction:

1. `MATCH (m:_StagingMeta) WHERE m.applied_ref = $from SET m.applied_ref = $to`
   — update count ≠ 1 → `StalePlanError`, transaction aborted. A stale plan
   *physically cannot fire*; there is no window between check and set.
2. The plan's statements execute in phase order, each `consume()`d so a
   failure aborts at its own statement.
3. Commit — graph and ledger move together, or neither moves.

`init_ledger` (= `gse apply --init <ref>`) bootstraps a cold start: the
`_key`-uniqueness constraint on `:_Staged` (the only DB constraint the
ordering contract assumes — created outside the transaction, as Neo4j
requires), refusal if a ledger already exists, then meta + the
materialize-emitted creates in one transaction.

**Foreign-data contract** (deliberately asymmetric): properties the compiler
never wrote are *preserved and ignored* — `SET n += $set` merges, enrichment
pipelines can cohabit. Foreign *edges* **block managed deletes loudly** —
DeleteNode is plain `DELETE`, never `DETACH DELETE`, so an edge the compiler
doesn't know about fails the transaction and rolls everything back: a free
drift alarm.

## 7. The test architecture

Four kinds of truth, kept deliberately distinct:

- **Green facts** (`pytest -m diff`): what pygit2 actually reports for every
  fixture commit — the ground the design stands on, including what git *cannot*
  see (A4/B2/C4/D2 are all just "one modified file").
- **The oracle** (`pytest -m compiler`): the headline invariant, one test per
  mainline commit per identity regime, measured on Snapshot values. Nothing
  hand-writes an expected graph.
- **Hand-written goldens**, allowed in exactly three places (SPEC §8):
  error/warning *content* (B2, B3, B4, E2), Cypher *text* (§6 templates +
  golden plan files), and a few oracle spot-pins (A1, C1, D1 asserted
  directly, so oracle bugs cannot hide behind agreeing-with-themselves).
- **The database-level restatement** (`tests/test_apply_neo4j.py`, marked
  `neo4j`; skips politely when the DB is down; **wipes the configured
  database**): cold start equals materialize; the incremental chain equals
  wipe-and-rebuild after every commit; CAS/stale/unappliable refusals; the
  foreign-data contract.

The fixture repo is *code* (`tests/support/fixture_repo.py`, built by
`tools/make_fixture.py`): every commit a complete tree snapshot, fixed
author/timestamps, byte-reproducible SHAs, both Phase-B identity-regime
variants differing in exactly one blob. The commits are the test plan.

F2 (mass re-identification) is the one declared stretch: v0 refuses with
`REIDENTIFICATION_UNSUPPORTED` (tested green), and the oracle-defined target
semantics are pinned as **strict xfail** — the tests start failing the moment
someone implements it, demanding the xfail be removed.

## 8. Selling points

- **The oracle makes incrementality safe to optimize.** Every shortcut the
  incremental compiler takes is proven equal to a from-scratch rebuild at
  every fixture commit, in two identity regimes, in memory and against a live
  database. Future optimizations (persisted indexes, scoped refresh) inherit
  the same net.
- **Identity is policy, not accident.** Renames, in-place key edits, and
  conflicting proposals each have a *declared* outcome (empty plan, loud
  destroy+create, compile failure) instead of an emergent one.
- **Reviewable migrations.** A plan is a deterministic JSON artifact with the
  Cypher inline; the human rendering reads like a diff. Two people compiling
  the same range get byte-identical files.
- **Derived everything.** Labels, edges, pending obligations, and reverse
  candidates are all views over (tree, state). There is no sidecar store to
  corrupt and no cache to invalidate in v0.
- **Loud by default.** Unresolved references fail unless a rule says defer;
  deletes block unless a rule says cascade; ambiguity (identity conflicts,
  duplicate keys) never resolves by coin flip; foreign edges make deletes
  fail. Quiet behavior is always a visible, versioned choice in a manifest.
- **Design-time ordering.** Five phases replace a per-plan DAG walk, with the
  regime's end condition named in the code.
- **Schema and data share one commit log.** A rules change is a commit; the
  compiler reads rules from the tree it compiles; `git log` answers "who
  changed the graph, when, and why" for the schema too.

## 9. Tradeoffs and known sharp edges

- **Re-keying a node with dependents refuses under the default `block`
  policy.** A B2-style in-place key edit deletes the old node; if other nodes
  hold edges into it and the manifest's `on_delete` is the default `block`,
  the compile refuses — v0 chooses loud refusal over silent history surgery.
  Under an explicit `cascade`, incoming references from untouched files
  re-point to the new key correctly (regression-tested in
  `tests/test_derived_views.py`). (On the fixture main line neither fires —
  B2 happens before carol's mentor edge exists.)
- **Derived views re-evaluate every untouched file per compile.** The
  incremental compiler parses each data file at most once per compile (cached
  in the resolver) to recompute untouched nodes' desired edges — O(tree) ≈
  O(state), exactly the price SPEC §1.2 declares for v0. The payoff is
  soundness: the adversarial audit showed that every cheaper approximation
  tried (derive rules by label, trust `prev.edges`, only ever add) breaks the
  oracle invariant on legal inputs. Persisted incremental indexes are adopted
  only when profiling demands, with the oracle as the net.
- **`materialize(from_ref)` as the plan baseline** re-walks the from-tree per
  plan instead of consulting a stored state. Correct by the oracle invariant,
  O(tree) per plan; a persisted ledger snapshot is an optimization the CAS
  design already accommodates.
- **Manifest exec is trusted.** Rule code runs with the compiler's privileges;
  v0 is for single-author repos, run inside the container. Multi-tenant
  sandboxing is roadmap, not a promise (SPEC §2).
- **Scalars only; no edge properties; no parallel duplicate edges.** Declared
  boundaries (SPEC §1), enforced loudly. Edge properties arrive via
  reification collapse, later.
- **Single-writer ledger.** The CAS serializes appliers but there is no lease;
  two concurrent applies race benignly (one loses with `StalePlanError`).
- **Merge commits are out of scope** — the fixture history is linear; `gse
  plan` ranges assume first-parent-style linearity (SPEC §12).

## 10. Next steps

In rough order of leverage:

1. **Real F2**: mass re-identification via explicit migration tooling — a
   Terraform `moved`-block analog for identity strategy changes, turning the
   refusal into a reviewed rename map. The strict-xfail tests are already
   waiting.
2. **Incoming-edge re-pointing on re-key** (the §9 sharp edge), which real F2
   subsumes.
3. **Scoped full-refresh**: recompute only datasets whose manifests changed.
4. **Persisted incremental indexes** for pending/reverse lookups, behind the
   oracle net, when profiling demands.
5. **UNWIND batching** in emit — the performance path and the Neptune
   compatibility path in one.
6. **Streaming**: both batch and streaming reduce to "a sequence of tree
   states"; a Flink-style source is a producer of (old_ref, new_ref) pairs.
7. **Key namespacing conventions** and prefix tooling for multi-dataset
   FieldIdentity repos.
8. **Merge-commit semantics** and `plan` ref sugar (`gse plan HEAD~3..HEAD`).
