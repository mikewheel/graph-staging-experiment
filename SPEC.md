# graphstage reference

The rules of graphstage: what a repository of data files declares, which graph a commit gives, and what a load writes to the database.

| Word | Meaning |
|---|---|
| Record | A data file, or a folder with a marker file, that becomes one node. The Python interface and some messages say *source* |
| Manifest | A Python class that says which records are of one kind and what they give the graph |
| Plan | The changes that lead from the graph of one commit to the graph of another |
| Ledger | A node in the database that says which commit the graph is at |

## 1. The graph

```yaml
# agencies/tamberly.yaml
id: agency-tamberly-lands
name: Tamberly Lands
founded: 1974-04-01
region: region-harbor
```

```python
# manifests/agencies.py
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")
    edges = [EdgeRule("region", "IN_REGION", target="regions")]

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
```

```
(agency-tamberly-lands :Agency {id: "agency-tamberly-lands", name: "Tamberly Lands",
                                founded: 1974-04-01, region: "region-harbor"})
(agency-tamberly-lands)-[IN_REGION]->(region-harbor)
```

| Part | Rule |
|---|---|
| Node | One for each record |
| Key | Identifies a node in the whole graph, across all labels. It is text of at most 4,000 bytes in the Unicode form NFC, without control characters and without white space at an end. A whole number gives its digits, so `7` and `"7"` are one key |
| Labels | Those that the manifests of the record declare, and those that `node.label` adds |
| Properties | One for each field of the record, unless a manifest says otherwise. A field that refers to another record is a property too |
| Relationship | Has a start, a type, an end and properties. Two nodes have at most one of a type in each direction |

### Names

| Name | Can be |
|---|---|
| Label, relationship type | Letters, digits and underscores, with a letter first |
| Property | Any printable text without a backtick or a backslash. `_key` and `_staged` are reserved |

### Values

| Value | In a manifest | In Neo4j |
|---|---|---|
| Text | `str` | STRING |
| Truth value | `bool` | BOOLEAN |
| Whole number of 64 bits | `int` | INTEGER |
| Fraction, finite | `float` | FLOAT |
| Date | `date` | DATE |
| Datetime without an offset | `datetime` | LOCAL DATETIME |
| Datetime with an offset | `datetime` with a `datetime.timezone`, in whole minutes, at most 18 hours either way | ZONED DATETIME |
| Time of day | `time` without an offset | LOCAL TIME |
| List of values of one of these types, not empty | `list`, `tuple` | LIST |

Two values are equal when both type and value are. `true`, `1` and `1.0` are three values, and so are two datetimes of one instant with different offsets. `-0.0` is stored as `0.0`.

### The invariant

The plan from commit A to commit B, applied to the graph of A, gives the graph that B gives when it is built from nothing. This holds for every two commits whose plan has no errors:

```python
old, new = compiler.compile(a), compiler.compile(b)
apply_ops(old.graph, compiler.plan(a, b).ops) == new.graph
```

## 2. Data files

A data file is a file outside `manifests/` whose name ends in `.yaml`, `.yml` or `.json`, in any letter case. All other files are ignored. graphstage reads the files of a commit, so an edit counts once it is committed.

### Text without quotes in YAML

Each type has one spelling:

| Written | Read as |
|---|---|
| `true`, `false` | Truth value |
| `42`, `-7`, `0` | Whole number |
| `2.4`, `-0.5`, `1.0e+20` | Fraction |
| `1987-05-02` | Date |
| `2026-11-02T09:00:00`, `2026-11-02 09:00:00` | Datetime without an offset |
| `2026-11-02T09:00:00Z`, `2026-11-02T09:00:00+02:00` | Datetime with an offset |
| `09:30`, `09:30:00` | Time of day |
| `null`, `~`, or nothing after the colon | No value, which no property holds. Leave the field out |

A second can have up to six digits after the point. Text in quotes is always text. Any other text, such as `Quillbrook` or `y`, is text as well, unless a reader of YAML could take it for one of these types. Then it is refused, with a message that gives both ways to write it:

| Refused | Write |
|---|---|
| `yes`, `no`, `on`, `off`, `True`, `NULL` | `true`, or `"yes"` for the text |
| `0123`, `0x1F`, `1_000`, `+5`, `.5`, `1e3` | `1000`, or `"1_000"` |
| `6:30`, `2026-1-2`, `2026-11-02T09:00` | `06:30`, or `"6:30"` |
| `2026-02-30`, `24:00` | A date or a time that exists, or quotes |
| `.inf`, `.nan`, a whole number outside 64 bits, a datetime outside the years 1 to 9999 in UTC | Quotes, or leave the field out |

### JSON

A `.json` file is strict JSON: no comments, no comma before a closing bracket, no `NaN`. A string is always text, so a manifest makes a date of it in `project`, with `date.fromisoformat`. A number with a point or an exponent is a fraction.

### What a file must be

A file that breaks one of these rules is a `PARSE_ERROR`, which lists every place in the file with its line:

- It is UTF-8 text without control characters and without the marks of an unfinished merge. A byte order mark at the start is allowed.
- It holds one document with a mapping at the top. A `Part` with `into` can hold a list as well.
- It holds something. An empty file is refused.
- Each field name is text and stands once in its mapping. A name such as `1` or `true` needs quotes.
- In YAML, a comment after text without quotes stands on a line of its own, since `name: Quillbrook # 2` can mean two things. None stands in the place of a value either: `title: #1 Fan` needs quotes.
- In YAML, the tags are `!!str`, `!!int`, `!!float`, `!!bool`, `!!null`, `!!map` and `!!seq`. Anchors, aliases and `<<` work as usual.
- It nests at most 100 levels and holds at most 1,000,000 keys and values, where an alias counts as a copy of what it names.
- It is a regular file. A symbolic link is refused.

## 3. Manifests

The rules are Python classes in the files `manifests/**/*.py` of the same commit as the data. A link or a submodule in that folder is an error.

```python
# manifests/graph.py
from graphstage import GraphRules


class Graph(GraphRules):
    ignore_paths = ("lookups/**", ".github/**")
```

```python
# manifests/refuges.py
from graphstage import EdgeRule, FieldIdentity, Folder, Ignored, NodeManifest, Part


class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder(
        "refuge.yaml",
        Part("contact.yaml", optional=True),
        Part("sources.yaml", into="sources"),
        Ignored("history.yaml"),
    )
    edges = [EdgeRule("region", "IN_REGION", target="regions")]
```

### GraphRules

A commit with data files or manifests has exactly one class that extends `GraphRules`, in any module. A class with `pass` alone takes every default. A commit with neither gives the empty graph.

| Setting | Meaning | Default |
|---|---|---|
| `ignore_paths` | Patterns for data files that are no part of the graph, as paths from the root. `*` stays inside one folder, `**` crosses folders. `"**/draft-*.yaml"` also covers the root. A covered file is hidden from every manifest | `()` |
| `nesting` | The relationship between a record and the record whose folder it lies in: a `ParentEdge` without a `parent`, `"fail"` or `"ignore"` | `ParentEdge("PARENT_OF", start="parent")` |
| `relationship_types` | The types that the graph can have, including the one of `nesting`. Any other is an error | `None`, every type |
| `node_labels` | The labels that `node.label` can give besides those that manifests declare | `None`, every label |
| `foreign_relationships` | For a node that a load deletes and that has relationships of other programs: `"fail"` refuses the load, `"detach"` deletes them too | `"fail"` |

### NodeManifest

