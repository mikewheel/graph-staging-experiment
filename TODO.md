# TODO

Pending work on graphstage, highest priority first. An item marked "decide" waits for a choice of the owner. The pages under [plans/](plans/README.md) have the options and the steps of the larger features.

## References, labels and declarations

1. **References by path** (decide). `region: regions/harbor.yaml` gives a relationship through `EdgeRule("region", "IN_REGION")` when the regions have `identity = PathIdentity()`, and an error when they have `FieldIdentity("id")`, which asks for `region: region-harbor`. Finished when a reference is written in the chosen way with both identities, with a test for each form of an `EdgeRule` and the guides and examples to match. [References by path](plans/data-model.md#references-by-path) has the rules and the steps.

   Background:
   - **The key** says which node of the database a record is. With `PathIdentity()` it is the path of the file or folder, and a record that moves becomes another node. With `FieldIdentity("id")` it is the `id` in the file, and the node stays the same when the file moves.
   - **A reference** in a data file names another record. Today it holds the key of that record.
   - **A field without a rule** that holds the path of another record gives a relationship already, with both identities.

   Options:
   1. **As today.** A repository that wants paths takes `PathIdentity()`.
      - Pros: nothing to build. References are paths, and no record needs an `id`.
      - Cons: a record that moves is another node, and the relationships that other programs put on the old one are lost.
   2. **A path in every reference.** `id` says only which node a record is, and a reference that holds one is an error that names the path to write.
      - Pros: each reference leads a reader to a file, and a node survives a move.
      - Cons: a few days. A move has to be followed in each file that refers to the record. A repository whose references are ids has to be rewritten once, by a script.
   3. **A path or an id.**
      - Pros: a repository with ids changes nothing.
      - Cons: a few days, and two ways to write the same reference.

   Recommended: option 2, because it keeps one record on disk for each node and one way to name it.
2. **Every manifest that takes a record gives its label** (Claude). A record that several manifests take has the labels of all. Two things stand in the way: a `SEVERAL_KINDS` warning when two of them have an `identity`, and the line `layout = Refuges.layout`, without which a manifest is never asked about a folder. Finished when the warning is gone, a manifest without a `layout` is asked about files and folders alike, and a test has a folder with three manifests. The steps are in [Labels from several manifests](plans/data-model.md#labels-from-several-manifests).
3. **Declarations in place of `project`** (decide). Thirteen kinds of data needed a method, a script or another shape in three trial repositories. [Declarations in place of code](plans/data-model.md#declarations-in-place-of-code) shows each with its data and what to do. Finished when the chosen ones have an argument in `graphstage/manifest.py`, a test and an example in `SPEC.md`.

   | Data | Wanted in the graph | Today | Declaration |
   |---|---|---|---|
   | `contact: {office: {agency: agencies/tamberly.yaml, room: 4}}` | `-[CONTACT]->(agencies/tamberly.yaml)` and `contact_office_room: 4` | A method of 7 lines | `flatten = ("contact",)` and `EdgeRule("contact.office.agency", "CONTACT")` |
   | `stops: [refuges/quillbrook, refuges/fernhollow]` | `-[CALLS_AT {position: 1}]->`, `-[CALLS_AT {position: 2}]->` | A method of 4 lines | `EdgeRule("stops", "CALLS_AT", position_as="position")` |

   Background:
   - **A declaration** is an attribute of a manifest class. graphstage checks it when it loads the manifests, and `gse show` names it as the origin of a relationship.
   - **`project`** is the method of a manifest that says in Python what a record gives its node.
   - **The others** have an answer already: a path in place of an id, a name or a number, a manifest for each label, another spelling in the data, or a function in the query. One of them is the repeated `layout` of the item above.

   Options:
   1. **These two.**
      - Pros: nested data and ordered lists load without code, and both are common in files that come from other programs. A few days.
      - Cons: two more things to learn.
   2. **None.**
      - Pros: nothing to build, and the list of arguments stays short.
      - Cons: each repository with such data writes and tests the same method.
   3. **These two, and some of the others.**
      - Pros: files with other names, with dates as text or with misspelled fields need no correction in the data.
      - Cons: under a day for each, and each is one more argument that every reader of a manifest has to know.

   Recommended: option 1, because the other kinds of data have an answer without a new argument.

## Settings, guards and `on_delete`

1. **The names of the settings** (Claude). `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD` become `NEO4J_URI`, `NEO4J_USERNAME` and `NEO4J_PASSWORD`, the names that `cypher-shell` reads, and `NEO4J_DATABASE` is new. The Docker image of Neo4j takes each `NEO4J_*` variable for a setting of the server and does not start on one that it does not know, so its container must go on to get `NEO4J_AUTH` alone, as in `docker-compose.yml`. Finished when the code, `.env.example`, the scripts, the workflows and the guides have the new names, and the demo database starts beside such an `.env`.
2. **Fewer guards on `gse load`** (Claude). `--max-deletes` and `--allow-empty` go, because the size of a change says nothing about whether it is meant, and a graph can be loaded again from any commit. `--allow-rewind` stays: it stops a job that starts first and ends last from taking the graph back to an older commit. `gse plan` and `gse apply` get no guard. Finished when the options are gone from the code and the guides, which say that a plan runs in any direction. The steps are in [Guards of a load](plans/operations.md#guards-of-a-load).
3. **Remove `on_delete`** (decide). A manifest can say what happens when its record is deleted while another record still names it. The answer matters in one case of four, and there it contradicts the rule that made the reference. Finished with the chosen option.

   Background:

   A refuge says `best_track: tracks/heron-walk.yaml`, and a commit deletes that track. The rule for `best_track` has an `on_missing`, and the manifest of the tracks an `on_delete`:

   | | `on_delete = "block"`, the default | `on_delete = "cascade"` |
   |---|---|---|
   | `on_missing="fail"`, the default | Error: the refuge names a track that is not there | The same error |
   | `on_missing="defer"` | Error: the refuge still names the track | The track goes, and the reference is listed as pending |

   - **`on_missing="defer"`** says that a record may be absent. It is for references that are written before the record that they name.
   - **`"block"`** lets two rare edits through, a record that loses a label and two records that exchange their ids.

   Options:
   1. **Remove it.** Under `"defer"` a deleted record leaves a pending reference. Under `"fail"` it stays an error.
      - Pros: one setting and one error code less, and `on_missing` alone answers the question. The two rare edits are no exception any more.
      - Cons: about a day. Whoever writes `"defer"` and deletes a record by mistake sees it in the plan, and gets no error.
   2. **Leave it.**
      - Pros: nothing to change.
      - Cons: a setting that is hard to explain, and that holds in all but two edits.
   3. **Close the two gaps.**
      - Pros: `"block"` holds after every edit.
      - Cons: about a day, for a setting that few repositories need.

   Recommended: option 1, because `"defer"` already says that the record may be missing.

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

1. **A probe on a cluster** (the owner, then Claude). graphstage is to run on Neptune, the graph database of AWS, and nothing has run there. By its documentation it has no uniqueness constraint, stores no lists, sends no proof of a commit and speaks an older protocol than the current driver. A script sends each statement of graphstage to a cluster and reports what is accepted. The owner starts the cluster, which costs money while it stands, or gives the word for it. Finished when the table in [Amazon Neptune](plans/operations.md#amazon-neptune) says what a run showed in place of what the documentation says.
2. **Support for Neptune** (Claude). Needs the probe. A second set of statements, a form for lists, a way to see that a commit was stored, and signed requests. A week or more. Finished when the load tests pass against both servers.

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
