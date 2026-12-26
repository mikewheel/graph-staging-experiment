# Data model

| Feature | Recommended | Size |
|---|---|---|
| [Declarations in place of code](#declarations-in-place-of-code) | Eight small declarations that replace common `project` methods | S to M |
| [Several nodes from one file](#several-nodes-from-one-file) | A node for each value of a list | M |
| [Several relationships of one type](#several-relationships-of-one-type) | A name for each relationship, taken from the entry that gives it | L |
| [Pending references](#pending-references) | Mark those that a plan opens, and let a job fail on them | S |
| [Changing a key](#changing-a-key) | An op that renames a node in place, switched on for each manifest | M to L |
| [A schema of the graph](#a-schema-of-the-graph) | The ends of each relationship type | S |
| [Smaller gaps](#smaller-gaps) | Four fixes | S each |

## Declarations in place of code

Some kinds of data need a `project` method, a script or another shape of the data. `TODO.md` lists them. Three in full:

### Today

**A place in a list.** The order of the stops of a walk is data:

```yaml
# walks/harbour-loop.yaml
id: walk-harbour-loop
stops: [refuge-quillbrook, refuge-fernhollow]
```

```
(walk-harbour-loop)-[CALLS_AT {position: 1}]->(refuge-quillbrook)
(walk-harbour-loop)-[CALLS_AT {position: 2}]->(refuge-fernhollow)
```

```python
def project(self, ctx, node):
    super().project(ctx, node)

    for number, key in enumerate(ctx.data()["stops"], start=1):
        node.refer("CALLS_AT", key, props={"position": number}, at=f"stops[{number - 1}]")
```

**A label from a value.**

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
kind: wetland
```

```
(refuge-quillbrook :Refuge:Wetland)
```

```python
def project(self, ctx, node):
    super().project(ctx, node)
    node.label(ctx.data()["kind"].capitalize(), at="kind")
```

A manifest for each label, with `matches` on the value, does the same without `project` and takes a class for each value.

**A key two levels down.**

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
contact:
  office:
    agency: agency-tamberly-lands
```

```
(refuge-quillbrook)-[CONTACT]->(agency-tamberly-lands)
```

```python
def project(self, ctx, node):
    super().project(ctx, node)
    node.refer("CONTACT", ctx.data()["contact"]["office"]["agency"], at="contact.office.agency")
```

A key one level down has a declaration: `flatten = ("contact",)` with `EdgeRule("contact", "CONTACT", key_from="agency")` reads `contact.agency`.

### Options

| Option | The three examples | Size | Leaves open |
|---|---|---|---|
| A. As today | A `project` method of three to five lines each | | The method is written again in each manifest, or kept in a shared base class |
| B. An argument for each | `EdgeRule("stops", "CALLS_AT", position_as="position")`<br>`labels_from = {"kind": {"wetland": "Wetland", "grassland": "Grassland"}}`<br>`EdgeRule("contact.office.agency", "CONTACT")` | S for each, M for the last | Rules with a condition or a calculation stay in `project` |
| C. A function in place of an argument | `EdgeRule("stops", "CALLS_AT", props=lambda entry, number: {"position": number})` | S | It is code again, and a mistake in it has no place in the record |

### Recommended

B, one argument at a time, the ones that also find mistakes first.

| Argument | Rule |
|---|---|
| `required_fields` | Names of fields. A record without one is a `MISSING_FIELD` error, also when `project` never reads the field |
| `labels_from` | A mapping from field to a mapping from value to label. A value that the mapping lacks is an error, so a misspelled value gives no label. The labels count as declared ones |
| A mapping as the `type` of an `EdgeRule` | Beside `type_from`: from the value in the data to the type. A value that the mapping lacks is an error that lists those it has. The types count as declared ones |
| `rename` | From the name of a field to the name of its property. It applies before every other rule, so `edges` and `flatten` use the new name. A record that has both names is an error |
| `position_as` | The name of a property that holds the place in the list, from 1. With `props_from` beside it, both apply |
| `temporal` | Names of fields whose text is read as a date, a datetime or a time, by the rules for YAML. Text that is none of them is an error |
| `Folder("refuge")` | A marker without its ending takes `.yaml`, `.yml` and `.json`. A folder that holds two of them is a `MARKER_CONFLICT` |
| No `layout` in a manifest without an `identity` | The manifest is asked about each record that another manifest takes, whatever its layout |
| A path as the field | `contact.office.agency`, and `visits[].agency` for the field of each entry, as `ignore_fields` writes them. `flatten = ("gates.*",)` takes the values of each mapping in a mapping |
| `within_parent=True` | The key is the key of the parent, `/`, and the field. A record without a parent is an error. A move to another parent changes the key |
| `by="name"` | The reference holds the value of that field in a record of the `target`. A value that no record or several records have is an error |

### Steps

1. `manifest.py`: the arguments with their checks at load.
2. `facts.py`: the values and the places that they give, as `node.refer` and `node.label` do.
3. `show.py`: the rule beside each label and relationship.
4. Tests: each example in this order: data, declaration, graph, and the message for a wrong value.

## Several nodes from one file

### Today

One file or folder gives one node. A list of plain values is a property:

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
tags: [wetland, birds]
```

```
(refuge-quillbrook :Refuge {tags: ["wetland", "birds"]})
```

For a node that refuges share, each value needs a file of its own, such as `tags/wetland.yaml` with `id: wetland`, and `EdgeRule("tags", "TAGGED")`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | A property, or a file for each value | | A file with one field for each tag |
| B. A rule that creates its target | `EdgeRule("tags", "TAGGED", creates="Tag")` gives `(Tag:wetland :Tag {name: "wetland"})`. The node goes when no record names it | M | Properties of such a node besides its name |
| C. A record for each entry of a list | A layout `Entries("tracks")`, whose records are the mappings in a field, each with a key, labels and rules of its own | L | Which file a duplicate key belongs to, and what a record's `ctx` holds |

### Recommended

B for tags and other plain values. C when a source delivers many records in one file and writing a file for each is no option.

### Steps

1. `manifest.py`: `creates`, with a label and optionally the start of the key.
2. `compiler.py`: a node that several records give, and an error when a file has the same key.
3. `step.py`: such a node leaves with the last record that names it, without a `BLOCKED_DELETE`.
4. Tests: two records with one tag, a tag that is no longer named, and a tag with a file of its own.

## Several relationships of one type

### Today

Two nodes have at most one relationship of a type in each direction. An agency that managed a refuge in two roles gives an error:

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
managers:
  - {agency: agency-tamberly-lands, role: owner, since: 1974}
  - {agency: agency-tamberly-lands, role: warden, since: 2010}
```

```
x EDGE_CONFLICT refuges/quillbrook.yaml: managers[1]: (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands)
  is stated twice; role is 'warden' here and 'owner' in refuges/quillbrook.yaml: managers[0], ...
```

| Way around it | Gives |
|---|---|
| A type for each role, with `type_from="role"` | `OWNER` and `WARDEN` |
| A record for each period, such as `terms/quillbrook-1974.yaml` with `refuge`, `agency`, `role` and `since` | A node between the two, and a second hop in each query |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | One of the two ways above | | |
| B. A name for each relationship | `EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"), named_by="since")`. The value of `since` tells the two relationships apart | L | |

### Recommended

A, until a repository has such data and needs one hop. B touches the graph model, every op of a relationship, the plan file and the statements. In Neo4j a relationship with a name can be found through an index on its type, which needs 5.7 or newer to be unique.

### Steps for B

1. `model.py`, `ops.py`: a relationship is known by start, type, end and name.
2. `compiler.py`, `step.py`, `plan.py`: the same, and a new plan format.
3. `statements.py`: `MERGE` on the name. `staged.py` and `load.py`: the name in what `gse check` compares.
4. Tests: the invariant over random histories with named relationships.

## Pending references

### Today

```
Pending references (each waits for a record):
  ? (refuge-quillbrook)-[HAS_TRACK]->(track-heron-walk)  [no source has the key track-heron-walk]
```

- Under `on_missing="defer"` a reference to an absent record waits, and the commit that brings the record creates the relationship.
- Each plan lists every waiting reference of its target commit. The plan file adds the file and the place of each.
- Nothing tells the references that the plan opened from those that waited before, and `gse plan` ends with status 0 for both.
- A misspelled key under `defer` therefore waits forever among those that are meant to.
- An error for a missing key, `DANGLING_REF`, gives the key as it was written and suggests no other.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. New and carried | The plan lists the references that it opens, and counts the older ones in one line | S | |
| B. A status for a job | `gse plan --fail-on-new-pending` ends with a status of its own when the plan opens one. The plan file stays appliable | S, after A | References that waited before |
| C. The closest key | `no source has the key refuge-fernholow; refuge-fernhollow is close`, for pending references and for `DANGLING_REF` | S | |
| D. `gse pending <ref>` | A command that lists every waiting reference with file, place, and the commit that opened it | M | |
| E. A limit | `gse plan --max-pending N` | S | Which reference is the mistake |

### Recommended

A, B and C. D when a graph keeps so many waiting references that a list in the plan is no longer read. The commit that opened a reference takes one walk over the history, 1.6 s for 2,000 commits.

### Steps

1. `step.py`: compare the pending references of both sides, and mark each as new or carried. A plan from nothing has only new ones.
2. `plan.py`: the mark in the file and in the printed form.
3. `compiler.py`: the closest key among the nodes with the labels of the target.
4. `__main__.py`: `--fail-on-new-pending`.
5. Tests: new in the plan that opens it and carried in the next, the exit status, and a key that is close to two others.

## Changing a key

### Today

```diff
 # refuges/quillbrook.yaml
-id: refuge-quilbrook
+id: refuge-quillbrook
```

```
Phase 1 — create nodes:
  + (refuge-quillbrook :Refuge) props: id
Phase 5 — delete nodes:
  - (refuge-quilbrook :Refuge)
Warnings:
  ! REIDENTIFICATION refuges/quillbrook.yaml: The key was refuge-quilbrook and is refuge-quillbrook: ...
```

| Change | Plan |
|---|---|
| An edited `id`, or a move under `PathIdentity` | Delete and create, with a `REIDENTIFICATION` warning |
| A move and an edited `id` in one plan | Delete and create, without a warning |
| Two records swap ids | Each node keeps its key and gets the fields of the other record, with a warning |
| A manifest that gives other keys to unchanged files | Refused with `REIDENTIFICATION_UNSUPPORTED`. Clear the graph and load it again |

A relationship that another program put on the old node is lost with it. Under `foreign_relationships = "fail"` it stops the load.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | Nothing | | Relationships of other programs |
| B. A `RekeyNode` op | `SET n._key = $new` in a phase before the creates. The node keeps its relationships. For 1,000 records with two relationships each the plan has 1,000 ops in place of 6,000 | M to L | Swaps and chains of keys, since Neo4j checks uniqueness at each write |
| C. Refuse it | `on_rekey = "refuse"` in a manifest makes an edited id an error | S | An id that was wrong from the start |

B needs a rule for when a changed key is one record renamed. A wrong guess renames the wrong node, and no comparison of graphs shows it.

| Rule | Catches | Misses |
|---|---|---|
| The same path with another key, where a manifest says `on_rekey = "rename"` | An edited `id` | A move with an edit. A file that is reused for another record renames the old node |
| Former keys in the file: `FieldIdentity("id", formerly="former_ids")` | Moves, and plans over many commits | Records whose file nobody edits |
| A list of old and new keys under `manifests/` | Any case that a person can name | Each edit of the list changes the rules |
| A declared change of rule: `FieldIdentity("code", was=FieldIdentity("id"))` | A new identity for a whole dataset | Single files |

### Recommended

A while ids do not change, or while no other program adds relationships that cost work to add again. Then B, with the first rule and `"replace"` as the default of `on_rekey`.

### Steps for B

1. `ops.py`, `plan.py`: `RekeyNode(old, new)` and its phase.
2. `step.py`: the pairs of old and new keys, applied to the old graph before the comparison, so that the rest of the plan follows from it.
3. `statements.py`, `db.py`: the statement, with a check that the old key is there and the new one is free.
4. `manifest.py`: `on_rekey`.
5. Tests: the invariant with renames, a relationship of another program that survives, and a rename whose node is missing.

### Decide

- Whether one path with two keys is always one record in the data.
- What a swap of keys does: today's warning, a refusal, or a rename through a third key.

## A schema of the graph

### Today

- `relationship_types` in `GraphRules` lists the types that the graph can have. `target` of an `EdgeRule` limits the end of each rule. Nothing limits both ends of a type for the whole graph, or for a type that comes from the data through `type_from`.
- A property that has another type than on most nodes of its kind gives a `MIXED_TYPES` warning.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. The ends of a type | `relationship_types = {"HAS_TRACK": (Label("Refuge"), Label("Track"))}` | S | |
| B. The types of properties | `properties = {"name": str, "acres": float}` in a manifest, where a wrong type or a missing field is an error | M | A second description of the data, beside a schema that the repository may have |

### Recommended

A. A repository that needs B can check its files with a schema tool before the commit, or call `node.problem` in `project`.

### Steps

1. `rules.py`: a mapping beside the tuple of today.
2. `compiler.py`: the check of both ends once a reference is resolved.
3. Tests: a wrong start, a wrong end, and a type from the data.

## Smaller gaps

| Gap | Today | Change |
|---|---|---|
| A moved file and path references | `mentor: refuges/fernhollow.yaml` gives a relationship while the file is there. After a move of that file the relationship is deleted, and the plan has no warning | A warning for a text that ends like a data file and names none |
| A type from the name of a field | A path reference in the field `größe` has the type `GR_E` | An error that asks for an `EdgeRule`, as for a name without any such letter |
| A record that keeps its key and loses a label | A file moves from `refuges/` to `reserves/`. A reference with `target=Label("Refuge")` and `on_missing="defer"` becomes pending, and `on_delete="block"` does not hold it | Decide whether `"block"` also guards a label that a reference needs |
| A delete that `"block"` lets through | A referring record moves to another path and takes the key of a second record, which takes the first key. The reference becomes pending and the target is deleted. Without the move the plan is refused | Follow a referring record through its reference as well as through its key and path |
