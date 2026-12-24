# History and backends

| Feature | Recommended | Size |
|---|---|---|
| [History shapes](#history-shapes) | Tests over merges, the direction of a range shown by `gse plan`, and a limit on deletes at apply | S each |
| [Amazon Neptune](#amazon-neptune) | Stay on Neo4j until someone has a cluster and a use, and then probe before building | S now, L to support |

## History shapes

For a repository that declares `GraphRules`, `load()` of [Loading in one call](loading.md#loading-in-one-call) refuses a rewind, an empty target and a count of deletes above a limit, unless the caller allows each by name, and a plan of [format 2](engine.md#plan-format-2) says in `forward` whether its from commit is its to commit or one of its ancestors.

### Today

- A plan is a function of the trees of two commits. The compiler reads no parents and no merge base, so a range across a merge, an octopus merge, a rollback, or two commits on different branches compiles like any other.
- In four test repositories that hold clean merges, merges resolved by hand and an octopus merge, every ordered pair of commits, 420 per repository, gave either a compile error or a plan that turns the graph of the first commit into the graph of the second. Plans applied to Neo4j forward, across merges, backward and sideways left the graph equal to a rebuild.
- The plan does not say that it runs backward or sideways. A wrong target ref deletes nodes with exit status 0.
- A range can be refused while each commit in it passes. Three commits that remove a reference, delete its target under `on_delete="block"`, and write the reference again under `on_missing="defer"` plan one by one, and are a `BLOCKED_DELETE` as one range.
- A range can pass over a commit that does not compile.
- The compiler reads the local object store. A shallow clone that lacks the ledger's commit fails with `does not name a commit in this repository`.
- The demo repository has side branches and no merge commit, so no test plans across one.

| A pull request lands by | Tree on main |
|---|---|
| Merge commit or squash | The tree of the test merge that CI checked out, while the base has not moved |
| Rebase | Can differ from the test merge, since each commit is replayed |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Tests for history shapes | The test harness builds commits with several parents. A new `tests/test_merge_history.py` checks every ordered pair of a graph of 10 to 20 commits: a clean merge, a merge resolved by hand, a merge that gives `DUPLICATE_KEY`, an octopus merge and a merge with an unchanged tree | S | The direction stays invisible |
| B. Direction at plan time | `gse plan` prints whether the range runs forward, backward or between diverged commits, and refuses the last two without `--allow-rewind`. The plan file stays as it is | S | A plan file made elsewhere. A shallow clone, where ancestry cannot be answered |
| C. A limit on deletes | The summary counts node and edge deletes, and `gse apply` refuses a plan above a limit unless a flag is given. It works from the plan file alone, and also catches a forward plan that deletes much | S | |
| D. Direction in the plan file | `direction`, `from_tree` and `to_tree` in `plan.json`, checked by `gse apply`, with a new plan format so that an older `gse` refuses the file | M | |
| E. A ledger keyed by tree | The plan compiled for a pull request applies after the pull request lands | L | Not recommended. A rebase gives another tree, and the plan would apply again whenever the graph returns to that tree |

### Recommended

A, B and C. A pins what the compiler already does, B catches the wrong ref where the repository is at hand, and C catches it at apply.

### Steps

1. `tests/support/compiler_harness.py`: a builder that takes several parents per commit. `tests/test_merge_history.py` with the all-pairs check, a range that passes over a commit that does not compile, and the range that is refused while its steps pass.
2. `gitio.py`: `relation(repo, old, new)` from `descendant_of` in both directions, with `unknown` in a shallow clone.
3. `__main__.py`: the direction line and `--allow-rewind` on `plan`; the delete counts in the summary; `--max-deletes` on `apply`.
4. `SPEC.md` §10, and step 10 of `AGENTS.md`.

### Decide

- Whether a range may be refused while each of its commits passes. If that is unwanted, a helper can plan and apply each first-parent commit in turn.
- Whether a rollback needs a flag at all. A rollback is an ordinary plan, and the delete policy can refuse it: 18 of 201 backward pairs in one test repository were refused though the target compiles.

## Amazon Neptune

[The statements](shared-database.md#the-statements) for a shared database rest on a uniqueness constraint and on Neo4j's lock rules, and by its documentation Neptune has neither.

### Today

- Every statement is openCypher, and everything is tested against Neo4j 5. Nothing has run on Neptune.
- From the AWS documentation, read and not run:

| Part | On Neptune |
|---|---|
| `CREATE CONSTRAINT` | Unsupported. The only uniqueness Neptune enforces is the id of a node or an edge, so `gse apply --init` stops at its first statement |
| One node per key | Would rest on the custom id, `` MERGE (n:_Staged {`~id`: $key}) ``. An id is unique across the cluster, which holds one graph, so the key needs a namespace |
| Connection | `bolt+s://` on the cluster port with TLS. The default `neo4j://` asks for a routing table |
| Authentication | Public endpoints require IAM, which is a SigV4-signed token in place of a user and password |
| Driver | Neptune documents Bolt up to 4.0, and `neo4j>=5.28` installs a 6.x driver that shares only Bolt 3.0 with it |
| Statement forms not shown in the documentation | A null in a map parameter that removes a property, `SET` followed by `WITH` and `RETURN`, `SET` with `REMOVE` in one statement, several labels in one `SET` |
| Values | Strings, 64-bit integers, doubles and booleans are stored. A NUL character in a string is refused |
| Neptune Analytics | One query per HTTPS request and no transaction over several, so a plan cannot be applied as it is today |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Stay on Neo4j | `gse apply` names the server and stops when it is not Neo4j | S | Neptune |
| B. A grammar test | Every emitted statement parses with the published openCypher grammar, which catches Neo4j-only syntax without a cluster | S | What Neptune does with a valid statement |
| C. A probe script | `tools/backend_probe.py` sends each statement the package emits under a label prefix, and reports what the server accepts, the Bolt version, the round trip of each value type, where the refusal of a plain `DELETE` fires, and two overlapping ledger writes | S to write, plus a cluster and IAM access | Support itself |
| D. A dialect layer | `emit_op(op, dialect)` with the node pattern, the schema statements and the connection per backend. `plan.json` names its dialect, and `gse apply` refuses another | L | Neptune Analytics, retries on Neptune's conflict errors |
| E. Neptune over HTTPS | The `neptunedata` client of boto3 signs requests and removes the Bolt question. The plan has to become one query, which needs [batching](scale.md#apply-in-batches), and an error no longer names its op. It is the only route to Neptune Analytics | L | A transaction over several requests |

### Recommended

A and B now. C when someone has a cluster and a use for it, and D only from the probe's report: the rows of the table that decide its shape are unverified.

### Decide

- Whether Neptune is a target at all, and if so Neptune Database only or Analytics too.
- Whether the key moves into the node id there, which changes every `MATCH` the emitter writes.
