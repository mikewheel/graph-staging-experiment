# tools

Programs for maintaining the repository.

| Tool | Run | Writes |
|---|---|---|
| `make_fixture.py` | `just fixture` | The two demo repositories under `fixtures/` |
| `regen_goldens.py` | `docker compose run --rm dev python tools/regen_goldens.py` | The golden plan files under `tests/golden/` |
| `check_layout.py` | `just layout`, `just layout-fix` | With `--fix`, the Python files and notebooks it corrects |
| `make_diagrams.py` | `just diagrams` | The diagrams under `docs/diagrams/` |

## `make_fixture.py` — build the demo repositories

```bash
just fixture                      # or: python tools/make_fixture.py [dest_root]
```

Deletes and rebuilds two variants of the demo repository:

| Folder | People are keyed by |
|---|---|
| `fixtures/people-and-teams` | The `id` field (`FieldIdentity`) |
| `fixtures/people-and-teams-path-identity` | The file path (`PathIdentity`) |

The variants hold the same commits and differ in one file, `manifests/people.py`. The commits are declared in `tests/support/fixture_repo.py`, which the tests import, and are written with a fixed author and fixed times, so every build gives the same commit ids. `fixtures/` is gitignored.

A new commit goes at the end of the plan, which keeps the existing ids. A change that moves them also needs the pinned ids in `tests/test_diff_layer.py`, the golden plans and the output quoted in the docs updated in the same commit.

## `regen_goldens.py` — rewrite the golden plan files

```bash
docker compose run --rm dev python tools/regen_goldens.py
```

Rewrites `tests/golden/*.json`: complete plan files for seven demo commits and one cold start. An unchanged compiler writes the same bytes. When the files do change, the diff shows how the plan format or the compiled plans moved, and the commit message says why.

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
