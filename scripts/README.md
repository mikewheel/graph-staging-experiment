# scripts

Two programs to run by hand. Each puts the repository root on its import path, so it runs from a checkout without an install.

| Script | Run | What it does |
|---|---|---|
| `hello_diffdelta.py` | `just hello` | Builds the demo repository and prints what git reports for each of its commits |
| `check_neo4j.py` | `just check-neo4j` | Checks that the database named in `.env` can be reached |

## `hello_diffdelta.py`

```bash
just hello        # or: python scripts/hello_diffdelta.py
```

Builds the demo repository at `fixtures/people-and-teams` and prints, for every commit, the raw diff records that the compiler starts from. Where git's rename detection would change them, it prints that version too. The compiler reads the raw records, in which a rename is a delete and an add.

`just debug` starts this script under debugpy and waits for VS Code to attach on port 5678.

## `check_neo4j.py`

```bash
just check-neo4j  # or: python scripts/check_neo4j.py
```

Reads the database settings from the repository's `.env`, connects, runs `RETURN 1` and counts the nodes. It writes nothing. When the connection fails it prints a checklist and exits with status 1. Inside the dev container a `localhost` address is rewritten to `host.docker.internal`, as it is for `gse apply`.
