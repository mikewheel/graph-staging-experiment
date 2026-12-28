# Tutorial

A walk through the demo repository, which holds people, teams and projects. Each commit of its history shows one behaviour. The commit ids are the same on every computer, so the commands print what is quoted here.

## Before starting

The [README](../README.md) describes the setup, with the `.env` for the database. On the computer:

```bash
just neo4j          # an empty database, for the last steps
just fixture        # builds the demo repository
just shell          # opens a shell in the container
```

In that shell:

```bash
cd fixtures/people-and-teams
alias gse="python -m graphstage"
```

## 1. The history

```
$ git log --oneline --reverse main
68cd52a A0: the rules for people and teams
b266d81 A1: add alice and the analytics team
39eaf21 A2: add bob, whose team has no file yet
f10fdf1 A3: add the team of bob
257482a A4: change the name of alice
ea99c6d B1: rename bob.yaml to robert.yaml
cd39f69 B2: change the id of alice to alicia
2ff2464 C1: add carol, whose mentor is the path of alice.yaml
e94e963 C2: add dave, whose buddy is a path without a file
d852d45 C3: add the buddy of dave
e57e1d1 C4: change the mentor of carol
553b1f8 D1: add frank and heidi, and a label for employees
053fc25 D2: remove the employee number of frank
7e18bcb E1: delete the analytics team
1d7626b E2: alice joins the team of bob
d76ec17 F1: add the project atlas, which is a folder
02fd1f5 F2: list the members of atlas
8f80747 F3: add two milestones in the folder of atlas
b6e04e2 F4: name the relationship between a project and a milestone
a3827ae F5: add links that name their own type
92e03a2 F6: move the folder of atlas
f82fdbe F7: add the project borealis, with a slip in the name of its file
4f97412 F8: correct the name of the file
e93aab4 G1: add a label for people who come from an agency
1dde8ce G2: take the name of a milestone as its key
```

Data files lie under `people/`, `teams/` and `projects/`, and the rules under `manifests/`. The first commit has the rules for people and teams, and no data.

## 2. Files become nodes

A1 adds a person and a team:

```
$ git show b266d81:people/alice.yaml
id: alice
name: Alice Nguyen
team: analytics
$ git show b266d81:teams/analytics.yaml
id: analytics
name: Analytics
```

The rules for people are one class:

```
$ git show b266d81:manifests/people.py
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [EdgeRule("team", "MEMBER_OF", target="teams", on_missing="defer")]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
```

The plan from the commit before:

```
$ gse plan 68cd52a b266d81
Plan: 68cd52a -> b266d81
Phase 1 — create nodes:
  + (alice :Person) props: id, name, team
  + (analytics :Team) props: id, name
Phase 3 — create edges / set edge props:
  + (alice)-[MEMBER_OF]->(analytics)
New names:
  label Person: 1 node(s)
  label Team: 1 node(s)
  relationship type MEMBER_OF: 1 relationship(s)
  property id: 2 node(s)
  property name: 2 node(s)
  property team: 1 node(s)
Summary: 3 op(s), 0 pending, 6 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

![Two data files and the manifests on the left compile to two nodes and a relationship on the right](diagrams/files-to-graph.svg)

- `matches` takes every file under `people/`, and `identity` says that its key is in the field `id`.
- Each field of the file is a property of the node.
- The field `team` holds the key of a team, and the `EdgeRule` makes a relationship of it.
- `New names` lists what the graph did not have before. A misspelled label or field shows there.

`plan.json` holds the same plan, for `gse apply plan.json`, which refuses the file once somebody has edited it. The same two commits always give the same file.

A plan runs in any direction, so also back to an older commit: `gse plan b266d81 68cd52a` prints a plan that deletes both nodes. `gse load` alone asks for `--allow-rewind` there.

## 3. A reference to a record that comes later

The next commit adds bob, whose file says `team: mna`. No file has that key yet.

```
$ gse plan b266d81 39eaf21
Plan: b266d81 -> 39eaf21
Phase 1 — create nodes:
  + (bob :Person) props: id, name, team
Pending references (each waits for a record):
  ? (bob)-[MEMBER_OF]->(mna)  [no source has the key mna]
