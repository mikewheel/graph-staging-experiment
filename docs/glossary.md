# Glossary

The project's vocabulary on one page, in plain words. Terms link back to the
places they're explained in depth.

Manifest
: A small Python class, committed under `manifests/` in *your data
  repository*, that gives meaning to files: which files it matches (the
  predicate), what label matching nodes get, how a node's identity is
  determined, and which fields are references to other nodes. Rules live in
  the same git history as the data they govern, and the compiler always
  reads them from the commit being compiled — never from your checkout.

Dataset
: Informally, the files one manifest module governs — "the people", "the
  teams". An edge rule's `target` names a dataset by its module name
  (`target="teams"` means `manifests/teams.py`).

Identity / key
: The string that makes a node *the same node* across commits. A declared
  policy per dataset: `FieldIdentity("id")` keys a node by a field inside
  its file (renaming the file changes nothing; editing the field re-keys
  the node), `PathIdentity` keys it by the file's path (zero configuration;
  renames are delete-plus-create). There is one global key namespace.

Unanimity rule
: When several manifests match one file, every identity proposal they make
  must agree, or the compile fails naming all of them. No precedence, no
  coin flips. If none propose, the repo-wide default (`PathIdentity`)
  applies.

Declared edge (edge rule)
: A relationship that exists because a manifest says a field is a
  reference: `EdgeRule(field="team", type="MEMBER_OF", target="teams")`
  turns `team: analytics` into `(person)-[:MEMBER_OF]->(team)`. Resolution
  is *label-gated* — the target key must belong to a node of the target
  dataset, so a key collision across datasets can never stitch the wrong
  things together.

Auto-hydration (the convention layer)
: The zero-configuration counterpart: a field whose value *looks like a
  repo path* (`mentor: people/alice.yaml`) becomes an edge automatically,
  but only if that file actually exists in the same commit and is a node.
  Otherwise the value stays inert data — the compiler doesn't guess. The
  edge type comes from the field name (`mentor` → `MENTOR`).

Pending edge / obligation
: A declared reference whose target doesn't exist yet, under the
  `on_missing="defer"` policy. The node lands, the edge waits, and the plan
  reports the obligation visibly. When the target arrives — even in a
  commit that never mentions the source file — the edge materializes.

Snapshot
: One complete photograph of the graph implied by one commit: every node
  (labels + properties) and every edge, as a plain value that can be
  compared with `==`. The library's whole notion of correctness is equality
  between snapshots produced two different ways.

materialize (the oracle)
: The from-scratch compiler: read one commit's entire tree, apply all the
  rules, produce a Snapshot. It is the *definition* of what the graph
  should be — the expected answer the incremental path is always checked
  against. Also the engine behind cold starts and rules-change refreshes.

compile_delta / changeset
: The incremental compiler: given the previous state and the raw git diff
  between two commits, produce a **changeset** — the list of operations
  (create node, set properties, add/remove label, create/delete edge…)
  plus any warnings, errors, and pending obligations. Touches only the
  changed files plus the derived views.

The oracle invariant
: The headline promise: `apply(previous_state, compile_delta(...))` equals
  `materialize(new_commit)` — after every commit. Incremental compilation
  is only ever a shortcut for a full rebuild, and the test suite holds it
  to that, commit by commit, with no hand-written expected results.

Derived views
: The bookkeeping the compiler *recomputes* each run instead of storing:
  which obligations are still open, which path-like references never
  resolved, what each unchanged node's edges ought to be now. Because
  nothing is stored, nothing can drift out of sync with the data.

Plan
: A changeset addressed by the two commits that produced it, serialized as
  byte-deterministic `plan.json` — operations in execution order,
  annotations, and the exact Cypher statements — plus a human rendering
  that reads like a diff. The reviewable artifact of the whole system.

Five-phase ordering
: The fixed execution order inside every plan: create nodes → update
  properties/labels → create edges → delete edges → delete nodes. Chosen
  once, at design time, so an edge always finds its endpoints and no
  per-plan dependency analysis is ever needed.

Ledger
: A single bookkeeping node in the database, `(:_StagingMeta
  {applied_ref})`, recording which commit the graph currently reflects.
  Applying a plan atomically checks-and-moves it (compare-and-swap), so a
  stale plan physically cannot fire.

`_Staged` / `_key`
: The marker label and property every managed node carries in the
  database — how graphstage addresses its own nodes, and how they stay
  distinguishable from anything else living in the same graph.

Foreign data
: Anything in the database graphstage didn't write. Properties added by
  other tools are preserved through updates; relationships added by other
  tools loudly *block* a managed delete (plans use plain `DELETE`, never
  `DETACH DELETE`) — a deliberate tripwire against silent drift.

Policies (`on_missing`, `on_delete`)
: The two knobs manifests use to soften strictness — `defer` an unresolved
  reference instead of failing, `cascade` a delete's dependent edges
  instead of blocking. The framework defaults are the loud options
  (`fail`, `block`); quiet behavior is always an explicit, versioned line
  in a manifest.

Full-refresh mode
: What the compiler does when a commit touches `manifests/`: since a rules
  change can affect any file, it rebuilds the whole picture from the tree
  (via `materialize`) and diffs it against the current state — still
  emitting a minimal plan. Changing a dataset's *identity rule* this way is
  refused in v0 (see F2 in the {doc}`/docs/tutorial`).

Regime (identity regime)
: One of the two configurations the demo repo builds itself in —
  People keyed by field, or by path — to prove that identity is policy.
  The same commits produce *different correct plans* in each, and both
  columns of that table are tested.

Fixture / demo repository
: The generated git repository under `fixtures/` whose 21 commits are the
  test cases: every behavior in this glossary is a commit there, and the
  {doc}`/docs/tutorial` walks it with real output.

Golden file
: One of the few hand-pinned artifacts in the test suite: exact serialized
  plans (including their Cypher text) for selected commits, plus exact
  error and warning wordings. Everything else is judged by the oracle, not
  by hand-written expectations.
