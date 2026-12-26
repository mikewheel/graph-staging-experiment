# Plans

What graphstage lacks, the ways to build each part, and a recommendation.

| Page | Covers |
|---|---|
| [Data model](data-model.md) | Declarations in place of code, several nodes from one file, several relationships of one type, pending references, changed keys |
| [Operations](operations.md) | A workflow for a data repository, guards for plans, checks, settings, Amazon Neptune |
| [Scale](scale.md) | A store between two processes, a commit that costs what it changes, several processes |
| [Trust](trust.md) | Manifest code, rules that give two answers, imports from the working directory |

Each feature has the same parts:

| Part | Holds |
|---|---|
| Today | What the code does, with an example |
| Options | The ways to change it, with a size and what each leaves open |
| Recommended | One of them, with the reason |
| Steps | The changes by file, with their tests |
| Decide | Questions that only the owner of a graph can answer |

## Terms

| Term | Meaning |
|---|---|
| S, M, L | Under a day, a few days, a week or more |
| Record | A data file or a folder that becomes one node |
| The invariant | The plan from one commit to another, applied to the graph of the first, gives the graph that the second gives when it is built from nothing. A feature that touches the compiler keeps it, and `tests/test_invariant.py` compares the two over random histories |
| A trial version | Code that was written to compare options and measured, and that is no part of the repository |

## What calls for which feature

| When | Feature | Size |
|---|---|---|
| A plan for one changed record takes longer than somebody wants to wait, from about 30,000 records | [The store](scale.md#the-store), then [the move](scale.md#the-move) | M, L |
| Several manifests repeat the same `project` method | [Declarations in place of code](data-model.md#declarations-in-place-of-code) | S to M |
| Loads run in a job | [A workflow for a data repository](operations.md#a-workflow-for-a-data-repository), [plans that go back or delete much](operations.md#plans-that-go-back-or-delete-much), [a time limit for a transaction](operations.md#a-time-limit-for-a-transaction) | S each |
| References wait for records that come later | [Pending references](data-model.md#pending-references) | S |
| Somebody else writes manifests | [Manifest code](trust.md#manifest-code), [rules that give two answers](trust.md#rules-that-give-two-answers) | S to M |
| Tags or other plain values become nodes | [Several nodes from one file](data-model.md#several-nodes-from-one-file) | M |
| Ids change, and other programs have relationships on the nodes | [Changing a key](data-model.md#changing-a-key) | M to L |
| Two nodes are related twice in the same way | [Several relationships of one type](data-model.md#several-relationships-of-one-type) | L |
| The graph has to run on Neptune | [Amazon Neptune](operations.md#amazon-neptune) | S, then L |
