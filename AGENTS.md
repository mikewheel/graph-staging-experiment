# Building a knowledge graph with graphstage

Instructions for a coding agent asked to build or update a knowledge graph with graphstage. The result is a git repository of data files and a Neo4j database that holds the graph of its latest commit. To work on graphstage itself, start from [README.md](README.md).

## What gets built

| Part | What it is |
|---|---|
| Data repository | A git repository with one YAML or JSON file per node, and Python classes under `manifests/` that give the files their labels, keys and relationships |
| Database | A Neo4j 5 database that holds the graph of one commit, and a ledger node that records which commit |
| `gse` | The command that compiles a commit, or the change between two commits, and applies the result in one transaction |

`gse` reads commits, so an edit that is not committed is in no plan.

## Procedure

| Starting point | Steps |
|---|---|
| A new graph | 1 to 9 |
| A data repository and a loaded database that already exist | In a clone of the repository: the `venv` and `pip` lines of 1, the `.env` of 2, 3 if the script is missing or the version of graphstage has changed, then 10 |

Run every command from the root of the data repository.

### 1. Create the repository and install graphstage

Needs git and Python 3.12 or newer.

```bash
mkdir my-graph && cd my-graph
git init -b main
python3 -m venv .venv
.venv/bin/pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.2.1"
.venv/bin/gse --help
printf '.env\n.venv/\nplan.json\nplan.txt\n' > .gitignore
```

With a checkout of graphstage at hand, install from it instead: `.venv/bin/pip install "/path/to/graph-staging-experiment[apply]"`.

If `git commit` asks for an identity, set the operator's with `git config user.name` and `git config user.email` in this repository.

### 2. Connect a database

Use a database that holds nothing else. To start one with Docker:

```bash
python3 -c "import secrets; print('LOCAL_NEO4J_URI=bolt://127.0.0.1:7687\nLOCAL_NEO4J_USER=neo4j\nLOCAL_NEO4J_PASSWORD=' + secrets.token_hex(12))" > .env
chmod 600 .env
PASSWORD=$(grep '^LOCAL_NEO4J_PASSWORD=' .env | cut -d= -f2)
docker run -d --name my-graph-neo4j \
  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
  -e NEO4J_AUTH=neo4j/$PASSWORD -v my-graph-neo4j:/data neo4j:5
for attempt in $(seq 60); do
  docker exec my-graph-neo4j cypher-shell -u neo4j -p "$PASSWORD" "RETURN 1" >/dev/null 2>&1 && break
  sleep 2
done
docker exec my-graph-neo4j cypher-shell -u neo4j -p "$PASSWORD" "RETURN 1"
```

The last command prints `1` once the database answers, which takes about ten seconds.

For a database you were given, write its address, user and password into `.env` under the same three names.

| Point | Detail |
|---|---|
| Port 7474 or 7687 is taken | Another database is listening there. Remove the container that the failed command left with `docker rm my-graph-neo4j`, publish another host port, such as `-p 127.0.0.1:7688:7687`, and put the port for 7687 in the URI |
| Scheme | `bolt://` and `neo4j://` both work for a single server |
| Where the settings are read | `gse apply` and the check script read `.env` in the current folder. Environment variables of the same names win over the file |
| A password with a space, a quote, `#` or `${` | Set it as `LOCAL_NEO4J_PASSWORD` in the environment, because these have a meaning of their own in `.env` |
| Inside a container | A `localhost` or `127.0.0.1` address is replaced with `host.docker.internal` |
| Other data in the database | graphstage touches only nodes labelled `_Staged`, the relationships between them, and its ledger node, `_StagingMeta`. A relationship that something else wrote between two of those nodes is deleted with the graph's own edge of that type and direction |
| Starting the container again from nothing | `docker rm -f my-graph-neo4j` and `docker volume rm my-graph-neo4j`. The volume holds the password the database was created with |

### 3. Add the check script

Save this as `check_graph.py` in the repository root.

