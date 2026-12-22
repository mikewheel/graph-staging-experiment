# graphstage reference

What the compiler reads, what it produces and what it refuses. Section numbers are stable: the code and the tests cite them as `SPEC §n`.

## 1. State model

```python
Scalar = str | int | float | bool
Value = Scalar | list[Scalar]        # data files give scalars only (§1.3, §4)
Key = str
Edge = tuple[Key, str, Key]          # (source key, relationship type, target key)

@dataclass(frozen=True)
class NodeRecord:
    labels: frozenset[str]
    props: dict[str, Value]

@dataclass(frozen=True)
class Snapshot:
    nodes: dict[Key, NodeRecord]
    edges: frozenset[Edge]
```

A `Snapshot` is the graph one commit implies.

| Part | Rule |
|---|---|
| Node | One data file that at least one manifest matches |
| Key | The node's identity. Keys share one namespace across the whole repository, and two files that resolve to one key are a `DUPLICATE_KEY` error |
| Labels | The `label` of every manifest that matches the file, computed again on every compile |
| Properties | Every top-level field of the file, including the fields that hold references |
| Edge | Derived from a property: a declared rule or a path reference (§1.1). Edges carry no properties, and two nodes have at most one edge of a type in each direction |
| Equality | Two property values are equal when they have the same type and the same value. `true`, `1` and `1.0` are three values, and so are `0.0` and `-0.0`. Lists are equal when their elements are, in order |

### 1.1 Reference resolution

| | Declared rule | Path reference |
|---|---|---|
| Written as | `EdgeRule(field, type, target)` in a manifest | Nothing: any string field whose value is the path of a data file |
| Field value | The key of the target node. A value of another type is converted with `str()` | A relative path ending in `.yaml`, `.yml` or `.json`, with no empty, `.` or `..` segment |
| Resolves when | A node with that key exists and carries a label of the `target` dataset | The path is a data file in the commit and that file is a node |
| Target key | The field value | The key of the file at that path |
| Edge type | The rule's `type` | `canon(field)`: `mentor` gives `MENTOR`, `reportsTo` gives `REPORTS_TO`, `works-with` gives `WORKS_WITH` |
| Unresolved | `on_missing="fail"`: a `DANGLING_REF` error. `on_missing="defer"`: a `PendingEdge` | The value stays a plain property |

A field with a declared rule is never read as a path reference. `canon` keeps ASCII letters and digits only, and a field name that has none gives no edge.

### 1.2 Derived views

Open obligations and unresolved path references are computed from the properties on every compile and stored nowhere. Each compile resolves the references of every file of the target commit, so:

- an edge is created in the commit that adds its target, even when the source file is unchanged;
- an edge is deleted in the commit that removes its target, re-keys it or takes away the label a rule requires;
- every plan without an error lists every obligation that is open at its target commit.

### 1.3 Input discipline

A candidate data file is a path ending in `.yaml`, `.yml` or `.json` outside `manifests/`. Every other file is ignored. A candidate that no manifest matches is ignored too, whatever it holds.

A file that a manifest matches must be a flat mapping of field names to scalars. One that is empty, or holds only `null`, has no fields. Each row is a `PARSE_ERROR` naming the file:

| Content | Example |
|---|---|
| Text that does not parse, or is not UTF-8 | |
| A top level that is not a mapping | a list, a bare string |
| A value that is not a string, number or boolean | a list, a nested mapping, `null`, an empty value, an unquoted date |
| A float that is not finite | `.inf`, `.nan` |
| An integer outside 64 bits | |
| A field name that is repeated, empty, not a string, or `_key` | |
| A symbolic link in place of a regular file | |
| More than 100 levels of nesting, or more than 1,000,000 keys and values with each YAML alias counted as a copy of what it names | |

A `.json` file is strict JSON. A `.yaml` or `.yml` file is YAML 1.1 as PyYAML's safe loader reads it:

| Unquoted text | Read as |
|---|---|
| `yes`, `no`, `on`, `off`, `true`, `false`, also capitalized or in upper case | A boolean |
| `0123`, `0x1F`, `1_000` | The integers 83, 31 and 1000 |
| `12:30:00` | The integer 45000 |
| `2024-01-15` | A date, which is refused |
| `1e3` | The string `1e3` |

