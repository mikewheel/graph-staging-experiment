# notebooks

| Notebook | What it shows |
|---|---|
| `explore_diffdeltas.ipynb` | The raw diff records git produces for the commits of the demo repository, which are the compiler's input |

The notebook is committed with its outputs, so it reads without being run.

```bash
just notebook     # Jupyter Lab at http://localhost:8888, token: graphstage
just nb-exec      # run it top to bottom and save the outputs in place
```

Its last code cell connects to the database named in `.env` and counts the graph's nodes and edges. It writes nothing.
