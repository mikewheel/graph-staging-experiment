# graphstage

**Keep your graph data as plain text files in a git repository. Let git
history drive your graph database.**

You edit small YAML files — one file, one node. Python classes committed
alongside them say what the files mean: what kind of node, what its identity
is, which fields point at other nodes. When you commit, `graphstage`
compiles the git diff into a reviewable **plan** — the exact database
changes, in openCypher — and applies it in one transaction, guarded so a
stale plan can never fire:

```
YAML data + Python rules, in git ──git diff──▶ compile ──▶ plan.json ──▶ apply ──▶ Neo4j
```

Nobody writes migration scripts, every change is reviewable like a diff, and
`git log` is the audit trail — for the schema too. Behind it all sits one
checkable promise, enforced after every commit of the test story: updating
the graph incrementally must give *exactly* the same result as rebuilding it
from scratch.

**New here?** Read the {doc}`overview </README>`, then do the
{doc}`tutorial </docs/tutorial>` — twenty minutes, real commands, real
output. The {doc}`glossary </docs/glossary>` is the vocabulary on one page.

```{toctree}
:maxdepth: 1
:caption: Start here

Overview </README>
Tutorial </docs/tutorial>
Setup & installation </SETUP>
Glossary </docs/glossary>
```

```{toctree}
:maxdepth: 1
:caption: Design

Architecture </ARCHITECTURE>
api/index
```

```{toctree}
:maxdepth: 1
:caption: The design documents

SPEC v2 </SPEC>
Manifest & interface spec </git-graph-manifest-spec>
The fixture story </git-graph-fixture-v2>
```

```{toctree}
:maxdepth: 1
:caption: Repository guide

The library </graphstage/README>
How the testing works </tests/README>
Tools </tools/README>
Scripts </scripts/README>
Notebooks </notebooks/README>
Maintaining these docs </docs/README>
```
