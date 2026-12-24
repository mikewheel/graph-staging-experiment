# Identity

| Feature | Recommended | Size |
|---|---|---|
| [Changing a key](#changing-a-key) | A `RekeyNode` op that renames the node in place, switched on per manifest | M to L |
| [Pending references](#pending-references) | Mark the references a plan opened, and let CI fail on them | S, then M for a listing command |
| [Smaller gaps](#smaller-gaps) | Four fixes | S each |

## Changing a key

### Today

A node has no identity besides its key, so a changed key compiles as one node deleted and another created.

| Change | Plan |
|---|---|
| An `id` edited in a file | Delete and create, with a `REIDENTIFICATION` warning. Under `on_delete="block"` it is refused while another file still refers to the old key |
| A manifest edit that changes the keys of unchanged files | Refused with `REIDENTIFICATION_UNSUPPORTED` |
| Two files swap ids, or a file takes the key of a deleted file | Each node keeps its key and receives the other file's properties, with a warning |
| A file moved and its `id` edited in one commit, or in one planned range | Delete and create, with no warning |
| A file moved under `PathIdentity` | Delete and create, with no warning |

- Delete and create loses what other programs put on the node. Their properties go with it, and a relationship they attached makes the apply refuse the delete.
- A key reference in another file is text that the author updates. Until then the compiler reports it as `DANGLING_REF`, as pending or as `BLOCKED_DELETE`.
- Two tests marked `xfail` hold the graph that a re-keying compiler has to reach for demo commit F2.

### Options for the mechanism

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. A `RekeyNode` op | `MATCH (n:_Staged {_key: $old}) SET n._key = $new`, in a new phase before the creates. The node keeps its properties, its relationships and its element id | M to L | Swaps and chains, where the new key is held by another node. Neo4j checks uniqueness on each write, so a direct swap fails and needs a temporary key |
| B. Delete and create, with the refusal lifted | `REIDENTIFICATION_UNSUPPORTED` becomes a warning. No new op | S | Everything other programs put on the nodes. One foreign relationship fails the whole apply |
| C. Ids that never change | Key each dataset on a field that is written once, refuse an edit of it, and let a rule find its target by a property: `EdgeRule(..., match="slug")` | S for the check, M for the lookup | Graphs that exist, and datasets whose only id is a natural key |

Measured on 1,000 people with two edges each: A is 1,000 ops, a 251 kB plan and 0.7 to 0.9 s to apply. B is 6,000 ops, 2.1 MB and 4.1 to 4.9 s.

### Options for the trigger

With A, the compiler has to know which key changes are one node renamed. The model compares graphs by key, so a rename of the wrong node passes every test that compares graphs, and the trigger is where a mistake gets in.

| Trigger | A rename happens when | Catches | Misses |
|---|---|---|---|
| Path | One path gives two keys at the two commits, and the new key is free | An edited `id`, a rule change | A move with an edit. A file reused for another entity renames the old node |
| Policy per manifest | `on_rekey = "rename"` switches the path trigger on for a dataset. `"replace"` is today's delete and create, and `"refuse"` makes an identity immutable | The same, where the owner of a dataset says so | The same |
| Rename list | `manifests/moved.yaml` holds reviewed pairs of old and new keys, as Terraform's `moved` blocks do | Moves, squashed ranges, any case a person can name | Dataset-wide changes need a generator for the pairs. Each edit of the list is a full refresh, and an entry stays until every database has passed its commit |
| Former keys in the file | `FieldIdentity("id", formerly="former_ids")` with `former_ids: [alice]` in the data file | Moves and squashed ranges, with the declaration next to the entity and no shared file | Rule changes |
| Acknowledged rule change | `identity = FieldIdentity("email", was=FieldIdentity("id"))` | A dataset-wide rule change, in one reviewed line | Single files |

### Recommended

A, with the policy per manifest and `"replace"` as its default, so that no repository changes behaviour until a manifest opts in. A rule change stays refused until the acknowledged form exists. The rename list or former keys can follow when moves need them. C is good practice for new datasets, and `AGENTS.md` already asks for stable ids.

### Steps

1. `db.py`: one read before the statements that checks every rename, old key present and new key free, and raises `ApplyError` otherwise. A rename that matches no node would otherwise commit and move the ledger.
2. `ops.py`: `RekeyNode(old_key, new_key)`. The plan format stays 1, and an older `gse` refuses the plan as an unknown op before it contacts the database.
3. `order.py`: phase 0. A create on a key that is still held would overwrite that node.
4. `compile.py`:
   - `apply_changeset` applies all renames first and at once, to nodes and to both ends of edges.
   - Both compile modes take the pairs that a file's own edit caused, where the new key is free and has one claimant, rename the previous state, and run the rest unchanged. The edited field then compiles to `SetProps`.
   - Delete policy: a reference that follows the node holds nothing. A surviving file that still names the old key is a dependent.
5. `manifest.py` and `loader.py`: `on_rekey`, validated at load.
6. `plan.py`: a phase 0 title and the line `~ (alice) => (alicia)`.
7. Tests:
   - The two `xfail` tests pass, and golden plan B2 becomes `RekeyNode` and `SetProps`.
   - A fold over the demo commits that carries a token per node, to assert that a file present at both commits keeps its node.
   - Another file names a re-keyed node by key, under block with fail, block with defer, and cascade with defer.
   - In the database: a foreign property and a foreign relationship survive a re-key, and a rename whose node is missing leaves the ledger where it was.
8. `SPEC.md` §3.3, §4 and §5, which describe seven ops and distinct keys.

### Decide

- Whether one path with two keys is always one entity in your data. Where files get reused, a rename list or former keys should be the only trigger.
- What a swap or a chain does: today's takeover with its warning, a refusal, or a rename through a temporary key.
- Whether more than one database follows a repository, which sets how long a rename list keeps its entries.

## Pending references

For a repository that declares `GraphRules`, [Pending references](projection.md#pending-references) gives each pending reference of a plan as data, with the file and the place that state it. `gse check`, which serves every repository, prints the count of pending references on a line of its own. The marks of options A and B stay open.

### Today

- A reference under `on_missing="defer"` whose target is absent is listed as pending, and its edge is created by the commit that adds the target.
- Every plan lists every open reference of its target commit, with nothing to tell the ones it opened from older ones.
- An entry holds the source key, the type and the referenced key. It has no file, field or age.
- `gse plan` exits with status 0 for any number of pending references.
- `PENDING_BACKLOG` is named in `ops.py` and in a test sample, and nothing emits it.

A misspelled key under `defer` therefore never fails. It waits in every plan among the references that are meant to wait.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. New and carried | The plan lists the references its range opened, and counts the older ones in one line. `build_plan` computes the split from the starting commit, and the op stays as it is | S | File, field, age |
| B. A status for CI | `gse plan --fail-on-new-pending` exits with a status of its own when the range opens a reference, and the plan stays appliable | S, after A | Long-standing entries |
| C. `gse pending <ref>` | A read-only command that lists each open reference with its file, field, target dataset and nearest existing key, with `--json` | M | Nothing shows in the plan itself |
| D. Fail on age | `gse pending <ref> --older-than N` fails when a reference is open at `ref` and at `ref~N` | S, after C | References that are meant to wait need a way out |
| E. A count warning | `PENDING_BACKLOG` with the number of open references, and `--max-pending N` | S | Which references, and where |
| F. Documentation | A Cypher query per rule that finds open references in the loaded graph, and the unused name deleted | S | A gate before the apply |

### Recommended

A and B, then C. A and B make a new typo visible and stoppable in the plan that introduces it. C adds the place to look and a suggested key. Use `PENDING_BACKLOG` for the count line of A, or delete the name.

### Steps

1. `plan.py`: `build_plan` keeps the pending list of the starting commit, which `materialize` already computes, and marks each entry of the plan as new or carried. The rendering lists the new ones and ends with `... and N open before this plan`.
2. `__main__.py`: `--fail-on-new-pending`.
3. A nearest-key hint for each new reference: `difflib.get_close_matches` over the keys that carry the target module's label.
4. `gse pending <ref>`, built on a public function beside `materialize` that returns each reference with its file and field. The field's position comes from the parser, since a data file can be JSON.
5. Tests: a reference is new in the plan that opens it and carried in the next; the per-commit plans and the one-range plan list the same set; the exit status; the command's text and JSON.

Age is optional. Line blame costs about 0.9 ms per commit of history for each reference, which is 73 s for 50 references over 2,000 commits. One walk over the history that records the last commit touching each file took 1.6 s for the same repository.

### Decide

- Whether `carried` may depend on where a range starts. The per-commit plans and the one-range plan list the same references and can mark them differently.
- Where a threshold lives, if one is wanted: a flag that CI passes, or a field on the rule.

## Smaller gaps

| Gap | Today | Change |
|---|---|---|
| A moved file and path references | A file moved with the same `id` keeps its node, and an edge from `mentor: people/alice.yaml` in another file is deleted with no message | The warning for a path that names no file, in [data model](data-model.md#smaller-gaps) |
| A node that keeps its key and loses a label | `on_delete="block"` guards deletes. When a file moves to a folder with another label, a reference that needs the old label loses its edge: pending under `defer`, `DANGLING_REF` under `fail` | Decide whether block also holds a label that a surviving reference needs |
| A warning that depends on the range | A move in one commit and an `id` edit in the next give a `REIDENTIFICATION` warning when planned per commit, and none when planned as one range | Former keys or a rename list give the same plan for both. Until then, plan per commit when ids change |
| One blocked delete that goes through | A referring file that moves to another path and takes the key of a second file, while that file takes its old key, does not hold the delete under `on_delete="block"`. The same swap without the move is refused | Compare referring files through the map of old to new keys |
