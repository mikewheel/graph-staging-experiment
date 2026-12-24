# A database that other programs build on

| Feature | Recommended | Size | Release |
|---|---|---|---|
| [The boundary](#the-boundary) | Staged nodes and relationships are closed to change and open to new relationships | S | Second |
| [Ownership](#ownership) | `_Staged` on graphstage's nodes and `_staged: true` on its relationships, and nothing declared about anyone else | M | Second |
| [The ops of a plan](#the-ops-of-a-plan) | `SetEdgeProps`, `props` on `CreateEdge`, the pair rules of format 2 and the lists `created`, `changed` and `deleted` | M | First |
| [The statements](#the-statements) | One text per kind of op, run with `UNWIND $rows` and a row count | M | Second. The first has three texts in the statement form of 0.2.2 |
| [Foreign relationships](#foreign-relationships) | `foreign_relationships = "fail"` or `"detach"` for another program's relationships on a node that a load deletes | S | Second |

graphstage stages data: it turns the files of a commit into a graph, and the further shaping of that data is the work of other programs, in the same database or in another store. The features give those programs one rule. What graphstage wrote is closed to change, and everything else is theirs: nodes of their own, and relationships of their own, also to and from the nodes that graphstage wrote. graphstage knows its own nodes and relationships by its marks and holds no list of anything that belongs to another program. The examples are the graph of refuges, tracks and agencies ([The first example](complete-use.md#the-first-example)), beside a program that computes which refuges lie near each other and writes `NEAR` relationships between them, and that keeps `(:Region)` nodes of its own with `IN_REGION` relationships from refuges.

![gse load, on a commit of the data repository, writes staged nodes with the label _Staged and staged relationships with _staged: true into a Neo4j database, with a ledger that holds the commit. Another program reads them and adds nodes and relationships of its own, also to and from staged nodes. A change that it makes to a staged node or relationship is drift, which the check reports and a repair removes, and its relationships on a node that a load deletes stop the load or go with the node, as the repository declares.](../docs/diagrams/shared-database.svg)

The features are designed and not built, and graphstage holds the statements and the apply of 0.2.2. The measurements are the data repository's, on Neo4j 5.26.35 Community with driver 6.4.1.

## The boundary

### Today

- `AGENTS.md` step 2 asks for a database that holds nothing else. graphstage touches the nodes labelled `_Staged`, the relationships between them and the ledger (`SPEC.md` §7).
- A property or a label that something else wrote on a staged node is kept until a commit gives the node one of that name or deletes the node, since `SetProps` is `SET n += $set`. The check script of `AGENTS.md` step 3 reports each as a difference.
- A relationship of another program between two staged nodes, with the type and direction of a planned edge, is taken for that edge: `CreateEdge` is a `MERGE` on the bare pattern, and `DeleteEdge` deletes every relationship of the type between the pair. One of another type is a difference in the check.
- A relationship between a staged node and any other node is read by nothing, and stops the delete of the staged node ([Foreign relationships](#foreign-relationships)).

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. The staged graph is read-only | Nothing: graphstage is the only writer of its database. Another program writes its results into files of the repository or into a database of its own | | The shaping leaves the database in which it was meant to be easy, and a second database has to follow every load |
| B. Closed to change, open to new relationships | Another program adds nodes of its own and relationships of its own, also to and from staged nodes. A change to a staged node or relationship is drift | S, with the marks of [Ownership](#ownership) | A value that another program wants at a staged node lives on a node of its own |
| C. Declared names | The repository lists the properties and the relationship mark of the other programs, and graphstage leaves those alone on its nodes | M | graphstage's rules then name what a later stage writes, and every new property of that stage is an edit of the staging rules |
| D. Other writers at any time, on the same nodes | A declared label and property by which every writer finds a node, marks on both sides, and a load that deletes another program's node under a key that gets a source | L | Six rules that every other program follows, for the one repository that has asked |

### Recommended

B. Staging stays a layer that knows nothing of what is built on it, and the programs after it get a rule they can rely on. A is what the first release gives, and it stays right for a repository that sends its staged graph to another store.

| Thing in the database | Whose | Rule |
|---|---|---|
| A node with `_Staged` | graphstage's | Its labels and properties are those of the commit. A label or a property that another program adds, changes or removes there is drift |
| A relationship with `_staged: true` | graphstage's | It joins two staged nodes, and its properties are those of the commit. A change by another program is drift |
| A node without `_Staged` | Another program's | graphstage reads and writes none. Such a node never carries `_Staged`, and its program chooses its labels and properties freely, `_key` included: the uniqueness of `_key` holds among staged nodes alone |
| A relationship without `_staged: true` | Another program's | Between any two nodes, staged ones included, of any type and in any direction. No statement of graphstage's matches it, and the check leaves it out. On a staged node that a load deletes it is handled as the repository declares ([Foreign relationships](#foreign-relationships)) |

| Point | Rule |
|---|---|
| Drift | Never stops a load. A load between two commits writes what the commit changed, so it overwrites drift only where the commit changes the same property, label or relationship. `gse check` reports all of it, and a plan from the graph removes it ([Check and repair](loading.md#check-and-repair)) |
| A value for a staged node | Goes on a node of the other program with a relationship to the staged node, or into the files of the repository, from which the next commit stages it |
| A key without a source | A reference to it stays pending under `on_missing="defer"`, and graphstage writes nothing for it ([Pending references](projection.md#pending-references)). Another program may keep a node of its own for the thing and a relationship of its own from the staged node. The commit that brings a source for the key creates the staged node and graphstage's relationship, the plan names the key in `created`, and the other program then removes or keeps its own node |
| While a load runs | Another program may read and write. It writes to no staged node or relationship, so the two meet only where it adds a relationship to a staged node that the load deletes. Its statement then fails with `EntityNotFound` or a deadlock, and it tries again. A load in several transactions holds a load mark on the ledger between them ([Loads in several transactions](loading.md#loads-in-several-transactions)), and a program that needs the graph of one commit waits until the mark is gone |
| What a load tells another program | The plan lists the keys that it creates, changes and deletes ([The ops of a plan](#the-ops-of-a-plan)), `Applied.detached` lists the relationships that went with deleted nodes ([Foreign relationships](#foreign-relationships)), and the ledger's `loads` is a whole number that every load raises by one. A program that was handed fewer plans than `loads` has moved on works through everything it holds |
| In the example | The program writes `(refuge-quillbrook)-[:NEAR]->(refuge-fernhollow)` and `(refuge-quillbrook)-[:IN_REGION]->(:Region)`. Neither carries `_staged`, so a load leaves both alone and the check reads neither. A `grid_cell` property that it set on `refuge-quillbrook` would be drift, so it keeps the cell on a node of its own. When a commit deletes `refuge-fernhollow`, the `NEAR` relationship stops the load or goes with the node, as declared |
| What is shown and what is only designed | The rule is designed and in no run. The runs of the data repository tested an earlier design, in which every writer found a node by a declared label and property and both sides marked their relationships: of 72 random histories without graphstage's mark on its relationships, 15 ended in a wrong graph, and of 333 with it none did |

### Steps

1. `SPEC.md` §7: the table "Data of other origin in the same database" becomes the two tables above. `AGENTS.md` step 2: the row "Other data in the database".
2. The marks, the statements and the rule for a delete, each under its own heading below.

## Ownership

### Today

- `_Staged` is on every node that graphstage makes, with its key in `_key`. `manifest.py` reserves the labels `_Staged` and `_StagingMeta` and the property `_key`, and a `_key` field in a data file is a `PARSE_ERROR`.
- A relationship carries no mark. Every relationship between two staged nodes counts as graphstage's own, whoever wrote it.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. No mark on relationships | Nothing: 0.2.2 | | Another program can add no relationship between two staged nodes: one of a planned type is taken for graphstage's and deleted with it, and one of another type is a difference in every check |
| B. `_staged: true` on every relationship that graphstage writes, matched by every statement | The marker of [Edge properties](data-model.md#edge-properties). A graph that was loaded without the mark is marked once, by `prepare` | M | A property on every relationship, and a read of the marked relationships by type |
| C. A relationship is graphstage's when its type is one that graphstage writes | The ledger's list of written types decides | S | Another program cannot use a type that the commit also gives, and a commit that starts to give a type takes over every relationship of that type between staged nodes |
| D. A relationship type of graphstage's own, such as a prefix | The type of every relationship that graphstage writes | | Changes the type that queries name |

### Recommended

B, for every graph that the second release loads from a plan of format 2. graphstage then tells its relationships from every other by a mark of its own, as it tells its nodes, and needs no word from the other programs.

| Mark or name | Rule |
|---|---|
| `_Staged` | On every node that graphstage makes, and on no other, with the key in `_key`, as in 0.2.2 |
| `_staged: true` | On every relationship that graphstage makes. Every relationship statement matches on it, so a relationship of the same type that another program made between the same two nodes is a second relationship, which no statement touches |
| Names a manifest cannot use | `_key` on a node and `_staged` on a relationship. A manifest that sets one gets the error `RESERVED_NAME` with the file and the place, and so does a top-level field `_key` under the default `project` ([`project` and the node builder](projection.md#project-and-the-node-builder)) |
| The ledger | Holds `marked: true` for a graph whose relationships carry the mark, and `written_types`, every relationship type that graphstage has written, by which the check reads the marked relationships ([Loads in several transactions](loading.md#loads-in-several-transactions)). A first load of the second release creates the ledger with `marked` |
| A graph that the first release or 0.2.2 loaded | `prepare(driver, database=None)` marks it: in batches under the ledger's lock it sets `_staged: true` on every relationship between two staged nodes, which is what those releases count as graphstage's own, then sets `marked` and `written_types`. A relationship that another program wrote between two staged nodes before that gets the mark too, and the next check reports it. `apply_plan` of the second release refuses a plan of format 2 at a ledger without `marked`, with a `LedgerError` that names `gse prepare`, and `load()` runs `prepare` itself |
| The first release, and a plan of format 1 | No mark, as in 0.2.2. The apply of the first release refuses a ledger that holds `marked` or a load mark, with a `LedgerError` that names the second release |
| In a check | graphstage's part is every node with `_Staged`, with its labels and properties, and every relationship with `_staged: true`, with its properties, each once. A marked relationship that has an end without `_Staged`, which only a hand edit or a program that sets graphstage's mark can make, is a difference that names the type and both ends, and a plan from the graph removes it with its sweep ([Check and repair](loading.md#check-and-repair)) |
| What is shown and what is only designed | `prepare` with its marking, `marked` and `RESERVED_NAME` are designed. The mark in the relationship texts ran in the data repository's runs of the earlier design ([The boundary](#the-boundary)) |

### Steps

1. `emit.py`, second release: `_staged: true` in every relationship text of a plan of format 2.
2. `db.py`, second release: `prepare` with the marking in batches, `marked` and `written_types` on the ledger, and the refusal of an unmarked ledger. First release: the refusal of a ledger that holds `marked` or a load mark.
3. The engine module, first release: `RESERVED_NAME` for `_key` on a node and `_staged` on a relationship.
4. Tests in `test_apply_neo4j.py`: a relationship of another program of the same type between the same two nodes stays through `CreateEdge`, `SetEdgeProps` and `DeleteEdge`, and a check leaves it out. A graph that the first release loaded is marked by `prepare` and then loads. A marked relationship at a node without `_Staged` is a difference.
5. `SPEC.md` §7, and §3.4 and the table of errors in §4 for `RESERVED_NAME`.

## The ops of a plan

### Today

- `Snapshot` in `model.py` holds one node for each file that a manifest matches. A declared reference whose target is missing is `DANGLING_REF`, or waits as a `PendingEdge` under `on_missing="defer"`, which every plan lists and no statement writes.
- `ops.py` has seven state ops, and `order_state_ops` in `order.py` sorts them into five phases: create nodes, set properties and labels, create edges, delete edges, delete nodes.
- `changeset_problem` in `ops.py` holds the pair rules of `SPEC.md` §4, which refuse two ops of one changeset that the phases would run wrongly: two whole ops on one key, two ops on one edge, two label ops on one label of a key, two `SetProps` of a key that name one property, a `CreateEdge` on a node that a `DeleteNode` deletes and a `DeleteEdge` on a node that a `CreateNode` creates. `plan_to_json` and `plan_from_json` raise `PlanFormatError` for one, and `apply_plan` and `cold_start` raise `EmitError` before they connect. `SetProps`, `AddLabel` and `RemoveLabel` pass beside a `CreateNode` or a `DeleteNode` of their key.
- `apply_plan` returns `None`, and a `Plan` holds `from_ref`, `to_ref` and `changeset`: a caller that wants the keys a plan creates or deletes reads them from the ops.

### Recommended

`SetEdgeProps` and `props` on `CreateEdge` for relationship properties ([Relationships](projection.md#relationships)), stricter pair rules in a plan of format 2, and three lists of keys on every plan, which are what a program that follows the loads reads.

| Op | Rule | Precondition when the op is applied to a snapshot |
|---|---|---|
| `CreateNode(key, labels, props)` | As in 0.2.2 | The key is absent |
| `DeleteNode(key)` | As in 0.2.2 | The key is a node, and no edge names it once the edge ops have run |
| `SetProps`, `AddLabel`, `RemoveLabel` | As in 0.2.2 | As in 0.2.2 |
| `CreateEdge(src_key, type, dst_key, props={})` | graphstage's own relationship. The fields have the names of 0.2.2, and `props` is last and empty by default, so every call of 0.2.2 stays valid | Both ends exist once the nodes are created, and the edge is absent |
| `SetEdgeProps(src_key, type, dst_key, set, unset)` | New. Sent as one map with a null for each name in `unset`, as 0.2.2 sends `SetProps` | The edge exists, every name in `unset` is present, and no name is in both `set` and `unset` |
| `DeleteEdge(src_key, type, dst_key)` | graphstage's own relationship only | The edge exists |

| In one plan | Rule |
|---|---|
| Whole ops | One whole op per key, `CreateNode` or `DeleteNode`, and one op per relationship. 0.2.2 holds its ops to the same rule |
| `SetProps`, `AddLabel` or `RemoveLabel` beside a whole op on the same key | Refused in a plan of format 2. A plan of format 1 keeps the rule of 0.2.2, which lets them pass |
| `CreateEdge` or `SetEdgeProps` on the key of a `DeleteNode`, and `DeleteEdge` or `SetEdgeProps` on the key of a `CreateNode` | Refused |
| A name in both `set` and `unset` of one `SetEdgeProps` | Refused |
| A key in two `CreateNode` ops | Refused with `EmitError` in the first pass over the plan file, before any connection, as 0.2.2 refuses it for a plan of format 1 |
| Order | The five phases of 0.2.2: nodes, then properties and labels, then relationship creates and property changes, then relationship deletes, then node deletes. The third prints as `Phase 3 — create edges / set edge props` |
| Preconditions | Applying the ops of a plan to a snapshot raises for an op whose precondition fails, as in 0.2.2, and at the end no edge lacks an end |
| Ops as values | An op, its labels and its maps cannot be changed once the plan is made. On a prototype a caller that edited the property map of a returned `CreateNode` changed what the next compile of the same tree gave |
| `Plan.created`, `Plan.deleted` | The keys of the plan's `CreateNode` ops and of its `DeleteNode` ops. A plan with an error has neither |
| `Plan.changed` | Every other key that an op names: a node whose properties or labels change, and both ends of a relationship that is created, deleted or changed. The three lists share no key, and are worked out from the ops |
| Several loads | The lists describe one plan. A caller joins the lists of the plans that `load()` returned, in the order applied: a node that one load deleted and the next created again is in no list of a plan over the whole range, and it has lost every relationship that another program had on it |
| `Plan.lists_complete` | False for a plan from the graph that was read over a load mark, since its lists lack the keys that the stopped load had created and deleted |
| By release | `SetEdgeProps`, `props` on `CreateEdge`, the pair rules of format 2 and the three lists come with the first release ([Plan format 2](engine.md#plan-format-2)). `lists_complete` comes with the second |
| What is shown and what is only designed | The lists of a plan are in no engine. The prototype engine has no order by phase and no pair rules. For the example run an adapter sorted its ops into the five phases and held each plan to the pair rules, and the ops of each of 22 plans, applied to the graph before it, gave the graph after it |

### Steps

1. `ops.py`, first release: `SetEdgeProps`, `props` on `CreateEdge`, the functions that apply ops to a snapshot and compare two snapshots under this model, with the preconditions, and the pair rules of `changeset_problem` for a plan of format 2. `apply_changeset` and `diff_snapshots` of 0.2.2 stay in `compile.py` for plans of format 1 until that module goes. Ops, their labels and their maps cannot be changed.
2. `order.py`: `SetEdgeProps` in the third phase.
3. `plan.py`: `created`, `changed` and `deleted` in the first release, `lists_complete` in the second, and the third phase title.
4. `db.py`: the pair rules asked in the first pass over a plan file, as `_refuse_unfit` asks `changeset_problem` in 0.2.2.
5. Tests: each row of the pairs in `test_changeset_rules.py`, each precondition and the phase of `SetEdgeProps` in `test_ir_and_ordering.py`, and the three lists of a plan.
6. `SPEC.md` §4 for the ops, the pairs and the preconditions, §3.6, where `apply_changeset` raises for a precondition that fails, and §5. `AGENTS.md` step 10: what a plan tells a program that follows the loads.

## The statements

### Today

- `statements_of` in `emit.py` gives one statement an op, and `_run_statements` in `db.py` sends them one at a time. No statement returns a count: one that matches no node changes nothing and passes (`SPEC.md` §11, "Drift").
- Every node is found as `(:_Staged {_key: $key})`, under the constraint `graphstage_staged_key`, which `cold_start` creates.
- `CreateEdge` matches both ends in one `MATCH` clause, and `DeleteEdge` has both ends and the relationship in one pattern.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. One statement an op | Nothing: the statements of 0.2.2 | | A statement that matches nothing passes, and a first load of 67,873 ops is 67,873 statements |
| B. One text per kind of op and label set, label or relationship type, run with `UNWIND $rows`, each of which returns a count | Every statement text of `emit.py` for a plan of format 2, and `db.py` sends them in batches and compares the row counts | M | The texts as printed have not run |

### Recommended

B in the second release, for a plan of format 2. The first release keeps one statement an op and adds three texts for relationship properties. Nodes are found by `(:_Staged {_key})` in both, as in 0.2.2.

The texts of the first release, and of a plan of format 1 where it has them:

```
// CreateEdge in a plan of format 2. $props is an empty map for a relationship without properties
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
MERGE (a)-[r:MANAGED_BY]->(b)
SET r = $props
RETURN count(*) AS rows

// SetEdgeProps. $changes holds a null for each property to remove
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
OPTIONAL MATCH (a)-[r:MANAGED_BY]->(b)
SET r += $changes
RETURN count(r) AS rows

// DeleteEdge, in plans of both formats and from emit_op
MATCH (a:_Staged {_key: $src})
MATCH (b:_Staged {_key: $dst})
OPTIONAL MATCH (a)-[r:MANAGED_BY]->(b)
DELETE r
```

| Point of the first release | Rule |
|---|---|
| Row counts | `CreateEdge` of format 2 and `SetEdgeProps` return a count, and the apply stops when one returns 0, with an `ApplyError` that is not retryable. No other statement of this form returns a count, as in 0.2.2 |
| Plans of format 1, and `emit_op` | A plan of format 1 keeps the texts of 0.2.2 apart from `DeleteEdge`, and `emit_op` gives the text of 0.2.2 for every other op without properties |
| `DeleteEdge` | For every repository it finds both ends first and the relationship with an optional match. Planned on Neo4j 5.26.35 with the index of `_Staged(_key)` sampled on an empty database and then 1 to 31,466 nodes written: the text of 0.2.2, which has both ends in one pattern, gets a `NodeIndexScan` from 100 nodes on until the server samples the index again, and after that a seek of one end that reaches the other through every relationship of the first. A text that finds both ends first seeks each end at every size, and `SetEdgeProps` has the same shape for that reason |
| No hint | `SetEdgeProps` and `DeleteEdge` as printed were planned with a hint for each end and without one, at 31,466 and 210,001 nodes, with 10,000 relationships into and out of one node, on a stale and a fresh sample of the index. Each gave `OptionalExpand(Into)` over two `NodeUniqueIndexSeek(Locking)` in 3 to 12 ms, so neither text carries a hint |
| What ran | The three texts ran beside those of 0.2.2 in 280 small cases: 2 differ, both as wanted, where the `CreateEdge` of format 2 also sets the properties of a relationship that is there. No apply has sent them |

The texts of the second release, with `Track` for a label set, `Seasonal` for a label and `MANAGED_BY` for a type:

```
// CreateNode, one text per label set
UNWIND $rows AS row
MERGE (n:_Staged {_key: row.key})
SET n = row.props, n._key = row.key
SET n:Track
RETURN count(*) AS rows

// SetProps. row.props holds a null for each property to remove
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
SET n += row.props
RETURN count(*) AS rows

// AddLabel, one text per label. RemoveLabel has REMOVE in the place of SET
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
SET n:Seasonal
RETURN count(*) AS rows

// CreateEdge, one text per type
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
MERGE (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r = row.props, r._staged = true
RETURN count(*) AS rows

// SetEdgeProps. row.changes holds a null for each property to remove
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r += row.changes
RETURN count(r) AS rows

// DeleteEdge
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
DELETE r
RETURN count(r) AS rows

// DeleteNode under foreign_relationships = "fail". Under "detach" it has DETACH DELETE
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
DELETE n
RETURN count(*) AS rows
```

| Point of the second release | Rule |
|---|---|
| Batches | `UNWIND $rows` of 1,000 rows, or of `transaction_rows` where that is lower, grouped by statement text over a whole phase ([Batches](loading.md#batches)). The data repository measured 73 statements and 5.3 s with the commit for 67,873 ops this way, against 23,139 statements and 63 to 72 s with a new batch wherever the statement text changes from one op to the next, both in one transaction on a 1 GB heap and with the texts of 0.2.2 behind `UNWIND $rows AS row`, which find a node by `(:_Staged {_key})` |
| Row counts | Every batch returns the rows it matched. For a create or a set the number has to equal the rows sent: fewer means a missing node or a missing end, and more means two marked relationships between one pair, which give 2 for one row. A delete may match fewer, because a load that runs again has done some of them before. A mismatch is an `ApplyError` that is not retryable, after the transaction is rolled back |
| Order of rows | By key inside every batch |
| `CreateNode` | Replaces the properties of the node it finds or makes, as in 0.2.2, so a load that runs again leaves the node as the commit has it |
| The hint at a `MATCH` | Every `MATCH` of a node carries `USING INDEX SEEK n:_Staged(_key)`, and a `MERGE` needs none. Right after a first load the planner still has the index's sample of the empty database and plans a scan for a value that comes from `UNWIND`. Measured on the texts of the earlier design, which had the same shape over another label and property: at 31,466 nodes, 1,000 rows of `SetProps` took 7,682 ms without the hint and 20 ms with it, and 1,000 rows of `DeleteEdge` 8,135 ms and 27 ms. It is to be measured on the texts above |
| A hinted statement whose index is gone | It runs with the notification `Neo.ClientNotification.Schema.HintedIndexNotFound` when the server's `dbms.cypher.hints_error` is false, and is refused with `Neo.ClientError.Schema.IndexNotFound` when it is true. `apply_plan` stops before its first transaction when the constraint on `_Staged(_key)` is missing, so a load meets either only when the constraint goes while it runs. The apply reads the notifications of its hinted statements in driver sessions that it opens with `notifications_min_severity="WARNING"` and the category `HINT` on, and `HintedIndexNotFound` ends the load with a `LedgerError` that is not retryable |
| The ends of a relationship | `SetEdgeProps` and `DeleteEdge` find both ends first and the relationship with `OPTIONAL MATCH`. A plain `MATCH` of the relationship after two hinted seeks walks every relationship of the second end when the type is rare among the nodes of the label: 10,009,000 reads for 1,000 rows into a node with 10,000 relationships among 210,001 nodes, against 11,000 with the optional match, measured on the texts of the earlier design. A row whose relationship is absent sets and deletes nothing and adds nothing to `rows`, which is `count(r)` |
| `MATCH (a), (b)` in one clause | Neo4j attaches the notification `03N90`, a cartesian product, to every such statement, so the relationship texts match each end in a clause of its own |
| Cypher versions, editions and formats | The statements carry no version prefix, which a server before 2025.06 refuses. Cypher 25 on a server, Enterprise's block format, a cluster, and every server version but 5.26.35 Community are not run |
| What is shown and what is only designed | The texts as printed have not run. The grouping by text over a phase ran with the texts of 0.2.2 behind `UNWIND`. The relationship texts with the mark, the optional match and the hints ran in the data repository's runs of the earlier design, over another label and property ([The boundary](#the-boundary)) |

### Steps

1. `emit.py`. First release: the three texts, with `DeleteEdge` in plans of both formats and from `emit_op`. Second release: one text per kind of op and label set, label or relationship type, run with `UNWIND $rows`, with the hint at every `MATCH` of a node, the mark and the optional match in the relationship texts, and `DeleteNode` in its two forms. `emit_op` stays for plans of format 1.
2. `db.py`. First release: the apply stops when a `CreateEdge` or a `SetEdgeProps` wrote no row. Second release: batches by statement text over a phase with the row counts compared, rows sorted by key, and the read of the notifications of the hinted statements ([Batches](loading.md#batches)).
3. Tests: the exact text of each statement in `test_emit.py`, as in 0.2.2, and the golden plans of format 1, which change in the text of `DeleteEdge` alone. In `test_apply_neo4j.py`: the three texts of the first release with a relationship that is absent and an end that is missing, and each text of the second as printed: its count, `SetEdgeProps` and `DeleteEdge` on a relationship that is absent and into a node with many relationships of the type, a statement right after a first load, and a hinted statement after its constraint was dropped during a load. Each text planned under Cypher 5 and under Cypher 25, on a server from 2025.06 on.
4. `SPEC.md` §6: the texts. §7: the row counts and the order of rows. §11: the rows "Scale" and "Drift", and the server version, edition and format that were run.

## Foreign relationships

### Today

- `DeleteNode` is a plain `DELETE`, so the database refuses a node that still has a relationship.
- `_refuse_unmanaged_relationships` in `db.py` looks before the first `DeleteNode`, and again after a commit that the database refused with a constraint error. It raises `ApplyError` with "the plan deletes a node that has relationships the plan does not manage", which names up to five nodes by key with their relationship types, as text.
- Every relationship that the plan does not delete counts, whoever wrote it. `AGENTS.md` tells the operator to delete it by hand, or to rebuild as in step 11.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Every relationship that the plan does not delete stops the apply | Nothing: 0.2.2 | | A caller reads the message as text, and a repository whose later stage cleans up after itself still stops at every delete |
| B. `DETACH DELETE` | Every relationship goes with the node | | A relationship that someone still needs goes without a word |
| C. Declared: stop, or detach and report | `foreign_relationships = "fail"` stops the load with the relationships listed as data, and `"detach"` deletes them with the node and lists them in the result | S | |

### Recommended

C, with `"fail"` as the default, which is what 0.2.2 does. The repository knows whether the programs after its staging can lose a relationship and write it again, so the choice is a declaration, and one load can be run the other way.

```python
class Graph(GraphRules):
    foreign_relationships = "detach"
```

| Point | Rule |
|---|---|
| `foreign_relationships` on `GraphRules` | `"fail"` by default, or `"detach"`. Another value is a `MANIFEST_LOAD_ERROR`. The plan carries the value of its to side, so `gse apply plan.json` needs no manifest. It comes with the second release, and the first keeps the look and the `ApplyError` of 0.2.2 |
| One load the other way | `foreign="fail"` or `foreign="detach"` on `apply_plan` and `load()`, and `--foreign` on `gse apply` and `gse load`, in place of the declared value |
| The look | Before the first transaction, and again inside each transaction immediately before its `DeleteNode` batch, the apply reads the relationships without graphstage's mark on the nodes that the plan deletes: `MATCH (n:_Staged {_key: row.key})-[r]-(m) WHERE r._staged IS NULL OR r._staged <> true`, which returns `key`, `type`, `outgoing` (whether the relationship starts at the staged node), `other` (the `_key` of the other node when it is staged, else its element id) and `other_labels` |
| `"fail"` | A relationship that the look returns stops the load with `ForeignRelationships`, an `ApplyError` that is not retryable. Its `relationships` holds up to 100 of them as records under the names of the look's columns, and `more` says whether the look reached that limit. Nothing was written when the first look stops the load |
| `"detach"` | The relationships go with the node, and `Applied.detached` holds one record for each, under the same names, from the look inside the transaction. A program that kept a relationship on a deleted node reads there which of its nodes lost one |
| A relationship that arrives after the look | Under `"fail"` the database refuses the commit with `ConstraintValidationFailed`, the transaction is tried again ([Failures](loading.md#failures)), and the look of the next try names the relationship. Under `"detach"` it goes with the node, and the count of deleted relationships that the statement reports is then above the number of records |
| A relationship with graphstage's mark on a node to delete | The plan's `DeleteEdge` batches have removed those of the commit by then. One that is left is drift: it stops the load under both values, with a message that names `gse check` and a plan from the graph |
| A changed key | A commit that changes the key of a source deletes one node and creates another ([Upgrading from 0.2.2](complete-use.md#upgrading-from-022) has the warning). Another program's relationships are on the node that goes, and the rule for a delete holds for them |
| `gse clear` | Removes every staged node with every relationship on it, whoever wrote it, under both values, and its result counts the relationships of other programs that went ([Clear and rebuild](loading.md#clear-and-rebuild)) |
| A row whose `type` is null | A relationship that another transaction deleted during the look. The apply leaves it out, as in 0.2.2 |
| What is shown and what is only designed | The setting, `ForeignRelationships` and `Applied.detached` are designed. A look of the same shape ran in the data repository's runs of the earlier design, where a relationship that arrived after the look stopped a try and the next try named it |

### Steps

1. `manifest.py`, `loader.py`: `foreign_relationships` on `GraphRules` and its two values. `plan.py`: the value of the to side on `Plan` and in a plan file of format 2.
2. `emit.py`: `DeleteNode` in its two forms. `db.py`: the look with its columns, before the first transaction, before each `DeleteNode` batch and in the next try after a refused commit, `detached` on `Applied`, and `foreign` on `apply_plan` and `load()`. `_refuse_unmanaged_relationships` and its `ApplyError` stay for a plan of format 1.
3. `errors.py`: `ForeignRelationships`, an `ApplyError`, with `relationships` and `more`. `__init__.py`: `ForeignRelationships`.
4. Tests in `test_apply_neo4j.py`: under `"fail"`, another program's relationship stops the load and is listed with its direction and its other end, one written after the first look is named by the look of the next try, and more than 100 set `more`. Under `"detach"`, the relationships go with the node and `detached` lists them, to a staged node and to a node of the other program. `--foreign` against the declared value. A marked relationship left on a node to delete stops the load under both.
5. `SPEC.md` §7: the row "A node to delete has a relationship the plan does not manage". `AGENTS.md`: the row for `the plan deletes a node that has relationships the plan does not manage` in the table of errors, and the row on a relationship to a node without `_Staged` under "What passes without an error".
