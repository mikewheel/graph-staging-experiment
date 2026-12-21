# API reference

Generated from the docstrings of the `graphstage` package.

| Module | Holds |
|---|---|
| [`__main__`](cli.md) | The `gse` command line |
| [`plan`](plan.md) | Building a plan, its JSON form and its printed form |
| [`compile`](compile.md) | `materialize`, `compile_delta`, `apply_changeset`, `diff_snapshots` |
| [`manifest`](manifest.md) | What a manifest author imports: `NodeManifest`, `FileContext`, the identities, `EdgeRule` |
| [`loader`](loader.md) | Loading manifests from the commit being compiled |
| [`gitio`](gitio.md) | Reading trees, data files and diffs from git |
| [`model`](model.md) | `Snapshot`, `NodeRecord` and the types of property values |
| [`ops`](ops.md) | The ops and annotations a changeset is made of |
| [`order`](order.md) | The five phases |
| [`emit`](emit.md) | The Cypher statement for each op |
| [`db`](db.md) | Neo4j settings, the ledger, apply and cold start |
| [`errors`](errors.md) | The exceptions the package raises |
| [`text`](text.md) | Making messages printable and repeatable |

```{toctree}
:hidden:
:maxdepth: 1

cli
plan
compile
manifest
loader
gitio
model
ops
order
emit
db
errors
text
```
