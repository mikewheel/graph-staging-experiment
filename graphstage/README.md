# graphstage — the library

Compiles the git history of YAML data files, interpreted by Python strategy
manifests, into reviewable, oracle-verified openCypher migration plans. This
README is the module tour; the deep story is in
[ARCHITECTURE.md](../ARCHITECTURE.md), and [SPEC.md](../SPEC.md) is normative.

## Module map, in data-flow order

| Module | Role |
|---|---|
| `gitio.py` | Git plumbing. Candidate-file discipline (`.ya?ml/.json` outside `manifests/`), `TreeView` over one commit, and `git_delta` — raw A/M/D statuses with rename detection permanently OFF (renames must arrive as D+A; identity strategies decide what they mean). |
| `manifest.py` | What rule authors import: `NodeManifest`, `FileContext`, `FieldIdentity` / `PathIdentity`, `EdgeRule`, `canon()`. Input discipline (scalars only, `_key` reserved) enforced in `FileContext.data()`. Framework defaults are LOUD: `on_missing="fail"`, `on_delete="block"`. |
| `loader.py` | Executes manifest code **from the git tree of the ref being compiled** — never the working directory — and validates what it declares. |
| `model.py` | The state model: `Scalar`, `Key`, `NodeRecord`, `Snapshot`. Snapshots are frozen values; the oracle invariant is value equality. |
| `ops.py` | The IR: seven state ops + three annotation ops, changeset views (`state_ops`, `compile_errors`, …), and deterministic dict serialization. |
| `compile.py` | The heart. `materialize` (the oracle / full-refresh / cold-start compiler), `compile_delta` (the incremental system under test: keyed reconciliation, policies, derived views), `apply_changeset` (the strict pure fold), `diff_snapshots` (the keyed differ). |
| `order.py` | Five-phase ordering — a topological sort done once, at design time, on op *types*. Deterministic lexicographic tiebreak. |
| `emit.py` | The SPEC §6 Cypher templates, verbatim. Interpolated names render bare when identifier-safe, backtick-quoted otherwise (legal data never crashes emission). `DeleteNode` is plain `DELETE`, never `DETACH` — foreign edges failing loudly is a feature. |
| `plan.py` | `Plan` + `build_plan` / `build_init_plan`, byte-deterministic `plan.json` (ops + annotations + emitted Cypher), and the human rendering `gse plan` prints. |
| `db.py` | Neo4j settings (.env + in-container host rewrite), `init_ledger` (cold start + `_key` constraint), `apply_plan` (one transaction: CAS on `(:_StagingMeta)`, then statements in phase order). |
| `cli.py` / `__main__.py` | `gse plan` / `gse apply` — run as `python -m graphstage` in the container. |
| `errors.py` | Exceptions: `CompileFailed` (materialize), `PlanUnappliable`, `StalePlanError`, `LedgerError`, plus internal plumbing. Compile problems inside changesets travel in-band as `CompileError` *ops*, not exceptions. |

## The two entry points that matter

```python
from graphstage import materialize, compile_delta, apply_changeset, git_delta

snapshot  = materialize(repo, ref)                       # the oracle
changeset = compile_delta(prev, repo, old, new,
                          git_delta(repo, old, new))     # the system under test
next_state = apply_changeset(prev, changeset)            # the fold

assert next_state == materialize(repo, new)              # the whole promise
```

Everything else — plans, Cypher, the ledger — is packaging around that
equation.

## Rules of the house

- **Purity (R-purity, SPEC §2).** Predicates, identity strategies, and edge
  logic are pure functions of `FileContext`. No filesystem, clock, network,
  randomness. Enforced by review.
- **Determinism is a test, not an aspiration.** Sort every collection you
  serialize; the suite asserts byte-identical plans across independent
  rebuilds.
- **Keep emit dumb.** If emit is getting clever, the bug is upstream.
- **Errors are data.** A changeset with a `CompileError` op is a valid value
  that is *unappliable*; it carries no state ops. Only `materialize` raises
  (`CompileFailed`), because it has no changeset to report through.
