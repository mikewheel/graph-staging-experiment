# TODO

Pending work on graphstage, highest priority first. The item of a planned feature links to its page under [plans/](plans/README.md), which has the options, the recommended one and its steps. An item marked "decide" waits for a choice of the owner.

The data repository is the private repository where the first real graph is built. As of 2026-12-22 its sync builds the graph of each commit itself, has graphstage compare the two graphs and write the statements (`diff_snapshots`, `emit_op`), and applies them with code of its own. It runs no `gse` command, has no manifests, and pins graphstage at a commit older than 0.2.0.

## Loading into Neo4j

1. **A constraint of another shape under one of graphstage's names** (Claude). `CREATE CONSTRAINT ... IF NOT EXISTS` goes by the name. A database that already has a constraint called `graphstage_staged_key` or `graphstage_one_ledger` on another label or property is loaded without the uniqueness that the name stands for, and `gse apply --init` exits with status 0. The statement is in `_create_constraint` of `graphstage/db.py`. Finished when a first load reads the constraint back and stops at one of another shape, as it stops at an index of another shape, with a test.
2. **An apply that returns after its connection was killed** (decide). When the server closes the connection of an apply between its answer to the last statement and the commit, as an administrator's `CALL dbms.killConnection` does, Neo4j 5.11 to 5.26 rolls the transaction back and sends a success message for a reset of its own, which the driver takes for the answer to the commit. The apply returns, `gse apply` prints `applied: ledger moved` with exit status 0, and the graph and the ledger are unchanged. `gse apply --init` has the same gap, which lasts about one network round trip. `_commit` in `graphstage/db.py` takes the driver's word for the commit. The account comes from reading the sources of the server and the driver for that procedure, and no run has shown it yet. Whether a shutdown, a restart or the maintenance of a rented Neo4j closes connections in the same way is not known. Older servers differ: 5.3 to 5.9 close the socket with no answer, so the driver raises by itself, and 5.1 appears to carry the commit out. The tests run against one server version, so a second version is new test setup under every option that changes code. Two questions come first: whether anything will go by the exit status of `gse apply`, and whether the graph will be on a rented Neo4j, where the provider can close connections. A yes to either calls for one of options 1 to 3. Finished when a test shows the case on `neo4j:5.26`, and on the oldest and the newest Neo4j 5 such an apply either raises with the graph and the ledger unchanged or returns with the ledger at the plan's target commit, or, with the code left as it is, when SPEC §7 and `AGENTS.md` describe the case.

   Background:
   - **The ledger** is one node in the database, `(:_StagingMeta)`, whose `applied_ref` property holds the id of the commit that the graph was built from. An apply moves it in the same transaction as the graph and refuses a plan that starts from another commit, so running an apply twice is safe. It is also where anyone reads whether an apply was stored.
   - **A bookmark** is a short string that Neo4j returns with the answer to each commit, and that names the newest transaction of the database. The driver keeps the latest one of a session, readable with `session.last_bookmarks()`. The stray success of a killed connection carries none, so a commit without a new bookmark is one that the server did not confirm.
   - **`IncompleteCommit`** is the driver's exception for a connection that breaks while the answer to the commit is outstanding. `gse apply` already prints a line for it that tells the user to run the same command again, and the second run is refused if the first was stored.
   - **`check_graph.py`** is the script of `AGENTS.md` that compares the database with the commit its ledger records. An agent that runs it after each apply sees the old commit there, which is what catches the false success today.
   - **The data repository's loader** (`fleet/graph/apply.py`) loads the owner's graph with code of its own and never calls `gse apply`. It commits in the same way and has the same gap, so under options 1 to 3 the same check goes to that repository as an issue.

   Options:
   1. **Raise `IncompleteCommit` when the commit brought no new bookmark.** `_commit` compares the session's bookmarks from before the transaction with those after the commit, for an apply and for a first load. A plan from a commit to itself writes nothing and gets no new bookmark, so it is exempt.
      - Pros: `gse apply` prints its existing line and exits with status 2, and the second run applies the plan. It is a few lines, sends no extra statement, and fits the data repository's loader as well.
      - Cons: the message says that the plan "may or may not have been applied" when nothing was. The exemption has to be kept right, or `gse plan HEAD HEAD` followed by an apply fails. It relies on the server giving a new bookmark for every commit that writes: where one does not, every apply raises although it was stored, and whether a cluster or Aura always gives one is not known.
   2. **Read the ledger back after every commit.** A new statement reads `applied_ref` and compares it with the plan's target commit, and a difference raises an error that says nothing was applied. The read needs a second try on a new connection, because driver releases before 5.28.8 and 6.4 hand the dead connection out again.
      - Pros: it checks the thing that `gse apply` prints, whatever misled the driver and also on a server that gives no bookmarks, and gives a definite message.
      - Cons: one more statement on every apply, a retry that only a killed connection exercises, and a new message to document, in a day or two of work. Another apply that moves the ledger between the commit and the read makes a stored plan look lost, which takes a second process that applies the next plan within milliseconds.
   3. **Check the bookmark, and read the ledger back only when it is missing.** The read-back can also follow option 1 later.
      - Pros: no extra statement on a normal apply, a definite message in the killed case, and no exemption for a plan that changes nothing. A server that gives no bookmarks costs one read on each apply and still works.
      - Cons: the most code of the four, for an event that needs a kill within one round trip: both checks, the retry and three outcomes, each with a test.
   4. **Leave the code and document the case.** SPEC §7 and `AGENTS.md` say that an apply can return with nothing stored when the server closes its connection just before the commit, and that `check_graph.py` confirms an apply.
      - Pros: nothing to build. An agent that follows `AGENTS.md` already runs the check after each apply and plans the next change from the ledger, so that plan still carries the changes. Nothing the owner runs today goes through `gse apply`.
      - Cons: `gse apply` keeps a known case of exit status 0 with nothing stored, which misleads a script that reads only the status. A library caller of `apply_plan` has no check script.

   Recommended: option 1, because it turns the false success into the error that `gse apply` and `AGENTS.md` already handle, in a few lines and with no extra statement.
