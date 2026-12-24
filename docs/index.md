# graphstage

graphstage keeps a graph database in step with a git repository of data files. Each YAML or JSON file is a node, Python classes committed beside the files say what the files mean, and the difference between two commits compiles to a plan that is applied to Neo4j in one transaction.

![Data files and manifests in a git repository are compiled into a plan, which is applied to Neo4j in one transaction](diagrams/overview.svg)

| To | Read |
|---|---|
| Install it and run it | [Overview and setup](../README.md) |
| See it work on a small repository | [Tutorial](tutorial.md) |
| Build a graph from a new repository, as a coding agent | [Agent guide](../AGENTS.md) |
| Look up a rule, an error or a limit | [Reference](../SPEC.md) |
| Share code between manifest modules | [Shared manifest code](shared-manifest-code.md) |
| Look up a term | [Glossary](glossary.md) |
| Read the code | [The package](../graphstage/README.md), [API reference](api/index.md) |
| Run or add tests | [Tests](../tests/README.md) |
| Rebuild the demo repository, the golden plans or the diagrams | [Tools](../tools/README.md) |
| See what graphstage lacks, and how each part could be built | [Plans](../plans/README.md) |
| Build the site | [Docs site](README.md) |

```{toctree}
:hidden:
:maxdepth: 1
:caption: Use

Overview and setup <../README>
Tutorial <tutorial>
Agent guide <../AGENTS>
Reference <../SPEC>
Shared manifest code <shared-manifest-code>
Glossary <glossary>
```

```{toctree}
:hidden:
:maxdepth: 1
:caption: Code

The package <../graphstage/README>
API reference <api/index>
Tests <../tests/README>
Tools <../tools/README>
Scripts <../scripts/README>
Notebooks <../notebooks/README>
Docs site <README>
```

```{toctree}
:hidden:
:maxdepth: 1
:caption: Plans

Overview <../plans/README>
Complete use <../plans/complete-use>
Sources <../plans/sources>
Projection <../plans/projection>
Shared database <../plans/shared-database>
Stubs <../plans/stubs>
Engine <../plans/engine>
Loading <../plans/loading>
Operations <../plans/operations>
Trust <../plans/trust>
Data model <../plans/data-model>
Identity <../plans/identity>
Scale <../plans/scale>
History and backends <../plans/history-and-backends>
```
