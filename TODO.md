# TODO

Pending work on graphstage, highest priority first. An item marked "decide" waits for a choice of the owner. The pages under [plans/](plans/README.md) have the options and the steps of the larger features.

## Release 0.3.0

1. **Publish the release** (the owner). Everything in it is on `main`. The install lines of `README.md` and `AGENTS.md` name the tag `v0.3.0` and fail until it exists. Finished when the tag is published on the newest commit of `main`, and an installation from it in an empty environment prints `0.3.0` for `gse --version`.

## Speed on large graphs

With 30,050 records in 60,000 files, `gse plan` takes 3.0 s for one changed record when an earlier command has filled the cache: a new process reads what every record gave, and each of the two commits is listed and resolved whole. The table in [Scale](plans/scale.md#what-the-move-gives) says what the first item gives.

1. **The move** (Claude). A process that holds the graph of one commit reaches the next one through the files that changed, in `graphstage/compiler.py`, `sources.py` and `step.py`. It takes a week or more, and serves a service that keeps running first: 0.003 s in place of 1.4 s. The steps are in [The move](plans/scale.md#the-move). Finished when every step of the random histories in `tests/test_invariant.py` gives the same graph, errors and warnings as a compile from nothing.

## Declarations in place of code

1. **Which data gets a declaration of its own** (decide). Three trial repositories, for a library, an inventory of services and a festival, were built from the guides alone. The kinds of data below needed a `project` method, a script, or another shape of the data. Finished when the chosen ones have an argument in `graphstage/manifest.py`, a test and an example in `SPEC.md`. [Declarations in place of code](plans/data-model.md#declarations-in-place-of-code) has the rule for each argument.

   Small changes:

   | Data | Wanted in the graph | Today | Possible declaration |
   |---|---|---|---|
   | `surfcae: gravel` in one track | An error, because every track has a `surface` | The track has no `surface`. The plan lists the new name `surfcae` once and has no error. A `project` method of 3 lines finds it | `required_fields = ("surface",)` |
   | `kind: wetland` | `(:Refuge:Wetland)` | A `project` method of 3 lines, or a manifest for each value | `labels_from = {"kind": {"wetland": "Wetland"}}` |
   | `crew: [{agency: agency-tamberly-lands, task: survey}]` | `-[SURVEYED_BY]->` | `type_from="task"` gives the type `survey` | `EdgeRule("crew", {"survey": "SURVEYED_BY"}, type_from="task", key_from="agency")` |
   | `title: Quillbrook` in some refuges, `name: Quillbrook` in others | One property `name` | A `project` method of 5 lines, and `ignore_fields` | `rename = {"title": "name"}` |
   | `stops: [refuge-quillbrook, refuge-fernhollow]` | `-[CALLS_AT {position: 1}]->`, `-[CALLS_AT {position: 2}]->` | A `project` method of 4 lines | `EdgeRule("stops", "CALLS_AT", position_as="position")` |
   | `"opened": "1987-05-02"` in a JSON file | A date | Text. A `project` method of 3 lines for each field | `temporal = ("opened",)` |
   | `refuge.yaml` in some folders, `refuge.json` in others | One kind of node | A second class with `layout = Folder("refuge.json")` | `layout = Folder("refuge")` |
   | A second label for some records of a kind | `(:Guided:Track)` | A manifest that repeats `layout = Tracks.layout`. Without that line it is asked about data files alone | The same manifest without `layout` |

   Larger changes, the last one the largest:

   | Data | Wanted in the graph | Today | Possible declaration |
   |---|---|---|---|
   | `contact: {office: {agency: agency-tamberly-lands}}`, or a mapping keyed by name: `gates: {north: {width: 4}, south: {width: 3}}` | `-[CONTACT]->(agency-tamberly-lands)`, and `gates_north_width: 4` | A `project` method of 3 to 5 lines | `EdgeRule("contact.office.agency", "CONTACT")`, `flatten = ("gates.*",)` |
   | `number: 2` in a track that lies in the folder of a refuge | The key `refuge-quillbrook/2` | An `id` in each file that repeats the key of the refuge | `FieldIdentity("number", within_parent=True)` |
   | `region: Harbor`, the name of a region | `-[IN_REGION]->(region-harbor)` | A `DANGLING_REF` error. The files are written with keys | `EdgeRule("region", "IN_REGION", by="name")` |
   | `tags: [wetland, birds]` | `-[TAGGED]->(:Tag {name: "wetland"})` | A file for each tag, and an `EdgeRule` | `EdgeRule("tags", "TAGGED", creates="Tag")` |
   | One agency as `owner` since 1974 and as `warden` since 2010 | Two `MANAGED_BY` relationships between the same two nodes | An `EDGE_CONFLICT` error. A type for each role, or a record for each period | `EdgeRule("managers", ..., named_by="since")` |

   Background:
   - **A declaration** is an attribute of a manifest class, such as `edges = [EdgeRule("region", "IN_REGION")]`. graphstage checks it when it loads the manifests, and `gse show` names it as the origin of a relationship.
   - **`project`** is the method of a manifest that says in Python what a record gives its node. It can do everything that the first table asks for, apart from the marker and the layout.
   - **A key one level down**, as in `contact: {agency: agency-tamberly-lands}`, has a declaration already: `flatten = ("contact",)` with `EdgeRule("contact", "CONTACT", key_from="agency")`.

   Options:
   1. **None for now.** A repository keeps such a method in a shared base class.
      - Pros: nothing to build, and the list of arguments stays short.
      - Cons: each repository writes and tests the same few lines.
   2. **The first table.** Each argument replaces a method or a class.
      - Pros: such data takes one line. A misspelled field or `kind` becomes an error with its place, where today the plan passes.
      - Cons: eight more things to learn, and `project` stays for conditions and calculations.
   3. **The first table, then paths, keys within a parent and references by name.**
      - Pros: data from other programs loads without a script that rewrites it.
      - Cons: each of the three changes how a key is found. A reference by name breaks when a second record gets the same name.
   4. **All of them.**
      - Pros: tags become shared nodes without a file for each, and two relationships of one type between two nodes keep their data in one hop.
      - Cons: the largest changes. A node that no file describes is new to the model, and the plan file, the statements and `gse check` have to tell relationships of one type apart.

   Recommended: option 2, with `required_fields` and `labels_from` first, because these two also find mistakes that pass today.

## A graph in regular use

1. **A workflow for a data repository** (Claude). The commands fit a workflow, and no page shows one that has run on GitHub. Finished when `docs/ci.md` holds the two workflows of [A workflow for a data repository](plans/operations.md#a-workflow-for-a-data-repository), after both have run in a scratch repository on GitHub, which the owner creates or allows.
2. **The guards of `gse plan` and `gse apply`** (decide). `gse plan main feature` with a wrong ref, or `gse plan HEAD HEAD~40`, gives a plan that deletes nodes with exit status 0, and `gse apply` runs it. `gse load` refuses the same step. Under each option but the last, the first line of a plan says how its commits relate, and tests plan every pair of commits of a history with merges. Finished with the chosen option and those tests.

   Background:
   - **`gse load`** plans and applies in one call. It refuses a commit that does not come after the one the graph is at, a commit without nodes, and a load that deletes more than 100 nodes and more than half of the graph. A flag lifts each.
   - **`gse plan` and `gse apply`** do the same in two calls with a file between them, for a review or for a job without the password. `gse apply` checks that the graph is at the commit the plan starts from, and nothing about where it leads.

   Options:
   1. **The guards of `gse load` in `gse apply`.** The plan file says whether it goes forward.
      - Pros: both commands that write refuse the same things, with the same flags. A look at a rollback needs no flag.
      - Cons: a wrong ref shows at the second command. One to two days.
   2. **A refusal in `gse plan`.** A plan that goes back ends with status 2 without `--allow-rewind`.
      - Pros: a job stops at the first command. About a day.
      - Cons: each look at an older commit takes the flag. A forward commit that deletes much by mistake still passes.
   3. **Leave both.** The guide says that a plan runs in any direction.
      - Pros: nothing to build.
      - Cons: a job that goes by the exit status loads the wrong commit.

   Recommended: option 1, because the guard then stands at every write.
3. **New and older pending references** (decide). Each plan lists every reference that waits for its record, so a misspelled key waits among those that are meant to. Finished when a plan tells them apart in the chosen way, with a test.

   Background:
   - **A pending reference** comes from a rule with `on_missing="defer"`: `track: track-heron-walk` in a refuge, where no record has that key yet. The plan prints `? (refuge-quillbrook)-[HAS_TRACK]->(track-heron-walk)` and ends with status 0. The commit that adds the track creates the relationship.
   - **The default**, `"fail"`, makes the same reference an error.

   Options:
   1. **New since the first commit of the plan.** The plan lists the references that it opens, counts the others, and names a key that is close: `track-heron-walks exists`. `gse plan --fail-on-new-pending` gives a job a status.
      - Pros: a plan of a pull request shows what the pull request opens. One to two days.
      - Cons: a reference is shown once, and then only counted. Two plans to one commit from different starts mark it differently.
   2. **Older than N commits.** A command `gse pending --older-than N` lists the waiting references and fails when one waits for longer.
      - Pros: a mistake keeps failing until somebody corrects it.
      - Cons: it says nothing in the pull request that makes the mistake. A few days, and a reference that has to wait for long needs an exception.
   3. **Leave it.**
      - Pros: nothing to build, and a repository that never writes `"defer"` is not concerned.
      - Cons: a misspelled key under `"defer"` never fails.

   Recommended: option 1, because it shows the mistake in the change that makes it.
4. **The names of the settings** (decide). The address, the user and the password are `LOCAL_NEO4J_URI`, `LOCAL_NEO4J_USER` and `LOCAL_NEO4J_PASSWORD`, also for a server that is not local. Finished when the code, `.env.example`, the scripts and the guides agree on the chosen names.

   Background:
   - **`cypher-shell`**, the command line client of Neo4j, reads `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` and `NEO4J_DATABASE`.
   - **The Docker image of Neo4j** takes each `NEO4J_*` variable for a setting of the server, and does not start on one that it does not know.

   Options:
   1. **Keep the names of today.**
      - Pros: nothing to change, and one `.env` can serve graphstage and the container of the server.
      - Cons: the names mislead for a remote server, and the database can only be given with `--database`.
   2. **Take the names of `cypher-shell`.**
      - Pros: a job sets one group of variables for both programs. Under a day.
      - Cons: the container of the server must not read the same file. Each `.env` that exists has to be edited.

   Recommended: option 2, because a change costs the least while few programs set these names.

## Loading into Neo4j

1. **The driver release that fixes issue 1388** (Claude). Releases 6.4.0, 6.4.1 and 5.28.8 of the neo4j driver, and the withdrawn 5.28.7, can leave a thread waiting for good after a statement that the database refused, when threads share a driver ([issue 1388 of neo4j/neo4j-python-driver](https://github.com/neo4j/neo4j-python-driver/issues/1388)). The issue is open and no release fixes it. Finished when a release closes it, `just driver-wait` passes with it in each `--form`, and these name that release: `graphstage/transactions.py`, `graphstage/constraints.py`, `tests/test_constraints_neo4j.py`, `scripts/driver_wait.py` and `scripts/README.md`.
2. **The driver's endless loop after a killed connection** (decide). A Neo4j that closes a connection just before it handles a `PULL` can answer that message with `IGNORED`, and releases 5.21.0 to 6.4.1 of the neo4j driver then loop without end in `Result.__iter__`. `just driver-loop` shows it every time, and [scripts/README.md](scripts/README.md#driver_looppy) has the steps and how often it happens. The driver's tracker has no report of it. Finished when the chosen option is carried out and, after a report, a release passes `just driver-loop` and `SPEC.md` and `scripts/` name it.

   Background:
   - **What a user of graphstage sees** is a `gse` command that keeps a processor busy and prints nothing more. Ctrl-C ends it, twice for `apply`, `load` and `clear`, and the command can be run again. It takes a server that closes the connection at the wrong moment: 3 of 800 connections killed during a long read, and 3 of about 8,200 killed during short statements.
   - **What graphstage can do** is little. No setting of the driver ends the loop, because the loop neither waits nor reads. `fetch_size=-1` asks for all records at once, which leaves one such moment for each statement. A replacement for the driver's own method would end the loop, and would depend on inner modules that moved between two releases.
   - **The correction in the driver** belongs in `Response.on_ignored`, in `_common.py` of its `_sync/io/_bolt` and `_async/io/_bolt`: an `IGNORED` that follows no failure and no `RESET` is a lost connection. With it, a read that looped in 44 of 400 killed connections looped in none of 400, and the driver's own unit tests of `io` and `work` pass.
   - **A lost commit.** When the server ignores a `COMMIT`, it stores nothing and `tx.commit()` returns without an error. The same correction makes it raise. Most lost commits come from a fault of the server: as it closes the connection of an open transaction, it sends a `SUCCESS` that nobody asked for, and the driver takes it for the answer to `COMMIT`. Of 2,039 lost commits, 40 had `IGNORED` and 1,999 this `SUCCESS`. graphstage notices both by the missing bookmark (`graphstage/transactions.py`).

   Options:
   1. **Report it.** An issue with a short program, the place and the correction. The `SUCCESS` that the server sends would be an issue of its own, for neo4j/neo4j.
      - Pros: the driver's maintainers can correct the loop for everybody, and graphstage needs no code. Under an hour.
      - Cons: the issue stands under the owner's name, with questions to answer. The loop stays until a release.
   2. **Report it with a pull request.** The correction for both forms of the driver, with tests.
      - Pros: likely to be released sooner.
      - Cons: Neo4j asks for a signed contributor agreement. About a day, and the maintainers may want another correction.
   3. **Leave it.**
      - Pros: nothing to do, and Ctrl-C ends the loop.
      - Cons: a job without a time limit runs until somebody stops it, and nobody is known to work on the fault.

   Recommended: option 1, because the cause and a correction are known and nobody else has reported them.

## Manifest modules that share code

1. **The two choices for shared code** (the owner). A manifest module can register itself under a second name, and the modules after it import from it: `from refuge_rules import folder`, where `folder` builds a manifest class. The loader follows two choices. `docs/shared-manifest-code.md` has the other designs. Finished when the owner keeps both, or picks another design, which then becomes an item here.
   - The second name lasts until the manifests of the commit have loaded.
   - `class Refuges(folder("Refuge", "refuges/")): pass` declares a manifest. `Refuges = folder("Refuge", "refuges/")` is an error that says to write the first form.

## Changed ids, manifests of strangers, and Neptune

Each waits for a change in how graphstage is used.

1. **A changed id** (decide). An edited `id` deletes one node and creates another, and the relationships that other programs have on the old node are lost or stop the load. Finished when the chosen option is built, or left until ids change.

   Background:
   - **The key** of a node comes from the `id` of its record. graphstage matches two commits by key, so `refuge-quilbrook` corrected to `refuge-quillbrook` looks like one record gone and another arrived. The plan has a `REIDENTIFICATION` warning.
   - **Other programs** may put relationships of their own on the nodes of graphstage. With `foreign_relationships = "fail"` in the rules they stop a load that deletes the node, and with `"detach"` they go with it.

   Options:
   1. **Keep delete and create.**
      - Pros: nothing to build, and no rename can land on the wrong node.
      - Cons: the relationships of other programs have to be added again.
   2. **Rename the node in place**, where a manifest says `on_rekey = "rename"`.
      - Pros: relationships stay. 1,000 changed ids with two relationships each are 1,000 ops in place of 6,000.
      - Cons: a week or more. A file that is reused for another record renames the wrong node, and a file that moves and changes its id and another field at once is missed.
   3. **Refuse an edited id**, where a manifest says `on_rekey = "refuse"`.
      - Pros: under a day, and no typing mistake replaces a node.
      - Cons: a wrong id can only be corrected by a new file and a deleted one.

   Recommended: option 1, until ids change in a graph that other programs add relationships to.
2. **Compiling manifests that nobody has read** (decide). A manifest runs as ordinary Python and can put a password from the environment into `plan.json`. The choice depends on whether a job will compile branches of people whom the operator does not know. Finished with the chosen option.

   Background:
   - **`gse plan`** needs no password. `gse load` and `gse check` compile in the process that connects, so a manifest can read the password there. `gse apply` runs no manifest.
   - **A compile** has no time limit, so a loop without an end runs until somebody stops it.

   Options:
   1. **Nothing in graphstage.** The workflow plans in a job without a secret and with a time limit of its own.
      - Pros: nothing to build, and the password is out of reach.
      - Cons: on a laptop a manifest can read what its user can read.
   2. **The rules of a reviewed commit.** `gse plan main feature --rules-from main` reads the data of the branch with the manifests of `main`.
      - Pros: no code of the branch runs. About a day.
      - Cons: a branch that changes data and manifests together shows errors.
   3. **A list of approved manifests.** A manifest runs once `gse trust <ref>` has added its file to a list outside the repository.
      - Pros: it covers every command.
      - Cons: a few days, and one more step for each edit of a manifest, also for the owner.
   4. **A container without network, secrets and write access.**
      - Pros: it limits any manifest, whether somebody read it or not.
      - Cons: a day or more, Docker for each plan, and nothing makes anybody use it.

   Recommended: option 1, because no job compiles the branch of a stranger today.
3. **Amazon Neptune** (decide). graphstage writes to Neo4j 5, and nothing has run on Neptune. The choice depends on whether somebody wants a graph there. Finished with the chosen option.

   Background:
   - **Neptune** is the graph database that AWS runs. It accepts openCypher, the open form of Neo4j's query language.
   - **By its documentation** it has no uniqueness constraint, stores no lists, sends no proof of a commit that graphstage could check, and speaks an older protocol than the current driver. graphstage relies on the first three.

   Options:
   1. **Neo4j only.** The commands stop at a server that is no Neo4j.
      - Pros: under a day, with a clear message in place of a refused statement.
      - Cons: a graph on AWS needs a Neo4j that somebody runs or rents.
   2. **A probe.** A script sends each statement to a cluster and reports what is accepted.
      - Pros: about a day, and it replaces reading by facts.
      - Cons: a cluster costs money while it stands, and support is still to be built.
   3. **Support.** The probe, then statements for a second kind of server.
      - Pros: the graph can live in a service that AWS runs.
      - Cons: a week or more, two databases to test, and list properties need another form.

   Recommended: option 1, because nobody has a cluster and a use for it.
4. **Two edits that `on_delete = "block"` lets through** (decide). Both take a relationship out of the graph while a record still asks for it, and only under a rule with `on_missing="defer"`. The plan lists the reference as pending. Finished with the chosen option.

   Background:
   - **`on_delete = "block"`** on a manifest makes a plan an error when it deletes a node of that kind and a record still refers to the node.
   - **`on_missing="defer"`** on a rule lets a reference wait until its node arrives. Under the default, `"fail"`, both edits are errors.
   - **A lost label.** A file moves from `refuges/` to `reserves/` and keeps its `id`, so its node stays and is no `Refuge` any more. A reference with `target=Label("Refuge")` waits from then on.
   - **An exchange.** Two records exchange their ids, one of them moves to another path in the same commit, and the agency that it refers to is deleted. The plan takes the moved record for a new one, whose reference may wait.

   Options:
   1. **Leave both.**
      - Pros: nothing to build, and the plan shows the pending reference and the deleted relationship.
      - Cons: `"block"` promises a little more than it holds.
   2. **An error for both.**
      - Pros: `"block"` then holds after every edit.
      - Cons: about a day. A record that changes its kind on purpose needs its references changed in the same commit.

   Recommended: option 1, because both edits are rare and the plan shows them.

## Done recently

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
