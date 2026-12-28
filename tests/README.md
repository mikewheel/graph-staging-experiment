# tests

The test suite, the demo repository, and the golden plan files.

![fixture_repo.py builds the demo repository, which the tests and the documents use](../docs/diagrams/tests.svg)

## Run

| Command | Runs |
|---|---|
| `just test` | Every test |
| `just test -m "not neo4j"` | Every test that needs no database |
| `just test-compiler` | The tests of graphstage itself, `pytest -m compiler`, which includes most of the database tests |
| `just test-neo4j` | The tests that need a database, `pytest -m neo4j` |

Arguments after the recipe name go to pytest, as in `just test -k nesting -x`. Outside the dev container, `pip install -e ".[apply,test]"` and `pytest` do the same.

### The database

The database tests delete everything in the database that they reach, before and after each test. `NEO4J_URI`, `NEO4J_USERNAME` and `NEO4J_PASSWORD` name it, in the environment or in the repository's `.env`. `cypher-shell` reads the same names, so look at what your shell sets before you run `pytest` outside the container.

| Setting | Effect |
|---|---|
| `NEO4J_URI` is not set, or nothing answers there | The database tests are skipped |
| `NEO4J_DATABASE` is set | They are skipped, because they use the default database of the server |
| `GRAPHSTAGE_NEEDS_NEO4J=1` | They fail instead. The workflow sets it to notice a database that did not start |

`just neo4j` starts an empty Neo4j that the dev container reaches at `neo4j://neo4j:7687`. It takes a release as its argument. Run `just neo4j-down` before a change of release, because an older one cannot open the data of a newer one:

| Commands | Server |
|---|---|
| `just neo4j` | The image `neo4j:5`, which is the 5.26 line |
| `just neo4j-down`, then `just neo4j 5.1.0` | The oldest Neo4j 5 image |

### More random histories

Two tests make random histories of a small repository. A seed gives the same history on every run.

| Variables | Test | Default |
|---|---|---|
| `GRAPHSTAGE_INVARIANT_ROUNDS`, `GRAPHSTAGE_INVARIANT_SEED` | `test_invariant.py`, without a database | 30 histories from seed 1 |
| `GRAPHSTAGE_LOAD_ROUNDS`, `GRAPHSTAGE_LOAD_SEED` | `test_load_neo4j.py`, with a database | 12 histories from seed 1 |

A failure names its seed. `GRAPHSTAGE_INVARIANT_ROUNDS=1 GRAPHSTAGE_INVARIANT_SEED=17 pytest tests/test_invariant.py` runs that history alone.

### In a pull request

`.github/workflows/tests.yml` runs on each pull request and on each push to `main`.

