# graph-staging-experiment — SPEC v2.0

**One line:** compile git history of YAML data files, interpreted by Python strategy
manifests, into reviewable, oracle-verified openCypher migration plans. Terraform's
plan/apply discipline; git as the state file; the full rebuild as the oracle.

**Thesis:** identity is a declared policy, labels are derived adjectives, edges are
views over data — and every incremental shortcut is proven against a from-scratch
rebuild after every commit.

## 0. Document precedence

This spec is one of THREE normative documents. Read all three before writing code.

1. `git-graph-manifest-spec.md` — NORMATIVE for: manifest classes, FileContext,
   identity strategies + unanimity rule, EdgeRule, auto-hydration + canon(), IR op
   names, harness contract.
2. `git-graph-fixture-v2.md` — NORMATIVE for: the commit-by-commit fixture (Phases
   A–F), expected behaviors, parametrization, coverage map, POC floor.
3. `SPEC.md` (this file) — NORMATIVE for: state model, IR semantics and additions,
   ordering, Cypher emission, apply/ledger, invariants, milestones.

Conflicts are resolved by §0.1 below. Anything still ambiguous: STOP AND ASK —
do not improvise an interface (manifest-spec's own rule, extended to all three).

### 0.1 Supersessions and deliberate deviations

| Topic | Resolution |
|---|---|
| YAML manifest (SPEC v1) | DEAD. Python strategy manifests per manifest-spec. |
| `Key = (dataset, key)` tuple (v1) | DEAD. `Key = str`, one **global namespace** (D1 depends on it). |
| Required declared keys (v1) | DEAD. Identity = per-manifest policy; repo default `PathIdentity`. |
| Edge fields consumed, not props (v1) | REVERSED. **Every YAML field is a property.** Edges are derived views. Enables derived indexes (§1.2). |
| `MANIFEST_DRIFT` refusal (v1) | DEAD. Manifest-touching diffs trigger **full-refresh mode** (§3.3). F2 (identity change) refuses with `REIDENTIFICATION_UNSUPPORTED` in v0; oracle-defined semantics kept as xfail. |
| `SetProps(key, props)` (uploads §7) | CORRECTED to `SetProps(key, set, unset)`. Props-only cannot express D2's field removal; the oracle invariant fails without `unset`. |
| No warning vehicle in IR (uploads) | ADDED `CompileWarning` annotation op (B2 requires a loud, testable warning). |
| `on_missing="defer"`, `on_delete="cascade"` base defaults (uploads §4/§6) | Framework defaults are LOUD: `fail` / `block` (ratified 2026-08-01; re-confirmed 2026-08-02). Fixture manifests declare their quiet policies EXPLICITLY (Teams already does; People's team rule adds `on_missing="defer"`). Fixture behavior unchanged. Flip = one line in `NodeManifest`/`EdgeRule` if overruled. |
| Fixture addition (RATIFIED 2026-08-02) | **B4 (compile-error):** two DIFFERENT files whose strategies yield the SAME key → `DUPLICATE_KEY` naming both files and both strategies. Same-key-same-file = label stacking (D1, fine); same-key-different-files = silent merge in the oracle dict = data loss. Fires under the `FieldIdentity` parametrization; the `PathIdentity` variant compiles clean (paths are tree-unique) — assert both rows. Ambiguity is loud. |

## 1. State model

```python
Scalar = str | int | float | bool
Key = str
# One global namespace. PathIdentity keys are tree-unique by construction;
# FieldIdentity keys are author-managed. Same key from multiple manifests on the
# SAME file = one node, stacked labels (D1). Same key from DIFFERENT files =
# CompileError DUPLICATE_KEY (B4). If you want namespacing, prefix your ids.

@dataclass(frozen=True)
class NodeRecord:
    """Everything the graph knows about one node.

    `labels` are adjectives, not tattoos: derived on every compile from manifest
    predicates over file content, so they appear and vanish as content changes
    (fixture D1/D2). Never treat a label as identity — the key is identity.

    `props` is the totality of the file's fields, INCLUDING reference fields like
    `team` or `mentor`. Edges are derived views over these props; retaining the
    raw datum is what lets pending/reverse indexes be recomputed from state alone
    (§1.2) and keeps the author's file the honest record. Scalars only in v0.
    """
    labels: frozenset[str]
    props: dict[str, Scalar]

@dataclass(frozen=True)
class Snapshot:
    """One complete photograph of the graph implied by one git tree.

    Two producers, one type: `materialize(repo, ref)` builds it by full compile
    (the ORACLE, and the full-refresh/cold-start path), and
    `apply_changeset(prev, cs)` builds it by advancing the previous photograph
    (the incremental path under test). Every correctness claim in this project
    reduces to equality between the two — that is the headline invariant (§8).

    Contains only graph truth: nodes and edges. Pending obligations and
    unresolved reference candidates are DERIVED views (§1.2), never stored, so
    state can never drift from its own bookkeeping.

    Frozen: snapshots are values. To change one, compile and apply a changeset.
    """
    nodes: dict[Key, NodeRecord]
    edges: frozenset[tuple[Key, str, Key]]   # (src_key, REL_TYPE, dst_key)
```

### 1.1 Reference resolution (both compile modes)

- **Declared rules** (`EdgeRule`): the field value is a KEY. Target resolves iff a
  node with that key exists in (prev state ∪ this changeset's creates) AND its
  labels include the target manifest's label — global keys must not cross-stitch
  types (a Person keyed `mna` never satisfies `target="teams"`). Unresolved →
  policy: `defer` → `PendingEdge` annotation; `fail` → `CompileError DANGLING_REF`.
- **Auto-hydration**: the field value is a PATH-LIKE string (regex per
  manifest-spec §5). Resolves iff the path exists as a data file in the NEW tree;
  the edge target key is obtained by running identity resolution on THAT file's
  FileContext (one file read; pure). Unresolved → inert prop, no obligation.

### 1.2 Derived views (no persisted indexes in v0)

At the start of every incremental compile, derive from `prev` + manifests:
- **Pending index**: nodes whose declared-rule fields (present in props) have no
  corresponding edge and whose target key is absent → consulted on every ADD so
  a newly arriving target materializes waiting edges (A3).
- **Reverse candidate index**: path-like prop values that do not resolve →
  keyed by target path; consulted on every ADD (C3).

Cost is O(state) per compile. Persisted incremental indexes are a roadmap
optimization, adopted only when profiling demands — with the oracle as the net.

### 1.3 Input discipline

- Candidate data files = tree paths matching `\.(ya?ml|json)$` outside
  `manifests/`. Everything else is invisible to the compiler (no node, no
  error) — a stray README cannot detonate a path-based predicate.
- A candidate matching ZERO manifests is silently ignored in v0 (not a node,
  not a warning).
- Reserved names: `_key` (property), `_Staged` and `_StagingMeta` (labels).
  A data file declaring `_key` → `CompileError PARSE_ERROR`.
- Non-scalar YAML values (lists/maps) → `CompileError PARSE_ERROR` in v0:
  scalars-only is a declared boundary (§1), enforced loudly rather than
  serialized silently.
- A data file nests collections at most 100 deep and holds at most 1,000,000
  keys and values, where each YAML alias counts as a copy of the value it
  names. A file past either limit, or one with an alias inside the value it
  names, is unreadable: `CompileError PARSE_ERROR` when a manifest claims it,
  and `{}` to a predicate that reads it.

## 2. Manifests — deltas on top of manifest-spec

- Manifests are loaded **from the git tree at the ref being compiled** (never the
  working directory). This preserves versioning-for-free and is load-bearing for
  F1/F2. Mechanics: read blob text, exec into an isolated module namespace,
  collect `NodeManifest` subclasses; discovery order = sorted paths, and the
  unanimity rule makes identity independent of order by construction.
  A manifest may import the standard library, graphstage and installed
  packages. An import that Python would serve from the repository's working
  directory fails the load with `MANIFEST_LOAD_ERROR`.
- **Purity rule (R-purity):** predicates, identity strategies, and edge logic are
  pure functions of FileContext — no filesystem, clock, network, randomness.
  Not mechanically enforced in v0; enforced by review and by this sentence.
- **Security posture:** manifest code executes at compile time with the
  compiler's privileges. v0 is for single-author repos; run compiles inside the
  container. Multi-tenant hardening is roadmap, not a v0 promise.
- Framework defaults are loud (`fail`/`block`) per §0.1; fixture manifests carry
  their policies explicitly.

## 3. Compilation model

```python
materialize(repo, ref) -> Snapshot
# THE ORACLE and the full-refresh/cold-start compiler. Full walk of the tree:
# load manifests at ref; for each data file, evaluate predicates (labels),
# resolve identity (unanimity), collect props; then resolve all edges (§1.1).
# Pure: (repo, ref) fully determine the output.

GitDelta = list[tuple[Literal["A", "M", "D"], str]]
# Raw statuses old_ref→new_ref from pygit2 with rename detection OFF — never
# call find_similar(). Renames MUST arrive as D+A; B1 tests exactly this, and
# pygit2's similarity heuristic would helpfully break the test if allowed.

compile_delta(prev: Snapshot, repo, old_ref, new_ref, delta: GitDelta) -> Changeset
# THE SYSTEM UNDER TEST. Touches only delta files plus the derived views (§1.2).
# Manifests are loaded ONCE, from new_ref: in incremental mode they are
# guaranteed identical at both refs (any manifests/ change routes to §3.3).
#
# OLD-KEY RESOLUTION (the rule that makes M and D implementable under
# FieldIdentity — Snapshot stores no paths, and a deleted file's content is
# absent from the new tree): for every M or D entry, compute the OLD key by
# running identity resolution on the file's OLD content (FileContext against
# old_ref's tree; delta files only, so this stays cheap). For A and M, the NEW
# key comes from new content. An M whose old and new keys differ compiles as
# destroy+create plus CompileWarning REIDENTIFICATION (B2). Old PROPS for
# SetProps come from prev state — the ledger is authoritative — not from
# re-parsing the old blob.

apply_changeset(prev: Snapshot, cs: Changeset) -> Snapshot
# Pure fold of state ops in phase order; annotations are no-ops. The local
# train's engine, and the left-hand side of the headline invariant.
```

```python
Changeset = list[Op]        # unordered facts + annotations, straight from compile
```

### 3.3 Mode selection

Any path under `manifests/` in the delta → **full-refresh mode**: run
`materialize(repo, new_ref)`, diff it against `prev` with the keyed differ
(v1's two-snapshot diff, alive and well), emit only the delta (F1). v0 refreshes
the whole tree — "affected datasets" scoping is roadmap. If the refresh implies
re-identification of existing nodes (an identity strategy changed — F2), v0
refuses with `CompileError REIDENTIFICATION_UNSUPPORTED`; the xfail oracle test
documents the target semantics for the future implementation.

## 4. IR

Seven **state ops** (generators — one elementary move per degree of freedom:
node existence ×2, labels ×2, props ×1 bidirectional, edge existence ×2):

```python
CreateNode(key, labels: frozenset[str], props: dict)
DeleteNode(key)                              # policy expansion happens in compile
SetProps(key, set: dict, unset: tuple[str, ...])   # delta BOTH directions (§0.1)
AddLabel(key, label)
RemoveLabel(key, label)
CreateEdge(src_key, type, dst_key)
DeleteEdge(src_key, type, dst_key)
```

Three **annotation ops** (no state change, no Cypher):

```python
PendingEdge(src_key, type, dst_key_ref)      # visible deferred obligation (A2)
CompileWarning(code, subject, detail)        # loud but non-blocking (B2)
CompileError(code, subject, detail)          # any present -> plan unappliable
```

Error codes: `DANGLING_REF`, `DUPLICATE_KEY` (two files, one key — B4),
`IDENTITY_CONFLICT` (unanimity violation — B3), `MISSING_IDENTITY_FIELD`,
`BLOCKED_DELETE` (E2), `REIDENTIFICATION_UNSUPPORTED` (F2 v0), `PARSE_ERROR`,
`MANIFEST_LOAD_ERROR`. Warning codes: `REIDENTIFICATION` (B2's destroy+create on
key edit), `NO_MANIFESTS` (the target commit declares no manifest, so its graph
is empty), `PENDING_BACKLOG` (optional: count of open obligations).

**Exclusivity (by construction):** per key, a changeset contains exactly one of
{CreateNode | DeleteNode | (SetProps/AddLabel/RemoveLabel as needed) | nothing}.
Edge ops arise from disjoint differences. Label ops are first-class (not props)
because labels are derived adjectives with their own Cypher syntax and D1/D2
flip them independently of everything else.

**Completeness:** any Snapshot→Snapshot transition is expressible; the
constructive proof is the keyed differ itself (delete A-only edges/nodes, create
B-only nodes, fix overlap labels/props, create B-only edges). Sufficiency is
relative to §1's declared boundaries (no edge props — reify; no parallel
duplicate edges; scalar props).

**Policies live in compile, not ops:** `cascade` expands to explicit
DeleteEdge+DeleteNode; `block` emits `BLOCKED_DELETE` listing dependent edges
(E2's required error content).

## 5. Ordering — five phases, no runtime DAG

```
P1 CreateNode → P2 SetProps/AddLabel/RemoveLabel → P3 CreateEdge
→ P4 DeleteEdge → P5 DeleteNode
```

Stable lexicographic sort within each phase → deterministic plans.

> **DESIGN NOTE (quote this in the memo):** ops carry *existence preconditions*,
> never *data-value dependencies* — no op consumes another op's output.
> Existence stratifies exactly by op type, so the five phases are a
> **topological sort performed at design time** on five types, instead of at
> runtime on N ops. Terraform walks a DAG per plan because its resources pass
> values to each other; we proved once what it must re-derive every run.
> **Tripwire:** the first future op that consumes another op's output (DB-generated
> IDs, computed cross-record fields) ends this regime — hire the DAG walker.

Verified against every v2 feature: strategies, predicates, auto-hydration, and
full-refresh all derive from tree+state at compile time, not from op outputs.
The hazards remain unrepresentable: an edge to a never-created node was caught
by policy upstream; an edge to a node deleted in this changeset cannot exist
because deleted ⇒ absent from the new tree ⇒ nothing derives it. Pending/reverse
materializations (A3, C3) land as ordinary CreateEdge in P3, after P1.

**Constraint contract:** the only DB constraint assumed is uniqueness of `_key`
on `:_Staged` (§6) — provably safe under this ordering (re-identification uses
distinct keys). Other user constraints may trip transiently and are out of
contract in v0.

## 6. Emit — openCypher, `_Staged`/`_key` addressing

Managed nodes carry marker label `:_Staged` and property `_key` (reserved).
Per-dataset label matching died with datasets; emit matches uniformly:

```
CreateNode : MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key
             SET n:{L1}:{L2}...                      # derived labels in text
SetProps   : MATCH (n:_Staged {_key: $key}) SET n += $set
                                           # an unset property is null in $set
AddLabel   : MATCH (n:_Staged {_key: $key}) SET n:{L}
RemoveLabel: MATCH (n:_Staged {_key: $key}) REMOVE n:{L}
CreateEdge : MATCH (a:_Staged {_key: $src}), (b:_Staged {_key: $dst})
             MERGE (a)-[:{T}]->(b)
DeleteEdge : MATCH (a:_Staged {_key: $src})-[r:{T}]->(b:_Staged {_key: $dst})
             DELETE r
DeleteNode : MATCH (n:_Staged {_key: $key}) DELETE n   # plain DELETE, never
             # DETACH: unknown foreign edges fail loudly = free drift alarm
```

Annotations emit nothing. Cypher is tested as TEXT against golden files
(harness contract) — another reason determinism is a test, not an aspiration.
Portability notes unchanged from v1: `SET n += $map` is the one dialect risk
(fallback: per-property statements, a one-function swap); label mutation on
Neptune unverified; UNWIND batching is the roadmap optimization AND the Neptune
transaction-model compatibility path. v0: one statement per op, 1:1 error
attribution. openCypher-targeted, Neo4j-verified, Neptune-intended.

## 7. Apply — transaction + compare-and-swap

Singleton `(:_StagingMeta {applied_ref})`. One transaction:
1. Write-lock the ledger node, then read `applied_ref`. If it is not the
   plan's `from_ref` → abort (stale plan physically cannot fire). Otherwise
   set it to the plan's `to_ref`. Locking before reading makes the second of
   two concurrent applies wait and then see the moved ledger.
2. Execute statements in phase order. 3. Commit — graph and ledger together.

`gse apply --init <ref>` bootstraps (cold start = materialize + emit-all). It
refuses a database that already has a ledger or managed nodes. The ledger node
carries `singleton: true` under a uniqueness constraint, so two cold starts
cannot both create one.
`apply` refuses any plan containing a CompileError. Foreign-data contract:
props the compiler never wrote are preserved and ignored; foreign EDGES block
managed deletes loudly (plain DELETE) — intentional asymmetry, documented.

## 8. Invariants

**THE ORACLE INVARIANT (headline, from fixture v2):** after every commit `n`,
`apply_changeset(state_{n-1}, compile_delta(...)) == materialize(repo, ref_n)`.
Subsumes v1's convergence and commutation: the incremental fold (local train)
must land where the full rebuild (express) lands, at every station. No expected
graph state is ever hand-written. Hand-written goldens exist ONLY for:
CompileError/Warning content (B3, B4, E2, B2), Cypher text (§6), and a few
oracle spot-pins (A1, C1, D1 asserted directly, so oracle bugs cannot hide
behind agreeing-with-itself).

Supporting invariants:
- **Idempotence:** `diff(S, S) == []`; empty delta → empty changeset.
- **Determinism:** same inputs → byte-identical serialized plans and Cypher.
  Sort every collection you serialize; no dict/set iteration-order leakage.
- **Purity:** strategies and predicates per §2's R-purity (review-enforced).
- **Regime honesty:** Phase B parametrization runs under both identity regimes;
  the differing-outcomes table is asserted, not smoothed over.
- **Squash ≡ fold (plan level, M6):** `gse plan` over the full A0→HEAD range,
  applied from empty, equals the fold of per-commit plans, equals
  `materialize(HEAD)`. Multi-commit ranges are the production usage pattern —
  tested, not assumed.

## 9. Fixture

`git-graph-fixture-v2.md` is normative: Phases A–F, generated by
`tools/make_fixture.py` (fixture as code; both Phase-B parametrizations).
**B4** is ratified and normative (§0.1): a compile-error test alongside B3,
asserted under both identity regimes. Note D2 is the test
that forces `SetProps.unset` — if it passes with props-only SetProps, the
harness is broken, not the feature. **POC floor: Phase A alone** (fixture v2's
own triage plan); every later phase is independently demoable.

## 10. CLI

```
gse plan <from_ref> <to_ref>    # human-readable changeset (phases, annotations,
                                # errors), then plan.json; nonzero if unappliable
gse apply plan.json             # CAS + transaction (§7)
gse apply --init <ref>          # bootstrap ledger / cold start
```

## 11. Milestones

- **M0** — scaffold; dataclasses + docstrings (§1); ops (§4); manifest loading
  from tree; `tools/make_fixture.py` (A–F, both B-regimes); ALL tests written
  as specced, suite RED; stubs only.
- **M1** — `materialize` green: spot-pins + every fixture tree.
- **M2** — `compile_delta` Phase A green; oracle harness live. ← **POC floor.**
- **M3** — Phase B green: regimes parametrized; B3, proposed B4; B2 warning.
- **M4** — Phases C+D green: auto-hydration, reverse index, label flips, unset.
- **M5** — Phases E+F green: policies; full-refresh; F2 refusal (+xfail target).
- **M6** — order + emit + `gse plan`: golden Cypher; determinism green;
  squash≡fold test (§8) green.
- **M7** — apply/CAS vs dockerized Neo4j 5: cold start; stale-plan refusal;
  unappliable refusal.

Implement one milestone at a time; stop for review when green.

## 12. Deliberately deferred (roadmap, not TODO)

Mass re-identification (real F2) · persisted incremental indexes · scoped
full-refresh · edge properties via reification collapse · UNWIND batching +
Neptune verification · key namespacing conventions/prefix tooling · identity
migration tooling (Terraform `moved` analog, now for strategy changes) ·
enrichment cohabitation protocol · merge commits · multi-tenant manifest
sandboxing · `plan` ref sugar.

## 13. What to tell Claude Code, verbatim

> Read git-graph-manifest-spec.md, git-graph-fixture-v2.md, and SPEC.md, in that
> order, completely, before writing anything. Precedence per SPEC §0; conflicts
> per §0.1; anything still ambiguous — STOP AND ASK, do not improvise an
> interface. Build strictly in milestone order §11: at M0 write every test the
> three documents name, exactly as specced, so the whole suite runs RED with
> stubs and `tools/make_fixture.py` deterministically generates all fixture
> trees including both Phase-B parametrizations. Stubs only at M0; then one
> milestone at a time, stopping for review when its tests are green. Plain
> dataclasses and `match` statements for op dispatch — no visitor classes, no
> ANTLR, no dependencies beyond pygit2, PyYAML, pytest, and the Neo4j driver
> (M7 only). Honor R-purity (§2) in every strategy you write. Determinism is a
> test, not an aspiration: sort everything you serialize. Keep `emit` the
> dumbest code in the repo — if emit is getting clever, the bug is upstream.