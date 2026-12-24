# Plans

What graphstage lacks, the ways to build each part, and a recommendation for each.

| File | Covers |
|---|---|
| [complete-use.md](complete-use.md) | What the data repository needs to load its graph with manifests and `gse`: the first example, the releases, what is shown, and the open decisions |
| [sources.md](sources.md) | The `GraphRules` declaration, folder nodes, nesting, unclaimed data files, the reader |
| [projection.md](projection.md) | `project`, labels, relationships with properties, pending references, problems in one run |
| [shared-database.md](shared-database.md) | The lookup, ownership beside other writers, making way, the statements |
| [stubs.md](stubs.md) | The larger form of a shared database: stubs, take-over and release |
| [engine.md](engine.md) | One engine, the store, rules per side, plan format 2 |
| [loading.md](loading.md) | Batches, loads in several transactions, check and repair, the commands |
| [operations.md](operations.md) | Reading the ledger, a first load as a plan file, checking the database, settings, CI |
| [trust.md](trust.md) | Manifest code, purity, plan files |
| [data-model.md](data-model.md) | List values, unquoted YAML, references from a list, edge properties |
| [identity.md](identity.md) | Changing a key, pending references |
| [scale.md](scale.md) | Rule queries, the parse cache, batched apply, large plans |
| [history-and-backends.md](history-and-backends.md) | Merges and rollbacks, Amazon Neptune |

Each feature has the same parts: what the code does today, the options with their sizes, the recommended one, its steps by file, and the questions that only the owner of the graph can answer.

## Terms

| Term | Meaning |
|---|---|
| S, M, L | Under a day, a few days, a week or more |
| The invariant | Applying the plan of a range to the graph of its first commit gives the graph that compiling its last commit gives: `apply_changeset(prev, compile_delta(...)) == materialize(repo, new)`. The compiler's tests rest on it |
| A prototype kept the invariant | Randomized tests of that equation passed on a throwaway branch |

## Complete use by the data repository

The data repository holds dates, nested values and lists of relationships with properties, and shares its database with another writer, so it loads its graph with code of its own. [complete-use.md](complete-use.md) is the design that lets manifests and `gse` do all of it, in fifteen steps and two releases. A repository gets the new rules by declaring one `GraphRules` class, and without the class it compiles as in 0.2.2, apart from six fixes that reach every repository.