| Command | Does |
|---|---|
| `.venv/bin/python check_graph.py` | Compares the managed nodes of the database, and the relationships between them, with the graph of the commit its ledger records. Exit status 0 means the two are equal and the ledger is at `HEAD`. Properties of relationships are left out, because graphstage writes none |
| `.venv/bin/python check_graph.py --ledger` | Prints the commit the database is at |
| `.venv/bin/python check_graph.py --reset` | Deletes the ledger and the graph's nodes, with every property and relationship on them, whoever wrote it. Other nodes stay |

```python
"""Compare the Neo4j database with the graph its ledger commit implies.

Run from the root of the data repository:

    python check_graph.py            exit status 0 when the database equals HEAD
    python check_graph.py --ledger   print the commit the database is at
    python check_graph.py --reset    delete the graph and its ledger
"""

import sys
from collections import Counter

import pygit2
from neo4j import GraphDatabase

from graphstage import FileContext, GraphStageError, TreeView, load_manifests, materialize
from graphstage.db import resolve_settings

LEDGER = "MATCH (m:_StagingMeta) RETURN m.applied_ref AS ref"
NODES = "MATCH (n:_Staged) RETURN n._key AS key, labels(n) AS labels, properties(n) AS props"
EDGES = "MATCH (a:_Staged)-[r]->(b:_Staged) RETURN a._key AS src, type(r) AS type, b._key AS dst"
DELETE_SOME = (
    "MATCH (n) WHERE n:_Staged OR n:_StagingMeta "
    "WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS deleted"
)


def facts(labels, props):
    """Labels and properties in a form that tells 1, 1.0 and True apart."""
    shown = {
        name: repr(value)
        for name, value in props.items()
        if name != "_key"
    }

    return sorted(set(labels) - {"_Staged"}), shown


def difference(key, want, have):
    parts = []

    if want[0] != have[0]:
        parts.append(f"labels are {have[0]}, the commit gives {want[0]}")

    for name in sorted(want[1].keys() | have[1].keys()):
        ours, theirs = want[1].get(name, "absent"), have[1].get(name, "absent")

        if ours != theirs:
            parts.append(f"{name} is {theirs}, the commit gives {ours}")

    return f"node {key!r}: " + "; ".join(parts)


def repeated(kind, found):
    return [
        f"{kind} {name!r} is in the database {times} times"
        for name, times in Counter(found).items()
        if times > 1
    ]


def unmatched_files(repo, ref):
    """The data files of a commit, and those of them that no manifest matches."""
    tree = TreeView(repo, ref)
    manifests = load_manifests(repo, tree)
    paths = tree.data_paths()
    unmatched = [
        path
        for path in paths
        if not any(
            loaded.manifest.matches(FileContext(path, tree.read(path), tree=tree))
            for loaded in manifests
        )
    ]

    return paths, unmatched


def main():
    settings = resolve_settings()
    repo = pygit2.Repository(".")

    with GraphDatabase.driver(settings.uri, auth=(settings.user, settings.password)) as driver:
        if "--reset" in sys.argv:
            while driver.execute_query(DELETE_SOME).records[0]["deleted"]:
                pass

            print("deleted the graph and its ledger")

            return 0

        ledger = [
            record["ref"]
            for record in driver.execute_query(LEDGER).records
        ]

        if len(ledger) != 1 or not ledger[0]:
            return (
                f"FAIL: a loaded graph has one ledger node with a commit, and this database has "
                f"{len(ledger)}: {ledger} (`gse apply --init HEAD` loads an empty database)"
            )

        if "--ledger" in sys.argv:
            print(ledger[0])

            return 0

        nodes = driver.execute_query(NODES).records
        edges = [
            (record["src"], record["type"], record["dst"])
            for record in driver.execute_query(EDGES).records
        ]

    found_nodes = {
        record["key"]: facts(record["labels"], record["props"])
        for record in nodes
    }
    found_edges = set(edges)

    try:
        commit = materialize(repo, ledger[0])
    except GraphStageError as exc:
        return f"FAIL: cannot build the graph of the commit the database is at: {exc}"

    wanted_nodes = {
        key: facts(node.labels, node.props)
        for key, node in commit.nodes.items()
    }
    paths, unmatched = unmatched_files(repo, ledger[0])
    head = str(repo.revparse_single("HEAD").id)
    problems = repeated("node", [record["key"] for record in nodes]) + repeated("edge", edges)

    if ledger[0] != head:
        problems.append(f"the database is at {ledger[0][:7]} and HEAD is {head[:7]}: plan and apply that range")

    for key in sorted(wanted_nodes.keys() - found_nodes.keys()):
        problems.append(f"node {key!r} is missing from the database")

    for key in sorted(found_nodes.keys() - wanted_nodes.keys(), key=str):
        problems.append(f"node {key!r} is in the database and not in the commit")

    for key in sorted(wanted_nodes.keys() & found_nodes.keys()):
        if wanted_nodes[key] != found_nodes[key]:
            problems.append(difference(key, wanted_nodes[key], found_nodes[key]))

    for edge in sorted(commit.edges - found_edges):
        problems.append(f"edge {edge} is missing from the database")

    for edge in sorted(found_edges - commit.edges, key=str):
        problems.append(f"edge {edge} is in the database and not in the commit")

    print(f"ledger  {ledger[0]}")
    print(f"nodes   {len(nodes)} in the database, {len(wanted_nodes)} in the commit")
    print(f"edges   {len(edges)} in the database, {len(commit.edges)} in the commit")
    print(f"files   {len(paths)} data files, {len(unmatched)} matched by no manifest")

    for path in unmatched[:20]:
        print(f"  not in the graph: {path}")

    for problem in problems[:20]:
        print(f"FAIL: {problem}")

    if len(problems) > 20:
        print(f"FAIL: and {len(problems) - 20} more")

    return 1 if problems else 0


sys.exit(main())
```

