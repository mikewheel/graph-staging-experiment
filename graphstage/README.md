# graphstage

The package. It compiles the difference between two commits of a data repository into a plan, and applies plans to Neo4j.

## Entry points

| Start | Runs | What happens |
|---|---|---|
| `gse plan <from> <to>` | `__main__.main` → `_cmd_plan` → `plan.build_plan` | Compiles the range, prints the plan, writes `plan.json`. Exit status 2 when the plan holds an error. |
| `gse apply plan.json` | `__main__.main` → `_cmd_apply` → `db.apply_plan` | Runs the plan in one transaction, after checking the ledger. |
| `gse apply --init <ref>` | `__main__.main` → `_cmd_apply` → `plan.build_init_plan` → `db.cold_start` | Compiles the whole tree at one commit and writes it to an empty database. |
| `python -m graphstage` | `__main__.py` | The same command as `gse`. |
| `import graphstage` | `__init__.py` | The library: `materialize`, `compile_delta`, `apply_changeset`, `build_plan`, the manifest classes and the ops. |

![The modules a gse plan and a gse apply pass through, in order](../docs/diagrams/pipeline.svg)

## Modules

| Module | Holds |
|---|---|
| `__main__.py` | The `gse` command: arguments, output, exit statuses, Ctrl-C during an apply |
| `gitio.py` | Reading git: `resolve_commit`, `TreeView` (one commit's files), `git_delta` (the added, modified and deleted paths between two commits) |
| `loader.py` | `load_manifests`: runs the modules under `manifests/` as the commit holds them and collects their `NodeManifest` classes |
| `manifest.py` | What manifests import: `NodeManifest`, `FileContext`, `FieldIdentity`, `PathIdentity`, `EdgeRule`, `canon`. Also the reading of data files and the rules their content must meet |
| `compile.py` | `materialize`, `compile_delta`, `apply_changeset`, `diff_snapshots` |
| `model.py` | `Snapshot` and `NodeRecord`: a graph as a plain value |
| `ops.py` | The seven state ops, the three annotations, and their JSON form |
| `order.py` | `order_state_ops`: the five phases a plan runs in |
| `emit.py` | `emit_op`: one op to one openCypher statement |
| `plan.py` | `Plan`, `build_plan`, `build_init_plan`, `plan_to_json`, `plan_from_json`, `render_plan` |
| `db.py` | `resolve_settings`, `apply_plan`, `cold_start`, `init_ledger` |
| `errors.py` | The exceptions |
| `text.py` | Making file names, values and database messages safe to print and store |

## How a range is compiled

`build_plan(repo, from_ref, to_ref)` makes four calls:

| Step | Call | Result |
|---|---|---|
| 1 | `resolve_commit` on both refs | Two commits |
| 2 | `materialize(repo, from)` | The graph at the starting commit, as a `Snapshot` |
| 3 | `git_delta(repo, from, to)` | A list of `("A" \| "M" \| "D", path)`. Rename detection is off, so a rename is a delete and an add |
| 4 | `compile_delta(prev, repo, from, to, delta)` | A changeset: a list of ops |

### What one file contributes

`_facts_for` evaluates one data file against every manifest of the commit:

| Fact | Comes from |
|---|---|
| Labels | The `label` of each manifest whose `matches(ctx)` returns true. A file no manifest matches is not a node |
| Key | The `identity` of the matching manifests, which must agree. `PathIdentity` when none declares one |
| Properties | Every top-level field of the file |
| Edges | Each `EdgeRule` of the matching manifests, plus every string field that is the path of another data file |

### Two modes

![The incremental mode and the full-refresh mode of compile_delta](../docs/diagrams/compile-modes.svg)

| Mode | Chosen when | Work |
|---|---|---|
| Incremental | The diff has no path under `manifests/` | Reads the old content of the changed files and evaluates every file of the new tree |
| Full refresh | The diff has a path under `manifests/`, or there is no starting commit | Builds the graph at the new commit with `materialize` and compares it with the previous graph by key |

Incremental mode, in order:

1. Load the manifests from the new commit. They are the same at both commits.
2. Evaluate every data file of the new tree. A file outside the diff whose manifests called `ctx.exists()` or `ctx.children()` and would get a different answer in the old tree is compiled as modified.
3. For each changed file, take the old key from its old content and the new key from its new content, and reconcile per key: a key that arrives is a `CreateNode`, a key that stays is `SetProps`, `AddLabel` and `RemoveLabel` as needed, and a key that leaves is a `DeleteNode`. A renamed file whose key is unchanged produces nothing.
4. Resolve the edges of every file, changed or not, against the new set of nodes, and compare each node's edges with the ones it had. An edge whose target arrived in this commit is created here, and one whose target left is deleted.
5. Apply `on_delete` to each deleted node: `block` turns the delete into a `BLOCKED_DELETE` error while another file still refers to the node.

Full-refresh mode makes the same checks on the result: `on_delete="block"` is applied, and a key edited in place gets its warning. A rules change that would give an unchanged file a new key is refused with `REIDENTIFICATION_UNSUPPORTED`.

A changeset that holds a `CompileError` holds no state ops.

### The check on the compiler

![The graph built from scratch at a commit equals the previous graph with the compiled changeset applied](../docs/diagrams/oracle.svg)

```python
apply_changeset(prev, compile_delta(prev, repo, old, new, git_delta(repo, old, new))) == materialize(repo, new)
```

`materialize` is the simple path: every file, every rule, no previous state. The tests hold `compile_delta` to this equation on every commit of the demo repository and on small repositories built for one case each.

## How a plan is applied

![gse apply checks the ledger, runs the statements in five phases and commits, all in one transaction](../docs/diagrams/apply.svg)

| Part | Behaviour |
|---|---|
| Ledger | One node, `(:_StagingMeta {singleton: true, applied_ref})`, holds the commit the graph reflects. `apply_plan` write-locks it, compares `applied_ref` with the plan's `from_ref` and sets it to `to_ref`. A mismatch raises `StalePlanError` and nothing is written. A ledger without `singleton`, from an earlier version, gets it and its constraint here |
| Statements | `order_state_ops` sorts the ops into five phases (create nodes, set properties and labels, create edges, delete edges, delete nodes) and `emit_op` turns each into one statement. The statements are generated again from the plan's ops; the `statements` in `plan.json` are for review |
| Addressing | Every managed node carries the label `_Staged` and its key in the property `_key` |
| Other data | A property graphstage did not write survives each update that does not name it. A relationship graphstage did not write stops the delete of its node, and the apply fails with `ApplyError`. Between two managed nodes, one with the type and direction of an edge in the plan is taken for that edge: creating the edge keeps it, and deleting the edge deletes it |
| Failure | A refused statement, a refused commit or a stop request rolls the transaction back, leaving the graph and the ledger as they were. A connection lost during the commit leaves open whether the plan was applied, and the ledger says which |
| Cold start | `cold_start` creates two uniqueness constraints (`_Staged._key` and the ledger's `singleton`), refuses a database that already has a ledger or managed nodes, then creates the ledger and the whole graph in one transaction |

## Conventions in the code

- Manifest code is a pure function of its `FileContext`: it reads the commit's tree and nothing else.
- Serialized output is deterministic. Every collection is sorted before it is written, and two compiles of one range give the same bytes.
- Compile errors are values. `compile_delta` returns them inside the changeset; `materialize`, which has no changeset to return, raises `CompileFailed` with them.
- Keys, property names and values reach Cypher as parameters. Labels and relationship types are written into the statement text.
- `ops.op_problem` holds the rules for what an op may contain. The plan writer, the plan reader and `emit_op` call it before they use an op.