Quote any text that could be read as another type.

`ctx.data()` returns `{}` for a file that does not parse, so a predicate can test the content of any file. A file matched only by its content is therefore not a node while it is unreadable, and no error names it.

Reserved names: the property `_key` and the labels `_Staged` and `_StagingMeta`.

## 2. Manifests

A manifest is a `NodeManifest` subclass in a Python file under `manifests/` of the data repository. The compiler reads manifest code from the commit it compiles, so a change of rules is a commit like any other.

```python
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="defer")]
    on_delete = "block"

    def matches(self, ctx):
        return ctx.path.startswith("people/")
```

| Attribute | Value | Default |
|---|---|---|
| `label` | The label of matching nodes: a letter followed by letters, digits and underscores | required |
| `identity` | `FieldIdentity("field")`, `PathIdentity()` or `None` | `None` |
| `edges` | A list or tuple of `EdgeRule` | `()` |
| `on_delete` | `"block"` or `"cascade"` (§3.5) | `"block"` |
| `matches(ctx)` | Whether the manifest claims the file. It must return `True` or `False` | required |

### 2.1 FileContext

`matches` and the identity strategies see one file through a `FileContext`:

| Member | Returns |
|---|---|
| `ctx.path` | The file's path from the repository root |
| `ctx.data()` | The top-level fields as a dict; `{}` when the file does not parse to a mapping |
| `ctx.raw()` | The file's bytes |
| `ctx.exists(path)` | Whether the commit holds a file or folder at `path`, written without a leading slash |
| `ctx.children(path)` | The sorted paths directly inside a folder; `[]` for anything else. `""` is the root |

A file whose manifests called `exists` or `children` is compiled again whenever one of those answers changes, so its labels and key follow the tree.

### 2.2 Identity

| Strategy | Key | A file rename | An edit of the `id` field |
|---|---|---|---|
| `FieldIdentity("id")` | `str()` of the field's value | Changes nothing | Deletes the node and creates another, with a `REIDENTIFICATION` warning |
| `PathIdentity()` | The file's path | Deletes the node and creates another | Updates a property |

- Every matching manifest that declares an identity must give the same key, or the file is an `IDENTITY_CONFLICT`.
- A file whose matching manifests declare none is keyed by `PathIdentity`.
- A missing or blank identity field is a `MISSING_IDENTITY_FIELD`.

### 2.3 EdgeRule

| Argument | Meaning |
|---|---|
| `field` | The field that holds the target's key |
| `type` | The relationship type: a letter followed by letters, digits and underscores |
| `target` | The dataset of the target: the name of a manifest module, so `"teams"` is `manifests/teams.py`. The target node must carry the label of a manifest in that module |
| `on_missing` | `"fail"` (default) or `"defer"` |

One field gives at most one edge per rule. A relationship that needs properties of its own is modelled as a node with two references.

### 2.4 Loading