Summary: 1 op(s), 1 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

The rule for `team` says `on_missing="defer"`, so the relationship waits, and every plan lists it until the team is there. Without that argument the plan would hold an error. The next commit adds the team and leaves the file of bob alone:

```
$ gse plan 39eaf21 f10fdf1
Plan: 39eaf21 -> f10fdf1
Phase 1 — create nodes:
  + (mna :Team) props: id, name
Phase 3 — create edges / set edge props:
  + (bob)-[MEMBER_OF]->(mna)
Summary: 2 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

## 4. Another file name, and another key

B1 renames `people/bob.yaml` to `people/robert.yaml`. The key is a field of the file, so the node stays the same:

```
$ gse plan 257482a ea99c6d
Plan: 257482a -> ea99c6d
  (no state changes)
Summary: 0 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

B2 changes the `id` of alice to `alicia`, which makes another node:

```
$ gse plan ea99c6d cd39f69
Plan: ea99c6d -> cd39f69
Phase 1 — create nodes:
  + (alicia :Person) props: id, name, team
Phase 3 — create edges / set edge props:
  + (alicia)-[MEMBER_OF]->(analytics)
Phase 4 — delete edges:
  - (alice)-[MEMBER_OF]->(analytics)
Phase 5 — delete nodes:
  - (alice :Person)
Warnings:
  ! REIDENTIFICATION people/alice.yaml: The key was alice and is alicia: the node alice is deleted, and alicia is created
Summary: 4 op(s), 0 pending, 0 new name(s), 1 warning(s), 0 error(s)

wrote plan.json
```

The warning is there because anything that other programs added to the node `alice` goes with it.

## 5. A folder as one record

F1 adds a project, which has its data in two files:

```
$ git show d76ec17:projects/atlas/project.yaml
id: atlas
name: Atlas
starts: 2026-03-02
$ git show d76ec17:projects/atlas/budget.yaml
budget_eur: 120000
approved: 2026-02-10
$ git show d76ec17:manifests/projects.py
from graphstage import FieldIdentity, Folder, NodeManifest, Part


class Projects(NodeManifest):
    label = "Project"
    identity = FieldIdentity("id")
    layout = Folder("project.yaml", Part("budget.yaml", optional=True))
```

A folder with a `project.yaml` is a project, and the fields of its `budget.yaml` join it:

```
$ gse plan 1d7626b d76ec17
Plan: 1d7626b -> d76ec17
Phase 1 — create nodes:
  + (atlas :Project) props: approved, budget_eur, id, name, starts
New names:
  label Project: 1 node(s)
  property approved: 1 node(s)
  property budget_eur: 1 node(s)
  property starts: 1 node(s)
Summary: 1 op(s), 0 pending, 4 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

`2026-03-02` and `2026-02-10` stand without quotes, so `starts` and `approved` are dates in the database. In quotes they would be text.

## 6. Relationships with properties

F2 lists the members of the project, each with a role and a date:

```
$ git show 02fd1f5:projects/atlas/project.yaml
id: atlas
name: Atlas
starts: 2026-03-02
members:
  - person: bob
    role: lead
    since: 2026-03-02
  - person: carol
    role: engineer
    since: 2026-04-13
$ git show 02fd1f5:manifests/projects.py
from graphstage import EdgeRule, FieldIdentity, Folder, NodeManifest, Part


class Projects(NodeManifest):
    label = "Project"
    identity = FieldIdentity("id")
    layout = Folder("project.yaml", Part("budget.yaml", optional=True))
    edges = [
        EdgeRule(
            "members",
            "HAS_MEMBER",
            target="people",
            key_from="person",
            props_from=("role", "since"),
        ),
    ]
```

`key_from` names the field of an entry that holds the key of the person. `props_from` names the fields that become properties of the relationship:

```
$ gse plan d76ec17 02fd1f5
Plan: d76ec17 -> 02fd1f5
Phase 3 — create edges / set edge props:
  + (atlas)-[HAS_MEMBER]->(bob) props: role, since
  + (atlas)-[HAS_MEMBER]->(carol) props: role, since
New names:
  relationship type HAS_MEMBER: 2 relationship(s)
  relationship property role: 2 relationship(s)
  relationship property since: 2 relationship(s)
