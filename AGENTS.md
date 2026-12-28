# Building a knowledge graph with graphstage

Instructions for a coding agent that is asked to build or update a knowledge graph with graphstage. The [reference](SPEC.md) has every rule, option and error code. From a copy of this file, read it at https://github.com/mikewheel/graph-staging-experiment/blob/v0.4.0/SPEC.md. To work on graphstage itself, start from the [README](README.md).

## What gets built

| Part | What it is |
|---|---|
| Data repository | A git repository with YAML or JSON files that hold the records, and Python classes under `manifests/` that say what the records give the graph |
| Database | Neo4j 5 with the graph of one commit, and a ledger node that says which commit |

| Command | Does | Exit status |
|---|---|---|
| `gse plan` | Prints the changes between two commits for a review, and writes them to `plan.json`. Needs no database | 0, or 2 when the plan holds errors |
| `gse load` | Brings the database to a commit from wherever it is | 0, 2 for a failure, 3 when the commit needs `--allow-rewind` |
| `gse check` | Compares the database with the commit that it is at | 0 when they are equal, 1 when they differ, 2 when they cannot be compared |
| `gse show <key or path>` | Prints what became of one record, and with `<from>..<to>` after it what changed in the record between two commits | 0, or 2 when no record has the key or path |

The commands read commits, so an edit counts once it is committed.

### An example

Four data files:

```yaml
# regions/harbor.yaml
id: region-harbor
name: Harbor Region
```

```yaml
# agencies/tamberly.yaml
id: agency-tamberly-lands
name: Tamberly Lands
```

```yaml
# refuges/quillbrook/refuge.yaml
id: refuge-quillbrook
name: Quillbrook Preserve
opened: 1987-05-02
region: region-harbor
managers:
  - agency: agency-tamberly-lands
    role: owner
    since: 2019
```

```yaml
# refuges/quillbrook/tracks/otter-loop.yaml
id: track-otter-loop
name: Otter Loop
length_km: 2.4
```

The rules:

```python
# manifests/graph.py
from pathlib import PurePosixPath

from graphstage import EdgeRule, FieldIdentity, Folder, GraphRules, NodeManifest, ParentEdge


class Graph(GraphRules):
    """The rules of the graph as a whole, all at their defaults."""


class Record(NodeManifest, abstract=True):
    """A record with its key in the field `id`, directly in a folder named for its kind."""

    identity = FieldIdentity("id")
    folder = ""

    def matches(self, ctx):
        return PurePosixPath(ctx.path).parent.name == self.folder


class Regions(Record):
    label = "Region"
    folder = "regions"


class Agencies(Record):
    label = "Agency"
    folder = "agencies"


class Refuges(Record):
    label = "Refuge"
    folder = "refuges"
    layout = Folder("refuge.yaml")
    edges = [
        EdgeRule("region", "IN_REGION", target=Regions),
        EdgeRule(
            "managers",
            "MANAGED_BY",
            target=Agencies,
            key_from="agency",
            props_from=("role", "since"),
        ),
    ]


class Tracks(Record):
    label = "Track"
    folder = "tracks"
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]
```

The graph:

```
(region-harbor :Region {id: "region-harbor", name: "Harbor Region"})
(agency-tamberly-lands :Agency {id: "agency-tamberly-lands", name: "Tamberly Lands"})
(refuge-quillbrook :Refuge {id: "refuge-quillbrook", name: "Quillbrook Preserve", opened: 1987-05-02, region: "region-harbor"})
(track-otter-loop :Track {id: "track-otter-loop", name: "Otter Loop", length_km: 2.4})
(refuge-quillbrook)-[IN_REGION]->(region-harbor)
(refuge-quillbrook)-[MANAGED_BY {role: "owner", since: 2019}]->(agency-tamberly-lands)
(refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)
```

| Class | Meaning |
|---|---|
| `Graph` | Holds the rules of the graph as a whole. Every repository has one class that extends `GraphRules`, also when it changes no default |
| `Record` | Holds what the kinds share, so that a further kind takes three lines. `abstract=True` says that it is no kind itself |
| `Regions`, `Agencies` | One kind of node each. Every field of a file becomes a property |
| `Refuges` | A folder with a `refuge.yaml` is one node. `region` holds a key, and `managers` a list of entries that each hold a key and facts about the relationship |
| `Tracks` | A track lies in the folder of a refuge, which gives the relationship between the two |

## Procedure

