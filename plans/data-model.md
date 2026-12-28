# Data model

| Feature | Recommended | Size |
|---|---|---|
| [Further declarations](#further-declarations) | None until a repository needs one | S to M each |
| [Several nodes from one file](#several-nodes-from-one-file) | A file for each node, as today | |
| [Several relationships of one type](#several-relationships-of-one-type) | A record between the two nodes, as today | |
| [A schema of the graph](#a-schema-of-the-graph) | The ends of each relationship type | S |

## Further declarations

A declaration is an attribute of a manifest, such as an `EdgeRule`. These kinds of data came up in trial repositories and have none. Each has an answer today, and an argument for it can be added later without a change to what exists.

| Data | Wanted | Declaration that was considered | Today |
|---|---|---|---|
| `kind: wetland` | The label `Wetland` | `labels_from = {"kind": {"wetland": "Wetland"}}` | [A manifest for each label](../SPEC.md#a-manifest-that-adds-a-label). A misspelled `kind` gives no label and no message |
| `region: Harbor` | A relationship with the region of that name | `EdgeRule("region", "IN_REGION", by="name")` | The path or the `id` of the region. Or `FieldIdentity("name")` for the regions, while no other record of the graph has the key `Harbor` |
| `tags: [wetland, birds]` | A node for each tag | `EdgeRule("tags", "TAGGED", creates="Tag")` | A file for each tag, so that every node has one: with `id: wetland` in it, the list works as it is written. Or the list as a property, `WHERE "birds" IN r.tags` |
| `surfcae: gravel` in one track | An error for the missing `surface` | `required_fields = ("surface",)` | `New names` of the plan lists `surfcae` once. A track without the field passes. A repository with a schema for its files can check them before the commit |
| `task: survey` in an entry | The type `SURVEYED_BY` | `EdgeRule("crew", {"survey": "SURVEYED_BY"}, type_from="task", ...)` | Write `task: SURVEYED_BY`. With `type_from="task"` the type is the text of the field |
| `title:` in some refuges and `name:` in others | One property | `rename = {"title": "name"}` | One name in the data, or `coalesce(r.name, r.title)` in the query |
| `"opened": "1987-05-02"` in a JSON file | A date | `temporal = ("opened",)` | A YAML file, or `date(r.opened)` in the query |
| `refuge.yaml` in some folders, `refuge.json` in others | One kind of node | `Folder("refuge")` | One name for the marker, or a second manifest with the same label |
| One agency as `owner` since 1974 and as `warden` since 2010 | Two relationships of one type | `named_by="since"` | A record between the two, as in [Several relationships of one type](#several-relationships-of-one-type) |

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
3. `step.py`: such a node leaves with the last record that names it.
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