### 4. Make the first commit

```bash
git add .gitignore check_graph.py
git commit -q -m "Set up the repository"
git tag empty
```

The commit holds no data files, so its graph is empty. `gse plan empty HEAD` therefore compiles everything a later commit holds, and needs no database.

With `AGENTS.md` at hand as a file, copy it into the repository, so that a later session there starts from it.

### 5. Model the graph

Settle these before writing files:

| Decide | Rule |
|---|---|
| Node types | One folder of data files and one manifest module per type: `people/` and `manifests/people.py` |
| Label | A name of letters, digits and underscores that starts with a letter, such as `Person` |
| Key | An `id` field in every file. Keys share one namespace across all types, so give ids a type prefix: `person-alice`, `team-analytics`. Derive an id from a stable identifier in the source, so that a regenerated file keeps its key |
| Properties | The top-level fields of the file: strings, integers, floats and booleans |
| Relationship | A field on the source node that holds the key of the target, declared with an `EdgeRule`. The edge runs from the file that holds the field to the target |

| Situation | Model |
|---|---|
| A node points at one other node, as a person at a team | One field and one `EdgeRule` |
| A node points at a few others, as a paper at its authors | Numbered fields, `author_1` to `author_5`, and one rule per field made in a loop. The number records the order. A file leaves out the fields it does not need, and a field past the last declared number gives no edge and no error, so declare more numbers than the data uses |
| An open number of targets, or a relationship with properties of its own, such as a role or a source | A node per relationship: `memberships/alice-analytics.yaml` holds `id`, `person`, `team` and `role`, and its manifest declares two rules |
| A reference that can point at several types | One more manifest with no `identity` that gives those types a shared label, and a rule whose `target` is that manifest's module |
| A second label that only some files of a folder get | One more manifest with no `identity` and a predicate on the folder and the content: `ctx.path.startswith("people/") and "employee_no" in ctx.data()` |
| A list of plain values, such as tags | One string with a separator, or a node per value when the values should be shared between nodes |
| A date or a time | An ISO 8601 string |
| A value that is missing | Leave the field out |
| A reference whose target is not in the source data | Leave the field out and name it in the report. `on_missing="defer"` suits a target that a later commit will add |

