# tests — four kinds of truth

The suite is organized so that *what kind of claim a test makes* is always
visible. Run everything with `make test`; markers below select subsets.

## The suites

| File | Marker | What it pins |
|---|---|---|
| `test_diff_layer.py` | `diff` | **Green facts about git**: the DiffDeltas pygit2 reports for every fixture commit, what rename detection changes, what git *cannot* see, reproducible SHAs, the regime variants differing in exactly one blob. Nothing here tests our code. |
| `test_compiler_contract.py` | `compiler` | **The contract**: the oracle invariant per mainline commit in both identity regimes, and one test per fixture behavior, phases A–F. Docstrings are the contract; bodies are the proof. F2's target semantics are strict-xfail (v0 refuses, by ratified decision). |
| `test_input_discipline.py` | `compiler` | SPEC §1.3 boundaries on synthetic mini-repos: what is a candidate file, what is loudly refused (PARSE_ERROR, MANIFEST_LOAD_ERROR, DANGLING_REF, DUPLICATE_KEY), what is silently ignored, the loud framework defaults, label-gated resolution. |
| `test_ir_and_ordering.py` | `compiler` | SPEC §4/§5: exclusivity asserted over every fixture changeset, phase stratification, deterministic ordering under input shuffling. |
| `test_emit.py` | `compiler` | SPEC §6 templates as **exact hand-written text** (one of the three places goldens are licensed), backtick quoting of non-identifier names, DELETE-never-DETACH. |
| `test_derived_views.py` | `compiler` | The regression suite from the adversarial audit (2026-08-02): re-pointing on target rekey, edge drop on gate-label loss, DANGLING_REF for untouched sources, no rule leakage across shared labels, key swaps, emission of awkward-but-legal names. Each is a plain §8 oracle check on a synthetic two-commit repo. |
| `test_plan_cli.py` | `compiler` | Golden plan files, byte-determinism across independent rebuilds, plan.json round-trip, squash ≡ fold over incremental and manifest-touching ranges, `gse plan` exit codes. |
| `test_apply_neo4j.py` | `compiler neo4j` | SPEC §7 against a real database: cold start == materialize, the incremental chain == wipe-and-rebuild after every commit, CAS/stale/unappliable refusals with rollback, the foreign-data contract. **Wipes the configured database**; skips politely when none is reachable. |
| `test_neo4j_connectivity.py` | `neo4j` | The environment can reach the database at all. |

Two tests are expected to report **xfail** (strict): the F2 oracle row and the
F2 mass-rekey semantics. They start failing — demanding attention — the moment
someone implements real re-identification.

## Support code

- `support/fixture_repo.py` — **the commit stager**. Every test-case commit is
  declared here as a complete tree snapshot; git derives the deltas. Fixed
  author/timestamps make SHAs byte-reproducible (pinned in the green suite).
  The `people_identity` knob builds the two Phase-B regime variants.
- `support/compiler_harness.py` — the measuring rig: the cached per-commit
  fold along the fixture graph (`state_at` / `changeset_at` / `oracle_at`),
  order-independent op comparison (`as_bag`), and `mini_repo` for synthetic
  one-commit repos.
- `support/graph_snapshot.py` — reads a whole Neo4j graph into one comparable
  value; the measuring instrument for the database-level oracle.
- `support/neo4j_env.py` — thin shim over `graphstage.db` settings resolution,
  pointed at the repo's `.env`.

## Goldens

`golden/*.json` are full serialized plans (ops in phase order + annotations +
emitted Cypher) for selected fixture ranges and the A3 cold start. They are
regenerated **only** by `python tools/regen_goldens.py`; regeneration is a
reviewed act — read the diff, explain it in the commit message. Because
fixture builds are byte-reproducible, an unchanged compiler regenerates
identical files.

## Conventions

- Never hand-write an expected graph. The fixture files plus
  `materialize` are the arbiter; hand-written goldens exist only for
  error/warning content, Cypher text, and the A1/C1/D1 spot-pins (SPEC §8).
- Compare changesets with `as_bag` (order-independent) unless the test is
  specifically about ordering.
- New behaviors get a fixture commit (edit `support/fixture_repo.py`, append
  so existing SHAs survive; update the pinned SHAs deliberately if content
  must change) or a `mini_repo` synthetic tree — not an ad-hoc mock.
