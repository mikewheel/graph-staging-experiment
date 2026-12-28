# graphstage

The package. It compiles commits of a data repository to graphs, compares two of them, and applies the difference to Neo4j.

```python
from graphstage import Compiler, render_plan

compiler = Compiler("path/to/data-repository")
print(render_plan(compiler.plan("HEAD~1", "HEAD")))
```

```
Plan: b19fed9 -> aad11f3
Phase 2 — set props / flip labels:
  ~ (refuge-quillbrook) set: name
Summary: 1 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)
```

## Entry points

| Start | Runs | What happens |
|---|---|---|
| `gse plan <from> <to>` | `Compiler.plan` in `compiler.py` | Compiles both commits, prints the plan and writes `plan.json` |
| `gse apply plan.json` | `apply_plan` in `db.py` | Checks the ledger, and moves the graph and the ledger to the target of the plan |
| `gse load [<ref>]` | `load` in `load.py` | Compiles, chooses the plan that the database needs, and applies it |
| `gse check [<ref>]` | `check_graph` in `load.py` | Compares the database with the commit in its ledger. `--fresh` adds `compare_with_a_new_process` |
| `gse show <key or path> [<ref>]` | `describe` in `show.py`, and `compare` for `<from>..<to>` | Prints what became of one record, or what changed in it between two commits |
| `gse ledger`, `gse clear` | `read_ledger` in `ledger.py`, `clear_graph` in `staged.py` | Prints the commit of the database, removes the graph |
| `import graphstage` | `__init__.py` | The library: `Compiler`, the classes for manifests, plans and ops |

`__main__.py` holds the command: arguments, output, exit statuses and Ctrl-C. `python -m graphstage` is the same as `gse`.

![The modules that gse plan and gse apply pass through in order, and those that gse load, gse check and gse show use](../docs/diagrams/pipeline.svg)

Only `gse apply`, `gse load`, `gse check`, `gse ledger`, `gse clear` and `gse plan --from-graph` need the Neo4j driver. `import graphstage` works without it, and `graphstage.load` and `graphstage.db` are imported by name.

## Modules, in the order to read them

### The words of the package

| Module | Holds |
|---|---|
| `model.py` | `Snapshot` and `NodeRecord`: a graph as a value |
| `values.py` | The types of property values, and when two values are equal |
| `ops.py` | The eight ops that change a graph, `diff` and `apply_ops` |
| `manifest.py` | What a manifest imports: `GraphRules`, `NodeManifest`, `EdgeRule`, `ParentEdge`, the layouts and the identities |

### From a commit to its graph

| Module | Holds |
|---|---|
| `compiler.py` | `Compiler`: calls the modules below for one commit, and brings its records together. The place to start |
| `gitio.py` | `TreeView`: the folders and files of one commit |
| `loader.py` | Runs the modules under `manifests/` and collects the classes that they declare. [Shared manifest code](../docs/shared-manifest-code.md) explains its longer half |
| `rules.py` | Checks what those classes declare, and gives the compiler its `Rules` |
| `fingerprint.py` | A digest of the rules, by which a load and the cache know that they changed |
| `sources.py` | Walks the tree and finds the data files and folders that are records |
| `facts.py` | `evaluate`: what one record gives the graph |
| `hints.py` | What a reference that leads to no record may mean, for its message |
| `keyless.py` | Which references can lead to a record that has no key because of a mistake |
| `twice.py` | Evaluates a record again, to find rules that give two answers |
| `cache.py` | The facts of records in a file, from one process to the next |
| `reader.py`, `document.py` | A data file as Python values, and the dict that notes which fields a rule read |
| `context.py`, `node.py`, `references.py` | `ctx` and `node` of a rule, and references to other records |

### From two graphs to a plan

| Module | Holds |
|---|---|
| `pairs.py` | Which records of two commits are the same, also when they moved or have other keys |
| `step.py` | The plan between two compiled commits, and the checks that compare them |
| `order.py` | The five phases of a plan |
| `plan.py` | `Plan`, its file and its printed form |
| `mistakes.py` | One entry for a mistake that many records have |
| `show.py` | The text of `gse show` |

### From a plan to the database

