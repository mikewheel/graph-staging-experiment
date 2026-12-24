# Operations

| Feature | Recommended | Size |
|---|---|---|
| [Reading the ledger](#reading-the-ledger) | `gse ledger` prints the commit the database is at | S |
| [First load as a plan file](#first-load-as-a-plan-file) | `gse plan --init` writes the plan and `gse apply plan.json` loads it | S |
| [Checking the database](#checking-the-database) | `gse check` compares the database with a first-load plan | M |
| [Database name and settings](#database-name-and-settings) | A `--database` flag, the variable names `cypher-shell` reads, and the target printed before a write | S |
| [Tests in CI](#tests-in-ci) | Three jobs: the tests on each Python, the database tests, and the docs | S |
| [CI for a data repository](#ci-for-a-data-repository) | A documented workflow that plans without secrets and applies the plan file | S to write, M to prove |

## Reading the ledger

[Commands](loading.md#commands) has `gse ledger`, for every repository, and [Loads in several transactions](loading.md#loads-in-several-transactions) lists the fields the ledger gains.

### Today

- The commit the database is at is the `applied_ref` property of the `(:_StagingMeta)` node. `gse apply` compares it with the plan's starting commit, and no command prints it.
- `gse plan` takes both commits as arguments. A plan that starts from another commit than the ledger's is refused at apply, with a message that names the commit to plan from.
- `gse plan` reads git only, so it runs without a database and without credentials.
- The data repository of `AGENTS.md` carries a script whose `--ledger` flag prints the commit.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `gse ledger` | Prints the full commit id, and exits with an error for a database that has no ledger or several. `gse plan "$(gse ledger)" HEAD` replaces the script | S | |
| B. `gse status` | The ledger's commit, the commits between it and `HEAD`, the node and edge counts, and the server and database that were read | S to M | Needs the repository for the commit count |
| C. `gse plan --from-ledger <to>` | `gse plan` reads the ledger itself | S | The database password enters the process that runs [manifest code](trust.md#manifest-code) |
| D. `gse sync <to>` | Reads the ledger, compiles and applies in one command | S | The same, and nobody reads the plan before it runs |

### Recommended

A. `gse plan` keeps its two refs, so planning needs no credential.

### Steps

1. `db.py`: `read_ledger(driver, database)` returns the refs of the ledger nodes without taking the lock.
2. `__main__.py`: the `ledger` subcommand. The settings, the driver and the mapping of database errors move out of `_cmd_apply` into a function both commands use.
3. Tests with a database: one ledger, none, and two.
4. `AGENTS.md` and `tests/test_agents_guide.py`: step 10 uses `gse ledger`, and `check_graph.py` loses `--ledger`.
5. `SPEC.md` §10 and `graphstage/README.md`.

### Decide

- Whether a database with no ledger gets an exit status of its own, so that a script can tell it from a database it cannot reach.

## First load as a plan file

A first load is a plan from nothing that `gse plan --init` writes and `gse apply` loads ([Loads in several transactions](loading.md#loads-in-several-transactions)), in format 1 for a commit without `GraphRules`. `gse apply --init` stays as the first load in one transaction in the first release, and for a commit without `GraphRules`.

### Today

- `gse apply --init <ref>` compiles the commit and loads it in one command, so there is no plan to read before the load.
- It is the one command that runs manifest code while it holds the database password.
- The plan format already describes a first load: `from_ref` is null, `build_init_plan` makes such a plan and `cold_start` applies one. `gse plan` cannot write it, and `gse apply plan.json` refuses it.
- `AGENTS.md` previews a first load with `gse plan empty HEAD`, where `empty` tags a first commit that holds no data files.

### Change

`gse plan --init <ref>` writes the plan of a first load, and `gse apply plan.json` loads a plan with no `from_ref` into a database that has no ledger. Size S.

### Steps

1. `__main__.py`: `--init REF` on `plan`, in place of the two refs. The printed plan names an empty database as its start.
2. `__main__.py`: `gse apply plan.json` passes a plan without `from_ref` to `cold_start`.
3. Tests: the command line of both steps, and with a database, a first-load plan applied to an empty database and refused by a loaded one.
4. `AGENTS.md`: steps 4, 8 and 9 lose the `empty` tag and load from the plan file.

### Decide

- Whether `gse apply --init` stays as a short form. Without it, no command both runs manifest code and connects to a database.

## Checking the database

[Check and repair](loading.md#check-and-repair) builds option A as `gse check`, for every repository. For a repository that declares `GraphRules` it compares relationship properties and leaves out the nodes and relationships of other programs. Option B stays possible, since a plan from nothing lists the whole graph.

### Today

- No `gse` command compares the database with a commit.
- An apply does not notice a database that was edited by hand: a statement that matches no node changes nothing and reports nothing.
- `check_graph.py` in `AGENTS.md` compares every `_Staged` node, and every relationship between two of them, with the graph of the ledger's commit. It counts a property or a label the compiler did not write as a difference, which suits a database that holds nothing else.
- An apply keeps data of other origin: a property the compiler did not write stays until a commit gives the node one of that name, and nodes without `_Staged` are left alone. The database does not record which properties the compiler wrote, so a property the commit does not give is either someone's addition or a leftover, and a check cannot tell which.
- A first-load plan lists every node with its labels and properties, and every edge, so it describes the whole graph of a commit in one file.
- The cost is one compile and one read of the graph. Compiling 10,000 files takes 1.7 s, and reading 20,000 nodes back took 0.6 s.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `gse check` with the repository | Reads the ledger, compiles that commit and compares | M | Runs manifest code in a process that holds the database password |
| B. `gse check plan.json` | Compares the database with a first-load plan, and the ledger with the plan's commit: `gse plan --init "$(gse ledger)"`, then `gse check plan.json`. The command that connects reads a file and runs no manifest | M | Two commands, which a `just` recipe can join |
| C. Row counts at apply | Each statement reports the rows it matched, as part of [batched apply](scale.md#apply-in-batches) | Part of that work | Sees only the nodes and edges a plan touches |

What the check reports:

| Finding | Result |
|---|---|
| A node or an edge of the commit is missing | Fails |
| A `_Staged` node that the commit does not hold | Fails |
| A label or a property of the commit is absent or has another value, with `1`, `1.0` and `true` told apart | Fails |
| A property or a label on a managed node, or a relationship between two managed nodes, that the commit does not give | Listed as extra, and fails under `--strict` |
| Nodes without `_Staged`, and their relationships | Not read |

### Recommended

B, after `gse ledger` and the first load as a plan file. C comes with batched apply and covers the time between two checks.

### Steps

1. `graphstage/check.py`: read the managed nodes and their relationships in pages, and compare them with the ops of a first-load plan. The value comparison of `tests/support/graph_snapshot.py` moves into the package, and the tests import it from there.
2. `__main__.py`: the `check` subcommand with `--strict`. Exit status 0 for an equal graph, 1 for differences and 2 for an error.
3. Tests with a database: an equal graph, one test per row of the table, and a ledger at another commit than the plan's.
4. `AGENTS.md`: `check_graph.py` shrinks to the reset and the list of files that no manifest matches.

### Decide

- Whether `--strict` is the default. It fits a database that holds only the graph.
- Whether a failed check should offer a repair. Today the repair is a rebuild.

## Database name and settings

Each command of [Commands](loading.md#commands) that connects takes `--database` and prints its target on standard error.

### Today

- `cold_start` and `apply_plan` take a `database` argument. The command line never passes one, so every command uses the server's default database.
- The settings are `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD`, read from the environment and `./.env`. An unset address means `neo4j://127.0.0.1:7687`.
- Inside a container, a local address is replaced with `host.docker.internal`.
- `gse apply` names the server only when a connection fails. A repository whose `.env` gives `LOCAL_NEO4J_URI` to another Neo4j of its own gets that server as the target of `gse apply --init`, with exit status 0 and no address printed.
- Neo4j Community has one user database, so a test against a second database needs the Enterprise image.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `--database` | A flag on every command that connects, with a variable as the fallback | S | |
| B. The names `cypher-shell` reads | `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` and `NEO4J_DATABASE`. The `LOCAL_NEO4J_*` names stay as aliases, and the new names win | S | The Neo4j image reads every `NEO4J_*` variable as a server setting and refuses to start on `NEO4J_DATABASE`, so the file must stay out of the server's container |
| C. The target on screen | `gse apply` prints the server, the database and the user before it writes, after the host rewrite | S | |
| D. No default address | An unset address is an error | S | Breaks a setup that relies on the default |
| E. Flags for the address and the user | `--uri` and `--user`, with the password from the environment or a file | S | A third place to set the same thing |

### Recommended

A, B and C.

### Steps

1. `db.py`: `Neo4jSettings.database`, and both families of names in `resolve_settings`.
2. `__main__.py`: `--database` on every command that connects, and the target line.
3. Tests: which name wins, and the flag reaching `driver.session(database=...)` through a driver that records its calls.
4. `.env.example`, `docker-compose.yml`, `scripts/check_neo4j.py`, `README.md` and `AGENTS.md`.

### Decide

- Whether the `LOCAL_NEO4J_*` names stay for good.
- Whether an unset address becomes an error (D).

## Tests in CI

### Today

- `.github/workflows/docs.yml` is the only workflow. It builds the docs site on a push to `main` and deploys it to GitHub Pages. No workflow runs the tests.
- Some of the tests need a database. They skip when `LOCAL_NEO4J_URI` is not set or nothing answers there, so a run that cannot reach its database passes. They wipe the database they are pointed at.
- `pytest` comes from `requirements.txt`, which the dev image installs. `pyproject.toml` has the extras `apply` and `docs`, and none for the tests.
- The package asks for Python 3.12 or newer. The suite passes on 3.12, 3.14 and 3.15 on Linux, with a database.
- `docs.yml` pins `actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-pages-artifact@v3` and `actions/deploy-pages@v4`. The current majors are v7, v7, v5 and v5.
- The docs build passes with warnings as errors, and the workflow builds without that flag.
- The layout check runs by hand, as `just layout`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. One job | The tests that need no database, on one Python | S | The apply path, and the other Python versions |
| B. Three jobs | The tests without a database on Python 3.12 to 3.15. The database tests against a Neo4j service container. The docs build with `-W`, and the layout check | S | |
| C. More axes | A second Neo4j release line, coverage, and the scale benchmark on a schedule | M | |

Parts of B:

| Part | Choice |
|---|---|
| Install | A `test` extra in `pyproject.toml`, and `pip install -e ".[apply,test]"` |
| Database | `services: neo4j` with the `neo4j:5` image and a `NEO4J_AUTH` password of 8 characters or more, and a step that waits until `scripts/check_neo4j.py` exits with 0 |
| Skips | A variable that makes `tests/conftest.py` fail where it skips, set in the database job |
| Triggers | `pull_request`, and `push` to `main`, with `permissions: contents: read` |
| Pins | The current majors, in `docs.yml` too |
| Merging | The three jobs as required checks on `main` |

### Recommended

B.

### Steps

1. `pyproject.toml`: the `test` extra. `requirements.txt` keeps the dev image's list.
2. `tests/conftest.py`: the variable that turns a skip into a failure, with a test.
3. `.github/workflows/tests.yml` with the three jobs, and the new pins and `-W` in `docs.yml`.
4. `tests/README.md`: what CI runs.

### Decide

- Whether the database job is required for a merge from its first day.
- Whether a newer Neo4j release line joins the matrix. `neo4j:5` is the 5.26 line, and newer servers carry calendar versions.

## CI for a data repository

### Today

- `AGENTS.md` describes the procedure by hand: commit, plan from the ledger's commit, read the summary, apply, check.
- `gse plan` exits with status 2 for a plan that holds errors and writes the plan to a file, which is what a workflow needs from it. A workflow also needs the ledger's commit, which `gse ledger` would give.
- `gse plan` reads both commits from the local clone. A shallow clone that lacks the ledger's commit fails with `does not name a commit in this repository`.
- GitHub passes no secrets to a workflow that a pull request from a fork triggers, and `gse plan` needs none.
- No such workflow has run on GitHub.

### Change

A page under `docs/` with a workflow to copy:

| Job | Trigger | Secrets | Does |
|---|---|---|---|
| Check | `pull_request` | None | Checks out the test merge with its first parent, runs `gse plan HEAD^1 HEAD`, fails on errors, and puts the printed plan in the job summary |
| Ledger | `push` to `main` | Database | Runs `gse ledger` without a checkout, and passes the commit on |
| Plan | After Ledger | None | A full clone, `gse plan <ledger> <pushed commit>`, and `plan.json` as an artifact |
| Apply | After Plan | Database, behind an environment that can ask for approval | Downloads the artifact and runs `gse apply plan.json` without a checkout |

| Part | Choice |
|---|---|
| Two pushes close together | One `concurrency` group for Ledger, Plan and Apply, without cancelling. A plan that went stale is refused by the ledger check, and the next run plans from where the database is |
| The plan of the pull request | A preview. The plan that is applied is compiled after the merge, from the ledger's commit |
| Guards | The direction and the delete limit of [History shapes](history-and-backends.md#history-shapes), and the count of new pending references of [Pending references](identity.md#pending-references), fit the Check and Plan jobs once they exist |

Manifest code runs in Check and Plan, which hold no secret. Apply and Ledger hold the secret and run no code of the repository.

### Steps

1. `gse ledger`, from [Reading the ledger](#reading-the-ledger).
2. The workflow, run in a scratch data repository against a throwaway database: a pull request from a branch, one from a fork, two pushes close together, and a plan with an error.
3. `docs/ci.md` with the workflow, linked from `AGENTS.md`.

### Decide

- Whether Apply waits for a person. An environment with required reviewers gives the approval step.
- Whether the workflow ships as a reusable workflow of this repository once a second data repository uses it.
