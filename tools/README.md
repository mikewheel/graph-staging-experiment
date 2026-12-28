# tools

Programs for maintaining the repository.

| Tool | Run | Writes |
|---|---|---|
| `make_fixture.py` | `just fixture` | The demo repository at `fixtures/people-and-teams` |
| `regen_goldens.py` | `just goldens` | The golden plan files under `tests/golden/` |
| `check_layout.py` | `just layout`, `just layout-fix` | With `--fix`, the Python files and notebooks it corrects |
| `make_diagrams.py` | `just diagrams` | The diagrams under `docs/diagrams/` |
| `check_upgrade.py` | `just check-upgrade` | A graph in the database that the tests wipe, which it clears at the end |

## `make_fixture.py` — build the demo repository

```bash
just fixture                      # or: python tools/make_fixture.py [folder]
```

Deletes `fixtures/people-and-teams`, builds it again and lists its commits. `fixtures/` is gitignored.

The commits are declared in `tests/support/fixture_repo.py`, each as the files that it changes, with a fixed author and fixed times. Every build therefore gives the same commit ids, and documents can quote real output.

| Change | Effect on the ids |
|---|---|
| A commit at the end of the list | The others keep theirs. On `main` it names the commit before it with `after="G2"` |
| Any other change | The commits from there on get new ids. Update the ids in `tests/test_demo_repository.py`, the golden plans, the notebook and the output quoted in the documents in the same commit |

## `regen_goldens.py` — write the golden plan files again

```bash
just goldens                      # or: python tools/regen_goldens.py
```

Writes `tests/golden/*.json`: the plan files of six demo commits and of one first load. The compiler writes the same bytes as before unless a plan or the plan format changed, so the diff of these files shows such a change.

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

## `check_upgrade.py` — go on from an earlier release

```bash
just check-upgrade [TAG]          # or: python tools/check_upgrade.py [tag]
```

Installs a release in a temporary folder, by default the newest one before this checkout. It uses two repositories as they are in that release:

| Repository | Shows |
|---|---|
| The demo repository | A history of records and rules |
| `tests/every_declaration`, from 0.4.0 on | What each declaration of a manifest gives, with every option |

| Step | What it shows |
|---|---|
| The release loads each commit of `main`, and `gse check` of this checkout compares the graph with the commit | The same manifests and records give the same graph |
| `gse load` of this checkout brings a graph that the release left to a later commit | A database goes on after an upgrade |

The database is the one that [the tests may wipe](../tests/README.md#the-database). The tool writes nothing when that database holds a graph already, or when the release reads its settings under other names and would write to another one. The exit status is 1 when a graph differs or a command fails. In a pull request the check runs in the job `upgrade`.

A new declaration or option also goes into `tests/every_declaration`, and a test fails until it does.
