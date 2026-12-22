# graphstage

The package. It compiles the difference between two commits of a data repository into a plan, and applies plans to Neo4j.

## Entry points

| Start | Runs | What happens |
|---|---|---|
| `gse plan <from> <to>` | `__main__.main` → `_cmd_plan` → `plan.build_plan` | Compiles the range, prints the plan, writes `plan.json`. Exit status 2 when the plan holds an error. |
| `gse apply plan.json` | `__main__.main` → `_cmd_apply` → `db.apply_plan` | Runs the plan in one transaction, after checking the ledger. |
| `gse apply --init <ref>` | `__main__.main` → `_cmd_apply` → `plan.build_init_plan` → `db.cold_start` | Compiles the whole tree at one commit and writes it to an empty database. |
| `gse --version` | `__main__.main` | Prints the version of the installed package. |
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
| Failure | A refused statement, a refused commit or a stop request rolls the transaction back, leaving the graph and the ledger as they were, and raises `ApplyError` for a refusal. A connection lost during the commit, a commit that brought no new bookmark, or another error of the database at commit, such as `DatabaseUnavailable` from a server that is shutting down, leaves open whether the plan was applied, and the ledger says which |
| Cold start | `cold_start` creates two uniqueness constraints (`_Staged._key` and the ledger's `singleton`), refuses a database that already has a ledger or managed nodes, then creates the ledger and the whole graph in one transaction. An index that an interrupted cold start left under the name of a constraint is replaced, any other index of that name stops the cold start with the driver's `ClientError`, and a constraint of another shape under that name stops it with `LedgerError` |

## Conventions in the code

- Manifest code is a pure function of its `FileContext`: it reads the commit's tree and nothing else.
- Serialized output is deterministic. Every collection is sorted before it is written, and two compiles of one range give the same bytes.
- Compile errors are values. `compile_delta` returns them inside the changeset; `materialize`, which has no changeset to return, raises `CompileFailed` with them.
- Keys, property names and values reach Cypher as parameters. Labels and relationship types are written into the statement text.
- `ops.op_problem` holds the rules for what an op may contain. The plan writer, the plan reader, `emit_op` and the apply call it before they use an op.
- `ops.changeset_problem` holds the rules for which ops a changeset may hold together for one key or one edge. The plan writer, the plan reader and the apply call it on the whole changeset.

## Releases

A release is a commit that carries the tag `v` plus its `__version__`, such as `v0.2.0`. Raise the version when a caller can observe a change: `pip` keeps an installed build until the version changes.

To make a release:

1. Set `__version__` in `__init__.py` and the tag in the install lines of `README.md` and `AGENTS.md`, and list the changes here under the new version.
2. Merge, then push the tag on the merge commit.

### 0.2.2

| Change | 0.2.1 | 0.2.2 |
|---|---|---|
| A commit that the driver reports as done and that brought the session no new bookmark. Neo4j 5.2 to 5.5 and 5.11 and later answer so when they close the connection just before the commit arrives, as after `CALL dbms.killConnection` or during a `docker stop` or restart | `apply_plan` and `cold_start` return with nothing stored, and `gse apply` reports success with exit status 0 | The driver's `IncompleteCommit`, and `gse apply` prints its line for a connection lost during the commit, with exit status 2. A plan from a commit to itself is not checked (SPEC §7) |
| An error of the database at commit other than one that the driver files under `ClientError` or a temporary error of the transaction, such as `DatabaseUnavailable` from a server that is shutting down, which has carried the commit out | `ApplyError`, which says that the transaction was rolled back and the graph and the ledger are unchanged | The driver's `IncompleteCommit`, raised from the database's error. `gse apply` prints `the database answered the commit with <code>: <reason>, so the plan may or may not have been applied`, with exit status 2 |
| A statement of the apply's own that the database refuses inside the transaction: the lock and the move of the ledger, the look for relationships that the plan does not manage, and in a first load the count of the managed nodes and the read and the creation of the ledger | The driver's `Neo4jError` | `ApplyError`, which names the step and has the driver's error as `__cause__` |
| `ApplyError` | No attributes of its own | `code`, the database's status code or `None`, and `retryable`, true where the driver calls the refusal temporary. Both are keyword-only in the constructor, so `ApplyError("message")` works as before |
| `gse apply` after a refusal that the driver calls temporary, such as a deadlock or a wait for the ledger past the server's time limit on locks | For a statement of the plan or the commit, the line `the database refused ...`, without advice. For a statement of the apply's own, such as the lock on the ledger, a line that names the driver's error, such as `TransientError` | The line `the database refused ...`, which names the op or the step, ends with `the database reports the cause as temporary, so run the same command again`. Exit status 2, as before |
| A constraint of the database's own that has the name `graphstage_staged_key` or `graphstage_one_ledger`, on another label or property, on several properties, on relationships, or with no index of its own | A first load goes on without the uniqueness, with exit status 0. An apply to a database that 0.1.0 loaded sets `singleton` on the ledger without its constraint | A first load stops with `LedgerError`, which quotes the constraint and the statement that drops it, before it writes the ledger or a node. The apply goes on and leaves the ledger without `singleton` |
| A relationship that another session deletes while an apply looks for relationships the plan does not manage | `TypeError` | Left out |
| A second name that a manifest module gives itself in `sys.modules` | Stays for the rest of the process | Removed when `load_manifests` returns or raises. `sys.modules.setdefault` and an assignment behave alike (SPEC §2.4) |
| `gse plan A B` where B no longer sets a second name that a module of B imports, or sets it in a module that sorts after the importer | B is compiled with the shared module of A, without an error | `MANIFEST_LOAD_ERROR` with `ModuleNotFoundError`, as in a process of its own |
| An `import` of a second name inside `matches` or the `key` of an identity | Reads the module that stands under the name when the method runs | `MANIFEST_LOAD_ERROR`, whose message says to import at the top of the module |
| An import that leads to a manifest module of another compile, as when two threads compile at once | The other commit's code, without an error | `MANIFEST_LOAD_ERROR` |
| A top-level name for a class that a function of an earlier manifest module made, beside a subclass that gives another `label` or its own `matches` | Loads, and the files that only the class matched lose its label or their node | `MANIFEST_LOAD_ERROR`. The name is left alone when a manifest extends the class with the same `label` and inherits its `matches`. Where the subclass changes them on purpose, `del` the name after the subclass |
| A manifest class, or a function that builds one, kept from another compile in a package, the builtins or an object under a `sys.modules` name | The commit gets the `label` and `matches` of the other compile, or the class is dropped without an error | `MANIFEST_LOAD_ERROR`, except for the forms that SPEC §2.4 lists as not checked: among them a top-level name for a kept class that a `class` statement built, also one that a factory such as `folder` returned, which is still dropped, and a `class` statement on a base that a `type(...)` call of another compile made |

If 0.2.2 refuses the commit that a database is at, no plan can start from it. Move the database to a corrected commit with 0.2.1 before upgrading, or rebuild it afterwards as in step 11 of [AGENTS.md](../AGENTS.md).

New: `scripts/driver_wait.py`, run with `just driver-wait`, which shows whether the installed neo4j driver leaves a thread waiting after a refused statement.

### 0.2.1

| Change | 0.2.0 | 0.2.1 |
|---|---|---|
| A changeset with two ops that the phases run wrongly, such as a `CreateNode` and a `DeleteNode` of one key, two `SetProps` of one property, or one op listed twice (SPEC §4) | Written, read and applied in phase order | `plan_to_json` and `plan_from_json` raise `PlanFormatError`, and `apply_plan` and `cold_start` raise `EmitError` |
| An index of the database's own that has the name `graphstage_staged_key` or `graphstage_one_ledger` | Dropped by a first load, and by an apply to a database that 0.1.0 loaded | Kept, unless it has the form of the index that an interrupted first load leaves (SPEC §7). The first load ends with the driver's `ClientError`, and the apply goes on without the constraint |
| The index that an interrupted first load leaves, in a database that does not show its indexes to the user | Replaced | Kept, and the first load ends with the driver's `ClientError` |
| A statement that the database refuses while other threads use the same driver, with release 6.4.0, 6.4.1 or 5.28.8 of the neo4j driver, or the withdrawn 5.28.7 ([issue 1388](https://github.com/neo4j/neo4j-python-driver/issues/1388)) | A thread can wait for good | Every call returns |
| A top-level name of a manifest module for a class with a `label` that a function of an earlier manifest module of the commit made, and that no manifest extends | The class is dropped, or the module has a `MANIFEST_LOAD_ERROR` for defining no manifest if it has no other | A `MANIFEST_LOAD_ERROR` that names the module that made the class. A subclass of the class is a manifest, as before (SPEC §2.4) |
| `gse --version` | An error | Prints `graphstage` and the version |

New in `graphstage.ops`: `changeset_problem`.

New in `graphstage.db`: `UNIQUE`, the label and the property of each constraint. The clause of `graphstage_one_ledger` in `CONSTRAINTS` calls its node `n`, where it was `m`.

### 0.2.0

Every earlier commit has the version 0.1.0. The tables compare with 28eb41f, of 3 August 2026.

| Compiling | 0.1.0 | 0.2.0 |
|---|---|---|
| `1`, `1.0` and `true`, or `0.0` and `-0.0`, as property values | Equal | Different. An edit from one to another is a `SetProps` |
| `.json` files | Read as YAML, where `1e-05` is a string | Read as strict JSON |
| A repeated field, a field name that is empty or holds a NUL, a blank id, an integer beyond 64 bits | Accepted | A compile error |
| A file that breaks the rules for data files and that no manifest matches | A compile error if a predicate reads it, and a `UnicodeDecodeError` if it is not UTF-8 | Ignored |
| A field with the path of a data file | An edge, if the path has only ASCII letters, digits, `.`, `_` and `-` and starts with neither `.` nor `-` | An edge |
| `matches` | Can return any value | Must return `True` or `False` |
| What `matches` writes into `ctx.data()` | Reaches the node | Is dropped |
| A `label`, `identity`, `edges` or `on_delete` that `matches` sets on its manifest | Takes effect | Has no effect. Each is read once, when the manifest is loaded |
| An exception in manifest code | Reaches the caller, if it comes from `matches` or the identity | A `MANIFEST_LOAD_ERROR` |
| A manifest that imports a module of the repository | Reads it from the working directory, if Python finds it there | A `MANIFEST_LOAD_ERROR` |
| `edges` that is no list or tuple, an `EdgeRule` without a field name, a manifest class without a module-level name of its own | Accepted | A `MANIFEST_LOAD_ERROR` |
| An annotation in a manifest with a name that the manifest does not import | Accepted | A `MANIFEST_LOAD_ERROR` on Python 3.12 and 3.13 |
| A dataclass in a manifest, or an empty `manifests/__init__.py` | A `MANIFEST_LOAD_ERROR` | Accepted |
| A manifest class that a function of an installed package makes | Dropped, or a `MANIFEST_LOAD_ERROR` if the module has no other | A manifest of the module |
| `REIDENTIFICATION_UNSUPPORTED` | For an edit of a declared identity | For a manifest edit that gives an existing file another key |
| A label that depends on `ctx.exists()` or `ctx.children()` | Stays when only the other files change | Follows them |
| `on_delete="block"` in a commit that also edits or moves the file that refers to the deleted one, or edits a manifest | Not applied | Applied |
| Errors of a commit | All at once, except in a first load or when the commit edits a manifest | In the rounds of SPEC §3.4 |
| Pending references in a plan | Those of files that the range changes or whose edges it changes, and none in a first load or when the commit edits a manifest | All |
| Warnings | `REIDENTIFICATION`, unless the commit edits a manifest | `REIDENTIFICATION` for any commit, and `NO_MANIFESTS` |
| Pending references and warnings beside an error of round 1 | Listed | Left out |

| Plans and the library | 0.1.0 | 0.2.0 |
|---|---|---|
| `plan_from_json` and `op_from_dict` | Take a field of any type, and raise `KeyError`, `TypeError` or `ValueError` | Check every field, and raise `PlanFormatError`, a `ValueError` |
| `plan_to_json` | Writes any op and any ref | Raises `PlanFormatError` for an op that breaks the rules of SPEC §4, and for a ref that is not a full commit id |
| `emit_op` | Refuses an empty name | Raises `EmitError` for an op that breaks those rules |
| A list or a tuple as a property value of a `NodeRecord`, `CreateNode` or `SetProps` | The caller's own object | A copy, which is a list |
| One string as the `labels` of a `NodeRecord` or a `CreateNode`, or as the `unset` of a `SetProps` | Each letter becomes a name | `TypeError` |
| A tuple or a generator as the `changeset` of a `Plan` | Kept as it is | Becomes a list |
| An item of a changeset that is no op | Dropped | `TypeError` |
| `LoadedManifest` | Holds `dataset`, `qualname` and `manifest` | Also holds what the manifest declares, and its constructor requires it: `label`, `identity`, `identified_by`, `edges` and `on_delete` |
| A label or a relationship type that is a member of a `(str, Enum)` class | Written into the Cypher text by its name, except in a `CreateNode` | Written by its value |
| The statements for a `SetProps` | A `SET`, and a `REMOVE` for the removed properties | One `SET`, with the removed properties as nulls in `$set` |
| `FileContext.data()` of a file that breaks the rules for data files | Raises `DataFileError` | Returns the values as parsed, or `{}` for text that is no mapping |
| `compile_delta` with a previous state that lacks the node of a file | `ValueError` | `StateMismatchError`, a `ValueError` |
| A ref that names no commit | A `KeyError` or `ValueError` from pygit2 | `UnknownRefError` |
| `IDENTIFIER_RE` and `PATH_REF_RE` | Anchored with `^` and `$` | Anchored with `\A` and `\Z`. `PATH_REF_RE` takes a path with any characters, and `manifest.is_path_reference` also refuses the segments `.` and `..` |
| `graphstage.cli` | The command line | Now `graphstage.__main__` |
| `gitio.read_blob`, `gitio.tree_paths` and `gitio.DATA_FILE_RE` | Read a file, list every path of a tree, and match the path of a data file | Gone. `TreeView.read` reads a file, and `TreeView.data_paths` lists the data files |
| pygit2 | 1.18 or newer | 1.20 or newer, which reads a diff with a file name that is not UTF-8 |
| `gse` on an error | A traceback, or a message with exit status 1 or 2 | A message with exit status 2 |
| Ctrl-C during a `gse apply` | A traceback | A message with exit status 130 |
| What `gse` prints | `[target absent]` after a pending reference, and `cold start applied` after a first load | `[unresolved]`, and `cold start applied: 2 node(s), 1 edge(s)` after the pending references and the warnings |

| Database | 0.1.0 | 0.2.0 |
|---|---|---|
| The ledger node | Holds `applied_ref` | Also holds `singleton: true`, under a uniqueness constraint. The next apply adds both to an older database, unless its user may not create constraints |
| `apply_plan` without a ledger | `StalePlanError` | `LedgerError` |
| A plan with a ref that is not a full commit id | The ref is compared with the ledger, or written to it, as it stands | `LedgerError` |
| Two applies at once from the same commit | Both go through | The second raises `StalePlanError` |
| A statement that the database refuses | The driver's exception | `ApplyError` |
| `init_ledger` on a database that has managed nodes and no ledger | Adds to them | `LedgerError` |
| An address with no host, or with a scheme such as `http` | Goes to the driver | `resolve_settings` raises `ValueError` |

New in `graphstage.__all__`: `ApplyError`, `ApplyInterrupted`, `MissingObjectError`, `PlanFormatError`, `StateMismatchError`, `UnknownRefError`, `Value`, `describe_annotation`, `describe_op`, `render_cold_start` and `same_scalar`.

New in `graphstage.db`: `cold_start`, and the argument `stopped` of `apply_plan` and `init_ledger`.

A database loaded by 0.1.0 can differ from the graph that 0.2.0 gives for the same commit. A plan leaves the difference in place, and the check script in step 3 of [AGENTS.md](../AGENTS.md) reports it. A data repository with older copies of the script and of `AGENTS.md` needs both replaced. To remove the difference, rebuild the database as in step 11. If 0.2.0 refuses the commit, no plan can start from it: correct the files in a new commit before the rebuild.