| Attribute | Meaning | Default |
|---|---|---|
| `label` or `labels` | One label, or a tuple of them. Required, one of the two | |
| `identity` | [Where the key comes from](#identity) | `None`, for a manifest that [adds a label](#a-manifest-that-adds-a-label) |
| `layout` | [The form of a record](#layouts): `File()`, `Folder(...)`, or `any_of(File(), Folder(...))` | `File()` with an `identity`, else `None` |
| `matches(self, ctx)` | Whether a record is of this kind: exactly `True` or `False`. Required, unless the layout is a `Folder(...)`: then the marker decides, and `matches` can turn some down | `True` |
| `edges` | A list of `EdgeRule` | `()` |
| `parent_edges` | A list of `ParentEdge` | `()` |
| `parent_required` | `True`, or a method `(self, ctx)`, makes a record that lies in no other record an error | `False` |
| `flatten` | Fields that hold a [mapping whose values become properties](#values-in-a-mapping) | `()` |
| `ignore_fields` | Fields to leave out: `"notes"`, `"address.floor"`, or `"sources[].url"` for the field of each entry | `()` |
| `project(self, ctx, node)` | What the record gives its node | Each field becomes a property |

- A record that several manifests take is one node with the labels of all of them. The rules of each apply. When more than one of them has an `identity`, the plan has a `SEVERAL_KINDS` warning, unless one extends the other.
- A base class that is no kind of its own is declared with `class Record(NodeManifest, abstract=True)` and has no label.
- A misspelled attribute, such as `edge`, is an error, and so is an argument of a rule among the attributes, such as `on_missing`.

### Layouts

```
refuges/quillbrook-preserve/
  refuge.yaml              the marker: this folder is a record of Refuges
  contact.yaml             its fields join those of refuge.yaml
  sources.yaml             its content becomes the field sources
  history.yaml             left out, and never read
  tracks/otter-loop/
    track.yaml             a record of its own, with the refuge as its parent
```

- `Part("contact.yaml")` has to be there, and `optional=True` allows a folder without it.
- A field that stands in two files of a record is a `PART_CONFLICT`.
- Every other data file directly in the folder of a record is [unclaimed](#unclaimed-files).
- A folder without a marker is no record, and the manifests are asked about each data file in it.
- The root of the repository is no record. A marker there is unclaimed.
- Markers of two kinds in one folder are a `MARKER_CONFLICT`. Two manifests can name one marker, and then give each file the same meaning.

### Identity

| `identity` | Key | When the record moves | When the field is edited |
|---|---|---|---|
| `FieldIdentity("id")` | The value of the field | Stays the same node | Becomes another node |
| `PathIdentity()` | The path of the file or the folder | Becomes another node | A property changes |
| `FieldIdentity("number", within_parent=True)` | The key of the record around it, a slash and the value of the field, such as `refuge-quillbrook/2` | Stays the same node in the folder of its parent, and becomes another one elsewhere | Becomes another node |

- `within_parent` is for a field that is unique inside one record alone, such as the number of a track. A record that lies in no other one is a `NEEDS_PARENT` error then. When the parent gets another key, so do the records in its folder. When its folder is renamed, they stay the same nodes, unless its key is its path.
- All records in the folder of one record share one range of such keys. Two kinds that both count from 1 need numbers of different forms, such as `track-1` and `sign-1`.
- For a record that becomes another node, the plan deletes the old one and creates the new one, with a `REIDENTIFICATION` warning when it [recognises the record](#changed-keys). When another record takes the old key over, as when all numbers move up, the node stays: it gets the fields of that record, and keeps what other programs linked to it.
- Manifests that take one record have to agree on its key.

### A manifest that adds a label

```python
class Seasonal(NodeManifest):
    label = "Seasonal"

    def matches(self, ctx):
        return "season" in ctx.data()
```

Every refuge and every track with a field `season` gets the label `Seasonal` beside its own.

| `identity` | `layout` | The manifest |
|---|---|---|
| Given | Given, or `File()` | Is a kind of node |
| `None` | `None` | Is asked about each record that a kind of node takes, a file as well as a folder, and reads the same files. Its label, its rules and its `project` add to the node. It makes no node, and needs a `matches` |
| `None` | Given | Is asked about the records with this layout. One that no other manifest gives a key is a `NO_IDENTITY` error |

### Values in a mapping

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
contact:
  phone: "5550134"
  office:
    street: 4 Pennywhistle Lane
    floor: 2
```

| Declaration | Properties |
|---|---|
| `flatten = ("contact",)` | `contact_phone`, `contact_office_street`, `contact_office_floor` |
| `flatten = {"contact": "c_"}` | `c_phone`, `c_office_street`, `c_office_floor` |
| `flatten = {"contact": ""}` | `phone`, `office_street`, `office_floor` |
| `flatten = ("contact",)` with `ignore_fields = ("contact.office",)` | `contact_phone` |

- A list of values in the mapping gives a property with the list. A list of mappings needs an [`EdgeRule`](#edgerule) with `key_from`, a `project`, or `ignore_fields`.
- Two different values for one property are a `PROPERTY_CONFLICT`.
- An empty mapping gives nothing when `flatten` names it or the field of an `EdgeRule` lies in it, as `contact.agency` lies in `contact`. Any other is an error.
- A mapping of which `ignore_fields` names every value gives nothing.

### References

A reference is the key of another record or its path. An `EdgeRule` and `node.refer` take both:

| Written | Leads to |
|---|---|
| `region: region-harbor` | The record with this key, wherever it lies |
| `region: regions/harbor.yaml` | The record that lies there, whatever its key is |
| `near: refuges/fernhollow` or `near: refuges/fernhollow/refuge.yaml` | The record that is this folder. The path of a `Part` names it too, and that of any other file in the folder does not |

| When the other record | A key | A path |
|---|---|---|
| Moves | Still leads to it | Leads nowhere until it is corrected. The error names the new path |
| Gets another key | Leads nowhere until it is corrected. The error names the new key | Still leads to it |
| Leaves its path to another record | Still leads to it | Leads to the new one |

- A path starts at the root of the repository and has no `./` or `../`.
- The property of the field holds the text as it is written.
- The key of a record with `PathIdentity()` is its path.
- A text that is the key of one record and the path of another one is an `AMBIGUOUS_REF` error.
- When the reference led to a record in the commit that the plan starts from, the error says what became of it: its new path, its new key, or that it is gone. For one that is gone, and for any other reference, it names a path or a key that is close.

### EdgeRule

**The field holds a reference, or a list of references.**

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
region: region-harbor
near:
  - refuge-fernhollow
  - refuge-alderwick
```

```python
EdgeRule("region", "IN_REGION", target="regions")
EdgeRule("near", "NEAR", target=Label("Refuge"))
```

```
(refuge-quillbrook)-[IN_REGION]->(region-harbor)
(refuge-quillbrook)-[NEAR]->(refuge-fernhollow)
(refuge-quillbrook)-[NEAR]->(refuge-alderwick)
```

**The field holds entries.** `key_from` names the field of an entry that holds the reference, and `props_from` the fields that become properties of the relationship.

```yaml
managers:
  - agency: agency-tamberly-lands
    role: owner
    since: 2019
  - agency: agency-fernhollow
    role: warden
```

```python
EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"))
```

```
(refuge-quillbrook)-[MANAGED_BY {role: "owner", since: 2019}]->(agency-tamberly-lands)
(refuge-quillbrook)-[MANAGED_BY {role: "warden"}]->(agency-fernhollow)
```

**Each entry names its own type.** `type_from` takes the place of the type.

```yaml
links:
  - type: NEAR
    to: refuge-fernhollow
    miles: 12
  - type: HAS_TRACK
    to: track-otter-loop
```

```python
EdgeRule("links", type_from="type", key_from="to", props_from=("miles",))
```

```
(refuge-quillbrook)-[NEAR {miles: 12}]->(refuge-fernhollow)
(refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)
```

**The field lies in a mapping.** A dot separates the names that lead to it.

```yaml
contact:
  office:
    agency: agency-fernhollow
```

```python
EdgeRule("contact.office.agency", "CONTACT")
```

```
(refuge-quillbrook)-[CONTACT]->(agency-fernhollow)
```

The rule gives the relationship alone, and reads no other value of the mapping. `flatten = ("contact",)` makes a property of each value in it, this one included, and `ignore_fields` leaves values out. A value there that nothing reads is an `UNREAD_FIELD` error.

**The order of a list counts.** `position_as` names a property for the place in the list, from 1.

```yaml
near:
  - refuge-fernhollow
  - refuge-alderwick
```

```python
EdgeRule("near", "NEAR", position_as="position")
```

```
(refuge-quillbrook)-[NEAR {position: 1}]->(refuge-fernhollow)
(refuge-quillbrook)-[NEAR {position: 2}]->(refuge-alderwick)
```

For every form:

- A record without the field gives no relationship, and a field with one entry counts as a list of one.
- An empty list is an error, and so are two entries that give the same relationship.
- A field that `key_from` reads is no property of the node, unless `flatten` names that field.
- `ignore_fields` with the field of a rule leaves out the property and keeps the relationship. A [field without a rule](#a-field-without-a-rule) in `ignore_fields` gives neither.
- A dot in the first argument leads into a mapping, unless the record has a field with the whole name. `key_from`, `type_from` and `props_from` name fields of an entry and take no dot.

| Argument | Meaning |
|---|---|
| `target` | Which nodes the reference can lead to: a manifest class, `Label("Refuge")`, the module of a manifest such as `"regions"` or `"reserves/refuges"`, or `any_of(...)` of these. By default any node |
| `on_missing` | When it leads to no such node: `"fail"`, the default, is an error, and `"defer"` makes the reference [pending](#pending-references) |
| `props_from` | A tuple of fields, or a mapping from property to field: `{"distance": "miles"}` |
| `position_as` | The property that holds the place in the list |
| `incoming` | `True` lets the relationship start at the other node |

### A field without a rule

A text field that holds the path of a data file of another record gives a relationship without a rule. Its type is the name of the field in upper case, with underscores between the words.

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
managedBy: agencies/tamberly.yaml
```

```
(refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands)
```

This applies to the top-level fields that no `EdgeRule` reads, in the default `project`. A key, the path of a folder and a list of paths are plain text there. `node.refer("GUIDED_BY", ctx.data()["guide"], at="guide")` in the `project` of a manifest takes the place of the relationship `GUIDE` that the field `guide` gives.

The name of the field is ASCII text, and the first letter or digit in it is a letter. Under any other name, such as `2nd_agency` or `größe`, the path of a record is a `BAD_VALUE` error, until an `EdgeRule` names the type or `ignore_fields` leaves the field out.

A path that leads to no record is plain text too, since a record can also hold the path of some other file, such as `source_file: exports/raw.json`. Three kinds look like a mistake and give a `BROKEN_PATH` warning:

| Path | Warning |
|---|---|
| It led to a record in the commit that the plan starts from | `no record has the path agencies/tamberly.yaml any more, so this field gives no relationship; the record that had it is at agencies/tamberly-lands.yaml`. For a deleted record it ends with `the record that had it, agency-tamberly-lands, is gone` |
| It leads to the file of another record from the folder of this one, or starts with `/` or `./` | `no record has the path ../../agencies/tamberly.yaml, so this field gives no relationship; write agencies/tamberly.yaml, the whole path from the root of the repository` |
| No file has it, and it is that of another record with one slip in the name of the file or of a folder: a letter added, left out, changed or swapped | `no record has the path agencies/tamberley.yaml, so this field gives no relationship; agencies/tamberly.yaml is close` |

The first stands in the plan that moves or deletes the record, and in none that starts after it. With an `EdgeRule` for the field, every wrong path is an error, or under `on_missing="defer"` a [pending reference](#pending-references).

A compile looks for a close path at the first 20 different names that the commit lacks, in the order of the records. All paths into one missing folder count as one name. A commit with more of them can hold a slip without this warning.

### Nesting

The parent of a record is the record of the nearest folder above it, of any kind. Folders between the two that are no record are passed over. For the refuge and the track of [Layouts](#layouts):

| Rule | Result |
|---|---|
| None | `(refuge-quillbrook)-[PARENT_OF]->(track-otter-loop)` |
| `parent_edges = [ParentEdge("HAS_TRACK", parent=Label("Refuge"), start="parent")]` in `Tracks` | `(refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)` |
| The same with `start="child"` | `(track-otter-loop)-[HAS_TRACK]->(refuge-quillbrook)` |
| `nesting = "ignore"` in `GraphRules` | None |
| `nesting = "fail"` in `GraphRules` | A `NO_RULE_FOR_PARENT` error |

- `start` has to be given. `parent` takes the forms of `target`. The first `ParentEdge` of a manifest that fits the parent applies.
- `GraphRules.nesting` applies when no `ParentEdge` fits and no `node.refer` leads to the parent.
- `props` holds properties of the relationship: a mapping, or a function `(ctx, parent)` that returns one.

### project and Node

```python
def project(self, ctx, node):
    super().project(ctx, node)
    record = ctx.data()
    node.set("length_miles", record["length_km"] / 1.609, at="length_km")

    if record.get("seasonal") is True:
        node.label("Seasonal")
```

`super().project(ctx, node)` gives a property for each field. Without it, the method gives them all itself. In a manifest without an `identity` the method adds to what the kind of node gives, and needs no `super()`. `edges` and `parent_edges` apply in every case.

| Method | Gives |
|---|---|
| `node.set(name, value)` | A property |
| `node.label(name)` | A label |
| `node.refer(type, key, target=, props=, on_missing=, incoming=)` | A relationship with the record of a [reference](#references), a key or a path. The other arguments are those of `EdgeRule` |
| `node.problem(message, code="REFUSED")` | An error of the record, under a code of your own in upper case |

- Each takes `at="managers[0].agency"`, the place in the record that error messages name. A `node.set` without it speaks of the field with the property's name.
- A second `node.set` of one manifest for a name and a place replaces the first, so a method can change what `super().project(ctx, node)` gave. Two different values for one property from two places, from two manifests, or from one line, as in a loop, are a `PROPERTY_CONFLICT`.
- Every field has to be read by some rule, or stand in `ignore_fields`. Any other is an `UNREAD_FIELD` error, so a misspelled field is found. A field is read by the default `project`, by an `EdgeRule`, by `record["name"]`, `record.get("name")` or `"name" in record`, and by a loop over the mapping.

`ctx` is what a rule knows about its record:

| Member | Returns |
|---|---|
| `ctx.path` | The path of the data file or the folder |
| `ctx.data()` | The fields as a read-only dict. A missing field that is read with `record["name"]` is a `MISSING_FIELD` error |
| `ctx.raw(name)` | The bytes of the data file or the marker, or of the part with this name. `None` for a part that the folder lacks |
| `ctx.parent` | The parent with its `key`, `labels` and `path`, or `None` |
| `ctx.exists(path)`, `ctx.children(path)` | Whether the commit has something at a path, and the names in a folder. A path starts at the root of the repository and holds no `.` or `..` |

A `matches` that calls `ctx.data()` on a file that cannot be read makes that file an error. Test the path first: `ctx.path.startswith("tracks/") and "surface" in ctx.data()`.

### How modules are loaded

- The modules run in the order of their paths. Each class at the top level counts, so every class needs a name of its own there.
- A module declares at least one manifest or the `GraphRules`. An `__init__.py` can be empty.
- A module can import the standard library, graphstage and installed packages. A relative import, and an import that Python would read from the working directory, are refused. This holds for `importlib.import_module` too, and for a module that `importlib.util` makes of a file and that the manifest keeps under a top-level name.
- To name a manifest of another module in a `target` or a `parent`, write `"regions"` or `Label("Region")`.
- Modules share code under a name that the first of them registers:

```python
# manifests/_shared.py
import sys

from graphstage import FieldIdentity, NodeManifest

sys.modules["refuge_rules"] = sys.modules[__name__]


class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")
```

```python
# manifests/agencies.py
from refuge_rules import Record
```

The name lasts while the manifests of the commit load, so the import stands at the top of a module.

Manifests run in the process that compiles, with its privileges and without a sandbox. They can read its files and its environment, a database password included. Compile only repositories that you trust. `gse apply` runs no manifest, so the machine with the password can be another one than the machine that runs `gse plan`.

### Rules that give two answers

A rule has to give the same answer for the same commit on every machine and every day: no clock, no network, no random number, no file of its own, no state between calls.

```python
def project(self, ctx, node):
    super().project(ctx, node)
    node.set("read_at", time.time(), at="read_at")
```

```
x TWO_ANSWERS refuges/quillbrook.yaml: two runs of its rules give the property read_at as 1798272000.25 and 1798272000.5; a rule takes its answer from the commit alone, without a clock, a random number or what it kept from another call
    rule: manifests/refuges.py:12
```

A compile runs the rules of a record twice more, on the files that it has read, and compares the results:

| Run | Finds |
|---|---|
| With the same modules | A clock, a random number, a counter, a set of the records that a rule has seen |
| With the modules loaded anew | A value from the time of loading, such as `STARTED = time.time()`, and what a rule keeps from the first record |

- The first 200 records that a compile evaluates of each kind run again, and one in eight of the others. A mistake in a few records of a larger graph can pass.
- A module that cannot run twice in one process is a `MANIFEST_LOAD_ERROR`.
- An answer that stays the same during a process passes: the date of today, a setting of the environment, the order of a set. `gse check --fresh` compares with a new process, and finds the last one. A set of two elements can have the same order in both by chance.

## 4. Compiling a commit

### Finding the records

graphstage walks the folders from the root down:

1. Files that `ignore_paths` covers are left out.
2. A folder that holds a marker is shown to the manifests of that marker. When one takes it, the folder is a record and the data files directly in it belong to it. When all turn it down, the marker is unclaimed.
3. Every other data file is shown to the manifests whose layout takes a file.
4. A record that one of these takes is shown to the manifests without an `identity` and a `layout`.

### Resolving references

A reference resolves when it is the key or the path of a record that carries the labels which `target` asks for. The order of files has no influence, and records can refer to each other.

Several rules can give the same relationship, also from the records at both ends. Their properties are joined, and two different values for one property are an `EDGE_CONFLICT`. Two entries of one field that an `EdgeRule` reads and that lead to one record with one type are such a conflict as well, also when one holds the key and the other the path. Two calls of `node.refer` are joined.

### Pending references

```yaml
# refuges/quillbrook.yaml
id: refuge-quillbrook
track: track-heron-walk
```

```python
EdgeRule("track", "HAS_TRACK", on_missing="defer")
```

```
Pending references (each waits for a record):
  ? (refuge-quillbrook)-[HAS_TRACK]->(track-heron-walk)  [no record has the key or the path track-heron-walk]
```

Every plan lists the references that wait in its target commit. The commit that brings the record creates the relationship, also when the file with the reference did not change.

A reference by path waits in the same way, also after its record has moved elsewhere. A `BROKEN_PATH` warning in the plan of the move names the new path.

### Unclaimed files

A data file that no manifest takes and no pattern of `ignore_paths` covers is not loaded. It gives an `UNCLAIMED_FILE` warning, one for each folder, with a hint such as a marker whose name is close to that of the file. The warning also names submodules, and links to a folder or out of the repository, because data files can lie there. The pattern `"vendor/**"` covers such a `vendor`.

Under `Unused`, a plan lists the manifests, the rules, the names in `props_from`, `flatten` and `ignore_fields`, the patterns and the files of a layout that applied to nothing. A `Part` with `optional=True` is left out. When the commit has errors, the list holds only what cannot follow from them.

### The cache

```
.git/graphstage/facts-5b0d4c71e2a9f830.sqlite
```

A command that compiles keeps there what each record gave, and the next one evaluates only the records that differ.

| Part | Behaviour |
|---|---|
| What an entry depends on | The files of the record, the key and the labels of the record around it, the answers of `ctx` about the tree, the rules, the release of graphstage, the version of Python and the installed packages with their versions |
| Other rules, another release or version | Have a file of their own. The folder keeps the four files that were used last |
| Size | About 700 bytes for a record of a few fields. A file with many more entries than its commit needs is written anew |
| Records with an error | Are left out, and evaluated by each command |
| Several commands at once | Share the file |
| A file that another process keeps locked | Is waited for, up to 10 seconds for each commit, and then left alone |
| A damaged file | Costs the time that it would have saved, and is made again. One that fills the disk is deleted |
| A folder that cannot be written | Is read, and gets no new entries |
| A linked worktree | Uses the folder of its main repository |

The folder can be deleted at any time. It holds values of the data files, as the git objects beside it do. A plan says what the folder says, so a job takes the cache only from jobs that may change the graph.

`--no-cache` neither reads nor writes it. A new version of any installed package starts a new file, and so does an edit of a package that a manifest names in an `import` statement or in `importlib.import_module("refuge_kinds")`. The cache can miss an edit of a package that a manifest imports in any other way, such as by a name that it computes. It misses one of a package that an imported package imports in turn, such as one installed with `pip install -e`: use `--no-cache` after it, or delete the folder.

### One mistake, one entry

A compile goes on after a mistake, and lists those of all records in one run. A mistake that many records share, such as one line of a manifest that raises for each or a folder that their paths lack, is one entry with a count and the first 1,000 places. The message quotes the first record, and `gse show` gives that of another one.

- A reference to a record with an error is no second error. Neither is one to a key that stands in the file of a record without a key, other than in a field that an `EdgeRule` reads.
- The data files below a folder without a key wait, and the entry of the folder counts them.
- When a manifest does not load, the errors of the manifests are reported alone.
- A file with a `PARSE_ERROR` shows its other mistakes once it can be read.

## 5. The step between two commits

A plan compares any two commits and runs in any direction, so also back to an older commit. `gse apply` applies it there too, and `gse load` alone asks for `--allow-rewind`. A plan has no ops when either commit has an error, and `Errors of the from side` lists those of the first. It then also lacks these warnings: `MIXED_TYPES`, `REIDENTIFICATION`, `PARENT_CHANGED`, and `BROKEN_PATH` for a path that led to a record before. They come once the errors are corrected.

| Change in the commit | Plan |
|---|---|
| A new record | Creates the node, its relationships, and those that waited for it |
| An edited field | Sets the property. An edited reference deletes one relationship and creates another |
| A removed field | Removes the property and the relationship it gave |
| A moved file or folder, with `FieldIdentity` | Nothing, unless a rule depends on the path or the parent changes. A [reference](#references) that holds the old path is an error, or waits under `on_missing="defer"`. The relationship of a [field without a rule](#a-field-without-a-rule) that holds it is deleted, with a `BROKEN_PATH` warning |
| A moved file or folder, with `PathIdentity` | Deletes the node and creates another, with a `REIDENTIFICATION` warning when it [recognises the record](#changed-keys) |
| An edited `id` | The same |
| A deleted record | Deletes the node and its relationships |
| An edited manifest | Whatever the new rules change in the graph |
| Another parent | Changes the relationship, with a `PARENT_CHANGED` warning when a rule for nesting gave it |

### Deletes

A commit deletes a record, and another record still names it:

| The field that names it has | Result |
|---|---|
| A rule with `on_missing="fail"`, the default | A `DANGLING_REF` error. Change the reference in the same commit |
| A rule with `on_missing="defer"` | The node is deleted, and the reference is [pending](#pending-references) |
| No rule, and it holds the path of the record's data file | The node is deleted, with a [`BROKEN_PATH` warning](#a-field-without-a-rule) in this one plan that says that the record is gone |

A record that no manifest takes any more counts as deleted.

### Changed keys

A record with the same key is the same node, wherever its files lie. One with another key is recognised by the first of these that holds:

1. Its files are the same and at the same paths, apart from a `Part` that came or went.
2. The files that it had came to another path. Of several records with equal files it is one of the same kind: one in the same record as before, if there is one, and then the one with the longest end of the path in common. A `Part` can have come or gone here too, when no second record has the same main file.
3. A record elsewhere has the same labels, properties and references, at least one property or reference among them. The key does not count, and neither does a property that holds the name of the file, such as the number of a record in a list. No second record is like it, no record has the old key now, and none had the new one before, unless that key is a path or one `within_parent`.
4. It has the same path, or it is at the same place in a folder that has another name now, as another record that moved with the folder shows. With a property or a reference in common the ending does not count, as when `otter.yaml` becomes `otter/track.yaml` or `otter.json`. When the key of one of the two belongs to a record elsewhere in the other commit, that one is the same record instead, unless the two at this path have more properties and references in common. With `within_parent`, as many are enough while the parent keeps its key.

The plan then gives the record another node, with a `REIDENTIFICATION` warning. It has no such warning for a record that it does not recognise, such as one that gets another key, another path and another name in one commit: the old record counts as deleted, and the other one as new.

When the manifests alone give a record another key, the plan is refused with `REIDENTIFICATION_UNSUPPORTED`, also when the file moved, because a new node would lose what other programs added to the old one. Keep the key, or clear the graph and load it again. These records are replaced in any case:

- One with an edited file. A `Part` that came or went is no edit.
- One that moved, when its path was its key or it is of another kind now.
- One with a key `within_parent`, when its parent is another record or has another key.

### Mixed types

A `MIXED_TYPES` warning names a node that the plan creates or changes and whose property has another type than on as many nodes of its kind or more, such as text among numbers. The properties of the relationships of one type are compared in the same way. Whole numbers and fractions count as one type.

## 6. Ops and the plan file

| Phase | Op | Fields |
|---|---|---|
| 1 | `CreateNode` | `key`, `labels`, `props` |
| 2 | `SetProps` | `key`, `set`, `unset` |
| 2 | `AddLabel`, `RemoveLabel` | `key`, `label` |
| 3 | `CreateEdge` | `src`, `type`, `dst`, `props` |
| 3 | `SetEdgeProps` | `src`, `type`, `dst`, `set`, `unset` |
| 4 | `DeleteEdge` | `src`, `type`, `dst` |
| 5 | `DeleteNode` | `key`, `labels` |

The ops run by phase, and by key within a phase. A plan has at most one op for a node, for its properties, for each of its labels and for a relationship. Ops that do not go together, such as a `CreateNode` and a `DeleteNode` of one key, are refused with `OpError`. The `labels` of a `DeleteNode` tell the reader of a plan what goes.

`gse plan` writes the plan to `plan.json`:

```json
{
  "graphstage_plan": 2,
  "from": {"commit": "ed28567c...", "compile_version": 2, "rules": "230246d8...", "tree": "8be4ac2e..."},
  "to": {"commit": "991866a7...", "compile_version": 2, "rules": "230246d8...", "tree": "405fc809..."},
  "foreign_relationships": "fail",
  "ledger": null,
  "errors": [],
  "warnings": [],
  "ops": [
    {"op": "SetProps", "key": "refuge-quillbrook", "set": {"opened": {"$date": "1987-05-03"}}, "unset": []}
  ],
  "pending": [],
  "names": [],
  "unused": [],
  "strays": [],
  "sha256": "07c1ecc4..."
}
```

| Name | Holds |
|---|---|
| `from`, `to` | The commit, its git tree, and what gave its graph: a digest of the rules and the version of the compiler. `from` is `null` for a first load and for a plan from the graph |
| `ledger` | For a plan from the graph, the ledger as it was read |
| `errors`, `warnings` | Entries with `code`, `file`, `place`, `key`, `rule`, `side`, `count`, `places`, and the printed text in `subject` and `detail` |
| `pending` | The references that wait, with the end that is `missing` and the `reason` |
| `names` | Labels, relationship types and names of properties that are new to the graph, with a count. A misspelled name shows here |
| `unused` | Rules that applied to nothing |
| `strays` | For a plan from the graph, what it removes first because no op can name it: pairs of an element id and the line that `gse plan` prints |
| `sha256` | A digest of the text before it |

- Dates and times are `{"$date": "1987-05-02"}`, `{"$datetime": "2026-11-02T09:00:00+00:00"}` and `{"$time": "09:30:00"}`.
- The same two commits give the same file, byte for byte.
- A plan with errors is written too, holds no ops, and cannot be applied.
- `gse apply` compares the digest before it connects, and refuses a file that was edited or cut off. The line ends of Windows, which git can write on a checkout, count as no change. The digest finds accidents: whoever edits a file on purpose can write a new digest too.
- A file with another format number, a missing or unknown name, or an op that breaks a rule is refused.

### The printed plan

`gse plan` prints a line for each op. A plan of more than 1,000 ops is printed in short:

```
Plan: 3b779cc -> d8b566a
  nodes: 600 created, 0 changed, 180 deleted
  relationships: 900 created, 0 changed, 240 deleted
Removes:
  - (refuge-fernhollow :Refuge)
  ...
  and 370 more: 144 HAS_TRACK, 120 Track, 48 IN_REGION, 48 MANAGED_BY, 10 Refuge
Summary: 1920 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json, which has a line for each of the 1920 ops; `--print-plan` prints them all
```

- `Removes` lists the ops that delete a node, a relationship, a label or a property, the nodes first.
- The short form has the first 50 lines of this list, of the strays, of the pending references and of the warnings, and counts the others by kind. New names, unused rules and errors are all there.
- `gse load` prints the short form of a plan of any size before it applies it.
- `--print-plan` makes both commands print every op.

## 7. The database

graphstage writes to Neo4j 5.

| graphstage owns | Mark |
|---|---|
| Its nodes | The label `_Staged`, and the key in `_key` |
| Its relationships | The property `_staged: true` |
| The ledger | One node `(:_StagingMeta)` |
| Two constraints | `graphstage_staged_key`: `_key` is unique among `_Staged` nodes. `graphstage_one_ledger`: there is one ledger |

### What other programs can add

| Another program | graphstage |
|---|---|
| Creates nodes of its own | Never touches them |
| Creates relationships without `_staged`, also to, from and between staged nodes, and of a type that graphstage uses there | Leaves them. They matter when a node at an end is deleted |
| Adds, changes or removes a label or a property on a staged node, or a property on a relationship with `_staged: true` | Counts it as drift. A load between two commits writes what the commits changed and leaves the rest |
| Deletes a staged node, or a relationship with `_staged: true` | Counts it as drift. A plan that changes what is gone, or links to it, is refused by `gse apply`, and `gse load` goes on with a plan from the graph |

`gse check` lists drift, and a plan from the graph removes it. [gse load](#gse-load) says when a load makes such a plan. A program that wants to keep results of its own puts them on its own nodes.

### Relationships of other programs on a deleted node

| `foreign_relationships`, or `--foreign` | Result |
|---|---|
| `fail` | The load is refused before it writes anything, and the message names the relationships. A load in several transactions stops part of the way when such a relationship is added during the load, or when it goes on with a plan from the graph that deletes another node |
| `detach` | They are deleted with the node, and the load lists them after each transaction. When the connection is lost during a commit, it says that it cannot list those of that transaction |

### The ledger

| Property | Holds |
|---|---|
| `singleton` | `true`. One of the two constraints allows one node with it |
| `applied_ref` | The full id of the commit that the graph is at. Absent while a load in several transactions has not ended |
| `rules`, `compile_version` | The rules and the compiler that gave the graph |
| `release` | The version of graphstage |
| `loads` | The number of loads |
| `move` | A random id of the transaction that moved the ledger last |
| `loading_from`, `loading_to`, `loading_plan` | For a load that has not ended: its two commits, and the `sha256` of its plan |
| `loading_step` | How many of its transactions were stored |
| `loading_id` | The call that runs it. Absent once that call has stopped with an error |

The digest in `rules` covers everything under `manifests/`, the files of each installed package that a manifest imports by name, and the versions of Python (such as 3.13), PyYAML and libyaml. When it differs from that of the commit that a plan starts from, `gse apply` refuses the plan, and `gse load` plans from the graph.

### Transactions

- A plan of at most 5,000 rows is one transaction, where each op is a row. A larger one is several, in the order of the phases. `--transaction-rows` sets the number.
- Each transaction locks the ledger, checks it, and moves it together with the graph. Of two loads at the same time, one waits and then finds the ledger moved.
- Between the transactions of one load, other programs see a graph between the two commits.
- A deadlock or another temporary refusal is tried again for up to 30 seconds.

### A time limit

A transaction that needs a lock of another program waits for as long as the server allows, by default without an end. `gse load --timeout 30` gives up:

```
error: the database refused the lock on the ledger: the transaction ran longer than the 30 s of `--timeout`; another program may hold a lock that it waits for; the graph and the ledger are unchanged; this can pass by itself, so run the same command again
```

- The limit holds for each transaction with which `gse apply`, `gse load` and `gse clear` write. It also ends one that is still at work: 5,000 rows take under a second on a laptop, and more on a busy server.
- Neo4j looks for such transactions every two seconds, so one can run that much longer. A commit that has begun is carried out.
- A load in several transactions can wait twice, because it also has to note on the ledger that it stopped.
- The first load of a new database creates two constraints without a limit, because Neo4j lets a change of the schema run on.

### Interrupted loads

A load that stops between two of its transactions leaves the graph between two commits, with a mark on the ledger. `gse ledger` then ends with status 3, and `gse check` is refused. `gse load` goes on to that commit or to another one. `gse apply` takes the same plan file, which finishes the load unless the graph lacks something that the plan changes, or a plan that `gse plan --from-graph` makes after the stop. It refuses every other plan.

| The load stopped | The next call |
|---|---|
| With an `ApplyError`, with Ctrl-C, or with an `IncompleteCommit` from a database that can be reached again | Goes on at once |
| Because its process or its connection ended, or while another program held the ledger | Waits until nothing was stored for 60 seconds, or for `--takeover-wait` seconds, since the first call could still be at work |

### Failures

| What happens | Raised in Python | Afterwards |
|---|---|---|
| The database refuses a statement or a commit | `ApplyError` with the status code in `code`, and `retryable` | The transaction is rolled back |
| A transaction runs for longer than `--timeout` | `ApplyError`, with `retryable` true | The transaction is rolled back |
| A statement finds less than the plan says is there | `ApplyError` without a `code` | Rolled back. `gse load` goes on with a plan from the graph |
| The connection is lost during a commit | The driver's `IncompleteCommit` | The transaction may be stored. `gse load` reads the ledger and goes on from there. Run `gse apply` again: a plan that was applied is refused |
| No connection, or a wrong password | The driver's error | Nothing was written |
| The server closes the connection just as it is asked for the rows of a statement | Nothing: the driver, up to release 6.4.1, can [loop without end](scripts/README.md#driver_looppy) | The transaction is rolled back. End the process and run the command again. Ctrl-C ends `gse`; `apply`, `load` and `clear` need it twice |
| The graph is at another commit, or another load has not ended | `StalePlanError` | Nothing was written |
| Another call has taken over this load | `StalePlanError` | The other call finishes it |
| The graph was loaded under other rules | `RulesDiffer` | Nothing was written |
| The ledger is missing, damaged or of a release before 0.3.0 | `LedgerError` | `gse load` for an empty database, else `gse clear` and `gse load` |

For a load in several transactions, the message says how many were stored.

### Settings

| Variable | Default |
|---|---|
| `NEO4J_URI` | `neo4j://127.0.0.1:7687` |
| `NEO4J_USERNAME` | `neo4j` |
| `NEO4J_PASSWORD` | Empty |
| `NEO4J_DATABASE` | The default database of the server |

A variable that the environment lacks is read from `.env` in the current folder. The option `--database` wins over `NEO4J_DATABASE`, and an empty name stands for the default database. The address holds a scheme, a host and a port and nothing else. Inside a container, a local host is replaced with `host.docker.internal`.

## 8. Loading, checking, repairing, clearing

### gse load

`gse load <ref>` brings the database to a commit from wherever it is:

| The database | Plan |
|---|---|
| Has no graph | From nothing |
| Is at another commit | From that commit |
| Is at that commit | None |
| Was loaded under other rules, or by another version of the compiler | From the graph |
| Holds a load that did not end | From the graph |
| Is at a commit that the repository lacks or that has errors | From the graph |
| Lacks something that the plan from its commit changes, as after a delete by hand | From the graph |

A plan from the graph also removes drift. The load prints what it takes from the database, at most 50 lines of it, because it may be kept nowhere else:

```
planning from the graph as the database holds it, because the rules or the compiler changed since ed28567 was loaded
the plan removes or replaces 2 thing(s) that the database holds:
  (refuge-quillbrook) visits: 3 in the database, nothing in the commit
  (refuge-quillbrook) label Popular: in the database alone
```

A load deletes the nodes that its plan removes without asking, up to the whole graph. It is refused when such a node has relationships of other programs, unless [`foreign_relationships`](#relationships-of-other-programs-on-a-deleted-node) allows it. `gse plan <from> <to>` lists the deletes of a load between two commits beforehand, and `gse plan --from-graph <ref>` those of a load that plans from the graph.

A commit that does not come after the one that the graph is at is refused before anything is written, and so is any commit when the clone lacks that one. `--allow-rewind` loads it all the same. After a load that did not end, the commit that it leads to counts as the one that the graph is at.

### gse check

`gse check` compares the staged nodes and relationships with the commit in the ledger, with one line for each difference:

```
the graph differs from 991866a in 2 place(s):
  (refuge-quillbrook) name: "Quillbrook" in the database, "Quillbrook Preserve" in the commit
  (refuge-quillbrook) label Popular: in the database alone
`gse plan --from-graph 991866a` and `gse apply plan.json` bring the graph back to 991866a
```

With `--fresh`, the command also compiles the commit in a new process, without the cache and with another order for the elements of a set. A difference between the two graphs comes from a rule that gives two answers:

```
the graph equals 991866a: 3 node(s), 2 relationship(s)
the rules give two answers for 991866a, with 1 difference(s) between this process and a new one:
  (refuge-quillbrook) birds: ["ibis", "heron"] in this process, ["heron", "ibis"] in a new one
a rule takes its answer from the commit alone: `sorted(...)` gives a set one order, and a clock, the environment and other files have no place in it
```

`gse check` also names staged nodes without a key or with that of another node, and relationships with `_staged: true` that are there twice or have an end outside the graph.

### A plan from the graph

`gse plan --from-graph <ref>` compares the commit with what the database holds. Applying it removes all drift, labels and properties of other programs on staged nodes included. A staged node without a key and the copy of a relationship go too. No op can name these, so the plan lists them under `Strays`, and `gse apply` removes them first. `--foreign` covers the relationships of other programs on such a node as well. The plan is refused once a load has moved the graph.

Such a plan knows the nodes of the graph and not the records behind them. It replaces a node whose key only the rules changed, and has no warning for another key, another parent or a path that led to a record before. `gse plan <from> <to>` makes these checks, and so does `gse load` when it can compile the commit that the graph is at.

### gse clear

`gse clear` removes the ledger and the staged nodes with all their relationships, and says how many relationships of other programs went with them. Other nodes and the two constraints stay. A run that is cut short is finished by another run.

A graph that a release before 0.3.0 loaded is cleared and loaded again.

## 9. The command line

A `<ref>` that is left out is `HEAD`. `python -m graphstage` is the same command as `gse`.

| Command | Does | Database |
|---|---|---|
| `gse plan <from> <to>` | Prints the plan between two commits and writes it to `plan.json` | |
| `gse plan --init <ref>` | The same for a first load | |
| `gse plan --from-graph <ref>` | The same from what the database holds | Reads |
| `gse apply plan.json` | Applies a plan file | Writes |
| `gse load <ref>` | Plans and applies in one call | Writes |
| `gse check <ref>` | Compares the graph with its commit. With a ref, the graph has to be at that commit | Reads |
| `gse show <key or path> <ref>` | Prints what became of one record: its key, labels, each property with its place, relationships, warnings and errors | |
| `gse show <key or path> <from>..<to>` | Prints [what changed in one record](#a-record-in-two-commits) between two commits | |
| `gse ledger` | Prints the commit that the graph is at | Reads |
| `gse clear` | Removes the graph | Writes |

| Option | For |
|---|---|
| `--repo <path>` | `plan`, `load`, `check`, `show`: the data repository, by default the current folder |
| `--database <name>` | All but `show`: a database of the server, in place of that of [`NEO4J_DATABASE`](#settings) |
| `--out <file>` | `plan`: another name for the plan file |
| `--print-plan` | `plan`, `load`: every op, in place of the [short form](#the-printed-plan) |
| `--allow-rewind` | `load`: a commit that does not come after the one that the graph is at |
| `--foreign fail` or `detach`, `--transaction-rows N`, `--takeover-wait <seconds>` | `apply`, `load` |
| `--timeout <seconds>` | `apply`, `load`, `clear`: [a time limit](#a-time-limit) for each transaction, by default the server's own |
| `--no-cache` | `plan`, `load`, `check`, `show`: evaluate every record, without [the cache](#the-cache) |
| `--fresh` | `check`: compare with a new process as well, to find [rules that give two answers](#rules-that-give-two-answers) |
| `--limit N` | `check`: how many differences to print, by default 50 |

| Exit status | Meaning |
|---|---|
| 0 | Success. For `check`, the graph equals its commit |
| 1 | `check`: the graph differs, or `--fresh` found a difference |
| 2 | A failure, a plan with errors, or a wrong argument |
| 3 | `load`: the commit needs `--allow-rewind`. `ledger`: a load has not ended |
| 130 | Ctrl-C. `apply`, `load` and `clear` stop between two statements and roll back the open transaction. A second Ctrl-C quits at once |

Messages go to standard error, and plans and results to standard output.

### A record in two commits

A commit edits two fields of the agency in [The graph](#1-the-graph):

```diff
 # agencies/tamberly.yaml
 id: agency-tamberly-lands
-name: Tamberly Lands
+name: Tamberly Land Trust
 founded: 1974-04-01
-region: region-harbor
+region: region-lakes
```

```
$ gse show agency-tamberly-lands main~1..main
agency-tamberly-lands, 5d0c1f2 -> 91b3e07
  path: agencies/tamberly.yaml
  changed: tamberly.yaml
  properties:
    ~ name = "Tamberly Lands" -> "Tamberly Land Trust"  from tamberly.yaml: name
    ~ region = "region-harbor" -> "region-lakes"        from tamberly.yaml: region
  relationships:
    - -[IN_REGION]-> region-harbor  from tamberly.yaml: region, by manifests/agencies.py: Agencies.edges[0] (region IN_REGION)
    + -[IN_REGION]-> region-lakes   from tamberly.yaml: region, by manifests/agencies.py: Agencies.edges[0] (region IN_REGION)
```

| Line | Says |
|---|---|
| `path` | Where the record lies. After a move, the old path and the new one |
| `changed` | Which files of the record differ, and `the rules` when anything under `manifests/` differs |
| `new`, `deleted` | Why one of the commits lacks the node: it has no such file, no manifest takes the file, or the record has another key there |
| `+`, `-`, `~` | A label, a property or a relationship that came, went or has another value. After `from` comes the place in a file, the rule, or both, for `-` in the first commit |
| `waiting for a node` | References that began (`+`) or ceased (`-`) to wait for their node |
| `warnings` | The warnings of the plan between the two commits about the record |
| `nothing changed in the graph` | The node and its relationships are the same, as after an edit of a comment or of a field in `ignore_fields` that no rule reads, or after a move |
| `errors` | The errors of the record in either commit, and those that the plan between the two has for it |

- The changes are those of `gse plan <from> <to>`. A plan with errors has none, and the command then compares what the two commits give without the records in error. A record that an error keeps out of the graph is `not compared`.
- The path of a record whose `id` was edited gives two nodes, one deleted and one new.
- A side that is left out is `HEAD`, as in `main~1..`. Three dots are refused.

## 10. The Python interface

```python
from graphstage import Compiler, render_plan
from graphstage.db import connect, resolve_settings
from graphstage.load import check_graph, load

compiler = Compiler("path/to/repository")
print(render_plan(compiler.plan("HEAD~1", "HEAD")))

settings = resolve_settings()

with connect(settings) as driver:
    load(driver, compiler, "HEAD", settings.database)
    print(check_graph(driver, compiler, settings.database).is_equal)
```

| Name | Does |
|---|---|
| `Compiler(repo, cache=None)` | Compiles commits of a repository. With `cache=Cache.of(repo)` it shares the cache of the commands, and with `cache=Cache(folder)` it has one of its own, which a job can carry from run to run |
| `Compiler.compile(ref)` | Returns a `Compiled` with `graph`, `sources`, `pending`, `errors`, `warnings` and `unused`. Raises `RulesError` when the manifests do not load |
| `Compiler.plan(from_ref, to_ref)` | Returns a `Plan`. `None` for `from_ref` plans from nothing |
| `write_plan`, `read_plan`, `render_plan` | The text of a plan file, the plan of such a text, and the printed form, which `short=True` makes short |
| `diff(old, new)`, `apply_ops(graph, ops)` | The ops between two graphs, and the graph after them |
| `read_document(data, suffix)` | The values of a data file |
| `graphstage.db` | `connect`, `resolve_settings`, `apply_plan`, `read_ledger`, `read_graph`, `clear_graph` |
| `graphstage.load` | `load`, `check_graph`, `plan_from_graph`, `compare_with_a_new_process` |

- A compiler keeps what it has read, so later calls evaluate only the records that differ.
- `load` calls the function in `planned` with each plan before it applies the plan. An exception from it ends the load, so a limit of your own goes there, such as one on `len(plan.deleted)`.
- The mistakes of a commit are data: `Compiled.errors` and `Plan.errors`. A refused call raises a `GraphStageError`.
- `graphstage.db` and `graphstage.load` need the Neo4j driver of `pip install "graphstage[apply]"`.

## 11. Error and warning codes

An error leaves the plan without ops, and a warning does not. `gse show <path>` prints those of one record. Some warnings compare two commits: `MIXED_TYPES`, `REIDENTIFICATION`, `PARENT_CHANGED`, and `BROKEN_PATH` for a path that led to a record before. `gse show <path> <from>..<to>` prints them.

| Code | Kind | Cause | Fix |
|---|---|---|---|
| `AMBIGUOUS_REF` | Error | A reference is the key of one record and the path of another | Write what the message names: a text that leads to one of the two alone |
| `BAD_REFERENCE` | Error | A value of an `EdgeRule` or a `node.refer` cannot be a reference, a list of them is empty, an entry lacks the field of `key_from` or `type_from`, or a rule with a dot in its field finds something else than a mapping on the way | Correct the value or the entry |
| `BAD_VALUE` | Error | A value that no property, key, label or type can hold: no value, an empty or mixed list, a mapping, a date as a key | Correct it, or take a mapping with `flatten`, `ignore_fields`, `key_from` or `project`. The message has the line to write |
| `BROKEN_PATH` | Warning | A field without a rule holds a path that led to a record before, one that starts at its own folder or with `/` or `./`, or one that is one slip away from that of a record. Or a reference that waits holds the path of a record that moved | Write the path that the message names, or take the field out when the record is gone |
| `DANGLING_REF` | Error | No record has the key or the path, or the one that has it lacks the labels of `target` | Write what the message names, add the record, or use `on_missing="defer"` |
| `DUPLICATE_KEY` | Error | Several records have one key | Change all but one, and the references to them |
| `EDGE_CONFLICT` | Error | One relationship gets two different values for a property, or two entries of a field that an `EdgeRule` reads give it | Give one value, or write one entry. Two relationships between the same nodes need two types, or a record each |
| `IDENTITY_CONFLICT` | Error | The manifests that take a record give it different keys | Leave `identity` out of the one that only adds a label |
| `MANIFEST_LOAD_ERROR` | Error | A module does not run, a declaration is wrong, or there is no `GraphRules` or more than one | Correct the module |
| `MARKER_CONFLICT` | Error | A folder holds the markers of two kinds | Move one to a folder of its own |
| `MISSING_FIELD` | Error | A rule reads `record["name"]`, and the record lacks it | Add the field, or read it with `record.get("name")` |
| `MISSING_IDENTITY_FIELD` | Error | The field of `FieldIdentity` is absent or empty | Add it |
| `MISSING_PART` | Error | A folder lacks a `Part` | Add the file, or set `optional=True` |
| `MIXED_TYPES` | Warning | A property has another type than on as many nodes of the kind, or relationships of the type, or more | Give it one type |
| `NEEDS_PARENT` | Error | A record under `parent_required`, or with a key `within_parent`, lies in no other record | Move it |
| `NO_IDENTITY` | Error | No manifest that takes a record gives it a key | Set `identity`. `PathIdentity()` makes the path the key |
| `NO_RULE_FOR_PARENT` | Error | No `ParentEdge` fits the parent, under `nesting = "fail"` | Add a `ParentEdge`, or move the record |
| `PARENT_CHANGED` | Warning | A record lies in the folder of another record than before, or of none | None, if this was meant |
| `PARSE_ERROR` | Error | A file breaks a rule of [What a file must be](#what-a-file-must-be), or holds a refused spelling | Correct the lines that it names |
| `PART_CONFLICT` | Error | Two files of a folder have one field | Keep it in one |
| `PROPERTY_CONFLICT` | Error | A property gets two different values from two places, from two manifests, or from one line of a manifest, as in a loop | Give each a name of its own, or give one list of all values |
| `REIDENTIFICATION` | Warning | A record has another key, so it is another node | None, if this was meant |
| `REIDENTIFICATION_UNSUPPORTED` | Error | The manifests give a record another key, and none of its files was edited | Keep the key, or `gse clear` and `gse load` |
| `RESERVED_NAME` | Error | A property is named `_key` or `_staged` | Rename it |
| `RULE_ERROR` | Error | A method of a manifest raises, or returns something else than it has to | Correct the line that the entry names |
| `SEVERAL_KINDS` | Warning | Several manifests with an `identity` take one record, as when `refuges/quillbrook/tracks/heron-walk.yaml` is a refuge and a track | Narrow a `matches`, or set `identity = None` on the manifest that only adds a label |
| `TWO_ANSWERS` | Error | The rules of a record give another result when they run again | Take the answer from `ctx` alone, without a clock, a random number or a variable that calls share |
| `UNCLAIMED_FILE` | Warning | No manifest takes a data file, or files of a submodule or behind a link are not read | Correct its name, or the `identity`, `layout` or `matches` of a manifest, or list it in `ignore_paths` |
| `UNLISTED_LABEL` | Error | `node.label` gives a label that no manifest declares and `node_labels` leaves out | Correct or list it |
| `UNLISTED_TYPE` | Error | A type from the data is not in `relationship_types` | Correct or list it |
| `UNREAD_FIELD` | Error | No rule reads a field | Read it, or list it in `ignore_fields` |

`node.problem` adds `REFUSED` and the codes that a manifest gives it.

## 12. Limits

| Area | Limit |
|---|---|
| Values | No mapping, no null, no empty list and no list of several types. No date without a day, no duration and no point |
| Relationships | One of a type between two nodes in each direction |
| Records | One data file or one folder gives one node. The entries of a list give relationships and no nodes |
| Keys | A change of the rules alone cannot give existing records other keys |
| Memory | A compile holds the graph of a commit in memory |
| Git | The commits have to be complete on disk. A partial clone (`--filter`) lacks files |
| Constraints of your own | A plan creates before it deletes. A unique `name` can refuse a node that takes over the name of one that the same plan deletes |
| Large loads | A load in several transactions is visible while it runs |