Take a few files of each type through steps 6 to 9 before writing the rest.

### 6. Write the manifests

```python
# manifests/people.py
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [
        EdgeRule(field="team", type="MEMBER_OF", target="teams"),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
```

```python
# manifests/teams.py
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
```

| Part | Rule |
|---|---|
| File | `manifests/<dataset>.py`, directly under `manifests/`. Every `.py` file there defines at least one `NodeManifest` subclass at the top level |
| Imports | The standard library, `graphstage` and installed packages. A relative import and an import of another file of the repository are refused, so a manifest module holds all the code it needs |
| `label` | Required. Letters, digits and underscores, starting with a letter. `_Staged` and `_StagingMeta` are reserved |
| `identity` | `FieldIdentity("id")` takes the key from the `id` field. `None`, the default, suits a manifest that adds a label to files another manifest keys. Every manifest that matches a file and declares an identity must give the same key, and a file that none of them keys gets its path as its key |
| `EdgeRule.field` | The field that holds the key of the target. A file without the field gets no edge |
| `EdgeRule.type` | The relationship type, with the same spelling rule as a label. Use upper case: `MEMBER_OF` |
| `EdgeRule.target` | The module name of the target's manifest: `"teams"` for `manifests/teams.py`. The target node must carry a label from that module |
| `EdgeRule.on_missing` | `"fail"`, the default, makes a reference with no target an error. `"defer"` lists it as pending in every plan and creates the edge in the commit that adds the target |
| `on_delete` | `"block"`, the default, refuses to delete a node that a remaining file still refers to. `"cascade"` allows the delete, and the remaining reference is then judged by its own rule: an error under `on_missing="fail"`, pending under `"defer"`. Every manifest that matches the file has to say `"cascade"`, also one that only adds a label |
| `matches(self, ctx)` | Returns exactly `True` or `False`: write `"email" in ctx.data()`, or wrap an expression in `bool()`. `ctx.path` is the file's path from the repository root, and `ctx.data()` is its fields as a dict |
| Purity | The same commit must give the same answers: no clock, network, file access or randomness, and no state kept between calls |

Match by folder: a predicate on content alone also matches any other YAML or JSON file of the repository that has the field, such as a configuration file.

Two of the models of step 5 in code:

```python
# manifests/papers.py, for papers with up to five authors: one rule per numbered field
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Papers(NodeManifest):
    label = "Paper"
    identity = FieldIdentity("id")
    edges = [
        EdgeRule(field=f"author_{n}", type="WRITTEN_BY", target="people")
        for n in range(1, 6)
    ]

    def matches(self, ctx):
        return ctx.path.startswith("papers/")
```

```python
# manifests/entities.py, a label that people and organizations share: a rule
# with target="entities" accepts either as its target
from graphstage import NodeManifest


class Entities(NodeManifest):
    label = "Entity"

    def matches(self, ctx):
        return ctx.path.startswith(("people/", "organizations/"))
```

### 7. Write the data files

```yaml
# people/alice.yaml
id: person-alice
name: Alice Nguyen
team: team-analytics
```

```yaml
# teams/analytics.yaml
id: team-analytics
name: Analytics
```

| Rule | Detail |
|---|---|
| One file per node | Any path outside `manifests/` that ends in `.yaml`, `.yml` or `.json`. Every other file is ignored |
| Shape | A flat mapping of field names to values, in UTF-8 |
| Values | Strings, integers that fit 64 bits, finite floats and booleans. A list, a nested mapping, a null or an empty value is an error |
| Field names | Strings, each once per file. `_key` is reserved |
| `.json` | Strict JSON |
| `.yaml`, `.yml` | YAML 1.1, which reads some unquoted text as another type |

