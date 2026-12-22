# tests

The test suite, the demo repository most of it runs on, and the golden plan files.

![fixture_repo.py builds the demo repository, which the three groups of tests run on](../docs/diagrams/tests.svg)

## Run

| Command | Runs |
|---|---|
| `just test` | Every test |
| `just test-diff` | `pytest -m diff` |
| `just test-compiler` | `pytest -m compiler`, which includes most of the database tests |
| `just test-neo4j` | `pytest -m neo4j` |
| `just test -m "not neo4j"` | Every test that needs no database |

Arguments after the recipe name go to pytest, as in `just test -k rekey -x`.

The database tests run `MATCH (n) DETACH DELETE n` before and after each test, on the database that `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD` name in the environment or in the repository's `.env`. They are skipped when `LOCAL_NEO4J_URI` is not set, and when that database does not answer or refuses the password.

`just neo4j` takes a Neo4j release as its argument and serves it at the same address with the same password, so `.env` stays as it is:

| Commands | Server |
|---|---|
| `just neo4j` | The image `neo4j:5`, which is the 5.26 line |
| `just neo4j-down`, then `just neo4j 5.1.0` | The oldest Neo4j 5 image, with an empty database |
| `just neo4j-down`, then `just neo4j` | `neo4j:5` again, with an empty database |

`just neo4j-down` comes first because an older release cannot open the data of a newer one. The releases differ in what they do to an apply whose connection they close before its commit, and `test_apply_neo4j.py` holds each of them to the same result.

Two tests of `test_compiler_contract.py` are strict expected failures. They describe the graph after commit F2, a change of identity rule that the compiler refuses to plan.

On a release after Neo4j 5, such as 2026.11, both cases of `test_a_change_of_sign_on_a_zero_reaches_the_database` are expected failures, because the server keeps the sign of a stored zero (SPEC §6).

## How results are checked

Most tests write down no expected graph. They build one commit's graph twice and compare:

```python
apply_changeset(state_before, compile_delta(...)) == materialize(repo, commit)
```

The left side folds the compiled changesets from the first commit on, and the right side builds the commit from nothing. Expected values written by hand cover what the comparison cannot: the wording of errors and warnings, the Cypher text, and the ops of the demo commits.

## Test modules

| Module | Marker | Covers |
|---|---|---|
| `test_diff_layer.py` | `diff` | What pygit2 reports for each demo commit, with and without rename detection, and the pinned commit ids. It calls no graphstage code |
| `test_compiler_contract.py` | `compiler` | The comparison above at every commit of the demo history, and the expected ops of each demo commit |
| `test_derived_views.py` | `compiler` | Edges of files outside the diff: targets that arrive, leave, are re-keyed or lose a label |
| `test_delete_policy.py` | `compiler` | `on_delete="block"`: which deletes and re-keys are refused, in both modes |
| `test_full_refresh.py` | `compiler` | Commits that change `manifests/`, and the refusal to re-key through a rules change |
| `test_tree_queries.py` | `compiler` | Predicates that call `ctx.exists()` or `ctx.children()` |
| `test_rekey_warnings.py` | `compiler` | The `REIDENTIFICATION` warning against the plan's ops |
| `test_error_sets.py` | `compiler` | `compile_delta` and `materialize` report the same errors for a broken commit, apart from those that depend on the graph before it |
| `test_state_mismatch.py` | `compiler` | What `compile_delta` raises for a previous state or a delta of another commit |
| `test_input_discipline.py` | `compiler` | Which files are candidates, what a data file may hold, identity values, path references, duplicate keys |
| `test_scalar_types.py` | `compiler` | Property values compared with their types, lists included |
| `test_manifest_loading.py` | `compiler` | What the loader accepts as a manifest module, what a manifest may import, and the code that manifest modules share within one compile |
| `test_tree_entries.py` | `compiler` | Symbolic links, submodules, objects missing from the repository |
| `test_ir_and_ordering.py` | `compiler` | The five phases, one node op per key, determinism of the order |
| `test_emit.py` | `compiler` | The Cypher text and parameters of every op |
| `test_op_rules.py` | `compiler` | What an op may hold, refused alike by the plan writer, the plan reader and `emit_op` |
| `test_changeset_rules.py` | `compiler` | Which ops a changeset may hold for one key or one edge, refused alike by the plan writer, the plan reader and the apply, and passed by every range of the demo repository |
| `test_rendering.py` | `compiler` | What `gse plan` prints, with control characters escaped |
| `test_plan_cli.py` | `compiler` | The golden plans, the plan file format, byte-identical plans, squash equals fold, and the `gse` command's exit statuses and messages |
| `test_apply_neo4j.py` | `compiler`, `neo4j` | Cold start and its constraints, apply, the ledger, rollback, refusals by the database, commits that the server did not confirm, other data in the database, Ctrl-C |
| `test_neo4j_connectivity.py` | `neo4j` for the round trip | One round trip to the database, and the skip when `LOCAL_NEO4J_URI` is not set |
| `test_layout_tool.py` | none | `tools/check_layout.py`, and that the repository follows its layout rules |
| `test_diagrams.py` | none | Each committed diagram equals what `tools/make_diagrams.py` draws |
| `test_compose_file.py` | none | Every port `docker-compose.yml` publishes is bound to `127.0.0.1`, and the `neo4j` recipe names the release of the bundled Neo4j through the variable that the file reads |
| `test_package.py` | none | The version in the install lines and the release notes, the exported names, and the patterns of `manifest.py` |
| `test_quoted_output.py` | `compiler`, `neo4j` for the applies | The output quoted in the tutorial and the README, against what the commands print |
| `test_docs_site.py` | none | Every markdown file that a page of the docs site links to is a page of it |
| `test_agents_guide.py` | `compiler`, `neo4j` for the database part | `AGENTS.md`: its example compiles to the plan it quotes, its commands parse, and its check script runs against a database |

