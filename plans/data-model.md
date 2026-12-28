# Data model

| Feature | Recommended | Size |
|---|---|---|
| [References by path and by id](#references-by-path-and-by-id) | A reference with a rule holds the path of a record, or its id when it has one | M |
| [Labels from several manifests](#labels-from-several-manifests) | A manifest that adds a label needs no `layout` | S to M |
| [Without `on_delete`](#without-on_delete) | `on_missing` alone says what a missing record means | S |
| [Declarations in place of code](#declarations-in-place-of-code) | Three of thirteen: fields at any depth, the place in a list, and a key within the parent | M |
| [Several nodes from one file](#several-nodes-from-one-file) | A file for each node, as today | |
| [Several relationships of one type](#several-relationships-of-one-type) | A record between the two nodes, as today | |
| [A schema of the graph](#a-schema-of-the-graph) | The ends of each relationship type | S |

The examples use this repository:

```
agencies/tamberly.yaml
regions/harbor.yaml
refuges/quillbrook/refuge.yaml
refuges/fernhollow/refuge.yaml
walks/harbour-loop.yaml
```

## References by path and by id

```yaml
# refuges/quillbrook/refuge.yaml
id: refuge-quillbrook
# The path of the region. Its id, region-harbor, leads to the same record.
region: regions/harbor.yaml
near: [refuges/fernhollow]
managers:
  - agency: agencies/tamberly.yaml
    role: owner
```

```python
edges = [
    EdgeRule("region", "IN_REGION"),
    EdgeRule("near", "NEAR"),
    EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role",)),
]
```

### Today

An `EdgeRule` and `node.refer` read keys. The key is the path under `PathIdentity()`, so the paths above work and no record needs an `id`. Under `FieldIdentity("id")` a path is an error:

```
x DANGLING_REF refuges/quillbrook/refuge.yaml: region: no source has the key regions/harbor.yaml; the record there has the key region-harbor: write that key, or set identity = PathIdentity() on Regions, which makes the path the key
```

A record that is a folder has two spellings:

| `neighbour:` holds | In a field without a rule | In a field with an `EdgeRule`, under `PathIdentity()` |
|---|---|---|
| `refuges/fernhollow` | Text, and no relationship | A relationship |
| `refuges/fernhollow/refuge.yaml` | A relationship | An error that names `refuges/fernhollow` |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | A repository that wants paths takes `PathIdentity()` | | A record that moves is another node. The two spellings of a folder |
| B. A path alone | A key in a reference is an error that names the path to write | M | A repository with ids is rewritten. Each program that imports data with foreign keys has to write paths |
| C. A path or an id | Both lead to the record | M | Two ways to write one reference |

### Recommended

C. A repository chooses for each kind of record whether a node is known by its place or by its id, and references work with both.

What the identity of a record decides:

| | `PathIdentity()` | `FieldIdentity("id")` |
|---|---|---|
| The node is known by | The path of the file or folder | The `id` in the file, which no other record of the graph has |
| A reference to it holds | Its path | Its path, or its `id` |
| The file moves | Another node. The old one is deleted. When other programs have relationships on it, the load is refused, or deletes them with `--foreign detach` | The same node |
| The `id` is edited | | Another node |

What a reference decides, whatever the identity:

| | It holds a path | It holds an `id` |
|---|---|---|
| It means | The record that lies there | The record that has this `id`, wherever it lies |
| The other file moves | An error until the reference has the new path, which the message names | It still leads to the record |
| The other `id` is edited | It still leads to the record | An error until the reference has the new `id` |
| Another record takes the place of the first | It leads to the new record | It still leads to the first |

More rules:

| Topic | Rule |
|---|---|
| A path | Starts at the root of the repository, without `./` and `../`. For a folder it is that of the folder or of a data file in it |
| A field without a rule | A relationship for the path of a data file, as today. An `id` or the path of a folder is text there, because any word could be one |
| A text that is the path of one record and the `id` of another | An error that names both |
| `on_missing="defer"` | The reference waits for a record with that path or `id`. When a record leaves the path, the plan has a `BROKEN_PATH` warning with the new one |
| A reference to the parent, by path or `id`, in `node.refer` | Takes the place of the relationship that `GraphRules.nesting` gives |

### Steps

1. `references.py`, `compiler.py`, `node.py`: one function finds the record of a reference with a rule, by path or by key.
2. `facts.py`: a `node.refer` to the parent by its path. The answer to `parent path` belongs to what the kept facts depend on.
3. `step.py`: the new path of a record in a `DANGLING_REF` of a plan between two commits. `gse load` and `gse plan --init` know no earlier commit and name a close path alone.
4. `ops.py`, `plan.py`, `show.py`: a pending reference holds the text of the file.
5. `compiler.py`: raise `COMPILE_VERSION`.
6. `SPEC.md`, `AGENTS.md`, the tutorial: the two tables, and paths beside ids in the examples.
7. Tests: each cell of the tables, each form of an `EdgeRule` with both identities, and the random histories of `tests/test_invariant.py` with both kinds of reference.

## Labels from several manifests

### Today

A record that several manifests take is one node with the labels of all:

```yaml
# refuges/quillbrook/refuge.yaml
name: Quillbrook Preserve
kind: wetland
```

```python
class Refuges(NodeManifest):
    label = "Refuge"
    identity = PathIdentity()
    layout = Folder("refuge.yaml")


class Wetlands(NodeManifest):
    label = "Wetland"
    layout = Refuges.layout

    def matches(self, ctx):
        return ctx.data().get("kind") == "wetland"
```

```
(refuges/quillbrook :Refuge:Wetland {name: "Quillbrook Preserve", kind: "wetland"})
```

- `Wetlands` has no `identity`, which says that it adds a label to records of other manifests. Without the line `layout = Refuges.layout` it is asked about data files alone and never about a folder.
- When two manifests with an `identity` take a record, the node has both labels, and the plan has a `SEVERAL_KINDS` warning.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | The repeated line |
| B. A manifest without an `identity` and a `layout` follows the others | It is asked about each file and folder that another manifest takes, and sees the same fields as that one | S to M | |
| C. The same for every manifest without a `layout` | A kind of data files is asked about folders too | S to M | A `matches` such as `ctx.path.startswith("refuges/")` then puts its label on folders that it never took |
| D. B, without the `SEVERAL_KINDS` warning | | S to M | A `matches` that takes too much gives a label too many, and only the line of the node in the plan shows it |

### Recommended

B. The warning stops no load, and `identity = None` on the manifest that only adds a label ends it.

### Steps

1. `manifest.py`, `rules.py`: a manifest without a `layout`, told apart from one with `File()`.
2. `facts.py`, `sources.py`: the manifests with a layout are asked first, then those without one, with the marker and the parts of all that took the record.
3. `compiler.py`: raise `COMPILE_VERSION`.
4. Tests: a folder with three labels, a field in a `Part`, and a record that only a manifest without a layout would take.

## Without `on_delete`

### Today

A refuge says `best_track: tracks/heron-walk.yaml`, and a commit deletes that track:

| The field `best_track` has | `on_delete = "block"`, the default | `on_delete = "cascade"` |
|---|---|---|
| A rule with `on_missing="fail"`, the default | `DANGLING_REF` error | `DANGLING_REF` error |
| A rule with `on_missing="defer"` | `BLOCKED_DELETE` error | The track goes, and the reference is pending |
| No rule | `BLOCKED_DELETE` error | The track goes, with a `BROKEN_PATH` warning |

`"block"` has gaps. A plan from the graph does not check it. It misses a record that keeps its key and loses the label that a reference asks for, and two records that exchange their ids while one of them moves. A plan over several commits can be refused although each commit passes.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | The gaps |
| B. Remove it | Every manifest behaves as with `"cascade"` | S | A record that a field without a rule names can be deleted with a warning |
| C. Close the gaps | `BLOCKED_DELETE` in each case | M | |

### Recommended

B. `on_missing` then says alone whether a record may be missing. Whoever wants an error writes a rule for the field.

### Steps

1. `manifest.py`, `rules.py`, `facts.py`, `cache.py`, `step.py`, `node.py`, `__main__.py`: the attribute, `BLOCKED_DELETE` and the messages about it go.
2. The demo repository, whose branch `e1-block` shows it, the tutorial and `SPEC.md`.
3. Tests: the right column of the table.

## Declarations in place of code

A declaration is an attribute of a manifest, such as an `EdgeRule`. What none covers is written in a `project` method. Thirteen kinds of data came up in three trial repositories. One of them is the repeated `layout` of [Labels from several manifests](#labels-from-several-manifests).

### Worth a declaration

**Fields at any depth.**

```yaml
# refuges/quillbrook/refuge.yaml
name: Quillbrook Preserve
contact:
  phone: "5550134"
  office:
    agency: agencies/tamberly.yaml
    room: 4
```

```
(refuges/quillbrook :Refuge {name: "Quillbrook Preserve", contact_phone: "5550134", contact_office_room: 4})
(refuges/quillbrook)-[CONTACT]->(agencies/tamberly.yaml)
```

Today `flatten = ("contact",)` stops at `office` with an error, so the manifest needs a method:

```python
def project(self, ctx, node):
    super().project(ctx, node)
    contact = ctx.data().get("contact")

    if contact is not None:
        node.set("contact_phone", contact["phone"], at="contact.phone")
        node.set("contact_office_room", contact["office"]["room"], at="contact.office.room")
        node.refer("CONTACT", contact["office"]["agency"], at="contact.office.agency")
```

With the declaration, which also keeps `contact_office_agency` as a property, as `flatten` does today for a key one level down:

```python
flatten = ("contact",)
edges = [EdgeRule("contact.office.agency", "CONTACT")]
```

- `flatten` takes the mappings inside a mapping too, so `gates: {north: {width: 4}}` gives `gates_north_width: 4`. A list of mappings inside it still needs an `EdgeRule` or a method.
- The field of an `EdgeRule` can be a path of names, as `ignore_fields` has them today. The guide teaches this form for one key, and `key_from` for a list of entries.
- A record without `contact`, or without `office`, gives no relationship. A text or a list where the path expects a mapping is a `BAD_REFERENCE` error. A misspelled name in the rule is listed under `Unused`.

**The place in a list.**

```yaml
# walks/harbour-loop.yaml
stops: [refuges/quillbrook, refuges/fernhollow]
```

```
(walks/harbour-loop.yaml)-[CALLS_AT {position: 1}]->(refuges/quillbrook)
(walks/harbour-loop.yaml)-[CALLS_AT {position: 2}]->(refuges/fernhollow)
```

Today:

```python
def project(self, ctx, node):
    super().project(ctx, node)

    for number, stop in enumerate(ctx.data()["stops"], start=1):
        node.refer("CALLS_AT", stop, props={"position": number}, at=f"stops[{number - 1}]")
```

With the declaration:

```python
edges = [EdgeRule("stops", "CALLS_AT", position_as="position")]
```

- The property `stops` keeps the order as well, but a query that follows the relationships then has to look up each stop in that list.
- With `key_from`, each entry has its place, and `props_from` applies beside it. A name that both give is refused when the manifests load.
- A walk that stops at one refuge twice stays an error, because two nodes have one relationship of a type.

**A key within the parent.** Each refuge numbers its own tracks:

```yaml
# refuges/quillbrook/tracks/otter-loop.yaml, in the folder of the refuge with the id refuge-quillbrook
number: 2
length_km: 2.4
```

```
(refuge-quillbrook/2 :Track {number: 2, length_km: 2.4})
```

Today no manifest can give this key, not even with a method:

| `identity` of the tracks | What happens |
|---|---|
| `FieldIdentity("number")` | A `DUPLICATE_KEY` error once a second refuge has a track 2 |
| `PathIdentity()` | Works, but renaming the folder of the refuge deletes each track and creates another, while the refuge stays the same node |
| `FieldIdentity("id")` | Works, with an `id` in each track that repeats that of the refuge |

With the declaration:

```python
identity = FieldIdentity("number", within_parent=True)
```

- The key is that of the parent, `/`, and the field. A record without a parent is an error.
- A reference holds `refuge-quillbrook/2` or the path of the track.
- A track that moves to another refuge is another node, and so are all tracks of a refuge whose `id` is edited.

### Better left as they are

| Data | Wanted | Declaration that was considered | What to do |
|---|---|---|---|
| `kind: wetland` | The label `Wetland` | `labels_from = {"kind": {"wetland": "Wetland"}}` | A manifest for each label, as in [Labels from several manifests](#labels-from-several-manifests). A misspelled `kind` gives no label and no message |
| `region: Harbor` | A relationship with the region of that name | `EdgeRule("region", "IN_REGION", by="name")` | `FieldIdentity("name")` for the regions, while no other record of the graph has the key `Harbor`. Otherwise the path or the `id` of the region |
| `tags: [wetland, birds]` | A node for each tag | `EdgeRule("tags", "TAGGED", creates="Tag")` | A file for each tag, so that every node has one: with `id: wetland` in it, the list works as it is written. Or the list as a property, `WHERE "birds" IN r.tags` |
| `surfcae: gravel` in one track | An error for the missing `surface` | `required_fields = ("surface",)` | `New names` of the plan lists `surfcae` once. A track without the field passes. A repository with a schema for its files can check them before the commit |
| `task: survey` in an entry | The type `SURVEYED_BY` | `EdgeRule("crew", {"survey": "SURVEYED_BY"}, type_from="task", ...)` | Write `task: SURVEYED_BY`. With `type_from="task"` the type is the text of the field |
| `title:` in some refuges and `name:` in others | One property | `rename = {"title": "name"}` | One name in the data, or `coalesce(r.name, r.title)` in the query |
| `"opened": "1987-05-02"` in a JSON file | A date | `temporal = ("opened",)` | A YAML file, or `date(r.opened)` in the query |
| `refuge.yaml` in some folders, `refuge.json` in others | One kind of node | `Folder("refuge")` | One name for the marker, or a second manifest with the same label |
| One agency as `owner` since 1974 and as `warden` since 2010 | Two relationships of one type | `named_by="since"` | A record between the two, as in [Several relationships of one type](#several-relationships-of-one-type) |

An argument for one of these can be added later without a change to what exists.

### Steps

1. `manifest.py`, `rules.py`: a path of names as the field of an `EdgeRule`, `position_as` and `within_parent`.
2. `node.py`: `flatten` to any depth, without the lists of entries that an `EdgeRule` reads.
3. `facts.py`, `references.py`: the value and the file of a path of names, the place in a list, and a key that starts with that of the parent.
4. `compiler.py`: raise `COMPILE_VERSION`.
5. Tests: each example, a record without the outer or the inner mapping, two fields that give one property name, a list of mappings inside a mapping, and the random histories with keys within a parent.

## Several nodes from one file

### Today

One file or folder gives one node. A list of plain values is a property:

```yaml
# refuges/quillbrook/refuge.yaml
tags: [wetland, birds]
```

```
(refuges/quillbrook :Refuge {tags: ["wetland", "birds"]})
```

For a node that refuges share, each tag has a file, and the list holds the paths: `tags: [tags/wetland.yaml, tags/birds.yaml]` with `EdgeRule("tags", "TAGGED")`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | A property, or a file for each value | | A file with one field for each tag |
| B. A rule that creates its target | `EdgeRule("tags", "TAGGED", creates="Tag")` gives `(Tag:wetland :Tag {name: "wetland"})`. The node goes when no record names it | M | Properties of such a node besides its name |
| C. A record for each entry of a list | A layout `Entries("tracks")`, whose records are the mappings in a field, each with a key, labels and rules of its own | L | Which file a duplicate key belongs to, and what a record's `ctx` holds |

### Recommended

A. Each node of the graph then has one file or folder. B when a repository has many shared values and nothing to say about each. C when a source delivers many records in one file and writing a file for each is no option.

### Steps for B

1. `manifest.py`: `creates`, with a label and optionally the start of the key.
2. `compiler.py`: a node that several records give, and an error when a file has the same key.
3. `step.py`: such a node leaves with the last record that names it, without a `BLOCKED_DELETE`.
4. Tests: two records with one tag, a tag that is no longer named, and a tag with a file of its own.

## Several relationships of one type

### Today

Two nodes have at most one relationship of a type in each direction. An agency that managed a refuge in two roles gives an error:

```yaml
# refuges/quillbrook/refuge.yaml
managers:
  - {agency: agencies/tamberly.yaml, role: owner, since: 1974}
  - {agency: agencies/tamberly.yaml, role: warden, since: 2010}
```

```
x EDGE_CONFLICT refuges/quillbrook/refuge.yaml: managers[1]: gives the relationship that managers[0] gives; write one entry, give each a type of its own with type_from, or a record of its own that lies between the two nodes
```

| Way around it | Gives |
|---|---|
| A type for each role, with `type_from="role"` and `role: OWNER`, `role: WARDEN` in the data | `OWNER` and `WARDEN` |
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
