# Operations

| Feature | Recommended | Size |
|---|---|---|
| [A workflow for a data repository](#a-workflow-for-a-data-repository) | A page with a workflow to copy, in three jobs | S to write, M to prove |
| [Plans that go back or delete much](#plans-that-go-back-or-delete-much) | The guards of `gse load` for `gse plan` and `gse apply` | S |
| [Checking against a plan file](#checking-against-a-plan-file) | `gse check plan.json`, which runs no manifest | S |
| [What a commit did to one record](#what-a-commit-did-to-one-record) | `gse show` for two commits | S |
| [A time limit for a transaction](#a-time-limit-for-a-transaction) | A limit for each statement that waits | S |
| [Names of the settings](#names-of-the-settings) | The names that `cypher-shell` reads, and one for the database | S |
| [Amazon Neptune](#amazon-neptune) | Neo4j only, until somebody has a cluster and a use for it | S, then L |
| [Smaller gaps](#smaller-gaps) | Three fixes | S each |

## A workflow for a data repository

### Today

The commands fit a workflow, and no page shows one:

| Step of a workflow | Command |
|---|---|
| Plan a pull request | `gse plan HEAD^1 HEAD`, with status 2 for a plan with errors |
| Read where the database is | `gse ledger`, with status 3 when a load has not ended |
| Load the merged commit | `gse load`, or `gse plan` and `gse apply` |
| Compare | `gse check` |

- `gse plan` needs no database and no secret, so it can run for a pull request from a fork.
- `gse plan` and `gse load` read both commits from the clone. A shallow clone that lacks the commit of the ledger has to fetch it.
- The digest of the rules covers the minor version of Python, so every job that compiles has to use the same one.

### Options

| Option | What runs after a merge | Leaves open |
|---|---|---|
| A. One job | `gse load` | Manifest code runs in the process that holds the password |
| B. Three jobs | `gse ledger`, then `gse plan` without a secret, then `gse apply plan.json` without a checkout | A load that stopped part of the way is finished by the same `plan.json` or by `gse load`. A new version of the compiler takes `gse load` once |

### Recommended

B for a repository where people other than the operator write manifests, and A for any other. The page shows both.

| Job of B | Runs on | Secret | Does |
|---|---|---|---|
| Check | A pull request | None | Checks out the test merge and its first parent, runs `gse plan HEAD^1 HEAD`, and puts the printed plan in the summary of the job |
| Ledger | A push to `main` | Database | Runs `gse ledger` and passes the commit on |
| Plan | After Ledger | None | Clones with the full history, runs `gse plan <ledger> <pushed commit>`, and keeps `plan.json` |
| Apply | After Plan | Database, in an environment that can ask for approval | Fetches `plan.json` and runs `gse apply plan.json` |

Two merges close together: the jobs of B share one `concurrency` group and are not cancelled. A plan that went stale is refused, and the next run plans from where the graph is.

### Steps

1. Both workflows in a scratch repository with a throwaway database: a pull request from a branch, one from a fork, two merges close together, a plan with an error, and a load that is stopped.
2. `docs/ci.md` with the two workflows.

### Decide

- Whether Apply waits for a person.

## Plans that go back or delete much

### Today

- `gse load` refuses a commit that does not come after the one in the ledger, a commit without nodes, and a load that deletes more than 100 nodes and more than half of the graph.
- `gse plan` compares any two commits. A wrong ref gives a plan that deletes nodes, with status 0 and no word about the direction.
- `gse apply` applies such a plan without a question.
- A range can be refused while each commit in it passes: a reference is removed, its target is deleted under `on_delete="block"`, and the reference comes back under `on_missing="defer"`.
- No test plans across a merge commit.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. The direction in the plan | The first line says `2 commits forward`, `3 commits back` or `on another branch`, and the plan file holds it | S | A shallow clone, which cannot tell |
| B. The guards of `gse load` in `gse apply` | `--allow-rewind`, `--allow-empty` and `--max-deletes`, with status 3 | S, after A | |
| C. A refusal in `gse plan` | A plan that goes back ends with status 2 without `--allow-rewind` | S, after A | A look at a rollback takes the flag as well |
| D. Tests over merges | Every ordered pair of 10 to 20 commits with a clean merge, one resolved by hand and one of three branches | S | |

### Recommended

A, B and D. The two commands that write then have the same guards, and `gse plan` still compares any two commits.

### Steps

1. `gitio.py`: the relation of two commits, `unknown` in a shallow clone.
2. `plan.py`: the direction in the printed form and in the file.
3. `load.py`, `db.py`, `__main__.py`: one set of guards for both commands.
4. `tests/support/commits.py`: commits with several parents, and the test over all pairs.

### Decide

- Whether `unknown` is refused like a step back.

## Checking against a plan file

### Today

`gse check` compiles the commit of the ledger in the process that connects to the database, so manifest code runs beside the password. A plan from nothing holds the same graph, and `gse apply` already reads plan files without running a manifest.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | Nothing | | The workflow in three jobs has no check |
| B. `gse check plan.json` | Compares the graph with the plan that `gse plan --init <commit>` wrote | S | The file is as large as the graph: 232 bytes for each op |

### Recommended

B, once a workflow in three jobs is in use.

### Steps

1. `load.py`: the comparison takes a graph and a commit, from a compile or from `apply_ops` over an empty graph.
2. `__main__.py`: a file name in place of a ref.
3. Tests: equal, different, and a plan of another commit.

## What a commit did to one record

### Today

`gse show refuge-quillbrook main~1` and `gse show refuge-quillbrook main` print the record at two commits, and the reader compares them.

### Recommended

`gse show refuge-quillbrook main~1..main` prints what changed and why:

```
refuge-quillbrook, a5af0ee -> 5fd3f50
  name     "Quillbrook" -> "Quillbrook Preserve"        refuges/quillbrook.yaml: name
  region   region-harbor -> region-lakes                refuges/quillbrook.yaml: region
  - [IN_REGION]->(region-harbor)
  + [IN_REGION]->(region-lakes)                         manifests/refuges.py: Refuges.edges[0]
```

### Steps

1. `show.py`: the description of two compiled commits, from the ops of the record and the places of its facts. Size S.
2. Tests: a changed field, a changed rule, a record of one side only, and a changed key.

## A time limit for a transaction

### Today

- A transaction that waits for a lock of another program waits as long as the server allows. Neo4j has no limit by default.
- A deadlock is tried again for 30 seconds.
- A transaction that is larger than the memory of the server is refused, and the message names `--transaction-rows`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | Ctrl-C ends a wait at the next statement, or at once when pressed twice | | A job that nobody watches |
| B. `--timeout <seconds>` | The driver gives each transaction a limit. The database ends it, and nothing of it is stored | S | The right number: 5,000 rows take under a second on a laptop, and more on a busy server |
| C. A smaller transaction after a refusal for lack of memory | The load cuts the rest in half and goes on | M | A server that lacks memory for other reasons |

### Recommended

B, without a limit by default. A limit of the server ends as a refusal today, with the code of the database. C when a load has to run on servers whose memory its operator does not know.

### Steps

1. `transactions.py`: the limit on `begin_transaction`, and the two codes for an expired one as a refusal that can be tried again.
2. `__main__.py`: the option on `apply`, `load` and `clear`.
3. Tests on Neo4j: a lock that another session holds.

## Names of the settings

### Today

`LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD`, from the environment or `.env`. The database is the default one of the server, or that of `--database`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | A server that is not local has a setting named `LOCAL` |
| B. The names of `cypher-shell` | `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` and `NEO4J_DATABASE`, in place of the names of today | S | The Docker image of Neo4j takes each `NEO4J_*` variable for a setting of the server, so its container must not read the same file |
| C. Options for the address and the user | `--uri` and `--user`, with the password from the environment | S | |

### Recommended

B, before other programs rely on the names of today.

### Steps

1. `settings.py`, and the names in its messages.
2. `.env.example`, `docker-compose.yml`, `scripts/` and the guides.
3. Tests: each name, and the file against the environment.

## Amazon Neptune

### Today

graphstage writes to Neo4j 5, and nothing has run on Neptune. Its documentation, which no run has checked, differs in these points:

| graphstage uses | Neptune |
|---|---|
| A uniqueness constraint on `_key`, which finds a node and keeps it single | The id of a node is the only unique value |
| Bolt 5 or 6 of the current driver | Bolt up to 4.0. The driver shares only version 3.0 with it |
| A bookmark, which proves that a commit was stored | None |
| Lists, dates and times as properties | No lists, and one type for dates |
| A lock on the ledger, which lets one of two loads wait | Conflicts end one of the two |
| A user and a password | Signed requests on public addresses |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Neo4j only | A command that connects names the server and stops when it is no Neo4j | S | |
| B. A probe | A script sends each statement of graphstage to a cluster and reports what is accepted | S, and the cost of a cluster | |
| C. A second dialect | Statements, schema and connection for each kind of server | L | Lists, and the proof of a commit |

### Recommended

A. B when somebody has a cluster and a use for it, and C only after the probe.

### Steps for A

1. `db.py`: the name of the server from the first answer of the driver, checked before the constraints.
2. Tests: a driver that gives another name.

## Smaller gaps

| Gap | Today | Change |
|---|---|---|
| Two releases of graphstage on one database | `gse load` of an older release finds a graph of a newer compiler, and plans from the graph back to what it compiles itself | A refusal unless `--allow-rewind` is given |
| Relationships of other programs | They matter only when a load deletes a node, and nothing lists them before | `gse check --foreign` counts them by type |
| What was applied | The ledger has the commit and the number of loads | The time, the commit before, and the SHA-256 of the plan file, printed by `gse ledger --verbose` |