| Rule | Detail |
|---|---|
| Modules | Every `.py` file under `manifests/`, in sorted path order. The dataset name is the path below `manifests/` without `.py` |
| Manifests of a module | The `NodeManifest` subclasses the module defines and binds to a top-level name. One that a function of a package makes counts. One that the module imports, or that a module it imports has at its top level, belongs to the package. To make a manifest of such a class, subclass it: `class Teams(acme.Teams): pass`. The loader sets the attribute `__graphstage_run__` on each manifest class that a `class` statement builds. `import acme` does not import `acme.people`, so write `from acme import people` before an alias such as `Base = people.Person` |
| A module with no manifest | A `MANIFEST_LOAD_ERROR`, except for `__init__.py` |
| Imports | The standard library, graphstage and installed packages. An `import` statement that is relative, or that reads a module from the repository's working directory, is refused. `importlib` is not checked |
| Code that manifest modules share | A manifest module can give itself a second name, `sys.modules["shared_rules"] = sys.modules[__name__]`, and the modules after it in path order import it under that name, with an `import` statement at the top of the module. The name lasts until the manifests of the commit have loaded: the loader removes it then, or when the load fails, so `setdefault` does what the assignment does, and a commit that imports the name before one of its own modules has set it has a `MANIFEST_LOAD_ERROR` with Python's `ModuleNotFoundError`. An `import` of the name inside `matches` or `key` runs when the name is gone, and is a `MANIFEST_LOAD_ERROR` that names the method. The name is for the module itself: another object that a module puts in `sys.modules` stays there for the later compiles of the process. [docs/shared-manifest-code.md](docs/shared-manifest-code.md) shows the rules for shared code on examples |
| A class that shared code makes | A class that a function of the shared module makes for another module belongs to the module with the function. The other module subclasses it: `class Things(folder("Thing", "things/")): pass`. A top-level name bound to such a class with a `label` is a `MANIFEST_LOAD_ERROR`, because the class would leave its label out of the graph when dropped. The name is left alone when a manifest of the module, or of a module before it, extends the class, gives the same `label` and inherits `matches`. A subclass that overrides an attribute which `matches` reads is such a manifest. A subclass that replaces the `label`, or that widens `matches` with `super().matches(ctx) or ...`, is not such a manifest, even where the class is meant only as its base; `del Base` after the subclass removes the name |
| Code of another compile | A compile takes its rules from the manifest modules that it ran. Each of these is a `MANIFEST_LOAD_ERROR`: an `import` statement that leads to a manifest module of another compile; a `class` statement that builds a manifest class in a function of another compile, which a package, the builtins or an object in `sys.modules` has kept; a class on a base that a `class` statement of another compile built; a top-level name for a class with a `label` that a `type(...)` call of another compile made. Two threads that compile at once, and share code under one name with `import` statements, each get the graph of their own commit or a `MANIFEST_LOAD_ERROR`. Not checked: a top-level name for a kept class that a `class` statement built, also one that a factory such as `folder` returned, which drops the class without an error, or stops a module with no other manifest with `defines no NodeManifest subclass`; a class that a `type(...)` call of another compile of the same module made from the code of packages alone; a `class` statement on a base that a `type(...)` call of another compile made, also one that a kept function makes with `type(...)`, which gives the class that compile's `label` and `matches`; a kept function that builds no class; a module read with `importlib` or from `sys.modules` |
| Checks | An invalid `label`, `identity`, `on_delete` or `edges`, a rule whose `target` names no module, and any exception while the module runs are `MANIFEST_LOAD_ERROR`. The compiler reads the four declarations once |
| No manifests | The commit compiles to an empty graph with a `NO_MANIFESTS` warning |

Manifest code must be a pure function of the `FileContext` members in §2.1: no file system, clock, network or randomness, and no state kept between calls. The compiler does not enforce this. A manifest that answers differently on a second run gives a wrong plan, or a `StateMismatchError` where the two answers contradict each other. Manifest code runs with the privileges of the process that compiles, so compile only repositories whose manifests are trusted.

## 3. Compilation

### 3.1 `materialize(repo, ref) -> Snapshot`

Builds the graph of one commit from nothing: load the manifests, evaluate every candidate file (labels, key, properties), then resolve every reference. The result depends on the repository and the commit alone. A commit that does not compile raises `CompileFailed` with its errors.

### 3.2 `compile_delta(prev, repo, old_ref, new_ref, delta) -> Changeset`

Compiles the change from one commit to another into a list of ops (§4). `prev` is the graph at `old_ref` and `delta` is `git_delta(repo, old_ref, new_ref)`: a list of `("A" | "M" | "D", path)` with rename detection off, so a rename is a delete and an add.

| Step | Rule |
|---|---|
| Old key | For a modified or deleted file, identity is resolved on the file's old content |
| New key | For an added or modified file, identity is resolved on its new content |
| Reconciliation | Per key. A key on both sides is one node, updated in place, whichever paths it was read from |
| Old properties | Taken from `prev` |
| References | Resolved for every file of the new commit (§1.2) |

A modified file whose key changes gives a `REIDENTIFICATION` warning. Its old node is deleted, unless another file takes the old key, and a node is created, unless the graph already holds the new key. A file that is moved and given a new key in one commit is a delete and an add, and gives no warning.

With a `prev` or a `delta` of other commits the changeset can be wrong. `StateMismatchError` is raised only where the compile meets a key or a path that does not fit.

### 3.3 Mode selection