| Module | Holds |
|---|---|
| `load.py` | `load`, `check_graph` and `plan_from_graph`: which plan a database needs |
| `db.py` | `apply_plan`: the transactions of one plan |
| `settings.py` | The server and the database, and the connection |
| `ledger.py` | The node that records the commit of the graph, and the mark of a load that has not ended |
| `constraints.py` | The two uniqueness constraints |
| `statements.py` | From ops to Cypher, in batches |
| `transactions.py` | One transaction, with a sure answer to whether it was stored |
| `foreign.py` | Relationships of other programs on a node that is deleted |
| `staged.py` | Reading and removing the graph |

`errors.py` holds the exceptions, and `text.py` makes names and messages safe to print.

## How a commit is compiled

A record, and a rule for its kind:

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
name: Quillbrook Preserve
manager: agency-tamberly
```

```python
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    edges = [EdgeRule("manager", "MANAGED_BY", target=Label("Agency"))]

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")
```

`Compiler.compile` gives the node `(refuge-quillbrook :Refuge)` with three properties, and the relationship `(refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly)`:

![Compiler.compile evaluates a record by itself to its facts, then brings the facts of all records together to nodes and relationships; Compiler.plan compares two graphs, checks the step, orders the ops and writes the plan](../docs/diagrams/compile.svg)

| Step | Where | What it does |
|---|---|---|
| 1. Load the rules | `load_rules` | Runs `manifests/**/*.py` as the commit holds them |
| 2. Find the records | `find_sources` | Walks from the root down. A data file is a candidate, and so is a folder with a marker. The files that no manifest takes are collected for a warning |
| 3. Evaluate each one | `evaluate` | Asks the manifests with such a layout whether they take the candidate, then those without a layout, and runs the rules of those that do. The result is `Facts`: key, labels, properties, references, problems |
| 4. Bring them together | `_Together` | Gives each key one node, finds the record of each reference by key or by path, and joins the statements of one relationship |

A folder with a marker is one record, and records in folders below it are related to it:

![A folder with refuge.yaml and further files is one node whose fields come from all of them, and the folder of a track inside it becomes a node with a HAS_TRACK relationship from the refuge](../docs/diagrams/folder-nodes.svg)

### What is kept between commits

`evaluate` is a pure function of the rules, the files of the candidate, its parent and the answers to the questions that a rule asked about the tree (`ctx.exists`, `ctx.children`, `ctx.path`). A record that is the same in the next commit is therefore not evaluated again. Its facts are looked up under these inputs:

| Place | Holds | Lasts |
|---|---|---|
| `Compiler` | The facts of the last two commits | As long as the compiler |
| `Cache`, which the commands use | The facts of the commits that were compiled under the same rules, one sqlite entry for each record | From one command to the next, in `graphstage/` in the git directory |

- The node of such a record and the properties of its relationships are the same objects in both graphs of a compiler, and `diff` passes over them.
- Step 4 runs in full for every commit.
- An entry of the cache is JSON, compressed by zlib. `cache.py` turns facts into an entry and back, so a new field of `Facts` goes through `read_entry` as well.
- The name of a cache file is a digest of the code of graphstage, the version of Python, the installed packages and the id of the rules. A change of any of these starts a new file, so no entry needs a version.
- A rule that goes through a set asks its questions in another order in each process. The signature of a question therefore covers the earlier questions as well as their answers.
- The cache raises no error. When a file cannot be used, the compile goes on as without one.

### Rules that give two answers

A rule that reads a clock breaks the claim that `evaluate` is pure, and the cache would keep its first answer. `twice.Evaluator` therefore evaluates a share of the records twice more: once with the same modules, and once with modules that are loaded anew and have not seen the first record. Facts that differ become a `TWO_ANSWERS` of the record.

`gse check --fresh` runs `gse plan --init` in a new process with another `PYTHONHASHSEED` and without the cache, and compares the two plans.

### Mistakes

- A mistake stops the record or the reference that it is in. The compile goes on, so one run lists all of them.
- `Compiled.errors` and `Plan.errors` hold the mistakes of a commit. `mistakes.entries` puts those of one kind and one rule into one entry with a count.
- Rules that do not load leave nothing to compile. `Compiler.compile` then raises `RulesError`, and `Compiler.plan` puts its errors into the plan.

## How two commits are compared

`plan_between` in `step.py`:

1. `diff` gives the ops between the two graphs.
2. The checks look at what each commit alone cannot show: where the record of a reference went, a key that changed, another parent, a value of another type than on other nodes of its kind, or on other relationships of its type. `Pairs` in `pairs.py` says which record of one commit is which of the other.
3. `Plan` sorts the ops into the phases of `order.py`: create nodes, set properties and labels, create relationships, delete relationships, delete nodes.

A plan with an error holds no ops. For every other pair of commits the plan leads from one graph to the other:

```python
old, new = compiler.compile(a), compiler.compile(b)
apply_ops(old.graph, compiler.plan(a, b).ops) == new.graph
```

`tests/test_invariant.py` holds the compiler to this equation.

## How a plan is applied

![Each transaction of an apply locks the ledger, compares it with the plan and moves it, sends the ops in batches, and commits; a refusal rolls it back](../docs/diagrams/apply.svg)

| Part | Behaviour |
|---|---|
| Ledger | One node, `(:_StagingMeta)`, holds the commit of the graph. Each transaction locks it, checks that the plan starts from there, and moves it |
| Statements | `statements.batches` turns the ops of one kind with the same labels or type into one statement with up to 1,000 rows. Each returns how many rows it matched, and a number that is too low stops the apply |
| Marks | Nodes have the label `_Staged` and their key in `_key`, relationships have `_staged: true`. Every statement matches on these |
| Large plans | More than 5,000 rows are split into several transactions. A mark on the ledger says how far the load got, and the same plan or `gse load` finishes it |
| Deletes | Before the first write, and again in each transaction, `foreign.py` looks for relationships of other programs on the nodes that go |
| Failures | A refused statement or commit rolls back and raises `ApplyError`. A temporary one is tried again for 30 seconds. A connection lost during a commit raises the driver's `IncompleteCommit`, since the commit may be stored, and the ledger tells |
| Time limit | `--timeout` goes to the server with each transaction that writes. The server ends one that runs for longer, also while it waits for a lock, and `write_transaction` raises an `ApplyError` that names the limit |

### Which plan a load applies

A load applies one plan. `_Load.step_from` in `load.py` chooses it from what the ledger says, by the table of [gse load](../SPEC.md#gse-load) in the reference:

- `Compiler.plan` gives the plan from another commit, when the graph is what that commit gives.
- `plan_from_graph` gives the plan when the graph can be something else, as after a change of the rules or a load that did not end. It reads the staged nodes and relationships into a `Snapshot` and compares that with the compiled commit. The plan between the commits is still made where it can be, for its errors and warnings.

### Other programs in the same database

![Nodes and relationships of graphstage carry its marks; other programs add nodes and relationships of their own, which every load leaves alone](../docs/diagrams/shared-database.svg)

A label or a property that another program changes on a staged node is drift: `gse check` lists it, and a plan from the graph removes it.

## Conventions in the code

- A rule is a function of its record: the files, the parent, and what `ctx` answers about the tree. Whatever calls a rule may call it again, or keep its result. A `print` in a rule can therefore print three times or not at all.
- Values are frozen dataclasses. A module that builds one up in steps has a private class for it, such as `_Together`, `_Walk` and `_Load`.
- Output is sorted before it is written, so the same two commits give the same plan file, byte for byte.
- A mistake in a data repository is an entry in a list. An exception is for a call that is refused, and derives from `GraphStageError`. The errors of the driver pass through.
- Keys, property names and values reach Cypher as parameters. Labels and relationship types are part of the statement text, and `statements.py` puts each that is no plain name between backticks.
- `ops.op_problem` says whether an op is sound and `ops.ops_problem` whether ops go together. `Plan` asks both when it is made, also from a file.
- `COMPILE_VERSION` in `compiler.py` goes up when the same commit gives another graph than before. `gse load` then plans from the graph.
- A message says what is wrong, where, and what to write in its place.

## Releases

A release is a commit with the tag `v` plus its `__version__`, such as `v0.4.0`. The version goes up when a caller can observe a change, because `pip` keeps an installed build until the version changes.

To make a release:

1. Set `__version__` in `__init__.py` and the tag in the install lines of `README.md`, `AGENTS.md` and `docs/ci.md`, and add an entry below.
2. Merge, then push the tag on the merge commit.

### 0.4.0

To bring a repository from 0.3.0:

| 0.3.0 | 0.4.0 |
|---|---|
| `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER`, `LOCAL_NEO4J_PASSWORD` | `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` |
| A copy of `AGENTS.md` in the data repository | Replace it with the one of 0.4.0 |
| `on_delete` in a manifest | Take the line out, since nothing reads it. A delete that 0.3.0 refused with `BLOCKED_DELETE`, also without the line, goes through. [The rule that refers to the record](../SPEC.md#deletes) says what becomes of the reference |
| `gse load --max-deletes` and `--allow-empty`, and these arguments of `load` | Take them out. A load that empties the graph or deletes most of it is no longer refused, so look at the deletes in the plan. A program can set a limit of its own in [`planned`](../SPEC.md#10-the-python-interface) |
| A manifest of data files without an `identity`, whose keys were the paths | Add `identity = PathIdentity()`. One that also adds its label to other kinds becomes two manifests: the old one, and one with that line whose `matches` takes the other files alone |
| A manifest that adds a label and sets no `layout`, or takes that of a kind which sets none | It is asked about records in folders too. `layout = File()` keeps it at data files |
| Such a manifest with a `project` that changes a property of the kind or leaves a field out | The method adds to what the kind gives, and another value for one property is a `PROPERTY_CONFLICT`. Change the value in the `project` of the kind, and name the field in its `ignore_fields` |
| `flatten` for a mapping with another one in it, which `project` reads | `flatten` gives the inner values too. Take the lines out of `project`, or name the inner mapping in `ignore_fields`, such as `"address.gate"` |
| `ignore_fields = ("sources[]",)`, which had no effect | Is an error. Write `"sources"`, or take the line out to keep the property |
| `node.refer(..., at="guide")` where the field `guide` holds a path | The call takes the place of the relationship `GUIDE` that the field gives. Leave `at` out to keep both |
| A program that calls `connect(settings)` | Pass `settings.database` to `load`, `check_graph` and the others, so that `NEO4J_DATABASE` counts |
| A database that 0.3.0 loaded | Run `gse check` with 0.3.0 first. The next `gse load` plans from the graph, which removes the drift that the check lists and makes the changes of these rows. `gse plan --from-graph HEAD` shows that plan before the load. `gse plan <from> HEAD` shows none of these changes, because it compiles both commits with 0.4.0 |

New:

- A reference holds the key or the path of another record, whatever the identity of that record. The error after a move names the new path, and the one after an edited `id` names the new key
- `FieldIdentity("number", within_parent=True)`, for a field that is unique inside one record alone
- `EdgeRule("contact.office.agency", "CONTACT")` for a reference in a mapping, and `flatten` at any depth
- `position_as`, which gives each relationship its place in the list
- A manifest that adds a label takes files and folders without a `layout`
- `NEO4J_DATABASE`

### 0.3.0

- A data repository needs one class of `GraphRules`.
- A database that an earlier release loaded has to be cleared and loaded again: `gse clear`, then `gse load`.

New:

- `gse load`, `gse check`, `gse show`, `gse ledger` and `gse clear`, and `gse plan` with `--init` and `--from-graph`
- `gse show <key or path> <from>..<to>`, which prints what changed in one record and the rule behind each change
- Folders as records, with a marker and further parts, and relationships between a record and those in folders below it
- Properties on relationships, lists of references, and entries that name their own type
- `project`, for rules that need code: computed properties, labels, relationships and errors
- Dates, times and lists as property values, and mappings that are flattened to properties
- Errors for a field that no rule reads, and warnings for a file that no manifest takes, a record that two kinds of manifest take, and a path that leads to no record any more
- A list of the labels, types and property names that a plan brings into the graph
- A digest in the plan file, so that an edited one is refused, and a short form of a large plan
- A cache in the git directory, so that a command evaluates only the records that an earlier one has not seen
- The error `TWO_ANSWERS` for a rule that reads a clock or counts its calls, and `gse check --fresh`
- Loads in batches and in several transactions, which a later call finishes after an interruption
- `--timeout`, a limit for each transaction that writes
- The mark `_staged: true` on relationships, so that other programs can write their own between staged nodes
- `Compiler`, in place of `materialize`, `compile_delta` and `build_plan`

### 0.2.2

- A second name that a manifest module gives itself in `sys.modules` lasts until the manifests of its commit have loaded.
- A commit whose outcome the driver cannot tell raises `IncompleteCommit`.
- `ApplyError` has the status code of the database in `code`, and `retryable`.

### 0.2.1

- Ops that do not go together, such as a `CreateNode` and a `DeleteNode` of one key, are refused in a plan.
- An index of the database's own under the name of a graphstage constraint is kept.
- `gse --version`.

### 0.2.0

- Values of different types are different: `1`, `1.0` and `true`.
- `.json` files are read as strict JSON, and data files are checked for repeated fields and values that Neo4j cannot hold.
- A plan file is checked when it is read.
- The ledger is locked during an apply, so of two applies from one commit the second is refused.
