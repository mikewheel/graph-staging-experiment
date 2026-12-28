# graphstage

graphstage keeps a graph database in step with a git repository of data files. The records of the graph are YAML and JSON files, which people and programs edit and git keeps. Rules beside them say which nodes and relationships they give, and graphstage writes the graph of each commit to Neo4j.

![Data files and manifests in a git repository are compiled into a plan, which is applied to Neo4j](docs/diagrams/overview.svg)

## An example

The data is one file for each record:

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
name: Quillbrook Preserve
opened: 1987-05-02
managers:
  - agency: agency-tamberly-lands
    role: owner
    since: 2019
```

```yaml
# agencies/tamberly.yaml
id: agency-tamberly-lands
name: Tamberly Lands
```

The rules are Python classes, one for the graph as a whole and one for each kind of node:

```python
# manifests/graph.py
from graphstage import EdgeRule, FieldIdentity, GraphRules, NodeManifest


class Graph(GraphRules):
    """The rules of the graph as a whole, all at their defaults."""


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")


class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    edges = [
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since")),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")
```

Together they give this graph:

```
(agency-tamberly-lands :Agency {id: "agency-tamberly-lands", name: "Tamberly Lands"})
(refuge-quillbrook :Refuge {id: "refuge-quillbrook", name: "Quillbrook Preserve", opened: 1987-05-02})
(refuge-quillbrook)-[MANAGED_BY {role: "owner", since: 2019}]->(agency-tamberly-lands)
```

The next commit changes `role: owner` to `role: partner`. The difference between the two commits compiles to a plan, which holds that one change:

```
$ gse plan HEAD~1 HEAD
Plan: 1a2b3c4 -> 5d6e7f8
Phase 3 — create edges / set edge props:
  ~ (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) set: role
Summary: 1 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

- **Declarations.** A few lines of rules cover any number of files. They also take folders as records, records inside the folder of another one, and lists of references. A method in Python covers what is left.
- **Review.** A plan needs no database. It lists the mistakes of a commit with file and place, so a pull request can be checked before it is merged.
- **One graph for several programs.** Other programs can add nodes and relationships of their own around those of graphstage, which leaves them alone.

## Use it

```bash
pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.4.0"
```

| Command | Does |
|---|---|
| `gse plan <from> <to>` | Prints the change between two commits and writes it to `plan.json` |
| `gse load` | Brings the database to the latest commit |
| `gse check` | Compares the database with its commit |
| `gse show <key or path>` | Prints what became of one record, or what changed in it between two commits |

| For | Read |
|---|---|
| A walk through a small repository | [Tutorial](docs/tutorial.md) |
| Building a graph from an empty folder, written for a coding agent | [AGENTS.md](AGENTS.md) |
| Every rule, command and error | [SPEC.md](SPEC.md) |

## Work on graphstage

Everything runs in a Docker container, so the computer needs three tools:

| Tool | Install |
|---|---|
| Docker with Compose v2 | Docker Desktop, or Docker Engine with the Compose plugin |
| [`just`](https://just.systems) | `brew install just`, `apt install just`, `winget install --id Casey.Just --exact` |
| git | |

### 1. Build the image

```bash
git clone https://github.com/mikewheel/graph-staging-experiment.git
cd graph-staging-experiment
just build
```

The image holds Python 3.14 and the packages of `requirements.txt`. The repository is mounted into the container, so only a change of `requirements.txt` or of the `Dockerfile` needs another build.

![just starts a dev container from the image, with the repository mounted, next to an optional Neo4j container](docs/diagrams/dev-environment.svg)

### 2. Start a database

```bash
cp .env.example .env     # set the three values below
just neo4j               # starts an empty Neo4j 5
just check-neo4j         # connects and says what it finds
```

| Database | Values for `.env` |
|---|---|
| The one of `just neo4j` | `NEO4J_URI=neo4j://neo4j:7687`, `NEO4J_USERNAME=neo4j`, `NEO4J_PASSWORD=graphstage` |
| One on the computer itself | `NEO4J_URI=neo4j://127.0.0.1:7687`, with its user and password |

The tests delete everything in the database that the settings name, so name one that holds nothing else. A variable of the shell wins over `.env`, so look at `NEO4J_URI` in your shell before you run `pytest` without the container.

`just neo4j` serves its browser at http://localhost:7474, and `just neo4j-down` removes it with its data. Compiling and most of the tests need no database.

### 3. Run the tests

```bash
just test                        # all of them
just test -m "not neo4j"         # without a database
just test tests/test_plan.py     # one file, or any other argument of pytest
```

The database tests are skipped when the settings name no server, when nothing answers there, or when `NEO4J_DATABASE` is set.

### 4. Try the commands

```bash
just fixture             # builds the demo repository under fixtures/
just shell               # opens a shell in the container
```

In that shell, `python -m graphstage` is the `gse` command:

```bash
cd fixtures/people-and-teams
python -m graphstage plan 8bf7629 80d6760
python -m graphstage load d40eddd
```

The [tutorial](docs/tutorial.md) goes on from here.

### Everyday tasks

`just` lists every recipe.

| Task | Recipe |
|---|---|
| Check the layout of the Python files, or correct it | `just layout`, `just layout-fix` |
| Build the docs site | `just docs` |
| Draw the diagrams again | `just diagrams` |
| Write the expected plans of the tests again | `just goldens` |
| Check an upgrade from the last release | `just check-upgrade` |
| Open the notebook, or run it and keep its output | `just notebook`, `just nb-exec` |
| Debug a file in VS Code | `just debug <file>`, then the launch configuration "Attach to Docker (port 5678)" |

VS Code can also open the repository in the container, with "Dev Containers: Reopen in Container". Without Docker, `pip install -e ".[apply,test,docs]"` and `pytest` work in any environment with Python 3.12 or newer.

### Troubleshooting

| Symptom | Do |
|---|---|
| `just check-neo4j` fails | Start the database, or correct `.env`. A shell that was open before `.env` changed keeps the old values |
| On Linux, the container cannot reach a Neo4j on the computer | Set its `server.bolt.listen_address` to the address of Docker's bridge, usually `172.17.0.1:7687` |
| The database tests are skipped | See the reason at the end of the output of `just test` |
| Files under `fixtures/` cannot be changed on Linux | The container wrote them as root. `just fixture` replaces them |

## Where things are

| Path | Holds |
|---|---|
| [graphstage/](graphstage/README.md) | The package: the compiler, the database side and the `gse` command |
| [tests/](tests/README.md) | The tests, and the demo repository that they build |
| [tools/](tools/README.md) | Programs that write the demo repository, the expected plans and the diagrams, and the layout check |
| [scripts/](scripts/README.md) | Checks of the database connection and of its driver |
| [notebooks/](notebooks/README.md) | Two commits of the demo repository, step by step |
| [docs/](docs/README.md) | The docs site |
| [plans/](plans/README.md) | What graphstage lacks, with options for each part |
| `TODO.md` | Pending work, in the order of its priority |
