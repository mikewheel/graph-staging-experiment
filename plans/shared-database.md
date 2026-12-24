# A database shared with other writers

| Feature | Recommended | Size | Release |
|---|---|---|---|
| [The lookup](#the-lookup) | `lookup = Lookup(label, property)`, declared per graph | M | Second. The first compiles and plans a declared lookup and loads none |
| [Ownership](#ownership) | `_Staged` on graphstage's nodes, `_staged: true` on its relationships, `OtherWriters` for the rest | M | Second |
| [Making way](#making-way) | A load deletes another writer's node under a key that gets a source, and that writer writes again what it still knows | M | Second |
| [The statements](#the-statements) | One text per kind of op, each of which writes before it reads | L | Second. The first has the texts of a graph without a lookup |
| [Foreign relationships](#foreign-relationships) | Marked ones go with a deleted node; any other stops the load, listed as data | S | Second |

The five features are for a graph whose `GraphRules` class declares a lookup ([How it arrives](sources.md#how-it-arrives)), and together they are one piece of work of size L in the second release ([Features and releases](complete-use.md#features-and-releases)). The first release has three statement texts for a graph without a lookup, the op `SetEdgeProps`, the lists of a plan, and `Lookup` and `OtherWriters` as names that compile and do not load. The examples are the graph of refuges, tracks and agencies under `Lookup("Entity", "id")`: another program writes the properties `grid_cell` and `region_ids` and `NEAR` relationships with `derived: true`, and a bulk loader made `(:Entity {id: "refuge-quillbrook"})` before the record existed. The example run is that of a prototype of the engine, which made 30 numbered edits to the running example in 33 commits through an adapter for the names and rules that the prototype lacks ([What an edit gives](complete-use.md#what-an-edit-gives)). The database runs are the data repository's, on Neo4j 5.26.35 Community with driver 6.4.1 and a heap of at most 512 MB where no other is named, and "the other writer" in them is the data repository's derive pass. graphstage itself holds the statements and the apply of 0.2.2.

![gse load, on a commit of the data repository, and another program write to one Neo4j database, where every writer finds a node by the lookup label Entity and the lookup property id: graphstage writes the node refuge-quillbrook with the labels Entity, _Staged and Refuge, the relationship MANAGED_BY with _staged: true and the ledger with its commit and load mark, and the other writer writes the declared properties grid_cell and region_ids on that node and the relationship NEAR with derived: true. A load deletes another writer's node under a key that gets a source, and a relationship that carries neither mark on a node that a load deletes stops the load.](../docs/diagrams/shared-database.svg)

The five features are the main form of the shared database. A larger form keeps another writer's node in place of deleting it: graphstage writes a stub for a key without a source, takes the node over in place when a source arrives, and releases it when the source goes while references remain. It waits for a user whose other writer cannot write its values again ([Stubs, take-over and release](stubs.md)), and option C of [Making way](#making-way) has what it costs.

## The lookup

### Today

- `statements_of` in `emit.py` finds every node as `(:_Staged {_key: $key})`, and `CreateNode` is `MERGE (n:_Staged {_key: $key})`.
- A node that another program made under the same key has no `_Staged`, so the `MERGE` makes a second node beside it. `SPEC.md` §7 leaves a node without `_Staged` alone.
- `cold_start` in `db.py` creates `graphstage_staged_key`, the uniqueness of `_key` on `_Staged`, which is the one constraint the order of the ops relies on (`SPEC.md` §5). `apply_plan` neither creates nor checks it.
- `FieldIdentity.key` in `manifest.py` gives the key as text, and the property keeps the value of the file: `id: 7` gives the key `7` and the number 7 in the property `id`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `(:_Staged {_key})` for every graph | Nothing: 0.2.2 | | Another writer's node of the same key is a second node, so graphstage and the other writer hold two nodes for one thing, and neither finds what the other wrote |
| B. `lookup = Lookup("Entity", "id")`, declared per graph | Every node of the graph, graphstage's and another writer's, is found by one label and property, and the uniqueness constraint is on that pair. A statement that wants graphstage's own node adds `WHERE n:_Staged`. Without the declaration option A holds | M | A loaded graph that gets a lookup, or another one, is cleared and loaded from nothing |
| C. The other writers adopt `_Staged` and `_key` | Every writer puts `_Staged` and `_key` on its nodes | | `_Staged` would no longer mean "has a source", which the check and every delete rely on |

### Recommended

B, where a graph has other writers or more rows than one transaction holds. Another writer already finds its nodes by a label and a property of its own choice, so the pair is declared per graph, and every repository can declare one, since graphstage sets the label and the property itself. One constraint then serves every statement. Matching `(:_Staged {_key})` beside the lookup needs a second constraint: without that index the data repository measured 4.0 s for 100 rows and 22 s for 1,000 on 31,466 nodes, against 0.04 s for 1,000 rows through the lookup.

```python
class Graph(GraphRules):
    lookup = Lookup("Entity", "id")
```

| Part | Rule |
|---|---|
| `Lookup(label, property)` | How a node is found in the database, by graphstage and by every other writer. Every node carries the label and holds its key in the property. graphstage sets both, so a manifest need not list the lookup label among its own. `_key` stays on every node with `_Staged`. `lookup` is `None` by default |
| The constraint | `graphstage_lookup`, the uniqueness of the lookup pair, so that a key has one node whoever made it. `prepare(driver, lookup=None, database=None)` takes the lookup as a `Lookup` or `None`, which `Plan.lookup` and `Compiled.lookup` give, creates the constraint beside `graphstage_one_ledger`, and accepts an equal one under another name. An index on the pair stands in the way and is named. `apply_plan` stops before its first transaction when no uniqueness constraint holds the pair, and on a database without a ledger also when none holds `singleton` of `_StagingMeta`, each under graphstage's name or under another. This test is the first statement that `apply_plan` sends ([Loads in several transactions](loading.md#loads-in-several-transactions)), before the look for foreign relationships ([Foreign relationships](#foreign-relationships)). No statement of a graph with a lookup needs a constraint on `(:_Staged {_key})` |
| The stored key | A lookup on a field of the documents, such as `id`, stores the key there as text: a node whose file says `id: 7` holds the text `7`, where 0.2.2 stored the number. A field of the document that has the lookup property's name has to hold the key, compared as text, so the whole number 7 passes under the key `7`. Another value there is `BAD_VALUE` |
| Spelling | The lookup label passes the rule of 0.2.2 for `label`: a plain name, with `_Staged` and `_StagingMeta` reserved. The lookup property is a plain name of letters, digits and underscores. The statements spell both out, and a declaration that breaks either rule is a `MANIFEST_LOAD_ERROR` |
| The lookup label in a manifest | May be listed among the labels of a manifest, and changes nothing: the model holds it on every node, so the ops carry it and no label op adds or removes it. `_Staged` is in no label set, as in 0.2.2. On a prototype a label of that name that stopped coming from the data gave a `RemoveLabel` after which no statement finds the node |
| By release | The first compiles a commit that declares `lookup` or `others`, so `gse plan` and `gse show` work on it: the lookup label is in every label set, the lookup property is checked, and the names of `others` are reserved. It loads and checks none. `gse apply`, `gse apply --init`, `apply_plan` and `cold_start` refuse such a commit and every plan whose `lookup` or `others` is set, with `PlanUnappliable`. `check_graph` raises `GraphStageError`, with which `gse check` ends with status 2. `apply_plan` and `check_graph` raise `LedgerError` for a ledger that holds `lookup_label`, `lookup_property` or `loading_from`, which a later release wrote. Each message says that the shared database comes with the second release. In the second, a first load of such a commit is `apply_plan` after `prepare`, or `load()`, and `cold_start` and `gse apply --init` still refuse it and name `gse load` ([Loading in one call](loading.md#loading-in-one-call)) |
| Two sides with different lookups | A plan whose two sides declare different lookups, also when one of them declares none, carries the error `LOOKUP_CHANGED` and no ops when the graph of its from side holds a node, and the error is listed only when the from side compiles. A plan from nothing, and a plan from a commit whose graph is empty, never carry it, so `gse plan empty HEAD` keeps working for a repository that declares a lookup. The ledger records the lookup: `apply_plan` and `load()` refuse a plan whose lookup differs from the ledger's with `LedgerError`, and `check_graph` gives such a commit the reason `lookup_differs` |
| The way to another lookup | `gse clear`, then for a graph that had another lookup `DROP CONSTRAINT graphstage_lookup` once every other writer uses the new pair, a load from nothing, and a run of each other writer. The error, the `LedgerError` and the reason each name it ([Clear and rebuild](loading.md#clear-and-rebuild)). A changed lookup needs the other writers to change with it |
| No `lookup` | Nodes are found by `(:_Staged {_key})` as in 0.2.2, one statement an op, in one transaction. No relationship carries a mark, and the graph has no other writer. Batches and loads in several transactions come with a declared lookup. The first release applies in this form, and adds a row count to two statements: `CreateEdge`, which in a plan of format 2 ([Plan format 2](engine.md#plan-format-2)) is one text for every relationship, and `SetEdgeProps`. The apply stops when one of the two returns 0, with an `ApplyError` that is not retryable. No other statement of this form returns a count, as in 0.2.2. The look for a relationship that the plan does not manage on a node to delete stays that of 0.2.2, with its `ApplyError` |
| Plans of format 1, and `emit_op` | A plan of format 1 keeps the texts of 0.2.2 apart from `DeleteEdge`. `emit_op` gives the text of 0.2.2 for every other op without properties: the data repository's own loader calls it, and a `SET r = {}` behind the `MERGE` would remove the mark that its other writer keeps on the relationship. That loader sends a `DeleteEdge` text of its own, so the text of `emit_op` for `DeleteEdge` does not reach it |
| `DeleteEdge` without a lookup | From the first release on, for every repository, it finds both ends first and the relationship with an optional match, without a hint. Planned on Neo4j 5.26.35 with the index of `_Staged(_key)` sampled on an empty database and then 1 to 31,466 nodes written, with and without as many nodes of another writer: the text of 0.2.2, which has both ends in one pattern, gets a `NodeIndexScan` from 100 nodes on until the server samples the index again, a few seconds after the write, and after that a seek of one end that reaches the other through every relationship of the first. A `DeleteEdge` that finds both ends first seeks each end at every size, and `SetEdgeProps` has the same shape for that reason. The text that was planned there has a plain `MATCH` of the relationship after the two seeks |
| No hint without a lookup | `SetEdgeProps` and `DeleteEdge` as printed were planned with a hint for each end and without one, in eight set-ups: 31,466 and 210,001 nodes, 10,000 relationships into and out of one node, a stale and a fresh sample of the index. Each gave `OptionalExpand(Into)` over two `NodeUniqueIndexSeek(Locking)`, with 7 or 8 reads for `SetEdgeProps` and 6 or 7 for `DeleteEdge` in 3 to 12 ms, so neither text carries a hint, and a text without a hint cannot be refused for a hint whose index is missing. A hinted plain `MATCH` of the relationship reads 10,005 rows when the relationships go out of the node, and the one pattern of 0.2.2 scans the index on a stale sample, with 31,472 to 230,007 reads in 10 to 41 ms. Every other text of `emit.py` seeks at every size (`NodeUniqueIndexSeek(Locking)`), and a hint changes nothing measurable there: 200 single statements took 2 to 5 ms each with and without. The look of 0.2.2 for a node to delete, which `db.py` sends, takes its keys from `UNWIND` and was not planned on a stale sample. It only reads, and it carries no hint |
| What is shown and what is only designed | The declaration is in no engine: the prototype has no lookup, and an adapter put the lookup label and property on every node of the example run. The constraint check before an apply and the guard for the lookup property ran in the data repository's earlier batch runs. In its runs of the batch texts as printed, its own apply ran `prepare`, also beside an equal constraint under another name and beside an index in the way, the stop before the first transaction when the constraint is missing, and the `LedgerError` for a plan under another lookup than the ledger's ([Making way](#making-way) has both sets of runs). `LOOKUP_CHANGED` in a plan and the apply of the first release are designed. The three texts of a graph without a lookup ran beside those of 0.2.2 in 280 small cases: 2 differ, both as wanted, where the `CreateEdge` of format 2 also sets the properties of a relationship that is there. No apply has sent the three, since the apply of the first release is not built |

```
// CreateEdge in a graph without a lookup, in a plan of format 2. $props is an empty map for a relationship without properties
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
MERGE (a)-[r:MANAGED_BY]->(b)
SET r = $props
RETURN count(*) AS rows

// SetEdgeProps in a graph without a lookup. $changes holds a null for each property to remove
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
OPTIONAL MATCH (a)-[r:MANAGED_BY]->(b)
SET r += $changes
RETURN count(r) AS rows

// DeleteEdge in a graph without a lookup, in plans of both formats and from emit_op
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
OPTIONAL MATCH (a)-[r:MANAGED_BY]->(b)
DELETE r
```

### Steps

1. `manifest.py`: `Lookup`, and `lookup` on `GraphRules`, in the first release. `__init__.py`: `Lookup`.
2. `loader.py`: the rule for the two names of a lookup, in the first release.
3. The engine module: the lookup label in the labels of every node, the key as text in the lookup property, and `BAD_VALUE` for a field of that name with another value, in the first release.
4. `emit.py`, first release: the three texts of a graph without a lookup, with `DeleteEdge` in plans of both formats and from `emit_op`. Second release: nodes found by the lookup.
5. `plan.py`: `lookup` of the to side on `Plan` and in a plan file of format 2, and the error `LOOKUP_CHANGED` ([Plan format 2](engine.md#plan-format-2)), in the first release.
6. `db.py`, first release: the apply stops when a `CreateEdge` or a `SetEdgeProps` wrote no row, and the refusal of a plan that declares a lookup or other writers and of a ledger that holds a lookup or a load mark. `errors.py`: a message of its own on `PlanUnappliable` for that refusal, where 0.2.2 builds the text from the `CompileError` ops of a plan. Second release: `prepare`, the constraint check of `apply_plan` as its first statement, with the test for `singleton` on a database without a ledger, the lookup on the ledger, and the refusal of a lookup that differs from the ledger's.
7. Tests: the three texts in `test_emit.py` and in `test_apply_neo4j.py`, which is their first run in an apply, with a relationship that is absent and an end that is missing. The golden plans of format 1 change in the text of `DeleteEdge` alone. A commit that declares a lookup compiles and plans in the first release, and each call that loads or checks refuses it. `LOOKUP_CHANGED` between two commits, and none in a plan from nothing or from the `empty` commit. A node found through the lookup, a second node of one key refused by the constraint, a missing constraint, and an index on the pair.
8. `SPEC.md` §3.4 and the table of errors in §4: `LOOKUP_CHANGED`. §5 and §6: the constraint, how a node is found, and the three texts. `AGENTS.md` step 2: the declaration for a database that holds other data.

## Ownership

### Today

- `AGENTS.md` step 2 asks for a database that holds nothing else. Its row "Other data in the database" says that graphstage touches only the nodes labelled `_Staged`, the relationships between them and the ledger.
- A property or a label that something else wrote on a managed node is kept until a commit gives the node one of that name or deletes the node, since `SetProps` is `SET n += $set` (`SPEC.md` §7). No setting says which names are another writer's, so the check script of `AGENTS.md` step 3 reports each as a difference.
- A relationship of another writer with the type and direction of a planned edge is taken for that edge (`SPEC.md` §7). `CreateEdge` is a `MERGE` on the bare pattern, which leaves it in place, and `DeleteEdge` deletes every relationship of the type between the pair.
- `manifest.py` reserves the labels `_Staged` and `_StagingMeta` and the property `_key`. A `_key` field in a data file is a `PARSE_ERROR`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| Nodes A. graphstage owns its nodes and replaces their properties | `SET n = $props` on every write | | Another writer's values go with every apply |
| Nodes B. graphstage adds and removes only what a plan names | Nothing: `SET n += $set` in `SetProps`, as 0.2.2 | | Another writer's values survive, and a check cannot tell them from a difference |
| Nodes C. Declared names | `OtherWriters(properties, relationships)`, and `_Staged` on graphstage's nodes | M, with relationships B | Another writer's labels on graphstage's nodes and the properties of its relationships, which the larger form declares |
| Relationships A. No mark | Nothing: 0.2.2 | | The data repository's other writer makes relationships of the same types between the same nodes, which a `MERGE` on the bare pattern adopts and a `DeleteEdge` deletes |
| Relationships B. `_staged: true` on graphstage's relationships, matched by every statement | The marker of [Edge properties](data-model.md#edge-properties), in graphs that declare a lookup | | A graph that was loaded without the mark is cleared and loaded from nothing |
| Relationships C. A relationship type of graphstage's own, such as a prefix | The type of every relationship that graphstage writes | | Changes the type that queries name |

### Recommended

Nodes C with relationships B, for a graph that declares a lookup. A check then knows what to leave out, a manifest that sets a declared name is a compile error, and the two marks together tell the two writers' relationships of one type between one pair apart. graphstage's mark comes with a declared lookup: a graph that graphstage alone writes keeps the statement form of 0.2.2, and a graph with another writer needs both marks. In the data repository's random histories with graphstage's mark none of 333 ended in a wrong graph, and without it 15 of 72 did ([Making way](#making-way)).

```python
class Graph(GraphRules):
    lookup = Lookup("Entity", "id")
    others = OtherWriters(
        properties=("grid_cell", "region_ids"),
        relationships={"derived": True},
    )
```

| Mark or setting | Rule |
|---|---|
| `_Staged` | On every node that graphstage makes, and on no other. graphstage owns the labels and properties of such a node, apart from the declared properties. `_key` stays on those nodes |
| `_staged: true` | On every relationship that graphstage makes in a graph with a declared lookup. Every statement of graphstage's matches on it, and another writer holds its own mark in its statements, so a relationship of the same type that another writer made between the same two nodes is a second relationship. A graph without a lookup has no other writer and no mark, as in 0.2.2 |
| `OtherWriters(*, properties=(), relationships=None)` | The value of `others`, which is `None` by default and needs a lookup: an `others` in a declaration without `lookup` is a `MANIFEST_LOAD_ERROR`. Its names are plain names of letters, digits and underscores, because the statements spell them out. It takes no labels and no properties of relationships: a label that another writer puts on a node with `_Staged` is a difference in a check |
| `others.properties` | Property names that another writer may put on a node of graphstage's. graphstage never writes or removes them, and a check leaves them out. The list holds neither the lookup property nor `_key`, and one that does is a `MANIFEST_LOAD_ERROR` |
| `others.relationships` | The mark of the other writers' relationships: one property name with one value, such as `{"derived": True}`. A mark named `_staged` is a `MANIFEST_LOAD_ERROR`. Every other writer of the graph sets this one mark. Marked relationships go with a node that graphstage deletes and with a node that a load makes way for, and any other foreign relationship on such a node stops the load ([Foreign relationships](#foreign-relationships)) |
| A commit that changes `others.relationships` | The other writer marks its relationships anew before that commit is loaded. The ledger holds no field for the mark: relationships under the old mark carry neither mark, so a load that deletes or makes way at their nodes stops with `ForeignRelationships`, and a check with `foreign=True` counts them ([Check and repair](loading.md#check-and-repair)) |
| Names a manifest cannot use | `_key`, a name in `others.properties`, and on a relationship `_staged` and the name of the other writers' mark. A manifest that sets one gets the error `RESERVED_NAME` with the file and the place, and so does a top-level field `_key` under the default `project` ([`project` and the node builder](projection.md#project-and-the-node-builder)). The lookup property and the lookup label are graphstage's to set ([The lookup](#the-lookup)) |
| In a check | graphstage's part is every node with `_Staged`, with its labels and its properties apart from the declared ones, and every relationship with `_staged: true` between two such nodes, with its properties, each once. A property or label on such a node that neither the commit nor `others` names is a difference. A relationship with `_staged: true` of a type in the ledger's `written_types` that has an end without `_Staged` is a difference that names the type and both ends, and a plan from the graph removes it ([Foreign relationships](#foreign-relationships)). Nodes without `_Staged` are not read beyond that. Two marked relationships between one pair, which only another program can make, are a difference that no op repairs |
| What is shown and what is only designed | The declaration is in no engine: the prototype has none of the other writers' names, the example run declares `OtherWriters` and reads it nowhere, and `RESERVED_NAME` is in no run. `loads` and `lists_complete`, by which another writer learns of a missed list (rule 4), ran on a server on the other writer's side: a writer that ignores both ended 2 of 40 quiet histories in another graph, and none of 40 beside a pass at every load, which hides a missed list, so the 200 quiet histories among the runs of the printed texts are what tests the rule ([Making way](#making-way)). `forward_since` is designed and reasoned alone: the lock statement of those runs returned none, and the plans for each commit that it allows were tried on a graph in memory, where 100 histories with 1,512 loads and several loads between two runs of the pass left the graph different after 0 of 800 runs of the pass with a plan for each commit, and after 23 with one plan over the whole range |

What another writer does beside loads that make way, and what graphstage relies on:

1. It finds nodes by the lookup and compares the key as text. It gives a node of its own the lookup label and the key in the lookup property, as text: the uniqueness constraint keeps the number 7 and the text `7` apart, so a key stored as a number makes a second node under the key and nothing reports it. It never sets `_Staged` or `_key`. It never changes the lookup property or removes the lookup label of a node that exists: to move a node to another key it deletes the node and makes another. A load that makes way finds the node before it holds the node's lock: after a delete its label write raises `EntityNotFound` and the transaction is tried again ([Failures](loading.md#failures)), and after a change in place it would delete a node that holds another key, which no list of the plan names.
2. It marks every relationship it makes, also one between two nodes of graphstage's, and never sets graphstage's mark. It holds its own mark in the pattern of every `MERGE` of a relationship, as in `MERGE (a)-[r:NEAR {derived: true}]->(b)`, and in the pattern or the `WHERE` of every `MATCH` whose relationship it writes or deletes. Without the mark such a statement finds graphstage's relationship of the same type. Both marks are needed: without graphstage's, a relationship of the other writer between the same two nodes and of the same type is taken for graphstage's own, and 15 of 72 of the data repository's histories then ended in a wrong graph.
3. On a node with `_Staged` it writes its declared properties and nothing else, apart from the write of a label that the node has (rule 6). It deletes no such node. It writes to no relationship with graphstage's mark and deletes none.
4. After each load it writes again what the load removed. The plan names the keys. Under a key in `created` its own node went, with its values and its marked relationships. Under a key in `deleted` its marked relationships went with graphstage's node. It gives the new node its declared properties, makes a node of its own again for a deleted key that it still knows, and writes its relationships at both. It is handed the lists by the caller of the load, and the database keeps none of them, so the lists of a plan can be missed: by a plan from the graph, by a load that another call finished, and by a pass of its own that failed. It therefore keeps the `loads` number of the last load whose lists it worked, a number on the ledger that every load raises by one ([Loads in several transactions](loading.md#loads-in-several-transactions)). It runs its pass over every key it knows when the ledger's `loads` is further on than that number plus the loads whose lists it was handed, or when a plan says `lists_complete` false. The load of a plan without an op counts too: a writer that leaves it out finds `loads` further on at its next look and runs over every key. The ledger also holds `forward_since`, the value of `loads` after the last load that was a plan from the graph, a plan from nothing, a rewind or a move to another line of history. When the other writer's own number is at or above `forward_since`, it may make the missed lists again, with a plan for each commit between its last one and the ledger's, one after the other, in place of the pass over every key.
5. For a pending reference whose key has no source, which the entry's `reason` says ([Pending references](projection.md#pending-references)), it may write a relationship of its own to its node for that key. It records that it did, and after each load it removes each such relationship whose reference is absent from `Plan.pending`, which holds every pending reference of the to side. graphstage's load removes such a relationship only when it makes way under the key, where it goes with the writer's node, and the writer can have written it after that from the list of the plan before.
6. It tries a transaction again that fails with `EntityNotFound` or with a deadlock. A load can delete a node between the match and the write of one of its statements, and the driver does not class `EntityNotFound` as retryable. The same race can end without an error: a property write to a node that a load deleted in between is lost, and a statement that finds no node under the key any more writes nothing. Rule 4 writes the value again with the keys of that load, if the pass also writes the relationships that point at a deleted key. A writer that wants the error in place of the silent loss also writes a label that the node has in every statement that gives a property a value, before the property write or after it, as in `SET n:Entity`. The label after the properties costs fewer deadlocks. A statement that only removes properties needs none: its write to a node that a load deleted is lost, and the node that the load makes under the key holds none of the other writer's properties.

Between a load and the other writer's next pass the keys of rule 4 lack what the other writer computes. In the data repository's trial its pass had that back 0.11 to 0.24 s after a commit of one to three records, and its pass over every key takes 2.2 ms a key, about 70 s for 31,466 records. Its pass keeps rules 1 to 3 today and tries the two errors of rule 6 again: none of 857,241 statements that the pass sent to a graph in memory broke rules 1 to 3. Each statement of its pass that gives a property a value sets a label after the properties, and its statements without a label only set its declared properties to null, so rule 6 changes none of them. For rules 4 and 5 it takes the keys from the plans, and writes a record's relationship while the plan lists it as pending. The four properties and the one relationship mark of its `OtherWriters` are enough for its pass, without labels and without properties of relationships.

For rule 6 the data repository ran 95 races on three statements of its other writer as they stand, and 95 with `SET n:Entity` before the property write. Its write for one kind of record, with the label after the properties, met 5 deadlocks in 25 races and 5 `EntityNotFound`, each stored at the next try, and lost no write. The same write without a label, which its pass does not send, met 5 deadlocks in 25 races and lost 5 writes until the writer's next pass. A statement that sets its declared properties to null for an id that is gone met 5 deadlocks in 45 races and was stored 15 times for a node that was gone, with the right graph each time. With `SET n:Entity` before the property write the three met 10, 10 and 15 deadlocks and lost none.

### Steps

1. `manifest.py`: `OtherWriters`, and `others` on `GraphRules`, in the first release. `__init__.py`: `OtherWriters`.
2. `loader.py`: the names in `others` are plain names, `others.properties` holds neither the lookup property nor `_key`, the mark has another name than `_staged`, and `others` needs a `lookup`, in the first release.
3. The engine module: `RESERVED_NAME` for each name that a manifest cannot use, in the first release.
4. `emit.py`, in the second release: `_staged: true` in every relationship text of a graph with a lookup, and the other writers' mark in the text of `DeleteNode` and of the statement that makes way. `db.py`: the same mark in the look for foreign relationships ([Foreign relationships](#foreign-relationships)).
5. `plan.py`: `others` of the to side on `Plan` and in a plan file of format 2, in the first release.
6. Tests: each refused `others` in `test_manifest_loading.py`, and each name that a manifest cannot use. In `test_apply_neo4j.py`: a relationship of another writer of the same type between the same two nodes stays through `CreateEdge`, `SetEdgeProps` and `DeleteEdge`, a declared property stays through `SetProps` and is left out of a check, and random histories beside a stand-in writer that keeps the six rules, with and without graphstage's mark.
7. `SPEC.md` §7: the table "Data of other origin in the same database" stays for a graph without a lookup, where a `CreateEdge` of format 2 replaces the properties of a relationship that it finds, and gains the two marks, the declared names and the six rules for a graph with one. §3.4 and the table of errors in §4: `RESERVED_NAME`. `AGENTS.md` step 2: the row "Other data in the database".

## Making way

### Today

- `Snapshot` in `model.py` holds one node for each file that a manifest matches. A declared reference whose target is missing is `DANGLING_REF`, or waits as a `PendingEdge` under `on_missing="defer"`, which every plan lists and no statement writes.
- `ops.py` has seven state ops, and `order_state_ops` in `order.py` sorts them into five phases: create nodes, set properties and labels, create edges, delete edges, delete nodes.
- `changeset_problem` in `ops.py` holds the pair rules of `SPEC.md` §4, which refuse two ops of one changeset that the phases would run wrongly: two whole ops on one key, two ops on one edge, two label ops on one label of a key, two `SetProps` of a key that name one property, a `CreateEdge` on a node that a `DeleteNode` deletes and a `DeleteEdge` on a node that a `CreateNode` creates. `plan_to_json` and `plan_from_json` raise `PlanFormatError` for one, and `apply_plan` and `cold_start` raise `EmitError` before they connect. `SetProps`, `AddLabel` and `RemoveLabel` pass beside a `CreateNode` or a `DeleteNode` of their key.
- `apply_plan` returns `None`, and a `Plan` holds `from_ref`, `to_ref` and `changeset`: a caller that wants the keys a plan creates or deletes reads them from the ops.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Refuse the load | An error that names the key | | Nothing is loaded until a person or the other program removes the node, for every record that arrives after the other writer met its key |
| B. Make way | The load deletes that node with the other writers' marked relationships and creates its own. The other writer writes again what it still knows, from the keys in the plan's `created` and `deleted` | M | Between a load and the other writer's pass its values are absent at those keys |
| C. Take the node over in place ([Take-over and release](stubs.md#take-over-and-release)) | The load sets `_Staged`, its own labels and properties, keeps the other writer's declared properties, and removes the rest, with stubs and a release back | | Three more ops and a sixth phase, five statements of its own, eight rules for the other writer in place of six, a hook that gives a stub its labels, and `mark_graph` for a loaded graph. It gave the same graph on the same records, and waits for a user whose other writer cannot write its values again |

### Recommended

B. graphstage writes to no node that it did not make, and no value passes from another writer's node to graphstage's. The data repository ran 333 random histories with 3,226 loads that make way, 301 of the histories beside two jobs of its other writer that never stop, and none ended in another graph than a load from nothing followed by the other writer's pass. On its 31,466 real records, over seven commits, the other writer had its values back 0.11 to 0.24 s after a load, and the graph at the end equalled the one of the larger form, value for value. These runs sent one statement an op. The batch texts as printed ran in 600 random histories, 400 of them beside two real passes of the other writer at every load and 200 quiet, with 9,667 calls of the apply in 23,167 transactions, of which 7,008 ended as loads and 2,659 were stopped, and no graph differed apart from the differences that the runs planted.

| Part | Rule |
|---|---|
| When | A load that creates a node under a key at which another writer has a node deletes that node first, with the other writers' marked relationships on it, in the transaction of the `CreateNode` batch. A first load into a database without other writers makes way for none |
| What stays | A node of graphstage's own under the key, which is what a load that runs again finds. A relationship on the other writer's node that lacks the other writers' mark stops the load ([Foreign relationships](#foreign-relationships)) |
| What the load reports | `Applied.cleared_nodes`, the other writers' nodes that went, and `Applied.cleared_relationships`, the marked relationships of other writers that went with those nodes and with the nodes of `DeleteNode` ops. Both are counts: the keys under which a load made way are the plan's `created`. `Applied.swept_relationships` counts what the sweep of a plan from the graph deleted ([Foreign relationships](#foreign-relationships)), and is 0 for every other plan |
| `Plan.created`, `Plan.deleted` | The keys of the plan's `CreateNode` ops, under which the load made way, and the keys of its `DeleteNode` ops, with whose nodes the other writers' marked relationships went. A plan with an error has neither |
| `Plan.changed` | Every other key that an op names: a node whose properties or labels change, and both ends of a relationship that is created, deleted or changed. The three lists share no key, and are worked out from the ops |
| Several loads | The lists describe one plan. A caller joins the lists of the plans that `load()` returned, in the order applied: a node that one load deleted and the next created again is in no list of a plan over the whole range, and it has lost what the other writer put on it |
| A missed list | The database keeps no list. The other writer goes by the ledger's `loads` and `forward_since` and by `Plan.lists_complete`, which is false for a plan from the graph that was read over a load mark (rule 4 of [Ownership](#ownership)) |
| A reference to a key without a source | Stays pending under `on_missing="defer"`, and graphstage writes nothing for it ([Pending references](projection.md#pending-references)). The other writer may write a relationship of its own for it (rule 5) |
| In the example | The load that creates `refuge-quillbrook` first deletes the node that the bulk loader made under that key. When the refuge names `agency-tamberly-lands` as a second manager and the id has no file, the plan holds no op and one pending reference, and the other writer may write its own relationship to its node `(:Entity {id: "agency-tamberly-lands"})`. The commit that gives the id a file plans one `CreateNode` and one `CreateEdge`: `created` holds `agency-tamberly-lands` and `changed` holds `refuge-quillbrook`, the load deletes the other writer's node with the marked relationships on it and creates its own, and the other writer gives the new node its declared properties and writes its relationships again |

| Op | Rule | Precondition when the op is applied to a snapshot |
|---|---|---|
| `CreateNode(key, labels, props)` | As in 0.2.2. In a shared database the load makes way for it first | The key is absent |
| `DeleteNode(key)` | The node goes, with the other writers' marked relationships | The key is a node, and no edge names it once the edge ops have run |
| `SetProps`, `AddLabel`, `RemoveLabel` | As in 0.2.2 | As in 0.2.2 |
| `CreateEdge(src_key, type, dst_key, props={})` | graphstage's own relationship. The fields have the names of 0.2.2, and `props` is last and empty by default, so every call of 0.2.2 stays valid | Both ends exist once the nodes are created, and the edge is absent |
| `SetEdgeProps(src_key, type, dst_key, set, unset)` | New. Sent as one map with a null for each name in `unset`, as 0.2.2 sends `SetProps` | The edge exists, every name in `unset` is present, and no name is in both `set` and `unset` |
| `DeleteEdge(src_key, type, dst_key)` | graphstage's own relationship only | The edge exists |

| In one plan | Rule |
|---|---|
| Whole ops | One whole op per key, `CreateNode` or `DeleteNode`, and one op per relationship. 0.2.2 holds its ops to the same rule |
| `SetProps`, `AddLabel` or `RemoveLabel` beside a whole op on the same key | Refused in a plan of format 2. A plan of format 1 keeps the rule of 0.2.2, which lets them pass |
| `CreateEdge` or `SetEdgeProps` on the key of a `DeleteNode`, and `DeleteEdge` or `SetEdgeProps` on the key of a `CreateNode` | Refused |
| A name in both `set` and `unset` of one `SetEdgeProps`, an `AddLabel` or `RemoveLabel` of the lookup label, and a `SetProps` that names the lookup property | Refused |
| A key in two `CreateNode` ops | Refused with `EmitError` in the first pass over the plan file, before any connection. Sent to a server, such a batch reads like a race that never ends: rows 2, `not_ours` 2 and created 1, tried again for the full 30 s |
| Order | The five phases of 0.2.2: nodes, then properties and labels, then relationship creates and property changes, then relationship deletes, then node deletes. The third prints as `Phase 3 — create edges / set edge props` |
| Preconditions | Applying the ops of a plan to a snapshot raises for an op whose precondition fails, as in 0.2.2, and at the end no edge lacks an end |
| Ops as values | An op, its labels and its maps cannot be changed once the plan is made. On a prototype a caller that edited the property map of a returned `CreateNode` changed what the next compile of the same tree gave |
| By release | `SetEdgeProps`, `props` on `CreateEdge`, the pair rules of format 2 and the three lists come with the first release ([Relationships](projection.md#relationships), [Plan format 2](engine.md#plan-format-2)). Making way, the two counts, `swept_relationships` and `lists_complete` come with the second |
| What is shown and what is only designed | [The statements](#the-statements) has what ran of the batch texts and what did not. The lists of a plan are in no engine, and the two counts of `Applied` and `swept_relationships` are designed. The prototype engine has no order by phase and no pair rules, and a stub flag on `CreateNode` and `DeleteNode` where the main form has pending references. For the example run an adapter sorted its ops into the five phases and held each plan to the pair rules, and the ops of each of 22 plans, applied to the graph before it, gave the graph after it |

| Run on Neo4j 5.26.35 | What was sent | Result |
|---|---|---|
| 333 random histories of commits with 3,226 loads that make way: 301 histories with 2,921 loads beside two jobs of the other writer that never stop, and 32 quiet ones with 305 | One statement an op in the form of 0.2.2, with nodes found by `(:_Staged {_key})` and graphstage's mark on its relationships, and two statements before the first op that clear the keys of the plan's `CreateNode` and `DeleteNode` ops | None ends in another graph than a load from nothing followed by the other writer's pass. Before the comparison the pass ran over every key in the 301, which test the load, and over the keys of the plans alone in the 32, which test rules 4 and 5. 2,994 loads went through at the first try, 182 at the second, 30 at the third, 15 at the fourth, 2 at the fifth and 3 at the sixth, so 3 to 10% of the loads of a run met a refusal: a deadlock, `EntityNotFound`, a commit refused with `ConstraintValidationFailed`, or a marked relationship that the other writer added to a node after the clearing |
| The same histories without graphstage's mark on its relationships | The same, without the mark | 15 of 72 end in a wrong graph |
| Seven commits on all 31,466 real records, compiled by the prototype engine under the data repository's manifests, each followed by its real load of its own store and its real pass: 1. An edit. 2. A delete of a record that others point at. 3. A reference to a node that only the other writer knows, and one to an id that nobody knows. 4. A record for that node. 5. The deleted record again. 6. A delete of a record that the other writer still knows. 7. The end of both references | One statement an op, as in the histories | No difference after any load or any pass, and 0 to 4 references pending after a commit. Clearing and load took 0.003 to 0.10 s, and what the load cleared was back after the pass, 0.11 to 0.24 s for one to three keys. The data repository's own loader takes 2.5 to 5.6 s for the same commits. The whole graph at the end equals the one of the larger form, value for value |
| The earlier batch runs, with the texts one by one: 624 checks of single statements, run three times, with one constraint, with both, and with the hinted texts | The batch texts without parts of the printed form: the relationship texts without the test for `_Staged`, `SetEdgeProps` and `DeleteEdge` with a plain `MATCH` of the relationship, the look for foreign relationships without its flags and the ledger's lock with six fields. In part of the runs also without the hints, with the rows of `CreateNode` for making way, and with one pattern for the relationship and its ends in `SetEdgeProps` and `DeleteEdge` | None differs |
| The same texts in races with the other writer: 957 races in 87 forced orders, 320 more on a stale sample of the index, and 176 controls | The same | Every graph was right. Deadlocks fell 231 times on the other writer and 11 times on the load, and `EntityNotFound` 55 and 22 times |
| The apply in batches: 329 checks, with 32 loads stopped and sent again, a second process that carries a load on, the constraint check before an apply, the guard for the lookup property, refusals and time limits | The same | All right, apart from two plans that break a pair rule: a key in two `CreateNode` ops read like a race and was tried again for the full 30 s, and a doubled pair in one row beside a missing end in another gave `CreateEdge` and `SetEdgeProps` the expected row count |
| 176 random histories with 1,685 loads in 6,779 transactions, 446 of the loads stopped and sent again, and 117 of the histories beside two real passes of the other writer | The same | No difference after any load. 6,603 transactions were stored at the first try, 154 at the second, 20 at the third and 2 at the fourth. The 117 histories beside the passes had 4,549 of them, 4,373 at the first try, and each of the 2,230 of the 59 quiet histories was stored at its first try. A deadlock was the answer to a `COMMIT` 66 times, and counted as rolled back |
| The batch texts as printed: 434 single cases, 599 checks of an apply that was stopped, carried on and refused, and 645 checks of a plan from the graph, also over a load mark. 261 races with the other writer, 174 on a fresh sample of the index and 87 on a stale one. 960 plans of statements. Two callers at one load: 621 checks with forced orders and killed processes, two of the cases with three callers, of which one is dead and two wait. Two to four callers in 150 random runs: 812 checks. One load behind a proxy that drops a `COMMIT`, hides its answer or delivers it late: 40 cut connections. 190 checks of the other writer's side. Then 600 random histories, 400 of them beside two real passes of the other writer at every load and 200 quiet: 9,667 calls of the apply in 23,167 transactions, of which 7,008 ended as loads and 2,659 were stopped. The 7,008 are 5,849 loads of a commit, 836 repairs by a plan from the graph and 323 loads that took a stopped load back to where it began, and a plan from the graph was made 859 times to finish a stopped load | The texts as printed, sent by the data repository's own apply, which is written to the rules of [Loads in several transactions](loading.md#loads-in-several-transactions). The lock statement returned every printed field but `forward_since` | No graph differs, apart from the differences that the runs planted, and none of the 960 plans holds an `Expand(All)`. No load of the real records, first or later, has run through these texts: the first load of these runs was of invented records in the real numbers, and the seven commits on the real records ran with one statement an op |
| The same texts with a plain `MATCH` of the relationship in `SetEdgeProps` and `DeleteEdge`: the single cases, the checks of an apply and of a plan from the graph, the plans, the cut connections and the checks of the other writer's side again, in the same numbers. 870 races: 435 on a fresh sample, 261 on a stale one and 174 with the other writer's label write before its properties. Two callers: 611 checks with forced orders, two of the cases with three callers, and 815 in 150 random runs of two to four callers and with killed processes | The printed texts with that one change | Every graph was right at the end. The 1,131 races of both forms cover 87 forced orders, each with the outcome of the earlier batch runs, with 44 controls beside them. Of the 288 plans of the relationship texts, 138 got `Expand(All)` in this form |

### Steps

1. `ops.py`, first release: `SetEdgeProps`, `props` on `CreateEdge`, the functions that apply ops to a snapshot and compare two snapshots under this model, with the preconditions, and the pair rules of `changeset_problem` for a plan of format 2. `apply_changeset` and `diff_snapshots` of 0.2.2 stay in `compile.py` for plans of format 1 until that module goes. Ops, their labels and their maps cannot be changed.
2. `order.py`: `SetEdgeProps` in the third phase.
3. `emit.py`: the statement that makes way, which gets the keys alone.
4. `plan.py`: `created`, `changed` and `deleted` in the first release, `lists_complete` in the second, and the third phase title.
5. `db.py`: the statement that makes way before each `CreateNode` batch in the same transaction, `cleared_nodes` and `cleared_relationships` on `Applied`, and the pair rules asked in the first pass over a plan file, as `_refuse_unfit` asks `changeset_problem` in 0.2.2.
6. Tests: each row of the pairs in `test_changeset_rules.py`, each precondition and the phase of `SetEdgeProps` in `test_ir_and_ordering.py`, and the three lists of a plan. In `test_apply_neo4j.py`: a load that makes way for a node with marked relationships, the same load sent again, and the two counts. Before a release, random histories beside a stand-in writer that keeps rules 4 and 5, each ending in the graph of a load from nothing followed by the writer's pass.
7. `SPEC.md` §4 for the ops, the pairs and the preconditions, §3.6, where `apply_changeset` raises for a precondition that fails, §5, and §7 for making way and the two counts. `AGENTS.md` step 10: what a plan and a load tell another writer.

### Decide

- What a load does with another program's data at a node that it creates or deletes. Recommended: the load makes way, and a reference to a key without a source is pending. The other option keeps the node, with stubs, the take-over of a node and its release ([Take-over and release](stubs.md#take-over-and-release)), and is built when a user's other writer cannot write its values again. `TODO.md` has the options.

## The statements

### Today

- `statements_of` in `emit.py` gives one statement an op, and `_run_statements` in `db.py` sends them one at a time. No statement returns a count: one that matches no node changes nothing and passes (`SPEC.md` §11, "Drift").
- A statement finds its node and then writes. The ledger's lock in `_locked_ledger`, `SET m._lock = true`, is the one write that comes before a read.
- `CreateEdge` matches both ends in one `MATCH` clause, and `DeleteEdge` has both ends and the relationship in one pattern.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. One statement an op, which finds its node and then writes | Nothing: the statements of 0.2.2 | | A value read before the node's lock can be older than what another writer committed, a statement that matches nothing passes, and a first load of 67,873 ops is 67,873 statements |
| B. One text per kind of op and label set, label or relationship type, run with `UNWIND $rows`, each of which writes before it reads and returns a count | Every statement text of `emit.py`, and `db.py` sends them in batches and compares the row counts | L | No load of the real records has run through the texts, and Neo4j 5.26.35 Community is the one server that they have met |

### Recommended

B. Each statement writes before it reads, because a value read before the node's lock can be older than what the other writer committed. A `MATCH` by the lookup takes no lock in a statement that only reads. In a statement that writes anywhere it keeps a shared lock on the key until the commit when it finds the node, and an exclusive one when it finds none, as a `MERGE` does. `CreateNode` after the statement that makes way therefore waits for the open transactions that found the old node with such a `MATCH` or with a `MERGE`, and a deadlock there is tried again ([Failures](loading.md#failures)). The lock rules were run on Neo4j 5.26.35. The texts as printed ran one by one, in an apply, in races, with several callers and in 600 random histories with 7,008 loads that ended, and no graph differed apart from the differences that the runs planted ([Making way](#making-way)). The texts are those of the running example, with `Track` for a label set, `Seasonal` for a label and `MANAGED_BY` for a type.

```
// Making way, sent before each CreateNode batch with the keys of its rows alone: a node of another writer under a key that gets a source goes, with the other writers' marked relationships on it
UNWIND $rows AS row
MATCH (n:Entity {id: row.key}) USING INDEX SEEK n:Entity(id)
WHERE NOT n:_Staged
SET n:Entity                                           // takes the lock of the node and of its relationship counts
WITH n
OPTIONAL MATCH (n)-[r]-() WHERE r.derived = true
DELETE r
WITH DISTINCT n
DELETE n
RETURN count(*) AS cleared

// CreateNode, one text per label set. row.props holds the lookup property
UNWIND $rows AS row
MERGE (n:Entity {id: row.key})
SET n._key = row.key                                   // takes the lock
WITH n, row, n:_Staged AS ours
SET n += row.props
SET n:_Staged:Track                                    // the label write raises EntityNotFound for a node that was deleted during the wait
RETURN count(*) AS rows, sum(CASE WHEN ours THEN 0 ELSE 1 END) AS not_ours

// SetProps
UNWIND $rows AS row
MATCH (n:Entity {id: row.key}) USING INDEX SEEK n:Entity(id)
WHERE n:_Staged
SET n:_Staged                                          // takes the lock, and raises EntityNotFound for a node that was deleted during the wait, where the property write alone would be lost
SET n += row.props
RETURN count(*) AS rows

// AddLabel, one text per label, so a batch holds the rows of one label. RemoveLabel has REMOVE in the place of SET
UNWIND $rows AS row
MATCH (n:Entity {id: row.key}) USING INDEX SEEK n:Entity(id)
WHERE n:_Staged
SET n:Seasonal                                         // takes the lock, and raises EntityNotFound for a node that was deleted during the wait
RETURN count(*) AS rows

// CreateEdge, one text per type. The three relationship texts test _Staged at both ends
UNWIND $rows AS row
MATCH (a:Entity {id: row.src}) USING INDEX SEEK a:Entity(id)
WHERE a:_Staged
MATCH (b:Entity {id: row.dst}) USING INDEX SEEK b:Entity(id)
WHERE b:_Staged
MERGE (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r = row.props, r._staged = true
RETURN count(*) AS rows

// SetEdgeProps. row.changes holds a null for each property to remove
UNWIND $rows AS row
MATCH (a:Entity {id: row.src}) USING INDEX SEEK a:Entity(id)
WHERE a:_Staged
MATCH (b:Entity {id: row.dst}) USING INDEX SEEK b:Entity(id)
WHERE b:_Staged
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r += row.changes
RETURN count(r) AS rows

// DeleteEdge
UNWIND $rows AS row
MATCH (a:Entity {id: row.src}) USING INDEX SEEK a:Entity(id)
WHERE a:_Staged
MATCH (b:Entity {id: row.dst}) USING INDEX SEEK b:Entity(id)
WHERE b:_Staged
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
DELETE r
RETURN count(r) AS rows

// DeleteNode
UNWIND $rows AS row
MATCH (n:Entity {id: row.key}) USING INDEX SEEK n:Entity(id)
WHERE n:_Staged
SET n:_Staged                                          // takes the lock of the node and of its relationship counts
WITH n
OPTIONAL MATCH (n)-[r]-() WHERE r.derived = true
DELETE r
WITH DISTINCT n
DELETE n
RETURN count(*) AS rows

// the look for foreign relationships. row.staged is true for a key of DeleteNode, where it reads graphstage's own node, and false for a key of CreateNode, where it reads the node of another writer. row.own leaves out the relationships with graphstage's mark
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})-[r]-(m) USING INDEX SEEK n:Entity(id)
WHERE (n:_Staged) = row.staged
  AND (r.derived IS NULL OR r.derived <> true)
  AND (NOT row.own OR r._staged IS NULL OR r._staged <> true)
RETURN n.id AS key, type(r) AS type, startNode(r) = n AS outgoing,
       coalesce(m.id, elementId(m)) AS other, coalesce(r._staged = true, false) AS own_mark
ORDER BY key, type, other LIMIT 100

// the ledger's lock, which returns forward_since and every field that the apply compares. written_types is updated in the statement that writes it, without a read. A plan from the graph holds every property of the ledger node, which plan_from_graph reads with a statement of its own, and its apply compares the fields of this row with those that the plan holds. A ledger that was deleted during the wait returns one row in which every value is null, and a database without a ledger no row
MATCH (m:_StagingMeta)
SET m._lock = true
RETURN m.singleton AS singleton, m.applied_ref AS applied_ref, m.rules AS rules,
       m.compile_version AS compile_version, m.lookup_label AS lookup_label,
       m.lookup_property AS lookup_property, m.loads AS loads, m.forward_since AS forward_since,
       m.loading_from AS loading_from, m.loading_ref AS loading_ref, m.loading_id AS loading_id,
       m.loading_step AS loading_step, m.loading_rules AS loading_rules,
       m.loading_compile_version AS loading_compile_version, m.loading_graph AS loading_graph
```

| Point | Rule |
|---|---|
| Finding a node | Every statement finds its node through the lookup, and `WHERE n:_Staged` picks graphstage's own. One uniqueness constraint serves all of them ([The lookup](#the-lookup)) |
| The hint at a `MATCH` | Every `MATCH` on the lookup carries `USING INDEX SEEK n:Entity(id)` after its pattern: in the statement that makes way, `SetProps`, `AddLabel`, `RemoveLabel`, `DeleteNode`, the three relationship texts, with one hint for each end, and the look. A `MERGE` needs none. Right after a first load the planner still has the index's sample of the empty database and plans a scan. The batch form scans in more places than one statement an op, because its value comes from `UNWIND`, where a parameter gives the planner one row. At 31,466 nodes, 1,000 rows took, in ms without the hint and with it: making way 16,315 and 13, `SetProps` 7,682 and 20, `AddLabel` 13,910 and 32, `DeleteNode` 16,964 and 21, `SetEdgeProps` 9,025 and 39, `DeleteEdge` 8,135 and 27. A scan also locks no key, so the other writer can make a node between making way and `CreateNode`: it did in 62 of 64 forced races, and in 0 of 304 with the seek. The graph was right after the second try each time, because `not_ours` was above `nodes_created`. In the earlier batch runs the hinted texts gave the same outcome as the texts without the hint in 624 checks, 261 races and 33 histories with 308 loads |
| A hinted statement whose index is gone | It runs with the notification `Neo.ClientNotification.Schema.HintedIndexNotFound` when the server's `dbms.cypher.hints_error` is false, and is refused with `Neo.ClientError.Schema.IndexNotFound` when it is true. `apply_plan` stops before its first transaction when no uniqueness constraint holds the lookup pair ([The lookup](#the-lookup)), so a load meets either only when the constraint goes while it runs. The apply reads the notifications of its hinted statements, and `HintedIndexNotFound` ends the load with a `LedgerError` that is not retryable. A caller's driver can have notifications turned off, so the apply opens driver sessions of its own with `notifications_min_severity="WARNING"` and the category `HINT` on, which overrides the driver's setting |
| The ends of a relationship | `CreateEdge`, `SetEdgeProps` and `DeleteEdge` test `_Staged` at both ends, as the runs with one statement an op did through `(:_Staged {_key})`. Without the test, a `CreateEdge` after a node with `_Staged` was deleted against rule 3 of [Ownership](#ownership) would write a relationship with graphstage's mark on the node that another writer made under the key, and its row count would pass. With the test the load stops on the count. `SetEdgeProps` and `DeleteEdge` find both ends first, each with its hint, as `CreateEdge` does. In a database of 10,001 nodes, one of them with 10,000 relationships of the type, 1,000 rows of `SetEdgeProps` and of `DeleteEdge` took 9.5 s and 8.2 s in the form that walks from one end, with the relationships into the node, and 0.17 s and 0.05 s with both ends found first and hinted. With both ends found first and no hint the planner walks the relationships when they point out of the node: 7.7 s and 6.4 s, against 0.05 s with the hints |
| A node with many relationships of one type | `SetEdgeProps` and `DeleteEdge` find the relationship with `OPTIONAL MATCH`, with a lookup and without one. With both ends found by a hinted seek, a plain `MATCH` of the relationship gets a look between the two nodes (`Expand(Into)`) only when the type has about 0.85 relationships or more for each node of the label, measured at 1,000, 10,000 and 31,466 nodes with all the relationships into one node. Below that the planner walks every relationship of the second end for each row (`Expand(All)`): 10,009,000 reads for 1,000 rows into a node with 10,000 relationships among 210,001 nodes. An optional match cannot be planned before its two ends are bound, and got `OptionalExpand(Into)` in every case, with 11,000 reads. A row whose relationship is absent sets and deletes nothing and adds nothing to `rows`, which is `count(r)`. Out of such a node every form is quick, 22 to 66 ms, and `CreateEdge` gets `Expand(Into)` as printed. The data repository's graph has at most 5 relationships of a type into one node, so the walk costs it nothing. The two texts ran in the cases, races and histories of the runs of the printed texts, where none of the 960 statements that were planned got `Expand(All)`, and with a plain `MATCH` in the two texts 138 of the 288 plans of the relationship texts got it ([Making way](#making-way)). The two texts of a graph without a lookup hold one row a statement and carry no hint ([The lookup](#the-lookup)) |
| `_Staged` read before the lock | Safe: only a load sets `_Staged`, a node loses it only by being deleted, and a load holds the ledger's lock |
| Making way | Sent before each `CreateNode` batch, in the same transaction, so that no pass of the other writer comes between the two, and with the keys of its rows alone, `{key}` a row: with the rows of `CreateNode` the clearing took 2.1 to 2.4 s in a first load of 31,466 nodes with 20 properties, and 0.3 to 0.5 s with the keys alone, which a later run measured again as 4 to 7 times faster. Its `cleared` count gives `Applied.cleared_nodes`, and its `relationships_deleted` counter and that of `DeleteNode` give `Applied.cleared_relationships` |
| `not_ours` | The rows of a `CreateNode` batch whose node had no `_Staged`. It has to equal the batch's `nodes_created`. With a locking seek no other writer makes a node under the keys after the clearing. `not_ours` above `nodes_created` shows a clearing that ran without the seek, and the next try repairs it ([Failures](loading.md#failures)). A missing constraint does not show in it: with a plain index two nodes came to stand under one key, 8 of 8, and both counts were 3. `CreateNode` adds its properties with `+=`, so a load that runs again keeps what the other writer put on the new node in between |
| A node deleted while a statement waited for its lock | The cases were run one by one. A property write (`SET n.x = …`, `SET n += map`, `SET n = map`, `REMOVE n.x`, also after a `MERGE` that found the node) returns its row and counts the property, and there is no node. A label write (`SET n:Label`, also of a label that is there, and `REMOVE n:Label`) and a `CREATE` or `MERGE` of a relationship raise `EntityNotFound`. Every statement that writes to a node therefore holds a label write. `CreateNode` has one, which a tidy-up must leave in, and `SetProps` starts with `SET n:_Staged`: without it the forced case returned `rows: 1` and wrote nothing. With it the statement raises, the retry matches one row fewer, and the load stops on the count. The case takes a writer that deletes a node with `_Staged`, which rule 3 forbids, or a person at a console. In the runs of the larger form each of 12 forms that write to a node raised, and no node was left |
| Batches | `UNWIND $rows` of 1,000 rows, or of `transaction_rows` where that is lower, grouped by statement text over a whole phase ([Batches](loading.md#batches)). The data repository measured 73 statements and 5.3 s with the commit for 67,873 ops this way, against 23,139 statements and 63 to 72 s with a new batch wherever the statement text changes from one op to the next in plan order, both in one transaction on a 1 GB heap and with the texts of 0.2.2 behind `UNWIND $rows AS row`, which find a node by `(:_Staged {_key})` |
| Row counts | Every batch returns the rows it matched. For a create or a set the number has to equal the rows sent: fewer means a missing node, a missing end or an end without `_Staged`, and more means two marked relationships between one pair, which give 2 for one row. A delete may match fewer, because a load that runs again has done some of them before. A mismatch outside the `not_ours` case is an `ApplyError` that is not retryable, after the transaction is rolled back. The counts have a limit: a doubled pair in one row and a missing end in another give the expected count for `CreateEdge` and `SetEdgeProps`, and only a plan that breaks a pair rule of [Making way](#making-way) leads there |
| Order of rows | By key inside every batch, which gives two writers that both work in key order one lock order inside a batch. A transaction of several batches still takes keys out of order, since locks are held to the commit, and a seek that finds no node keeps its key locked until then. The deadlocks that remain are tried again |
| A node with 50 or more relationships | Neo4j lets a writer add a relationship to such a node without the node's lock, under a lock against the node's deletion. Run with a delete and another writer at full speed for 8 s on a node with 60 relationships: beside a writer that adds its relationship with `CREATE`, a delete that locks with a label write stored 427 deletes, each at the first try, and one that locks with a property write stored 141, 56 of them at the first try, and met 190 refusals of its commit with `ConstraintValidationFailed`, which the driver does not retry. Beside a writer that uses `MERGE`, as the data repository's pass does, both forms store every delete at the first try. `SetProps` starts with a label write and so takes the same lock. In runs of 6 s beside a writer that uses `MERGE` nothing changes, with 101 loads and 184 writes stored with and without the label write while the load holds its transaction for 50 ms. Beside a writer that uses `CREATE` that writer stores 60 relationships in place of 198, because it waits for the load's commit. No run met a deadlock or a second try |
| A node below 50 relationships, beside a writer that uses `CREATE` | On a node with 5 relationships the deadlock that the other writer got under the property write falls on the delete under the label write: 45 for 279 deletes, of which 252 were stored at the first try, 26 at the second to fourth and 1 later. The label write of `SetProps` turns the wait into a deadlock that falls on the load: 30 for 340 loads that hold nothing open, of which 320 were stored at the first try, 13 at the second and 7 later, and 6 for 144 loads that hold their transaction for 20 ms. The writer is never refused and loses no write, by the names and relationship counts of every node. With the property write alone no load met a deadlock, and beside a writer that uses `MERGE` none did in either form. The apply tries a refused or deadlocked transaction again |
| The lookup property | `row.props` of `CreateNode` holds it. The apply refuses a row whose map lacks the lookup property or holds another value than the key, with `EmitError` in its pass over the ops before the first transaction: the `MERGE` finds or makes the node under the key, and the map would then give it another one, which nothing in the statement refuses |
| The lock of a delete | `DeleteNode` and the statement that makes way take their lock with a write of a label that the node has, which also locks the node's relationship counts and so holds back another writer's `CREATE` of a relationship until the commit, which a property write does not. Alone, 1,000 rows take 26 ms, against 31 ms with a property write and 23 ms for the match without a write, and beside a `MERGE` writer eight runs of 5 s stored 973 deletes with the label write and 858 with the property write. The retry of a refused commit stays, for a writer that the lock does not stop |
| `MATCH (a), (b)` in one clause | Neo4j attaches the notification `03N90`, a cartesian product, to every such statement, so the relationship texts match each end in a clause of its own. The two clauses drew none in the `CreateEdge` of the larger form, which has them without the test for `_Staged` |
| Cypher versions | The statements carry no version prefix, which a server before 2025.06 refuses. Neo4j's parser and semantic checks passed the texts of the larger form under Cypher 5 and Cypher 25. What the main form adds or changes ran on a Neo4j 5.26.35 server, which reads it as Cypher 5, and the parser has yet to read it under Cypher 25 |
| Editions and formats | The lock rules were read in the source of Community 5.26.35, which uses the record format, and run there. Enterprise's block format and pipelined runtime, a cluster, and the `MERGE` operators of 2025.09 and later are not run |
| A first load of the data repository's size | 31,466 nodes and 36,407 relationships. With the batch texts that the larger form prints, in 15 transactions: 73 statements, 5.3 and 7.7 s in two runs, also when the load was stopped after 3 of the 15 and sent again, and no difference when read back. With the printed texts in 15 transactions: 8.9 s for invented records in those numbers, with 6 properties a node, where the real records have 20, and one a relationship, on a heap of at most 512 MB. The lookup form of the first batch texts of the larger form costs nothing that shows against the `MERGE (n:_Staged {_key})` form of 0.2.2: three forms were loaded one after another on one server on a busy machine, the form of 0.2.2 first and that lookup form last, and the order favours the last. The same load in one transaction, on a 512 MB and on a 1 GB heap, is under [Loads in several transactions](loading.md#loads-in-several-transactions) |

1,000 rows of `SetEdgeProps` and of `DeleteEdge` into a node with 10,000 relationships of the type, in a database of 210,001 nodes, on a stale and on a fresh sample of the index:

| Text | `SetEdgeProps` | `DeleteEdge` | Reads | In 40 small cases for each statement |
|---|---|---|---|---|
| `MATCH (a)-[r]->(b)` after the two seeks | 2,148 and 1,764 ms | 1,829 and 1,721 ms | 10 million | The answer that the others are compared with |
| `OPTIONAL MATCH` with `count(r)` | 52 and 30 ms | 32 and 25 ms | 10,000 to 11,000 | Answers as the plain `MATCH` |
| The match in a subquery | 31 and 25 ms | 24 and 29 ms | 8,000 to 9,000 | Answers as the plain `MATCH`. The subquery imports its variables with `WITH`, which Neo4j deprecates from 5.23, and the scope clause that replaces it needs 5.23 |
| `WITH DISTINCT row, a, b` before the match | 43 and 32 ms | 30 and 27 ms | 8,000 to 9,000 | Differs in 8, where a row sent twice counts once. A plain `WITH row, a, b` before the match changes nothing |

| Text or part | What ran | What did not |
|---|---|---|
| The ten texts as printed | One by one, in an apply, in races, with several callers and in 600 random histories with 7,008 loads that ended, sent by the data repository's own apply ([Making way](#making-way)) | A load of the real records, first or later |
| The row of the ledger's lock | Every printed field but `forward_since` | `forward_since`, which is designed and reasoned alone |
| `SetProps`, `AddLabel`, `RemoveLabel`, `DeleteNode` | Apart from the hint they are also the texts of the larger form, where `SetProps` ran in 389 checks of single statements, `DeleteNode` one by one, and both in 553 random histories with 3,873 loads and end to end on the real records ([The statements](stubs.md#the-statements)) | |
| The read of a hinted statement's notifications | | It is in no run: the data repository's apply reads both constraints once before its first transaction and stops when one is missing, and no run dropped a constraint between two transactions of a load |
| Servers | Neo4j 5.26.35 Community, which reads the texts as Cypher 5 | Cypher 25 on a server, an Enterprise server, a cluster, and every other version |

### Steps

1. `emit.py`: one text per kind of op and label set, label or relationship type, run with `UNWIND $rows`: the lookup with its hint at every `MATCH`, `_Staged` tested at both ends of a relationship, the optional match of `SetEdgeProps` and `DeleteEdge`, `_staged` on relationships, and the other writers' mark in the text. `emit_op` stays for plans of format 1.
2. `db.py`: batches by statement text over a phase with the row counts compared, rows sorted by key, `not_ours` against the nodes created, the refusal of a `CreateNode` row whose map lacks the lookup property or holds another value than the key, the full row of the ledger's lock ([Batches](loading.md#batches)), and the read of the notifications of the hinted statements, in driver sessions that the apply opens with `notifications_min_severity="WARNING"` and the category `HINT` on, with `LedgerError` for `HintedIndexNotFound`.
3. Tests: the exact text of each statement in `test_emit.py`, as in 0.2.2. In `test_apply_neo4j.py`: each text planned under Cypher 5 and under Cypher 25, on a server from 2025.06 on and skipped on an earlier one, and each text as printed: the count of each statement, each kind of write to a node deleted during the wait, a `CreateEdge` whose end has no `_Staged`, `SetEdgeProps` and `DeleteEdge` on a relationship that is absent and into a node with many relationships of the type, a statement right after a first load, a hinted statement after its constraint was dropped during a load, and a delete beside a writer that adds relationships to a node with 5 and with 60. Before a release, races and random histories with the printed texts beside a stand-in writer.
4. `SPEC.md` §6: the texts and the rule that a statement writes before it reads. §7: the row counts and the order of rows. §11: the rows "Scale" and "Drift", and the server version, edition and format that were run.

## Foreign relationships

### Today

- `DeleteNode` is a plain `DELETE`, so the database refuses a node that still has a relationship.
- `_refuse_unmanaged_relationships` in `db.py` looks before the first `DeleteNode`, and again after a commit that the database refused with a constraint error. It raises `ApplyError` with "the plan deletes a node that has relationships the plan does not manage", which names up to five nodes by key with their relationship types, as text.
- Every relationship that the plan does not delete counts, whoever wrote it. `AGENTS.md` tells the operator to delete it by hand, or to rebuild as in step 11.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Every relationship that the plan does not delete stops the apply | Nothing: 0.2.2 | | A node on which another writer keeps relationships can never be deleted, and a caller reads the message as text |
| B. A declared mark | A relationship with the mark of `others.relationships` goes with the node. Any other stops the load with `ForeignRelationships`, which lists them as data | S | A relationship without the mark stops the load until it is removed |
| C. `DETACH DELETE` | Every relationship goes with the node | | A relationship that nobody declared goes without a message, which the plain `DELETE` of `emit.py` is there to prevent |

### Recommended

B. The other writer keeps relationships on graphstage's nodes, so a delete takes those along, and a relationship that nobody declared still stops the load. In the 333 histories of [Making way](#making-way) a marked relationship that the other writer added to a node after the clearing stopped a try, and a later try went through. The look as printed ran in the data repository's runs of the printed texts, and the sweep of a plan from the graph repaired four hand edits and was right in 60 quiet random histories and in 150 beside two real passes of the other writer, with damage by hand before each repair.

| Point | Rule |
|---|---|
| What stops the load | A relationship that the look returns: one without the other writers' mark on a node to delete, or on a node of another writer under a key that gets a source. The load stops with `ForeignRelationships`, an `ApplyError`, in a graph with a lookup. A graph without one keeps the look and the `ApplyError` of 0.2.2 |
| What goes with the node | The relationships with the other writers' mark, which `DeleteNode` and the statement that makes way delete before the node |
| The look before the first transaction | With the keys of `DeleteNode` as `staged: true, own: true` and the keys of `CreateNode` as `staged: false, own: false`. graphstage's mark is left out on a node to delete, because the plan's `DeleteEdge` batches have not run. A plan from the graph sends the keys of `CreateNode` with `own: true` there as well, because its first transaction sweeps the relationships with graphstage's mark at a node without `_Staged` before any batch makes way |
| The look inside a transaction | Again immediately before each batch that makes way and each batch of `DeleteNode`, with the rows of that batch and `own: false`: every `DeleteEdge` batch has run by then, and no plan holds a `DeleteEdge` on the key of a `CreateNode` |
| A relationship with graphstage's mark | One that the look returns is in the error with `own_mark` true. The error is then not retryable, and its message names `gse check` and a plan from the graph, which removes such a relationship: with its sweep when an end lacks `_Staged`, and with a `DeleteEdge` otherwise, for every type in the ledger's `written_types`. In the apply of a plan from the graph, a look inside a transaction returns a relationship with `own_mark` only when it arrived after the sweep or when its type is absent from `written_types` |
| The sweep of a plan from the graph | Every relationship with graphstage's mark joins two nodes with `_Staged`: `CreateEdge` tests both ends, and a node loses `_Staged` only by being deleted. One that breaks this comes from a hand edit, or from a program that set the mark on a relationship of its own or took `_Staged` from a node, against rule 2 or 3 of [Ownership](#ownership). No op removes it, since the relationship texts test `_Staged` at both ends, and the look stops every load that makes way or deletes at its node. The first transaction of the apply of a plan from the graph ([Check and repair](loading.md#check-and-repair)) therefore sends, after the ledger's lock and before its first batch, one statement for each type that the ledger's `written_types` then holds, which are the types of `Plan.graph` and those of the plan: `MATCH (a)-[r:MANAGED_BY]->(b) WHERE r._staged = true AND NOT (a:_Staged AND b:_Staged) DELETE r`. No other plan sends it, and it is one statement a type, outside the batches |
| What the sweep repairs | `plan_from_graph` counts a relationship as there only between two nodes with `_Staged`, so the plan creates again whatever the sweep deletes and the commit holds. A node that lost `_Staged` is made again in the same apply: the sweep takes graphstage's relationships from it, the statement that makes way deletes it as the node of another writer, which it looks like without the label, and the plan creates the node and its relationships. The statement's `relationships_deleted` counter gives `Applied.swept_relationships` |
| A relationship with graphstage's mark of a type that `written_types` lacks | It is in no read and no sweep, and only a hand edit makes one. The error names the type, and its message gives the statement to run by hand, `MATCH ()-[r:TYPE]->() WHERE r._staged = true DELETE r` with the type in place: graphstage has written no relationship of that type, so every marked one is such an edit. Such a relationship stops a plan from the graph in the transaction that makes way at its key, with the transactions before it stored and the load mark in place, and after the delete by hand a new plan from the graph finishes the load. The statement is in no run |
| A commit refused with `ConstraintValidationFailed` | In a transaction that deletes or makes way it is tried again ([Failures](loading.md#failures)), and the look of the next try names a relationship that arrived after the look of the first |
| A row whose `type` is null | A relationship that another transaction deleted during the look. The apply leaves it out, as in 0.2.2. The data repository met 2 such rows in the 1,192 looks of one run, whose output was overwritten, and none in the 978 looks of its stored rerun |
| `ForeignRelationships` | `relationships` is a list of records, one for each relationship that the look returned, under the names of the look's columns: `key`, `type`, `outgoing`, `other` and `own_mark`. It holds up to 100, without the rows that the apply leaves out for a `type` that is null, and `more` says whether the look reached that limit |
| In a check | `check_graph` with `foreign=True` counts the relationships on graphstage's nodes that carry neither mark ([Check and repair](loading.md#check-and-repair)) |
| What ran of the sweep | It scans every relationship of each type, the other writer's included, as `DirectedRelationshipTypeScan`, a filter and the delete: 0.03 s for 35,493 relationships of two types, 0.06 s for a type with 110,000 and 0.5 s for that type with 1,010,000, in a database of 240,000 nodes with 256 MB of page cache, as medians of six runs on a busy machine, where it found nothing to delete. The data repository planted four hand edits: a relationship with graphstage's mark to a node of the other writer and one from such a node, `_Staged` taken from a node with relationships, and `_Staged` taken from both ends of a relationship. The sweep repaired all four, and after the other writer's next pass the graph equalled one without the edit. In 60 quiet random histories and 150 beside two real passes of the other writer, with damage by hand of eight kinds before each repair, it was right every time, over 3,000 loads, 840 repairs from the graph and 1,095 relationships swept, where 17 of 20 histories with the same damage and no sweep failed. It has not run at the real size with something to delete |
| What is shown and what is only designed | The look as printed, with `row.staged`, `row.own` and `own_mark`, ran in the runs of the printed texts, and the earlier batch runs sent it without its flags ([Making way](#making-way)). `ForeignRelationships`, `Applied.swept_relationships` and the message for a relationship with `own_mark` that the sweep did not reach are designed, and no run has had a check report a relationship with graphstage's mark at a node without `_Staged` |

### Steps

1. `emit.py`: the other writers' mark in `DeleteNode` and in the statement that makes way, and the text of the sweep, one for each relationship type.
2. `db.py`: the text of the look with its flags, where 0.2.2 has the text of its own look. The look runs before the first transaction, with `own: true` for the keys of `CreateNode` in a plan from the graph, immediately before each batch that makes way and each `DeleteNode` batch, and in the next try after a refused commit. For a plan from the graph, the sweep in its first transaction, after the ledger's lock and before its first batch, once for each type in `written_types`, and `swept_relationships` on `Applied`, built with `plan_from_graph` ([Check and repair](loading.md#check-and-repair)). `_refuse_unmanaged_relationships` and its `ApplyError` stay for a graph without a lookup.
3. `errors.py`: `ForeignRelationships`, an `ApplyError`, with `relationships` and `more`. `__init__.py`: `ForeignRelationships`.
4. Tests in `test_apply_neo4j.py`: a marked relationship goes with its node, at a delete and where a load makes way. An unmarked one stops the load and is listed with its direction and its other end. One with graphstage's mark is listed with `own_mark` true, and the error is not retryable. One written after the first look is named by the look of the next try. More than 100 set `more`. A relationship with graphstage's mark at a node of another writer and a node that lost `_Staged` are each repaired by a plan from the graph, with the count in `swept_relationships`. A relationship with graphstage's mark of a type that `written_types` lacks stops a plan from the graph, and the message gives the statement to run by hand.
5. `SPEC.md` §7: the row "A node to delete has a relationship the plan does not manage" stays for a graph without a lookup and gains `ForeignRelationships` for a graph with one. `AGENTS.md`: the same for the row for `the plan deletes a node that has relationships the plan does not manage` in the table of errors, and the row on a relationship to a node without `_Staged` under "What passes without an error".
