# Data model

| Feature | Recommended | Size |
|---|---|---|
| [List values](#list-values) | Flat lists of one scalar type, with a null still an error | M |
| [Unquoted YAML values](#unquoted-yaml-values) | Refuse an unquoted key or reference that does not read back as written | S |
| [References from a list](#references-from-a-list) | Each element of a list is one reference | S, after list values |
| [Edge properties](#edge-properties) | A node per relationship now, properties on the edge when one-hop queries need them | S now, M to L later |
| [Smaller gaps](#smaller-gaps) | Five fixes | S each |

## List values

For a repository that declares `GraphRules`, [`project` and the node builder](projection.md#project-and-the-node-builder) builds option A: a list of one scalar type is a list property, and an empty list is an error that says to leave the field out.

### Today

- A value in a data file is a string, a 64-bit integer, a finite float or a boolean. A list, a mapping, a null and an unquoted date are each a `PARSE_ERROR`.
- Values are compared by type and text, so `1`, `1.0` and `true` are three values.
- Snapshots, ops and plan files can hold a flat list whose elements share one type (`SPEC.md` §4), so a caller that builds its own snapshots can use lists.
- Neo4j 5.26 stores a list whose elements share one scalar type, and the empty list. It refuses a list of mixed types, a list that holds a null, a nested list and a map. It stores `[1, 2.0]` as two floats without an error.
- A field with several values is written as one string with a separator, or as one node per value.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Flat lists of one scalar type | A value is a scalar or a list of scalars of one type. Every other shape stays an error | M | Maps, typed dates |
| B. Lists in declared fields only | A manifest names its list fields and says whether each is ordered or a set. A list in another field stays an error | M | Maps, typed dates |
| C. A null means the field is absent | `nickname:` and `nickname: null` give no property | S | A value blanked by accident removes its property, and the edge a reference field gave, without an error |
| D. Typed dates | An unquoted date becomes a Neo4j `DATE` or `DATETIME`, with a tagged form in plan files | M to L | PyYAML's date pattern also matches part numbers such as `1234-56-78`, and keeps microseconds only |
| E. Field types declared in the manifest | `fields = {"tags": List(Text), "born": Date, "zip": Text}`. The reader converts and validates the declared fields | L | Nothing in principle. It also covers text that reads as a number |
| F. Lists and maps stored as JSON text | One canonical string per value | S | Cypher cannot query inside the value, and a reference inside it cannot become an edge |

### Recommended

A, with a null still an error. It accepts what Neo4j stores unchanged, and no file that compiles today changes meaning. A prototype of A kept the compiler's invariant over 7,283 random transitions and loaded into Neo4j as typed lists. E is the place for dates once they are wanted.

### Steps

1. `manifest.py`, `file_props`: accept a list under the rules that `ops.py` has for a property value. `[1, 2.0]` and `[true, 1]` stay errors, and so does a list in an identity field.
2. `FileContext.data()`: return a deep copy, so that a predicate cannot change a list.
3. Tests: accepted and refused lists in `test_input_discipline.py`, and a changed list in a data file in `test_scalar_types.py`.
4. `SPEC.md` §1, and the value rules of `AGENTS.md`.

### Decide

- Whether `tags: []` is a stored empty list or the same as no field.
- Whether the order of elements is data. For a set, the reader can sort the elements and a reorder stops being a change.

## Unquoted YAML values

For a repository that declares `GraphRules`, [The reader](sources.md#the-reader) goes further than option B: a plain scalar has one spelling per type, so every whole number reads back as written, and a fraction or a truth value as a key or a reference is an error.

### Today

`.yaml` and `.yml` files are read by PyYAML's YAML 1.1 rules, which change some unquoted text:

| Written | Read as |
|---|---|
| `country: NO`, `flag: yes`, `on`, `off` | A boolean |
| `zip: 01234` | 668 |
| `port_map: 22:22`, `duration: 1:30:00` | 1342, 5400 |
| `pop: 1_000_000`, `mask: 0b1010` | 1000000, 10 |
| `version: 1.10` | 1.1 |
| `phone: +15551234567` | An integer |

- Keys and references take the same readings: `id: 0123` gives the key `83`, and `id: no` in one file with `id: off` in another is `DUPLICATE_KEY False`.
- An unquoted date is refused with the type name `date` and no advice to quote it. A nested object in a `.json` file is reported as `_JsonObject`.
- The printed plan lists property names without values, so a changed value shows only in `plan.json`.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Fix the messages | The date message says to quote the value, and a JSON object is named as one | S | Every silent change |
| B. Read-back rule for keys and references | An unquoted value in an identity field or a declared reference field must print back as written. Otherwise it is a `PARSE_ERROR` that says to quote it | S | Properties such as `zip: 01234` |
| C. Refuse what YAML 1.1 and 1.2 read differently | An unquoted `yes`, `no`, `on`, `off`, base-60 number, octal or underscored number in any field is a `PARSE_ERROR` that names both readings | M | `1.10`, `+15551234567`, `007` and `0x1F`, which both versions change. Many errors on the first upgrade |
| D. Read by YAML 1.2 rules | Only `true` and `false` are booleans, and base-60 numbers are gone | M to L | Leading zeros. Values of files that compile today change, so each loaded graph needs a migration, and the ledger has to record which reader built it |
| E. Field types declared in the manifest | Option E of list values | L | |

B and C refuse spellings that a loaded commit may hold, and `gse plan` cannot start from a commit that does not compile. A switch on the manifest (`strict_scalars = True`) avoids that. Rules are loaded from the tree being compiled, so an older commit is read by its own rules in both directions, and switching the rule on is a manifest edit, which compiles as a full refresh. The default stays off, because a default applies to old commits too.

### Recommended

A and B, with B behind the manifest switch. A changed reading does its damage in keys, where two files collide or a reference misses. B caught all ten key spellings tried against it (`0123`, `007`, `010`, `no`, `12:30`, `1.10`, `+15551234567`, `1_000`, `0x1F`, and `team: 01`) and left the test suite passing. C adds little for a repository whose files are written by a library, which quotes such text.

### Steps

1. Messages: "quote it if it is text" for a date, and "a JSON object" for a nested object.
2. `NodeManifest.strict_scalars`, validated at load as `on_delete` is.
3. `manifest.py`: keep the written text of each unquoted top-level scalar. For a manifest with the switch on, compare it with `str(value)` for the identity field and for each `EdgeRule.field`.
4. Tests: the ten spellings are refused; `id: 42`, a quoted id and a field that is no key are accepted; a plan runs from a commit without the switch to one with it, and back.
5. `SPEC.md` §1.3 and §2, and the table of unquoted YAML in `AGENTS.md`.

An id that already reads differently has the changed reading as its key. Quote such ids, and the references to them, in a commit of their own before switching the rule on. Each is a delete and a create with a `REIDENTIFICATION` warning.

## References from a list

For a repository that declares `GraphRules`, [Relationships](projection.md#relationships) builds option B for a field with an `EdgeRule` and the direction of option C as `incoming=True`, with `key=` and `props_from=` on `EdgeRule` for a list of mappings. A list of paths in a field without a rule stays a list of text. Two entries that name one target are one relationship whose properties are joined, and a rule that a list holds at least one entry is the manifest's own check with `node.problem`.

### Today

- One field gives at most one edge.
- Three shapes cover relationships to several nodes: a reference on the "many" side, a node per relationship, and numbered fields with one rule each. `AGENTS.md` describes them.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Keep the three shapes | A test that pins the node-per-relationship shape | S | A list on the "one" side, such as `members: [alice, bob]` in a team file |
| B. Each element of a list is one reference | In a declared field each element is a key. In an undeclared field each element is checked for a path | S, after list values | Data on each link. The order stays in the property |
| C. A direction on `EdgeRule` | `direction="in"` makes the edge run from the target to the file that holds the field | L | Lists. It separates the file that owns an edge from the node the edge starts at, throughout `compile.py` and the delete policy |

### Recommended

B, after list values. It changes one function, `_resolve_edges`, and adds no op and no Cypher. The edge diff and the delete policy work on its result unchanged. A prototype kept the invariant over the same 7,283 transitions, with up to eight edges from one field.

### Steps

1. `_resolve_edges`: loop over the elements in the declared branch and in the path-reference branch, with the label check, `on_missing` and the `DANGLING_REF` or pending report per element.
2. Fix the semantics in tests:
   - A duplicate element gives one edge.
   - Each distinct missing element gives one `DANGLING_REF` or one pending entry.
   - A reorder is a property update with no edge op.
   - An element that names a deleted node blocks the delete as a scalar reference does.
3. A randomized test over declared lists, path lists, both delete policies and rule edits.
4. `SPEC.md` §1.1 and §2.3, and the modelling table of `AGENTS.md`.

### Decide

- Whether a duplicate element is an error.
- Whether a rule can require at least one element.

## Edge properties

For a repository that declares `GraphRules`, [Relationships](projection.md#relationships) puts properties on relationships, written as `props_from=` on `EdgeRule` or as `node.refer(..., props=...)`. It differs from options B and C in four places: `SetEdgeProps` runs in the third phase, two statements that give one relationship different values are `EDGE_CONFLICT`, the marker comes only with a declared lookup ([Ownership](shared-database.md#ownership)), and a plan is format 2 whenever either side declares `GraphRules` ([Plan format 2](engine.md#plan-format-2)).

### Today

- An edge is a source key, a type and a target key, held in a set. It has no properties, and two nodes have at most one edge of a type in each direction.
- `CreateEdge` is a `MERGE` on the bare pattern, so it adopts a relationship of that type that something else created between two managed nodes. `DeleteEdge` deletes every relationship of that type between the pair, that one included.
- Data on a relationship is modelled as a node per relationship, which adds two graph elements per link and a second hop to queries.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Keep a node per relationship | A test that pins the shape | S | One-hop relationships that carry data |
| B. Properties from sibling fields | `EdgeRule(field="team", type="MEMBER_OF", target="teams", props={"since": "team_since"})` copies fields of the same file to the edge. `CreateEdge` gains `props`, and a `SetEdgeProps` op is added | M to L | The data is stored on the node too. One file gives two targets different properties only through numbered fields |
| C. A reference written as a mapping | `manager: {to: people/a.yaml, since: 2024}`, also as a list element. Built on the ops of B | S to M, after B | One property set per source, type and target |
| D. Relationship files compiled to keyed relationships | A manifest marks a file as an edge. The relationship carries the file's key as `_key` and the other fields as properties. Ops address it by key, and each relationship type gets a uniqueness constraint, which needs Neo4j 5.7 | L | Writing a link without a file of its own. It is the only option with two edges of one type between two nodes |

Four parts of B and C to settle before building them:

| Part | Choice |
|---|---|
| Plan format | Write format 2 only for a plan that carries edge properties, and read 1 and 2. Raising the format for every plan changes all golden plans and refuses every plan file written earlier |
| Relationships created by others | `SET r = $props` after a `MERGE` that adopted a foreign relationship overwrites its properties. A marker on managed relationships, `MERGE (a)-[r:T {_staged: true}]->(b)`, limits create, update and delete to managed ones. It changes the statement text of every plan, and each loaded graph needs one pass that marks its relationships |
| The mapping form | Accept a mapping only in a field an `EdgeRule` declares. Elsewhere the properties of a mapping whose `to` names no file would be dropped without a message |
| Ordering | `SetEdgeProps` belongs in phase 2, "set props / flip labels" |

### Recommended

A now. B and then C when queries need a relationship that carries data in one hop. Prototypes of B and C kept the invariant over 3,357 and 3,892 random transitions and matched Neo4j in 200 database states each.

Write speed is a weak reason to build B. Sent one statement at a time, a link as a node took 2.97 ms and a relationship with properties 1.05 ms. [Batched](scale.md#apply-in-batches), the difference nearly disappears.

### Steps for B and C

1. The plan reader refuses an op field it does not know ([smaller gaps](#smaller-gaps)).
2. Decide how relationships created by others are treated.
3. `model.py`: properties per edge on `Snapshot`, compared with value types. `ops.py`: `CreateEdge.props` and `SetEdgeProps`. `emit.py`: `MERGE` on the bare pattern, then `SET r = $props`. `compile.py`: `_resolve_edges` returns properties per edge, and two rules that give one edge different properties are an `EDGE_PROP_CONFLICT`.
4. `loader.py`: validate `EdgeRule.props` at load.
5. Tests: the round trip and phase of the new op, the statement shapes, the invariant over create, update, unset and repoint, a manifest edit that adds `props`, relationship properties in `test_apply_neo4j.py`, and one new golden plan.
6. C: a mapping in a declared field gives the target and the edge's properties, and the node keeps the target as its property.
7. `SPEC.md` §1, §4 and §6.

### Decide

- Whether two edges of one type between two nodes are needed without a file per link. Only D gives that.
- Whether `CreateEdge` replaces a relationship's properties (`SET r = $props`, the database equals the commit) or adds to them (`SET r += $props`, properties set by others survive, as they do on nodes).

## Smaller gaps

[Plan format 2](engine.md#plan-format-2) closes the first row for a repository that declares `GraphRules`: a reader that does not know the format refuses the file. Under the declaration a text of a default `project` that ends in a data ending and is the path of no file node or marker is listed in the plan's `unused` ([What a plan says about names](projection.md#what-a-plan-says-about-names)), a blank reference is `BAD_REFERENCE`, and a key longer than 4,000 bytes is `BAD_VALUE` ([The reader](sources.md#the-reader)).

| Gap | Today | Change |
|---|---|---|
| Unknown field in an op | Ignored, so a plan written by a later version loses data without a message | Refuse it |
| Edge type from a field name | A field that holds a path gives a type from its ASCII letters and digits: `größe` gives `GR_E`, and `導師` gives no edge and no message | Refuse a path reference in a field whose name has other characters, and say to declare an `EdgeRule` |
| A path that names no file | `friend: people/alicia.yaml` stays a property with no report when the file is absent | A warning for a value shaped like a data-file path that names none |
| Blank reference | `team: ""` under a rule is a `DANGLING_REF` | Decide whether a blank value means no reference |
| Key length | A key longer than the limit of Neo4j's index, about 8 kB, fails at apply | Refuse it at compile |