| Mode | Chosen when | Method |
|---|---|---|
| Incremental | The diff has no path under `manifests/` | §3.2 |
| Full refresh | The diff has a path under `manifests/`, or `old_ref` is `None` | `materialize(repo, new_ref)`, compared with `prev` by key |

Full refresh applies the delete policy, and for a commit that compiles it gives the same warnings as incremental mode. A rules change that gives a new key to a file that did not change is refused with `REIDENTIFICATION_UNSUPPORTED`.

### 3.4 Errors

`compile_delta` reports errors as `CompileError` ops inside the changeset. A changeset with an error has no state ops. Errors arrive in rounds, and a round is reported once the one before it is clear:

1. Problems with a manifest or a file: `MANIFEST_LOAD_ERROR`, `PARSE_ERROR`, `MISSING_IDENTITY_FIELD`, `IDENTITY_CONFLICT`, `DUPLICATE_KEY`. A manifest module that does not load, and manifest code that raises on a file, end the compile and are reported alone. Where the compiler runs the rules of one commit over the version of a file in the other, to tell whether a rules change moved a key or which policy governs a delete (§3.3, §3.5), a rule that raises counts as one that does not match the file and gives it no key.
2. Problems between nodes: `DANGLING_REF` and `BLOCKED_DELETE`. Full refresh reports `DANGLING_REF`, `REIDENTIFICATION_UNSUPPORTED` and `BLOCKED_DELETE` one kind at a time, in that order.

`materialize` raises the errors of round 1, or else the `DANGLING_REF` errors.

### 3.5 Deletes

A node is deleted when no file of the new commit resolves to its key. Its outgoing edges are deleted with it. Edges into it are deleted because their sources no longer resolve.

The policy comes from the manifests of the target commit that match the node's old file, or from those that last matched it if none does:

| `on_delete` | Effect |
|---|---|
| `"block"` on any of them | The delete is a `BLOCKED_DELETE` error while a surviving file still refers to the node and that reference continues an edge the node had. The error lists the edges |
| `"cascade"` on all of them | The delete is allowed, and a reference that remains is an unresolved one (§1.1) |

A reference written in the same commit as the delete does not hold the node, and neither does one that was repointed in it. If the commit also deletes or re-keys another node that had an edge into the deleted one, a new reference does hold it, because it may be the old reference in a renamed file.

### 3.6 `apply_changeset(prev, changeset) -> Snapshot`

Applies the state ops of a changeset to a snapshot in phase order (§5). It raises `PlanUnappliable` for a changeset that holds an error, and `ValueError` for an op whose precondition fails, such as creating a node that exists. `diff_snapshots(prev, new)` returns the ops that turn one snapshot into another.

## 4. Ops

State ops, each one statement against the database:

```python
CreateNode(key, labels, props)
DeleteNode(key)
SetProps(key, set, unset)        # properties to write, property names to remove
AddLabel(key, label)
RemoveLabel(key, label)
CreateEdge(src_key, type, dst_key)
DeleteEdge(src_key, type, dst_key)
```

Annotations, which change nothing:

```python
PendingEdge(src_key, type, dst_key_ref)    # a deferred reference that is still unresolved
CompileWarning(code, subject, detail)
CompileError(code, subject, detail)        # a plan with one cannot be applied
```

The compiler gives, per key, a `CreateNode`, a `DeleteNode`, or one `SetProps` and any number of `AddLabel` and `RemoveLabel`. Per edge it gives a `CreateEdge` or a `DeleteEdge`. The ops run in the order of §5, whatever order the list has, so a changeset with two ops that this order would run wrongly is refused:

| Refused in one changeset | In the order of §5 it would |
|---|---|
| A `CreateNode` and a `DeleteNode` of one key | Create the node and then delete it |
| An `AddLabel` and a `RemoveLabel` of one label on one key | Add the label and then remove it |
| A `CreateEdge` and a `DeleteEdge` of one edge | Create the edge and then delete it |
| Two `CreateNode` of one key | Give the node the labels of both and the properties of the one that runs later in the phase |
| Two `SetProps` of one key that name the same property | Let the one that runs later in the phase decide the property |
| Two `DeleteNode` of one key, two `AddLabel` or two `RemoveLabel` of one label on one key, two `CreateEdge` or two `DeleteEdge` of one edge | Make one change twice |
| A `CreateEdge` from or to a node that a `DeleteNode` deletes | Leave the node with a relationship, which stops its delete |
| A `DeleteEdge` from or to a node that a `CreateNode` creates | Delete an edge of a node that did not exist |

