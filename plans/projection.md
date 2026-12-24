# Projection: from a document to a node

| Feature | Recommended | Size | Release |
|---|---|---|---|
| [`project` and the node builder](#project-and-the-node-builder) | A function with `node.set`, `node.label`, `node.refer`, `node.problem`, beside declared forms | M to L | First |
| [Labels and base classes](#labels-and-base-classes) | `labels`, `node.label`, `abstract=True` | S | First |
| [Relationships](#relationships) | Source key, type and target key, with properties; lists, direction, gates; statements joined | M to L | First |
| [Pending references](#pending-references) | `on_missing="defer"`: nothing is written, and the plan and the compile list the reference as data | S to M | First |
| [Problems in one run](#problems-in-one-run) | Every problem of every source and reference, each with code, file and place, and `UNREAD_FIELD` at every depth | M | First |
| [What a plan says about names](#what-a-plan-says-about-names) | `names` and `unused`, and the warning `MIXED_TYPES` | S to M | First |
| [`gse show`](#gse-show) | One command and one call that say what a source became | S | First |

Each feature is for a repository that declares `GraphRules` ([How it arrives](sources.md#how-it-arrives)). The examples are a graph of refuges, tracks and agencies. The refuge `refuge-quillbrook` is a folder whose `refuge.yaml` holds `id`, `name`, `opened`, a list `tags` and a list `managers` of mappings with `agency`, `role` and `since`. Its part `contact.yaml` adds `phone` and a mapping `address` with `street` and `village`, and its part `sources.yaml` a list of mappings with `url` and `read`. Its manager `agency-fernhollow` has a file. No file has the id `agency-tamberly-lands`, which an edit names as a second manager.

## `project` and the node builder

### Today

- The properties of a node are the top-level fields of its file, as `file_props` in `manifest.py` reads them: strings, 64-bit integers, finite floats and booleans. A list, a mapping, a null and an unquoted date are each a `PARSE_ERROR`, though ops and plan files hold flat lists of one scalar type already (`SPEC.md` §4).
- A manifest declares `matches`, `identity` and `edges`, and an exception in `matches` or in an identity ends the compile with one `MANIFEST_LOAD_ERROR`. `_facts_for` in `compile.py` takes the properties as read, so a value is renamed, computed or left out by changing the file. A string field without a rule whose value is the path of a data file also gives an edge, with its type from the field name (`SPEC.md` §1.1).

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `project(self, ctx, node)` with `node.set`, `node.label`, `node.refer` and `node.problem`, beside declared forms for the common cases (`flatten`, `EdgeRule(key=, props_from=)`, list properties) | A method of the manifest builds the node, and each value it sets has a place in the document | M to L | Declared field tables and declared property types, which can come later |
| B. A declared table of fields only | `fields = {"tags": List(Text), "address.street": "street"}` | | A rule such as "for each value, also keep the latest source that names it", which is most of the data repository's projection |
| C. `project` returns a dict of properties and a list of references | No builder | | A place per value. One bad value ends the function, so problems come one at a time |
| D. Nested values stored as JSON text | Option F of [List values](data-model.md#list-values) | S | A query cannot look inside the value, and a reference inside it gives no relationship |
| E. Every nested mapping flattened with a separator, automatically | No setting and no code | | Names collide, and a list of mappings has no flat form |

### Recommended

A. Code covers any shape of document, each value has a place for error messages, and a function that carries on after a problem reports all of them. Its list properties are option A of [List values](data-model.md#list-values), with an empty list an error. A prototype of the compile model gave the data repository's own graph for all 31,466 of its records, 67,873 nodes and relationships, in 17 s from nothing. The data repository wrote its manifests in the names of the first release, about 400 lines, and they give the graph of its own loader with one property more on 2,025 nodes. An example run on the prototype made 30 numbered edits in 33 commits with `Refuges` in declared form and with the same rules written out in `project`: both give one graph from nothing, and the same plan for every commit but the misspelled field under [What a plan says about names](#what-a-plan-says-about-names). No manifest of the data repository uses `flatten`, which can wait for a user if the release has to get smaller. `Refuges` of the example run in declared form, with its layout shortened and without its `edges`, gives `refuge-quillbrook` the properties `address_street`, `address_village`, `id`, `last_read`, `name`, `opened`, `phone`, `source_count` and `tags`:

```python
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml"), Part("sources.yaml", into="sources"))
    flatten = ("address",)
    ignore_fields = ("sources",)

    def project(self, ctx, node):
        super().project(ctx, node)
        sources = ctx.data().get("sources", ())

        if sources:
            node.set("source_count", len(sources), at="sources")
            node.set("last_read", max(source["read"] for source in sources), at="sources")
```

| Part | Rule |
|---|---|
| `project(self, ctx, node)` | A method of a manifest. `ctx.data()` returns the source's document ([Folder nodes](sources.md#folder-nodes)), which cannot be changed: a rule that writes to it gets `RULE_ERROR`, and `copy.deepcopy` gives plain values. The node holds what the method sets and what the `edges` rules give: no top-level field becomes a property by itself, and no text becomes a path reference. `edges` rules apply to every source of the manifest, with or without `project`, and the fields they read count as read |
| `super().project(ctx, node)` | Runs the default over every top-level field that `ignore_fields` does not name. It passes over a mapping that `flatten` does not name and over a list of mappings: those are for the manifest's own lines, and what they leave unread is `UNREAD_FIELD`. A null, an empty list and a list of several types are `BAD_VALUE` under it as under the default |
| `node.set(name, value, *, at=None)` | One property: text, a 64-bit whole number, a finite fraction, a truth value, or a list of one of those types that is not empty. Text that happens to be a path is text. Any other value is `BAD_VALUE` at `at`, a place in the document such as `address.street` or `managers[0]`, and a call without `at` counts as the top-level field of the property's name. `-0.0` is stored as `0.0`, on nodes, on relationships and as an element of a list, because Neo4j skips a write of one zero over the other and a check would then differ for good. On Neo4j 5.26.35 the data repository saw `SET r += {x: -0.0}` over `0.0`, and the reverse, leave the old value. Two calls for one name in one `project` pass when they name one place: the later value replaces the earlier one, which is how a method changes what `super().project` set. From two places with different values they are `PROPERTY_CONFLICT`, as are different values from two manifests. Equal values never conflict |
| `node.label(name, *, at=None)`, `node.refer` | One more label from the data ([Labels and base classes](#labels-and-base-classes)), and one reference to the node with a key ([Relationships](#relationships)) |
| `node.problem(message, *, at=None, code="REFUSED")` | One problem, at a place when `at` names one, after which the function carries on. `code` is a name of the manifest's own in upper case, and one of graphstage's codes is refused. It reports a check of the manifest's own: a text that is no date, tested with `datetime.date.fromisoformat`, a join inside one document, or a list that needs at least one entry |
| The default `project` | Runs for a source none of whose manifests defines `project`. As in 0.2.2, every top-level field is a property, and a text that is the path of a data file also gives a path reference, whose property stays. The path of a file source or of a marker gives that reference, to the node of the file or of the marker's folder, and the path of a part is text. Only a text that ends in a data ending can be a path reference, and one from a field whose name is no plain name is `BAD_VALUE` that says to declare an `EdgeRule`, as [Smaller gaps](data-model.md#smaller-gaps) proposes |
| A list, a null or a mapping under the default | A list of one scalar type is a list property, also a list of texts that are paths: a reference from a list needs an `EdgeRule`. A null and an empty list are `BAD_VALUE` that says to leave the field out. A list of several types is `BAD_VALUE`, a whole number beside a fraction included, with the advice to write the whole number as `2.0`. A mapping that no setting names, or a list of mappings, is `BAD_VALUE` that prints the lines of `project` to write for that field. In a field that an `EdgeRule` without `key=` reads, such a value is the rule's `BAD_REFERENCE` alone, with a message that names `key=`. A field that an `edges` rule reads stays a property when its value can be one, as the single reference of 0.2.2 does. A list of mappings that a rule with `key=` reads gives relationships and no property, and a null in a field that a rule reads is the rule's `BAD_REFERENCE` alone |
| `flatten = ("address",)` | For a manifest without code: the fields of the mapping `address` become the properties `address_street` and `address_village`. A mapping gives each field its prefix: `flatten = {"address": ""}` gives them without one, and the tuple form stands for the field's name and an underscore. It goes one level deep: a value under the mapping that is a mapping or a list of mappings is `BAD_VALUE`, and so is a named field whose value is no mapping. A name that two fields give with different values is `PROPERTY_CONFLICT` |
| Several manifests match one source | Each `project` that a matching manifest defines runs once. The default runs only when none of them defines one, so a manifest that only adds a label, beside a manifest with code, adds no property. Properties are joined |
| Names | A property name is text that is not empty, by one rule for nodes and relationships. An empty name, or one with a backtick or a control character, is `BAD_VALUE` at `at`. `_key`, a name in `others.properties`, and on a relationship `_staged` and the other writers' mark are `RESERVED_NAME` at `at`, and so is a top-level field `_key` under the default. The names in `others` are plain names of letters, digits and underscores, checked when the manifests load ([Ownership](shared-database.md#ownership)). graphstage sets the lookup property, so `id: 7` under `Lookup("Entity", "id")` is stored as the text `7`, which is the key. A field or a `node.set` with that name has to give the key, compared as text, so the whole number 7 passes under the key `7`, and another value is `BAD_VALUE` |
| A rule raises | `RULE_ERROR` on that source, with `manifests/<file>.py:<line>` and the last field that the rule read: `'>' not supported between instances of 'str' and 'int'. The last field read was length_km, the text "2.4 km", in track.yaml`. The last field read is the last name that the rule looked up, or the entry at which a loop over a mapping or a list stood. After a walk that took a mapping whole the message names the mapping and no value, and it says when the document lacks the name or the field holds a null. Entries are grouped by the rule's line and the type of the exception, each with a count and the message of the first source, and the other sources are still compiled. The same code goes to a function that a rule names, such as the `props` of a `ParentEdge`, at the source it ran for, and to a `props` function that returns no mapping, where the prototype ends the compile |
| A `matches` or a `parent_required` that raises, or that returns another value than `True` or `False` | One that raises is reported as a `project` that raises: `MISSING_FIELD` for an absent name read with `[...]`, and `RULE_ERROR` otherwise. One that returns another value is `RULE_ERROR` at the candidate, or at the source that `parent_required` ran for. Entries are grouped by the rule's line. A candidate whose `matches` ends in either way is a source with an error and without a key: no other rule runs on it, it gets no `UNCLAIMED_FILE`, and a folder counts as a node folder without a key ([One mistake, one message](sources.md#one-mistake-one-message)) |
| A call of the node builder with an argument that it does not take | Raises in the rule and is one `RULE_ERROR` at the rule's line for all sources: an unknown keyword, an `on_missing` other than `"fail"` and `"defer"`, an `incoming` that is no truth value, a `code` that is one of graphstage's or is not in upper case, and a name that is no text. For `on_missing="stub"` the message names `"defer"` |
| Shown, and only designed | The prototype has `project`, `node.set` with `at`, list properties and the default `project`, and an adapter gave the example run `flatten`, `ignore_fields` and the keyword signatures. The prototype engine lacks the path references of the default `project`, so no random run covers them. Designed and in no run: the document that cannot be changed, `RESERVED_NAME`, the line of a problem other than the reader's, and one entry for equal `RULE_ERROR`s |

### Steps

1. `manifest.py`: `project` on `NodeManifest` as the default projection, `flatten`, `ignore_fields`, and the node builder with `set`, `label`, `refer` and `problem`, which checks each name and value when it is given and holds `-0.0` as `0.0`. `loader.py`: `flatten` and `ignore_fields` as a tuple or a list of text, since one text would be read letter by letter, the mapping form of `flatten`, and the count of the parameters of `project`. Without `GraphRules` an attribute or a method named `labels`, `project`, `flatten`, `ignore_fields` or `parent_required` loads as in 0.2.2, with a warning on standard error that the name has a meaning under `GraphRules`.
2. The new engine module, in the facts of a source: each `project` of a matching manifest once, or the default, and the `edges` rules, with the properties joined and the lookup property set. Texts that end in a data ending are kept by path, for the path references. The module reports `BAD_VALUE`, `PROPERTY_CONFLICT`, `RESERVED_NAME`, `REFUSED` and `RULE_ERROR`, each code a text on a `CompileError` of `ops.py`, as `compile.py` writes the codes of 0.2.2.
3. Tests: one for each rule of the node builder and of the default `project`, the two forms of `Refuges` compared as graphs and as plans, and `test_input_discipline.py` unchanged for a repository without `GraphRules`.
4. `SPEC.md` §1, §1.1, §1.3, §2, §4 and §11. `AGENTS.md` steps 5 to 7 and "Limits".

## Labels and base classes

### Today

- A manifest has one `label`, which `loader.py` checks when the manifests load, and a node carries the label of every manifest that matches its file. A second label for some files of a folder is one more manifest with no `identity` and a `matches` on the content (`AGENTS.md` step 5).
- Every `NodeManifest` subclass that a manifest module defines and binds to a top-level name is a manifest, so a base class without a `label` is a `MANIFEST_LOAD_ERROR` until the module removes its name with `del` (`SPEC.md` §2.4).

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `labels = (...)`, `node.label` from the data, and `class Record(NodeManifest, abstract=True)` | One class says everything about a kind | S | |
| B. One manifest per label, stacked on the same source, as in 0.2.2 | Nothing | | A label that depends on the data costs one class and one `matches` on the content. For the data repository that is thirteen classes that each read every document |
| C. A class without a label is a base class | No keyword | | A forgotten label, which 0.2.2 catches by refusing such a class |

### Recommended

A. A kind is one class, a label that depends on the data is one line of `project`, and the keyword keeps the refusal of a forgotten label. The data repository's manifests use `labels` and `node.label` on all 31,466 of its records and give the graph of its own loader, with one property more on 2,025 nodes. The prototype engine lacks `abstract=True`, so no random run covers the keyword. The loader's checks, `node_labels` and `UNLISTED_LABEL` are designed and not built.

```python
class Record(NodeManifest, abstract=True):         # a base class: no label, no node
    identity = FieldIdentity("id")


class Tracks(Record):
    labels = ("Entity", "Track")
```

| Part | Rule |
|---|---|
| `labels = ("Entity", "Track")` | Beside `label`, and a manifest sets one of the two. A tuple or a list of text, each a label by the rule of 0.2.2 for `label`: one text is refused, since it would be read letter by letter. The loader's tests for a class that carries a label and for a class that stands for another (`SPEC.md` §2.4) read `labels` too, and two classes stand for each other when their sets of labels are equal and their `layout` is the same |
| `node.label(name, *, at=None)`, and `node_labels = ("Seasonal",)` on `GraphRules` | One more label from the data, in `project`: `if record.get("seasonal") is True: node.label("Seasonal")`. The name is checked when the label is made, and a bad one is `BAD_VALUE`. `at` names the place for that `BAD_VALUE` and for `UNLISTED_LABEL`, and a call without it names the source alone. `node_labels` is optional, and `None` by default, which allows every label. When it is set, `node.label` gives only a label that it lists or that a manifest declares, and another one is `UNLISTED_LABEL`, with the nearest listed label when one is close |
| `abstract=True` | A base class that is no manifest. It declares neither `label` nor `labels`, and either on it is a `MANIFEST_LOAD_ERROR`. Its subclasses inherit every other attribute and method, `layout` included. A top-level class without a label and without the keyword stays an error, so a forgotten label is still caught. A module may hold such classes alone |
| The lookup label | May be listed, as `Entity` is in `Tracks`, and changes nothing: the model holds it on every node, so no op adds or removes it ([The lookup](shared-database.md#the-lookup)). On a prototype a label of that name that stopped coming from the data gave a `RemoveLabel` after which no statement finds the node |

### Steps

1. `manifest.py`: `labels` and the keyword `abstract=True` on `NodeManifest`, `label` on the node builder, with `at`, and `node_labels` on `GraphRules`. `loader.py`: leave classes declared with `abstract=True` out of the manifests, load a module that holds only such classes, and refuse `label` or `labels` on one. Check `labels`, `node_labels` and each label name, and that a manifest sets one of `label` and `labels`. Read `labels` in `_has_a_label` and `_stands_for`. Without `GraphRules`, `abstract=True` is a `MANIFEST_LOAD_ERROR` that says to declare one.
2. The new engine module: the labels of a node are those of its matching manifests, those from `node.label` and the lookup label. `BAD_VALUE` for a bad name, and `UNLISTED_LABEL`, each at `at` or at the source alone.
3. Tests: each refusal in `test_manifest_loading.py`, and a label from the data that comes and goes as `AddLabel` and `RemoveLabel`.
4. `SPEC.md` §1, §2 and §2.4. `AGENTS.md` steps 5 and 6.

## Relationships

### Today

- `_resolve_edges` in `compile.py` reads one key from a field for each rule, so a field gives at most one edge per rule, from the file that holds the field to the target (`SPEC.md` §2.3). The gate of a rule is a module name: the target has to carry a label of a manifest of that module. Several targets are numbered fields with one rule each, and a relationship with data is a node per relationship (`AGENTS.md` step 5).
- An edge is a `(src, TYPE, dst)` triple in `Snapshot.edges` and has no properties, and `CreateEdge` is a `MERGE` on the bare pattern. `Snapshot` takes an edge whose end is no node, and `diff_snapshots` gives a `CreateEdge` for it, whose statement matches no row and reports nothing (#30).

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. A relationship is source key, type and target key, with properties, and statements of one relationship are joined | `node.refer(...)`, and `EdgeRule` with list fields, `incoming=True`, `key=` and `props_from=` | M to L | A second relationship of one type from one node to another |
| B. A node per relationship, as in 0.2.2 | A test that pins the shape, as option A of [Edge properties](data-model.md#edge-properties) has it | S | 36,407 more files and nodes for the data repository, and a second hop in every query |
| C. Relationships with a key of their own, option D of [Edge properties](data-model.md#edge-properties) | A file per relationship and a uniqueness constraint per type | L | A link without a file of its own. It is the only form with two relationships of one type between two nodes, which nothing in the data repository's records needs |

### Recommended

A. It takes over [References from a list](data-model.md#references-from-a-list) as its option B for a declared field, with the direction of its option C, and [Edge properties](data-model.md#edge-properties) as its options B and C. The engine keeps the source that gives a reference apart from the node the relationship starts at, so `incoming` costs no second code path. The prototype holds one relationship per source key, type and target key, with properties, and gave the data repository's own graph with its 36,407 relationships. In the example run the gates `Agencies`, `Label("Agency")` and `any_of(Label("Refuge"), Agencies)` gave the same graph. No manifest of the data repository uses `key=` or `props_from=`, which can wait for a user if the release has to get smaller. The rule of `Refuges` that gives `(refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow)` with `role` and `since`:

```python
edges = [
    EdgeRule(field="managers", key="agency", type="MANAGED_BY", target=Agencies,
             props_from=("role", "since"), on_missing="defer"),
]
```

| Part | Rule |
|---|---|
| `EdgeRule(field, type, target, on_missing="fail", *, incoming=False, key=None, props_from=())` | The arguments after the `*` go by keyword. A field that holds a list gives one reference per element, and under a rule without `key` each element is the key of a reference. `incoming=True`, on a rule and on `node.refer`, makes the relationship start at the other node |
| `key="agency"`, `props_from=("role", "since")` | For a list of mappings: `key` names the field of each element that holds the target, and `props_from` copies fields of the element to the relationship. A mapping names the property first: `props_from={"since": "member_since"}` copies the field `member_since` to the property `since`. A field that holds one mapping is read as a list of one. An element that is no mapping, or that lacks the key field, is `BAD_REFERENCE` at the element. A `props_from` field that an element lacks gives no property, and one that holds a null, a mapping or a list of mappings is `BAD_VALUE`. A field of an element that neither argument names is `UNREAD_FIELD`. Without `key=`, `props_from` copies top-level fields of the document, which stay node properties as well. The position in a list stays out of the properties: with it, one removed entry changes every entry behind it, 2,482 `SetEdgeProps` for one entry of a list of 5,483 on a prototype |
| `node.refer(type, key, *, target=None, props=None, on_missing="fail", incoming=False, at=None)` | The same statement from `project`, with the properties as a dict in `props`: `node.refer("MANAGED_BY", manager["agency"], target=Agencies, props={"role": manager["role"]}, on_missing="defer", at=f"managers[{number}]")` in a loop over `managers`. Everything after the key goes by keyword |
| A type and a key | A relationship type is a plain name, as a label is. The types of `EdgeRule`, `ParentEdge` and `relationship_types`, and the entries of `node_labels`, are checked when the manifests load, and a type from the data when `node.refer` is called, where a bad one is `BAD_VALUE` at `at`. A key is text that is not empty, or a whole number. Every other value is `BAD_REFERENCE` at its place, under `"fail"` and under `"defer"`: a null, an empty text, a fraction, a truth value, a mapping, a list in the place of one key, a control character, and white space at an end |
| `relationship_types = ("MANAGED_BY", "HAS_TRACK")` on `GraphRules` | Optional, and `None` by default, which allows every type. When it is set, an `EdgeRule` or a `ParentEdge` whose type the list leaves out is refused when the manifests load, with one message that names the rule. The `ParentEdge` of `nesting` is checked as a declared rule. So is the automatic one of a declaration without `nesting`, if the automatic relationship becomes the default ([Nesting](sources.md#nesting)), and its message names `nesting` and says to list the type or to set `nesting`. A relationship of another type from the data, through `node.refer` or a path reference of the default `project`, is `UNLISTED_TYPE` at its place, with the nearest listed type when one is close. It is for a graph whose types come from the data |
| One relationship per source key, type and target key | The node it starts at, its type and the node it ends at. Its properties are a dict of the same values as node properties. Given by one source or by two, from each end, or by a list and by nesting, it is one relationship with the properties joined. One property with two values is `EDGE_CONFLICT`, which names both places and both values, and a relationship with several such properties is one entry that lists each. The statements are joined and checked whether or not the target is missing, and every statement's gate is checked against the node at its other end |
| `on_missing` | Belongs to a statement and speaks about the key at its other end, so statements from the two ends never meet in it, and a `ParentEdge` has none, because its parent has a source. `"fail"` is `DANGLING_REF`, as in 0.2.2, and `"defer"` makes the reference pending ([Pending references](#pending-references)). Two statements of one relationship by one source have to agree: two policies there are `EDGE_CONFLICT` too |
| Gate | `target=` on `node.refer` and `EdgeRule`, and `parent=` on `ParentEdge` ([Nesting](sources.md#nesting)), in five forms. `target=Agencies`: a manifest class stands for all its labels, and the other node must carry every one. `target=Label("Track")`: one label, which serves a class that refers to itself and a class that is not at hand in the module. `target="agencies"`: a text names a manifest module, as in 0.2.2, and the other node must carry all labels of at least one manifest of that module, which for classes with one label is the rule of 0.2.2. A class declared with `abstract=True` is no manifest and does not count. `target=any_of(Refuges, Label("Forest"))` gives alternatives, and `target=None` accepts any node |
| A gate that cannot work | Refused when the manifests load. A text that names no module, as in 0.2.2: the message prints `Label("Track")` when a label of that name exists. A text that names a module without a manifest. A `Label` whose name no manifest declares and `node_labels` does not list, with the nearest label when one is close, so a label that only `node.label` gives is listed in `node_labels` before a gate names it. A class declared with `abstract=True`, which has no labels. A tuple: the message names `any_of`, because a tuple of labels means all of them in `labels` |
| In a plan | `CreateEdge(src_key, type, dst_key, props={})` and the new `SetEdgeProps(src_key, type, dst_key, set, unset)`. They print as `+ (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow) props: role, since` and `~ (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow) set: role; unset: since`, under `Phase 3 — create edges / set edge props:` |
| The four parts that [Edge properties](data-model.md#edge-properties) left to settle | Every plan of which either side declares `GraphRules` is of format 2, with or without relationship properties, where that page writes format 2 only for a plan that carries them ([Plan format 2](engine.md#plan-format-2)). graphstage's mark on its relationships comes with a declared lookup ([Ownership](shared-database.md#ownership)), and in a graph without a lookup `CreateEdge` is a `MERGE` on the bare pattern with `SET r = $props`. A mapping is read where an `EdgeRule` with `key=` or a `project` reads it. `SetEdgeProps` runs in the third phase, with the relationship creates, where that page names the second |
| Shown, and only designed | An adapter gave the example run `Label`, `any_of`, `key=` and `props_from=`, which the prototype lacks. It also lacks a text as a gate, so no random run covers one. Designed and in no run: `relationship_types` with `UNLISTED_TYPE`, and two statements by one source that differ in `on_missing`, where the prototype lets the first decide. The apply of the first release is designed and not built: `CreateEdge` with properties and `SetEdgeProps` in the `(:_Staged {_key})` form of 0.2.2, each with a row count. On Neo4j 5.26.35 Community with driver 6.4.1 the data repository ran the texts of this form beside those of 0.2.2 in 280 small cases: 2 differ, both as wanted, where the `CreateEdge` of format 2 also sets the properties of a relationship that is there. `SetEdgeProps` of this form was planned in eight set-ups, with a hint for each end and without one, and got the same plan. No apply has sent the two statements |

### Steps

1. `manifest.py`: on `EdgeRule` a list field, `incoming`, `key`, `props_from` and the forms of a gate. `Label` and `any_of`. `refer` on the node builder, and `relationship_types` on `GraphRules`. `loader.py`: the refusals of a gate, the check of each relationship type, and with `relationship_types` set the refusal of an `EdgeRule` or a `ParentEdge` whose type the list leaves out. Without `GraphRules`, a class, `Label` or `any_of` as a gate and `incoming=True`, `key=` or `props_from=` on an `EdgeRule` are a `MANIFEST_LOAD_ERROR`: under the compilers of 0.2.2 such a rule would give its relationship in the other direction, or without its properties.
2. The new engine module: the gate and `on_missing` of each statement, statements joined by identity, `EDGE_CONFLICT`, `BAD_REFERENCE` and `UNLISTED_TYPE`.
3. `model.py`: `edge_props` beside `edges`, which stays a set of triples, with `Snapshot(nodes, edges)` still a valid call and equality that counts the properties of each edge, by type as for nodes. For every repository, `Snapshot` refuses an edge whose end is no node, and `diff_snapshots` in `compile.py` refuses one in `new`, each with a `ValueError` that names the edge (#30).
4. `ops.py`: `props` on `CreateEdge`, last and empty by default, `SetEdgeProps`, and new functions that apply ops to a snapshot and that compare two snapshots, with relationship properties. `apply_changeset` and `diff_snapshots` of 0.2.2 stay in `compile.py` for plans of format 1 until that module goes. `order.py`: `SetEdgeProps` in the third phase. `emit.py`: the two statements in the `(:_Staged {_key})` form of 0.2.2, each with a row count. `db.py`: an apply that stops when one of the two wrote no row. `plan.py`: the two printed lines and the third phase title. `__init__.py`: `Label`, `any_of` and `SetEdgeProps`.
5. Tests: each gain of `EdgeRule` and each form of a gate, joined statements and both conflicts, the new op and an edge without an end in `test_op_rules.py`, the new op also in `test_ir_and_ordering.py`, `test_emit.py` and `test_apply_neo4j.py`, and a new random test of the invariant with relationship properties.
6. `SPEC.md` §1, §1.1, §2.3, §3.6, §4 to §7 and §11. `AGENTS.md` steps 5 and 6 and "Limits".

## Pending references

### Today

- `EdgeRule.on_missing` is `"fail"` or `"defer"`. A reference with no target, or with a target that lacks the label of the rule, is a `DANGLING_REF` under `"fail"`. Under `"defer"` every plan lists it as pending, and the commit that adds the target creates the edge.
- A pending reference is a `PendingEdge(src_key, type, dst_key_ref)` in the changeset, printed under `Pending obligations (visible, not applied):` with `[unresolved]`. It holds no place and no reason.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `on_missing="fail"` only | Every target needs a file | | A refuge that names an agency known only by its id cannot be loaded until someone writes a file for the agency |
| B. `on_missing="defer"`, with the pending references as data of the plan and of the compile | No relationship until the target arrives. `Plan.pending` and `Compiled.pending` list each relationship once, with its two ends, its type, the end that is missing, its properties, the place of each statement and the reason | S to M | The relationship is in no query result until the key has a source |
| C. A stub node for the key ([Stubs](stubs.md#stubs)) | A node stands for the key, and the relationship is written to it | | The larger form, which waits for a user. It costs a stub label, three more ops and a sixth phase, and eight rules for another writer in place of six |

### Recommended

B. graphstage writes nothing for a key it has no source for, so no node of its own stands for something that another program may know better. The list is a function of the commit, so the ledger keeps no copy. The prototype gives a pending reference and no node under `"defer"`, the relationship in the move that brings the source, and a pending reference again in the move that takes the source away. In the example run the commit that names `agency-tamberly-lands` as a second manager gave this plan, and the commit that gave the id a file one `CreateNode` and one `CreateEdge` with `role`:

```
Plan: a293320 -> 42f971b
  (no state changes)
Pending obligations (visible, not applied):
  ? (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands)  [unresolved]
Summary: 0 op(s), 1 pending, 0 new name(s), 0 warning(s), 0 error(s)
```

| Part | Rule |
|---|---|
| `on_missing="defer"` | On `EdgeRule` and on `node.refer`. A reference whose key no source has is pending, as in 0.2.2, and so is one whose target fails the gate. graphstage writes nothing for it. A misspelled key under `"defer"` reads as a reference that waits: the plan deletes the relationship that the field gave before and lists the reference as pending, with no message. `"fail"` is the policy for a reference whose target has a source |
| `Plan.pending`, `Compiled.pending` | The pending references of the to side of a plan, and of a tree, one entry per relationship. An entry holds `src_key`, `type` and `dst_key_ref`, the two ends as the relationship would run, under the names of 0.2.2's `PendingEdge`. `missing` is `"src"` or `"dst"`: the end that has no node, or whose node fails the gate. `props` is joined over the statements that give the relationship, and `places` holds the path and the place of each statement. `reason` is `"no_source"` for a key that no source has, and `"gate"` for a key whose node fails the gate, with the gate's text in `gate`. A statement under `"defer"` whose gate fails while another statement gives the relationship adds no property and is listed with the reason `"gate"`: its entry has no further field, its printed line keeps its form, and `Compiled.edges` holds the relationship |
| A function of the commit | The ledger holds no copy: after a restart `compiler.compile(ledger.applied_ref).pending` gives the list again. Every plan without an error lists the pending references of its to side, and the plan of the commit that brings a source for the key creates the relationship. A mark on the references that a plan's range opened, and a hint of the nearest key, are options A to C of [Pending references](identity.md#pending-references), which stay as they are: a plan has the pending lists of both its sides at hand, so the mark costs one comparison once the owner has decided how a range counts. In a shared database another writer may know the key and write a relationship of its own for a pending reference whose key has no source, under its mark ([Ownership](shared-database.md#ownership)) |
| The source of a node is deleted while references remain | A remaining reference under `"fail"` is its own `DANGLING_REF` under either delete policy, and no `BLOCKED_DELETE` shows beside it. With the remaining references under `"defer"`, `on_delete="block"` refuses the delete with `BLOCKED_DELETE`, as in 0.2.2, and under `"cascade"` the node goes and each reference is pending |
| In the printed plan | Under the heading of 0.2.2, a line for each relationship with its two ends in the relationship's direction. A key without a source prints as in 0.2.2, and a target that fails the gate as `? (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow)  [agency-fernhollow is no Refuge]`. A gate reads as its labels: `Agency` for a gate by the class `Agencies`, the alternatives of `any_of` joined with `or`, and the labels of one alternative with `:` |
| Shown, and only designed | An adapter gave the example run the reason of each pending reference and the pending reference for a target that fails its gate, where the prototype reports `DANGLING_REF`. A wider check of that adapter ran 79,402 moves between 37 commits under 58 variants of the rules with 0 failures. The direction, the properties and the place of a pending reference as data are designed and in no run |

### Steps

1. `ops.py`: the fields that a pending entry gains beside those of `PendingEdge`. `plan.py`: `pending` as data on `Plan` and in the plan file, and the reason in the printed line. The new engine module: `Compiled.pending`, with the statements of a relationship joined before its target is looked up, the end that is missing, and the reason of each entry.
2. Tests: a reference that waits over several plans, the commit that brings its source, a target that fails the gate alone and beside a statement that passes, both delete policies with both values of `on_missing` in `test_delete_policy.py`, and the same list from a new process.
3. `SPEC.md` §1.1, §1.2, §3.5 and §4. `AGENTS.md` steps 5, 8 and 10.

## Problems in one run

### Today

- Errors arrive in two rounds, and the second is reported once the first is clear (`SPEC.md` §3.4, `AGENTS.md` step 8): problems with a manifest or a file, then `DANGLING_REF` and `BLOCKED_DELETE`, which a range that edits a manifest gets one kind at a time, with `REIDENTIFICATION_UNSUPPORTED` between them. A manifest that does not load, and manifest code that raises on a file, end the compile and are reported alone, and `file_props` stops at the first field of a file that fails. Each round costs a commit and a compile.
- An error holds a code, a subject and a text (`CompileError` in `ops.py`). Every top-level field becomes a property, so a misspelled field is a property under its misspelled name, with no message.
- `gse plan` from a commit that does not compile prints no plan: it stops with `<ref> does not compile, so there is no state to plan from`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Every problem of every source and reference in one run, each with code, file, place, message and key, and one entry per mistake | The compile carries on past a source that has a problem, and resolves the references of the others | M, with E | |
| B. Rounds, as in 0.2.2 | Nothing | | Each round is a commit and a compile |
| C. No check for a field that no rule read | Nothing | | Under a manifest with code, a misspelled `opend` loses its value in silence |
| D. `UNREAD_FIELD` for top-level fields | The check of the prototype | | A misspelled key of a nested mapping, or inside a list entry, still passes |
| E. `UNREAD_FIELD` at every depth, with `ignore_fields` taking places such as `sources[].url` | A document that records its reads at every depth | | |

### Recommended

A with E. An import of thousands of records with forty mistakes takes one compile to list them. On the data repository's 31,466 records a compile from nothing with the check at every depth took 14.6 and 14.8 s of processor time, against 12.5 and 13.5 s for the top level alone. The graph was equal byte for byte, and the check found one field that its folder manifests never read. With the rule for a source that has another problem, all 22 mistakes of its sample that a rule of the design covers gave exactly the wanted text. A prototype without these rules gave a message for 37 of 89 mistakes of a manifest author and of a data editor. Each of the other 52 has a rule in the design, is listed in the plan's `names`, `unused` or `pending`, or is left to the manifest: three joins inside a document, and a text that is no date.

| Part | Rule |
|---|---|
| A problem | Code, file, place, message, and the source's key when known. Two problems of one side are the same problem, and are listed once, when code, file, place and message are equal, so two that differ in the message alone are both reported. The line is no part of the place: it is found by reading the one file again when the problem is printed, so an edit above it leaves the problem the same. `at` is resolved to the file through the part that gave the top-level field. A place that the document lacks resolves to the longest part of it that exists, which is the top of the document for a `node.set` without `at` whose name is no field of it. For the top of a folder source's document the file is the marker |
| An entry of `errors` or `warnings` | Keeps `code`, `subject` and `detail` of 0.2.2: `subject` and `detail` are the two halves of the printed line, and `detail` is the message. It adds `file`, `place`, `key`, `side`, `rule`, `count` and `places`, the first 1,000 of them as `(path, place)`, so that 30,000 files with one mistake are one entry. `side` is `"from"`, `"to"` or `"step"`: the side whose compile gave the problem, and the step for a problem that compares the two sides. A record of a `Compiled` that is part of no plan has no `side`. `rule` is the line of the manifest that gave the problem, as `manifests/<file>.py:<line>`, and `None` for a problem that no rule gave. `changeset` stays as in 0.2.2 and holds the entries of `errors`, `warnings` and `pending` in the same shape |
| A read | A lookup of a name (`[]`, `.get`, `in`), which counts whether or not the name is there, and a walk of a mapping (a loop, `keys()`, `values()`, `items()`, `**`, `dict()`), which reads all its names, so a manifest that loops over the whole document gets no `UNREAD_FIELD`. `json.dumps`, `str()`, `repr()`, a format, `copy.deepcopy` and a comparison of a mapping or a list read everything below it. `len()` reads nothing, and neither does a comparison that the type or the length decides. A read through an unbound call such as `dict.get(d, name)` is not counted. A place leaves the position in a list out: a name that a rule read in one entry counts as read in every entry. A read counts when a manifest that matches the source made it, in `matches`, `identity`, `project`, an `edges` rule, `parent_required` or the `props` function of a `ParentEdge` |
| `UNREAD_FIELD` and `ignore_fields = ("sources[].url",)` | `ignore_fields` names what is left out on purpose, as places, and a place covers everything below it: `"sources"` covers `sources[].url`. The outermost unread place is reported alone. `UNREAD_FIELD` is reported for a source whose rules ran to the end: after a rule raised, none is reported. In a source that has another problem of any code, an unread field is reported at the top level alone, because a rule that returns early leaves the rest of its mapping unread. A mapping that gets `BAD_VALUE` under the default `project` gets that one code |
| Stages that remain | Three, where 0.2.2 has two rounds. A manifest that does not load stops the run before any source is read, with every load error of every module but those that fail on the import of a failed one, where 0.2.2 reports them one at a time, or with the first alone when no module that ran holds the declaration. Then every problem of every source and reference of both sides. `RULES_DROPPED` ([How it arrives](sources.md#how-it-arrives)) and `LOOKUP_CHANGED` ([The lookup](shared-database.md#the-lookup)) compare the declarations of the two sides and are listed with the second stage, `LOOKUP_CHANGED` only when the from side compiles, since it asks whether that graph holds a node. Then the errors of a step, once both sides compile: `BLOCKED_DELETE` and `REIDENTIFICATION_UNSUPPORTED`, beside the warning `REIDENTIFICATION`. `BLOCKED_DELETE` is not worked out for a source that `REIDENTIFICATION_UNSUPPORTED` names |
| A plan with an error | Lists its errors alone: no ops, no `New names:`, no `Unused:`, no `Ignored paths:`, no pending references and no warnings, where 0.2.2 keeps the warnings and the pending references beside `BLOCKED_DELETE`, and beside `DANGLING_REF` in a range that edits no manifest. Those of the commit that a refused plan leads to show in the plan after the fix. The summary counts what the plan lists, and the exit status is 2. The errors of the from side print under a heading of their own, `Errors of the from side (plan is UNAPPLIABLE):`, before those of the to side under `Errors (plan is UNAPPLIABLE):`. A plan from a commit to itself lists its errors once, under the second heading, and counts them once, so `gse plan HEAD HEAD` stays the compile check of `AGENTS.md` |
| `new` and `Plan.new_errors` | Each entry of `errors` carries `new` beside `side`, in a `Plan` and in a plan file: an error of the from side has `new` false, and an error of the to side or of the step has `new` true when the from side lacks it. `new_errors` holds the entries with `new` true. The plan file has no top-level name for the list, and a plan read with `read_plan` gives it from the `new` of its entries. For this comparison two errors are the same when code, place and message are equal and their files belong to one pair of sources ([One engine](engine.md#one-engine)), or are one path for a file of no source. It runs over all places, before an entry is cut to its first 1,000. A check of a branch against `main` refuses a pull request for these, and a branch that renames a folder brings none of the old errors inside it as new |
| Shown, and only designed | The prototype checks top-level fields, and an adapter gave the example run the check below the top, the second half of the message and the two error headings, which are in no engine. One entry per mistake ([One mistake, one message](sources.md#one-mistake-one-message)) is designed and in no engine: the adapter made it for three edits of that run, and a stand-in of the data repository gave one entry for a missing required field in nine of nine cases. Designed and in no run: the side of an error as data, and `Plan.new_errors` |

| Code of a source or a reference | Raised when | Points at | Since |
|---|---|---|---|
| `MISSING_FIELD` | A rule, `matches` and `parent_required` included, reads a name with `[...]` that a mapping of the document lacks. No list of required fields is declared: `record["name"]` says it, and a misspelled field that a rule looks for with `.get` or `in` is `UNREAD_FIELD` | The file and the place of a close name that no rule asked for, with the rule's line second, or else the mapping that lacks the name ([One mistake, one message](sources.md#one-mistake-one-message)) | First |
| `UNREAD_FIELD` | No rule of any matching manifest read a field, and `ignore_fields` does not name it, at every depth: a top-level field, a key of a nested mapping, a key of a mapping in a list. When a rule looked for a close name and did not find it, the message has both halves: `managers[0].rol is read by no rule. A rule looked for role and did not find it.` | The file and the outermost unread place | First |
| `RULE_ERROR` | A rule or a function that a rule names raised, or wrote to the document. A `matches` or a `parent_required` returned another value than `True` or `False`, a `props` function returned no mapping, or a call of the node builder got an argument that it does not take. 0.2.2 gives `MANIFEST_LOAD_ERROR` for a rule that raises and for such a `matches` | The source, or the candidate that `matches` ran for, the line of the manifest and the last field read | First |
| `BAD_VALUE` | A value cannot be stored: a mapping or a list of mappings that no rule takes, an empty list, a list of several types, a list in a list, a null, a number that is not finite or outside 64 bits, a value of another Python type. A property name that is empty or holds a backtick or a control character. A relationship type or a label from the data that is no plain name. A value of the identity field that cannot be a key, which leaves the source without one: a fraction, a truth value or another such value, white space at an end, a control character, or more than 4,000 bytes in UTF-8. A `flatten` field that is no mapping, a path reference from a field whose name is no plain name, and a field with the lookup property's name and another value than the key | The file and the place | First |
| `BAD_REFERENCE` | The key of a reference is neither text that is not empty nor a whole number. Under a rule with `key=`, an element that is no mapping or that lacks the key field | The file and the place | First |
| `PROPERTY_CONFLICT`, `EDGE_CONFLICT` | One property gets two different values: from two places of one `project`, from two manifests, or from two flattened fields. One relationship gets two values for one property, or two policies from one source, whether or not the target is missing | Both places, with both values of each property that differs, or both policies | First |
| `RESERVED_NAME` | A manifest sets `_key`, a name of `others.properties`, or on a relationship `_staged` or the other writers' mark. A top-level field `_key` under the default `project` | The file and the place | First |
| `UNLISTED_TYPE`, `UNLISTED_LABEL` | A relationship type from the data outside `relationship_types`, from `node.refer` or from a path reference: a rule that declares such a type is refused when the manifests load. A label from `node.label` that neither `node_labels` lists nor a manifest declares. Each where its list is set | The place, with the nearest listed name when one is close | First |
| `REFUSED`, or a code of the manifest's own | `node.problem(message, at=..., code=...)` | The file and the place | First |
| `DANGLING_REF` | A reference under `on_missing="fail"` whose key no source has, or whose target fails the gate: `x DANGLING_REF refuges/quillbrook-preserve: managers[0]: no source has the key agency-fernhollow` | The source that refers, and the place | 0.2.2 |
| `BLOCKED_DELETE`, `REIDENTIFICATION_UNSUPPORTED` | A step deletes a node under `on_delete="block"` that a remaining reference names. The message says why the node goes: its source is deleted, or its source keeps its path and `now gives the key <new key>`, which 0.2.2 says in a `REIDENTIFICATION` warning beside the error. A renamed source that is keyed by its path and still referred to gets the first wording, since for such a source a rename is a delete and a create. A change of the rules gives a source another key ([One engine](engine.md#one-engine)) | The source of the deleted node and those that refer to it. The source and the manifest | 0.2.2 |
| `MISSING_IDENTITY_FIELD`, `NO_IDENTITY`, `IDENTITY_CONFLICT`, `DUPLICATE_KEY` | The identity field is absent, holds a null, or holds text that is empty or white space alone, and the source then has no key. No matching manifest keys a folder source. Two manifests that match one source give different keys. Two sources have one key ([Folder nodes](sources.md#folder-nodes)) | The file, the folder, the source, and both sources | 0.2.2, and `NO_IDENTITY` first |
| `PARSE_ERROR`, `EMPTY_FILE`, `NAME_COLLISION` | A data file that no pattern covers and no layout ignores cannot be read, holds a value that the reader refuses, or has a top level that is no mapping and is no part with `into`. A marker, or another data file that the compile reads, holds nothing. Two names in one folder are equal when letter case is ignored ([The reader](sources.md#the-reader), [Smaller checks](sources.md#smaller-checks)). Three cases of `PARSE_ERROR` in 0.2.2 have another code: a null, a mapping or a list that cannot be stored and an empty field name are `BAD_VALUE`, and a top-level field `_key` under the default `project` is `RESERVED_NAME` | The file, with each refused value and its line. The file. The folder and both names | `PARSE_ERROR` 0.2.2, for every data file from the first release, the others first |
| `MISSING_MARKER`, `MARKER_CONFLICT`, `MISSING_PART`, `EMPTY_PART`, `PART_CONFLICT` | A folder other than the root directly holds no marker, and holds a file whose name is a marker in other letter case, with another data ending or with something appended, or a data file whose name layouts give to a part or to an ignored file and none gives to a marker. The manifests that match one folder name different markers. A part that is not optional is absent. A part is present and holds nothing. The marker and a part, or two parts, give one top-level field ([Folder nodes](sources.md#folder-nodes), [One mistake, one message](sources.md#one-mistake-one-message)) | The folder, and for the last two the file and both files | First |
| `UNCLAIMED_FILE`, `PATTERN_CONFLICT` | A data file that no manifest claims and no pattern covers. A data file directly in a node folder that no piece of the layout names, also one whose name is a layout name in other letter case or with something appended. A marker that every manifest of it declined, or that lies in the root. A pattern of `ignore_paths` covers a file whose name the layout of its node folder gives to a part or to an ignored file ([Unclaimed data files](sources.md#unclaimed-data-files)) | The file, and for the second the file and the pattern | First |
| `NEEDS_PARENT`, `NO_RULE_FOR_PARENT` | A source whose manifest requires a parent has none. A nested source whose manifest declares parent rules, a parent that passes none, and no `node.refer` to the parent, or under `nesting = "fail"` a nested pair that no rule names ([Nesting](sources.md#nesting)) | The source, and the parent's marker | First |

### Steps

1. The new reader module: the document that cannot be changed and that records each read, and each name that was asked for and absent, at every depth.
2. The new engine module: the problems of a source kept in its facts, and resolution carried on past a source that has one. The unread places of each source whose rules ran to the end, less what `ignore_fields` covers. `at` resolved to a file. The errors of a step once both sides compile, and `new` from a comparison of the errors of the two sides. Each new code is a text on a `CompileError` or a `CompileWarning` of `ops.py`, written where the engine reports it.
3. `ops.py` and `plan.py`: the fields that an error and a warning record gain, `new_errors`, the heading for the errors of the from side, a plan with an error that lists its errors alone, and the line read from the file when a problem is printed. `__main__.py`: `gse plan` prints the plan from a commit that does not compile, with exit status 2.
4. Tests: a commit with a broken file and a dangling reference in another reports both. A misspelled field at each depth, `ignore_fields` by place, and a source whose rule raised or reported a problem. A plan from a commit that does not compile, and a branch that renames a folder with an old error inside it. `test_error_sets.py` stays for a repository without `GraphRules`.
5. `SPEC.md` §3.4 and §4. `AGENTS.md` step 8 and "Errors".

## What a plan says about names

### Today

- `_resolve_edges` passes over a rule whose field a file lacks, so a misspelled field of an `EdgeRule`, in the manifest or in a file, gives no edge and no message (`AGENTS.md` step 6). A string shaped like the path of a data file that names no file stays a property, with no report (`AGENTS.md` step 7).
- The printed plan lists the property names of each op and ends with `Summary: 1 op(s), 0 pending, 0 warning(s), 0 error(s)`, and the warnings are `REIDENTIFICATION` and `NO_MANIFESTS`. A label, a relationship type or a property name that is new to the graph looks like every other.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Any name a rule gives is taken, as in 0.2.2 | Nothing | | `HAS_TRAK` in a record is a relationship of a new type, `node.label("Seasonl")` a new label and `node.set("opend", ...)` a new property, each with no message |
| B. The plan lists every label, relationship type and property name that enters or leaves the graph, with counts, and the rules that gave nothing | `Plan.names` and `Plan.unused`, read from counts that the engine keeps | S to M | A new name is listed and still taken |
| C. B, and optional closed lists on the declaration | `relationship_types = (...)` and `node_labels = (...)`: another name is then an error | With B | |
| D. Declared property types per manifest | `properties = {"name": str}` | | Left out: the warning `MIXED_TYPES` covers `name: 66` among text names, and a declared form can come with field tables |

### Recommended

B, with the closed lists of C for a graph whose types or labels come from the data ([Relationships](#relationships), [Labels and base classes](#labels-and-base-classes)). On a first load `names` is the vocabulary of the graph, to read once: 20 names in the first load of the example run. After an edit it is where a misspelled field shows that no rule reads by name. In the example run `opened` misspelled as `opend` was refused with `UNREAD_FIELD` under `Refuges` written in code, and under the declared form gave:

```
Plan: a293320 -> d51f5b4
Phase 2 — set props / flip labels:
  ~ (refuge-quillbrook) set: opend; unset: opened
New names:
  property opend: 1 node(s)
Summary: 1 op(s), 0 pending, 1 new name(s), 0 warning(s), 0 error(s)
```

| In a plan | Holds or prints |
|---|---|
| `names` | Every label, relationship type, property name of a node and property name of a relationship that the to side has and the from side lacks (`names.new`), and those that only the from side has (`names.gone`), each with the number of nodes or relationships. The summary line counts the new ones. `New names:` has a line for each new name: `label Agency: 1 node(s)`, `relationship type MANAGED_BY: 1 relationship(s)`, `property tags: 1 node(s)`, `relationship property role: 1 relationship(s)` |
| `unused` | What gave nothing at the to side: a manifest with no source, an `EdgeRule` whose field no source holds, a `ParentEdge` that never applied, a `Part` or `Ignored` name found in no folder, an ignore pattern or an ignored field that covers nothing, and each text of a default `project` that ends in a data ending and is the path of no source. The list is no warning, since rules are written ahead of the data, where [Smaller gaps](data-model.md#smaller-gaps) proposes a warning for such a text. `Unused:` has a line for each entry that the from side lacked |
| `ignored` | For each pattern of `ignore_paths`, the number of files that it covers at the to side ([Unclaimed data files](sources.md#unclaimed-data-files)). `Ignored paths:` has a line for each pattern whose number of files changed: `lookups/**: 2 file(s)`. A plan from nothing prints every entry of both lists, and the summary counts neither |
| `MIXED_TYPES`, a warning | A property holds values of several types among nodes whose manifests declare the same set of labels, and a node that the plan creates or changes holds one of the rarer types. It carries the count per type at the to side and the first such key, so a first load lists every case, and a later plan the ones it adds. The declared set is the labels that the matching manifests of a source declare, without those from `node.label`, so a label that every node carries joins no kinds, and a label from the data splits none. A type is rarer when another type of that property has more nodes in the set, and with equal numbers no type is. A whole number and a fraction are one type, and a list is a type per kind of element. `name: 66` among text names is the usual cause |
| The other warnings | `REIDENTIFICATION`: a source keeps its path and changes its key, as in 0.2.2. `PARENT_CHANGED`: a source whose key stands on both sides gets another parent, or none, where nesting gives or gave it a relationship or a rule read `ctx.parent` ([Nesting](sources.md#nesting)), printed as `! PARENT_CHANGED refuges/fernmoor-reservation/tracks/otter-loop: track-otter-loop was under refuge-quillbrook and is under refuge-fernmoor`. A source that loses its parent ends in `and has no parent now`, and one that gets its first reads `had no parent and is under refuge-quillbrook`. A plan from the graph has no from tree, so it carries neither `REIDENTIFICATION` nor `PARENT_CHANGED`. `RULES_DIFFER`: the to side was compiled under `rules_from`, and its own manifests differ ([Rules and the compile version](engine.md#rules-and-the-compile-version)). `NO_MANIFESTS`: the to side has neither data files nor manifests, as in 0.2.2, or the from side is a commit with data files and no manifest, for which 0.2.2 has no warning. Either compiles to the empty graph, and a to side with data files and no manifest is the error of that name ([How it arrives](sources.md#how-it-arrives)) |
| `created`, `deleted`, `changed` | The keys of the plan's `CreateNode` ops, those of its `DeleteNode` ops, and every other key that an op names: a node whose properties or labels change, and both ends of a relationship that is created, deleted or changed. The three share no key. In a shared database the load made way under the keys of `created`, and the other writers' marked relationships went with the nodes of `deleted` ([Making way](shared-database.md#making-way)). The lists describe one plan. Over several loads a caller joins the lists of the applied plans in the order applied, since a node that one load deleted and the next created again is in no list of a plan over the whole range, and it has lost what another writer put on it |
| `touched` | Every key with a change in a file of its source, ignored files and pure moves included, with the source's path before and after, from a diff of the two trees ([Compile as a call](engine.md#compile-as-a-call)). A deleted source has no path after and a created one none before, a source that keeps its path and changes its key is two entries, and a source without a key at the to side stands under the key of its from side. A plan with an error has no ops and still has `touched`, and a plan from the graph has an empty one |
| The printed plan | In the order of 0.2.2: the ops by phase, or `(no state changes)`, then `New names:`, `Unused:` and `Ignored paths:`, each left out when empty, the pending references, the warnings, the errors, and the summary as the last line, so that the `tail` of `AGENTS.md` step 8 still shows it. The summary line counts what a reader has to look at, and moved sources are in `touched` alone. `Plan.summary()` gives the counts as data, with totals, `Plan.entries()` the readable plan, and `Plan.is_empty` is true for a plan without ops and without errors, whatever it lists as pending, as warnings or as names |
| Shown, and only designed | The script of the example run made the printed plan, the count of new names and the section `New names:` from the graph before and the graph after, and the warnings from the facts before and after: the prototype has no list of a plan and gives no warning. Designed and in no run: the lists as fields of `Plan`, `unused`, `ignored`, the names that a plan removes, `MIXED_TYPES`, and the sections `Unused:` and `Ignored paths:` |

### Steps

1. The new engine module: the counts of each compiled graph, which are nodes per label, relationships per type, nodes per property name, nodes per property name and value type under each declared set of labels, relationships per property name, sources per manifest, uses per rule, per layout name and per ignored field, and files per ignore pattern. A plan reads `names`, `unused`, `ignored` and `MIXED_TYPES` from the counts of its two sides.
2. `plan.py`: `names`, `unused`, `ignored` and `touched` on `Plan` and in the plan file, `created`, `changed` and `deleted` worked out from the ops, and `is_empty`, `summary()` and `entries()`. In `render_plan` the three sections before the pending references and the longer summary line. A plan of format 1 prints as today.
3. Tests: the printed forms in `test_rendering.py`, golden plans of format 2 beside those of format 1 in `test_plan_cli.py`, each kind of entry in `unused`, a name that comes and one that goes, and `MIXED_TYPES` in a first load and in a later plan.
4. `SPEC.md` §4 and §10. `AGENTS.md` step 8 and "What passes without an error".

## `gse show`

### Today

- `gse` has `plan`, `apply`, `apply --init` and `--version`, and none prints what one file became: the printed plan gives the labels of a new node and the names of its properties without their values, and `materialize` returns a `Snapshot` by key, which does not say which file gave a key or a value.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today: a first-load plan, or the snapshot of `materialize`, searched for the key | Nothing | | What one source became, in one place, and where each value came from |
| B. `gse show <path or key> [<ref>]` and `compiled.show(key_or_path)` | One command and one call | S | The path beside the key in the printed plan: `gse show <key>` prints it for one source |

### Recommended

B. It is what a person needs first after an edit, and it gives the path for a key that is a hash, which tells a reader of a plan nothing. It is designed, with its tracing, and no run covers it.

```
gse show <path or key> [<ref>]
compiled.show(key_or_path)
```

| Part | Rule |
|---|---|
| `gse show <path or key> [<ref>]` | Prints what a source became, one entry per source: two for a key that two sources have, and one, by its path, for a source without a key. A `<ref>` that is left out is `HEAD`, and `--repo` names the repository, as for every command that compiles. The exit status is 0 on success and 2 for a failure, as for every command ([Commands](loading.md#commands)). In the first release it also takes a commit that declares `lookup` or `others`, which that release compiles and does not load |
| An entry, and `compiled.show(key_or_path)` | An entry holds `path`, `key`, `labels`, `properties` (each property with the file and the place that gave it), `outgoing` and `incoming` (its relationships in both directions), `pending` (its pending references) and `problems`. The source is evaluated again with tracing, because the facts of a source do not hold where a value came from. `compiled.show(key_or_path)` returns the entries as data, where `compiled` is the result of `compiler.compile(tree_ish)` ([Compile as a call](engine.md#compile-as-a-call)) |

### Steps

1. The new engine module: `show(key_or_path)` on `Compiled`, which finds the sources of a key or of a path, evaluates each again with tracing, and adds its relationships in both directions, its pending references and its problems. `__main__.py`: `gse show`, which compiles the commit and prints the entries.
2. Tests: a folder source with two parts shows the file and the place of each property, a relationship in each direction, a pending reference and a problem. A key that two sources have gives two entries, and a source without a key one, by its path.
3. `SPEC.md` §10. `AGENTS.md` steps 8 and 10.