Summary: 2 op(s), 0 pending, 3 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

## 7. Records in the folder of another record

F3 adds two milestones in the folder of the project:

```
$ git show 8f80747:projects/atlas/milestones/beta.yaml
id: atlas-beta
name: Public beta
due: 2026-06-30
```

A record that lies in the folder of another one gets a relationship with it. As no rule names it, its type is `PARENT_OF`:

```
$ gse plan 02fd1f5 8f80747
Plan: 02fd1f5 -> 8f80747
Phase 1 — create nodes:
  + (atlas-beta :Milestone) props: due, id, name
  + (atlas-launch :Milestone) props: due, id, name
Phase 3 — create edges / set edge props:
  + (atlas)-[PARENT_OF]->(atlas-beta)
  + (atlas)-[PARENT_OF]->(atlas-launch)
New names:
  label Milestone: 2 node(s)
  relationship type PARENT_OF: 2 relationship(s)
  property due: 2 node(s)
Summary: 4 op(s), 0 pending, 3 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

F4 names it with a `ParentEdge` in the rules for milestones. No data file changes:

```
$ git show b6e04e2:manifests/milestones.py
from graphstage import FieldIdentity, NodeManifest, ParentEdge


class Milestones(NodeManifest):
    label = "Milestone"
    identity = FieldIdentity("id")
    parent_edges = [ParentEdge("HAS_MILESTONE", parent="projects", start="parent")]

    def matches(self, ctx):
        return "/milestones/" in ctx.path
$ gse plan 8f80747 b6e04e2
Plan: 8f80747 -> b6e04e2
Phase 3 — create edges / set edge props:
  + (atlas)-[HAS_MILESTONE]->(atlas-beta)
  + (atlas)-[HAS_MILESTONE]->(atlas-launch)
Phase 4 — delete edges:
  - (atlas)-[PARENT_OF]->(atlas-beta)
  - (atlas)-[PARENT_OF]->(atlas-launch)
New names:
  relationship type HAS_MILESTONE: 2 relationship(s)
Summary: 4 op(s), 0 pending, 1 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

`gse show <key> <from>..<to>` prints what changed in one record, with the file and the rule behind each change:

```
$ gse show atlas 8f80747..b6e04e2
atlas, 8f80747 -> b6e04e2
  path: projects/atlas
  changed: the rules
  relationships:
    - -[PARENT_OF]-> atlas-beta        from projects/atlas/milestones/beta.yaml, by GraphRules.nesting
    - -[PARENT_OF]-> atlas-launch      from projects/atlas/milestones/launch.yaml, by GraphRules.nesting
    + -[HAS_MILESTONE]-> atlas-beta    from projects/atlas/milestones/beta.yaml, by manifests/milestones.py: Milestones.parent_edges[0] (HAS_MILESTONE)
    + -[HAS_MILESTONE]-> atlas-launch  from projects/atlas/milestones/launch.yaml, by manifests/milestones.py: Milestones.parent_edges[0] (HAS_MILESTONE)
```

## 8. A moved folder, and a file that no rule takes

F6 moves the project to `projects/2026/atlas`, with its milestones. All keys are fields, so nothing changes in the graph:

```
$ gse plan a3827ae 92e03a2
Plan: a3827ae -> 92e03a2
  (no state changes)
Summary: 0 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)

wrote plan.json
```

F7 adds a second project and misspells the name of its file:

```
$ gse plan 92e03a2 f82fdbe
Plan: 92e03a2 -> f82fdbe
  (no state changes)
Warnings:
  ! UNCLAIMED_FILE projects/2026/borealis: projct.yaml is not loaded, because no manifest takes it (close to project.yaml, the marker of Projects)
Summary: 0 op(s), 0 pending, 0 new name(s), 1 warning(s), 0 error(s)

wrote plan.json
```

The file is not in the graph, and every plan says so until its name is corrected or `ignore_paths` in the rules covers it. `gse show <path>` gives the reason for one file or folder:

```
$ gse show projects/2026/borealis f82fdbe
error: projects/2026/borealis is not in the graph
  ! UNCLAIMED_FILE projects/2026/borealis: projct.yaml is not loaded, because no manifest takes it (close to project.yaml, the marker of Projects)
$ echo $?
2
```