A `CreateNode` or a `DeleteNode` passes beside a `SetProps`, an `AddLabel` or a `RemoveLabel` of its key: the phases update a node after they create it and before they delete it. Two `SetProps` of one key pass when no property is named in both.

`plan_to_json` and `plan_from_json` raise `PlanFormatError` for a refused changeset, and `apply_plan` and `cold_start` raise `EmitError`. The message names the key, the property, the label or the edge, and the two ops. `apply_changeset` and `order_state_ops` take a changeset without this check.

The joined changesets of two ranges can hold such a pair. Compile the whole range instead.

Each state op is held to the rules below, whether the compiler, a caller or a plan file gives it:

| Part of an op | Rule |
|---|---|
| Key | A string of valid Unicode |
| Label, relationship type | A string that is not empty and holds no NUL, backtick or backslash. The labels `_Staged` and `_StagingMeta` are reserved |
| Property name | A string that is not empty and holds no NUL. `_key` is reserved |
| Property value | A string of valid Unicode, an integer that fits 64 bits, a finite float or a boolean, or a flat list of such values of one type. The list can be empty |

`plan_to_json` and `plan_from_json` raise `PlanFormatError` for an op that breaks one, and for an annotation with a field that is no string. `emit_op` raises `EmitError`. The message names the property and the type of its value.

| Error | Raised when | Fix |
|---|---|---|
| `PARSE_ERROR` | A matched file breaks §1.3 | Correct the file |
| `MISSING_IDENTITY_FIELD` | The field of a `FieldIdentity` is absent or blank | Add the field |
| `IDENTITY_CONFLICT` | Manifests matching one file give different keys | Make the identities agree, or narrow a predicate |
| `DUPLICATE_KEY` | Two files resolve to one key | Change one key |
| `DANGLING_REF` | A declared reference under `on_missing="fail"` has no target | Add the target, correct the value, or use `on_missing="defer"` |
| `BLOCKED_DELETE` | A node under `on_delete="block"` is deleted while files still refer to it | Change the referring files in the same commit, or keep the node |
| `REIDENTIFICATION_UNSUPPORTED` | A rules change would re-key unchanged files | §11 |
| `MANIFEST_LOAD_ERROR` | A manifest module fails to load or declares something invalid, or manifest code raises on a file | Correct the manifest |

| Warning | Raised when |
|---|---|
| `REIDENTIFICATION` | A modified file's key changed (§3.2) |
| `NO_MANIFESTS` | The target commit declares no manifest |

## 5. Ordering

`order_state_ops` sorts a changeset into five phases, and by canonical JSON within a phase:

| Phase | Ops |
|---|---|
| 1 | `CreateNode` |
| 2 | `SetProps`, `AddLabel`, `RemoveLabel` |
| 3 | `CreateEdge` |
| 4 | `DeleteEdge` |
| 5 | `DeleteNode` |

An op needs other things to exist and uses no value another op produces, so the order between op types is fixed: nodes exist before the edges that join them, and edges are gone before their nodes.

The one database constraint the order relies on is the uniqueness of `_key` on `_Staged` nodes. A constraint added by others can reject a state that exists only part-way through a plan, and the apply then fails.

## 6. Emit

Every managed node carries the label `_Staged` and its key in the property `_key`. One op is one statement:

```
CreateNode : MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key
             SET n:L1:L2
SetProps   : MATCH (n:_Staged {_key: $key}) SET n += $set
AddLabel   : MATCH (n:_Staged {_key: $key}) SET n:L
RemoveLabel: MATCH (n:_Staged {_key: $key}) REMOVE n:L
CreateEdge : MATCH (a:_Staged {_key: $src}), (b:_Staged {_key: $dst})
             MERGE (a)-[:T]->(b)
DeleteEdge : MATCH (a:_Staged {_key: $src})-[r:T]->(b:_Staged {_key: $dst})
             DELETE r
DeleteNode : MATCH (n:_Staged {_key: $key}) DELETE n
```

