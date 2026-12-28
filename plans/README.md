# Plans

What graphstage lacks, the ways to build each part, and a recommendation.

| Page | Covers |
|---|---|
| [Data model](data-model.md) | Further declarations, several nodes from one file, several relationships of one type, a schema of the graph |
| [Operations](operations.md) | A check against a plan file, Amazon Neptune, smaller gaps |
| [Scale](scale.md) | A commit that costs what it changes, several processes |

Each feature has the same parts:

| Part | Holds |
|---|---|
| Today | What the code does, with an example |
| Options | The ways to change it, with a size and what each leaves open |
| Recommended | One of them, with the reason |
| Steps | The changes by file, with their tests |

## Terms

| Term | Meaning |
|---|---|
| S, M, L | A change to one or two modules, to several, to most of them |
| Record | A data file or a folder that becomes one node |
| The invariant | The plan from one commit to another, applied to the graph of the first, gives the graph that the second gives when it is built from nothing. A feature that touches the compiler keeps it, and `tests/test_invariant.py` compares the two over random histories |
| A trial version | Code that was written to compare options and measured, and that is no part of the repository |

## What calls for which feature

| When | Feature | Size |
|---|---|---|
| A plan for one changed record takes longer than somebody wants to wait, from about 100,000 records | [The move](scale.md#the-move) | L |
| Several manifests repeat the same `project` method | [Further declarations](data-model.md#further-declarations) | S to M |
| Many shared values, such as tags, are to become nodes without a file for each | [Several nodes from one file](data-model.md#several-nodes-from-one-file) | M |
| Two nodes are related twice in the same way | [Several relationships of one type](data-model.md#several-relationships-of-one-type) | L |
| The machine that checks the graph is to run no manifest | [Checking against a plan file](operations.md#checking-against-a-plan-file) | S |
| The graph has to run on Neptune | [Amazon Neptune](operations.md#amazon-neptune) | S, then L |
