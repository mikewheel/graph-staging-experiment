# Plans

What graphstage lacks, the ways to build each part, and a recommendation for each.

| File | Covers |
|---|---|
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
