# tools

Programs for maintaining the repository: two generators for things the test
suite and the documentation pin down, a layout checker and a diagram
generator. Running the generators is always safe; *committing* what they
produce is a reviewed act.

## `make_fixture.py` — build the demo repository

```bash
just fixture                      # or: python tools/make_fixture.py [dest_root]
```

Generates the demo repo the whole project revolves around — a tiny org
chart whose 21 commits each demonstrate one behavior — in **two variants**
side by side under `fixtures/`:

- `people-and-teams` — people are keyed by the `id` field inside each file
  (`FieldIdentity`);
- `people-and-teams-path-identity` — people are keyed by file path instead
  (the repo-wide default when no manifest proposes anything).

Both variants stage the same commits; the only file that ever differs is
`manifests/people.py`. That's the point: identity is a *policy*, and the
test suite asserts both columns of the resulting behavior table.

The commit plan itself lives in `tests/support/fixture_repo.py`, where the
suites import it — this tool is the human-facing entry point. Commits are
built from in-memory tree snapshots with fixed timestamps, so every rebuild
produces **byte-identical SHAs on any machine** (a test pins them, and the
[tutorial](../docs/tutorial.md) quotes them). Never edit `fixtures/` by
hand: it's generated and gitignored; edit the builder and rerun.

Changing the story? Append new commits at the *end* of the plan so existing
timestamps — and therefore existing SHAs — survive. If pinned SHAs must
change anyway, update `tests/test_diff_layer.py` and the quoted output in
the docs in the same commit, and say why in the message.

## `regen_goldens.py` — rewrite the golden plan files

```bash
docker compose run --rm dev python tools/regen_goldens.py
```

Rewrites `tests/golden/*.json`: complete serialized plans (operations in
execution order, annotations, and the emitted Cypher) for selected demo
commits plus a cold start. Because both the fixture and plan serialization
are deterministic, an unchanged compiler makes this a no-op. If files *do*
change, the diff is the review — explain in your commit message why the
wire format or the compiled plans moved.

## `check_layout.py` — check and fix Python layout

```bash
just layout [PATH...]             # or: python tools/check_layout.py [PATH...]
just layout-fix [PATH...]         # or: python tools/check_layout.py --fix [PATH...]
```

Checks Python files and the code cells of notebooks against four layout rules,
and exits with status 1 when a finding remains. With no path it checks every
tracked Python file and notebook.

| Rule | What it wants |
|---|---|
| `comments` | A comment that runs over several lines is a triple-quoted string. |
| `blank-line` | A blank line before and after each `if`, `for`, `while`, `try`, `with` and `match` statement, before each `raise`, and before a block's closing `return`. |
| `signature` | A signature longer than 79 columns has one parameter per line. |
| `comprehension` | The element and each `for` and `if` clause sit on separate lines. One `for` clause of at most 40 columns can stay on one line. |

`--fix` inserts the blank lines and spreads signatures and comprehensions, and
it drops any rewrite that would change the syntax tree. Comment runs need a
hand edit, as does a signature or comprehension that holds a lambda default
or a string of several lines.

## `make_diagrams.py` — draw the documentation's diagrams

```bash
just diagrams                     # or: python tools/make_diagrams.py
```

Writes one SVG per diagram into `docs/diagrams/`. A diagram is a function in
the tool that places icons, text and arrows by coordinate, and `DIAGRAMS`
lists them. The icons are the files under `docs/diagrams/icons/`: `logos/`
for products and `pictograms/` for everything else. Each SVG carries a copy
of the icons it uses.

To change a diagram, edit its function, run the tool and commit the SVG with
the code. A test compares each committed SVG with what the tool draws.
