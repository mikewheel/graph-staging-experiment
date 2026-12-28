# TODO

Pending work on graphstage, highest priority first. An item marked "decide" waits for a choice of the owner. The pages under [plans/](plans/README.md) have the options and the steps of the larger features.

## Release 0.4.0

1. **The tag `v0.4.0`** (Claude, once the owner agrees). The code, the guides and the version are on `main`, and the install lines name a tag that does not exist yet. Then the three `LOCAL_NEO4J_*` lines in `.github/workflows/tests.yml` go, which 0.3.0 reads. Finished when the tag is on the merge commit, an installation from it in an empty environment prints `0.4.0` for `gse --version`, and the job `upgrade` starts from it.

## Release 1.0.0

From 1.0.0 on, a repository that works with one release works with each later 1.x. Releases 0.3.0 and 0.4.0 both changed what a manifest says, so use has to show first that the interface holds. The work under the other headings can come in a 1.x, and so can each feature in [plans/](plans/README.md), because it adds something and changes nothing that exists.

1. **A long run on a private repository** (the owner). Agents write and correct records in a repository of about 31,000, and graphstage loads each change. So far it has compiled and loaded this repository in trials alone. Finished when a run has ended with a graph that equals its commit, and each case that it reports is fixed or an item here.
2. **Two graphs in other fields** (the owner picks them, then Claude). An agent builds each one from `AGENTS.md` alone, with some thousand records. The first takes the files of another program, whose shape is given, with paths as keys and references. The second is written from documents, so that the agent chooses the kinds, the keys and the relationships. References by path, keys within a parent and places in a list are new in 0.4.0, and only tests and two small trials have used them. Finished when both graphs are loaded, and neither needs a change that breaks an existing repository.
3. **What a 1.x keeps** (decide). How much of graphstage stays the same from 1.0.0 until a 2.0.0? Finished when `graphstage/README.md` says it under "Releases".

   Background:
   - **What a repository writes down** is its manifests, with the names that they import, such as `EdgeRule`, and the `gse` commands of its workflows, with their options and exit statuses.
   - **What a program uses** is the codes, such as `DANGLING_REF`, and the functions under [The Python interface](SPEC.md#10-the-python-interface), such as `load`.
   - **The plan file** holds the changes between two commits. It carries a number for its form, and `gse apply` refuses a file with another number, so one release cannot apply the plan of another.
   - **The ledger** is a node in the database that says which commit the graph is at, and which compiler gave it. After an upgrade that changes the compiler, `gse load` plans from the graph by itself.

   Options:
   1. **What a repository writes down, the graph that it gives, and its database.**
      - Pros: no data repository has to change for an upgrade, and the Python code stays free to change.
      - Cons: a program that calls `load` or reads the codes has to read the release notes before each upgrade.
   2. **The same, with the codes and the Python interface.**
      - Pros: such a program upgrades without a look at the notes as well.
      - Cons: fifty more names and thirty codes to keep, and those with the word *source* have to change before 1.0.0.
   3. **The same, with the form of the plan file.**
      - Pros: a plan that one release wrote can be applied by the next.
      - Cons: [two relationships of one type](plans/data-model.md#several-relationships-of-one-type) between two nodes need another form, and would wait for 2.0.0.

   Recommended: option 2, because the reference lists these names already, and a plan file is made again in seconds.
4. **The names** (Claude). A name cannot change after 1.0.0, and two say something else than the guides. The guides say *record*, where the class `Source`, `Compiled.sources`, the reason `no_source` in a plan file and messages such as `Agencies takes no source` say *source*. `key_from` names a field that can hold a path as well as a key. Finished when the code, the messages and the plan file say *record*, `key_from` is renamed or kept on purpose, and `SPEC.md` has one word for each thing.

## Speed on large graphs

With 30,050 records in 60,000 files, `gse plan` takes 3.0 s for one changed record when an earlier command has filled the cache: a new process reads what every record gave, and each of the two commits is listed and resolved whole. The table in [Scale](plans/scale.md#what-the-move-gives) says what the first item gives.

1. **The move** (Claude). A process that holds the graph of one commit reaches the next one through the files that changed, in `graphstage/compiler.py`, `sources.py` and `step.py`. It takes a week or more, and serves a service that keeps running first: 0.003 s in place of 1.4 s. The steps are in [The move](plans/scale.md#the-move). Finished when every step of the random histories in `tests/test_invariant.py` gives the same graph, errors and warnings as a compile from nothing.

## Manifest modules that share code

1. **The two choices for shared code** (the owner). A manifest module can register itself under a second name, and the modules after it import from it: `from refuge_rules import folder`, where `folder` builds a manifest class. The loader follows two choices. `docs/shared-manifest-code.md` has the other designs. Finished when the owner keeps both, or picks another design, which then becomes an item here.
   - The second name lasts until the manifests of the commit have loaded.
   - `class Refuges(folder("Refuge", "refuges/")): pass` declares a manifest. `Refuges = folder("Refuge", "refuges/")` is an error that says to write the first form.

## Loading into Neo4j

1. **The driver release that fixes issue 1388** (Claude). Releases 6.4.0, 6.4.1 and 5.28.8 of the neo4j driver, and the withdrawn 5.28.7, can leave a thread waiting for good after a statement that the database refused, when threads share a driver ([issue 1388 of neo4j/neo4j-python-driver](https://github.com/neo4j/neo4j-python-driver/issues/1388)). The issue is open and no release fixes it. Finished when a release closes it, `just driver-wait` passes with it in each `--form`, and these name that release: `graphstage/transactions.py`, `graphstage/constraints.py`, `tests/test_constraints_neo4j.py`, `scripts/driver_wait.py` and `scripts/README.md`.
2. **Report the driver's endless loop** (the owner). A Neo4j that closes a connection just before it handles a `PULL` can answer that message with `IGNORED`, and releases 5.21.0 to 6.4.1 of the neo4j driver then loop without end in `Result.__iter__`. A user of graphstage sees a `gse` command that keeps a processor busy and prints nothing more. Ctrl-C ends it, and the command can be run again. `just driver-loop` shows the fault every time, and [scripts/README.md](scripts/README.md#driver_looppy) has the steps and how often it happens. The report is written, in `neo4j-driver-loop-report-draft.md`, which git ignores. In issue 1388 the driver's maintainer asks for short reports, and for no pull request that is mostly the work of an AI. Finished when the report is filed, a release passes `just driver-loop`, and `SPEC.md` and `scripts/` name that release.

## Amazon Neptune

1. **A probe on a cluster** (the owner, then Claude). graphstage is to run on Neptune, the graph database of AWS, and nothing has run there. By its documentation it has no uniqueness constraint, stores no lists, does not confirm a stored commit in the way that graphstage checks, and speaks an older protocol than the current driver. A script sends each statement of graphstage to a cluster and reports what is accepted. The owner starts a cluster, or allows Claude to start one, after Claude has named the AWS account, the size of the cluster, its price for an hour and how long it is needed. Claude deletes what it created as soon as the probe has run, and shows that nothing is left. Finished when the table in [Amazon Neptune](plans/operations.md#amazon-neptune) says what a run showed in place of what the documentation says.
2. **Support for Neptune** (Claude). Needs the probe. A second set of statements, with lists stored as text, which a query cannot search with `IN`. graphstage reads back whether a commit was stored. Requests are signed with AWS credentials in place of a password. A week or more, and two databases to test from then on. Finished when the load tests pass against both servers.

## Done recently

- 2026-12-28: Each pull request tests an upgrade. The last release loads every commit of its demo repository, `gse check` of the branch finds each graph equal, and `gse load` of the branch goes on from one of them. From 0.3.0 to 0.4.0 both hold.
- 2026-12-28: A review of 0.4.0 before its merge: random histories with the new declarations, and two graphs that agents built from the guide alone, one from the 2,392 JSON files of a music library and one from the documents of a village. Corrected were the messages, the search for a record that moved, the guide and the reference. What the two graphs needed beyond that is in [Further declarations](plans/data-model.md#further-declarations).
- 2026-12-28: A reference holds the key or the path of another record, whatever the identity of that record. The error after a move names the new path, and the one after an edited `id` names the new key.
- 2026-12-28: `FieldIdentity("number", within_parent=True)`, `position_as`, an `EdgeRule` for a field in a mapping, and `flatten` at any depth. [Further declarations](plans/data-model.md#further-declarations) has the kinds of data that keep their present answer.
- 2026-12-28: A manifest that adds a label needs no `layout`, and is asked about files and folders alike.
- 2026-12-28: `on_delete` and `BLOCKED_DELETE` are gone. What a deleted record leaves behind follows from the rule that refers to it.
- 2026-12-28: The settings are `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` and `NEO4J_DATABASE`, the names that `cypher-shell` reads.
- 2026-12-28: `gse load` has one guard, against a step back to an older commit. `--max-deletes` and `--allow-empty` are gone.
- 2026-12-28: Three questions are settled without a change. An edited `id` deletes a node and creates another. A reference with `on_missing="defer"` waits without an error, also when its key is misspelled. Whoever compiles a repository decides whether to trust its manifests.
- 2026-12-28: Release 0.3.0. An installation from the tag in an empty environment prints `0.3.0` for `gse --version`.
- 2026-12-28: `docs/ci.md`, with workflows for GitHub that plan each pull request and load each merge. They ran in a scratch repository: pull requests with and without an error, merges close together, loads that were cancelled part of the way, and a rewritten `main`.
- 2026-12-28: A plan from the graph is refused once any later load has moved the graph, also after `gse clear` and a load of the same commit. After each transaction, a load with `--foreign detach` names the relationships that went with it, so one that is refused or interrupted part of the way has named them all. After a lost connection its message says what to run.
- 2026-12-28: A review of 0.3.0 as a whole: random histories, cut connections and a graph built from the guide alone, with corrections in the guide, the reference and the messages.
- 2026-12-26: The cause of the driver's endless loop after a killed connection, with `just driver-loop` to show it and the releases that have it.
- 2026-12-26: A record that moves to another path and gets another `id` in one plan has the `REIDENTIFICATION` warning, when it is otherwise the same.
- 2026-12-26: A plan warns with `BROKEN_PATH` when a field such as `mentor: refuges/fernhollow.yaml` leads to no record any more or misspells the path of one, `gse show` prints the warnings of a record, and `importlib.import_module` in a manifest follows the rules of an `import` statement.
- 2026-12-26: `gse apply`, `gse load` and `gse clear` take `--timeout`, which ends a transaction that waits for the lock of another program.
- 2026-12-26: A record that two manifests with an `identity` take gives a `SEVERAL_KINDS` warning, so that a `matches` that takes too much is seen.
- 2026-12-26: A plan file ends with a digest, so that `gse apply` refuses one that was edited or cut off, and `gse plan` prints a plan of more than 1,000 ops in short, with every op under `--print-plan`.
- 2026-12-26: `gse show refuge-quillbrook main~1..main` prints what changed in one record between two commits, with the file and the rule behind each change.
- 2026-12-26: The commands keep what each record gave in a cache in the git directory, so `gse plan` for one changed record of 30,050 takes 3.0 s in place of 7.4 s.
- 2026-12-26: Rules that give two answers for a record are the error `TWO_ANSWERS`, and `gse check --fresh` compares the graph of a commit with that of a new process.
- 2026-12-26: The model of 0.3.0. Every repository declares `GraphRules`. A record is a file or a folder with a marker, with lists, dates, times, references from lists, properties on relationships and a relationship to the record above it. A graph that an earlier release loaded is cleared and loaded again.
- 2026-12-26: One compiler for every commit, with a reader on libyaml. It lists all mistakes of a commit in one run, and random histories test that a plan and a build from nothing give the same graph.
- 2026-12-26: Loads in batches and in several transactions, which can be finished after an interruption, leave the relationships of other programs alone, and check that each commit was stored.
- 2026-12-26: `gse load`, `gse check`, `gse show`, `gse ledger` and `gse clear`.
- 2026-12-26: The tests run on each pull request, on Python 3.12 to 3.15 and with a Neo4j.
- 2026-12-26: The guides and the reference for 0.3.0. The pages under `plans/` hold what is still open.
- 2026-12-24: The designs for records in folders and for a database that other programs build on.
- 2026-12-22: Release 0.2.2, with errors for a commit that the database did not confirm, for other constraints under graphstage's names, and for manifest classes that are left over from another compile.
- 2026-12-22: What graphstage found about the loader of another repository went to the `TODO.md` of that repository.
- 2026-12-21: Release 0.2.1, with fixes for wrong orders of ops, refused statements and shared drivers.
- 2026-12-21: Release 0.2.0, with the fixes for the issues that a consuming agent filed (pull request #24).
