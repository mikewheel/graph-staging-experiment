# Data model

| Feature | Recommended | Size |
|---|---|---|
| [References by path](#references-by-path) | The path of a record in every reference, whatever the identity of the record is | M |
| [Labels from several manifests](#labels-from-several-manifests) | Every manifest that takes a record gives its label, without a warning and without a repeated `layout` | S |
| [Declarations in place of code](#declarations-in-place-of-code) | Two of thirteen: fields at any depth, and the place in a list | S to M |
| [Several nodes from one file](#several-nodes-from-one-file) | A file for each node, as today | M |
| [Several relationships of one type](#several-relationships-of-one-type) | A record between the two nodes, as today | L |
| [A schema of the graph](#a-schema-of-the-graph) | The ends of each relationship type | S |

The examples use this repository:

```
agencies/tamberly.yaml
regions/harbor.yaml
refuges/quillbrook/refuge.yaml
refuges/fernhollow/refuge.yaml
walks/harbour-loop.yaml
```

## References by path

A record names another one by the path of its file or folder, so a reference leads a reader to the file, and each node of the graph has one place on disk.

```yaml
# refuges/quillbrook/refuge.yaml
name: Quillbrook Preserve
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

```
(refuges/quillbrook)-[IN_REGION]->(regions/harbor.yaml)
(refuges/quillbrook)-[NEAR]->(refuges/fernhollow)
(refuges/quillbrook)-[MANAGED_BY {role: "owner"}]->(agencies/tamberly.yaml)
```

### Today

The example works when the manifests of the three kinds say `identity = PathIdentity()`. The path is then the key of the node, and no record needs an `id`. With `FieldIdentity("id")` it is an error:

```
x DANGLING_REF refuges/quillbrook/refuge.yaml: region: no source has the key regions/harbor.yaml; the record there has the key region-harbor: write that key, or set identity = PathIdentity() on Regions, which makes the path the key
```

An `EdgeRule` and `node.refer` read keys. A field without a rule reads paths, and takes another spelling for a folder:

| `neighbour:` holds | Without a rule | With an `EdgeRule` and `PathIdentity()` |
|---|---|---|
| `refuges/fernhollow` | Text, and no relationship | A relationship |
| `refuges/fernhollow/refuge.yaml` | A relationship | An error that names `refuges/fernhollow` |

The identity decides what happens when `agencies/tamberly.yaml` moves:

| | `PathIdentity()` | `FieldIdentity("id")` |
|---|---|---|
| The node | Another node. The old one is deleted, with the relationships that other programs put on it | The same node |
| A reference with the old path | An error until it has the new path | A `BROKEN_PATH` warning, for a field without a rule |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | A repository that wants paths takes `PathIdentity()` | | A record that moves is another node. The two spellings of a folder |
| B. A path in every reference | The path leads to the record, whatever its identity. A key in a reference is an error that names the path to write | M | A record that moves has its path corrected in each file that refers to it |
| C. A path or a key | Both lead to the record | M | Two ways to write one reference, and a reader who meets a key has to search for its file |

### Recommended

B.

| Topic | Rule |
|---|---|
| A path | Starts at the root of the repository, without `./` and `../`, so that a record is written in the same way everywhere. It is that of the data file, or of the folder for a record with a marker |
| `id` | Says which node a record is when its file moves. It is in no reference. Without `FieldIdentity`, the path is the key, for a folder as for a file |
| A path at which no record lies | An error in a field with a rule. It names the new path of a record that moved, or one that is close |
| `on_missing="defer"` | The reference waits for a record at that path |
| A field without a rule | A relationship for the same paths, and text for all others |
| Something without a record, such as the number of an object in a map service | A property. A program that runs after the load can draw the relationship |

It costs a repository two things. A move is a change in each file that refers to the record, and a plan lists them all. Data that arrives with foreign keys has to be written with paths, which the program that writes the files can do when it names each file after its key.

### Steps

1. `references.py`, `compiler.py`: an `EdgeRule`, `node.refer` and a field without a rule find a record through one function that takes the path of a file or a folder. The message for a key names the path.
2. `facts.py`: the path as the key of a folder without `FieldIdentity`. `NO_IDENTITY` goes.
3. `step.py`: the new path of a record in the message for a reference with the old one. A pending reference is known by its path.
4. `SPEC.md`, `AGENTS.md`, the tutorial and the demo repository: paths in every example.
5. Tests: each form of an `EdgeRule` with both identities, a moved target with and without corrected references, a folder that becomes a file, and the random histories of `tests/test_invariant.py` with paths.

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

- When both manifests have an `identity`, the plan has a `SEVERAL_KINDS` warning, although the graph is right.
- Without `layout = Refuges.layout`, `Wetlands` is asked about data files alone and never about a folder.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | The warning and the repeated line |
| B. All manifests are alike | The warning goes. A manifest without a `layout` is asked about every data file, and about every folder that another manifest takes | S | A `matches` that takes too much gives a label too many, which `New names` of the plan counts |

### Recommended

B.

### Steps

1. `facts.py`: the manifests that a folder is offered to. `SEVERAL_KINDS` goes.
2. `SPEC.md`, `AGENTS.md`: several labels, without the line for the layout.
3. Tests: a record with three manifests, of which one has an identity, and two identities that give different keys.

## Declarations in place of code

A declaration is an attribute of a manifest, such as an `EdgeRule`. What none covers is written in a `project` method. Thirteen kinds of data came up in three trial repositories.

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

With the declaration:

```python
flatten = ("contact",)
edges = [EdgeRule("contact.office.agency", "CONTACT")]
```

- `flatten` takes the mappings inside a mapping too, so `gates: {north: {width: 4}}` gives `gates_north_width: 4`. A list of mappings inside it still needs an `EdgeRule` or a method.
- The field of an `EdgeRule` can be a path of names, as `ignore_fields` has them today.
- A record without `contact`, or without `office`, gives no relationship. A misspelled name in the rule is listed under `Unused`.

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
- With `key_from`, each entry has its place, and `props_from` applies beside it. A walk that stops at one refuge twice stays an error, because two nodes have one relationship of a type.

### Better left as they are

| Data | Wanted | Declaration that was considered | What to do |
|---|---|---|---|
| `kind: wetland` | The label `Wetland` | `labels_from = {"kind": {"wetland": "Wetland"}}` | A manifest for each label, as [above](#labels-from-several-manifests) |
| `number: 2` in a track that lies in the folder of a refuge | A key that no other refuge has | `FieldIdentity("number", within_parent=True)` | The path is such a key: `refuges/quillbrook/tracks/2.yaml` |
| `region: Harbor` | A relationship with the region of that name | `EdgeRule("region", "IN_REGION", by="name")` | The path of the region |
| `tags: [wetland, birds]` | A node for each tag | `EdgeRule("tags", "TAGGED", creates="Tag")` | A file for each tag, so that every node has one. Or the list as a property, `WHERE "birds" IN r.tags` |
| `surfcae: gravel` in one track | An error for the missing `surface` | `required_fields = ("surface",)` | `New names` of the plan lists `surfcae` once. A repository with a schema for its files can check them before the commit |
| `task: survey` in an entry | The type `SURVEYED_BY` | `EdgeRule("crew", {"survey": "SURVEYED_BY"}, type_from="task", ...)` | Write `task: SURVEYED_BY`. With `type_from="task"` the type is the text of the field |
| `title:` in some refuges and `name:` in others | One property | `rename = {"title": "name"}` | One name in the data, or `coalesce(r.name, r.title)` in the query |
| `"opened": "1987-05-02"` in a JSON file | A date | `temporal = ("opened",)` | A YAML file, or `date(r.opened)` in the query |
| `refuge.yaml` in some folders, `refuge.json` in others | One kind of node | `Folder("refuge")` | One name for the marker, or a second manifest with the same label |
| One agency as `owner` since 1974 and as `warden` since 2010 | Two relationships of one type | `named_by="since"` | A record between the two, as in [Several relationships of one type](#several-relationships-of-one-type) |

An argument for one of these can be added later without a change to what exists.

### Steps

1. `manifest.py`: a path of names as the field of an `EdgeRule`, and `position_as`.
2. `facts.py`, `references.py`: `flatten` to any depth, and the place of each value in a message.
3. `show.py`: the rule beside each relationship.
4. Tests: each example, a record without the outer or the inner mapping, two fields that give one property name, and a list of mappings inside a mapping.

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