| Job | Runs |
|---|---|
| `python` | Every test on each supported release of Python, without a database |
| `database` | The database tests against a Neo4j 5 container, with `GRAPHSTAGE_NEEDS_NEO4J` |
| `upgrade` | [`tools/check_upgrade.py`](../tools/README.md#check_upgradepy--go-on-from-an-earlier-release), in which this code goes on with the repositories and the graphs of the last release |
| `docs` | The build of the docs site with warnings as errors, and the layout check |

## How results are checked

A plan is right when it turns the graph of one commit into the graph of the other, as each commit gives it from nothing:

```python
old, new = compiler.compile(a), compiler.compile(b)
assert apply_ops(old.graph, compiler.plan(a, b).ops) == new.graph
```

| Where | What is compared |
|---|---|
| `test_invariant.py` | Every pair of commits of random histories, in both directions. A share of the plans is made again through a cache, and has the same text. The graph of each commit is also compared with the one that `support/commits.py` works out without graphstage |
| `test_demo_repository.py` | The demo history from its first commit to its last |
| `test_load_neo4j.py` | The database after each load of a random history, with the graph of the commit |

This equation holds for a graph that is wrong in the same way on both sides. The random histories therefore state the graph of each commit too, and the other tests write a small commit down and state the nodes, relationships and messages that it has to give.

## Test modules

The database tests are the modules whose name ends in `_neo4j`, and parts of `test_commands.py`, `test_agents_guide.py`, `test_quoted_output.py` and `test_neo4j_connectivity.py`.

### A commit and its graph

| Module | Covers |
|---|---|
| `test_reader.py` | Reading a data file: the values that a YAML or a JSON text gives, and what is refused with which message |
| `test_values.py` | Property values: what the graph can hold, what counts as the same value, and the forms of a value in a plan file and in the driver |
| `test_document.py` | The document that `ctx.data()` returns |
| `test_rules.py` | What a manifest may declare, and what the loader says about the rest |
| `test_manifest_loading.py` | How the loader finds and runs the modules under `manifests/` |
| `test_sources.py` | Which files and folders are records, what lies around each, and data files that no manifest takes |
| `test_facts.py` | One record: the manifests that take it, its key, its relationships and its problems |
| `test_projection.py` | From the fields of a record to properties and labels: the default, `ignore_fields`, `project`, and what each advises for a value that nothing takes |
| `test_declarations.py` | `flatten` at any depth, the field of a rule inside a mapping, `position_as`, and keys within that of the parent |
| `test_compiler.py` | A commit as a whole: keys and relationships between records, and what a compiler keeps between two compiles |
| `test_references.py` | References by key and by path, in one commit and when the other record moves, gets another key or goes |
| `test_cache.py` | What a compiler finds that another one has left, and what becomes of a damaged, locked or full file |
| `test_twice.py` | Rules that give two answers, within one compile and in a new process |
| `test_git_objects.py` | What a repository can hold beside plain files: links, submodules, names that are not UTF-8, missing objects, and refs that lead to no commit |
| `test_text.py` | How a message quotes a value |

### Plans

| Module | Covers |
|---|---|
| `test_ops.py` | What an op may hold, which ops go together, their order, and what they do to a graph |
| `test_pairs.py` | Which record of one commit is which of another, when it moved, has another key or was edited |
| `test_step.py` | The plan between two commits, and the checks when a node goes, gets another key or gets another parent |
| `test_invariant.py` | The equation above on random histories, and the graph of each of their commits |
| `test_demo_repository.py` | The plan of each commit of the demo repository, its commit ids, and the golden files |
| `test_plan.py` | What a plan says about a change, its file and its printed form |

### Commands and the database

| Module | Covers |
|---|---|
| `test_commands.py` | The `gse` command: what each subcommand prints, and its exit status |
| `test_db_settings.py` | Which database graphstage writes to, and the addresses that are refused |
| `test_statements.py` | The Cypher statement of each kind of op, and how ops are put into batches |
| `test_apply_neo4j.py` | Applying a plan: the graph and the ledger that it leaves, the plans that it refuses, and what other programs added |
| `test_apply_refusals.py` | What an apply makes of an error at each of its statements, with a stand-in for the server |
| `test_apply_failures_neo4j.py` | An apply that a real server refuses, or that loses its connection |
| `test_apply_in_parts_neo4j.py` | A load in several transactions, and what other loads do while it is under way |
| `test_constraints_neo4j.py` | The constraints that a first load creates, and what stands under one of their names already |
| `test_foreign_neo4j.py` | Relationships of other programs on staged nodes |
| `test_load_neo4j.py` | `load`, `check_graph` and `plan_from_graph`, also on random histories |
| `test_staged_graph_neo4j.py` | Reading the graph that graphstage wrote, and removing it |
| `test_neo4j_connectivity.py` | One round trip, and the rule on which database the tests may wipe |

### The repository itself

| Module | Covers |
|---|---|
| `test_agents_guide.py` | `AGENTS.md`: its examples give the graphs that it shows, and its procedure leads to a loaded and checked graph |
| `test_ci_guide.py` | `docs/ci.md`: when the workflows run, which of their jobs hold the password, and what the scripts of the jobs without a database do |
| `test_quoted_output.py` | The output that the tutorial, the README and `SPEC.md` quote is what the commands print, and every command that a guide names exists |
| `test_docs_site.py` | The docs site holds every markdown file that its pages link to |
| `test_diagrams.py` | The committed diagrams are the ones that `tools/make_diagrams.py` draws |
| `test_layout_tool.py` | `tools/check_layout.py`, and that the repository follows its rules |
| `test_upgrade_tool.py` | `tools/check_upgrade.py`: when it writes to a database, and that `every_declaration/`, the data repository that it loads, holds each declaration and option |
| `test_package.py` | The version, and the names that a dependent project imports |
| `test_scripts.py` | `scripts/driver_loop.py` ends, and says whether the installed driver loops |
| `test_compose_file.py` | The ports of `docker-compose.yml`, and the release and the variables of its Neo4j |

## The demo repository

`support/fixture_repo.py` declares a history of people, teams and projects. Each commit shows one behaviour and is written as its change to the commit before it. The author and the times are fixed, so every build gives the same commit ids, and documents can quote real output.

`just fixture` builds it at `fixtures/people-and-teams`. The tests build a copy in a temporary folder. The last column of each table is the plan from the commit before.

![The history of the demo repository: main in seven groups of commits, and the side branches](../docs/diagrams/fixture-history.svg)

| Commit | Change | Plan |
|---|---|---|
| A0 | The rules for people and teams | Nothing, since there is no data yet |
| A1 | Add alice and the analytics team | Two nodes, and `MEMBER_OF` from the field `team` |
| A2 | Add bob, whose team `mna` has no file | One node. `MEMBER_OF` is pending under `on_missing="defer"` |
| A3 | Add `teams/mna.yaml` | The team, and the relationship from bob |
| A4 | Change alice's name | One changed property |
| B1 | Rename `bob.yaml` to `robert.yaml` | Nothing, since the key is the field `id` |
| B2 | Change alice's `id` to `alicia` | The node `alice` is deleted and `alicia` is created, with the warning `REIDENTIFICATION` |
| C1 | Add carol, with `mentor: people/alice.yaml` | A node, and `MENTOR` from the path of a record, without a rule |
| C2 | Add dave, whose `buddy` is a path without a file | One node. The path is plain text |
| C3 | Add erin at that path | A node, and `BUDDY` from dave |
| C4 | Point carol's `mentor` at `people/robert.yaml` | One relationship is deleted and one created |
| D1 | Add `employees.py`, and frank and heidi with an `employee_no` | Two nodes with the labels `Person` and `Employee` |
| D2 | Remove frank's `employee_no` | The property and the label `Employee` go |
| E1 | Delete `teams/analytics.yaml`, which alicia still names | The team and the relationship from alicia are deleted, and the reference is pending under `on_missing="defer"` |
| E2 | Change alice's `team` to `mna` | One changed property and one new relationship |
| F1 | Add `projects.py` and the folder `projects/atlas` | One node with the fields of `project.yaml` and `budget.yaml`. Dates without quotes are dates |
| F2 | List the members of atlas, with a role and a start date | Two `HAS_MEMBER` with properties |
| F3 | Add two milestones in the folder of atlas | Two nodes, and `(atlas)-[PARENT_OF]->(milestone)` without a rule |
| F4 | Add a `ParentEdge` to `milestones.py` | `HAS_MILESTONE` replaces `PARENT_OF` |
| F5 | Add a list of links that name their own type | `SPONSORED_BY` and `REVIEWED_BY` |
| F6 | Move `projects/atlas` to `projects/2026/atlas` | Nothing |
| F7 | Add borealis in `projct.yaml`, a slip for `project.yaml` | Nothing, with the warning `UNCLAIMED_FILE` |
| F8 | Correct the name of the file | One node |
| G1 | Add `contractors.py`, for people with an `agency` | The label `Contractor` on two nodes. No data file changes |
| G2 | Take the field `name` of a milestone as its key | Refused with `REIDENTIFICATION_UNSUPPORTED`. The commit can be loaded into an empty database |

| Branch | From | Change | Plan |
|---|---|---|---|
| `b3-conflict` | B2 | Two manifests take grace and give different keys | Refused with `IDENTITY_CONFLICT` |
| `b3-agree` | B2 | The two manifests give one key | One node with both labels, and a `SEVERAL_KINDS` warning |
| `b4-duplicate-key` | B2 | Add ivan with the id of bob | Refused with `DUPLICATE_KEY` |
| `e1-fail` | D2 | Take `on_missing="defer"` out of the rule for the team of a person, then delete the analytics team | Nothing, then refused with `DANGLING_REF` |

The tests name a commit by its label: `fixture_repo.commits["F3"]`. On the branches the labels are `B3-CONFLICT`, `B3-AGREE`, `B4-DUP`, `E1-FAIL-1` and `E1-FAIL-2`.

## Support modules

| Module | Provides |
|---|---|
| `conftest.py` | The fixtures `fixture_repo`, the demo repository, `evaluated`, the records that a compiler evaluates, and `db`, a driver for an empty database |
| `support/fixture_repo.py` | The demo repository: `COMMITS`, `build_fixture_repo`, `MAIN_LABELS`, and `PARENT`, the commit before each one |
| `support/repos.py` | Small repositories for one test: `mini_repo` from texts, `graph_repo` with the `GraphRules` class added, `raw_repo` for what git can hold and a dict of texts cannot say |
| `support/commits.py` | `compiled` and `planned` for commits that a test writes down, and the random histories with the graph that each commit has to give |
| `support/sources.py` | `committed`, for one record evaluated by itself |
| `support/guides.py` | The code blocks of a markdown page, the files in them, and the graph of a commit as the guides write it |
| `support/database.py` | Which database the tests may wipe, what it holds, and `ScriptedServer`, a stand-in that gives chosen answers |

## Golden files

`golden/` holds the plan files of six demo commits, B2, D2, E1, F2, F4 and G2, and of a first load at F7. A test compares them with what the compiler writes, byte by byte. The id of the rules covers the versions of Python and PyYAML, so the files have a fixed text in its place.

After a deliberate change of a plan or of the plan format, `just goldens` writes them again, and their diff shows the change.

## Adding a test

- Write the data and the rules of the case down as a small repository: `planned(tmp_path, before, after)` gives the plan between two commits, and `compiled(tmp_path, files)` the graph of one.
- State what a user sees: the ops, the graph, or the message.
- Give the test a name that says what holds.
- Add a commit to the demo repository when a behaviour belongs in the tutorial. At the end of `COMMITS` it leaves the ids of the others.
- Add a new declaration to the random histories in `support/commits.py`: to the manifests and `SWITCHES`, to the edits when it reads something new in the data, and to `World.expected`, which says what it gives. A demand in `test_invariant.py` says that it has to turn up.