## 9. A refused delete

The branch `e1-block` sets `on_delete = "block"` for teams, and its last commit deletes a team that alicia still refers to:

```
$ gse plan 3fe8208 67deb47
Plan: 3fe8208 -> 67deb47
Pending references (each waits for a record):
  ? (alicia)-[MEMBER_OF]->(analytics)  [no source has the key analytics]
Errors (plan is UNAPPLIABLE):
  x BLOCKED_DELETE people/alice.yaml: team: still refers to analytics. The node goes, because teams/analytics.yaml is no record any more, and its manifest says on_delete = "block" in the commit that the plan starts from. Change the reference in the same commit, or set on_delete = "cascade" in one that is loaded before it
Summary: 0 op(s), 1 pending, 0 new name(s), 0 warning(s), 1 error(s)

wrote plan.json
plan.json holds errors, so it cannot be applied; correct them, commit and plan again
$ echo $?
2
```

A plan with an error holds no changes and cannot be applied. On `main` the teams have `on_delete = "cascade"`, so E1 deletes the same team.

## 10. The database

`gse load` brings the database to a commit. When the database holds a graph from an earlier try, run `gse clear` first. An empty one gets the whole graph:

```
$ gse load f82fdbe
target: neo4j://neo4j:7687, the default database, user neo4j
Plan: ∅ -> f82fdbe
  nodes: 11 created, 0 changed, 0 deleted
  relationships: 10 created, 0 changed, 0 deleted
New names:
  label Employee: 1 node(s)
  label Milestone: 2 node(s)
  label Person: 7 node(s)
  label Project: 1 node(s)
  label Team: 1 node(s)
  relationship type BUDDY: 1 relationship(s)
  relationship type HAS_MEMBER: 2 relationship(s)
  relationship type HAS_MILESTONE: 2 relationship(s)
  relationship type MEMBER_OF: 2 relationship(s)
  relationship type MENTOR: 1 relationship(s)
  relationship type REVIEWED_BY: 1 relationship(s)
  relationship type SPONSORED_BY: 1 relationship(s)
  property agency: 2 node(s)
  property approved: 1 node(s)
  property buddy: 1 node(s)
  property budget_eur: 1 node(s)
  property due: 2 node(s)
  property employee_no: 1 node(s)
  property id: 11 node(s)
  property mentor: 1 node(s)
  property name: 11 node(s)
  property starts: 1 node(s)
  property team: 2 node(s)
  relationship property role: 2 relationship(s)
  relationship property share: 1 relationship(s)
  relationship property since: 2 relationship(s)
Warnings:
  ! UNCLAIMED_FILE projects/2026/borealis: projct.yaml is not loaded, because no manifest takes it (close to project.yaml, the marker of Projects)
Summary: 21 op(s), 0 pending, 26 new name(s), 1 warning(s), 0 error(s)
loaded: the graph is at f82fdbe
$ gse check
the graph equals f82fdbe: 11 node(s), 10 relationship(s)
```

Dates can be compared in Cypher. In the Neo4j browser at http://localhost:7474, this returns Bob Okafor with the role lead:

```cypher
MATCH (:Project {name: "Atlas"})-[member:HAS_MEMBER]->(person:Person)
WHERE member.since < date("2026-04-01")
RETURN person.name, member.role
```

Other programs can add nodes and relationships of their own around those of graphstage. A change to a node of graphstage is drift. This does both:

```cypher
MATCH (atlas:Project {name: "Atlas"})
CREATE (:Note {text: "Ask about the budget"})-[:ABOUT]->(atlas)
SET atlas.name = "Atlas 2"
```

`gse check` reports the drift and leaves the note out:

```
$ gse check
the graph differs from f82fdbe in 1 place(s):
  (atlas) name: "Atlas 2" in the database, "Atlas" in the commit
`gse plan --from-graph f82fdbe` and `gse apply plan.json` bring the graph back to f82fdbe
$ echo $?
1
```

A plan from the graph puts the name back:

