# Operations

| Feature | Recommended | Size |
|---|---|---|
| [Plans that go back or delete much](#plans-that-go-back-or-delete-much) | The guards of `gse load` for `gse plan` and `gse apply` | S |
| [Checking against a plan file](#checking-against-a-plan-file) | `gse check plan.json`, which runs no manifest | S |
| [Names of the settings](#names-of-the-settings) | The names that `cypher-shell` reads, and one for the database | S |
| [Amazon Neptune](#amazon-neptune) | Neo4j only, until somebody has a cluster and a use for it | S, then L |
| [Smaller gaps](#smaller-gaps) | Four fixes | S to M |

## Plans that go back or delete much

### Today

- `gse load` refuses a commit that does not come after the one in the ledger, a commit without nodes, and a load that deletes more than 100 nodes and more than half of the graph.
- `gse plan` compares any two commits. A wrong ref gives a plan that deletes nodes, with status 0 and no word about the direction.
- `gse apply` applies such a plan without a question. The workflow [in three jobs](../docs/ci.md#keep-the-password-away-from-the-manifests) has a check of its own for the direction, and none for the number of deletes.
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
| A. As today | Nothing | | The workflow [in three jobs](../docs/ci.md#keep-the-password-away-from-the-manifests) has no check |
| B. `gse check plan.json` | Compares the graph with the plan that `gse plan --init <commit>` wrote | S | The file is as large as the graph: 232 bytes for each op |

### Recommended

B, once somebody uses that workflow.

### Steps

1. `load.py`: the comparison takes a graph and a commit, from a compile or from `apply_ops` over an empty graph.
2. `__main__.py`: a file name in place of a ref.
3. Tests: equal, different, and a plan of another commit.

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
| A server with little memory | A transaction that is larger than its memory is refused, and the message names `--transaction-rows` | The load cuts the rest in half and goes on, as `gse clear` does |
| What was applied | The ledger has the commit and the number of loads | The time, the commit before, and the `sha256` of the plan, printed by `gse ledger --verbose` |
