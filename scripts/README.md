# scripts

Three programs to run by hand. They run from a checkout, and graphstage need not be installed.

| Script | Run | What it does |
|---|---|---|
| `check_neo4j.py` | `just check-neo4j` | Checks that the database named in `.env` can be reached |
| `driver_wait.py` | `just driver-wait` | Shows whether the installed neo4j driver leaves a thread waiting after a statement that the database refuses |
| `driver_loop.py` | `just driver-loop` | Shows whether the installed neo4j driver loops without end after the server closed the connection |

## `check_neo4j.py`

```bash
just check-neo4j  # or: python scripts/check_neo4j.py
```

Reads the database settings from the repository's `.env`, connects to the database that they name, runs `RETURN 1` and counts the nodes. It writes nothing. When the connection fails it prints a checklist and exits with status 1. Inside the dev container a `localhost` address is rewritten to `host.docker.internal`, as it is for `gse`.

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

## `driver_loop.py`

```bash
just driver-loop  # or: python scripts/driver_loop.py
```

Shows another fault of the neo4j Python driver with the driver alone, in five seconds and without a database. With release 6.4.1 it prints, in short:

```
neo4j 6.4.1 on Python 3.14.6
loop: the statement has run for 5 s and used 5.0 s of processor time, now in
  ...
  File ".../neo4j/_sync/work/result.py", line 404, in __iter__
    self._connection.fetch_message()
  ...
```

The driver sends a statement as two messages: `RUN` starts it, and `PULL` asks for its records. A result with many records takes a `PULL` for each 1,000 of them.

| Step | What happens |
|---|---|
| 1 | The server is told to close the connection just before it handles a `PULL`. It answers `IGNORED` and closes the connection |
| 2 | The driver takes the `PULL` off its list of messages without an answer and does nothing else. The result still counts as unfinished |
| 3 | `Result.__iter__` calls `Bolt.fetch_message` until the result is finished. With no message left on the list, `fetch_message` returns at once and reads nothing, so it never finds the connection closed |

The script stands in for the server and gives this answer every time. Neo4j gives it when the order to close arrives in a short moment. With release 6.4.1 of the driver and Neo4j 5.26, connections were killed by `dbms.killConnections` during a read of 300,000 records:

| Records for each `PULL` | Killed connections | Loops |
|---|---|---|
| 10 | 400 | 44 |
| 1,000, the default | 800 | 3 |
| All | 400 | 0 |

Of about 8,200 connections killed while they ran short statements, 3 ended in the loop.

| Point | Detail |
|---|---|
| Releases with the loop | 5.21.0 to 6.4.1. Release 5.20.0 ends the result without an error |
| Exit status | 0 when the statement ended, with or without an error, 3 when it was still running after 5 seconds, and 1 when the driver sent no `PULL` |