| Unquoted YAML | Read as | Write |
|---|---|---|
| `yes`, `no`, `on`, `off`, `true`, `false`, also capitalized or in upper case | A boolean | `"yes"` for the string |
| `0123`, `1_000`, `0x1F` | The integers 83, 1000 and 31 | `"0123"` |
| `2024-01-15` | A date, which is an error | `"2024-01-15"` |
| `12:30:00` | The integer 45000 | `"12:30:00"` |
| `~`, `null`, or nothing after the colon | A null, which is an error | Leave the field out |

For more than a handful of files, generate them with a script kept in the repository outside `manifests/`:

- Write each file with `yaml.safe_dump(fields, sort_keys=True, allow_unicode=True)` or `json.dumps(fields, indent=2, sort_keys=True, ensure_ascii=False)`. Both quote what needs quoting. PyYAML is installed with graphstage.
- Turn dates into strings, and drop fields whose value is empty, before dumping.
- Make the script give the same files on every run: the same ids, paths and field order.

A string field with no rule whose value is the path of a data file in the commit, such as `mentor: people/alice.yaml`, becomes an edge to that file's node. Its type is the field name in upper case with underscores: `mentor` gives `MENTOR` and `reportsTo` gives `REPORTS_TO`. A path that matches no file leaves a plain property and no error, so use an `EdgeRule` for every relationship that must exist.

### 8. Commit and compile

```bash
git add -A
git commit -q -m "Add people and teams"
.venv/bin/gse plan empty HEAD > plan.txt; echo "exit status $?"
tail -n 4 plan.txt
```

`people/alice.yaml` and `teams/analytics.yaml` compile to:

```
Phase 1 — create nodes:
  + (person-alice :Person) props: id, name, team
  + (team-analytics :Team) props: id, name
Phase 3 — create edges:
  + (person-alice)-[MEMBER_OF]->(team-analytics)
Summary: 3 op(s), 0 pending, 0 warning(s), 0 error(s)
```

| Check | Pass |
|---|---|
| Exit status | 0. Status 2 means the plan holds errors, listed under `Errors (plan is UNAPPLIABLE):` in `plan.txt`. If `plan.txt` is empty, the command failed and its `error:` line says why |
| `error(s)` in the summary | 0 |
| `pending` in the summary | 0, unless a rule says `on_missing="defer"` and its target is yet to be written |
| `warning(s)` in the summary | 0 on a first load |

Fix the files, commit and run the plan again until it passes. Errors are reported in rounds: first a manifest that does not load or raises, one at a time, then problems with single files, then references and deletes.

The printed plan has one line per op. Read the summary and search the file, and keep a large plan out of your context.

### 9. Load the database and check it

```bash
.venv/bin/gse apply --init HEAD
.venv/bin/python check_graph.py; echo "exit status $?"
```

```
ledger initialized at 1a2b3c4; cold start applied: 2 node(s), 1 edge(s)
ledger  1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b
nodes   2 in the database, 2 in the commit
edges   1 in the database, 1 in the commit
files   2 data files, 0 matched by no manifest
exit status 0
```

A data file listed as `not in the graph` is one that no manifest matches. Correct its path or the predicate, unless the file is meant to stay out.

### 10. Change the graph

```bash
git add -A
git commit -q -m "Describe the change"
.venv/bin/gse plan "$(.venv/bin/python check_graph.py --ledger)" HEAD > plan.txt; echo "exit status $?"
tail -n 4 plan.txt
```

The plan must pass the checks of step 8. `gse plan` also writes the plan to `plan.json`, which the next command applies:

```bash
.venv/bin/gse apply plan.json
.venv/bin/python check_graph.py; echo "exit status $?"
```

