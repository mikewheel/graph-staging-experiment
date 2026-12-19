# tests — how we know it works

The suite's central trick: **almost nothing here says what the right answer
is.** Instead, the demo repository's files are the input, and two
independent computations — rebuilding the graph from scratch, and updating
it incrementally — must agree on the output, after every commit. That
agreement (we call the rebuild **the oracle**) replaces hand-written
expectations, so a bug in the compiler can't be quietly mirrored by a bug
in the test.

Run everything with `just test`. Four bands, selected by pytest markers:

| Files | Marker | What they establish |
|---|---|---|
| `test_diff_layer.py` | `diff` | **Facts about git**, not about our code: exactly which raw deltas each demo commit produces, what rename detection would change, and what git *cannot* see (a name edit, an identity edit, an edge repoint, and a label change all look like "one modified file" — everything that distinguishes them lives in file content, which is where the compiler's job begins). These pin the ground the design stands on. |
| `test_compiler_contract.py` | `compiler` | **The contract.** The oracle equation after every mainline commit, in both identity regimes, plus one test per demo behavior with its story in the docstring. The two F2 tests are strict expected-failures: v0 refuses mass re-identification on purpose, and these pin the intended future semantics so they demand attention the day someone implements it. |
| `test_input_discipline.py`, `test_ir_and_ordering.py`, `test_emit.py`, `test_plan_cli.py` | `compiler` | The edges the story has no room for: what counts as a data file and what's loudly refused; per-key exclusivity and the five-phase ordering; the exact Cypher templates; plan determinism, golden files, squash≡fold, and the CLI's exit codes. |
| `test_derived_views.py` | `compiler` | **The audit's legacy.** Each test here began as a confirmed way the incremental compiler could silently drift from the rebuild (targets re-keyed, gate labels lost, dangling `fail` references, rules leaking across shared labels). Every one is a plain oracle check on a small synthetic two-commit repo. See [ARCHITECTURE.md §10](../ARCHITECTURE.md). |
| `test_apply_neo4j.py`, `test_neo4j_connectivity.py` | `neo4j` | The same promises **against a real database**: cold start equals rebuild, the incremental chain equals wipe-and-rebuild after every commit, stale and broken plans are refused with full rollback, and foreign data is respected in both directions. These *wipe the configured database* and skip politely when none is reachable. |

Hand-written expectations are allowed in exactly three places, by design:
the *wording* of errors and warnings, the Cypher *text* (unit templates plus
the golden plans), and three direct spot-checks (A1, C1, D1) that keep the
oracle from only ever agreeing with itself.

## The support machinery (`support/`)

- **`fixture_repo.py` — the demo repository, as code.** Every commit is
  declared as a complete file-tree snapshot; git derives the diffs, exactly
  as it will for real data. Fixed author and timestamps make every rebuild
  byte-identical — same SHAs on any machine, pinned by a test — which is
  why the documentation can quote real output. A knob builds the second
  identity-regime variant, which differs in exactly one file.
- **`compiler_harness.py`** — the measuring rig: fold the per-commit
  changesets along the demo history (`state_at`, `changeset_at`,
  `oracle_at`), compare changesets order-independently (`as_bag`), and
  build small synthetic repos (`mini_repo`) for cases the story doesn't
  cover.
- **`graph_snapshot.py`** — reads an entire Neo4j graph into one comparable
  value; the measuring instrument for the database-level oracle.
- **`neo4j_env.py`** — thin shim over the library's settings resolution,
  pointed at the repo's `.env`.

## Golden files (`golden/`)

Complete serialized plans — operations in execution order, annotations, and
the emitted Cypher — for selected demo commits plus a cold start. They are
regenerated only by `python tools/regen_goldens.py`; regenerating is a
reviewed act, like editing the fixture. On an unchanged compiler the script
is a no-op, because both the fixture and the serialization are
deterministic.

## Conventions for new tests

- Don't hand-write an expected graph; assert oracle equality, or extend the
  demo story / build a `mini_repo`.
- Compare changesets with `as_bag` unless the test is *about* ordering.
- New demo commits go at the end of the plan in `fixture_repo.py`, so
  existing SHAs survive; if pinned SHAs must change, update them and the
  quoted outputs in the docs deliberately, in the same commit, and say so.
