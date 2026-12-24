# Scale

| Feature | Recommended | Size |
|---|---|---|
| [Measure the real repository](#measure-the-real-repository) | File count, largest folder and file sizes decide the order of the rest | S |
| [Rule queries](#rule-queries) | Answer `exists()` and `children()` from the tree listing | S |
| [Parse each file once](#parse-each-file-once) | A cache keyed by blob id inside the process | S to M |
| [Apply in batches](#apply-in-batches) | `UNWIND` batches with a row count and a schema check | M to L |
| [Large plans](#large-plans) | A summary on screen, and the statements left out of the plan file | S |
| [Cold parse](#cold-parse) | A process pool with the same reader, once measurements ask for it | M |
| [Not now](#not-now) | Snapshot files, a reverse index, scoped refresh | |

## Today

Measured on an M1 Max laptop with Python 3.14 and Neo4j 5.26 in Docker, on files of about 125 bytes.

| Step | 2,100 files | 10,500 files |
|---|---|---|
| `gse plan` of the whole repository from an empty commit | 0.7 s | 3.3 s for 30,499 ops and a 14.9 MB plan file |
| `gse plan` of a change of 250 ops | | 4.4 s |
| `gse apply --init` | 7.3 s | 34.7 s |
| `gse apply` of 250 ops | | 0.44 s |

| Cost | Rate |
|---|---|
| Parsing | About 0.95 µs per byte in PyYAML's Python reader, which is 85% of a plan. A 125-byte file takes 0.16 ms and a 3.4 kB file 2.9 ms |
| Files parsed per plan | Every file of both commits, so 2N for a data change over N files. A manifest edit evaluates three trees |
| Apply | One statement per op, each awaited: about 1 ms per op on a local server, and one network round trip per op on a remote one |
| Transaction | One per plan. Its heap grows by about 4 kB per node of the synthetic shape. On Neo4j 5.26 the data repository measured what a node holds at the commit: 8.0 kB with 4 properties, 20.4 kB with 20, and 14 to 16 kB a node for its own load, relationships included |
| Memory | About 6 kB per file of 125 bytes. A prototype of [the engine](engine.md#the-store-and-memory) that holds every property in memory takes 14.8 kB for each further record of 2 kB |

## Measure the real repository

The data repository's records are 31,466 YAML files of 2 kB on average, 63.9 MB in all, and it estimates about 210,000 once its agents have run. [The store and memory](engine.md#the-store-and-memory) and [Loads in several transactions](loading.md#loads-in-several-transactions) have the measurements on that shape.

The measurements come from one synthetic shape. With its files of 125 bytes, the parse cache is the largest gain. With files of 2 to 3 kB the first parse of each file dominates, and the choice among a process pool, a cache on disk and libyaml becomes the main decision. Count the files, the entries of the largest folder and the file sizes of the real repository before fixing the order.

## Rule queries

For a repository that declares `GraphRules`, [One engine](engine.md#one-engine) keeps the answers of `exists()` and `children()` beside what each source compiles to, and asks again only the sources whose answers a commit can change.

### Today

`ctx.exists()` and `ctx.children()` read a folder's tree object from git on each call. libgit2 keeps a parsed tree only up to 4 kB, about 100 entries, so each query into a larger folder parses it again.

| Repository | One-file plan | Peak memory |
|---|---|---|
| 10,000 files in one folder | 3.4 s | 84 MB |
| The same with `ctx.exists()` in the predicate | 30.8 s | 89 MB |
| 2,001 files with `ctx.children()` in the predicate | 3.4 s | 331 MB |

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. Answer from the listing | `TreeView` already lists every path of the tree once. Build a child index per folder from it, with one shared tuple per folder | S | |
| B. Raise libgit2's tree cache limit | `pygit2.settings.cache_object_limit(ObjectType.TREE, 64 MiB)` at import | S | The setting is process-wide, and the memory of `children()` |

### Recommended

A, with a guard test that runs a rule query on a folder of more than 100 entries and counts tree reads.

## Parse each file once

For a repository that declares `GraphRules`, [The store and memory](engine.md#the-store-and-memory) takes this over: what a source compiles to is kept under a signature of everything it depends on, in memory and in a sqlite file on disk.

### Today

A parse is kept for the evaluation of one tree. A plan evaluates the starting commit and the target commit, so a one-file change over N files parses 2N+1 files, though all but one blob are the same object in both trees.

### Options

| Option | What changes | Gain at 10,000 files | Size | Leaves open |
|---|---|---|---|---|
| A. Cache by blob id inside the process | One dict shared by every tree a process evaluates, filled where the blob id is known to belong to the text | One-file plan 4.05 to 2.15 s, manifest-edit plan 6.11 to 2.35 s | S to M | The first parse of each file |
| B. Memo of tree evaluations | `_evaluate_tree` remembers its result per tree id, so a manifest-edit plan stops evaluating the starting commit twice | Manifest-edit plan 5.85 to 3.92 s | S | |
| C. The cache on disk | A file under the git directory, tagged with the graphstage, PyYAML and Python versions | Warm one-file plan 0.28 s | M | A plan becomes a function of the repository and the cache. A CI checkout has a new git directory, so the cache needs a directory that CI restores |
| D. Evaluation records on disk | Each file's facts and the tree queries it asked | 0.08 s better than C | M to L | It depends on rules being pure, which nothing enforces |

### Recommended

A and B. C when a warm plan must take under a second, and after CI compares plans with the cache on and off.

### Steps

1. `gitio.py`: `TreeView.blob_id(path)`.
2. `compile.py`: the cache in `_EdgeResolver._evaluate`, keyed by blob id and reader kind. Two call sites pair the text of one tree with another tree, so a cache keyed inside `FileContext` gives wrong warnings.
3. `FileContext.data()` returns a copy that a rule cannot write through.
4. The test harness computes the expected graph with the cache off.
5. Tests: plan bytes are equal with the cache on and off, warnings included; a one-file plan over N files parses at most N plus a small constant.

## Apply in batches

For a graph with a declared lookup ([The lookup](shared-database.md#the-lookup)), [Batches](loading.md#batches) and [Loads in several transactions](loading.md#loads-in-several-transactions) build options A and C, with the rows of one statement text brought together over a whole phase. A graph without a lookup keeps one statement an op in one transaction.

### Today

- Each op is one statement, sent and awaited, so a refusal names its op.
- A plan and the ledger step share one transaction.
- `apply_plan` does not check that the uniqueness constraint on `_key` exists. Without it a batched load of 5,000 nodes took 27.4 s against 0.4 s, and `MERGE` no longer guarantees one node per key.
- A statement that matches no node changes nothing and is not reported, so a database edited by hand applies cleanly.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. `UNWIND` batches at apply | The ordered ops are grouped by shape inside each phase and sent as `UNWIND $rows AS row ...` in batches of 1,000. The plan file stays as it is. 24,336 ops went from between 18.5 and 27.2 s to 0.58 s | M to L | One transaction per plan |
| B. Batches written into the plan file | The reviewed text is the sent text. Format 2, and every golden plan changes | M | The same |
| C. Several transactions | For a first load: the ledger is created with a `loading` mark, the chunks follow, and the last one sets `applied_ref` | M to L | Readers see part of the graph between chunks, and an interrupted load needs a way to resume |

Parts of A:

| Part | Choice |
|---|---|
| Naming the op that failed | Report the batch's shape, the server's message and its first and last key. `--batch-size 1` is today's path and names the op. A replay in a transaction that rolls back can follow |
| Row count | Each batch returns the number of rows it matched, compared with the rows sent. It reports the statement that matched nothing, which is the gap under drift today |
| Schema check | Before the transaction, `SHOW CONSTRAINTS` must list a uniqueness constraint on `:_Staged(_key)`, under the type name `UNIQUENESS`, `NODE_PROPERTY_UNIQUENESS` or `NODE_KEY`. `gse apply --ensure-schema` creates it |
| Labels | Create nodes with `:_Staged` in one shape, then one `SET n:Label` batch per label, so that the statement count follows the number of labels |
| Interrupts | The batched path stops between batches as the per-op path stops between ops |
| The `statements` section | `gse apply` never reads it. With batching it would differ from what is sent, so write it only on `gse plan --statements` |

### Recommended

A with the row count and the schema check. C only when a plan passes the server's transaction memory. A server with a 512 MB heap gives its transactions 358 MB together: measured there, 20,000 nodes of 20 properties were written in one transaction and 30,000 were refused, and 30,000 nodes of 8 properties were written.

### Steps

1. `emit.py`: `emit_batches(ordered, size)` returns the statement, the rows and the ops of each batch. A batch stays inside one phase.
2. `db.py`: the schema check, the batches with their row counts, and the stop check between batches.
3. `__main__.py`: `--batch-size` and `--ensure-schema`.
4. Tests: the text of each template and the cut at the batch size in `test_emit.py`; every test of `test_apply_neo4j.py` in both modes; a refusal in the middle of a batch; a deleted node reported by the row count; a database without the constraint.
5. `SPEC.md` §6 and §7, which promise one statement per op.

## Large plans

For a repository that declares `GraphRules`, a plan of [format 2](engine.md#plan-format-2) has no `statements` section and its counts as data. A first-load plan of the data repository's records is 438 bytes per op on disk.

### Today

`gse plan` prints one line per op and writes about 490 bytes per op: 30,499 lines and 14.9 MB for the load of 10,500 files. `AGENTS.md` tells an agent to redirect the output and read its last lines.

### Change

| Change | Effect |
|---|---|
| Above a number of ops, print counts per phase and label, with `--full` for every line | A first load prints a screen |
| Leave `statements` out of the plan file by default | A 24,336-op plan goes from 12.0 to 5.1 MB |

## Cold parse

For a repository that declares `GraphRules`, [The reader](sources.md#the-reader) is option B: libyaml with the checks of 0.2.2, which a prototype measured at 4.85 s of processor time for 31,466 records of 2 kB against 64.7 s for the reader of 0.2.2. A process pool on those records made a compile from nothing 2.9 times faster with 8 workers and 1.9 times with 4.

### Today

A process that starts with no cache parses every file once: 1.6 s for 10,000 files of 125 bytes, and at 0.95 µs per byte about 30 s for 10,000 files of 3.4 kB.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. A process pool | The same reader in several processes. The parse of 10,000 files went from 1.63 s to 0.4 s on 8 workers and 0.55 s on 4, and of 50,000 files from 7.83 to 1.2 s | M | The gain follows the core count, and CI runners have two to four |
| B. libyaml as the reader | `CSafeLoader`, 7 to 9 times faster per file. It accepts and refuses other files than the Python reader around tabs and byte order marks, words most errors differently, and becomes a hard requirement. The nesting and size limits live in the Python reader's event stream and need another home | S to write, L to re-baseline | |
| C. libyaml with a fallback to the Python reader | A guard decides per file which reader runs | | The guard that was tried accepted three kinds of text the Python reader refuses or reads differently, after 630,000 fuzz inputs had shown no difference. A commit would compile on one machine and fail on another |
| D. The parse cache alone | Nothing | | Cold runs |

### Recommended

D until the measurement of the real repository shows the cold parse on top, then A. A needs the cache of [parse each file once](#parse-each-file-once) to hand results to the evaluation.

## Not now

Each of these saves little once parses are cached, and each adds state that can be wrong.

| Feature | Ceiling of the gain | Cost |
|---|---|---|
| A snapshot file of the loaded graph | 0.06 s at 10,000 files, 0.5 s at 50,000 | A wrong file gives a plan with missing ops, which the ledger check passes |
| A reverse index of references | 0.6 s at 50,000 files | It has to select the same files as the full pass on every input, and needs evaluation records |
| Refresh only the datasets whose manifests changed | 1.5 s at 50,000 files | A manifest reaches other datasets through edge targets, shared identity and tree queries |

They become worth it near 250,000 files, or when 6 kB of memory per file is the limit.