- Keys, property names and values are parameters. A removed property is a `null` in `$set`.
- A `SetProps` that sets a property to `0.0` or `-0.0` removes it first, in one statement: `SET n += $zeros, n += $set`. Neo4j takes the two as equal and skips a write of one over the other. On Neo4j 2026.11 the removal does not help: an apply that changes `0.0` to `-0.0`, or back, leaves the old value, and the database differs from the commit until a first load writes the node again.
- Labels and relationship types are written into the text. A name that is not a plain identifier is quoted with backticks, which is why one that holds a backtick or a backslash is refused (§4).
- `DeleteNode` is a plain `DELETE`, which fails on a node that still has relationships.

The statements are openCypher and are tested against Neo4j 5.

## 7. Apply

The ledger is one node, `(:_StagingMeta {singleton: true, applied_ref})`, holding the full id of the commit the graph reflects.

`apply_plan(driver, plan)` runs one transaction:

1. Write-lock the ledger node and read `applied_ref`. If it differs from the plan's `from_ref`, raise `StalePlanError`. Otherwise set it to the plan's `to_ref`.
2. Run the plan's statements in phase order.
3. Commit.

| Situation | Result |
|---|---|
| The plan holds a `CompileError` | `PlanUnappliable`, before any connection |
| An op breaks the rules of §4, or two ops do not go together (§4) | `EmitError`, before any connection |
| A ref of the plan is not a full commit id | `LedgerError`, before any connection |
| No ledger, more than one, or one whose `applied_ref` is missing or not a full commit id | `LedgerError` |
| The ledger has no `singleton`, because an earlier version created it | The apply creates the constraint `graphstage_one_ledger` and sets `singleton`. If the database refuses the constraint, as it does to a user who may not change its schema, or holds another constraint under that name, the plan is applied without either, and the next apply tries again |
| Two applies start from the same commit | The second waits for the first, then gets `StalePlanError` |
| The database refuses a statement inside the transaction, or refuses the commit with an error that the driver files under `ClientError`, or with a temporary error of the transaction, whose code starts with `Neo.TransientError.Transaction.` | `ApplyError`, which names the op of a refused plan statement or the step of a statement of the apply's own; the transaction is rolled back |
| The connection is lost during the commit, the commit returns without a new bookmark, or the database answers the commit with another error, such as `DatabaseUnavailable`, or a cluster's `NotALeader`, which the driver files under `TransientError` | The driver's `IncompleteCommit`, raised from the database's error where there is one. The plan may or may not have been applied, and the ledger says which: applying it again is refused if it was |
| The database refuses the user, the database name or a statement before the transaction opens, as with a wrong password | The driver's `Neo4jError`. The graph and the ledger are unchanged |
| The connection cannot be made, or is lost before the commit | The driver's `DriverError`, or a `ValueError` for an address that it cannot resolve. The graph and the ledger are unchanged |
| A node to delete has a relationship the plan does not manage | `ApplyError` naming the node and the relationship types |
| The `stopped` function returns true between two statements | `ApplyInterrupted`; the transaction is rolled back |

An `ApplyError` for a refusal by the database reads `the database refused <op or step>: <the database's message>; the transaction was rolled back, so the graph and the ledger are unchanged`.

| Call | Steps of its own that the message can name |
|---|---|
| `apply_plan` | `the lock on the ledger`, `the move of the ledger`, `the look for relationships that the plan does not manage` |
| `cold_start` | `the count of the managed nodes`, `the read of the ledger`, `the creation of the ledger` |
| Both | `the plan at commit` |

| On an `ApplyError` | For a refusal by the database | Otherwise, as for a relationship the plan does not manage |
|---|---|---|
| `code` | The database's status code, such as `Neo.TransientError.Transaction.DeadlockDetected` | `None` |
| `retryable` | The driver's `is_retryable()` for the refusal. True for a deadlock and for a wait that ran past the server's time limit on locks, where the same call can succeed when it is made again. False for a transaction that an operator or a time limit on transactions ended, and for a permission that the user lacks | `False` |
| `__cause__` | The driver's exception | `None` |

Making the call again is safe, because the ledger refuses a plan that was applied. After a wait behind another apply, the second call usually gets `StalePlanError`, since that apply has moved the ledger.