| Starting point | Steps |
|---|---|
| A new graph | 1 to 6 |
| A data repository and a loaded database | In a clone, the `venv` and `pip` lines of step 1 and the `.env` of step 2. Then [Changing the graph](#changing-the-graph) |

Run every command from the root of the data repository.

Manifests are Python programs, and every `gse` command that compiles runs them with your privileges. Compile only a repository whose manifests you wrote or trust.

### 1. Create the repository

Needs git and Python 3.12 or newer.

```bash
mkdir my-graph && cd my-graph
git init -b main
python3 -m venv .venv
.venv/bin/pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.4.0"
printf '.env\n.venv/\nplan.json\nplan.txt\n' > .gitignore
```

- From a checkout of graphstage, install with `.venv/bin/pip install "/path/to/graph-staging-experiment[apply]"`.
- If git has no identity, set the operator's with `git config user.name` and `git config user.email`.
- Copy this file into the repository as `AGENTS.md`, so that a later session starts from it.

### 2. Connect a database

`gse` reads `NEO4J_URI`, `NEO4J_USERNAME` and `NEO4J_PASSWORD` from the environment, or from `.env` in the current folder. Write these three lines for a database that you were given, and `NEO4J_DATABASE` with its name when it is not the default one of the server. A database holds the graph of one repository, and may hold nodes of other programs beside it.

A variable of the environment wins over the same one in `.env`. The line `target:` of `gse load` shows the server and the database that are used.

This starts one with Docker:

```bash
python3 -c "import secrets; print('NEO4J_URI=bolt://127.0.0.1:7687\nNEO4J_USERNAME=neo4j\nNEO4J_PASSWORD=' + secrets.token_hex(12))" > .env
chmod 600 .env
PASSWORD=$(grep '^NEO4J_PASSWORD=' .env | cut -d= -f2)
docker run -d --name my-graph-neo4j \
  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
  -e NEO4J_AUTH=neo4j/$PASSWORD -v my-graph-neo4j:/data neo4j:5
for attempt in $(seq 60); do
  docker exec my-graph-neo4j cypher-shell -u neo4j -p "$PASSWORD" "RETURN 1" 2>/dev/null && break
  sleep 2
done
```

- The loop prints `1` once the database answers, after about ten seconds.
- The container gets `NEO4J_AUTH` alone. Its image takes each `NEO4J_*` variable for a setting of the server, and does not start with those of `.env`.
- `docker rm -f my-graph-neo4j` and `docker volume rm my-graph-neo4j` remove the database. The volume keeps the first password, so a new `.env` needs a new volume.
- When port 7474 or 7687 is taken, run `docker rm my-graph-neo4j`, choose another host port, such as `-p 127.0.0.1:7688:7687`, and correct the address in `.env`.

### 3. Write the rules and a few records

Start `manifests/graph.py` with the class that extends `GraphRules`, and add a class for each kind of node. Then write three to five records of each kind, with every record that they refer to. [Modelling](#modelling) helps with the choices, and [Data files](#data-files) has the rules for values.

Take this small set through steps 4 and 5 before you write the rest. When the files exist already, such as an export of another program, commit all of them and write the rules against the whole: a plan of 2,000 records takes a second or two, and a mistake that many records share is one entry. Each key that leads to no record is an entry of its own, so write a class for every kind before the first plan.

### 4. Commit and plan

```bash
git add -A
git commit -q -m "Add the first records"
.venv/bin/gse plan --init > plan.txt; echo "exit status $?"
grep -v '^  [-+~] (' plan.txt
```

`plan.txt` has a line for each op, which is one change to a node or a relationship, and `grep` prints the rest of it. For more than 1,000 ops it has a short form, which counts the nodes and relationships and lists what is removed. For the example:

```
exit status 0
Plan: ∅ -> 1a2b3c4
Phase 1 — create nodes:
Phase 3 — create edges / set edge props:
New names:
  label Agency: 1 node(s)
  label Refuge: 1 node(s)
  label Region: 1 node(s)
  label Track: 1 node(s)
  relationship type HAS_TRACK: 1 relationship(s)
  relationship type IN_REGION: 1 relationship(s)
  relationship type MANAGED_BY: 1 relationship(s)
  property id: 4 node(s)
  property length_km: 1 node(s)
  property name: 4 node(s)
  property opened: 1 node(s)
  property region: 1 node(s)
  relationship property role: 1 relationship(s)
  relationship property since: 1 relationship(s)
Summary: 7 op(s), 0 pending, 14 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

| Look at | Wanted |
|---|---|
| Exit status | 0. With 2, the plan lists errors, each with its file and place |
| `New names` | Only names that you meant. A misspelled field shows here as a property of few nodes |
| `Unused` | Absent. See [Unused rules](#unused-rules) |
| `Warnings` | Absent, or [meant](#warnings-in-a-plan) |
| `pending` in the summary | 0, or the references that a later commit resolves |

Correct the files, commit and plan again until this holds. One plan lists the errors of all records, once every module under `manifests/` loads. Those in a file that cannot be read, and in the folder of a record without a key, come in the next plan. `MIXED_TYPES`, and the warnings about a record that moved or has another key, come once no error is left.

### 5. Load and check

```bash
.venv/bin/gse load
.venv/bin/gse check; echo "exit status $?"
```

```
target: bolt://127.0.0.1:7687, the default database, user neo4j
Plan: ∅ -> 1a2b3c4
  nodes: 4 created, 0 changed, 0 deleted
  relationships: 3 created, 0 changed, 0 deleted
New names:
  label Agency: 1 node(s)
  label Refuge: 1 node(s)
  label Region: 1 node(s)
  label Track: 1 node(s)
  relationship type HAS_TRACK: 1 relationship(s)
  relationship type IN_REGION: 1 relationship(s)
  relationship type MANAGED_BY: 1 relationship(s)
  property id: 4 node(s)
  property length_km: 1 node(s)
  property name: 4 node(s)
  property opened: 1 node(s)
  property region: 1 node(s)
  relationship property role: 1 relationship(s)
  relationship property since: 1 relationship(s)
Summary: 7 op(s), 0 pending, 14 new name(s), 0 warning(s), 0 error(s)
loaded: the graph is at 1a2b3c4
the graph equals 1a2b3c4: 4 node(s), 3 relationship(s)
exit status 0
```

### 6. Write the rest

Add the remaining records, by hand or with a program as in [Many files](#many-files), and go on with [Changing the graph](#changing-the-graph).

## Modelling

### Records, keys and folders

| Decide | Rule |
|---|---|
| Kinds | A class with a label, and a folder of records, for each kind of thing that has a name or facts of its own |
| Form of a record | One data file. A folder with a marker file when the record has several files, or when other records belong to it. These lie in folders inside it, such as `tracks/`: a data file beside the marker is a `Part` of the record, or stays out of the graph |
| Key | The field `id`, or the path of the file. All kinds share one set of keys, so start an `id` with the kind: `agency-tamberly-lands`. Take the rest from a stable identifier of the source, so that a record that is written again keeps its key. `FieldIdentity("name")` takes the key from another field |
| Relationship | A field that refers to the other record. It stands in the record whose source names the other one |
| Names | `Refuge` for a label, `HAS_TRACK` for a relationship type, `length_km` for a field |

### Keys and references

`identity` says what a node is known by:

| | `FieldIdentity("id")` | `PathIdentity()` |
|---|---|---|
| Key | The field `id`, which is unique in the whole graph | The path of the file or the folder. No record needs an `id` |
| The record moves | The same node | Another node |
| The `id` is edited | Another node | |

A reference is the key of the other record or its path, whatever the `identity`:

| | `region: region-harbor` | `region: regions/harbor.yaml` |
|---|---|---|
| Leads to | The record with this key, wherever it lies | The record that lies there |
| That record moves | Still leads to it | An error, which names the new path |
| Its `id` is edited | An error, which names the new key | Still leads to it |

- When in doubt, take `FieldIdentity("id")`. What other programs add to a node then stays with it when the file moves.
- A path starts at the root of the repository. That of a record that is a folder is the path of the folder or of its marker: `refuges/fernhollow` or `refuges/fernhollow/refuge.yaml`.
- Write the references of one field in one form, so that a search finds all of them.
- A record that gets another key and another path, and has any other field edited in the same commit, counts as deleted and as new: the error about a reference says that the record is gone, and no warning says that the node was replaced.

### From the data to a declaration

| The data has | Declaration | Result |
|---|---|---|
| A reference: `region: region-harbor` or `region: regions/harbor.yaml` | `EdgeRule("region", "IN_REGION")` | `(refuge-quillbrook)-[IN_REGION]->(region-harbor)` |
| Several references: `near: [refuge-fernhollow, refuge-otterbank]` | `EdgeRule("near", "NEAR")` | A relationship for each |
| The same, in an order that counts | `position_as="position"` | Relationships with `position: 1`, `position: 2` |
| Entries with a reference and facts, such as a role | `key_from="agency", props_from=("role", "since")` | A relationship for each, with properties |
| Entries that also differ in the type | `type_from="type"` | Relationships of several types |
| A reference in a group of values: `contact: {agency: agency-tamberly-lands}` | `EdgeRule("contact.agency", "CONTACT")` | `(refuge-quillbrook)-[CONTACT]->(agency-tamberly-lands)` |
| A reference to a record of one of several kinds | `target=any_of(Agencies, Label("Person"))` | A relationship with that record |
| A reference to a record that a later commit adds | `on_missing="defer"` | A pending reference until then |
| A reference to the node at which the relationship starts: `supplier: agency-tamberly-lands` | `EdgeRule("supplier", "SUPPLIES", incoming=True)` | `(agency-tamberly-lands)-[SUPPLIES]->(refuge-quillbrook)` |
| A record in the folder of another one | `ParentEdge("HAS_TRACK", parent=Refuges, start="parent")` | `(refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)` |
| The same, with a relationship that starts at the inner record | `ParentEdge("LIES_IN", parent=Refuges, start="child")` | `(track-otter-loop)-[LIES_IN]->(refuge-quillbrook)` |
| Records of a kind that always lie in the folder of another one | `parent_required = True` | An error for one that lies elsewhere |
| Records that are numbered inside another one: `number: 2` | `identity = FieldIdentity("number", within_parent=True)` | The key `refuge-quillbrook/2` |
| Entries that are things of their own: `signs: [{number: 1, text: Keep to the path}]` | A file for each in a folder inside that of the record, such as `signs/1.yaml`, with the `identity` of the row above | A node for each |
| A record in several files | `Folder("refuge.yaml", Part("contact.yaml", optional=True))` | One node with the fields of all |
| Records of a kind of which some are a file and some a folder | `layout = any_of(File(), Folder("refuge.yaml"))` | One node for each |
| A group of values: `address: {village: Otterbank, gate: {code: 17}}` | `flatten = ("address",)` | The properties `address_village` and `address_gate_code` |
| A field that the graph does not need | `ignore_fields = ("notes",)` | No property |
| Some records that need one more label | [A manifest with a label alone](#a-second-label) | A node with both labels |

- A relationship that other things refer to, that refers to a third record, or that two records have more than once, is a record of its own between the two. Two entries of a list with the same reference and the same type are an error.
- Leave out a field whose value is missing, and a reference to something that the source lacks. Name the references in your report.

A field that holds the path of a data file gives a relationship without a rule, such as `GUIDE` for the field `guide`. A list of paths, a path inside a group of values and the path of a folder need an `EdgeRule`. When the record moves away or is deleted, the relationship goes with a `BROKEN_PATH` warning in that one plan. With an `EdgeRule` a wrong path is an error, so write one for a relationship that has to be there.

Each example below stands for itself: its classes fit the files that it shows, and take the place of the class with the same name in `manifests/graph.py` or stand beside the others. `File`, `Label`, `Part`, `PathIdentity` and `any_of` come from `graphstage` too, so add them to its import line.

### Several references, and types from the data

```yaml
# refuges/fernhollow/refuge.yaml
id: refuge-fernhollow
near: [refuge-quillbrook, refuge-otterbank]
links:
  - type: IN_REGION
    to: region-harbor
  - type: SUPPLIED_BY
    to: agency-tamberly-lands
    share: 0.5
```

```python
class Refuges(Record):
    label = "Refuge"
    folder = "refuges"
    layout = Folder("refuge.yaml")
    edges = [
        EdgeRule("near", "NEAR", target=Label("Refuge")),
        EdgeRule("links", type_from="type", key_from="to", props_from=("share",)),
    ]
```

```
(refuge-fernhollow)-[NEAR]->(refuge-quillbrook)
(refuge-fernhollow)-[NEAR]->(refuge-otterbank)
(refuge-fernhollow)-[IN_REGION]->(region-harbor)
(refuge-fernhollow)-[SUPPLIED_BY {share: 0.5}]->(agency-tamberly-lands)
```

- A field with a reference or a list of references is also a property, which holds the text as it is written. `ignore_fields = ("near",)` beside the rule leaves the property out and keeps the relationships. A list of entries gives relationships alone.
- `target` makes a reference to a node of another kind an error. A class that is defined further down, or in another module, is named by its label.
- With `type_from`, a misspelled type becomes a new type. A tuple of all types in `relationship_types` of the `GraphRules` class makes any other one an error. It includes `PARENT_OF`, the type for a record in the folder of another one when no `ParentEdge` fits.

### Numbered records, and a list in order

```yaml
# refuges/quillbrook/gates/north.yaml
number: 1
```

```yaml
# refuges/quillbrook/gates/south.yaml
number: 2
```

```yaml
# walks/harbour-round.yaml
id: walk-harbour-round
passes: [refuge-quillbrook/2, refuge-quillbrook/1]
```

```python
class Gates(Record):
    label = "Gate"
    folder = "gates"
    identity = FieldIdentity("number", within_parent=True)
    parent_edges = [ParentEdge("GATE_OF", parent=Label("Refuge"), start="child")]


class Walks(Record):
    label = "Walk"
    folder = "walks"
    edges = [EdgeRule("passes", "PASSES", target=Gates, position_as="position")]
```

```
(refuge-quillbrook/1)-[GATE_OF]->(refuge-quillbrook)
(refuge-quillbrook/2)-[GATE_OF]->(refuge-quillbrook)
(walk-harbour-round)-[PASSES {position: 1}]->(refuge-quillbrook/2)
(walk-harbour-round)-[PASSES {position: 2}]->(refuge-quillbrook/1)
```

- The key of a gate is that of its refuge, a slash and the number. A reference holds this whole key or the path of the gate.
- A gate that moves to another refuge is another node, and so are all gates of a refuge whose `id` is edited. When the folder of the refuge is renamed, they stay the same.
- When a gate comes in at number 1 and the others move up, the node `refuge-quillbrook/1` gets the fields of the new gate, and what other programs linked to it stays there. For records whose order changes, take a field that stays with the record.
- All records inside one refuge share one range of numbers. When its tracks are numbered from 1 too, write `number: track-1`.

### A folder with several files

```yaml
# refuges/otterbank/refuge.yaml
id: refuge-otterbank
address:
  street: 4 Pennywhistle Lane
  village: Otterbank
  gate:
    code: 17
notes: ask about the gate
```

```yaml
# refuges/otterbank/contact.yaml
phone: "5550134"
```

```yaml
# refuges/otterbank/sources.yaml
- https://example.org/otterbank
- https://example.org/otterbank/history
```

```python
class Refuges(Record):
    label = "Refuge"
    folder = "refuges"
    layout = Folder(
        "refuge.yaml",
        Part("contact.yaml", optional=True),
        Part("sources.yaml", optional=True, into="sources"),
    )
    flatten = ("address",)
    ignore_fields = ("notes",)
```

```
(refuge-otterbank :Refuge {id: "refuge-otterbank", address_street: "4 Pennywhistle Lane", address_village: "Otterbank", address_gate_code: 17, phone: "5550134", sources: ["https://example.org/otterbank", "https://example.org/otterbank/history"]})
```

The fields of a `Part` join those of the marker. `into` puts the whole content of the file into one field, which a file with a list needs.

### A second label

```yaml
# refuges/quillbrook/tracks/heron-walk.yaml
id: track-heron-walk
guide: Ana Brook
length_km: 3.1
```

```python
class Guided(NodeManifest):
    label = "Guided"

    def matches(self, ctx):
        return "guide" in ctx.data()
```

```
(track-heron-walk :Guided:Track {id: "track-heron-walk", guide: "Ana Brook", length_km: 3.1})
```

A record that several manifests take is one node with all their labels. A manifest with neither an `identity` nor a `layout` is asked about each record that another one takes, a file as well as a folder. It can have rules and a `project` too, which add to the node.

`matches` returns `True` or `False`. In a manifest with an `identity` it tests the path before it reads the fields, as in `"/tracks/" in ctx.path and "surface" in ctx.data()`, so that a damaged file of another kind does not concern it.

### What no declaration covers

Declarations come first. `project` is a method for what is left, such as a value that is worked out or a label that depends on a value:

```yaml
# refuges/quillbrook/tracks/marsh-path.yaml
id: track-marsh-path
length_km: 8
seasonal: true
```

```python
class Tracks(Record):
    label = "Track"
    folder = "tracks"
    parent_edges = [ParentEdge("HAS_TRACK", parent=Label("Refuge"), start="parent")]

    def project(self, ctx, node):
        super().project(ctx, node)
        record = ctx.data()
        node.set("length_miles", round(record["length_km"] / 1.609, 1), at="length_km")

        if record.get("seasonal") is True:
            node.label("Seasonal")
```

```
(track-marsh-path :Seasonal:Track {id: "track-marsh-path", length_km: 8, seasonal: true, length_miles: 5.0})
```

- `super().project(ctx, node)` gives the fields as before. `node.refer("NEAR", key, props={"km": 1.2})` gives a relationship, and `node.problem("...")` reports a mistake in the record.
- A rule gives the same answer for the same commit on every machine and every day. It uses no clock, network, random number or file of its own, and keeps nothing between two calls. Put a set in order before you use it: `sorted(names)`. A rule that gives two answers is the error `TWO_ANSWERS`, or a line of `gse check --fresh`.

### Several modules

One module can hold all the rules. When it gets long, split it into further `.py` files under `manifests/`, each with at least one manifest or the `GraphRules`. Functions that several modules use stand beside the base class below. A module can import the standard library, installed packages and graphstage, and names a class of another module by its label: `target=Label("Region")`.

A base class such as `Record` goes into a module that runs first and gives itself a second name:

```python
# manifests/_shared.py
import sys
from pathlib import PurePosixPath

from graphstage import FieldIdentity, NodeManifest

sys.modules["refuge_rules"] = sys.modules[__name__]


class Record(NodeManifest, abstract=True):
    """A record with its key in the field `id`, directly in a folder named for its kind."""

    identity = FieldIdentity("id")
    folder = ""

    def matches(self, ctx):
        return PurePosixPath(ctx.path).parent.name == self.folder
```

```python
# manifests/regions.py
from refuge_rules import Record


class Regions(Record):
    label = "Region"
    folder = "regions"
```

Modules run in the order of their paths, so `_shared.py` comes before `regions.py`.

## Data files

- A record is a `.yaml`, `.yml` or `.json` file anywhere outside `manifests/`, in UTF-8, with fields at the top. Every other file is ignored.
- A field holds text, a number, a truth value, a date, a time, or a list of values of one of these types.
- A field without a value is an error, and so is an empty list. Leave the field out.
- A comment stands on a line of its own. A text that starts with `#` needs quotes: `title: "#1 Fan"`.
- A field has the same type in all records. When the source has some dates without a day or a month, give each record what all of them have, such as `born_year: 1874`, and the full date in a field of its own where the source has it: `born: 1874-06-06`.

### Text without quotes in YAML

| Written without quotes | Read as |
|---|---|
| `2019`, `2.4`, `5550134` | A number |
| `true`, `false` | A truth value |
| `1987-05-02` | A date |
| `2026-11-02T09:00:00`, `2026-11-02T09:00:00Z`, `2026-11-02T09:00:00+02:00` | A date with a time |
| `09:30`, `09:30:00` | A time of day |
| `yes`, `No`, `0123`, `1_000`, `1e3`, `6:30`, `2026-02-30` | An error that says what to write |

- Dates and times become dates and times of the database, so Cypher can compare them and count days between them.
- Text in quotes is always text. Quote what only looks like a number, a date or a time: a phone number, a postcode, a version such as `"1.10"`, the text `"09:30"`.
- In a `.json` file every string is text, dates included. `project` can make a date of one with `date.fromisoformat`, and a YAML file needs no such rule.

## Many files

Write large numbers of files with a program that is kept in the repository, outside `manifests/`:

- The same source gives the same files on every run, with the same ids, paths and order of fields, so that a commit shows what changed in the source.
- Give each value its type before you write it: a `date` for a date, an `int` for a count.
- Leave out fields without a value, and delete the files of records that the source no longer has.

`yaml.safe_dump` writes the text `09:30` without quotes, which is read back as a time, and it cannot write a Python `time`. This class puts quotes around every text that would be read as something else, and writes times:

```python
# scripts/dumper.py
import re
from datetime import time

import yaml

TEXT, MOMENT = "tag:yaml.org,2002:str", "tag:yaml.org,2002:timestamp"
A_TIME = re.compile(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]*)?)?")
NEEDS_QUOTES = re.compile(
    r"""
      [-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?
    | 0o[0-7]+
    | [0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt \t].*)?
    """,
    re.VERBOSE,
)


class Dumper(yaml.SafeDumper):
    """Writes every value so that graphstage reads the same value back."""

    def resolve(self, kind, value, implicit):
        tag = super().resolve(kind, value, implicit)

        if kind is not yaml.ScalarNode or not implicit[0]:
            return tag

        if A_TIME.fullmatch(value) or tag == TEXT and NEEDS_QUOTES.fullmatch(value):
            return MOMENT

        return tag


def write_time(dumper, value):
    return dumper.represent_scalar(MOMENT, value.isoformat())


def write_text(dumper, value):
    line_break = re.search("[\x85\u2028\u2029]", value)

    return dumper.represent_scalar(TEXT, value, style='"' if line_break else None)


Dumper.add_representer(time, write_time)
Dumper.add_representer(str, write_text)
```

Use it as `yaml.dump(record, Dumper=Dumper, sort_keys=False, allow_unicode=True)`. For records without dates and times, `json.dumps(record, ensure_ascii=False, indent=2)` into `.json` files needs no such class.

## Changing the graph

```bash
git add -A
git commit -q -m "Describe the change"
.venv/bin/gse plan "$(.venv/bin/gse ledger)" HEAD > plan.txt; echo "exit status $?"
grep -v '^  [-+~] (' plan.txt
```

`gse ledger` prints the commit that the database is at. Read the plan as in step 4, and look at what it removes, because `gse load` deletes all of it without asking, up to the whole graph:

- `grep -e '^  - (' -e ' unset: ' plan.txt` prints the deleted nodes, relationships and labels, and the changes that remove a property.
- `grep -E '"op": "(Add|Remove)Label' plan.json` prints each label that a node gets or loses.
- The short form lists the first 50 removals and counts the others, as in `and 370 more: 250 HAS_TRACK, 120 Track`. `grep -e '"op": "Delete' -e '"unset": \["' plan.json` prints every deleted node and relationship, and every change that removes a property.

Then load it:

```bash
.venv/bin/gse load
.venv/bin/gse check; echo "exit status $?"
```

`gse load` plans again and applies. `gse apply plan.json` applies the plan that was reviewed, and refuses the file when somebody edited it. It runs no manifest, so it suits a machine that holds the password and is to run no code of the repository. [GitHub Actions](https://github.com/mikewheel/graph-staging-experiment/blob/main/docs/ci.md) has workflows that plan each pull request and load each merge.

A plan runs in any direction, so also back to an older commit. `gse load` alone asks for `--allow-rewind` there.

| Change in the commit | What to know |
|---|---|
| A record that moves to another path | Stays the same node when its key is a field and `matches` takes the new path. In the folder of another record it gets that one as its parent. A reference that holds the old path is an error, under `on_missing="defer"` a pending reference with a `BROKEN_PATH` warning, and in a field without a rule that warning alone. Each names the new path to write. With `PathIdentity()`, and with `within_parent=True` in the folder of another record, it becomes another node: the plan deletes the old one and creates a new one, with a `REIDENTIFICATION` warning |
| Another `id` | Deletes the node and creates a new one, with a `REIDENTIFICATION` warning, also when the file moves and is otherwise the same. Change the references that hold the old key in the same commit. Those that hold the path stay right |
| A deleted record | Change or delete the references to it in the same commit. One that is left over is an error, or a pending reference under `on_missing="defer"`. In a field without a rule it is a `BROKEN_PATH` warning |
| An edited rule | Applies to every record of the commit |
| A rule that gives existing records other keys | Refused with `REIDENTIFICATION_UNSUPPORTED` for each record whose files stay the same. One with a file that is edited in the same commit becomes another node, and so does one with `within_parent` that lies in another record now. Keep the keys, or run `gse clear` and `gse load` |

## Querying the graph

Any client of Neo4j can read the graph. With the container of step 2:

```bash
docker exec my-graph-neo4j cypher-shell -u neo4j -p "$(grep '^NEO4J_PASSWORD=' .env | cut -d= -f2)" \
  "MATCH (r:Refuge)-[m:MANAGED_BY]->(a:Agency) RETURN r.name, m.role, a.name"
```

graphstage adds names of its own to those of the rules, and they are not to be changed:

| Name | On |
|---|---|
| The label `_Staged` and the property `_key`, which holds the key | Every node of the graph |
| The property `_staged: true` | Every relationship of the graph |
| The label `_StagingMeta` | The ledger node, which says which commit the graph is at |

## When things go wrong

`gse show <key or path>` is the first thing to run for a record that looks wrong. It prints the key, the labels, where each property comes from, the relationships in both directions, the warnings and the errors.

For a record that a plan changes in a way you did not expect, `gse show <key or path> <from>..<to>` with the two commits of the plan prints each change with the file and the rule that it comes from, and what the plan warns of.

### Warnings in a plan

| Warning | Meaning |
|---|---|
| `UNCLAIMED_FILE` | A data file is not in the graph. See [Unclaimed files](#unclaimed-files) |
| `BROKEN_PATH` | A field holds the path of no record, and gives no relationship. The message names the path to write or one that is close, or says that the record is gone |
| `REIDENTIFICATION` | A record has another key, so it is another node |
| `PARENT_CHANGED` | A record lies in the folder of another record than before, or of none |
| `MIXED_TYPES` | A field has another type in some records. Give it one type in all of them. Where one record has a single reference and another a list, write a list |
| `SEVERAL_KINDS` | The `matches` of a kind takes records of another kind too |

### Unclaimed files

```
Warnings:
  ! UNCLAIMED_FILE refuges/fernhollow: refuge.yml is not loaded, because no manifest takes it (close to refuge.yaml, the marker of Refuges)
```

No manifest takes this data file, so it is not in the graph, and the rest of the commit is loaded without it. Correct its name, its folder or `matches`. When the file is no part of the graph, name it in the `GraphRules` class:

```python
class Graph(GraphRules):
    ignore_paths = (".github/**", "lookups/**")
```

`*` stays inside one folder, and `**` crosses folders.

### Unused rules

```
Unused:
  manifests/graph.py: Refuges.edges[0] (regoin IN_REGION) applied to no source
```

No record has a field `regoin`. The field `region` of the data is then a property and gives no relationship, and nothing but this line says so. A manifest that takes no record, a name in `props_from`, `flatten` or `ignore_fields` that no record has, and a pattern that covers no file are listed here too.

### Errors in a plan

Each error names the file and the place, and most say what to write. Two need more than that:

| Code | Do |
|---|---|
| `DANGLING_REF` | Look for the missing record among the unclaimed files. Otherwise correct the key or the path, add the record, set `on_missing="defer"` in the rule when a later commit brings the record, or leave the reference out. When it leads to a record of another kind, correct the reference, or the `target` of the rule if that kind belongs there |
| `UNREAD_FIELD` | An entry has a field that `props_from` does not name, a group of values holds more than its `EdgeRule` reads, or a `project` without `super().project(ctx, node)` passes over a field. Read it, or list it in `ignore_fields` |

The reference lists [all codes](SPEC.md#11-error-and-warning-codes).

### A graph that differs from its commit

Other programs may add nodes of their own, and relationships of their own to, from and between the nodes of graphstage. A load leaves them alone.

A label or a property that somebody adds to, changes on or removes from a node of graphstage is drift, and so is a change to one of its relationships. `gse check` lists drift and exits with 1. A plan from the graph removes it:

```bash
.venv/bin/gse plan --from-graph > plan.txt; echo "exit status $?"
.venv/bin/gse apply plan.json
.venv/bin/gse check; echo "exit status $?"
```

Read the plan before you apply it, and ask the operator when somebody else made the change, because it may be kept nowhere else.

`gse load` removes drift as well when it plans from the graph: when graphstage, Python or a package that a manifest imports has another version than at the last load, after a load that did not end, and when somebody deleted what the commit changes. It plans a commit that edits `manifests/` from the commit before, and leaves drift. It prints what it takes under `the plan removes or replaces`. Before such a load, `gse check` shows the drift, and `gse plan --from-graph HEAD` all that the load changes.

`gse check` passes over a relationship that somebody adds, also one with a type of the graph. This finds them:

```
MATCH (a:_Staged)-[r]->(b:_Staged) WHERE r._staged IS NULL RETURN a._key, type(r), b._key
```

### Refused commands

An `error:` message says what to do. Some of them leave a decision to you or the operator:

| Message or status | Decide |
|---|---|
| `gse load` ends with 3 | The commit does not come after the one that the graph is at, or this clone lacks that one. In a clone that is behind, run `git pull` and load again. When the graph is meant to go back to the older commit, pass `--allow-rewind` |
| `the plan deletes nodes that have relationships which it does not delete` | Another program linked to a node that goes. Delete those relationships, or pass `--foreign detach` to delete them with the node |
| `gse load` waits without an end, or stops with `another program may hold a lock that it waits for` | The Cypher statement `SHOW TRANSACTIONS` lists what is open. Run the command again when the other program is done, or ask the operator to end it. `gse load --timeout 30` gives up in place of waiting |
| `gse ledger` ends with 3 | A load did not end. `gse load` finishes it, and first waits a minute when the process of that load was killed |
| `this clone lacks ..., which the graph is at`, or `does not name a commit in this repository` from `gse plan` | Run `git fetch`. When the database holds the graph of another repository, use another database, or replace that graph with `gse load --allow-rewind` |

A command that failed or was interrupted can be run again. To start over, `gse clear` removes the graph, with the relationships that other programs added to its nodes, and `gse load` writes it again.

## Done

| Check | How |
|---|---|
| Everything is committed | `git status --short` prints nothing |
| The database equals the last commit, and the rules give it one graph | `.venv/bin/gse check HEAD --fresh` exits with 0 |
| Every data file is a record or left out on purpose, every rule applies, and no reference is open | The last plan has no `UNCLAIMED_FILE`, no `Unused` and `0 pending`, or you can name the reason for each |

Report the commit id, the number of nodes and relationships, what is pending, and every record, field or reference of the source that you left out or changed.
