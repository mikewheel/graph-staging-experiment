# Trust

| Feature | Recommended | Size |
|---|---|---|
| [Manifest code](#manifest-code) | Keep credentials away from every process that compiles, then a time limit | S, then M |
| [Purity](#purity) | `gse plan --verify` checks the invariant on the range being planned | S |
| [Plan files](#plan-files) | A round-trip check at load, and a record of the applied file on the ledger | S |
| [The import check](#the-import-check) | Catch a module loaded through `importlib` | S |

## Manifest code

For a repository that declares `GraphRules`, a rule gets no `ctx.tree` ([Folder nodes](sources.md#folder-nodes)), and `rules_from` compiles a branch under the manifests of another commit ([Rules and the compile version](engine.md#rules-and-the-compile-version)). `gse check`, which serves every repository, and `gse load` compile in the process that connects ([Check and repair](loading.md#check-and-repair)).

### Today

- A manifest module runs with `exec` in the compiler's process, with the full builtins. It can read the environment and files, open sockets and start processes as the user who compiles.
- A manifest can leak what it reads without a network: a label built from an environment variable arrives in `plan.json`.
- `gse apply --init` reads the database settings before it compiles, so manifest code runs in a process that holds the password.
- A compile has no time limit. A predicate with an endless loop holds `gse plan` until Ctrl-C.
- `ctx.tree` is the compiler's tree view, and `ctx.tree.repo` is the repository with its other commits and its working directory.
- The dev container mounts the repository for writing, loads `.env` and reaches the host's network, so it does not isolate a manifest.
- The docs give the rule: compile only repositories whose manifests you wrote or trust.

The author of a manifest and the person who compiles it differ when CI plans a pull request, when an old commit is compiled again, and when several people commit to one repository.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. A rule about credentials | The docs say where a compile may run: where the compiling user can read no credential, which covers the environment, `.env` in the working directory and the home directory | S | Nothing enforces it |
| B. [First load as a plan file](operations.md#first-load-as-a-plan-file) | No command runs manifest code and then connects to a database | S | A manifest still reads what the user can read |
| C. A narrow tree object | `FileContext` gets an object with `exists`, `children` and `read` in place of the tree view | S | A manifest can open the repository itself |
| D. An allow-list of manifest blobs | The compiler runs a `manifests/*.py` blob only when its git blob id is in a list kept outside the commit. `gse trust <ref>` adds the blobs of a commit after someone has read them | S to M | Where the list lives in CI |
| E. A child process | The compile runs in a child with a wall-clock limit and a CPU limit, and the parent prints the plan from the data it gets back. It costs about 0.1 s for each plan | M | A child of the same user reads the same files. macOS offers no memory limit. The limit has to grow with the repository |
| F. A container that only compiles | A compose service with no network, a read-only root and no `.env`, the repository mounted read-only, and a folder for `plan.json` | S to M | Docker for every plan |
| G. An OS sandbox | bubblewrap on Linux and `sandbox-exec` on macOS around the child | L | bubblewrap needs unprivileged user namespaces, which some distributions restrict, and Apple does not support the profile language |
| H. Rules as data | A rule file under `manifests/` in place of Python: path prefixes, field tests, `exists`, `children`, `and`, `or`, the identity and the edge rules. The predicates of the demo repository and of `AGENTS.md` fit. Such rules are pure by construction and run no code | L or more | A second rule engine to hold to the same invariant, and predicates that need real code |

### Recommended

- A, B and C now.
- E once commits are compiled unattended, for the time limit.
- D or F before compiling commits the operator did not read. D works on every platform and in CI.
- H if manifests from other authors become the normal case.

In CI, the workflow of [CI for a data repository](operations.md#ci-for-a-data-repository) runs manifest code only in jobs that hold no secret.

### Steps for A, C and E

1. `SPEC.md` §2.4, the Limits of `AGENTS.md` and `graphstage/README.md`: the rule about credentials.
2. `manifest.py`: the narrow tree object, which `same_answers` also uses.
3. A module that runs `build_plan` in a child and returns the plan as JSON or the error as text. `gse plan --timeout`, with a default that grows with the number of files.
4. Tests: an endless loop ends as an error within the limit, and the errors of `tests/test_plan_cli.py` keep their text and exit status through the child.

### Decide

- Who can land a commit under `manifests/`, and whether anyone compiles commits they did not read.
- Whether Windows is a target. The CPU limit is a Unix call.

## Purity

For a repository that declares `GraphRules`, [One engine](engine.md#one-engine) evaluates each source that a compile computes a second time, under a second load of the manifest modules, and one in 256 of the sources that it takes from its store. `gse check --fresh` compiles the commit again in a new process.

### Today

- A manifest has to give the same answers for the same commit. A predicate that reads the clock, the network or a file, or keeps a counter between calls, compiles one commit to different graphs.
- Nothing checks it, so an incremental plan and a rebuild can disagree, and the database then differs from its commit without any error.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `gse plan --verify` | Applies the plan to the starting graph in memory and compares the result with a fresh compile of the target, which is the invariant on the planned range. It costs one more compile of the target and catches state kept between calls | S | A predicate that reads the clock, when both compiles see the same time |
| B. Two clocks | Compiles one commit twice, under two fake clocks and random seeds, and compares | S | The network and files |
| C. A lint | Flags imports of `time`, `random`, `os`, `socket` and the like in `manifests/` | S | Easy to pass by accident or on purpose, and `os.path` is a fair import |
| D. Rules as data | Option H of [Manifest code](#manifest-code) | L or more | |

### Recommended

A, as a step of the data repository's CI, and B beside it.

### Steps

1. `plan.py`: `verify_plan(repo, plan)` builds the starting graph, applies the changeset with `apply_changeset` and compares with `materialize`.
2. `__main__.py`: `--verify` on `plan`, with a failure that names the first node or edge that differs.
3. `tools/` or a test helper: the compile under two fake clocks.
4. Tests: a manifest with a counter fails `--verify`, and a manifest that reads the clock fails the two-clock compile.

## Plan files

For a repository that declares `GraphRules`, a plan of [format 2](engine.md#plan-format-2) carries the rules id and the compile version of each side, and has no `statements` section.

### Today

- `gse apply plan.json` rebuilds the ops from the file, emits their statements again and runs them. It does not read the `statements` section.
- The file is tied to the database by `from_ref` alone. An edited plan whose `from_ref` equals the ledger applies what it says, and the ledger then names a commit the graph does not equal.
- A plan written by `gse plan` is canonical: reading it and writing it again gives the same bytes. That holds for the eight golden plans.
- The ledger records the applied commit. It holds no time, no previous commit and no trace of the plan.
- A plan names its format and not the compiler that wrote it. After an upgrade that changes what a commit compiles to, an incremental plan starts from a graph the new compiler would not have built.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. A round-trip check at load | `gse apply` refuses a file whose bytes differ from what the library writes for its content. No format change. It catches a hand edit and a damaged file | S | An edit made through the library, which is also the limit of a digest without a key |
| B. The applied file on the ledger | `gse plan` prints the SHA-256 of the file. `gse apply` stores it on the ledger node with the previous commit and the time, and `gse ledger` shows them | S | The last apply only |
| C. The compiler version | The plan and the ledger carry the graphstage version, and `gse apply` says when it changed since the last apply | S | Whether the change matters, which `gse check` answers |
| D. A history of applies | One `(:_StagingApply)` node per apply | M | It grows, and it lives in the database it describes |
| E. A digest inside the file | `plan_digest` in `plan.json` | M | A format change and every golden plan, for what A gives |
| F. Recompile at apply | `gse apply --verify --repo .` compiles the range again and wants the same bytes | M | Needs the repository at apply, and runs manifest code in the process that connects |
| G. A signature | The job that plans signs the file, and the job that applies verifies it | M | Worth it when the file passes through hands that could change it. An artifact inside one workflow run does not |

### Recommended

A, B and C.

### Steps

1. `plan.py`: the round-trip check in `plan_from_json`, with an error that says the file was changed after `gse plan` wrote it. A top-level key the reader does not know is allowed (`SPEC.md` §10), so the check writes it back as it was read.
2. `db.py`: the ledger write also sets the hash, the previous commit, the time and the version. The comparison helpers of the tests ignore the new properties.
3. `__main__.py`: `gse plan` prints the hash, and `gse apply` passes the hash of the bytes it read.
4. Tests: an edited value, an appended op and a reformatted file are refused, and the ledger holds the four properties after an apply.
5. `SPEC.md` §7 and §8.

### Decide

- Whether anyone edits a plan file by hand on purpose. The round-trip check ends that.
- Whether the last apply is enough of a record, or a history is wanted (D).

## The import check

### Today

- A manifest may not import a module from the working directory, because that module is not part of the commit being compiled. The check sits on the `import` statement.
- `importlib.import_module("helper")` loads such a module all the same.

### Change

After a manifest module has run, the loader refuses it when `sys.modules` gained a module whose file lies in the working directory. Size S.