Neo4j answers a commit that changed the database with a new bookmark, a string that names the newest transaction of the database, and the driver keeps the latest one on the session. `apply_plan` and `cold_start` compare the session's bookmarks before the commit with those after it:

| The driver's commit returns | Result |
|---|---|
| With a new bookmark | The call returns |
| Without one | The driver's `IncompleteCommit`, since the server has not confirmed the commit |
| Without one, for a plan whose `from_ref` equals its `to_ref` | The call returns. A plan that `gse plan` compiles from a commit to itself changes nothing, and a commit that changed nothing brings no new bookmark on Neo4j 5 |

On Neo4j 5.2 to 5.5 and 5.11 and later, a commit returns without a new bookmark when the server has closed the connection after its answer to the last statement and before the commit arrives, as `CALL dbms.killConnection` and a shutdown make it do: the server has rolled the transaction back, and still sends an answer that the driver takes for one to the commit. Neo4j 5.6 to 5.10 close the socket there, and the driver raises. Neo4j 5.1 carries the commit out after `dbms.killConnection`.

A server that is shutting down when the commit arrives carries the commit out and answers `DatabaseUnavailable`.

`cold_start(driver, plan)` starts a database from a plan with no `from_ref`, as `build_init_plan` makes. It creates two uniqueness constraints, `graphstage_staged_key` on `_Staged._key` and `graphstage_one_ledger` on the ledger's `singleton`, then in one transaction refuses a database that has a ledger or `_Staged` nodes, creates the ledger at the plan's commit and runs the plan.

Neo4j builds the index of a constraint first, under the constraint's name, and refuses the constraint while an index of that name stands without one:

| Index of the name `graphstage_staged_key` or `graphstage_one_ledger` that no constraint owns | Result |
|---|---|
| A RANGE index on the nodes of the constraint's label, over its one property, as an interrupted load can leave behind | Dropped, and the constraint is created |
| Any other index, and one that the database does not let the user read with `SHOW INDEXES` | Kept. `cold_start` raises the driver's `ClientError` with the code `Neo.ClientError.Schema.IndexWithNameAlreadyExists`, whose message names the index, before it writes the ledger or a node. `apply_plan` goes on without the constraint |

`CREATE CONSTRAINT ... IF NOT EXISTS` goes by the name, so Neo4j keeps another constraint that has one of the two names and reports no error. Each constraint is read back with `SHOW CONSTRAINTS` once it is created:

| Constraint of the name `graphstage_staged_key` or `graphstage_one_ledger` | Result |
|---|---|
| On the nodes of the constraint's label, over its one property, with an index that it owns: a uniqueness constraint or a node key | The load goes on |
| Any other: on another label or property, on more than one property, on relationships, or one that owns no index | Kept. `cold_start` raises `LedgerError`, whose message quotes the constraint and gives the statement that drops it, before it writes the ledger or a node. `apply_plan` goes on without the constraint of its own, and leaves the ledger without `singleton` |
| None, where a constraint of another name already holds the property unique and Neo4j creates no second | The load goes on |
| One that the database does not let the user read | The load goes on |

Each call opens a session of its own, so threads that share one driver can call `apply_plan` and `cold_start` at the same time.

Data of other origin in the same database:

| Kind | Treatment |
|---|---|
| A property or a label graphstage did not write, on a managed node | Kept until a commit gives the node one of that name, or deletes the node |
| A relationship graphstage did not write, on a managed node | Stops the delete of that node, and the apply fails |
| A relationship between two managed nodes with the type and direction of an edge in the plan | Taken for that edge, whoever wrote it. `CreateEdge` leaves it in place with its properties, and `DeleteEdge` deletes every one of them |
| A node without the `_Staged` label | Left alone |

Settings come from the environment, and from `.env` in the current folder for variables the environment lacks:

| Variable | Default |
|---|---|
| `LOCAL_NEO4J_URI` | `neo4j://127.0.0.1:7687`; the scheme is one of `neo4j`, `neo4j+s`, `neo4j+ssc`, `bolt`, `bolt+s`, `bolt+ssc` |
| `LOCAL_NEO4J_USER` | `neo4j` |
| `LOCAL_NEO4J_PASSWORD` | empty |

