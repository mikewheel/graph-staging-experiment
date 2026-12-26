# Scale

| Feature | Recommended | Size |
|---|---|---|
| [The store](#the-store) | A sqlite file that keeps what each record evaluated to between two processes | M |
| [The move](#the-move) | Carry the graph of one commit to the next through the changed files alone | L |
| [Several processes](#several-processes) | None until a first compile is what people wait for | M |
| [Large plans](#large-plans) | The short form of `gse load` for `gse plan` as well | S |
| [Not now](#not-now) | A saved graph, a cache of parsed files, a refresh of single datasets | |

## Today

A repository of 30,050 records, each a folder with two small files: 60,000 files and 89,998 relationships. Measured on an M1 Max laptop with Python 3.14.

| Step | Time | Peak memory |
|---|---|---|
| Compile a commit from nothing | 6.4 s | 338 MB |
| Compile the next commit in the same process, one record changed | 1.1 s | 412 MB |
| Compare the two graphs | 0.7 s | |
| `gse plan main~1 main`, one record changed | 8.3 s | |
| Plan from nothing, 120,048 ops | 1.5 s after the compile | |
| Write the plan file, 27.9 MB | 0.6 s | |
| Read it back | 2.3 s | 702 MB |

Where the time of a compile goes:

| Part | From nothing | Next commit, same process |
|---|---|---|
| List the tree and find the records | 0.5 s | 0.5 s |
| Read the files | 2.1 s | One file |
| Evaluate the rules | 3.3 s | One record |
| Resolve every reference and build the graph | 0.6 s | 0.5 s |

- `Compiler` keeps what each record evaluated to, under a signature of everything that the record's rules could see. A record that is the same in two commits is evaluated once in a process.
- Nothing is kept between two processes, so each `gse plan` evaluates the whole repository once.
- The second compile still lists the whole tree and resolves all references. Its cost grows with the repository, at about 35 µs a record.

### What the store and the move give

`gse plan main~1 main` at 30,050 records, one record changed. The figures with "about" are sums of the rates above and below, and the 0.003 s come from a trial version with 157,530 records.

| | In a new process | In a process that holds `main~1` |
|---|---|---|
| Today | 8.3 s | 1.8 s |
| The store | About 3.5 s | 1.8 s |
| The move | About 6.5 s | 0.003 s |
| Both | About 2 s | 0.003 s |

Every `gse` command is a new process. A service that keeps a `Compiler` between two loads is the other case.

## The store

A process that has just started evaluates every record, also those that an earlier run has evaluated. A store keeps the results in the git directory:

```
.git/graphstage/facts.sqlite

signature      facts
9f2c81...      {"key": "refuge-quillbrook", "labels": ["Refuge"], "props": {"name": "Quillbrook"}, ...}
41d07e...      {"key": "track-otter-loop", "labels": ["Track"], ...}
```

A signature covers the rules, the files of the record by blob id, the names in its folder, and the key and labels of its parent. An entry can therefore be missing, and is never out of date.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | Nothing | | Each process evaluates every record |
| B. One file for each commit | The evaluated records of a commit as one pickle | S | 1.9 s to change one entry of 136 MB. Two processes that write lose entries. Reading a pickle runs code, in a process that may hold the database password |
| C. A sqlite file with an entry for each record | `facts(signature, questions, answers, facts)`, with JSON values | M | A file system that cannot lock, such as a folder that Docker mounts from macOS into two containers |
| D. C, and the indexes of [the move](#the-move) beside it | The process loads only the indexes, and reads properties when it needs them | L, after the move | Little, up to a few hundred thousand records |

Measured for C with 162,532 entries, a file of 190 MB:

| Step | Time |
|---|---|
| Read 3 entries | Under 1 ms |
| Read 5,000 entries | 0.07 s |
| Read 157,530 entries by signature | 3.0 s, against 45 s for evaluating them |
| Write one changed entry | 0.04 ms |
| Two writers and a reader at once | 60,000 of 60,000 rows kept |

Memory for D: 540 bytes a record for the indexes, 103 MB for a process with 157,530 records and about 330 MB with 570,000.

### Recommended

C, then D for a repository whose graph no longer fits in memory.

| Part | Choice |
|---|---|
| Place | A folder in the git directory. `--cache <folder>` and `Compiler(repo, cache=...)` name another, for a job that restores it between runs |
| Name | One file for each format of the store and release of graphstage |
| Writing | `INSERT OR IGNORE` in batches of 1,000, with sqlite's write-ahead log |
| A damaged file | Put aside, and built again. A compile never fails because of the store |
| Growth | `gse prune <ref> ...` keeps the entries of the named commits |
| Trust | One entry in 256 is evaluated again and compared, which finds a rule that reads a clock or a file |

### Steps

1. `facts.py`: facts to JSON and back.
2. `store.py`: open, read, write, put aside, prune.
3. `compiler.py`: look in memory, then in the store, then evaluate.
4. `__main__.py`: `--cache`, `--no-cache` and `gse prune`.
5. Tests: plans are equal byte for byte with an empty store, a full one and none; a damaged file; two processes at once.

## The move

One field changes in one of 30,050 records:

```diff
 # refuges/quillbrook/refuge.yaml
 id: refuge-quillbrook
-name: Quillbrook
+name: Quillbrook Preserve
```

```
Phase 2 — set props / flip labels:
  ~ (refuge-quillbrook) set: name
```

The plan has one op. The compiler reaches it by listing 60,000 files, resolving 89,998 relationships and comparing two whole graphs. A move reads the changed file, evaluates one record, and leaves the rest alone.

### Options

| Option | What changes | A change of one record at 157,530 records | Size | Leaves open |
|---|---|---|---|---|
| A. As today | Nothing | About 9 s, from the rates above | | Every plan pays for the whole repository |
| B. Skip unchanged folders in the listing | The walk reuses the records of a folder whose tree id is the same | About 6 s | M | References and the comparison still cover everything |
| C. The move | The graph of a commit is held with indexes, and a changed path leads to the records and references it can reach | 0.003 s, measured on a trial version | L | A second path through the compiler, which has to equal the first one on every input |

### Recommended

C. The trial version equalled a compile from nothing in 326,376 random moves, after the cases below were in place.

**What is held.** The graph, and these indexes:

| Index | Answers |
|---|---|
| Key to records | Who has this key, and is it still unique |
| Key to referring records | Which references wait for this key, or lose it |
| Path to referring records | Which path references lead to this file |
| Folder to record | Which record is the parent of this path |
| Path to asking records | Who called `ctx.exists` or `ctx.children` about this path |

**How the changed paths are found.** Both trees are walked together, going down only where the ids of two folders differ. For four changed paths among 315,000 files, in a new process:

| Way | Time |
|---|---|
| Walk by ids | 0.002 s |
| `git diff-tree` | 0.2 s |
| The diff of libgit2 | 1.5 to 2 s |

**What is evaluated again.**

| Changed | Evaluated again |
|---|---|
| A file of a record | The record |
| A marker, added or removed | The folder, its files, and everything below down to the next record |
| The key or the labels of a record | The records directly below it, whose rules can read `ctx.parent` |
| A path that a rule asked about | The records that asked |
| The place of a record, when a rule read its path | The record |
| `manifests/` | Everything: the commit is compiled from nothing |

A failed move leaves the held graph as it was: the changes are made in a layer above it, and the layer is dropped.

**What it costs in the worst shapes.**

| Shape | Time |
|---|---|
| A property of one record in a folder of 5,483 | 0.012 s |
| The id of the record above 5,483 others | 0.22 s, for 5,484 evaluations |
| 5,000 changed records | 0.4 s, and 2 to 3 s with the first reading of their files |
| 206,500 folders directly in one folder | 0.44 s and 8 MB of git objects for each commit, since git writes the listing of a folder anew. With 256 folders in between it is 0.5 ms |

### Steps

1. `gitio.py`: the walk of two trees by ids.
2. `compiler.py`: the indexes, built once from `Compiled`, and `Compiler.plan` through a move when both sides have the same rules.
3. `sources.py`: finding the records of one folder in place of the whole tree.
4. `step.py`: the checks of a step from the old and new facts of the touched records.
5. Tests: every move over the random histories of `tests/support/commits.py` gives the graph, the errors and the warnings of a compile from nothing.
6. `SPEC.md`: what a change makes graphstage evaluate again.

## Several processes

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | One process evaluates everything | | |
| B. A pool of processes | Records are evaluated in waves by depth, since a record can ask for its parent's key and labels. Each worker loads the manifests | M | 2.9 times faster with 8 workers and 1.9 times with 4. CI runners have two to four |

### Recommended

A. With the store, a compile from nothing happens once for each change of the rules.

## Large plans

### Today

`gse plan` prints a line for each op: 120,070 lines for a first load of 30,050 records. `gse load` prints a short form of the same plan, with the first line, the counts, the warnings and the summary. The plan file has 232 bytes for each op, and `gse apply` holds it whole.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. The short form in `gse plan` | Above 1,000 ops `gse plan` prints what `gse load` prints, and `--print-plan` prints every op | S | |
| B. A plan file read line by line | The file already has one op on a line, so `gse apply` can send a batch and forget it | M | The checks over all ops of a plan need the keys in memory |

### Recommended

A. B when a plan of several million ops has to be applied from a small machine.

### Steps

1. `__main__.py`: one choice of form for `gse plan` and `gse load`.
2. Tests: the form on both sides of the limit, and `--print-plan`.

## Not now

| Feature | Gain | Why it waits |
|---|---|---|
| The whole graph of a commit in one saved file | 0.6 s at 30,050 records, once the store exists | A wrong file gives a plan with missing ops |
| A cache of parsed files | Up to 2.1 s of 6.4 s after an edit of a manifest | The store covers every other case |
| Evaluating only the datasets whose manifests changed | Most of a compile after an edit of a manifest | A module can reach any other through shared code, targets and `ctx.exists` |