| Step | Work | Size | Written up in | Release |
|---|---|---|---|---|
| 1 | `GraphRules`, the loader's checks, `labels`, `abstract=True`, gates, and the error for a commit with data files and no manifest | M | [How it arrives](sources.md#how-it-arrives), [Labels and base classes](projection.md#labels-and-base-classes) | First |
| 2 | The reader | M | [The reader](sources.md#the-reader) | First |
| 3 | `project`, problems in one run, one message per mistake | L | [`project` and the node builder](projection.md#project-and-the-node-builder), [Problems in one run](projection.md#problems-in-one-run), [One mistake, one message](sources.md#one-mistake-one-message), [What a plan says about names](projection.md#what-a-plan-says-about-names) | First |
| 4 | Relationship properties, references from lists, pending references as data, plan format 2 with its apply in a graph without a lookup, the compiler as a call, and five fixes for every repository | L | [Relationships](projection.md#relationships), [Pending references](projection.md#pending-references), [Plan format 2](engine.md#plan-format-2), [Compile as a call](engine.md#compile-as-a-call), [Rules and the compile version](engine.md#rules-and-the-compile-version), [Upgrading from 0.2.2](complete-use.md#upgrading-from-022) | First |
| 5 | Folder sources, parts, unclaimed files, the smaller checks | M | [Folder nodes](sources.md#folder-nodes), [Unclaimed data files](sources.md#unclaimed-data-files), [Smaller checks](sources.md#smaller-checks) | First |
| 6 | Parent edges and nesting | M | [Nesting](sources.md#nesting) | First |
| 7 | `gse check`, `gse ledger` and `gse clear` for a graph without a lookup, and `gse show` | S to M | [Check and repair](loading.md#check-and-repair), [Clear and rebuild](loading.md#clear-and-rebuild), [`gse show`](projection.md#gse-show) | First |
| 8 | The move | L | [One engine](engine.md#one-engine), [Comparing two trees](engine.md#comparing-two-trees) | Second |
| 9 | The shared database | L | [The lookup](shared-database.md#the-lookup), [Ownership](shared-database.md#ownership), [Making way](shared-database.md#making-way), [The statements](shared-database.md#the-statements), [Foreign relationships](shared-database.md#foreign-relationships) | Second |
| 10 | Loads in several transactions, the plan from the graph, and the first load as a plan file | L | [Batches](loading.md#batches), [Loads in several transactions](loading.md#loads-in-several-transactions), [Failures](loading.md#failures), [Loading in one call](loading.md#loading-in-one-call), [Check and repair](loading.md#check-and-repair) | Second |
| 11 | The check beside other writers, and `gse load` | M | [Check and repair](loading.md#check-and-repair), [Commands](loading.md#commands) | Second |
| 12 | The store | M to L | [The store and memory](engine.md#the-store-and-memory) | With the second, or next |
| 13 | The guides, the reference, the release notes | M | [Upgrading from 0.2.2](complete-use.md#upgrading-from-022) | With each |
| 14 | Stubs, take-over and release | L | [stubs.md](stubs.md) | Waits for a user |
| 15 | The engine in place of the two compilers, once it equals them on the test suite, the golden plans and random commits | M to L | [One engine](engine.md#one-engine) | When the test passes |

These steps take in rows of the order that follows. `gse ledger`, `gse plan --init`, `--database` and `gse check` serve every repository, and the other rows serve a repository that declares `GraphRules`:

| Row | Part | Taken in by |
|---|---|---|
| `gse ledger`, `gse plan --init`, `--database` | 1 | The check of the first release (`gse ledger`), the apply of plan format 2 (`--database`), and the loads in several transactions (`gse plan --init`) |
| The check for the uniqueness constraint before an apply | 1 | The loads in several transactions, for a graph with a declared lookup |
| The read-back rule for unquoted keys and references | 1 | The reader |
| Rule queries and the parse cache | 2 | The move and the store |
| Batched apply with row counts | 2 | The loads in several transactions, for a graph with a declared lookup |
| `gse check` | 2 | The check of the first release, and the check beside other writers |
| List values, references from a list, edge properties | 3 | `project`, and relationship properties with references from lists |

## Order

### 1. Before the first real graph

Each item is size S and closes a way for a mistake to pass without an error.

| Work | Written up in |
|---|---|
| The tests in CI | [Tests in CI](operations.md#tests-in-ci) |
| `gse ledger`, `gse plan --init`, `--database` and the settings names | [Operations](operations.md) |
| The round-trip check of plan files, the applied file on the ledger, and the refusal of an unknown op field | [Plan files](trust.md#plan-files), [smaller gaps of the data model](data-model.md#smaller-gaps) |
| The check for the uniqueness constraint before an apply | [Apply in batches](scale.md#apply-in-batches) |
| The read-back rule for unquoted keys and references | [Unquoted YAML values](data-model.md#unquoted-yaml-values) |
| New and carried pending references, with a status for CI | [Pending references](identity.md#pending-references) |
| The direction of a range and a limit on deletes | [History shapes](history-and-backends.md#history-shapes) |
| The rule about credentials | [Manifest code](trust.md#manifest-code) |
| File counts and sizes of the real repository | [Measure the real repository](scale.md#measure-the-real-repository) |

### 2. Once the graph is in regular use

| Work | Size | Written up in |
|---|---|---|
| Rule queries from the tree listing, and the parse cache | S to M | [Rule queries](scale.md#rule-queries), [Parse each file once](scale.md#parse-each-file-once) |
| Batched apply with row counts | M to L | [Apply in batches](scale.md#apply-in-batches) |
| `gse check` | M | [Checking the database](operations.md#checking-the-database) |
| `gse plan --verify` | S | [Purity](trust.md#purity) |
| The workflow for a data repository | S to write, M to prove | [CI for a data repository](operations.md#ci-for-a-data-repository) |
| `gse pending` | M | [Pending references](identity.md#pending-references) |
| A summary for large plans | S | [Large plans](scale.md#large-plans) |

### 3. When the data asks for it

| The data has | Work | Size |
|---|---|---|
| Lists, such as tags or several authors | [List values](data-model.md#list-values), then [references from a list](data-model.md#references-from-a-list) | M, then S |
| Ids that change | [Re-keying](identity.md#changing-a-key) with a `RekeyNode` op | M to L |
| Relationships whose data a query needs in one hop | [Edge properties](data-model.md#edge-properties) | M to L |

### 4. When the setting changes

| Change | Work | Size |
|---|---|---|
| Commits are compiled unattended, or other people write manifests | A time limit through a child process, and an allow-list or a container for compiling ([Manifest code](trust.md#manifest-code)) | M |
| A cold plan of the real repository takes too long | A process pool, then a cache on disk ([Cold parse](scale.md#cold-parse)) | M |
| Someone has a Neptune cluster and a use for it | A probe, then a dialect layer ([Amazon Neptune](history-and-backends.md#amazon-neptune)) | S, then L |

## Other orders

| Order | Fits when |
|---|---|
| Model first: list values and references from a list right after CI | The source holds lists, and numbered fields or a node per relationship would bend it |
| Scale first: the measurement, rule queries, the parse cache and batched apply right after CI | The repository holds more than about 10,000 files, or its first load takes minutes |

## Questions to answer first

| Question | Decides |
|---|---|
| Does anything else write to the database? | `RekeyNode` against delete and create, whether `gse check` is strict, and a marker on managed relationships |
| Do ids change in the source data? | Whether re-keying is needed, and what triggers it |
| Does the source hold lists, or data on relationships? | What moves up from part 3 |
| Who commits under `manifests/`, and does CI plan pull requests? | The trust options beyond the rule about credentials |
| How many files, how large, and how many in the largest folder? | The order inside [scale.md](scale.md) |
| Does more than one database follow one repository? | How long a rename list keeps its entries |
| Is Neptune a target? | Whether the probe is worth a cluster |
