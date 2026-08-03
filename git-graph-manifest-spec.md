# Git-Graph Compiler — Manifest & Interface Spec (companion to fixture v2)

**Audience: the implementing agent.** This document pins the concrete
interfaces that fixture v2 assumes. Where anything here conflicts with
earlier scaffolding, THIS DOCUMENT WINS. Specifically:

> **The split: YAML files are DATA (one file = one node). Python files are
> RULES (manifests). There are no YAML manifests.** If earlier work created
> YAML manifest files, convert them to Python manifest classes per this spec.
> Earlier YAML *data* files (the node files under `people/`, `teams/`, etc.)
> are fine and should be kept.

Repo layout:

```
manifests/          # Python manifest classes — RULES (this spec)
  people.py
  teams.py
  employees.py
people/*.yaml       # DATA: one node per file
teams/*.yaml        # DATA: one node per file
```

---

## 1. Data files (YAML)

Plain flat-ish YAML. No reserved keys, no schema. Examples used by fixture v2:

```yaml
# people/alice.yaml  (A1)
id: alice
name: Alice Nguyen
email: alice@acme.example
team: analytics            # declared reference (rule in people.py)
```

```yaml
# people/carol.yaml  (C1)
id: carol
email: carol@acme.example
mentor: people/alice.yaml  # auto-hydration candidate (path-like string)
```

```yaml
# teams/analytics.yaml  (A1)
id: analytics
name: Analytics
```

Note the two reference styles: `team: analytics` is a **key** reference,
meaningful only because a declared EdgeRule says so. `mentor:
people/alice.yaml` is a **path** string, picked up by auto-hydration only
because it resolves in the tree.

---

## 2. FileContext — what strategies see

Strategies receive a `FileContext` and NOTHING else. All methods are pure
reads of one git tree (one commit). No filesystem, no clock, no network,
no randomness.

```python
class FileContext:
    path: str                    # repo-relative, e.g. "people/alice.yaml"
    def data(self) -> dict: ...  # parsed YAML content ({} if unparseable)
    def raw(self) -> bytes: ...  # raw blob
    # tree-level queries (for predicates on structure):
    def exists(self, path: str) -> bool: ...        # any path in this tree
    def children(self, path: str) -> list[str]: ... # for folder-node mode later
```

## 3. Identity strategies

```python
class IdentityStrategy(Protocol):
    def key(self, ctx: FileContext) -> str: ...

class PathIdentity:
    """Repo-wide DEFAULT. Node key = file path."""
    def key(self, ctx): return ctx.path

class FieldIdentity:
    """Key = a field inside the file. Missing field = compile error."""
    def __init__(self, field: str): self.field = field
    def key(self, ctx):
        d = ctx.data()
        if self.field not in d:
            raise CompileError(f"{ctx.path}: identity field '{self.field}' missing")
        return str(d[self.field])
```

**Resolution rule (unanimity + default):** every matching manifest MAY set
`identity`. Collect all proposals for a file; if they all yield the same key,
use it; if any two differ, raise `CompileError` naming the file and both
strategies; if none propose, use repo default (`PathIdentity`). There is no
precedence ordering anywhere.

## 4. Edge rules (declared layer)

```python
@dataclass
class EdgeRule:
    field: str                  # source field, e.g. "team"
    type: str                   # edge type, e.g. "MEMBER_OF"
    target: str                 # target manifest name, e.g. "teams"
    on_missing: str = "defer"   # "defer" | "fail"
```

Semantics: for each node whose file has `field`, create edge
`(node)-[:type]->(target-node with matching key)`. If the target key does not
exist in this tree: `defer` = record a **pending edge** (visible, reported in
compile output, auto-completed when the target appears); `fail` = compile
error.

## 5. Auto-hydration (convention layer)

For every string value in a node file that is NOT covered by a declared
EdgeRule: if the string **resolves to an existing data file in the same
tree**, emit an edge to that file's node. Edge type = `canon(field_name)`:

```python
def canon(field: str) -> str:
    # deterministic, fixed forever: snake/kebab/camel -> UPPER_SNAKE
    return re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"(?<!^)(?=[A-Z])", "_", field)).upper()
    # mentor -> MENTOR, reportsTo -> REPORTS_TO, "works-with" -> WORKS_WITH
```

If the string does not resolve: it is inert data. No pending obligation.
**BUT** the compiler must maintain a reverse index of unresolved path-like
candidates, re-checked on every file add, so that a target arriving in a
later commit materializes the edge (fixture C3). Path-like = matches
`^[\w./-]+\.(yaml|yml|json)$` and stays inside the repo.

## 6. Manifest base class and the concrete four

```python
class NodeManifest:
    label: str                          # e.g. "Person"
    identity: IdentityStrategy | None = None   # None = no proposal
    edges: list[EdgeRule] = []
    on_delete: str = "cascade"          # "cascade" | "block"
    def matches(self, ctx: FileContext) -> bool: ...   # label predicate
```

```python
# manifests/people.py
class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")      # Phase B parametrizes this; see §8
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams")]
    def matches(self, ctx):
        return ctx.path.startswith("people/") or "email" in ctx.data()

# manifests/teams.py
class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "cascade"               # E2 variant flips this to "block"
    def matches(self, ctx):
        return ctx.path.startswith("teams/")

# manifests/employees.py — stacks with Person (D1), agrees on identity
class Employees(NodeManifest):
    label = "Employee"
    identity = FieldIdentity("id")
    def matches(self, ctx):
        return "employee_no" in ctx.data()

# manifests/contractors.py — added only in commit F1
class Contractors(NodeManifest):
    label = "Contractor"
    def matches(self, ctx):
        return "agency" in ctx.data()
```

Discovery: every `NodeManifest` subclass found in `manifests/*.py` **at the
commit being compiled** (load manifest code from the git tree, not the
working directory — F1/F2 depend on this).

## 7. Changeset IR (compiler output, Cypher input)

```python
CreateNode(key, labels: set[str], props: dict)
DeleteNode(key)                          # cascade handled by planner
SetProps(key, props: dict)               # only changed props
AddLabel(key, label) / RemoveLabel(key)  # D1/D2
CreateEdge(src_key, type, dst_key)
DeleteEdge(src_key, type, dst_key)
PendingEdge(src_key, type, dst_key_ref)  # bookkeeping, not emitted as Cypher
CompileError(...)                        # B3/E2: an OUTPUT, under test
```

Ordering: topological — node creates before edges that touch them; edge
deletes before node deletes.

## 8. Test harness contract

- Oracle: `materialize(tree)` = fresh compile of the full tree into the
  in-memory graph model (dict of nodes by key + set of edge tuples). Runs
  after EVERY commit; asserted equal to incrementally-maintained state.
- Phase B parametrization: run B-commits twice — fixture variant where
  `People.identity = FieldIdentity("id")` and variant where People makes no
  proposal (falls to `PathIdentity` default). Expected values differ; both
  are asserted (see fixture v2 table).
- Compile errors (B3, E2) are asserted as raised errors with the file path
  and conflicting parties present in the message.
- Ledger mode only: current state = materialize(previous commit). No Neo4j
  reads in tests; Cypher emission tested as text against golden files.

**If anything in fixture v2 is unimplementable as specified here, stop and
say so rather than improvising an interface.**