| Change in the commit | Plan |
|---|---|
| A new file | A node and its edges, and the edges of other files whose references were pending on it |
| An edited field | A property update. An edited reference field deletes one edge and creates another |
| A removed field | The property is removed, and so is the edge it gave |
| A file moved or renamed with the same `id` | Nothing, unless a predicate depends on the path or another file refers to the file by its path |
| An edited `id` | The node is deleted and another created, with a `REIDENTIFICATION` warning. Change the references to the old id in the same commit |
| A deleted file | The node and its edges are deleted. Change or delete the files that refer to it in the same commit |
| An edited manifest | The whole commit is compiled and compared with the graph: labels and edges change as the rules say |
| A manifest edit that changes the keys of existing files | Refused with `REIDENTIFICATION_UNSUPPORTED`. Rebuild as in step 11 |

### 11. Rebuild the database

Rebuild when:

- a plan is refused with `REIDENTIFICATION_UNSUPPORTED`;
- `check_graph.py` reports a difference between the database and the commit, or the database was edited by hand;
- the database is at a commit that the repository no longer has, or that does not compile after an upgrade of graphstage.

```bash
.venv/bin/gse plan HEAD HEAD > plan.txt && .venv/bin/python check_graph.py --reset
.venv/bin/gse apply --init HEAD
.venv/bin/python check_graph.py; echo "exit status $?"
```

The plan of `HEAD` with itself fails if the commit does not compile, and the graph is then kept. Correct the files, commit and run the block again.

## What passes without an error

| What happens | Cause | Guard |
|---|---|---|
| A data file is not in the graph | No manifest matches it | `check_graph.py` lists it |
| A reference gives no edge | The field has no `EdgeRule`, or its rule says `on_missing="defer"` | Declare a rule, and read the `pending` count |
| A string arrives as a boolean or a number | Unquoted YAML | Write files with a library, or quote |
| An id of `007` gives the key `7` | Unquoted YAML | Quote ids that are digits |
| The character U+0085 arrives as a space | `yaml.safe_dump` writes it as a line break | Write a file with such a value as JSON |
| An edit is missing from the plan | It was not committed | `git status` before planning |
| The database differs from the commit | Someone changed it by hand, or an earlier release of graphstage loaded it | `check_graph.py`, then step 11 |
| A relationship joins a managed node to one without `_Staged` | Something else wrote it. `check_graph.py` does not read it, and it stops a later delete of the managed node | `MATCH (a:_Staged)-[r]-(b) WHERE NOT b:_Staged RETURN a._key, type(r), labels(b)` |
| An edge nobody declared | A string field holds the path of a data file | Expected for path references |

## Errors

A compile error names its file or manifest, and the fix is a new commit.

| Error | Cause | Fix |
|---|---|---|
| `PARSE_ERROR` | A matched file breaks a rule of step 7 | Correct the file |
| `MISSING_IDENTITY_FIELD` | The `id` field is absent or blank | Add it |
| `DUPLICATE_KEY` | Two files have the same id | Change one, and the references to it |
| `IDENTITY_CONFLICT` | Two manifests that match one file give different keys | Set `identity = None` on the manifest that only adds a label |
| `DANGLING_REF` | A reference has no target: the id is misspelled or blank, the target file is missing, or the target has no label from the rule's `target` module | Correct the value, add the target, or leave the field out |
| `BLOCKED_DELETE` | A deleted node is still referred to | Change or delete the referring files in the same commit |
| `MANIFEST_LOAD_ERROR` | A manifest module fails to run, declares an invalid value, names a `target` that is no module, or `matches` returns something other than `True` or `False` | Correct the manifest |
| `REIDENTIFICATION_UNSUPPORTED` | A manifest edit would change the keys of existing files | Step 11 |

