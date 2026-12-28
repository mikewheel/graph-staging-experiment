# Scale

| Feature | Recommended | Size |
|---|---|---|
| [The move](#the-move) | Carry the graph of one commit to the next through the changed files alone | L |
| [Several processes](#several-processes) | None until a first compile is what people wait for | M |
| [Not now](#not-now) | A saved graph, a cache of parsed files, a refresh of single datasets, a plan file read in parts | |

## Today

A repository of 30,050 records, each a folder with two small files: 60,000 files and 89,998 relationships. Measured on an M1 Max laptop with Python 3.14.

| Step | Time | Peak memory |
|---|---|---|
| Compile a commit from nothing | 6.8 s | 302 MB |
| Compile it from a full [cache](../SPEC.md#the-cache) of 21 MB | 2.3 s | 371 MB |
| Compile the next commit in the same process, one record changed | 1.1 s | 351 MB |
| Compare the two graphs | 0.3 s | |
| `gse plan main~1 main`, one record changed, with a full cache | 3.0 s | 433 MB |
| The same with an empty cache, which it fills | 8.9 s | 383 MB |
| The same with `--no-cache` | 7.4 s | 361 MB |
| Plan from nothing, 120,048 ops | 1.5 s after the compile | |
| Write the plan file, 27.9 MB | 0.6 s | |
| Read it back | 2.3 s | 702 MB |

Where the time of a compile goes:

| Part | From nothing | From a full cache | Next commit, same process |
|---|---|---|---|
| List the tree and find the records | 0.8 s | 0.8 s | 0.7 s |
| Read the files | 2.6 s | | One file |
| Evaluate the rules | 2.3 s | | One record |
| Evaluate a share of the records again, for `TWO_ANSWERS` | 0.7 s | | One record |
| Read what each record gave | | 1.0 s | |
| Resolve every reference and build the graph | 0.4 s | 0.5 s | 0.4 s |

- `Compiler` keeps what each record evaluated to, under a signature of everything that the record's rules could see. A record that is the same in two commits is evaluated once in a process.
- The cache keeps the same between two processes. A command evaluates the records that no earlier one has evaluated under the same rules.
- The second compile still lists the whole tree and resolves all references. Its cost grows with the repository, at about 35 µs a record.
- With 200,050 records of the same form, `gse plan` for one changed record takes 27 s and 2.6 GB with a full cache of 143 MB, and 53 s with `--no-cache`.

### What the move gives

`gse plan main~1 main` at 30,050 records, one record changed. The 2 s are the sum of the rates above, and the 0.003 s come from a trial version with 157,530 records.

| | In a new process with a full cache | In a process that holds `main~1` |
|---|---|---|
| Today | 3.0 s | 1.4 s |
| The move | About 2 s | 0.003 s |

Every `gse` command is a new process. A service that keeps a `Compiler` between two loads is the other case.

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
| A. As today | Nothing | About 7 s, from the rates above | | Every plan pays for the whole repository |
| B. Skip unchanged folders in the listing | The walk reuses the records of a folder whose tree id is the same | About 4 s | M | References and the comparison still cover everything |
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

**A new process.** It has to get the held graph first. Built from the cache, that takes a compile. With the indexes in a file beside the cache, a process loads 540 bytes for each record, takes 103 MB of memory with 157,530 records, and reads the properties that it needs from the cache. Size L, after the move.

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

A. With the cache, a compile from nothing happens once for each change of the rules.

## Not now

| Feature | Gain | Why it waits |
|---|---|---|
| The whole graph of a commit in one saved file | 0.6 s at 30,050 records | A wrong file gives a plan with missing ops |
| A cache of parsed files | Up to 2.6 s of 6.8 s after an edit of a manifest | The cache of what the records gave covers every other case |
| Evaluating only the datasets whose manifests changed | Most of a compile after an edit of a manifest | A module can reach any other through shared code, targets and `ctx.exists` |
| A plan file read line by line | Memory: `gse apply` holds the whole plan, 702 MB for 120,048 ops | The checks over all ops of a plan need the keys in memory, and no plan has several million ops |
