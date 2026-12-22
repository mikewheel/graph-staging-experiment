# scripts

Three programs to run by hand. Each puts the repository root on its import path, so it runs from a checkout without an install.

| Script | Run | What it does |
|---|---|---|
| `hello_diffdelta.py` | `just hello` | Builds the demo repository and prints what git reports for each of its commits |
| `check_neo4j.py` | `just check-neo4j` | Checks that the database named in `.env` can be reached |
| `driver_wait.py` | `just driver-wait` | Shows whether the installed neo4j driver leaves a thread waiting after a statement that the database refuses |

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

## `driver_wait.py`

```bash
just driver-wait                       # or: python scripts/driver_wait.py
just driver-wait --form session --rounds 100
```

Shows a fault of the neo4j Python driver with the driver alone. 32 threads share one driver with 8 connections. In each round every thread opens a transaction, runs `RETURN 1 / 0`, which the database refuses, and closes the transaction. Releases 6.4.0, 6.4.1 and 5.28.8 of the driver, and the withdrawn 5.28.7, then read from a connection that the session has given back to the pool, and a thread that holds the same connection by then can wait for good. [Issue 1388](https://github.com/neo4j/neo4j-python-driver/issues/1388) of the driver reports the fault.

| `--form` | The transaction is closed by | With release 6.4.1 |
|---|---|---|
| `with`, the default | `with session.begin_transaction() as tx` | Threads stuck in round 1 |
| `rollback` | `tx.rollback()` in the caller's handler of the refusal | Threads stuck in round 1 |
| `function` | `session.execute_write` | Threads stuck in round 1 |
| `session` | The session, as in `gse apply` | Every thread returns |

| Point | Detail |
|---|---|
| Needs | The database named in the repository's `.env`, as for `check_neo4j.py`. Any Neo4j serves |
| Writes | Nothing. `RETURN 1 / 0` is its one statement, so it reads and writes no data in the database |
| Prints | The releases of the driver and of Python, then `400 rounds, no thread stuck`, or the round in which threads stayed stuck and the innermost frames of each |
| Exit status | 0 when every thread returned, 3 when one stayed stuck for 30 seconds, and 1, after the driver's traceback, when the database cannot be reached |
| `--rounds` | The number of rounds, 400 by default, which take about half a minute when no thread stays stuck |

With the default form, on Python 3.14 against Neo4j 5.26, releases 6.4.0, 6.4.1 and 5.28.8 leave threads stuck in the first round, and releases 6.3.1 and 5.28.6 pass 100 rounds.

To run it with another release of the driver, install that release in a container that is discarded afterwards:

```bash
docker compose run --rm dev sh -c "pip install -q neo4j==6.4.1 && python scripts/driver_wait.py"
```
