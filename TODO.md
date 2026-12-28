# TODO

Pending work on graphstage, highest priority first. An item marked "decide" waits for a choice of the owner. The pages under [plans/](plans/README.md) have the options and the steps of the larger features.

## References, labels and declarations

1. **References by path and by id** (Claude). A rule such as `EdgeRule("region", "IN_REGION")` finds a region with `identity = FieldIdentity("id")` by its `id` alone, and calls the path `regions/harbor.yaml` an error. It is to take both. Finished when a reference with a rule leads to a record by path or by `id`, each cell of the two tables in [References by path and by id](plans/data-model.md#references-by-path-and-by-id) has a test, and `SPEC.md` and `AGENTS.md` have these tables.
2. **Remove `on_delete`** (Claude). The setting says what happens when a record is deleted while another one still names it. It has gaps, and `on_missing` of the rule answers the same question. Without it, a deleted record leaves a pending reference under `on_missing="defer"`, a `BROKEN_PATH` warning in a field without a rule, and an error under every other rule. Finished when `on_delete` and `BLOCKED_DELETE` are gone from the code, the demo repository and the guides. The steps are in [Without `on_delete`](plans/data-model.md#without-on_delete).
3. **A manifest that adds a label needs no `layout`** (Claude). A record that several manifests take has the labels of all. A manifest without an `identity`, which adds a label to the records of others, is never asked about a folder unless it repeats their `layout`. Finished when it is asked about each record that another manifest takes, with a test of a folder with three labels. The steps are in [Labels from several manifests](plans/data-model.md#labels-from-several-manifests).
4. **Declarations in place of `project`** (decide). Thirteen kinds of data needed a method, a script or another shape in three trial repositories. [Declarations in place of code](plans/data-model.md#declarations-in-place-of-code) shows each with its data and what to do. Finished when the chosen ones have an argument in `graphstage/manifest.py`, a test and an example in `SPEC.md`.

   | Data | Wanted in the graph | Today | Declaration |
   |---|---|---|---|
   | `contact: {office: {agency: agencies/tamberly.yaml, room: 4}}` | `-[CONTACT]->(agencies/tamberly.yaml)` and `contact_office_room: 4` | A method of 7 lines | `flatten = ("contact",)` and `EdgeRule("contact.office.agency", "CONTACT")` |
   | `stops: [refuges/quillbrook, refuges/fernhollow]` | `-[CALLS_AT {position: 1}]->`, `-[CALLS_AT {position: 2}]->` | A method of 4 lines | `EdgeRule("stops", "CALLS_AT", position_as="position")` |
   | `number: 2` in a track in the folder of `refuge-quillbrook` | The key `refuge-quillbrook/2` | No method can do it. An `id` in each track repeats that of the refuge | `FieldIdentity("number", within_parent=True)` |

   Background:
   - **A manifest** is a Python class that says what one kind of record gives the graph. A declaration is an attribute of it: an `EdgeRule` turns a field into a relationship, and `flatten` turns the values inside a mapping into properties.
   - **`project`** is the method of a manifest that says the same in Python. It cannot give the key of a node.
   - **The key** says which node a record is. It is the path of the file with `PathIdentity()`, and a field with `FieldIdentity`, which no other record of the graph may share. The third row is for records with a number or a name that is unique only inside their parent.
   - **The others** have an answer already: a path, an `id`, a manifest for each label, another spelling in the data, or a function in the query.

   Options:
   1. **These three.**
      - Pros: nested data and ordered lists load without code. Records in a folder keep their nodes when the folder is renamed, without an `id` that repeats the parent.
      - Cons: about a week, and three more things to learn. A walk that stops at one place twice stays an error, because two nodes have one relationship of a type.
   2. **The first two.**
      - Pros: a few days, and a key stays what one file says.
      - Cons: a repository that uses `FieldIdentity` for nested records writes the `id` of the parent into each.
   3. **These three, and some of the others.**
      - Pros: a field with two names, a date as text and a marker with another ending load without a change to the data. A missing field or a misspelled `kind` becomes an error, where today the plan passes.
      - Cons: under a day for most, a few days for a node for each tag, and a week or more for two relationships of one type. Each is one more argument to know.

   Recommended: option 1, because the first two are common in files from other programs, and without the third each nested record repeats the `id` of its parent.

## The commands and their settings

1. **The names of the settings** (Claude). `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD` become `NEO4J_URI`, `NEO4J_USERNAME` and `NEO4J_PASSWORD`, the names that `cypher-shell` reads, and `NEO4J_DATABASE` is new. The Docker image of Neo4j takes each `NEO4J_*` variable for a setting of the server and does not start on one that it does not know, so its container must go on to get `NEO4J_AUTH` alone, as in `docker-compose.yml`. Finished when the code, `.env.example`, the scripts, the workflows and the guides have the new names, and the demo database starts beside such an `.env`.
2. **Fewer guards on `gse load`** (Claude). The guards against many deletes and against an empty graph go, with their options `--max-deletes` and `--allow-empty`: the size of a change says nothing about whether it is meant, and a graph can be loaded again from any commit. The guard against a step back stays, with `--allow-rewind` to lift it. It stops a job that starts first and ends last from taking the graph back to an older commit. `gse plan` and `gse apply` get no guard. Finished when the two are gone from the code and the guides, which say that a plan runs in any direction. The steps are in [Guards of a load](plans/operations.md#guards-of-a-load).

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

1. **A probe on a cluster** (the owner, then Claude). graphstage is to run on Neptune, the graph database of AWS, and nothing has run there. By its documentation it has no uniqueness constraint, stores no lists, does not confirm a stored commit in the way that graphstage checks, and speaks an older protocol than the current driver. A script sends each statement of graphstage to a cluster and reports what is accepted. The owner starts a cluster, or allows Claude to start one, after Claude has written down its size, its price for an hour and how long it is needed. Finished when the table in [Amazon Neptune](plans/operations.md#amazon-neptune) says what a run showed in place of what the documentation says.
2. **Support for Neptune** (Claude). Needs the probe. A second set of statements, with lists stored as text, which a query cannot search with `IN`. graphstage reads back whether a commit was stored. Requests are signed with AWS credentials in place of a password. A week or more, and two databases to test from then on. Finished when the load tests pass against both servers.

## Done recently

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
