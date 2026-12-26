# notebooks

| Notebook | What it shows |
|---|---|
| `two_commits.ipynb` | Two commits of the demo repository: the files and the rules, the graph, what one record became, and the plan between the two |

The notebook is committed with its outputs, so it reads without being run. It needs no database.

```bash
just notebook     # Jupyter Lab at http://localhost:8888, token: graphstage
just nb-exec      # run it top to bottom and save the outputs in place
```

Each run builds the demo repository at `fixtures/people-and-teams` again.
