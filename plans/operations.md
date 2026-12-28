# Operations

| Feature | Recommended | Size |
|---|---|---|
| [Guards of a load](#guards-of-a-load) | One guard, against a step back to an older commit | S |
| [Checking against a plan file](#checking-against-a-plan-file) | `gse check plan.json`, which runs no manifest | S |
| [Names of the settings](#names-of-the-settings) | The names that `cypher-shell` reads, and one for the database | S |
| [Amazon Neptune](#amazon-neptune) | A probe on a cluster, then statements for a second kind of server | S, then L |
| [Smaller gaps](#smaller-gaps) | Four fixes | S to M |

## Guards of a load

### Today

| Guard of `gse load` | Refuses | Lifted by |
|---|---|---|
| A step back | A commit that does not come after the one in the ledger | `--allow-rewind` |
| Many deletes | A load that deletes more than 100 nodes and more than half of the graph | `--max-deletes N` |
| An empty graph | A commit without nodes, over a graph that has some | `--allow-empty` |

`gse plan` compares any two commits, and `gse apply` applies any plan that starts at the commit of the database.

A graph that was loaded from the wrong commit is loaded again from the right one, because git has every version of it. What a load can destroy for good is what other programs put on a node that it deletes. For their relationships there is `foreign_relationships`: `"fail"`, the default, refuses such a load. Labels and properties that somebody added to the node go with it.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | A repository that deletes much on purpose passes an option |
| B. The step back alone | The other two guards go, with `--max-deletes` and `--allow-empty` | S | A commit that deletes most of the graph by mistake is loaded, and only the plan and the output of the load show it |
| C. No guard | The one against a step back goes too, with `--allow-rewind` | S | Two jobs that load `main` at the same time: when the one for the older commit comes second, it takes the graph back, and nothing brings it forward until the next merge |
| D. The same guards for `gse apply` | `gse apply` refuses what `gse load` refuses | S to M | |

### Recommended

B. The size of a change says nothing about whether it is meant. The order of two jobs is not something that the author of a commit can see.

### Steps

1. `load.py`, `__main__.py`: the two guards and their options go.
2. `SPEC.md`, `AGENTS.md`, `docs/ci.md`: the options, and one line that a plan runs in any direction.
3. Tests: a commit without nodes, and a load that deletes all nodes but one.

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

B, then C with what the probe finds.

### Steps

1. `scripts/neptune_probe.py`: each statement of `statements.py`, `constraints.py` and `ledger.py`, two loads at the same time, and a connection that is cut during a commit.
2. A form for lists. A text such as `["a", "b"]` is stored, and a query cannot search it with `IN`.
3. A way to see that a commit was stored, such as reading the counter of the ledger again.
4. `db.py`: the address with signed requests. `statements.py`: a second set of statements.
5. Tests: the load tests of today against both servers.

## Smaller gaps

| Gap | Today | Change |
|---|---|---|
| Two releases of graphstage on one database | `gse load` of an older release finds a graph of a newer compiler, and plans from the graph back to what it compiles itself | A refusal unless `--allow-rewind` is given |
| Relationships of other programs | They matter only when a load deletes a node, and nothing lists them before | `gse check --foreign` counts them by type |
| A server with little memory | A transaction that is larger than its memory is refused, and the message names `--transaction-rows` | The load cuts the rest in half and goes on, as `gse clear` does |
| What was applied | The ledger has the commit and the number of loads | The time, the commit before, and the `sha256` of the plan, printed by `gse ledger --verbose` |
