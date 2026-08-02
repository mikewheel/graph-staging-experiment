# notebooks

## `explore_diffdeltas.ipynb`

A guided tour of the DiffDelta objects pygit2 produces for the fixture
commits — the raw material the compiler works from — committed *with its
outputs* so it reads without running. To run it live:

```bash
make notebook     # Jupyter Lab at http://localhost:8888 (token: graphstage)
make nb-exec      # or: execute top-to-bottom in place, refreshing outputs
```

The notebook predates the compiler and studies the diff layer on purpose:
it shows what git reports and what it cannot see, which is exactly the line
where `graphstage.compile` takes over. For the library itself, start at
[graphstage/README.md](../graphstage/README.md).
