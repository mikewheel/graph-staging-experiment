# Glossary

## A data repository

| Term | Meaning |
|---|---|
| Record, or source | What becomes one node: a data file, or a folder with a marker file. The Python interface and some messages say *source* |
| Data file | A `.yaml`, `.yml` or `.json` file outside `manifests/` |
| Field | A name at the top of a data file, with its value |
| Marker | The file that makes a folder a record, such as `refuge.yaml` in `Folder("refuge.yaml")` |
| Part | Another data file in the folder of a record, whose fields join those of the marker |
| Manifest | A Python class under `manifests/` that extends `NodeManifest`: the rules for one kind of node |
| `GraphRules` | The class that holds the rules of the graph as a whole. A repository has one class that extends it |
| Rules | All that is under `manifests/` in a commit. A plan and the ledger hold an id of them, a digest |
| Declaration | A rule that is written as a value, such as an `EdgeRule`. Where none fits, a method named `project` says in Python what a record gives |

## The graph of a commit

| Term | Meaning |
|---|---|
| Key | The text that identifies a node from commit to commit. All kinds of nodes share one set of keys |
| Identity | Where a manifest takes the key from: a field with `FieldIdentity("id")`, or the path with `PathIdentity()` |
| Reference | A value of a record that names another record, by its key or by the path of its file |
| Target | Which nodes a reference can lead to |
| Pending reference | A reference under `on_missing="defer"` to a record that does not exist yet. Every plan lists it until a commit adds the record |
| Parent | The record of the nearest folder around a record |
| Nesting | The relationship between a record and its parent: `PARENT_OF`, unless a `ParentEdge` names another type |
| Unclaimed file | A data file that no manifest takes and that `ignore_paths` does not cover. It is not in the graph, and gives an `UNCLAIMED_FILE` warning |
| Unused rule | A rule that applied to no record. Plans list it, because a misspelled field is the usual reason |

## Plans

| Term | Meaning |
|---|---|
| Compile | Work out the graph of a commit from its data files and its rules |
| Plan | The changes that lead from the graph of one commit to that of another. `gse plan` prints it and writes it to `plan.json` |
| Plan from the graph | A plan that starts from what the database holds: `gse plan --from-graph` |
| Op | One change of a plan, such as a node to create or a property to set |
| Phase | One of the five steps in which ops run: create nodes, set properties and labels, create relationships, delete relationships, delete nodes |
| The invariant | A plan from commit A to commit B, applied to the graph of A, gives the graph that B gives when it is built from nothing |

## The database

| Term | Meaning |
|---|---|
| Staged node | A node that graphstage wrote. It has the label `_Staged`, and its key in the property `_key` |
| Staged relationship | One that graphstage wrote, with the property `_staged: true` |
| Ledger | The node `(:_StagingMeta)`, which says which commit the graph is at |
| Load | Bringing the database to a commit, with `gse load`, or with `gse apply plan.json` |
| Guard | A check that makes `gse load` refuse to empty the graph, to delete most of it, or to go back to an older commit. An option lifts each |
| Drift | A staged node or relationship that differs from the commit in the ledger, because another program or a person changed it. `gse check` lists it |
| Stray | A staged node without a key of its own, or a staged relationship that no op can name, such as the copy of another. A plan from the graph lists strays and removes them first |
| Foreign relationship | One that another program added to a staged node. A load leaves it alone, and `foreign_relationships` says what happens when the node goes |

## This repository

| Term | Meaning |
|---|---|
| Demo repository | The repository of people, teams and projects that `just fixture` builds under `fixtures/`. Each of its 30 commits shows one behaviour |
| Golden file | A plan file under `tests/golden/` that a test compares byte for byte |