## The demo repository

`support/fixture_repo.py` declares 21 commits, each as a complete file tree, and writes them with a fixed author and fixed times. Every build gives the same commit ids, so documents can quote real output. `just fixture` writes the repository to `fixtures/` for browsing; the tests build their own copy in a temporary folder.

![The main line of the demo repository from A0 to F2, with four side branches](../docs/diagrams/fixture-history.svg)

The repository holds people and teams, with manifests `people.py`, `teams.py` and `employees.py`.

| Commit | Change | Plan |
|---|---|---|
| A0 | Manifests only | An empty graph |
| A1 | Add alice and the analytics team | Two nodes and a `MEMBER_OF` edge from a declared rule |
| A2 | Add bob, whose team `mna` has no file | One node and a pending edge |
| A3 | Add `teams/mna.yaml` | The team and bob's edge, though bob's file is outside the diff |
| A4 | Change alice's name | One `SetProps` |
| B1 | Rename `bob.yaml` to `robert.yaml` | Nothing |
| B2 | Change alice's `id` to `alicia` | The node `alice` is deleted and `alicia` created, with a `REIDENTIFICATION` warning |
| C1 | Add carol, whose `mentor` is `people/alice.yaml` | A node and a `MENTOR` edge from a path reference |
| C2 | Add dave, whose `buddy` is a path with no file | A node and no edge |
| C3 | Add erin at that path | erin and dave's `BUDDY` edge, though dave's file is outside the diff |
| C4 | Point carol's `mentor` at `people/robert.yaml` | One edge deleted and one created |
| D1 | Add frank, who has `email` and `employee_no` | One node with the labels `Person` and `Employee` |
| D2 | Remove frank's `employee_no` | `RemoveLabel` and a property unset |
| E1 | Delete `teams/analytics.yaml`, under `on_delete="cascade"` | The team and the edge into it are deleted, and the reference becomes a pending edge |
| F1 | Add `manifests/contractors.py` | Two `AddLabel` ops, with no data file changed |
| F2 | Change the identity field of `people.py` to `email` | Refused: `REIDENTIFICATION_UNSUPPORTED` |

| Branch | Change | Plan |
|---|---|---|
| `b3-conflict` | A file matches two manifests that give different keys | Refused: `IDENTITY_CONFLICT` |
| `b3-agree` | The same file with manifests that agree | One node with both labels |
| `b4-duplicate-key` | ivan's file takes the id `bob` | Refused: `DUPLICATE_KEY` |
| `e2-block` | Teams change to `on_delete="block"`, then analytics is deleted | Refused: `BLOCKED_DELETE` |

A second variant, `people-and-teams-path-identity`, differs in one file: `manifests/people.py` declares no identity, so people are keyed by path. There B1 is a delete and a create, B2 is one `SetProps`, D2 re-keys frank's node to the path of the file, and `b3-conflict` and `b4-duplicate-key` compile.

## Support modules

| Module | Provides |
|---|---|
| `conftest.py` | The session fixtures `fixture_repo`, `path_identity_repo` and `neo4j_driver` |
| `support/fixture_repo.py` | The demo repository: `build_fixture_repo`, `MAIN_LABELS`, and `FixtureRepo` with `commit`, `diff_for`, `file_at` |
| `support/compiler_harness.py` | `state_at` and `oracle_at` for the two sides of the comparison, `changeset_at`, `as_bag` to compare ops in any order, and `mini_repo` to build a one- or two-commit repository from dicts of files |
| `support/graph_snapshot.py` | `snapshot(driver)`: a whole Neo4j graph as one comparable value |
| `support/neo4j_env.py` | The database settings, read from the repository's `.env` |

## Golden files

`golden/plan-*.json` are complete plan files for seven demo commits and one cold start: ops in order, annotations and Cypher. `tools/regen_goldens.py` rewrites them, and an unchanged compiler rewrites them to the same bytes.

## Adding a test

- Compare with `materialize` through `compile_and_check`, or `state_at` and `oracle_at`, before writing an expected graph by hand.
- Build a small repository with `mini_repo` for a case the demo history lacks.
- Compare changesets with `as_bag`, unless the test is about order.
- Add a demo commit at the end of the plan in `fixture_repo.py`, so the existing commit ids stay.
