# API reference

Generated from the docstrings of the package. Most names are imported from `graphstage` itself. `graphstage.load` and `graphstage.db` are imported by name, because they need the Neo4j driver.

```python
from graphstage import Compiler, render_plan
from graphstage.db import connect, resolve_settings
from graphstage.load import check_graph, load

compiler = Compiler("path/to/data-repository")
print(render_plan(compiler.plan("HEAD~1", "HEAD")))

settings = resolve_settings()

with connect(settings) as driver:
    load(driver, compiler, "HEAD", settings.database)
    print(check_graph(driver, compiler, settings.database).is_equal)
```

## Compile, load and check

What a program that uses graphstage calls.

| Module | Holds |
|---|---|
| [`__main__`](cli.md) | The `gse` command |
| [`compiler`](compiler.md) | `Compiler`: a commit to its graph, and two commits to a plan |
| [`cache`](cache.md) | `Cache`: what the records of a commit gave, for the next process |
| [`load`](load.md) | `load`, `check_graph` and `plan_from_graph`: keeping a database at a commit |
| [`db`](db.md) | `apply_plan`: a plan to the database, by a process that runs no manifest |
| [`plan`](plan.md) | `Plan`, its file and its printed form |
| [`ops`](ops.md) | The ops of a plan, `diff` and `apply_ops` |
| [`model`](model.md) | `Snapshot` and `NodeRecord`: a graph as a value |
| [`values`](values.md) | The types of property values, and how two values are compared |
| [`errors`](errors.md) | The exceptions |

## Write manifests

What the author of a manifest works with.

| Module | Holds |
|---|---|
| [`manifest`](manifest.md) | `GraphRules`, `NodeManifest`, `EdgeRule`, `ParentEdge`, `Folder` and the rest of what manifests import |
| [`context`](context.md) | `ctx`: what a rule is given about its record |
| [`node`](node.md) | `node`: what `project` fills |

## Inside a compile

In the order in which a commit passes through them.

| Module | Holds |
|---|---|
| [`gitio`](gitio.md) | Reading trees and files from git |
| [`loader`](loader.md) | Running the modules under `manifests/` |
| [`rules`](rules.md) | Checking what they declare |
| [`fingerprint`](fingerprint.md) | The id of the rules |
| [`sources`](sources.md) | Finding the data files and folders that become nodes |
| [`reader`](reader.md) | From the bytes of a data file to Python values |
| [`document`](document.md) | The record as rules read it |
| [`facts`](facts.md) | What one record gives the graph |
| [`references`](references.md) | From a record to other nodes |
| [`hints`](hints.md) | What a reference that leads to no record may mean |
| [`keyless`](keyless.md) | Which references can lead to a record without a key |
| [`twice`](twice.md) | Finding rules that give two answers |
| [`pairs`](pairs.md) | Which records of two commits are the same |
| [`step`](step.md) | The plan between two compiled commits, and its checks |
| [`mistakes`](mistakes.md) | One entry for a mistake that many records have |
| [`order`](order.md) | The order of the ops |
| [`show`](show.md) | The text of `gse show` |
| [`text`](text.md) | Making names, values and messages safe to print |

## Inside a load

In the order in which a load reaches them.

| Module | Holds |
|---|---|
| [`settings`](settings.md) | The address of the database, and the connection |
| [`ledger`](ledger.md) | The node that says which commit the graph is at |
| [`constraints`](constraints.md) | The two uniqueness constraints |
| [`transactions`](transactions.md) | One transaction, with a sure answer to whether it was stored |
| [`statements`](statements.md) | The Cypher of the ops |
| [`foreign`](foreign.md) | Relationships of other programs on a node that is deleted |
| [`staged`](staged.md) | Reading and removing the graph |

```{toctree}
:hidden:
:maxdepth: 1

cli
compiler
cache
load
db
plan
ops
model
values
errors
manifest
context
node
gitio
loader
rules
fingerprint
sources
reader
document
facts
references
hints
keyless
twice
pairs
step
mistakes
order
show
text
settings
ledger
constraints
transactions
statements
foreign
staged
```
