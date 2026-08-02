# graphstage

**Compile git history of YAML data files, interpreted by Python strategy
manifests, into reviewable, oracle-verified openCypher migration plans.**
Terraform's plan/apply discipline; git as the state file; the full rebuild as
the oracle.

```
YAML data + Python rules, in git ──git diff──▶ compile ──▶ plan.json ──▶ apply ──▶ Neo4j
```

The one promise everything else hangs from — checked after every commit of
the test fixture, in two identity regimes, in memory and against a live
database:

```python
apply_changeset(prev, compile_delta(prev, repo, old_ref, new_ref, delta)) \
    == materialize(repo, new_ref)
```

Start with the {doc}`overview </README>`, follow {doc}`the setup guide
</SETUP>` from `git clone` to an applied plan, then go deep with
{doc}`the architecture </ARCHITECTURE>`. The API reference below is generated
from the source docstrings.

```{toctree}
:maxdepth: 1
:caption: Using graphstage

Overview </README>
Setup & installation </SETUP>
```

```{toctree}
:maxdepth: 1
:caption: Design

Architecture </ARCHITECTURE>
api/index
```

```{toctree}
:maxdepth: 1
:caption: The normative specs

SPEC v2 </SPEC>
Manifest & interface spec </git-graph-manifest-spec>
Fixture v2 </git-graph-fixture-v2>
```

```{toctree}
:maxdepth: 1
:caption: Repository guide

The library </graphstage/README>
The test suite </tests/README>
Tools </tools/README>
Scripts </scripts/README>
Notebooks </notebooks/README>
Maintaining these docs </docs/README>
```
