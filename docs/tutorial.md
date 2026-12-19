# Tutorial: your first migration

This walkthrough uses the **demo repository** — a tiny org chart whose git
history is a story, one behavior per commit. You'll compile plans, read
them, watch the compiler refuse something dangerous, and apply changes to a
real database. Every terminal snippet below is genuine output; because the
demo repo is generated with fixed timestamps, you will see the *same commit
ids* on your machine.

You need the dev container built (`make build` — see {doc}`/SETUP` for the
one-time setup).

## 1. Meet the repository

```bash
make fixture        # generates the demo repos under fixtures/
make shell          # a shell inside the container
cd fixtures/people-and-teams
git log --oneline --graph --all
```

```
* b11d59d b4: ivan claims id bob — two files, one key under FieldIdentity
| * 1782eae e2-block 2/2: delete analytics — compile must refuse
| * 247ca62 e2-block 1/2: switch teams to on_delete: block
| | * c5379bd b3-agree: grace matches two manifests that agree on identity
| |/
|/|
| | * 0f9d557 b3-conflict: grace matches two manifests that disagree on identity
| |/
|/|
| | * 9b3dd74 F2: people.py switches identity to email — mass re-identification
| | * 41aa24c F1: add manifests/contractors.py — schema change, zero data files
| | * 3577758 E1: delete teams/analytics.yaml — cascade
| |/
| * 2e0a503 D2: frank loses employee_no — a label comes off
| * 678ac64 D1: frank has email and employee_no — labels stack
| * 6187f86 C4: carol's mentor moves to people/robert.yaml — edge churn
| * 4b56006 C3: add erin — dave's auto-edge can now land
| * b43cf94 C2: dave's buddy names a file that does not exist
| * 1957588 C1: carol's mentor names people/alice.yaml — an auto-edge
|/
* 88480e1 B2: alice's id becomes alicia in place — the identity trap
* a556a6c B1: rename bob.yaml to robert.yaml, same id inside
* 747d650 A4: change alice's name — a property update, nothing else
* f944a7f A3: add teams/mna.yaml — the pending edge can now land
* 773115c A2: add bob, whose team mna does not exist yet
* 6ca9758 A1: add alice and analytics — two nodes, one declared edge
* f678f65 A0: manifests only — empty graph
```

Two kinds of file live here. **Data**: YAML files, one per node
(`people/alice.yaml`, `teams/analytics.yaml`). **Rules**: Python classes
under `manifests/`, which say which files become which kinds of node, what a
node's identity is, and which fields are references to other nodes. The
rules are ordinary committed files — so when the rules change, that's a
commit too, and the story's F commits use exactly that.

In the commands below, `gse` is spelled `python -m graphstage` (inside the
container the repo is importable without installing anything).

## 2. The first plan

Commit `A0` holds only the rules; `A1` adds alice and her team. Ask what it
would take to move a graph from one to the other:

```
$ python -m graphstage plan f678f65 6ca9758 --repo .
Plan: f678f65 -> 6ca9758
Phase 1 — create nodes:
  + (alice :Person) props: email, id, name, team
  + (analytics :Team) props: id, name
Phase 3 — create edges:
  + (alice)-[MEMBER_OF]->(analytics)
Summary: 3 op(s), 0 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

Reading it: two nodes will be created, then one relationship. The
`MEMBER_OF` edge exists because alice's file contains `team: analytics` and
the People manifest declared that the `team` field is a reference into the
teams dataset — no edge file anywhere. The numbered *phases* are the fixed
execution order (create nodes, update, create edges, delete edges, delete
nodes), which is what lets an edge always find both of its endpoints.

Alongside the readable rendering, `plan.json` now holds the same plan as a
reviewable artifact: the operations, any warnings, and the actual Cypher
statements that will run. It is byte-deterministic — compile the same two
commits on any machine and you get the identical file.

## 3. A reference to something that doesn't exist yet

Commit `A2` adds bob, whose file says `team: mna` — but no `mna` team file
exists yet. The People manifest chose the policy `on_missing="defer"` for
that rule, so:

```
$ python -m graphstage plan 6ca9758 773115c --repo .
Plan: 6ca9758 -> 773115c
Phase 1 — create nodes:
  + (bob :Person) props: email, id, name, team
Pending obligations (visible, not applied):
  ? (bob)-[MEMBER_OF]->(mna)  [target absent]
Summary: 1 op(s), 1 pending, 0 warning(s), 0 error(s)
```

Bob's node lands; the edge *waits*, and the plan says so out loud. (Without
that explicit `defer` in the manifest, the default is stricter: an
unresolved reference fails the compile.)

Commit `A3` adds the missing team file — and nothing else. Watch what the
compiler does with a diff that never mentions bob:

```
$ python -m graphstage plan 773115c f944a7f --repo .
Plan: 773115c -> f944a7f
Phase 1 — create nodes:
  + (mna :Team) props: id, name
Phase 3 — create edges:
  + (bob)-[MEMBER_OF]->(mna)
Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)
```

The waiting edge materializes. This is the tutorial's first genuinely hard
moment: a compiler that only looked at changed files would miss it, because
bob's file is not in the diff. graphstage re-checks the open obligations of
*unchanged* nodes against every new commit — and the test suite proves the
result always matches a from-scratch rebuild.

## 4. Renames are free (when you say so)

Commit `B1` renames `bob.yaml` to `robert.yaml` without touching its
contents. To git that's a delete plus an add. To the graph:

```
$ python -m graphstage plan 747d650 a556a6c --repo .
Plan: 747d650 -> a556a6c
  (no state changes)
