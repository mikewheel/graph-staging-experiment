# notebooks

## `explore_diffdeltas.ipynb` — the diff layer, interactively

A guided Jupyter tour of the raw diff records git produces for every commit
of the demo repository — the exact input the compiler starts from. It's
committed *with its outputs*, so it reads fine without running anything; to
run it live:

```bash
just notebook     # Jupyter Lab at http://localhost:8888 (token: graphstage)
just nb-exec      # or: re-execute top-to-bottom in place, refreshing outputs
```

The notebook deliberately stops where the library begins: it shows what git
reports and what git cannot see, which is precisely the line where
`graphstage.compile` takes over. For the library itself, start at the
[library tour](../graphstage/README.md) or the
[tutorial](../docs/tutorial.md).