```
$ gse plan --from-graph f82fdbe
Plan: the graph as read -> f82fdbe
Phase 2 — set props / flip labels:
  ~ (atlas) set: name
Warnings:
  ! UNCLAIMED_FILE projects/2026/borealis: projct.yaml is not loaded, because no manifest takes it (close to project.yaml, the marker of Projects)
Summary: 1 op(s), 0 pending, 0 new name(s), 1 warning(s), 0 error(s)

wrote plan.json
$ gse apply plan.json
target: neo4j://neo4j:7687, the default database, user neo4j
applied: the graph is at f82fdbe
```

The next load starts from the commit that the database is at. It deletes what its plan removes without asking, so run `gse plan f82fdbe e93aab4` first to see what goes:

```
$ gse load e93aab4
target: neo4j://neo4j:7687, the default database, user neo4j
Plan: f82fdbe -> e93aab4
  nodes: 1 created, 2 changed, 0 deleted
  relationships: 0 created, 0 changed, 0 deleted
New names:
  label Contractor: 2 node(s)
Summary: 3 op(s), 0 pending, 1 new name(s), 0 warning(s), 0 error(s)
loaded: the graph is at e93aab4
```

`gse show <key>` prints what became of one record, with the place that each property comes from:

```
$ gse show atlas e93aab4
projects/2026/atlas
  key: atlas
  labels: Project
  manifests: projects.Projects
  files: budget.yaml, project.yaml
  properties:
    id = "atlas"           from project.yaml: id
    name = "Atlas"         from project.yaml: name
    starts = 2026-03-02    from project.yaml: starts
    budget_eur = 120000    from budget.yaml: budget_eur
    approved = 2026-02-10  from budget.yaml: approved
  relationships:
    -[HAS_MEMBER]-> bob  (role = "lead", since = 2026-03-02)
    -[HAS_MEMBER]-> carol  (role = "engineer", since = 2026-04-13)
    -[HAS_MILESTONE]-> atlas-beta
    -[HAS_MILESTONE]-> atlas-launch
    -[REVIEWED_BY]-> heidi
    -[SPONSORED_BY]-> mna  (share = 0.5)
```

The last commit takes the name of a milestone as its key in place of the `id`. New keys for all milestones would mean new nodes, so the load is refused:

```
$ gse load
target: neo4j://neo4j:7687, the default database, user neo4j
error: HEAD cannot be loaded; correct these errors and commit:
  x REIDENTIFICATION_UNSUPPORTED projects/2026/atlas/milestones/beta.yaml: the manifests give this record the key Public beta in place of atlas-beta, and its files did not change. A new key makes a new node, and whatever other programs added to the old one would be lost. Keep the key, or clear the graph with `gse clear` and load it again
      rule: milestones.Milestones
      2 places: projects/2026/atlas/milestones/beta.yaml, projects/2026/atlas/milestones/launch.yaml
$ echo $?
2
```

`gse clear` removes the graph, and the next `gse load` writes that commit from nothing.

## 11. The other commits

| Commit | Shows |
|---|---|
| A4 | A changed name sets one property |
| C1 | `mentor: people/alice.yaml` is the path of a record, which gives a `MENTOR` relationship without a rule |
| C2, C3 | A path without a file is plain text. The relationship comes with the file |
| C4 | Another mentor: one relationship is created and one deleted |
| D1 | Two manifests take the file of frank, so its node has the labels `Person` and `Employee` |
| D2 | Without the field `employee_no` the label `Employee` goes |
| E2 | alicia joins another team |
| F5 | `links` names the type of each relationship in its entries, with `type_from` |
| F8 | The corrected file name brings the second project |
| G1 | A new manifest gives two people the label `Contractor` |
| `b3-conflict` | Two manifests that give one file different keys: `IDENTITY_CONFLICT` |
| `b3-agree` | Two manifests that agree on the key: one node with both labels, and a `SEVERAL_KINDS` warning |
| `b4-duplicate-key` | Two files with one key: `DUPLICATE_KEY` |

## Next

| For | Read |
|---|---|
| A graph of your own | [AGENTS.md](../AGENTS.md) |
| Every rule, command and error | [SPEC.md](../SPEC.md) |
| The terms | [Glossary](glossary.md) |