3. **A relationship deleted during the look for unmanaged ones** (Claude). The query of `_refuse_unmanaged_relationships` in `graphstage/db.py` returns a null type for a relationship that another session deletes while it runs, and the apply ends with a `TypeError`. Finished when a row with a null type is left out, with a test.
4. **Report the wait in the neo4j driver** (decide). Releases 6.4.0, 6.4.1 and 5.28.8 of the driver, and the withdrawn 5.28.7, read from a connection that its session has given back to the pool, when a transaction is closed after a statement that the database refused. graphstage does not close such a transaction, and `gse` runs one thread. Other code that shares the driver between threads can still wait for good: a refused statement inside `with session.begin_transaction()`, in 32 threads on a pool of 8 connections, shows it in the first round. Another user reported the fault on 2026-12-09 as [issue 1388 of neo4j/neo4j-python-driver](https://github.com/neo4j/neo4j-python-driver/issues/1388), with the same cause, and a maintainer labelled it a bug and took it. The draft in `neo4j-driver-report-draft.md` would repeat that report. What is left to choose is whether the owner adds to the issue, and what graphstage says about driver versions until a fix ships. Its notes say "version 6.4" in `graphstage/db.py`, `graphstage/README.md` and `tests/test_apply_neo4j.py`, which leaves out 5.28.8. Finished when the notes name the affected releases and link the issue, and the owner has commented on it or decided against that.

   Background:
   - **The driver and its pool.** The driver is the `neo4j` package from PyPI, which `gse apply` uses to talk to the database. One driver object keeps a pool of connections, and a session borrows one for each transaction, so threads that share a driver take turns on the same sockets.
   - **The wait.** After a refused statement the session gives its connection back at once. Closing the transaction then tests the socket with a read, and when another thread has borrowed the connection by then, the two read from one socket and one of them can block for good.
   - **How graphstage avoids it.** Since 0.2.1 graphstage leaves a failed transaction for the session to discard and runs schema statements with plain `session.run`, and a test with 32 threads on a pool of 8 requires every call to return.
   - **The draft report** is a file at the repository root that git ignores. It holds a script that shows the wait with the driver alone, and its results.
   - **The issue so far.** The maintainer answered that it waits behind feature work and asked for no pull request that is mostly AI-written. No fix is merged as of 2026-12-22, and 6.4.1 is the newest release.
   - **The data repository** locks driver 6.4.1 and closes transactions in this way in code of its own (`fleet/graph/ledger.py`, `fleet/graph/sync.py`, `fleet/derive/project.py`), with one driver shared between threads. graphstage's avoidance does not cover that code, which goes to the agents who work there under every option.

   Options:
   1. **Send nothing, and point graphstage's notes at the issue.** The notes name the affected releases and link the issue. The draft's script moves into the repository, and a new item for Claude runs it against the driver release that closes the issue.
      - Pros: nothing public appears under the owner's name, and it is about an hour of work.
      - Cons: the maintainers do not hear that an explicit `with session.begin_transaction()` shows the fault on macOS with Python 3.14, or of the workaround.
   2. **The same, and the owner adds a short comment to the issue**: the same wait with an explicit transaction on macOS arm64, Python 3.14 and driver 6.4.1, and that leaving the failed transaction for the session to close avoided it in 400 rounds.
      - Pros: it confirms the fault on a second platform and for explicit transactions, and gives other users a workaround now. A second affected user may move the fix up, which is a guess.
      - Cons: it is public under the owner's name, and a deleted comment has already gone out by email. The owner has to write it by hand, given the maintainer's remark, and it adds no new cause.
   3. **The same as option 1, and exclude the affected releases in the dependency**: `neo4j>=5.28,!=5.28.7,!=5.28.8,!=6.4.0,!=6.4.1` in the `apply` extra, released as 0.2.2.
      - Pros: an install of `graphstage[apply]` gets driver 6.3.1, which also covers other code in that environment.
      - Cons: it protects nothing that is known to be exposed. graphstage's own calls are safe on every release, and the data repository installs graphstage without the `apply` extra and asks for `neo4j>=6.4.1` itself. A project that wants `graphstage[apply]` and a 6.4 driver no longer resolves, and 6.3.1 lacks the 6.4.0 fix for a race in the pool, in which a thread waits up to 60 s for a connection while one is free.

   Recommended: option 1, because the maintainers already hold a report of the same fault with the same cause.
5. **The error for a refused ledger statement** (decide). SPEC §7 gives `ApplyError` for a statement that the database refuses. The apply's own statements inside the transaction raise the driver's `Neo4jError` instead: the lock, the read and the move of the ledger in an apply (`apply_plan`), the two reads and the creation of the ledger in a first load (`cold_start`), and the query that looks for relationships the plan does not manage on the nodes it deletes, all in `graphstage/db.py`. It happens when the server ends an apply's wait for the lock on the ledger, or when the user may not write. Nothing is written in either case, and `gse apply` exits with status 2 and a line that reads like a connection fault. Finished when SPEC §7 and the docstring of `apply_plan` name that error, or the statements raise `ApplyError`, with a test.

   Background:
   - **The ledger** is one node in the database, `(:_StagingMeta)`, whose `applied_ref` property holds the id of the commit that the graph was built from. An apply compares it with the commit its plan starts from, and moves it to the plan's target commit in the same transaction as the graph.
   - **The lock on the ledger.** The first statement of an apply writes a throwaway property to the ledger node, which gives its transaction the node's write lock. A second apply waits at that statement until the first commits, then finds the ledger moved and stops with `StalePlanError`.
   - **`ApplyError` and `Neo4jError`.** `ApplyError` is graphstage's exception for a refusal. Its message names the plan line and ends with "the transaction was rolled back, so the graph and the ledger are unchanged". `Neo4jError` is the driver's exception for any error that the server sends, and `gse apply` prints it as `error: database at <address> (user ...): TransientError: ...`.
   - **`is_retryable()`** is the driver's answer to whether running the transaction again can succeed: true for a lock wait that passed its limit, false for a missing permission. `ApplyError` has no such method, and the driver's exception stays reachable as its `__cause__`.
   - **How often.** Neo4j's limits on lock waits and on transaction time are off by default, so on a default server it takes someone who ends the waiting transaction by hand. A shared or managed server may set them. A read-only database refuses the lock too, and so does a user who may not write, which only an Enterprise server or Aura can have.

   Options:
   1. **Leave the code, and name the driver's error** in SPEC §7, the docstrings and the message table of `AGENTS.md`, with a test that pins it.
      - Pros: no caller breaks, and a caller reads `is_retryable()` and the server's code from the exception. It is text and one test.
      - Cons: a caller needs two handlers for a refusal, and the second is the one it also uses for a wrong password. `gse apply` keeps printing a line that reads like a connection fault and does not say that nothing was written.
   2. **Raise `ApplyError` for every statement inside the transaction.** The apply's own statements get the handler that the statements of a plan have, with a message that names the step, such as "the database refused the lock on the ledger". Statements before the transaction stay as they are, because a wrong password shows there.
      - Pros: SPEC §7 becomes true as written, and `gse apply` says that the graph and the ledger are unchanged. It takes under a day, and matches the data repository's loader, which raises a subclass of `ApplyError` for every driver error of a transaction.
      - Cons: a caller that catches `Neo4jError` for these cases stops catching them, and none is known. A caller that wants to try again has to read `__cause__`.
   3. **Option 2, and carry the retry answer on `ApplyError`**: the attributes `code` and `retryable`, a sentence in `gse apply` for a retryable refusal, and possibly an exit status of its own. It can follow option 2 later without breaking a caller.
      - Pros: a caller or a CI job decides whether to run the apply again without importing the driver.
      - Cons: more public surface in SPEC §7, SPEC §10 and `AGENTS.md`, which nothing asks for yet. After a lock wait that ran out, the second try usually ends in `StalePlanError`, because the apply that held the lock has moved the ledger.

   Recommended: option 2, because it makes the code keep the promise of SPEC §7 in under a day.

## Manifest modules that share code

1. **Names that earlier compiles left in `sys.modules`** (decide). A manifest module can share code by registering itself under a second name in `sys.modules`, and the name outlives the compile that set it. `gse plan` compiles the starting commit and then the target commit in one process, so the target can run the shared code of the starting commit. For three forms of commit the plan then shows 0 errors where a process of its own gives other labels or refuses the target: a target that no longer sets the name, a target whose sharing module runs after the module that imports it, and a name kept with `sys.modules.setdefault`, which stays the module of the first compile. Nothing known shares manifest code this way, and the data repository has no manifests. Whether manifest modules should share code inside a commit at all comes first, and option 3 is the answer no. Finished when a plan over such commits gives what a process of its own gives for the target commit, with a test, or the form is refused, or SPEC §2.4 rules the three forms out.

   Background:
   - **A manifest module** is a Python file under `manifests/` of a data repository, read from the commit being compiled. Its classes say which data files become nodes, and with which label, key and relationships. The loader runs the files one by one in path order and refuses an ordinary import of a neighbouring file.
   - **A compile** turns one commit into its graph by running the commit's manifest modules over its data files. `gse plan A B` compiles A and then B in one process. `gse apply --init` compiles one commit, so it shows what a process of its own gives.
   - **`sys.modules`** is Python's table of loaded modules, one for the process. `import x` looks the name up there first, and an entry stays until something deletes it or the process ends.
   - **A second name** is how SPEC §2.4 lets manifest modules share code since 0.2.1: one module writes `sys.modules["shared_rules"] = sys.modules[__name__]`, and later modules write `from shared_rules import folder`. `AGENTS.md` tells authors that each module holds all the code it needs, and the loader's error for a relative import says that shared code belongs in an installed package.
   - **An example.** In commit A, `manifests/shared.py` registers itself with `setdefault` and holds a function that makes a manifest class with the label `Thing`. Commit B changes the label to `Thing2`. `gse plan A B` reports no changes, and a first load of B gives `Thing2`.
   - **Threads.** A second name is one entry for the whole process, so two threads that compile different commits at once share it. `gse` starts no thread, so this matters to a program that calls graphstage as a library from several threads.
   - **What catches it today.** `check_graph.py`, the script of `AGENTS.md`, compiles in a new process the commit that the database records and compares the two, so it reports the difference after the apply, and a rebuild repairs it.

   Options:
   1. **Leave the code, and have SPEC §2.4 rule the forms out**: set the name with plain assignment, and in every commit keep the module that sets a name ahead of the modules that import it.
      - Pros: about an hour, and nothing known shares manifest code.
      - Cons: `gse plan` still writes a clean plan for a commit that breaks a rule. After the apply the database differs from its commit, or the ledger is at a commit that does not compile, until the check script reports it and a rebuild repairs it. `setdefault` reads as the careful way to register a name.
   2. **Each compile starts without the names of finished compiles.** `load_manifests` in `graphstage/loader.py` removes every second name that leads to a manifest module when the load that set it returns, and the loader refuses the import of a manifest module of another compile.
      - Pros: `gse plan` gives for the target commit what a first load gives, in all three forms, which a prototype on one thread showed. `setdefault` and plain assignment behave alike. It takes a day or two, and closes the `setdefault` case of "A class of a shared module of another compile".
      - Cons: two threads that compile at once and share code can get a `MANIFEST_LOAD_ERROR`, the compile error that makes `gse plan` exit with status 2, for a valid commit, depending on timing, where today they run each other's shared code without an error. An `import` of the shared name inside a method such as `matches` fails, so SPEC has to say that the import belongs at the top of the module.
   3. **Refuse second names**, so that shared code goes in an installed package. A module that leaves itself in `sys.modules` under another name is a `MANIFEST_LOAD_ERROR`, and SPEC §2.4 drops its row on shared code.
      - Pros: a plan and a first load agree, because every commit that uses the form is refused. It is about as small as option 2. SPEC then agrees with `AGENTS.md`, and "A class of a shared module of another compile" and "A shared class that only a subclass with another label uses" have no documented case left.
      - Cons: no way is left to share manifest code inside a commit. An installed package is outside the commit, so one commit can compile to another graph with another version of the package. It reverses what 0.2.1 documented and tested, and that release was tagged on 2026-12-22.
   4. **Each compile keeps a table of its own second names**, also across threads. The loader moves the names out of `sys.modules` into the table, and answers the imports of that compile's modules from it.
      - Pros: everything that option 2 gives. Threads that compile different commits each see their own shared module, and an import inside a method keeps working.
      - Cons: a few days in the most intricate module, and `importlib.import_module("shared_rules")` stops finding the module. Two threads can still take each other's name while the module that sets it runs, unless the loader runs one manifest module at a time. It pays only for a program that compiles in threads and shares code.
   5. **Imports between manifest modules that the loader resolves from the commit.** `from . import shared` runs `manifests/shared.py` of the same compile, and manifests stop writing to `sys.modules`.
      - Pros: the author writes an ordinary import, shared code stays part of the commit, and path order, earlier compiles and threads stop mattering.
      - Cons: a few days to a week, for loading on demand, import cycles and helper modules without a manifest class. It is a new public surface, built before anything shares manifest code.
   6. **Compile each commit in a process of its own.** `gse plan` compiles the starting commit and the target commit in two child processes and combines what they return.
      - Pros: each commit meets a new interpreter, whatever its manifests or an installed package keep in the process.
      - Cons: the largest of the six, a week or more. A plan over a change under `manifests/` runs each commit's rules over the other commit's files, and that comparison has to be rebuilt around the two children. A program that calls graphstage as a library stays in one process, and each child adds about 0.1 s to a plan.

   Recommended: option 2, because it makes `gse plan` agree with a first load in a day or two and keeps the form that SPEC documents.
2. **A class of a shared module of another compile** (Claude). A later module that binds a class of the shared factory to a top-level name gets the `MANIFEST_LOAD_ERROR` when the shared module under the name ran in the same compile. The class is dropped without an error when the name leads to a module of another compile of the same commit: one that `sys.modules.setdefault` kept from the first compile of the process, or one that another thread registered while it compiles the commit. `_Loading.home_of` in `graphstage/loader.py` knows only the modules of its own compile. Finished when every compile gives the error, with a test.
3. **A shared class that only a subclass with another label uses** (decide). `Things = folder("Thing", "things/")` beside `class Special(Things)` with a `label` or a `matches` of its own, where `folder` is a function of another manifest module, loads with `Special` as the module's only manifest and no error. The files under `things/` then lose the label `Thing`, or become no node where `Special` does not match them, and on a loaded graph the plan deletes the nodes and removes the label with exit status 0. `_manifest_classes` in `graphstage/loader.py` leaves a name alone when a manifest extends the class. Nothing known has such a module. The choice follows "Names that earlier compiles left in `sys.modules`": if second names are refused there, the mistake has no documented way to occur and the choice falls away. Finished when the owner has chosen, and the choice has a test.

   Background:
   - **A manifest class** is a `NodeManifest` subclass in a file under `manifests/`. Its `label` is the Neo4j label of its nodes, and its `matches(ctx)` says which data files it claims. The loader collects the classes that a module binds to a top-level name, and a class it does not collect has no effect on the graph.
   - **A shared factory** is a function that builds a manifest class from arguments, such as `folder("Thing", "things/")` for the label `Thing` on every file under `things/`. A module shares it by registering itself under a second name in `sys.modules`, Python's table of loaded modules, as SPEC §2.4 describes. `AGENTS.md` does not teach the form.
   - **Who owns the class.** A class that another module's function built belongs to that module, so the borrowing module has to subclass it: `class Things(folder("Thing", "things/")): pass`. Since 0.2.1 a bare `Things = folder(...)` is a `MANIFEST_LOAD_ERROR`, unless some manifest extends the class, because a name for a base class is a normal thing to write.
   - **The example.** With `label = "Special"` and a `matches` for `things/special/` on the subclass, the author expects `things/one.yaml` as a `Thing`, and `things/special/two.yaml` as a `Thing` and a `Special`. The graph has `two.yaml` as a `Special` alone, and no node for `one.yaml`.
   - **An error and a warning.** A `MANIFEST_LOAD_ERROR` makes `gse plan` exit with status 2 until a new commit corrects the module. A warning is a line in the plan, and `gse plan` still exits with status 0.

   Options:
   1. **Leave the code and document the behaviour** in SPEC §2.4, with a test that pins what a subclass with its own `label`, its own `matches`, or both loads as.
      - Pros: under a day, and every commit that compiles today compiles to the same graph.
      - Cons: the mistake still passes with status 0. `check_graph.py`, the script of `AGENTS.md` that compares the database with its commit, lists the dropped files as matched by no manifest, and shows nothing when only the label is lost.
   2. **Refuse the name unless a manifest stands for the class**: one that extends it, gives the same `label` and inherits its `matches`. In every other case the existing `MANIFEST_LOAD_ERROR` is raised, whose message names the two fixes, `class Things(...): pass` and `del Things`.
      - Pros: the example becomes an error that names the module, the class and the fix, before any plan exists. A prototype left every module shape that the tests of 0.2.1 accept loading as before. It is about a dozen lines.
      - Cons: it also refuses a base whose label is replaced on purpose, and a subclass that widens `matches` with `super().matches(ctx) or ...`, and `del Base` corrects each. A commit with such a module that compiled under 0.2.1 stops compiling, and none is known. It compares what the classes declare, so a subclass that keeps `label` and `matches` and overrides an attribute that `matches` reads, such as a prefix, still loads without an error.
   3. **Refuse every top-level name for a class that another manifest module made.**
      - Pros: the simplest rule: a `class` statement is the only way to make a manifest of another module's class. It catches every shape of the mistake, that one included.
      - Cons: it refuses modules that load to the right graph today, such as `Base = folder(...)` followed by `class Things(Base)`, and reverses a choice of 0.2.1.
   4. **Report it as a compile warning.**
      - Pros: no correct module stops loading.
      - Cons: `gse plan` exits with status 0 and `gse apply` applies the plan, so a script that goes by the status loads the wrong graph. It would be the first warning from the loader, which is more code than either refusal.
   5. **Make the class a manifest of the module that names it**, so that `Things = folder(...)` loads as `things.Things`, as it does with a factory in the same file.
      - Pros: the author gets the graph they expect, and the two lines mean the same wherever `folder` is defined.
      - Cons: modules written to the rule of 0.2.1 change meaning without an error: `Base = folder(...)` with `class Things(Base)` becomes two manifests. It is a few days of work.

   Recommended: option 2, because it turns a silent loss of nodes or of a label into the error that 0.2.1 already gives for the bare name, in under a day.

## The first real graph

Most items take under a day and close a way for a mistake to pass without an error.

1. **The tests in CI** (Claude). No workflow runs the tests, and the database tests pass when they cannot reach a database. Finished when a workflow runs the three jobs of [Tests in CI](plans/operations.md#tests-in-ci) on each pull request.
2. **`gse ledger`, `gse plan --init` and `--database`** (Claude). No command prints the commit the database is at, a first load has no plan file to read before it runs, and every command uses the server's default database. Finished with the recommended options of [Reading the ledger](plans/operations.md#reading-the-ledger), [First load as a plan file](plans/operations.md#first-load-as-a-plan-file) and [Database name and settings](plans/operations.md#database-name-and-settings).
3. **The round-trip check of plan files** (decide). `gse apply` applies a plan file that was edited after `gse plan` wrote it when its `from_ref` equals the ledger, the ledger keeps no trace of the file, and an op field that the reader does not know is ignored. Two questions come first: whether anything applies a plan from a file yet, and whether anyone would edit one on purpose, because the check refuses the simple edit. The data repository plans and applies in one process and writes no plan file. Finished with options A, B and C of [Plan files](plans/trust.md#plan-files) and the refusal of an unknown op field in the [smaller gaps of the data model](plans/data-model.md#smaller-gaps), or with the part that the chosen option names.

   Background:
   - **A plan file** (`plan.json`) is what `gse plan <from> <to>` writes: every graph change of the range as an op, with the Cypher statement of each op for a reader. `gse apply plan.json` reads the ops and builds the statements again, so what the ops say is what runs.
   - **`from_ref` and the ledger.** The ledger is one node in the database, `(:_StagingMeta)`, that holds the id of the commit the graph was built from. An apply goes ahead when the plan's `from_ref` equals it, and that comparison is the only tie between a file and a database. After an edited plan the ledger names a commit that the graph does not equal.
   - **The round-trip check.** `gse plan` writes a plan in one fixed byte form. `gse apply` would read the file, write the plan out again in memory, and stop when the bytes differ. That catches a value changed in an op alone, an op removed without its statement, and a reformatted file. An edit that keeps the form passes, such as an op removed together with its statement, or an emptied `errors` list.
   - **An unknown op field.** The reader skips a field of an op that it does not know. A plan from a later release that adds a field, such as properties on an edge, would be applied by an older install without that data and without a message.

   Options:
   1. **Nobody edits a plan file: build the check, a record of the applied file on the ledger and the graphstage version in both** (options A, B and C of the plan page, which it recommends), and refuse an unknown op field. The check goes in `gse apply`. Inside `plan_from_json`, where the plan page puts it, it would refuse text that the data repository and graphstage's own tests pass to that function.
      - Pros: a file that is no longer in the form `gse plan` writes is refused before `gse apply` connects, and the ledger says which file was applied, from which commit, when and by which version.
      - Cons: an edit that keeps the form still passes, and an emptied `errors` list lets a plan that did not compile move the ledger. The plan page's stronger guards are a few days each: a digest inside the file (option E), a recompile at apply (option F) and a signature (option G). Plan and apply have to run the same release, and a reformatted file is refused. Cutting one delete out of a reviewed plan stops working unless its statement goes too, and the way meant for that result is a change to the data and a new plan. It is four parts of under a day each.
   2. **A plan file may be edited on purpose: everything of option 1, with a flag** such as `gse apply --allow-edited plan.json`, which lets a changed file through and is recorded on the ledger. The plan page names no such flag. A weaker form prints a line for a changed file and keeps exit status 0, which guards nothing where an agent or a workflow goes by the status.
      - Pros: slips are refused as in option 1, and an operator can still drop one delete before applying.
      - Cons: an edited plan leaves the ledger at a commit whose graph the database does not hold, until a rebuild. An agent that meets the refusal can add the flag, since the message names it.
   3. **No plan file is applied from disk yet: refuse the unknown op field now**, and move the rest down to "A graph in regular use", beside "The workflow for a data repository", where a plan file first travels from one job to another. `AGENTS.md` gains a line under "What passes without an error": an edited `plan.json` is applied as edited.
      - Pros: a few hours, and the part that is built does not depend on the answer about hand edits.
      - Cons: `gse apply` still applies a changed file wherever the procedure of `AGENTS.md` is followed, and its check script, `check_graph.py`, reports the difference only after the apply.

   Recommended: option 3, because the first real graph is planned and applied in one process, so the check would guard a file that the data repository never writes.
4. **The check for the uniqueness constraint before an apply** (Claude). `apply_plan` does not check that the constraint on `_key` exists, and without it `MERGE` no longer guarantees one node per key. Like "A constraint of another shape under one of graphstage's names", it reads the constraints of the database. Finished when an apply stops at a database without the constraint, as the schema check of [Apply in batches](plans/scale.md#apply-in-batches) says.
5. **The read-back rule for unquoted keys and references** (Claude). `id: 0123` in a YAML file gives the key `83`. Finished when a manifest with `strict_scalars = True` refuses an unquoted key or reference that does not read back as written, as in [Unquoted YAML values](plans/data-model.md#unquoted-yaml-values).
6. **New and carried pending references** (decide). Every plan lists every open reference, so a misspelled key under `on_missing="defer"` waits among them and never fails. The data repository has no manifests, so the first real graph uses no `defer`. Once something does, the question is whether two plans that end at the same commit may mark one reference differently. Finished when a plan marks the references that its range opened and `gse plan --fail-on-new-pending` gives CI a status, as in [Pending references](plans/identity.md#pending-references), or with what the chosen option names.

   Background:
   - **A reference** is a field in a data file that holds the key of another node, such as `team: mna`. An `EdgeRule` in a manifest declares the field, the relationship type and the dataset of the target.
   - **`on_missing="defer"`** is the rule's setting for a reference whose target does not exist at the compiled commit. The default, `"fail"`, makes the plan an error. `"defer"` creates the node without the edge, and the plan that later adds the target creates the edge.
   - **A pending reference** is a deferred reference that still has no target. Each plan works the list out again from the files and prints every entry, with exit status 0, so a reference that waits because of a typing mistake looks like one that waits on purpose.
   - **A range** is the pair of commits of `gse plan <from> <to>`. Only those two commits are read.
   - **New and carried** are marks that the plan page proposes. A pending reference is new in a plan when it was closed or absent at the starting commit, and carried when it was already open there. A reference that commit 2 opens is new in the plan from 1 to 2, carried in the plan from 2 to 3, and new in the plan from 1 to 3.

   Options:
   1. **Yes: new means opened since the plan's starting commit** (options A and B of the plan page). `gse plan` lists the new references and counts the carried ones, and `--fail-on-new-pending` exits with a status of its own.
      - Pros: no extra compile, because every plan compiles its starting commit anyway. A plan from the commit the database is at shows what this load would open, and a plan of a pull request against its base shows what the pull request opens. It is one to two days.
      - Cons: a reference is flagged only by the plan whose range opens it, and waits unseen once that plan is applied. The status cannot tell a typing mistake from a reference that is meant to wait, so a commit that defers one on purpose fails the check too, and a person reads the new lines. The plan is still written and can be applied.
   2. **No: a reference is old when it is open at the target commit and N commits before it** (options C and D). `gse pending <ref>` lists each open reference with its file and field, and `--older-than N` fails when one is open at both commits.
      - Pros: the answer depends on the target commit and N alone, and a misspelled key keeps failing until it is corrected.
      - Cons: the plan that introduces the reference gives no signal, and the check fails N commits later. A reference that is meant to wait longer than N needs a way out. The age check is under a day on top of the command, which is a few days and which "`gse pending`" of "A graph in regular use" plans under every option. `ref~N` has to be in the clone, so a shallow clone fails.
   3. **No, with a limit on the count** (option E): `gse plan --max-pending N` fails above N.
      - Pros: the same answer for any range, in under a day.
      - Cons: it says how many references are open, without which ones. N has to be raised for each reference that is meant to wait, and a misspelled key passes when another reference closes in the same range.
   4. **Leave the plan as it is and document the behaviour** (option F), with a Cypher query per rule that finds nodes whose reference field has no edge. The item moves down to wait for a repository that uses `defer`.
      - Pros: an hour or two. It fits today's use, and the meaning of "new" stays open until a real repository shows which ranges its CI plans.
      - Cons: a misspelled key under `defer` still never fails, and the query finds the missing edge only after the apply.

   Recommended: option 1, after the items that the first real graph depends on, because it flags a misspelled key in the first plan that shows it and needs no extra compile.
7. **The direction of a range and a limit on deletes** (decide). A plan to a wrong target ref, such as an older commit or a commit on another branch, deletes every node that the target lacks with exit status 0, and `gse apply` records that commit on the ledger. Whether a rollback needs a flag comes first. Only the refusal waits for that answer, since the tests that plan every pair of commits of a history with merges, the printed direction and the limit on deletes are the same either way. The work is three parts of under a day each. The data repository loads its graph with its own `sync()`, which never runs `gse`, so a guard there is an issue to open in that repository under every option. Finished with the recommended options of [History shapes](plans/history-and-backends.md#history-shapes), or with what the chosen option names.

   Background:
   - **A range** is the pair of commits given to `gse plan <from> <to>`. graphstage builds the graph of each and writes the difference as a plan, and reads nothing of the history between them.
   - **The direction** is how the two commits relate in git history: forward when the target descends from the start, backward when it is an ancestor of the start, and diverged when neither holds, as on two branches or after an amended commit. graphstage does not work it out today.
   - **The ledger** is one node in the database, `(:_StagingMeta)`, that holds the id of the commit the graph was built from. `gse apply` refuses a plan whose starting commit differs from it, so a wrong starting ref is caught. The target ref is compared with nothing.
   - **A backward plan** deletes what the older commit lacks and puts older values back. A forward plan from the ledger to `HEAD` restores the graph, apart from properties and labels that other programs wrote on the deleted nodes.
   - **A limit on deletes** does not exist yet. `gse plan` would print how many nodes and edges a plan deletes, and `gse apply --max-deletes N` would refuse a plan above N. It reads the plan file alone, so it also covers a forward commit that removes much by mistake.

   Options:
   1. **A rollback takes a flag** (options A, B and C of the plan page). `gse plan` prints how the two commits relate, and exits with status 2 for a backward or diverged range unless `--allow-rewind` is given. The summary counts deletes, and `gse apply --max-deletes N` refuses a plan above N.
      - Pros: a stale checkout, a mistyped ref and a second run of an old CI job stop at plan time, with a status that agents and workflows already treat as a failure. Every flow of `AGENTS.md` is forward, so ordinary use needs no flag.
      - Cons: a deliberate rollback and a move between branches need the flag each time. So does a plan across a commit that was amended or rebased after it was applied, which is correct today. In a shallow clone that lacks the history between the two commits, git cannot tell the direction, so the command needs an "unknown" case, and whether that case passes or is refused is one more choice. No default for the limit can be set without counts from real plans.
   2. **A rollback is an ordinary plan that says so.** `gse plan` prints the relation and keeps exit status 0, and the limit on deletes is the only refusal.
      - Pros: rollbacks, moves between branches and plans across rewritten history work as today. One rule, based on what the plan deletes, treats a `git revert` commit and a backward range alike.
      - Cons: an agent or a workflow that goes by the exit status does not read the new line, so a backward plan under the limit is applied. The whole guard rests on the limit, whose default has to be chosen now.
   3. **Leave `gse` as it is and document the behaviour.** SPEC §10 and `AGENTS.md` say that a range runs in any direction, and step 10 of `AGENTS.md` gains a `git merge-base --is-ancestor` line before the plan.
      - Pros: under a day, with no change to output, statuses or flags.
      - Cons: the guard lives in a guide, so a workflow or a person who calls `gse plan` directly gets status 0 for the wrong ref.
   4. **Only the sync loads a graph: open the issue and move the `gse` work down** to "A graph in regular use", beside "The workflow for a data repository", to be built there as option 1, 2 or 3. The issue asks that `sync()` refuse a target that lacks the ledger's commit unless the caller allows it, as it refuses a target with no records today.
      - Pros: it is the one guard on the path that loads the first real graph, and it is small, because the data repository has the ancestry helper and the delete counts.
      - Cons: the gain today is small, since the sync's target is `main` and its API takes no other. A graph that `gse` loads stays unguarded until the `gse` work is taken up.

   Recommended: option 1, now or after option 4, because every documented flow is forward, so only a rollback, a move between branches and a plan across an amended commit need the flag, and a wrong target ref becomes exit status 2.
8. **The rule about credentials** (Claude). A manifest runs with the privileges of the user who compiles and can put what it reads into `plan.json`. Finished when `SPEC.md` §2.4, `AGENTS.md` and `graphstage/README.md` say where a compile may run, as option A of [Manifest code](plans/trust.md#manifest-code).
9. **A narrow tree object for manifests** (Claude). `ctx.tree` is the compiler's tree view, and `ctx.tree.repo` is the repository with its other commits and its working directory, so a manifest can read outside the commit being compiled through `ctx`. A manifest can still open the repository itself, so the change closes the accidental route. Finished when `FileContext` gets an object with `exists`, `children` and `read` in place of the tree view, as option C of [Manifest code](plans/trust.md#manifest-code), with the symbolic-link check of `file_props` and the check script of `AGENTS.md` still working.
10. **File counts and sizes of the real repository** (the owner). The measurements of [Scale](plans/scale.md#measure-the-real-repository) come from one synthetic shape with files of 125 bytes. The data repository's records, counted on 2026-12-22, are 31,466 YAML files of 2 kB on average, 63.9 MB in all, with at most 124 in one folder, and its sync reads them with a reader of its own. Finished when the owner has said whether those numbers stand for the real graph, which sets the order of the scale work.

## A graph in regular use

1. **Rule queries and the parse cache** (Claude). `ctx.exists()` in a predicate takes a one-file plan over 10,000 files from 3.4 s to 30.8 s, and a plan parses every file of both commits. Finished with the recommended options of [Rule queries](plans/scale.md#rule-queries) and [Parse each file once](plans/scale.md#parse-each-file-once).
2. **Batched apply with row counts** (Claude). Each op is one statement that is sent and awaited, and a statement that matches no node is not reported. Finished with option A of [Apply in batches](plans/scale.md#apply-in-batches) and its row count.
3. **`gse check`** (Claude). No `gse` command compares the database with a commit, which the `check_graph.py` of `AGENTS.md` does. Needs `gse ledger` and `gse plan --init`. Finished with option B of [Checking the database](plans/operations.md#checking-the-database).
4. **`gse plan --verify`** (Claude). Nothing checks that a manifest gives the same answers for the same commit. Finished with options A and B of [Purity](plans/trust.md#purity).
5. **The workflow for a data repository** (Claude). `AGENTS.md` describes planning and applying by hand, and no workflow has done it on GitHub. Needs `gse ledger`. Finished when a page of the docs holds the workflow of [CI for a data repository](plans/operations.md#ci-for-a-data-repository), after it has run in a scratch data repository.
6. **`gse pending`** (Claude). A pending reference has no file, field or age in a plan. Finished with option C of [Pending references](plans/identity.md#pending-references).
7. **A summary for large plans** (Claude). `gse plan` prints one line per op, which is 30,499 lines for the load of 10,500 files. Finished with the two changes of [Large plans](plans/scale.md#large-plans).

## Lists, changing ids and edge properties

Each item waits for a repository that needs graphstage to do it. The data repository holds lists and data on relationships, and loads both with code of its own.

1. **List values and references from a list** (decide). A list in a data file is a `PARSE_ERROR`, and one field gives at most one edge. Whether a repository of data files and manifests holds fields with several values comes first. The records of the data repository do hold lists, and its sync hands them to graphstage inside snapshots, where lists already work. Finished with option A of [List values](plans/data-model.md#list-values), then option B of [References from a list](plans/data-model.md#references-from-a-list), or left until such a repository exists.

   Background:
   - **Data files and manifests** are graphstage's own input: one YAML or JSON file per node, a flat mapping of field names to single values, with manifests under `manifests/` that give the files their labels, keys and references. The rule against lists applies to this input only.
   - **A `PARSE_ERROR`** is the compile error for a data file that breaks the input rules. One such error leaves the plan with no ops until the file is corrected in a new commit.
   - **An `EdgeRule`** in a manifest says that a field holds the key of another node. It reads the field as one key, which is why several authors need `author_1` to `author_5` today.
   - **Snapshots.** A program can build the graphs of two commits itself and call `diff_snapshots` for the ops between them, with no data files or manifests. A snapshot may hold flat lists already, and the data repository's sync works this way.
   - **The workarounds today** are numbered fields with one rule each, one string with a separator, or a node per value. A numbered field past the last declared number gives no edge and no error.

   Options:
   1. **Not yet: keep lists out of data files.**
      - Pros: nothing to build, and the choices about empty lists, element order and repeated elements wait for data that can test them. The data repository's graph already loads list properties, and up to 1,043 edges from one record, through snapshots.
      - Cons: a manifest author with several authors per paper picks a cap for the numbered fields, and a field past the cap gives no edge and no error. Tags in one joined string cannot be matched per element in a query without splitting the string, and a node per value costs a file, a node and a relationship for each value. A list written by habit stops the whole commit.
   2. **Lists as property values only** (option A of List values): a flat list of one type becomes a list property in Neo4j.
      - Pros: a query can test `tags: [a, b]` with `IN`, and the ops, plan files and storage for lists are already built.
      - Cons: a few days, with two choices first: whether `tags: []` is stored, and whether the order of elements is data. A list of references still gives no edges.
   3. **Lists as values, then each element of a declared list as a reference** (option A, then option B of References from a list).
      - Pros: `authors: [person-a, person-b]` under one rule gives one edge per element with no cap, and a misspelt element is reported by name.
      - Cons: a few days and then a day more, for work that the data repository's graph would not call. Data on each link still needs a node per relationship.

   Recommended: option 1, because the data repository's graph passes its lists through snapshots, and no repository of data files exists to settle the open choices.
2. **Re-keying** (decide). A changed key compiles as one node deleted and another created, which loses what other writers put on the node. Whether ids change in the source data, and whether anything writes data to the database that cannot be computed again, come first. In the data repository a pull request cannot change an id, and the one other writer computes its data again after each merge. Finished with the `RekeyNode` op of [Changing a key](plans/identity.md#changing-a-key) for an edited id, with a change of identity rule still refused, or left until ids change.

   Background:
   - **A key** is the text that identifies a node, taken from the `id` field of its data file or from the file's path. graphstage matches the nodes of two commits by key alone, so a changed key looks like one node gone and another arrived.
   - **`RekeyNode`** is a planned op that renames a node in place with `SET n._key = $new`, so that the node keeps its properties and its relationships.
   - **Snapshots.** The data repository's sync builds the graphs of two commits itself and calls `diff_snapshots` for the ops between them, so graphstage sees no data files, paths or manifests there.
   - **What no option changes.** Files that name the old id are edited in the same commit, or the plan is refused. A manifest edit that changes the keys of a whole dataset stays refused and needs a rebuild of the database.
   - **Other writers** are programs besides graphstage that write to the same database. A property they put on a managed node goes when the node is deleted, and a relationship they attach makes the delete fail, and the apply with it. In the data repository the derive pass is such a writer.
   - **The trigger** is the rule by which the compiler takes a changed key for one node renamed, where it could also be one entity removed and another added. A wrong guess renames the wrong node.
   - **Ids in the data repository** are built from names and addresses, such as `org:<slug of the name>`. The id change that its design expects is two look-alike organizations folded into one existing id, which `RekeyNode` does not cover.

   Options:
   1. **Not yet: keep delete and create.**
      - Pros: nothing to build, and no rename can land on the wrong node. It fits the data repository as it stands.
      - Cons: properties and labels that another program put on the old node are gone after the apply, and a relationship it attached fails the apply. A corrected typing mistake in an id is a delete and a create, with only a `REIDENTIFICATION` warning in the plan.
   2. **`RekeyNode`, switched on per manifest** (option A of the plan page): `on_rekey = "rename"` on a manifest treats a file whose own edit changed its key as a rename.
      - Pros: by design the node keeps what other writers put on it, with the database tests for that still to write, and plans get smaller: 1,000 ops against 6,000 for 1,000 renamed nodes with two edges each, by the plan page's measurement.
      - Cons: a few days to a week or more. The trigger goes by file path, so a file that is moved and re-keyed in one commit is missed, and a file reused for another entity renames the old node onto it. Swaps and chains of keys stay open. It does nothing for the data repository's sync, which gives graphstage no paths or manifests.
   3. **`RekeyNode` with pairs of old and new key that the caller passes to `diff_snapshots`.**
      - Pros: it reaches the data repository's graph, and the caller names each rename, so none rests on a guess.
      - Cons: a few days in graphstage, plus work in the data repository: a source for the pairs, and its own apply code, which stops at an op it does not know. It gains nothing there today, because everything that the derive pass writes is computed again. A repository of data files and manifests gets nothing until a trigger is built.
   4. **Refuse an edited id**: `on_rekey = "refuse"` on a manifest turns an edit of the identity field into a compile error. It can stand alone or beside option 2 or 3.
      - Pros: under a day, and a corrected typing mistake in an id can no longer delete a node.
      - Cons: an id that was wrong can be corrected only by deleting the file and adding another. The data repository uses no manifests, and its own checks already stop a pull request from changing an id.

   Recommended: option 1, because in the data repository a pull request cannot change an id and the other writer computes its data again.
3. **Edge properties** (decide). An edge has no properties, so with data files and manifests the data of a relationship is a node per relationship and a second hop in queries. The data repository needs the source of every relationship and already writes it, with statements of its own beside graphstage's. The choice is whether graphstage takes that work over, and for which kind of user. Finished with options B and C of [Edge properties](plans/data-model.md#edge-properties), with the snapshot part alone, or left while the data repository's own layer carries the properties.

   Background:
   - **An edge** in graphstage is a source key, a relationship type and a target key, with no properties.
   - **A node per relationship** is the workaround with data files: the link gets a file of its own, such as `memberships/alice-analytics.yaml` with `person`, `team` and `role`. A query from a person to a team then crosses two relationships.
   - **Snapshots.** The data repository's sync builds the graphs of two commits itself and calls `diff_snapshots` for the ops between them, with no data files or manifests. Edge properties would have to live in the snapshot to reach it.
   - **The data repository's own edge layer.** Its sync compares relationship properties itself, keeps them in a section of its own in the plan, and writes them with its own statements after graphstage's.
   - **The marker.** graphstage creates an edge with a `MERGE` on the bare pattern, so a relationship of the same type that another program wrote between the same two nodes is taken for its own, and a write of properties after that `MERGE` would overwrite the other program's. The plan page's answer is a property such as `_staged: true` on each relationship that graphstage manages. The data repository's derive pass, a second program that writes to the same database, can write a relationship of the same type between the same two nodes as an edge of the sync.

   Options:
   1. **Not yet: edges stay bare** (option A of the plan page), and the data repository keeps its own layer.
      - Pros: the plan format, the statements and loaded graphs stay as they are. The data repository already has properties on its relationships, through a layer with tests of its own.
      - Cons: with data files each link that carries data costs one more file and node, and a second hop in queries. The data repository keeps code that graphstage could own, and graphstage's printed plan does not show its relationship properties.
   2. **Edge properties in snapshots, ops and statements**, with no manifest syntax yet. A snapshot holds properties per edge, `CreateEdge` carries them, and a new op updates them.
      - Pros: the data repository's sync could hand its relationship properties to graphstage and drop its own comparison and statements, and plans would show them. Options B and C need this part in any case.
      - Cons: a few days, and a week or more with the marker, which the data repository cannot skip because of its derive pass. It takes work there as well: its pin of graphstage moves, and its snapshots, cache, apply and verify change shape. The marker changes the statement text of every plan, and each loaded graph is marked once or rebuilt. The layer it replaces works today.
   3. **Edge properties declared in manifests** (options B and C), on top of option 2. `EdgeRule`, the line of a manifest that makes a field a reference, takes `props={"since": "team_since"}` to copy fields of the file onto the edge, and a reference may be written as a mapping, `manager: {to: people/a.yaml, since: 2024}`.
      - Pros: a manifest author gets a relationship that carries data in one hop, with no file per link.
      - Cons: the most work of the three, and no repository of data files exists to use the syntax.

   Recommended: option 1, because the relationship data that the owner needs is already on the relationships, through the data repository's own layer.

## Unattended compiles, a slow cold plan and Neptune

Each item waits for a change in how graphstage is used.

1. **A time limit and an allow-list for compiling** (decide). A compile has no time limit and runs every manifest of the commit with the privileges of whoever compiles. Two questions come first: whether a job will compile with nobody watching, which options 1 and 2 are for, and whether a process that can read a credential will compile manifests that the owner did not read, which options 3 and 4 are for. Neither happens today: the owner is the only commit author, the data repository runs no manifest code, and no workflow compiles. An agent that writes manifests and runs `gse` in one session already has the access that its manifests get, so that case calls for none of the options. Finished with a time limit on the workflow's steps alone, or with those of options E, D and F of [Manifest code](plans/trust.md#manifest-code) that are chosen.

   Background:
   - **A manifest** is a Python class in a file under `manifests/` of a data repository that says which data files become nodes. `gse` runs the file as ordinary Python with the privileges of whoever runs the command, so it can read files and environment variables and open sockets.
   - **A compile** is the step in which `gse` runs a commit's manifests over its data files. `gse plan` compiles two commits. `gse apply --init` and `check_graph.py`, the check script of `AGENTS.md`, compile after they have read the database password.
   - **An unattended compile** is one that a job starts with nobody watching, such as a CI workflow that plans each pull request. A compile that hangs there runs until the job's own limit.
   - **The rule about credentials**, an item of "The first real graph", will have the docs say that a compile runs only where the compiling user can read no credential. Nothing enforces it, and the procedure of `AGENTS.md` keeps `.env` in the folder where `gse plan` runs.
   - **The planned workflow for a data repository** compiles only in jobs that hold no secret, so a manifest from a pull request finds no credential there.

   Options:
   1. **Build nothing, and give the workflow's compiling steps a time limit**, such as `timeout-minutes` on GitHub, as part of "The workflow for a data repository".
      - Pros: nothing to build or keep, and a hung compile in CI ends as a failed job for one line in the workflow.
      - Cons: on a laptop an endless loop still holds `gse plan` until Ctrl-C, the failed job gives no hint that a manifest was running, and the rule about credentials stays unenforced.
   2. **A time limit through a child process** (option E): `gse plan --timeout` runs the compile in a second process and ends it at a limit on wall-clock or CPU time.
      - Pros: a hung compile ends within the limit on every machine, as an error from `gse`.
      - Cons: a few days. It stops accidents only, because the child runs as the same user. The default limit has to grow with the repository, and `gse apply --init` and `check_graph.py` compile outside it.
   3. **An allow-list of manifest files** (option D): the loader runs a manifest file only when its git blob id is in a list kept outside the commit, and `gse trust <ref>` adds the files of a commit after someone has read them. It can be built alone or beside option 1 or 2.
      - Pros: a manifest file that nobody approved never runs, on any platform and for every way of starting a compile. Commits that change only data need no new approval.
      - Cons: under a day to a few days. Every manifest edit needs a `gse trust` step, the owner's own included. Where the list lives is open, and a list that a pull request or the compiling agent can edit protects nothing. An approved manifest still runs with full privileges, and the list adds no time limit.
   4. **A container that only compiles** (option F): a Compose service with no network, a read-only root and no `.env`. It can be built alone as well, where Docker is at hand wherever plans are made.
      - Pros: it limits what any manifest can read or reach, whether or not someone read it, with no approval step, and Docker's limits on CPU and memory apply.
      - Cons: under a day to a few days, and a service to keep working. It takes Docker for every plan, and nothing makes anyone use it, since `gse plan` on the host still runs any manifest. A manifest that nobody read still decides what the plan says, so the plan has to be read before it is applied.

   Recommended: option 1, because nothing compiles unattended today, and a limit on the step ends a hung compile without code.
2. **A process pool for the cold parse** (decide). A plan parses every matched file of both commits, and graphstage reads YAML with PyYAML's reader written in Python: about 30 s for one pass over 10,000 files of 3.4 kB. A `.json` file goes through Python's C reader and parses about a hundred times faster. The data repository reads its records with a reader of its own and does not pay this cost. Whether a repository of YAML files will be planned with `gse plan`, and how long a cold plan may take, come first. A repository whose files a script writes leads to option 2. Where large YAML files have to stay, a minute or two needs only the parse cache, seconds on a laptop point to option 3, and seconds in CI point to option 4 or 5. Needs the parse cache, and the time of a cold `gse plan` over a real repository of data files. Finished with option A of [Cold parse](plans/scale.md#cold-parse), and then the cache on disk, or with what the chosen option names.

   Background:
   - **A cold plan** is a `gse plan` in a process that remembers nothing from an earlier run. Every run is cold today, and so is every CI job.
   - **The parser** for `.yaml` files, PyYAML's reader written in Python, costs about one microsecond per byte and makes up about 85% of the time of a plan.
   - **The parse cache** is a planned table inside one `gse` process that parses a file which is the same in both commits once. It belongs to "Rule queries and the parse cache" and halves the parsing of a plan.
   - **The data repository's records** are 31,466 YAML files of 2 kB on average, 63.9 MB in all. One pass of graphstage's YAML reader over them would take about a minute. Its sync reads them with libyaml, the C parser of option 5, and keeps a cache of its own.

   Options:
   1. **Build nothing for the cold parse** (option D of Cold parse). The parse cache of "Rule queries and the parse cache" still halves a plan's parsing.
      - Pros: nothing to build, and one parser on every machine.
      - Cons: a cold run over YAML files still pays about 30 s a pass for 10,000 files of 3.4 kB.
   2. **Write large data files as JSON**, and say so in `AGENTS.md`.
      - Pros: graphstage's reader took 0.019 ms for a JSON file of 3.6 kB, against 2.6 ms for the same fields as YAML. The gain holds cold and on any number of cores, and JSON avoids YAML's reading of unquoted text as booleans and dates.
      - Cons: JSON is less pleasant to write and review by hand, and holds no comments. A repository that already holds YAML files needs a commit that renames them.
   3. **A process pool with the same parser** (option A): worker processes each parse a share of the files.
      - Pros: the same files are accepted, with the same error text. 10,000 small files went from 1.63 s to 0.4 s on 8 workers.
      - Cons: a few days, after the parse cache. The gain follows the number of cores, and CI runners have two to four. The measurements used files of 125 bytes.
   4. **A cache on disk** (option C of Parse each file once), before the pool or in its place: parsed results are saved under `.git` for the next run.
      - Pros: a warm one-file plan over 10,000 files took 0.28 s, on any number of cores.
      - Cons: a few days. The first run on a machine is as slow as today, a wrong cache file gives a wrong plan, and a CI checkout has a new `.git`, so CI gains only when it restores the file.
   5. **libyaml as the parser** (option B): PyYAML's reader written in C.
      - Pros: 7 to 9 times faster per file, cold or warm, on any number of cores.
      - Cons: under a day to write, and a week or more to set every expected error text again, because around tabs and byte order marks it accepts and refuses other files than the Python reader and words errors differently. libyaml becomes a hard requirement.

   Recommended: option 1, because no repository of the owner's goes through graphstage's parser today.
3. **A probe of Amazon Neptune** (decide). Every statement is tested against Neo4j 5, and nothing has run on Neptune. Whether Neptune is a target comes first. The data repository's choice of a graph on AWS is open between a Neo4j that its network can reach and Neptune, and its Terraform can create a Neptune cluster. Finished with option C of [Amazon Neptune](plans/history-and-backends.md#amazon-neptune), whose report decides on a dialect layer, or with the two guards of options A and B when Neptune is no target.

   Background:
   - **Amazon Neptune** is the managed graph database of AWS. It accepts openCypher, the open part of Neo4j's query language, over Bolt, which is Neo4j's wire protocol. By AWS's documentation its only uniqueness rule is the id of a node or an edge, and its Bolt server speaks versions 1 to 4.0.
   - **The uniqueness constraint.** A first load creates a constraint that no two managed nodes share a key, and graphstage's `MERGE` statements rely on it. Neptune has no such statement, so uniqueness there would rest on Neptune's own node id, which changes how every statement finds a node.
   - **The ledger** is one node in the database that records which commit the graph was built from. Every apply writes to it first to take its lock, so that two applies cannot both go through. Whether a write makes a second transaction wait on Neptune in the same way is untested.
   - **The driver.** Version 6.4.1 of the `neo4j` package offers Bolt 5.0 to 5.8, 4.2 to 4.4 and 3.0, so 3.0 is the only version it shares with Neptune on paper, and nobody has tried the connection.
   - **The data repository's share.** It takes its statements from graphstage's `emit_op` and sends them with its own apply and ledger code, so support for Neptune needs matching work there.

   Options:
   1. **Stay on Neo4j and close the probe**, with two small guards that have no item yet: `gse apply` reads the server's name and stops when it is not Neo4j (option A), and a test parses every emitted statement with the published openCypher grammar (option B). The data repository applies with code of its own and would need a server check of its own.
      - Pros: no AWS cost, and no second database to keep the tests passing on. The data repository needs an address and a password for a Neo4j, and no code change.
      - Cons: the data repository's graph on AWS has to be a Neo4j that the owner runs or rents. A later change of mind starts from the plan page's table of differences between Neptune and Neo4j, which no run has checked.
   2. **Probe Neptune, then decide from the report** (option C). A script sends each statement that graphstage emits to a real cluster and reports what is accepted.
      - Pros: about a day of writing turns the plan page's table into facts, and its first result is decisive: whether the 6.x driver connects at all. The data repository's Terraform creates a cluster with one setting, at roughly 70 US dollars a month.
      - Cons: the cluster sits in private subnets, so the probe has to run inside that network, and it costs money while it stands. A good report still leaves a week or more of work before anything runs on Neptune.
   3. **Commit to Neptune: the probe, then a dialect layer** (option D), in both repositories. The layer writes each statement in the form that a given database accepts.
      - Pros: the data repository's graph can live in a managed AWS service inside its own network.
      - Cons: a week or more in graphstage plus matching work in the data repository, and every statement and database test gets a second database to keep passing. The probe can still show that the driver cannot connect over Bolt, which leaves Neptune's HTTPS interface (option E): a further week or more, after "Batched apply with row counts".

   Recommended: option 1, because both repositories write and test their statements for Neo4j, and Neptune costs a week or more even after a good report.

## Done recently

- 2026-12-21: Release 0.2.1. A changeset with two ops that the phases run wrongly is refused, a first load keeps an index of the user's that has the name of a constraint, a refused statement leaves no thread of a shared driver waiting, a manifest class that belongs to another manifest module is an error, and `gse --version` prints the version.
- 2026-12-21: Release 0.2.0, with the fixes for the issues that a consuming agent filed (pull request #24).
