# Tutorial

A walk through the demo repository: a small set of people and teams whose history has one behaviour per commit. The commit ids are the same on every machine, so the output below is what the commands print.

## Before starting

```bash
just build          # once: builds the dev image
just fixture        # builds the demo repositories under fixtures/
just shell          # a shell inside the container
```

Inside the container:

```bash
cd fixtures/people-and-teams
alias gse="python -m graphstage"
```

## 1. The repository

```
$ git log --oneline main
9b3dd74 F2: people.py switches identity to email — mass re-identification
41aa24c F1: add manifests/contractors.py — schema change, zero data files
3577758 E1: delete teams/analytics.yaml — cascade
2e0a503 D2: frank loses employee_no — a label comes off
678ac64 D1: frank has email and employee_no — labels stack
6187f86 C4: carol's mentor moves to people/robert.yaml — edge churn
4b56006 C3: add erin — dave's auto-edge can now land
b43cf94 C2: dave's buddy names a file that does not exist
1957588 C1: carol's mentor names people/alice.yaml — an auto-edge
88480e1 B2: alice's id becomes alicia in place — the identity trap
a556a6c B1: rename bob.yaml to robert.yaml, same id inside
747d650 A4: change alice's name — a property update, nothing else
f944a7f A3: add teams/mna.yaml — the pending edge can now land
773115c A2: add bob, whose team mna does not exist yet
6ca9758 A1: add alice and analytics — two nodes, one declared edge
f678f65 A0: manifests only — empty graph
```

The repository holds two kinds of file:

| Kind | Where | Role |
|---|---|---|
| Data | `people/*.yaml`, `teams/*.yaml` | One file is one node, and its fields are the node's properties |
| Manifests | `manifests/*.py` | Python classes that say which files become which nodes, what a node's key is and which fields refer to other nodes |

![Two data files and two manifests on the left compile to two nodes and an edge on the right](diagrams/files-to-graph.svg)

## 2. A first plan

Commit A0 holds the manifests and A1 adds alice and her team.

```
$ gse plan f678f65 6ca9758
Plan: f678f65 -> 6ca9758
Phase 1 — create nodes:
  + (alice :Person) props: email, id, name, team
  + (analytics :Team) props: id, name
Phase 3 — create edges:
  + (alice)-[MEMBER_OF]->(analytics)
Summary: 3 op(s), 0 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

| Line | Reason |
|---|---|
| `(alice :Person)` | `manifests/people.py` matches the file and declares `label = "Person"` and `identity = FieldIdentity("id")` |
| `(alice)-[MEMBER_OF]->(analytics)` | The same manifest declares `EdgeRule(field="team", type="MEMBER_OF", target="teams")`, and alice's file has `team: analytics` |
| Phases 1 and 3 | A plan runs in five phases: create nodes, set properties and labels, create edges, delete edges, delete nodes |

`plan.json` holds the same plan with the Cypher statements it runs. Compiling the same two commits again writes the same bytes.

## 3. A reference whose target arrives later

A2 adds bob, whose file says `team: mna`. No file defines that team yet, and the rule was declared with `on_missing="defer"`.

```
$ gse plan 6ca9758 773115c
Plan: 6ca9758 -> 773115c
Phase 1 — create nodes:
  + (bob :Person) props: email, id, name, team
Pending obligations (visible, not applied):
  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]
Summary: 1 op(s), 1 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

Bob's node is created and the edge waits. With the default, `on_missing="fail"`, the plan would hold a `DANGLING_REF` error.

A3 adds `teams/mna.yaml` and changes no other file.

```
$ gse plan 773115c f944a7f
Plan: 773115c -> f944a7f
Phase 1 — create nodes:
  + (mna :Team) props: id, name
Phase 3 — create edges:
  + (bob)-[MEMBER_OF]->(mna)
Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

Bob's edge is created although bob's file is not in the diff: every compile resolves the references of every file.

## 4. A rename

B1 renames `people/bob.yaml` to `people/robert.yaml` and leaves its content alone.

```
$ gse plan 747d650 a556a6c
Plan: 747d650 -> a556a6c
  (no state changes)
Summary: 0 op(s), 0 pending, 0 warning(s), 0 error(s)

wrote plan.json
```

People are keyed by their `id` field, so the node is the same node at any path. In the second demo repository, `fixtures/people-and-teams-path-identity`, people are keyed by path and the same rename deletes one node and creates another.

## 5. An edited key

B2 changes alice's `id` from `alice` to `alicia`.

```
$ gse plan a556a6c 88480e1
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
  ! REIDENTIFICATION people/alice.yaml: identity key edited in place: 'alice' -> 'alicia'; the node keyed 'alice' is destroyed and 'alicia' created