Summary: 0 op(s), 0 pending, 0 warning(s), 0 error(s)
```

An empty plan. The People manifest declared `identity =
FieldIdentity("id")` — a node's identity is the `id` *inside* the file, so
moving the file is a filing decision, not a data event. (The demo builds a
second variant of itself where People makes no identity choice and nodes
are keyed by path instead; there, the same rename is honestly a delete plus
a create. Identity is a policy you pick per dataset, with the tradeoffs
documented — not an accident.)

## 5. The identity trap — loud, not silent

Commit `B2` is the sharp edge of field-based identity: someone edits
alice's `id` in place, `alice` → `alicia`. Same file, one changed line —
but under the declared policy, that *is* the death of one node and the
birth of another:

```
$ python -m graphstage plan a556a6c 88480e1 --repo .
Plan: a556a6c -> 88480e1
Phase 1 — create nodes:
  + (alicia :Person) props: email, id, name, team
Phase 3 — create edges:
  + (alicia)-[MEMBER_OF]->(analytics)
Phase 4 — delete edges:
  - (alice)-[MEMBER_OF]->(analytics)
Phase 5 — delete nodes:
  - (alice)
Warnings:
  ! REIDENTIFICATION people/alice.yaml: identity key edited in place:
    'alice' -> 'alicia'; the node keyed 'alice' is destroyed and 'alicia'
    created (fixture B2's sharp edge, loudly)
Summary: 4 op(s), 0 pending, 1 warning(s), 0 error(s)
```

The plan is correct, and it *warns you anyway* — because "typo fix destroys
node history" is exactly the kind of thing you want to see in review, not
discover later.

## 6. A compile that refuses

On the `e2-block` side branch, the teams manifest is flipped to
`on_delete = "block"` and then `teams/analytics.yaml` is deleted — while a
person still points at it:

```
$ python -m graphstage plan 247ca62 1782eae --repo .
Plan: 247ca62 -> 1782eae
  (no state changes)
Pending obligations (visible, not applied):
  ? (alicia)-[MEMBER_OF]->(analytics)  [target absent]
Errors (plan is UNAPPLIABLE):
  x BLOCKED_DELETE analytics: teams/analytics.yaml: on_delete=block refuses
    the delete; dependent edges: (alicia)-[MEMBER_OF]->(analytics)
$ echo $?
2
```

The identical file deletion on the main branch (commit `E1`) compiles fine,
because *there* the manifest says `cascade`. Same diff, different law — the
rules at the commit being compiled decide, and enforcement happens at plan
time, with a nonzero exit code your CI can see, before any database is
involved.

## 7. Apply it to a real database

Start the disposable database and point your `.env` at it (see
{doc}`/SETUP`), then bootstrap a graph at `A1` and walk it forward:

```
$ python -m graphstage apply --init 6ca9758 --repo .
ledger initialized at 6ca9758; cold start applied: 2 node(s), 1 edge(s)

$ python -m graphstage plan 6ca9758 773115c --repo . --out plan-a2.json
$ python -m graphstage apply plan-a2.json
applied: ledger moved 6ca9758 -> 773115c
```

Apply is one transaction. A hidden bookkeeping node in the database — the
**ledger** — records which commit the graph currently reflects, and every
apply first checks-and-moves it. Try replaying the same plan:

```
$ python -m graphstage apply plan-a2.json
error: the ledger is at 773115c and this plan starts from 6ca9758, so the
graph has moved since the plan was compiled; re-plan from
773115c1ab0ec893064bd518967df2c5524cf844
```

A stale plan cannot fire, ever — the check and the data changes commit
together or not at all. Open the Neo4j browser (http://localhost:7474 for
the bundled instance) and you'll find alice, analytics, and bob, each
carrying a `_key` property and a `_Staged` marker label that mark them as
managed by graphstage. Properties *you* add by hand are preserved by later
updates; relationships you add by hand will loudly block any managed delete
that would sweep them away — foreign data is respected in both directions.

## 8. The rest of the story

The remaining commits each demonstrate one more behavior. In brief:

| Commits | What they show |
|---|---|
| `A4` | Editing a name compiles to exactly one property update — no node churn, no edge churn. |
| `C1`–`C4` | The *convention layer*: a field whose value looks like a repo path (`mentor: people/alice.yaml`) becomes an edge automatically when the target exists — and stays inert plain data when it doesn't. `C3` repeats the A3 trick for this layer: the target arrives, the waiting edge lands, dave's file never appears in the diff. |
| `D1`–`D2` | Labels are derived, not sticky: frank matches two manifests and gets both labels on one node; when his `employee_no` disappears, the `:Employee` label comes off. |
| `E1` | The cascade delete: the team node goes, the edges into it go, the members remain. |
| `F1` | A *rules-only* commit: a new manifest arrives and two existing people gain a `:Contractor` label — the plan is exactly two label additions, though no data file changed. |
| `F2` | The declared stretch goal: changing a dataset's identity rule re-keys every node. v0 refuses it loudly rather than doing silent surgery; the intended semantics are pinned as expected-failure tests. |
| `b3-*`, `b4` | The refusals: two manifests proposing *different* identities for one file, and two files claiming the *same* key, are compile errors that name every party involved. |

Each of those sentences is enforced by a test — mostly by the **oracle**:
after every commit, applying the incremental plan must produce a graph
identical to compiling the whole tree from scratch. Nobody hand-writes an
expected result; the story and the rebuild are the arbiters.

## Where to next

- {doc}`/SETUP` — the full environment guide, including using your own
  Neo4j and installing the library with pip.
- {doc}`/ARCHITECTURE` — how the compiler actually works, and why it's
  shaped that way.
- {doc}`/docs/glossary` — the project's vocabulary on one page.
- Write your own repo: copy the shape of the demo (`manifests/` + data
  directories), start with one manifest and three files, and `gse plan`
  from your first commit.
