# graphstage — the library

This folder is the tool itself: everything that turns "two commits of a
data repository" into "a reviewable, appliable migration plan." If you're
new to the project, read the [overview](../README.md) and the
[tutorial](../docs/tutorial.md) first; this page is your map once you're
ready to read code. The deep design story is in
[ARCHITECTURE.md](../ARCHITECTURE.md).

## The journey of one commit

When you run `gse plan`, a commit's changes travel through the modules in
this order:

1. **`gitio.py`** reads the git side: which files exist at a commit, and the
   raw list of adds/modifies/deletes between two commits. Rename detection
   is permanently off — a rename must arrive as a delete plus an add,
   because deciding what a rename *means* belongs to identity policy, not
   to git's similarity heuristic.
2. **`loader.py`** executes the manifest classes found under `manifests/`
   *in the commit's own tree* — never your checkout — so the rules in force
   are always the rules as of the commit being compiled.
3. **`manifest.py`** is what those rule authors import: `NodeManifest`,
   `FileContext` (the only window rule code gets onto the repo),
   `FieldIdentity` / `PathIdentity`, `EdgeRule`, and `canon()` (field name →
   edge type). The input discipline lives here too: files must be flat
   mappings of scalars, loudly.
4. **`compile.py`** is the heart, four functions:
   `materialize` (the from-scratch rebuild — **the oracle**),
   `compile_delta` (the incremental compiler — the actual product),
   `apply_changeset` (advance a state by a changeset, strictly), and
   `diff_snapshots` (the keyed differ between two states).
5. **`model.py`** and **`ops.py`** define what flows between them: the
   frozen `Snapshot` value (nodes + edges) and the instruction set (seven
   state operations, three annotations).
6. **`order.py`** sorts a changeset into the five fixed execution phases —
   create nodes, update, create edges, delete edges, delete nodes.
7. **`emit.py`** renders each operation as openCypher text, as dumbly as
   possible; **`plan.py`** wraps it all as byte-deterministic `plan.json`
   plus the human rendering you see in the terminal.
8. **`db.py`** applies a plan to Neo4j in one transaction, guarded by the
   compare-and-swap ledger; **`cli.py`** / **`__main__.py`** are the `gse`
   command; **`errors.py`** holds the exceptions.

## The two functions that matter

```python
from graphstage import materialize, compile_delta, apply_changeset, git_delta

snapshot  = materialize(repo, ref)                       # the long way (the oracle)
changeset = compile_delta(prev, repo, old, new,
                          git_delta(repo, old, new))     # the shortcut (the product)

assert apply_changeset(prev, changeset) == materialize(repo, new)   # the promise
```

Everything else in this folder is packaging around that assertion.

## House rules

- **Purity.** Predicates, identity strategies, and edge logic are pure
  functions of a `FileContext`. No filesystem, clock, network, or
  randomness in rule evaluation.
- **Determinism is tested, not aspired to.** Sort every collection you
  serialize; the suite asserts byte-identical plans across independent
  rebuilds.
- **Keep `emit` dumb.** If emission is getting clever, the bug is upstream.
- **Errors are data.** A changeset containing a `CompileError` is a valid
  value that is *unappliable*, and it carries no state operations at all.
  Only `materialize` raises (`CompileFailed`) — it has no changeset to
  report through.
- **Loud beats quiet.** The framework defaults are `on_missing="fail"` and
  `on_delete="block"`; anything softer is an explicit, versioned line in a
  manifest.