Summary: 4 op(s), 0 pending, 1 warning(s), 0 error(s)

wrote plan.json
```

The plan deletes the node with the old key and creates one with the new key. It warns because a property that another program added to the old node is lost, and a relationship that it added stops the apply.

## 6. A refused delete

On the branch `e2-block`, the teams manifest changes to `on_delete = "block"` and the next commit deletes `teams/analytics.yaml` while alicia's file still names it.

```
$ gse plan 247ca62 1782eae
Plan: 247ca62 -> 1782eae
  (no state changes)
Pending obligations (visible, not applied):
  ? (alicia)-[MEMBER_OF]->(analytics)  [unresolved]
Errors (plan is UNAPPLIABLE):
  x BLOCKED_DELETE analytics: teams/analytics.yaml: on_delete=block refuses the delete; dependent edges: (alicia)-[MEMBER_OF]->(analytics)
Summary: 0 op(s), 1 pending, 0 warning(s), 1 error(s)

wrote plan.json
plan is UNAPPLIABLE: fix the errors above and re-plan
$ echo $?
2
```

A plan with an error has no ops, and `gse apply` refuses it. On `main`, commit E1 deletes the same file under `on_delete = "cascade"`, and that plan deletes the team and the edge into it.

## 7. Apply to a database

Start a database and name it in `.env` as the [README](../README.md) describes. If you ran the example there, the bundled database already holds a commit: replace it with `just neo4j-down` and `just neo4j`. Then open a new shell with `just shell` and repeat the `cd` and the `alias` of [Before starting](#before-starting). `gse apply --init` starts an empty database at a commit:

```
$ gse apply --init 6ca9758
ledger initialized at 6ca9758; cold start applied: 2 node(s), 1 edge(s)
```

Plan the next commit and apply it:

```
$ gse plan 6ca9758 773115c --out plan-a2.json
Plan: 6ca9758 -> 773115c
Phase 1 — create nodes:
  + (bob :Person) props: email, id, name, team
Pending obligations (visible, not applied):
  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]
Summary: 1 op(s), 1 pending, 0 warning(s), 0 error(s)

wrote plan-a2.json
$ gse apply plan-a2.json
applied: ledger moved 6ca9758 -> 773115c
```

An apply is one transaction. The database holds a ledger node with the commit its graph reflects, and an apply first checks that the plan starts from that commit. Applying the same plan again fails the check:

```
$ gse apply plan-a2.json
error: the ledger is at 773115c and this plan starts from 6ca9758, so the graph has moved since the plan was compiled; re-plan from 773115c1ab0ec893064bd518967df2c5524cf844
```

In the Neo4j browser, every node graphstage manages has the label `_Staged` and its key in the property `_key`:

```
MATCH (n:_Staged) RETURN n._key, labels(n);
MATCH (m:_StagingMeta) RETURN m.applied_ref;
```

## 8. The other commits

| Commit | Plan |
|---|---|
| A4 | A changed name is one `SetProps` |
| C1 | carol's field `mentor: people/alice.yaml` is the path of a data file, so it becomes a `MENTOR` edge with no rule declared |
| C2 | dave's `buddy` names a path with no file: no edge, no pending edge |
| C3 | erin's file arrives at that path and dave's `BUDDY` edge is created |
| C4 | carol's `mentor` changes: one edge deleted, one created |
| D1 | frank's file matches two manifests and gets both labels, `Person` and `Employee` |
| D2 | frank loses the field `employee_no`, and the `Employee` label with it |
| E1 | A team is deleted under `on_delete = "cascade"` |
| F1 | A new manifest, `contractors.py`, adds the label `Contractor` to two existing nodes. No data file changed |
| F2 | `people.py` changes its identity field, which would re-key every person. Refused with `REIDENTIFICATION_UNSUPPORTED` |
| `b3-conflict` | Two manifests give one file different keys: `IDENTITY_CONFLICT` |
| `b4-duplicate-key` | Two files resolve to one key: `DUPLICATE_KEY` |

## Next

| For | Read |
|---|---|
| Every rule the compiler applies | [SPEC.md](../SPEC.md) |
| The code, module by module | [graphstage/README.md](../graphstage/README.md) |
| The terms used here | [glossary.md](glossary.md) |
