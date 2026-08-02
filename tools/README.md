# tools — generators for the repo's two kinds of pinned artifacts

Both tools regenerate things the test suite pins. Running them is cheap;
*committing* their output is a reviewed act.

## `make_fixture.py`

Builds every fixture-repo variant the test plan needs (SPEC §9, milestone M0):

```bash
make fixture                      # or: python tools/make_fixture.py [dest_root]
```

- `fixtures/people-and-teams` — the default regime: People proposes
  `FieldIdentity("id")`.
- `fixtures/people-and-teams-path-identity` — the Phase-B variant: People
  proposes nothing, so people fall to the repo default, `PathIdentity`.

The commit plan itself lives in `tests/support/fixture_repo.py` (where the
suites import it); this tool is the human-facing entry point. Builds are
byte-reproducible — same SHAs on any machine, any day — and a green test pins
them. Never edit `fixtures/` by hand; it is generated and gitignored.

If you change fixture *content*: append new commits at the end of the spec
list so existing timestamps (and therefore SHAs) survive; if pinned SHAs must
change anyway, update `tests/test_diff_layer.py` and the README's commit graph
in the same commit and say so in the message.

## `regen_goldens.py`

Rewrites `tests/golden/*.json` — full serialized plans (ops in phase order,
annotations, emitted Cypher) for selected fixture ranges plus the A3 cold
start:

```bash
docker compose run --rm dev python tools/regen_goldens.py
```

On an unchanged compiler this is a no-op (fixture builds are reproducible and
plan serialization is byte-deterministic). If files change, the diff IS the
review: explain in the commit message why the wire format or the compiled
plans moved.
