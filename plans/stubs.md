# Stubs, take-over and release

| Feature | Recommended | Size | Release |
|---|---|---|---|
| [Stubs](#stubs) | `on_missing="stub"`, `stub_label` and one optional `GraphRules.stub(key)` | M to L | Waits for a user |
| [Take-over and release](#take-over-and-release) | `CreateNode` over a node without `_Staged`, `ReleaseNode`, `CreateStub`, `DeleteStub`, in six phases | L | Waits for a user |
| [The other writer's side](#the-other-writers-side) | Eight rules | M | Waits for a user |
| [The statements](#the-statements) | One text per kind of op, each of which writes before it reads | L | Waits for a user |
| [Moving a loaded graph](#moving-a-loaded-graph) | `prepare`, `mark_graph`, `plan_from_graph`, apply, check | S to M | Waits for a user |

The main form of a database that graphstage shares with other writers is [A database shared with other writers](shared-database.md): a load deletes another writer's node under a key that gets a source, and a reference to a key without a source is pending. The larger form keeps such a node: graphstage writes a stub for a key without a source, takes another writer's node over in place, and turns a node whose source goes into a stub while references to it remain. It is the better choice for a graph whose other writer cannot write its values again after a load. It needs a declared lookup ([The lookup](shared-database.md#the-lookup)), is one piece of work of size L, and waits for a user ([Features and releases](complete-use.md#features-and-releases)).

| Case | Main form | Larger form |
|---|---|---|
| A reference to a key that no source has | Pending under `on_missing="defer"`. graphstage writes nothing | `on_missing="stub"`: a stub node stands for the key, and the relationship is written |
| A source arrives for a key at which another writer has a node | The load deletes that node, with the marked relationships on it, and creates its own | The load takes the node over in place. The other writer's declared properties and its relationships stay |
| The source of a node goes while references with `on_missing="stub"` remain, under `on_delete="cascade"` | Each remaining reference by its own rule: an error, or pending | The node is released: it becomes a stub in place |
| What the other writer does after a load | Writes again what the load removed | Nothing for a node that a load takes over or releases. For a node that a load deletes, it writes its relationships again at a key that it still knows, as in the main form |
| The other writer's side | Six rules ([Ownership](shared-database.md#ownership)) | Eight rules |
| Model | No stub. Eight ops in five phases | A stub bit on a node. Eleven ops in six phases: `CreateStub`, `DeleteStub` and `ReleaseNode` more, and `over_stub` on `CreateNode` |
| A loaded graph that gets a lookup | `gse clear`, a load from nothing, and a run of each other writer | `mark_graph` marks it in place |

The examples are the graph of refuges, tracks and agencies under `Lookup("Entity", "id")`: `agency-tamberly-lands` manages the refuge and has no file, and a bulk loader made `(:Entity:Imported {id: "refuge-quillbrook"})` before the record existed. The data repository ran the larger form on Neo4j 5.26.35 Community with a 512 MB heap and driver 6.4.1, and "the other writer" of the runs is the data repository's derive pass or a stand-in for it. On its real records both forms gave the same graph at the end. The compile ran on a prototype engine that has a stub flag on `CreateNode` and `DeleteNode` and one op that turns a node into a stub and back. The named ops, the six phases, the lists of a plan and the warnings are in no engine: an adapter made them for the printed plans.

## Stubs

### Today

- `EdgeRule` takes `on_missing="fail"` or `"defer"`, and its constructor raises `ValueError` for any other value. Under `"fail"` a reference whose target has no file, or lacks a label of the rule's `target` module, is `DANGLING_REF`. Under `"defer"` it is a `PendingEdge`, which every plan without an error lists and no statement writes.
- A node is one data file that a manifest matches (`SPEC.md` §1), so no node stands for a key without a file.
- A deleted file that other files still refer to is `BLOCKED_DELETE` under `on_delete = "block"`. Under `"cascade"` each remaining reference is judged by its own `on_missing` (`SPEC.md` §3.5).

### Recommended

Build `on_missing="stub"` with a declared `stub_label` and one optional `GraphRules.stub(key)` when a user's other writer cannot write its values again after a load. Every other graph keeps the pending reference of the main form ([Pending references](projection.md#pending-references)). With a stub the relationship is in query results at once. It costs a stub label, three more ops, a sixth phase, and eight rules for another writer in place of six, since a stub can be a node that the other writer made first. A prototype engine compiled stubs: its random commits ran on ten manifests whose references say `"fail"`, `"defer"` and `"stub"` ([One engine](engine.md#one-engine)), and on the data repository's acceptance sample of 21 nodes and 18 relationships it gave the expected graph with five of the nodes as stubs. On Neo4j 5.26.35, beside another writer whose nodes carry the labels of `stub()`, none of 553 random histories with 3,873 loads ended in another graph than a load from nothing ([The statements](#the-statements)).

```python
PREFIX_LABEL = {"agency": "Agency", "refuge": "Refuge", "track": "Track"}


class Graph(GraphRules):
    lookup = Lookup("Entity", "id")
    stub_label = "Stub"
    others = OtherWriters(
        properties=("grid_cell", "region_ids"),
        labels=("Imported",),
        relationships={"derived": True},
        relationship_properties=("rule", "rule_version"),
    )

    def stub(self, key):
        label = PREFIX_LABEL.get(key.partition("-")[0])

        return Stub(labels=(label,)) if label else None


# in `edges` of the manifest `Refuges`
EdgeRule(
    field="managers",
    key="agency",
    type="MANAGED_BY",
    target=Agencies,
    props_from=("role", "since"),
    on_missing="stub",
)
```

| Part | Rule |
|---|---|
| `on_missing="stub"` | On a reference: `EdgeRule` and `node.refer` both take it. The main form refuses it, on an `EdgeRule` when the manifests load and in `node.refer` as a `RULE_ERROR` whose message names `"defer"`. A stub node stands for the key while at least one such reference names it and no source has it, and the relationship is written to the stub. In a graph without `stub_label`, an `EdgeRule` with it is `MANIFEST_LOAD_ERROR`, and `node.refer` with it raises in the rule and is `RULE_ERROR` at the rule's line, with a message that names `stub_label` |
| `stub_label` | On every stub, set and removed by graphstage alone: it is on every node that a relationship of graphstage points at and that no source has the key of, whether graphstage created the node or found it. A check compares the nodes that carry it with the commit's stubs. Without a `lookup` it is `MANIFEST_LOAD_ERROR`. In `labels` it is refused when the manifests load, with the same code, and from `node.label` or from `stub()` it is `RESERVED_NAME` |
| `stub(self, key)` | Optional. It gives the stub's labels from the key alone, as `Stub(labels=...)`, where `labels` is a tuple or a list of text that is checked when the stub is made. graphstage puts them, the lookup label and `stub_label` on the node, whether it makes the node or finds one that another writer made, and a stub has no property but the lookup property. `None` makes the reference a `DANGLING_REF`. Without the method every stub has the lookup label and `stub_label` alone, as with `Stub(labels=())`. A `stub` that raises is a `RULE_ERROR` at each reference that needs the stub, and a `stub` on a manifest is refused, with `GraphRules.stub` named. Keep it narrow and test the shape of the key: a misspelled key that `stub()` accepts becomes a node and shows only under `new_stubs` |
| `others.properties`, `others.labels` | What another writer may put on a node that graphstage owns. Never written or removed by graphstage, kept when a node is taken over or released, left out by a check. A manifest that sets one gets `RESERVED_NAME`. The take-over of a node removes every other label that is not the node's own |
| `others.relationships`, `others.relationship_properties` | The mark of the other writer's relationships, and the property names that it puts on them. Marked relationships go with a node that graphstage deletes, and any other foreign relationship stops the delete. A manifest that uses a name of `others.relationship_properties` on a relationship gets `RESERVED_NAME` |
| Names a manifest cannot use | `_key`, a name in `others.properties`, a label of `others.labels`, and on a relationship `_staged` and the names of `others.relationships` and `others.relationship_properties`: each is `RESERVED_NAME` at its place. graphstage sets the lookup property, and a manifest that gives it another value than the key gets `BAD_VALUE`, as in the main form ([The lookup](shared-database.md#the-lookup)). The lookup label may be listed and changes nothing: the model holds it on every node and stub, so no op adds or removes it. On the prototype a label of that name that stopped coming from the data gave a `RemoveLabel` after which no statement finds the node |
| Gate | Checked against the stub's labels. A reference with `on_missing="stub"` whose gate fails, at the node that has the key or at the stub's labels, is `DANGLING_REF` and makes no stub, so every stub of a commit without errors is an end of a relationship. A stub for which `stub()` names no label fails every gate, so a reference to such a key is written without a gate, as the data repository does for ids that do not say what they stand for. Left out: a gate that passes such a stub until a source arrives and is checked then, as a deferred reference is in 0.2.2 |
| A source arrives, or is deleted | A stub whose key gets a source becomes that source's node in place, and its relationships stay. The delete of a source while references remain is refused under `on_delete="block"` (`BLOCKED_DELETE`), as in 0.2.2. Under `"cascade"` each remaining reference is judged by its own rule: an error under `"fail"`, pending under `"defer"`, and under `"stub"` the node becomes a stub in place |
| A commit that changes what `stub()` gives | Label ops with `stub=True` move the labels of every stub. The other writers have to change with it, as with a changed lookup: a node of theirs that carries the old labels keeps a label more than `stub(key)` gives when a stub is found on it. The check passes such a stub, and a load from nothing lacks the label: 1 of 60 of the data repository's histories ended so, before its stand-in for the other writer took the old label off |
| A property on a stub | Left out. A stub is found by `stub_label` and its key, and a property from the key alone says the key again. In random histories beside the other writer a stub with a property of its own ended 9 of 48 histories in a graph that differs from a load from nothing |
| In a plan | `stub_label` is a top-level name of the plan file after `others`: the stub label of the to side, and `null` where it declares none. `new_stubs` on `Plan` holds each key that is a stub at the to side and was no node at the from side, with the relationships that lead to it and the nearest key that has a source. The warning `RELEASED` says that a node with a source becomes a stub: it names the sources that still refer to the node, and the node's key is in `Plan.deleted` |
| What is shown and what is only designed | In the printed plans the lookup label, the lookup property and the stub label on a stub, `new_stubs` and `RELEASED` came from an adapter, and the checks of the declaration are designed and not built |

A target misspelled as `agency-fernhollo`, under a `stub()` that accepts every key that starts with `agency-`:

```
Plan: 6ba2fed -> bcf3085
Phase 1 — create stubs and nodes:
  + (agency-fernhollo :Agency:Entity:Stub)  [stub]
Phase 3 — create edges / set edge props:
  + (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollo) props: role, since
Phase 4 — delete edges:
  - (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow)
Summary: 3 op(s), 0 pending, 1 new stub(s), 0 released, 0 new name(s), 0 warning(s), 0 error(s)
New stubs:
  (agency-fernhollo) in (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollo). Nearest key with a source: agency-fernhollow
```

### Steps

1. `manifest.py`: `"stub"` as a value of `on_missing` on `EdgeRule` and in `node.refer`, `stub_label` and `stub` on `GraphRules`, the class `Stub`, and `labels` and `relationship_properties` on `OtherWriters`.
2. `loader.py`: `MANIFEST_LOAD_ERROR` for `stub_label` without a lookup, for `stub_label` in `labels` and for an `EdgeRule` with `on_missing="stub"` without `stub_label`, and the refusal of a `stub` on a manifest.
3. The engine module: a stub for each key that a reference with `on_missing="stub"` names and no source has, with its labels from `stub(key)`, the gate against those labels, `DANGLING_REF` for `None` and for a failed gate, `RULE_ERROR` for a `stub` that raises, the warning `RELEASED` with the sources that still refer to the node, `RESERVED_NAME` for a label of `others.labels`, for `stub_label` from `node.label` or `stub()` and for a name of `others.relationship_properties` on a relationship, and a deleted source under `"cascade"` judged by each remaining reference.
4. `plan.py`: `new_stubs` with the nearest key that has a source, the counts of new stubs and of releases in the summary line, and `stub_label` as a top-level name of the plan file after `others`, which the apply compares with the ledger's.
5. `__init__.py`: `Stub`.
6. Tests: the refusals of the declaration in `test_manifest_loading.py`, a deleted source under each `on_missing` in `test_delete_policy.py`, a reference from `node.refer` with `on_missing="stub"`, and a stub that appears, changes its labels with `stub()`, gets its source and goes with its last reference, each as a plan between two commits and as a compile from nothing.
7. `SPEC.md` §1.1, §2.3, §2.4, §3.5 and §4: the third value of `on_missing`, the stub, the refusals of the loader, a delete under `"cascade"`, and in §4 the row of `DANGLING_REF` and a row for the warning `RELEASED`, which `test_the_guide_lists_the_error_codes_of_the_reference` in `tests/test_agents_guide.py` then holds among its warnings. `AGENTS.md` step 5: `on_missing="stub"` in the row for a reference whose target is not in the source data, with the advice to keep `stub()` narrow. Step 6: the rows `EdgeRule.on_missing` and `on_delete`. The table "Errors": the row of `DANGLING_REF`.

## Take-over and release

### Today

- `Snapshot` in `model.py` holds nodes with labels and properties and a set of edges, and every node is a data file that a manifest matches. `ops.py` has seven ops, which `order.py` puts into five phases: node creates, property and label changes, edge creates, edge deletes, node deletes.
- `CreateNode` is `MERGE (n:_Staged {_key: $key})`. A node that another program made for the same key has no `_Staged`, so the `MERGE` makes a second node, and `SPEC.md` §7 leaves a node without `_Staged` alone.
- For a key that stands in both snapshots `diff_snapshots` in `compile.py` gives `SetProps`, `AddLabel` and `RemoveLabel`, which name what changed and leave every other value on the node.
- `changeset_problem` refuses a `DeleteEdge` on the key of a `CreateNode` and a `CreateEdge` on the key of a `DeleteNode`, and passes `SetProps`, `AddLabel` and `RemoveLabel` beside a `CreateNode` or a `DeleteNode` of their key.
- The summary is the last line of a printed plan (`render_plan` in `plan.py`).

### Recommended

The ops and phases of the larger form serve the graph that making way does not ([Making way](shared-database.md#making-way)): the other writer's values stay at a key that gets a source, and at one that loses its source while a reference remains. The larger form costs three more ops and a sixth phase, five statements of its own, eight rules for the other writer in place of six, a hook that gives a stub its labels, and `mark_graph` for a loaded graph. The data repository ran both forms on its real records over a first load and seven commits, with the same graph at the end ([The statements](#the-statements)). A prototype took 18,000 random steps over folder and file sources, and a script turned the ops of each move into the ops of the larger form and put them into its six phases: 5,913 plans with 27,649 ops ran against a model of the statements and none was refused, and with `ReleaseNode` naming the labels to remove the model equalled a first load after each of 4,756 plans. The steps had one set of rules, `"cascade"` throughout and no tree queries.

| Part | Rule |
|---|---|
| `Snapshot` | A node has `stub: bool`. `edges` stays the set of `(src, TYPE, dst)`, which the check script of `AGENTS.md` subtracts, and `edge_props` maps a triple to its properties. In a valid snapshot both ends of every edge are nodes or stubs, and every stub is an end of at least one edge. Equality counts the stub bit and the properties of each edge, by type as for nodes. The labels of every node and stub hold the lookup label, and those of a stub hold `stub_label`, so the ops carry both and no label op ever names them. `_Staged` is in no label set, as in 0.2.2 |
| `CreateNode(key, labels, props, over_stub=False)` | A node with a source. Applied to a snapshot, it needs the key to be absent. With `over_stub=True` it needs the key to be a stub, whose labels and properties it replaces whole and whose relationships stay. The comparison of two snapshots gives that form for a stub that becomes a node, where `diff_snapshots` of 0.2.2 would give `SetProps` and `RemoveLabel` and leave another writer's values in place. In the database it takes over a node that has no `_Staged`: a stub, or the other writer's node. No statement makes way |
| `ReleaseNode(key, labels, remove)` | Node to stub in place. The key has to be a node. `labels` are the stub's, and `remove` holds the labels that the node had and the stub lacks: without it a label from the data stayed on 262 of 974 released nodes in a model of the statements. The node's properties go, apart from the lookup property and those that `others` declares |
| `CreateStub(key, labels)` | The key has to be absent from the snapshot. In the database it makes the node if no node has the key, and the node gets `stub_label` and the stub's labels, whether it was made or found |
| `DeleteStub(key, labels)` | The key has to be a stub with the labels of the op, and no edge names it once the edge ops have run. In the database it removes `stub_label`, and deletes the node if it has no relationship and holds nothing but what a stub has: the lookup property, the stub's labels, and the names that `others` declares. A node that stays is the other writer's from then on |
| `SetProps`, `AddLabel`, `RemoveLabel` | As in 0.2.2. `AddLabel` and `RemoveLabel` with `stub=True` change the labels of a stub whose key `stub()` answers otherwise after a change of the rules: the key has to be a stub, and the label absent for an add and present for a remove. A stub has no property of its own, so no `SetProps` names one |
| Pairs in one plan | One whole op per key (`CreateNode`, `DeleteNode`, `CreateStub`, `DeleteStub`, `ReleaseNode`) and one op per relationship. `SetProps`, `AddLabel` or `RemoveLabel` beside a whole op on the same key is refused. `DeleteEdge` on the key of a `CreateNode` passes with `over_stub=True` alone, since a stub had relationships and a new node had none: 167 of the 5,913 plans hold that pair, and the rule of 0.2.2 refuses it. `CreateEdge` on the key of a `ReleaseNode` passes. Refused as well: 1. `CreateEdge` or `SetEdgeProps` on the key of a `DeleteNode` or a `DeleteStub`. 2. `DeleteEdge` or `SetEdgeProps` on the key of a `CreateStub`. 3. `SetEdgeProps` on the key of a `CreateNode` without `over_stub`. 4. A label in both `labels` and `remove` of one `ReleaseNode`. 5. A name in both `set` and `unset` of one `SetEdgeProps`. 6. `AddLabel` or `RemoveLabel` of the lookup label or of `stub_label`. 7. A `SetProps` that names the lookup property. 8. A key in two `CreateNode` ops, as in the main form |
| Order | Stubs and nodes, then properties and labels, then relationship creates and property changes, then relationship deletes, then releases and node deletes, then stub deletes: `Phase 1 — create stubs and nodes`, `Phase 2 — set props / flip labels`, `Phase 3 — create edges / set edge props`, `Phase 4 — delete edges`, `Phase 5 — release / delete nodes`, `Phase 6 — delete stubs`. Format 1 keeps the five phases of 0.2.2 |
| `Plan.created` and `Plan.deleted` | The keys of the plan's `CreateNode` ops and of its `DeleteNode` ops, as in the main form ([Making way](shared-database.md#making-way)). Under a key in `created` no node went: a node that was there, a stub or the other writer's, was taken over. `deleted` also holds the key of each `ReleaseNode`, whose node stays as a stub, with the warning `RELEASED` |
| Under the summary | `New stubs:` and `New names:`, with a line for each, such as `label Agency: 2 node(s)`. The summary is therefore not the last line of a plan that lists either |
| What is shown and what is only designed | The prototype engine has neither the named ops nor the phases. For a stub that gets its source it writes a difference against the stub, which would leave another writer's values on the node, where the design has one `CreateNode` with every property |

Three edits of the example, each planned from the same commit: a file arrives for `agency-tamberly-lands`, which is a stub; `agencies/fernhollow-trust.yaml` is deleted under `on_delete = "cascade"` while the refuge still names the agency; and the refuge drops `agency-tamberly-lands`, which nothing else refers to.

```
Plan: 6ba2fed -> 42da51e
Phase 1 — create stubs and nodes:
  + (agency-tamberly-lands :Agency:Entity) props: id, name  [takes over a stub]
Summary: 1 op(s), 0 pending, 0 new stub(s), 0 released, 0 new name(s), 0 warning(s), 0 error(s)

Plan: 6ba2fed -> 12537c7
Phase 5 — release / delete nodes:
  ~ (agency-fernhollow :Agency:Entity:Stub)  [becomes a stub]
Warnings:
  ! RELEASED agency-fernhollow: agencies/fernhollow-trust.yaml is deleted, and the node stays as a stub. Still referred to by refuges/quillbrook-preserve
Summary: 1 op(s), 0 pending, 0 new stub(s), 1 released, 0 new name(s), 1 warning(s), 0 error(s)

Plan: 6ba2fed -> 612f8d1
Phase 4 — delete edges:
  - (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands)
Phase 6 — delete stubs:
  - (agency-tamberly-lands)  [stub]
Summary: 2 op(s), 0 pending, 0 new stub(s), 0 released, 0 new name(s), 0 warning(s), 0 error(s)
```

### Steps

1. `model.py`: `stub` on `NodeRecord`, counted by the equality of `Snapshot`, and the rule that every stub is an end of an edge.
2. The engine module: a move gives the ops of the larger form, where the prototype has a stub flag on `CreateNode` and `DeleteNode` and one op that turns a node into a stub and back.
3. `ops.py`: `CreateStub`, `DeleteStub`, `ReleaseNode`, `over_stub` on `CreateNode`, `stub` on `AddLabel` and `RemoveLabel`, and the pair rules in `changeset_problem`. The function of the main form that applies ops to a snapshot gets the preconditions of these ops, and the one that compares two snapshots gives `CreateNode` with `over_stub=True` and every property for a stub that becomes a node, and `ReleaseNode` with `remove` for a node that becomes a stub. `apply_changeset` and `diff_snapshots` of 0.2.2 stay in `compile.py` as they are, for plans of format 1.
4. `order.py`: the six phases, with the five of 0.2.2 kept for a plan of format 1.
5. `plan.py`: the six phase titles, the printed forms of a stub, of a node over a stub and of a release, the keys of releases in `Plan.deleted`, and `New stubs:` and `New names:` under the summary. `__init__.py`: `CreateStub`, `DeleteStub` and `ReleaseNode`.
6. Tests: each new op and each pair in `test_op_rules.py` and `test_changeset_rules.py`, the six phases in `test_ir_and_ordering.py`, the printed forms in `test_rendering.py`, and random commits under both delete policies whose ops, applied to the snapshot of the from side, give the snapshot of the to side.
7. `SPEC.md` §1, §3.6, §4, §5 and §10: the stub bit, the preconditions and what the comparison of two snapshots gives for a stub, the three new ops with `over_stub` and `stub`, the six phases, and the printed plan with the lists under its summary. `AGENTS.md` steps 8 and 10: a command that finds the summary line, such as `grep '^Summary:' plan.txt`, because `tail -n 4 plan.txt` misses the summary of a plan that has lists under it. Step 10: rows for a stub, for the take-over of a node and for a release in the table of changes.

### Decide

- What a load does with another program's node under a key that gets a source, and with a reference to a key that no source has. Recommended: the load makes way and the reference is pending ([Making way](shared-database.md#making-way)), and the larger form is built when a user's other writer cannot write its values again after a load. `TODO.md` has the options.

## The other writer's side

### Today

- `SPEC.md` §7 has four rows for data of other origin. A property or a label that graphstage did not write stays on a managed node until a commit gives the node one of that name or deletes the node. A relationship that graphstage did not write stops the delete of its node. A relationship with the type and direction of a planned edge is taken for that edge. A node without `_Staged` is left alone.
- `AGENTS.md` step 2 advises a database that holds nothing else.
- 0.2.2 has no rule for a program that writes to the same nodes while a load runs.

### Recommended

The eight rules go into `SPEC.md` with the races that test them. A stub can be a node that the other writer made first, and a load writes to nodes that the other writer wrote on. In random histories on Neo4j 5.26.35 another writer whose nodes carry the labels of `stub()` ended none of 553 histories in another graph than a load from nothing, and one whose nodes lack them ended 45 of 884 with a stub's label left on a node of its own.

After a load the other writer does nothing for a node that the load took over or released. For a node that the load deleted it writes its relationships again at a key that it still knows, as in the main form ([Ownership](shared-database.md#ownership)). Where the main form lets it write a relationship of its own for a pending reference, graphstage writes the relationship under `on_missing="stub"`, to a stub, which can be the other writer's node. What another writer has to do, and what graphstage relies on:

1. It finds nodes by the lookup.
2. It writes before it reads: its first clause after it finds a node is a write that takes the node's lock.
3. On a node with `_Staged` it writes only its declared properties, apart from the writes of rule 2 that take the node's lock and change no value: the lookup property set to its own value, and a label that the node has.
4. It marks its relationships.
5. It makes nodes without `_Staged`. It never sets or removes `stub_label`, and never deletes a node that carries it: a stub has no relationship between the transaction that creates it and the one that creates its first relationship.
6. A statement of its own can meet `EntityNotFound` on a node that a load deleted a moment before, which the driver does not class as retryable, and has to be tried again. Forced in the data repository's pass, 8 of 8 runs failed without the retry and none of 8 with it. graphstage retries the same error on its side, where the other writer deletes a bare node between the match and the write of a `MERGE`.
7. It removes the nodes of its own that it no longer needs. A node that graphstage released, whose last reference then went, and on which the other writer had written, is left without `_Staged` and without `stub_label`. "The graph equals the commit" is said of graphstage's part: the nodes with `_Staged`, the marked relationships and the nodes with `stub_label`. A range of commits applied one by one can leave such a node where one plan over the range deletes it, and `Applied.stubs_kept` lists the keys.
8. It gives a node of its own the labels that `stub()` gives for the node's key. A stub then looks the same whichever writer made the node first, and no label is left over when a stub ends. A bare node of its own that holds the stub's labels and nothing but declared values goes with the last reference to it, since nothing tells it from a stub. A writer that lets a node go while it is a stub takes off the labels it gave beyond those of `stub()`, also after `stub()` changed its answer, and a commit that changes what `stub()` gives needs the other writer to change with it.

| A statement of the other writer, for rule 2 | Beside a load, on Neo4j 5.26.35 |
|---|---|
| `SET n.id = n.id`, `SET n += map` whatever the map holds, a `SET` of a label that is there | Takes the node's lock |
| A `MATCH`, a `MERGE` that finds its node, a single `SET n.x = null` or `REMOVE n.x` for a property that the node lacks | Takes no lock on the node |
| A delete of a node that it found by a test, such as a node without relationships | Locks the node and tests it again before the `DELETE` |
| A statement that finds or makes a node with `MERGE` and then writes properties | Holds a label write too, such as a `SET` of the lookup label: a property write to a node that was deleted during the wait for its lock is lost without an error and its row is still returned, where a label write raises `EntityNotFound` |
| A statement that relies on a node it found and writes nothing to it, such as a `MERGE` whose writes all stand under `ON CREATE SET` | Does not wait for a load that deletes the node: it returns its row at once, its commit passes, and the node is gone. Such a statement holds a label write too, which waits for the load and raises `EntityNotFound`, or it writes the relationship that needs the node in the same statement, or the statement that writes the relationship counts its rows and tries again when one is missing. A relationship write in a later statement of the same transaction raises only while the load is still open: once the load has committed, the later statement's `MATCH` finds no node, returns no row and raises nothing, so the relationship is missing and nothing says so |
| A label write | Holds the node's lock to the commit, which slows a pass whose rows share one far node. Counting the rows takes no lock |
| A property write on a relationship that a `DeleteNode` deletes at that moment | Returns its row at once, with the property counted. The other writer's commit then fails with `DeadlockDetected`, in 4 of 4 runs, because the load's commit waits for the relationship's lock and the writer's commit for the load. The driver tries that error again, the second try finds no relationship, and the writer's count is right. The load waits for the writer's transaction and is stored each time. A write that changes no value commits without the error |

```
// the other writer's delete of its bare nodes, in the form that keeps rules 2 and 5
MATCH (n:Entity) WHERE NOT n:_Staged AND NOT n:Stub AND NOT (n)--()
WITH n LIMIT $batch
SET n.id = n.id                                        // takes the lock
WITH n
WHERE NOT n:_Staged AND NOT n:Stub AND NOT (n)--()
DELETE n
```

| Rule | The data repository's pass, run on Neo4j 5.26.35 |
|---|---|
| 1, 3, 4 and 6 | It meets 1, 3 and 4 today, and 6 needs a change in its retry |
| 2, its writes and deletes | Against a load that takes over a bare node and holds it, its two writes leave the record whole, because they are `SET n += map`. Its three deletes of bare nodes do not: two remove the record's node and report success, and the third fails with `ConstraintValidationFailed` when the record has a relationship. In the form with the lock and the second test all three leave the record whole. The same fault is in the graph that its own loader writes today |
| 2, the far end of a relationship | A gap of its own to close: one statement writes only on a create. When a load deletes that node and commits before the statement that writes the relationship, the relationship is not written and nothing is raised, as a run of its two texts showed. Its pass will count the rows of the second statement and try again when one is missing, because a label write would lock a far node that most rows of a pass share. The pass that follows a load writes the relationship again |
| 8 | Its pass gives its nodes the labels of `stub()`, and its `MERGE` holds a label write wherever it has labels to give. It loses nothing when a bare node of its own goes with the last reference to it. It leaves the label of its bulk loader on a node that it lets go while the node is a stub, which is its own to close as well |

### Steps

1. `db.py`: `stubs_kept` on `Applied`. The retry of a transaction that meets `EntityNotFound` is that of the main form ([Failures](loading.md#failures)).
2. Tests against a server: each kind of statement of rule 2 beside a load that deletes or takes over its node, the delete of a bare node beside the take-over of that node, and random histories with a stand-in writer whose nodes carry the labels of `stub()` and one whose nodes lack them.
3. `SPEC.md` §7: the eight rules in place of the six of the main form, with what each kind of statement locks and the races that test the rules.
4. `AGENTS.md` step 2: the rules as a list for the author of another writer, with the form of its delete and the advice to give its nodes the labels of `stub()`.

## The statements

### Today

- `emit.py` gives one statement an op, and `apply_plan` in `db.py` sends them one at a time in one transaction. No statement returns a count, so a statement that matches no node changes nothing and reports nothing (`SPEC.md` §11).
- Every statement finds its node as `(:_Staged {_key: $key})`. `CreateNode` is a `MERGE` with `SET n = $props`, `SetProps` is `SET n += $set`, which removes a property first when it sets a float zero, and `DeleteNode` is a plain `DELETE`.
- `CreateEdge` matches both ends in one clause and merges the bare pattern, and `DeleteEdge` has one pattern for the relationship and its ends. No relationship carries a mark.
- A label or a relationship type is written into the text, between backticks when it is no plain name, and one that holds a backtick or a backslash is refused.
- `_locked_ledger` writes `m._lock` before it reads `applied_ref`. Just before its node deletes, and again after a commit that the database refuses with a constraint error, `apply_plan` reads the relationships on the nodes that the plan deletes and names those that the plan does not manage.

### Recommended

Each kind of op has one text per label set, label or relationship type, run with `UNWIND $rows`, and every text finds its nodes by the lookup, writes before it reads and returns a row count. As printed, the texts ran on Neo4j 5.26.35 Community with driver 6.4.1 in 553 random histories with 3,873 loads beside another writer whose nodes carry the labels of `stub()` and on the data repository's 31,466 real records over a first load and seven commits, and those of `CreateStub`, `SetProps`, the label ops, `ReleaseNode` and `DeleteStub` one by one in 389 of 389 checks. They parse under Cypher 5 and Cypher 25, by Neo4j's own parser.

`SetProps`, the label ops and `DeleteNode` are the texts of the main form ([The statements](shared-database.md#the-statements)) without its hint `USING INDEX SEEK`. None of the texts carries the hint, without which a `MATCH` on the lookup can be planned as a scan right after a first load. The others are the larger form's own: `CreateNode` takes over a node without `_Staged` where the main form makes way, a relationship text tests no `_Staged` at its ends, since an end can be a stub, the look takes no flags per row, and the ledger's lock returns six fields, fewer than the apply of the main form compares. `SetEdgeProps` and `DeleteEdge` are printed with one pattern for the relationship and its ends, and when the larger form is built they find both ends first and take the optional match of the main form's texts. In the texts `grid_cell` and `region_ids` are the declared properties of the example, `derived` is the other writers' mark, and `Track` and `Seasonal` are labels of a node.

```
// CreateNode, one text per label set. row.props holds the lookup property. row.labels is the number of labels the finished node has
UNWIND $rows AS row
MERGE (n:Entity {id: row.key})
SET n._key = row.key                                   // takes the lock
WITH n, row, n:_Staged AS ours, properties(n) AS before
SET n = row.props
SET n += {grid_cell: before.grid_cell, region_ids: before.region_ids}
SET n._key = row.key, n:_Staged:Track                  // the label write raises EntityNotFound for a node that was deleted during the wait
REMOVE n:Stub
RETURN count(*) AS rows,
       sum(CASE WHEN ours THEN 0 ELSE 1 END) AS not_ours,
       collect(CASE WHEN ours OR size(labels(n)) = row.labels THEN null ELSE [row.key, labels(n)] END) AS extra

// after a take-over, in the same transaction: the labels that are neither the node's nor declared, here under a declaration whose `others.labels` leaves `Imported` out
UNWIND $rows AS row MATCH (n:Entity {id: row.key}) WHERE n:_Staged REMOVE n:`Imported` RETURN count(*) AS rows

// CreateStub, one text per label set. For a stub without a label of its own the text has no ":Track"
UNWIND $rows AS row
MERGE (n:Entity {id: row.key})
SET n:Stub:Track                                       // takes the lock, also on a node that has the labels, and raises EntityNotFound for a node that was deleted during the wait
RETURN count(*) AS rows

// SetProps. AddLabel and RemoveLabel are the label write alone, one text per label
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})
WHERE n:_Staged
SET n:_Staged                                          // takes the lock, and raises EntityNotFound for a node that was deleted during the wait, where the property write alone would be lost
SET n += row.props
RETURN count(*) AS rows

// AddLabel on a stub, one text per label. RemoveLabel on a stub has REMOVE in the place of SET
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})
WHERE NOT n:_Staged AND n:Stub
SET n:Track
RETURN count(*) AS rows

// DeleteStub. row.labels holds the labels of the stub as the plan has them. $others and $other_labels hold the other writers' declared names
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})
SET n:Entity                                           // takes the lock of the node and of its relationship counts
WITH n, row
WHERE NOT n:_Staged AND n:Stub
REMOVE n:Stub
WITH n, row
WHERE NOT (n)--()
  AND all(name IN keys(n) WHERE name = 'id' OR name IN $others)
  AND all(label IN labels(n) WHERE label IN row.labels OR label IN $other_labels)
DELETE n
RETURN count(*) AS deleted

// ReleaseNode, one text per pair of label sets: those to remove and those of the stub. row.props holds the lookup property alone
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})
WHERE n:_Staged
SET n._key = row.key                                   // takes the lock
WITH n, row, properties(n) AS before
SET n = row.props
SET n += {grid_cell: before.grid_cell, region_ids: before.region_ids}
REMOVE n:_Staged:Track:Seasonal
SET n:Stub:Track
RETURN count(*) AS rows

// CreateEdge, one text per type
UNWIND $rows AS row
MATCH (a:Entity {id: row.src})
MATCH (b:Entity {id: row.dst})
MERGE (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r = row.props, r._staged = true
RETURN count(*) AS rows

// SetEdgeProps. row.changes holds a null for each property to remove
UNWIND $rows AS row
MATCH (:Entity {id: row.src})-[r:MANAGED_BY {_staged: true}]->(:Entity {id: row.dst})
SET r += row.changes
RETURN count(*) AS rows

// DeleteEdge
UNWIND $rows AS row
MATCH (:Entity {id: row.src})-[r:MANAGED_BY {_staged: true}]->(:Entity {id: row.dst})
DELETE r
RETURN count(*) AS rows

// DeleteNode
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})
WHERE n:_Staged
SET n:_Staged                                          // takes the lock of the node and of its relationship counts
WITH n
OPTIONAL MATCH (n)-[r]-() WHERE r.derived = true
DELETE r
WITH DISTINCT n
DELETE n
RETURN count(*) AS rows

// the look for foreign relationships on the nodes to delete
UNWIND $rows AS row
MATCH (n:Entity {id: row.key})-[r]-(m)
WHERE n:_Staged AND (r.derived IS NULL OR r.derived <> true) AND (r._staged IS NULL OR r._staged <> true)
RETURN n.id AS key, type(r) AS type, startNode(r) = n AS outgoing, coalesce(m.id, elementId(m)) AS other
ORDER BY key, type, other LIMIT 100

// the ledger's lock. A ledger that was deleted during the wait returns one row of nulls, and a database without a ledger no row
MATCH (m:_StagingMeta)
SET m._lock = true
RETURN m.singleton AS singleton, m.applied_ref AS applied_ref, m.loading_from AS loading_from,
       m.loading_ref AS loading_ref, m.loading_id AS loading_id, m.loading_step AS loading_step
```

In the `ReleaseNode` text the `REMOVE` holds `_Staged` and the labels of the op's `remove`. The example removes `Track` and sets it again, which a text made from an op never does: `remove` and `labels` of one op share no label. Under the declaration of the example, which names `Imported` in `others.labels`, that label stays on a node that is taken over.

| Run | What it showed |
|---|---|
| Random histories of commits, runs of the other writer and interrupted loads: 47 histories with 303 loads, 87 of them stopped part-way, then 182 histories with 1,264 loads and the other writer at work on another thread | After every load graphstage's part equalled the commit and the other writer's values were untouched, and every history ended in the graph that a load from nothing gives. A load was one transaction, the stand-in for the other writer wrote a value for every key, and no node reached 50 relationships. The statements of these runs took the lock of a delete with a property write, matched both ends of a relationship in one clause and returned no counts |
| Seven races against the other writer | The lock rule: each statement writes before it reads |
| Every statement, one by one, with its text taken from the design by a script | Each returns the rows it matched, and one row with 0 when nothing matched. None draws a notification. `not_ours` and `extra` are right for a new node, a node of graphstage's own and a node that is taken over. `SetEdgeProps` sets a changed value, removes a null and adds a new name from one map. `DeleteStub`, in a longer text that also compared properties of the stub's own, gave the wanted answer in 304 of 304 cases: 16 states of the node, each with 19 kinds of value. The node goes as made, with declared properties, with a declared label, and without the stub's own label. It stays, without `stub_label` and otherwise untouched, with another property, with a foreign label, also one with a backtick, and with a relationship out, in or to itself. A node with `_Staged` keeps everything. The read of the nodes that stayed names the right keys in every case, and in a batch of 1,000 rows of which 500 went. 1,000 rows take 38 to 57 ms. The two deletes ran beside a writer that adds relationships |
| `DeleteStub` beside a writer that adds relationships | `DeleteStub` stored 909 deletes at the first try beside a writer that uses `CREATE` and one that uses `MERGE`, on nodes with 5 and with 60 relationships |
| Random histories with the texts before the printed ones: `CreateNode` on a new node, over a stub and as the take-over of another writer's node, the label ops, `SetEdgeProps`, four declared properties and one declared label, loads in one to four transactions with the other writer at work between them, part of them stopped and sent again from the start | 146 histories with 1,004 loads, 287 of them stopped: none ends in another graph than a load from nothing. The other writer replaced a node's properties or added to them, in the load's thread or in one of its own, where a load needed at most 4 tries. A stub held a label that the other writer's nodes carry too. With a label on the stub that those nodes lack, 4 of 29 histories differ. With a property of the stub's own, 9 of 48 differ under a writer that adds, and under a writer that replaces a stub lacked what `stub()` gives 115 times, and a check found a difference that no op repairs after 46 of 324 loads. A stub therefore has no property of its own, `CreateStub` sets the stub's labels on a node that it finds, and the other writer gives its nodes the labels of `stub()` |
| The printed texts, one by one: `CreateStub`, `SetProps`, `AddLabel` and `RemoveLabel`, the same two on a stub, `ReleaseNode` with the lookup property alone, and `DeleteStub` in 17 states of the node with 3 label sets, with and without the stub label in `row.labels`, each twice | 389 of 389 checks as wanted, and no notification. A `DeleteStub` batch that runs twice, with a bare node made under one of its keys in between, leaves that node. A node deleted while the statement waits: each of 12 forms raises `EntityNotFound`, `SetProps` among them, and no node is left. 1,000 rows take 20 to 29 ms for `CreateStub`, 15 to 18 ms for `SetProps` with and without its label write, 18 to 22 ms for a label change on a stub and 20 to 26 ms for `DeleteStub` |
| Random histories with the printed texts: another writer that replaces and one that adds, on the load's thread and on its own, and commits that change what `stub()` gives | With the other writer's nodes carrying the labels of `stub()`: 553 histories with 3,873 loads, 1,364 of them stopped part-way, none ends in another graph than a load from nothing, and no check finds a difference. A load needed at most 4 tries. With nodes that lack those labels: 884 histories with 6,187 loads, of which 45 end with a stub's label left on a node of the other writer, and nothing else differs. With loads that stop between two `DeleteStub` batches and a pass that works from another commit, the text without the test for `stub_label` deleted 2 of 2 bare nodes of the other writer that it met, and the printed text 0 of 10 |
| Three races between a load and the other writer | A `MERGE` of the other writer whose writes all stand under `ON CREATE SET`, beside a load that deletes the node, returns `rows: 1` at once, its commit passes, and there is no node. With a `SET` of the lookup label behind it, it waits and raises `EntityNotFound`. A property write of the other writer on a relationship that `DeleteNode` deletes at that moment returns its row at once, and its commit fails with `DeadlockDetected` in 4 of 4 runs. The driver's second try finds no relationship, and the load is stored each time. `SetProps` beside a writer that uses `CREATE`, on a node below 50 relationships, meets a deadlock that falls on the load |
| Tries of a transaction, with the other writer at work on another thread | 1,079 of 1,248 transactions went through at the first try, 151 at the second, 17 at the third and 1 at the fourth |

| Point | Rule |
|---|---|
| Row counts | Every batch returns the rows it matched. For a create or a set the number has to equal the rows sent: fewer means a missing node or a missing end, and more means two marked relationships between one pair, which give 2 for one row. A delete and a release may match fewer, because a resumed load has done some of them before, and `DeleteStub` deletes fewer nodes than it has rows when a stub stays as the other writer's node |
| Taken over | `not_ours`, the rows whose node had no `_Staged`, minus the batch's `nodes_created`. A `not_ours` above the nodes created is therefore no reason to try a transaction again. `CreateNode` replaces the properties of the node and puts the other writers' declared ones back, where the main form adds with `+=` |
| The labels of a node that is taken over | `CreateNode` returns the keys whose node carries more labels than its own. A second statement in the same transaction removes those that `others.labels` does not name. A label read from the database goes into the text in backticks with a backtick in it doubled, where `emit.py` of 0.2.2 refuses a name that holds a backtick or a backslash, or from Neo4j 5.24 as data: `REMOVE n:$(row.drop)`, which takes a list and a label that holds a backtick. A label that holds a backslash goes as data alone, because Neo4j replaces `\uXXXX` in the query text before it parses and `\u0060` would end the quoting: on a server before 5.24 the transaction is rolled back and the apply stops with an `ApplyError` with `code` `None` and `retryable=False`, whose message names the label, and no run held such a label. A first load returns none |
| The lookup property | `row.props` of `CreateNode` and `ReleaseNode` holds it, and for a release it is the whole map. Without it `SET n = row.props` takes the node out of the lookup's index. Setting it again after the replace needs the exclusive lock of its index entry, which another writer's `MERGE` of the key can hold: a deadlock. The apply refuses a row of `CreateNode` or `ReleaseNode` whose map lacks the lookup property or holds another value than the key, in the pass over the ops before the first transaction: nothing in the statement refuses the second node that such a row would make. The refusal is `EmitError`, as for `CreateNode` in the main form ([Failures](loading.md#failures)) |
| A stub that the other writer wrote on | The test of `DeleteStub` leaves out the property names and the labels that `others` declares. A stub that fails the test keeps its node without `stub_label`: when the count `deleted` of the batch is below the rows sent, a read of the batch's keys in the same transaction gives the nodes that stayed, for `Applied.stubs_kept`. `DeleteStub` asks for `stub_label`, so a load that runs again leaves a node alone that the other writer made under the key after the first run |
| Foreign relationships | The look reads the nodes to delete alone, before the first transaction and again in the one that deletes: a relationship on a node to delete that is neither graphstage's nor marked stops the load with `ForeignRelationships`, which lists them as data. Its records hold `key`, `type`, `outgoing` and `other`: the look of this form leaves graphstage's own relationships out and returns no `own_mark`. A node of another writer under a key that gets a source is taken over with the relationships on it, and none of them stops the load |
| `_Staged` read before the lock | A text that tests `_Staged` reads it before its first write takes the node's lock. The take-over of a node sets `_Staged` on it, and a release removes `_Staged` from a node that stays as a stub. Only a load does either, and a load holds the ledger's lock, so the read is safe |
| Ledger and `Applied` | The ledger also records `stub_label`. `Applied` also holds `taken_over`, `released`, `stubs_created`, `stubs_found`, `stubs_deleted` and `stubs_kept`, the keys of the stubs that stayed as another writer's node |
| Shared with the main form | The points that both forms share, such as a node with 50 or more relationships and the lock of a delete ([The statements](shared-database.md#the-statements)) |

The data repository ran the prototype engine under its eleven manifests, 427 lines in the names of the larger form, in its flat layout, with a small loader of these statements and beside its real pass, on Neo4j 5.26.35 with a 512 MB heap. It ran twice: with the texts before the label writes and the test for `stub_label`, and with the printed texts.

| Step | Result |
|---|---|
| First load | 31,466 nodes and 36,407 relationships in 73 statements and 8 transactions of at most 10,000 rows. 16 s and 29 s in two runs, the slowest transaction 8.7 s, at most 113 MB held by one transaction. Read back: no difference. With the printed texts the load was stopped after 3 of 15 transactions and sent again: 73 statements, 5.3 and 7.7 s in two runs, and no difference |
| The other writer, for one region | 4,222 more nodes and 6,549 more relationships. graphstage's part unchanged. The whole graph, labels and properties included, equals what the data repository's own loader and the same pass make, and a copy of its real graph. `_staged` was left out of that comparison. With the printed texts the other writer's part was compared value by value after each load: 4,300 nodes with its values, and 4,222 nodes and 6,549 relationships of its own, with nothing gone and nothing changed |
| Seven commits, each followed by the other writer | An edit; a delete of a record that others point at; a reference to a node that only the other writer knows, and one to an id that nobody knows; a record for that node; the deleted record again; a delete of a record that the other writer still knows; the end of both references. After every load and every pass graphstage's part equals the commit, and no value, node or relationship of the other writer has changed. The end equals a load of the last commit from nothing. With the printed texts: no difference after any load or any pass, and at the end graphstage's part equals a load of the last commit from nothing. Five computed relationships are missing there, from a fault in the data repository's own pass that its own loader shows as well |
| Time per commit | Plan 0.01 to 0.02 s, apply 0.09 to 0.25 s in one transaction, each at the first try. With the printed texts: plan 0.11 s and apply 0.06 to 0.13 s, each at the first try. The data repository's own loader takes 2.5 to 5.6 s for the same commits |
| Against the data repository's own loader | The same graph at the start and at the end. In between it differs in three places, all wanted: a stub is not `_Staged`, the other writer's label goes when a record arrives, and a stub on a node of the other writer keeps that node's twelve properties, which that loader wipes today |
| One transaction of `CreateNode` rows on a 512 MB heap, with nodes found by `(:Entity {id})`, both constraints, three labels a node, short text values and 512 MB of page cache | 20,000 rows of 20 properties were written in 8.0 s, with 138 MB held before the commit, and 30,000 were refused with `MemoryPoolOutOfMemoryError`. 30,000 rows of 8 properties were written, with 141 MB held |
| A first load of 191,907 records, real and invented, on a 512 MB heap with the batch texts | 191,907 nodes and 188,848 relationships: plan 2.7 s, apply 106 s in 387 statements and 39 transactions, the slowest 8.1 s, at most 190 MB in one, each at the first try, read back with no difference. A commit of three records: plan 0.02 s, apply 0.18 s. A commit of 5,000 records: plan 2.2 s, apply 0.21 s in 5 statements and one transaction |

### Steps

1. `emit.py`: the printed texts, one per kind of op and label set, label or relationship type, with `SetEdgeProps` and `DeleteEdge` in the form that finds both ends first.
2. `db.py`: the batches of these texts with their row counts, the refusal, as `EmitError`, of a `CreateNode` or `ReleaseNode` row whose map lacks the lookup property or holds another value than the key, the statement after the take-over of a node, the read of the keys that a `DeleteStub` batch left, the look over the nodes to delete alone, no retry for a `not_ours` above the nodes created, `stub_label` on the ledger, and the counts of `Applied`.
3. Tests: each text in `test_emit.py`. In `test_apply_neo4j.py` each text one by one in the states of the runs, `DeleteStub` in its 17 states of the node and a node deleted during the wait among them, random histories beside a stand-in writer with loads stopped part-way, and the first run of `SetEdgeProps` and `DeleteEdge` with the optional match where an end is a stub.
4. `SPEC.md` §6 and §7: the texts, the row counts, and what the take-over of a node keeps and removes. `AGENTS.md`, "What passes without an error": a stub that stays as the other writer's node.

## Moving a loaded graph

### Today

- A graph that 0.2.2 loaded has its nodes as `(:_Staged {_key})` with the labels of their manifests, relationships without a mark, and a ledger that holds `applied_ref`.
- `cold_start`, which `gse apply --init` runs, creates the constraints `graphstage_staged_key` and `graphstage_one_ledger`. `apply_plan` creates `graphstage_one_ledger` for a ledger that an earlier version left without `singleton`, and neither creates nor checks `graphstage_staged_key`.
- The way from one form of a graph to another is the rebuild of `AGENTS.md` step 11: `check_graph.py --reset`, then `gse apply --init HEAD`.
- The check script of `AGENTS.md` step 3 compares the nodes with `_Staged` and the relationships between them with the commit of the ledger.

### Recommended

Mark the graph in place where another writer's data would be costly to make again: the lookup label and property and the relationship mark are written in batches, and a plan from the graph as read settles the rest. The other way is `clear_graph`, a load from nothing, and a run of each other writer ([Clear and rebuild](loading.md#clear-and-rebuild)). `mark_graph`, `check_graph`, `plan_from_graph` and `clear_graph` are designed and not built, and the data repository has its own forms of `check_graph` and `plan_from_graph` in use. In the trial on the real records the graph that the statements made, in their form before the label writes and the test for `stub_label`, equalled the data repository's real graph in everything but graphstage's mark on its relationships ([The statements](#the-statements)).

A graph that 0.2.2, a first release without a lookup, or the data repository's own loader wrote is moved in six steps, with loads and other writers stopped. Steps 3 to 5 are designed and have not run.

| Step | Call | Does |
|---|---|---|
| 1 | The check of the release that loaded the graph | No difference, and no load under way |
| 2 | `prepare(driver, lookup, database=None)`, with the `Lookup` of the declaration | The lookup constraint, or an equal one under another name |
| 3 | `mark_graph` | The lookup label and property on the nodes with `_Staged`, `_staged` on the relationships between them, and the types of those relationships in the ledger, which the read of step 4 goes by |
| 4 | `plan_from_graph(driver, compiler.compile(applied_ref))` | A plan from the graph as read to the commit it is at. For the data repository's graph it holds a `ReleaseNode` for each node that the commit holds as a stub and that its own loader marked `_Staged`, and a `RemoveLabel` for each label that the take-over of a node left |
| 5 | `apply_plan` | Applies it and writes the rules, the compile version and the release into the ledger |
| 6 | `check_graph` | No difference |

```python
def mark_graph(driver, declaration, database=None): ...
def clear_graph(driver, declaration, database=None): ...
```

| Part | Rule |
|---|---|
| `declaration` | The `GraphRules` class of the commit, in these two functions. The main form's `clear_graph` takes none. `prepare` keeps the call of the main form, `prepare(driver, lookup=None, database=None)`, since it needs the lookup alone |
| `mark_graph` | Sets the lookup label and property on every node with `_Staged` and `_staged` on every relationship between two such nodes that carries no mark of another writer, moves a changed stub label, works in batches, and then records the declaration in the ledger, with the types of the relationships it marked as `written_types` |
| `clear_graph` | Removes the graph: the ledger first, in a transaction of its own, then graphstage's relationships, the nodes with `_Staged` together with every relationship on them, whoever wrote it, as `--reset` of the check script of `AGENTS.md` does in 0.2.2, and the stubs that are still as made. A stub that another writer filled loses `stub_label` and stays. In batches. The result counts the relationships of other writers that went |
| A declaration that differs from the graph's | The ledger records the lookup and the stub label under which the graph was loaded. A graph that 0.2.2 loaded, or a later release before the repository declared a lookup, has none: its nodes can lack the lookup label and property, and its relationships have no mark. The rules id of the from side equals the ledger's for a commit that edits the declaration, so that comparison does not catch the case. `apply_plan`, `load()` and `check_graph` therefore refuse a plan or a commit whose declaration differs from the ledger's in the lookup or the stub label, and name the two ways: empty the graph and load, or `mark_graph`. A changed lookup on a graph that has one needs the other writers to change with it, and takes the first way |
| What `check_graph` reads | Nodes with `_Staged`, without the declared properties and labels. Each stub by its key through the lookup: whether the node is there, whether it carries `stub_label`, and which labels of `stub(key)` it carries. Relationships with `_staged: true` on the nodes with `_Staged`, per relationship type in the ledger's `written_types`, each once, with their properties. Nodes without `_Staged` are not read. The check and `plan_from_graph` compare a fraction zero without its sign on both sides: a `-0.0` in the database, also as an element of a list, and a `-0.0` in the graph of a commit without `GraphRules` both count as `0.0`, and under `GraphRules` the model holds `0.0` for both already. A graph that 0.2.2 loaded with a negative zero therefore passes, whichever zero the database holds. A plan of format 1 keeps the zero step of 0.2.2's `SetProps` with its other texts, and the batch texts of both forms have none. The relationship read follows the other writer's relationships of those types on graphstage's nodes as well, since no index serves the mark across types. An index on `_staged` per type would keep the read to graphstage's own, and whether the planner picks it has not been run |
| `Checked` | The members of the main form's `Checked` ([Check and repair](loading.md#check-and-repair)), and `stubs_checked`, `stubs_left_over` and `stubs_with_other_labels` after `edges_checked`. `stubs_left_over` counts the nodes that carry `stub_label` and that the commit has no stub for, and each is a difference. A stub of the commit has to be present, carry `stub_label`, and carry at least the labels that `stub(key)` gives. `stubs_with_other_labels` counts the stubs that carry a label beyond those and the declared ones, outside `ok`: a node that another writer made first keeps its own labels, and so does a stub from before a change of `stub()`. Two marked relationships between one pair, which only another program can make, are a difference that names the pair. No op repairs it, and the remedy is a statement by hand |
| `plan_from_graph` and stubs | For a stub it writes `CreateStub` or `AddLabel` for what is missing, takes the labels of a `DeleteStub` from `stub(key)` under the commit's rules, and removes no label from a stub. With the labels as read, `DeleteStub` would delete a node of the other writer that carries a label of its own, which a model of the statements showed, and the earlier answer of `stub()` is unknown after a change of an imported package |
| The sweep of a plan from the graph, and the check's difference at a node without `_Staged` | In the main form the first transaction of the apply of a plan from the graph deletes each relationship with graphstage's mark that has an end without `_Staged` ([Foreign relationships](shared-database.md#foreign-relationships)), and the check reports such a relationship as a difference ([Check and repair](loading.md#check-and-repair)). In the larger form a relationship of graphstage's can end at a stub, which carries `stub_label` and no `_Staged`, so the sweep and the difference pass an end that carries either label. Neither has run in that form |

### Steps

1. `db.py`: `mark_graph`, `declaration` as the argument of `clear_graph`, the relationships and stubs that `clear_graph` removes, the refusal of a declaration that differs from the ledger's in the lookup or the stub label, the read of each stub in `check_graph` with the three counts of `Checked`, the stub rules of `plan_from_graph`, and the sweep and the check's difference in the form that passes an end with `stub_label`.
2. `__init__.py`: `mark_graph`. The larger form adds calls and no `gse` command.
3. Tests, in `test_apply_neo4j.py`: a graph that 0.2.2 loaded taken through the six steps and compared with a load from nothing, which is the first run of steps 3 to 5, `clear_graph` on a stub as made and on one that another writer filled, `check_graph` and `plan_from_graph` on a stub that is missing, lacks `stub_label`, is left over or carries another label, and a relationship of graphstage's that ends at a stub, through `check_graph` and through the apply of a plan from the graph, which is the first run of the sweep and of the difference in this form.
4. `SPEC.md` §7: the declaration on the ledger, `mark_graph`, and the check of a stub. `AGENTS.md` step 11: marking in place beside the rebuild.