| Message from `gse` | Meaning | Do |
|---|---|---|
| `'x' does not name a commit in this repository` | An unknown ref, an empty one when `check_graph.py --ledger` failed, or a database at a commit that this clone lacks | Run the check script on its own and read its message. Fetch a commit that the clone lacks with `git fetch`, or `git fetch --unshallow` in a shallow clone. If it is still missing, ask the operator whether it was rewritten, which step 11 is for, or has yet to be pushed |
| `cannot open a git repository at ...` | The folder is in no repository, or its files belong to another user, as with a folder mounted into a container | Name the repository with `--repo`, or allow it with `git config --global --add safe.directory <path>` |
| `<ref> does not compile, so there is no state to plan from` | The starting commit has errors | Plan from the commit the database is at. If that is the one with errors, an earlier release loaded it: correct the files, commit and go to step 11 |
| `... a manifest gave two answers for one file ...` | The manifest the message names keeps state between calls, or reads a clock, the network or randomness | Make `matches` depend on `ctx` alone, commit, and go to step 11, because the loaded graph can differ from what the manifest gives now |
| `database at ...: ServiceUnavailable` | Nothing answers at the address | Start the database, or correct `.env` |
| `database at ...: AuthError` | Wrong user or password | Correct `.env` |
| `database at ...: ClientError` with `There already exists an index called 'graphstage_staged_key'`, or `'graphstage_one_ledger'` | An index of the database has a name that graphstage gives to a constraint | Read it with `SHOW INDEXES`, drop it, and create it under another name if something uses it |
| `this database has another constraint under the name graphstage_staged_key`, or `graphstage_one_ledger` | A constraint of the database has a name that graphstage gives to one of its own. The message quotes it | Drop it with the statement the message gives, and create it under another name if something uses it |
| `this database has no ledger` | The first load has not happened | `gse apply --init HEAD` |
| `a (:_StagingMeta) ledger already exists` | The database is loaded | Use step 10, or step 11 to rebuild |
| `the (:_StagingMeta) ledger ..., so no plan can start from it` | The ledger node was edited by hand and holds no full commit id | Step 11 |
| `the ledger is at ... and this plan starts from ...` | The plan was compiled from another commit than the database is at | Plan again from the commit the message names |
| `... the connection was lost during the commit ...`, or `... the database answered the commit with ...` | The plan may or may not have been applied | Run the same command again once the database answers. If it is refused with the ledger at the plan's target commit, the plan was applied. With the ledger at another commit, plan again from there |
| `the database refused ...: <reason>; the transaction was rolled back ...` | The database refused a statement of the apply, or its commit, and nothing was written. The message names the plan line or the step, such as `the lock on the ledger`, and the database's reason | Correct what the reason names, such as a constraint that something else put on the graph or a permission that the user lacks, and run the command again |
| The same, ending in `the database reports the cause as temporary ...` | A deadlock, or a wait for another apply that ran past the server's time limit on locks | Run the same command again. If it is then refused with `the ledger is at ...`, the other apply has moved the graph: plan again from the commit that message names |
| `the plan deletes a node that has relationships the plan does not manage` | Someone added a relationship to a managed node | Delete that relationship. Step 11 deletes it too |

An apply that fails or is interrupted rolls back and leaves the database as it was, unless its message says that the commit may have gone through. Running it again is safe either way, because the ledger refuses a plan that was applied.

## Limits

| Area | Limit |
|---|---|
| Values | No lists, nested mappings, nulls or dates |
| Relationships | No properties, one edge per field and rule, and one edge of a type between two nodes in each direction |
| Keys | A manifest edit cannot change the keys of existing files. Rebuild instead |
| Database | Neo4j 5, the default database of the server |
| Size | 10,500 files compile in about 3 seconds, and loading them with 20,000 edges takes about 35 seconds on a laptop. Every plan reads every file of both commits |
| Manifests | Run as ordinary Python with the privileges of `gse`. Compile only repositories whose manifests you wrote or trust |

[SPEC.md](SPEC.md) has the full rules.

## Done

| Check | Command |
|---|---|
| Everything is committed | `git status --short` prints nothing |
| The database equals `HEAD` | `.venv/bin/python check_graph.py` exits with status 0 |
| Every data file is a node | The check prints `0 matched by no manifest`, or lists only files meant to stay out |
| No reference is left open | The summary of the last plan says `0 pending`, or the pending references are intended |

Report the commit id, the node and edge counts, anything left pending, and every source record or reference that was left out or changed.
