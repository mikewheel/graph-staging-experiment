# Glossary

| Term | Meaning |
|---|---|
| Data file | A `.yaml`, `.yml` or `.json` file outside `manifests/`. One file is one node, and its top-level fields are the node's properties |
| Manifest | A `NodeManifest` subclass in a Python file under `manifests/` of the data repository. It says which files it matches, the label their nodes get, how a node is keyed and which fields are references |
| Manifest module | A `.py` file under `manifests/`. The loader runs each one from the commit being compiled, in sorted path order |
| Second name | An entry of Python's `sys.modules` that a manifest module writes for itself, under which the modules after it [import its code](shared-manifest-code.md). It lasts until the manifest modules of the commit have loaded |
| Dataset | The files that the manifests of one module govern. An `EdgeRule` names its target dataset by module name: `target="teams"` is `manifests/teams.py` |
| Key | The string that identifies a node across commits. All keys share one namespace |
| Identity | How a manifest derives a key: `FieldIdentity("id")` reads a field of the file, and `PathIdentity()` uses the file's path |
| Label | The name a manifest gives the nodes it matches. A file matched by several manifests is one node with every label |
| Declared edge | An edge from an `EdgeRule`: the named field holds the key of the target node |
| Path reference | A string field whose value is the path of another data file. It becomes an edge named after the field, with no rule declared |
| Pending edge | A declared reference under `on_missing="defer"` whose target does not exist. Every plan lists it until the target arrives |
| Snapshot | A graph as a plain value: nodes with labels and properties, and edges |
| `materialize` | The function that builds the snapshot of one commit from nothing |
| `compile_delta` | The function that compiles the change between two commits into a changeset, given the snapshot at the first |
| Op | One elementary change: create or delete a node, set properties, add or remove a label, create or delete an edge |
| Changeset | The list of ops, warnings, errors and pending edges that one compile returns |
| Plan | A changeset with the two commits it leads from and to. `plan.json` is its file form |
| Phase | One of the five steps a plan runs in: create nodes, set properties and labels, create edges, delete edges, delete nodes |
| Incremental mode | The compile mode for a diff that leaves `manifests/` alone |
| Full refresh | The compile mode for a diff that changes `manifests/`: the target commit is built whole and compared with the previous snapshot |
| Ledger | The node `(:_StagingMeta {applied_ref})` in the database, which holds the commit the graph reflects |
| Cold start | Writing the whole graph of one commit to an empty database, with `gse apply --init` |
| Stale plan | A plan whose starting commit differs from the ledger's. `gse apply` refuses it |
| `_Staged`, `_key` | The label and the property every node managed by graphstage carries |
| `on_missing` | What an `EdgeRule` does with a reference that has no target: `"fail"` (default) or `"defer"` |
| `on_delete` | What a manifest does with the delete of a node others refer to: `"block"` (default) or `"cascade"` |
| Demo repository | The generated repository under `fixtures/`, whose 21 commits each show one behaviour |
| Golden file | A complete plan file under `tests/golden/` that a test compares byte for byte |