Inside a container (`IN_CONTAINER=1`, or `/.dockerenv` exists) a `localhost`, `127.0.0.1` or `0.0.0.0` host is replaced with `host.docker.internal`.

## 8. Invariants

| Invariant | Statement |
|---|---|
| Oracle | `apply_changeset(prev, compile_delta(prev, repo, old, new, git_delta(repo, old, new))) == materialize(repo, new)` whenever the changeset has no error |
| Idempotence | `diff_snapshots(s, s) == []`, and a range that changes no file compiles to no state ops |
| Determinism | The same repository and refs give the same `plan.json`, byte for byte |
| Squash equals fold | A plan over a range, applied to the graph at its start, gives the same graph as the plans of its commits applied in turn |
| Same errors | `compile_delta` and `materialize` report the same errors for a commit, apart from `BLOCKED_DELETE` and `REIDENTIFICATION_UNSUPPORTED`, which depend on the graph before it |

## 9. Demo repository

`tests/support/fixture_repo.py` builds a repository of 21 commits with fixed ids, each showing one behaviour. The code and the tests name its commits by label, `A0` to `F2`. [tests/README.md](tests/README.md) lists them.

## 10. Command line

```
gse plan <from_ref> <to_ref> [--repo PATH] [--out FILE]
gse apply <plan.json>
gse apply --init <ref> [--repo PATH]
gse --version
```

| Command | Does |
|---|---|
| `gse plan` | Compiles the range, writes the plan to `--out` (default `plan.json`), then prints it. A ref is anything git resolves to a commit |
| `gse apply <plan.json>` | Applies a plan file (§7) and prints `applied: ledger moved <from> -> <to>` |
| `gse apply --init <ref>` | Compiles the whole tree at `ref` and cold-starts the database from it |
| `gse --version` | Prints `graphstage <version>`, the version of the installed package |

`--repo` defaults to the current folder. The repository can be bare.

| Exit status | Meaning |
|---|---|
| 0 | Done |
| 2 | The plan holds an error, or the command failed. A failure prints one `error:` line on stderr |
| 130 | Interrupted. During an apply the first Ctrl-C rolls the transaction back at the next statement, and a second ends the process at once |

`gse plan` prints, in order: the ops by phase, the open obligations, the warnings, the errors, a summary line and the name of the file it wrote.

```
Plan: 6ca9758 -> 773115c
Phase 1 — create nodes:
  + (bob :Person) props: email, id, name, team
Pending obligations (visible, not applied):
  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]
Summary: 1 op(s), 1 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

`plan.json` is UTF-8 JSON with sorted keys:

| Key | Holds |
|---|---|
| `graphstage_plan` | The format number, `1` |
| `from_ref`, `to_ref` | Full commit ids. `from_ref` is `null` in a cold-start plan |
| `ops` | The state ops in execution order |
| `pending`, `warnings`, `errors` | The annotations |
| `statements` | The Cypher text and parameters of each op, for review. `gse apply` generates them again from `ops` |

The reader ignores other top-level keys, which a tool can add, and op fields that §4 does not list. `plan_to_json` writes neither.

## 11. Limits

| Area | Limit |
|---|---|
| Property values | Strings, numbers and booleans. Nested mappings, nulls and dates are refused, and so is a list in a data file |
| Edges | No properties, one edge per field and rule, and one edge of a type between two nodes in each direction |
| Identity changes | A rules change that re-keys unchanged files is refused. To change a dataset's identity, start a new database with `gse apply --init` |
| Renames under `PathIdentity` | A rename deletes the node and creates another, and path references to the old path stop resolving |
| Merge commits | A range is compiled from its two end commits. Whatever lies between them, including merges, plays no part |
| Scale | Every compile evaluates every file of the target commit, and `gse plan` first rebuilds the graph at the starting commit. An apply sends one statement per op |
| Manifest code | Unsandboxed, with no time limit |
| Database | Tested against Neo4j 5. The default database of the server is used |
| Drift | An apply trusts the ledger. A managed node changed or deleted by hand is not detected, and a statement that matches no node changes nothing |
| Plan files | A plan file is trusted as written and is not tied to the repository it came from |
| Partial clones | The compiler reads the local object store only. Compile in a full clone |
