# Sharing code between manifest modules

graphstage builds a graph from the data files of a git repository by running Python rules that are committed beside them. One file of rules can share code with the files of rules that run after it, and graphstage's loader, the part that runs the rules, then has to settle two questions:

1. How long the shared code stays available to later files of rules (step 6).
2. Whether a class that the shared code builds for another file becomes one of that file's rules when the file names it with a plain assignment, such as `Things = folder("Thing", "things/")` (step 8).

For each question the [designs](#designs-for-the-two-questions) weigh the options, and since release 0.2.2 the loader follows option 2.

## 1. Data files, manifests and a compile

- A **data repository** is a git repository of data files. Each YAML or JSON file outside `manifests/` is a **data file**.
- A **manifest module** is a Python file under `manifests/`. A **manifest class** is a subclass of `NodeManifest`, and the manifest classes that a manifest module defines are its **manifests**, the rules of the graph. `matches(self, ctx)` returns whether a manifest claims a data file, which it gets as `ctx`, with the file's path in `ctx.path`. `label` is the Neo4j label that the nodes of its files get. Each data file that a manifest claims becomes one **node** of the graph in Neo4j.
- A **compile** turns one commit of the data repository into its graph. It runs the manifest modules of the commit, then asks every manifest about every data file.
- A **plan** lists the changes that take the graph of one commit to the graph of another. graphstage's command, `gse`, makes and applies plans: `gse plan A B` compiles commits A and B and writes the plan to `plan.json`, and `gse apply plan.json` makes the changes in Neo4j.

The smallest data repository holds one data file and one manifest module:

```yaml
# things/one.yaml
name: One
```

```python
# manifests/things.py
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")
```

`gse plan` from a commit with no files to a commit with these two prints one new node, marked `+`. Its **key**, the string that identifies a node from commit to commit, is the file's path, because the manifest names no field to take a key from:

```
Phase 1 — create nodes:
  + (things/one.yaml :Thing) props: name
Summary: 1 op(s), 0 pending, 0 warning(s), 0 error(s)
```

A larger compile, in which the keys come from an `id` field and one field becomes an edge:

![Two data files and two manifests on the left compile to two nodes and an edge on the right](diagrams/files-to-graph.svg)

## 2. How the loader runs manifest modules

The **loader** is the part of graphstage that runs manifest modules, the function `load_manifests` in `graphstage/loader.py`. One call of it runs every manifest module of one commit, and is a **load**. Every compile starts with a load:

1. The loader reads every `.py` file under `manifests/` from the commit, out of git. The files on disk play no part, so a commit compiles to the same graph whatever is checked out.
2. It runs the files one at a time, in sorted path order: `manifests/shared.py` runs before `manifests/things.py`, and `manifests/z_shared.py` would run after both.
3. Each file runs as a new module, named after its path: `graphstage_manifests.shared` for `manifests/shared.py`.
4. After each run, it picks the module's manifests from the `NodeManifest` subclasses that the module binds to top-level names. Step 8 says which of them count.
5. When every module has run, the load is over, and the compile calls `matches` of each manifest for each data file.

Python's `import` statement finds a module in the folders of its search path, and the manifest modules of a commit are in none of them. A manifest module therefore cannot import its neighbour by the neighbour's file name:

| In `manifests/things.py` | Result |
|---|---|
| `from shared import folder` | `ModuleNotFoundError: No module named 'shared'` |
| `from .shared import folder` | `ImportError: a manifest cannot use a relative import: each module under manifests/ is run on its own, so shared code belongs in an installed package` |
| `from manifests.shared import folder` | `ModuleNotFoundError: No module named 'manifests'` |
| The same, run where Python's search path holds the checked-out repository, as with `python -m graphstage` run in it | `ImportError: 'manifests.shared' would be read from the working directory (manifests/shared.py), which is not the commit being compiled; a manifest may import the standard library, graphstage and installed packages` |

Each of these is a **`MANIFEST_LOAD_ERROR`**, the compile error for manifest code that fails. `gse plan` lists it under `Errors`, exits with status 2, and writes a plan that `gse apply` refuses:

```
Errors (plan is UNAPPLIABLE):
  x MANIFEST_LOAD_ERROR manifests/things.py: ModuleNotFoundError: No module named 'shared'
```

## 3. Python's table of loaded modules

Python keeps the modules it has loaded in a table, the dictionary `sys.modules`, which maps each module's name to the module. A process has one such table for all its code and all its threads.

- `import json` looks up `json` in the table first. With an entry there, it uses that module and runs no file. Without one, it finds the module's file on the search path, enters a new module in the table, and runs the file in it.
- Any code can write an entry, under any name and for any object.
- An entry stays until code deletes it or the process ends.
- `sys.modules.setdefault(name, module)` writes an entry only when the name has none, and otherwise keeps the old one.

Statements run in order in one Python process:

| Statement | Result |
|---|---|
| `import json`, then `import json as again` | `again is json` is `True`: the second import read the entry that the first wrote, and ran no file |
| `sys.modules["nickname"] = json`, then `from nickname import dumps` | `dumps is json.dumps` is `True` |
| A function that writes `sys.modules["left_behind"] = json`, called once | `"left_behind" in sys.modules` is `True` after the function has returned |
| `sys.modules.setdefault("nickname", object())` | Returns `json`, the entry that was there, and writes nothing |

## 4. Sharing code under a second name

graphstage's reference, [SPEC §2.4](../SPEC.md#24-loading), gives a manifest module one way to share its code: the module enters itself in `sys.modules` a second time, under a name it chooses, and the modules that run after it import that name as they would any module. The [agent guide](../AGENTS.md) and the error for a relative import in step 2 give other advice: the guide says that a manifest module holds all the code it needs, and the error sends shared code to an installed package.

- The extra entry is a **second name**, such as `shared_rules`.
- The module that sets it is the **sharing module**, and a module that imports under it is an **importing module**.
- A **factory** is a function that builds a manifest class from arguments, as `folder` does.

```python
# manifests/shared.py
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


def folder(name, prefix):
    class Folder(NodeManifest):
        label = name

        def matches(self, ctx):
            return ctx.path.startswith(prefix)

    return Folder


class Parts(folder("Part", "parts/")):
    pass
```

```python
# manifests/things.py
from shared_rules import folder


class Things(folder("Thing", "things/")):
    pass
```

| Line | What it does |
|---|---|
| `sys.modules["shared_rules"] = sys.modules[__name__]` | `__name__` is the running module's own name, so `sys.modules[__name__]` is the module itself. The assignment enters it a second time, as `shared_rules` |
| `def folder(name, prefix)` | A factory: each call builds a new manifest class with the label and the folder it is given |
| `class Parts(folder("Part", "parts/")): pass` | A manifest of `shared.py`, for the files under `parts/`. The loader refuses a module under `manifests/` that has no manifest, `__init__.py` aside, so the sharing module needs one of its own |
| `from shared_rules import folder` | Python finds `shared_rules` in the table, and reads `folder` from `shared.py` |
| `class Things(folder("Thing", "things/")): pass` | A manifest of `things.py`, built on the class that `folder` returns |

A commit with these two modules and the data files `parts/bolt.yaml` and `things/one.yaml` compiles to two nodes:

```
Phase 1 — create nodes:
  + (parts/bolt.yaml :Part) props: name
  + (things/one.yaml :Thing) props: name
Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)
```

The entries of `sys.modules` for the manifest modules and `shared_rules`, at three moments of that load:

| Moment | Entries, each with the module it leads to |
|---|---|
| `shared.py` starts | `graphstage_manifests.shared` → `shared.py` |
| `shared.py` has set its second name | `graphstage_manifests.shared` → `shared.py`, and `shared_rules` → `shared.py` |
| `things.py` starts | `shared_rules` → `shared.py`, and `graphstage_manifests.things` → `things.py` |

The loader's own name for a module leaves the table when the module's run ends. The second name stays at least until the load ends.

![While a commit loads, manifests/shared.py runs first and enters itself in sys.modules a second time as shared_rules, and manifests/things.py runs next and imports folder under that name; the loader's own name for each module lasts while that module runs.](diagrams/shared-code-second-name.svg)

## 5. `gse plan A B` runs two compiles in one process

`gse plan A B` compiles commit A and commit B and compares their graphs. Both compiles run in one Python process, one after the other, so both use the same `sys.modules`. Each command makes these loads:

| Command | Loads, in order |
|---|---|
| `gse plan A B`, with no file under `manifests/` changed | A, then B |
| `gse plan A B`, with a file under `manifests/` changed | A, then B, then A again, for the checks of a rules change, which run the rules of each commit over the files of the other, for instance to find a file to which the new rules give another key |
| `gse apply --init B`, which fills an empty database | B, in a new process |
| `gse apply plan.json` | None: it runs the changes that the plan file holds |

A **process of its own** is a new Python process that compiles one commit, as `gse apply --init` does. Its table holds nothing from an earlier compile, so its result is the graph of that commit alone. A plan from A to B is right when it leads to that graph for B.

When B changes no file under `manifests/`, the loads of A and B run the same code, so a name that the load of A leaves in the table gives B the rules that B has anyway.

![gse plan A B compiles commit A, then commit B, and A again when manifests/ changed, all in one Python process with one sys.modules; gse apply --init B compiles B alone in a new process.](diagrams/shared-code-one-process.svg)

## 6. Release 0.2.1: a second name lasted until the process ended

The first question is how long a second name lasts. In release 0.2.1 the loader removed its own name for each module when the module's run ended, and left second names in the table. A second name then lasted until the process ended, and in `gse plan A B` the compile of B found the name that the compile of A had set.

One pair of commits shows what that did:

- Commit A holds `things/one.yaml` and the two modules of step 4, with `setdefault` in place of the assignment: `sys.modules.setdefault("shared_rules", sys.modules[__name__])`.
- Commit B changes one line of `folder`, so that every label ends in `2`: `label = name + "2"`.

With the assignment of step 4, B's `shared.py` would overwrite the entry that A left, and B's `things.py` would get B's `folder`. `setdefault` writes nothing when the name has an entry, so the entry of A stays.

A process of its own gives `things/one.yaml` the label `Thing` at A and `Thing2` at B, so a right plan replaces `Thing` with `Thing2`. `gse plan A B` under release 0.2.1:

| Moment | What happened |
|---|---|
| 1. `shared.py` of A runs `setdefault` | The table has no `shared_rules`, so `setdefault` enters `shared.py` of A under it |
| 2. `things.py` of A imports `folder` | It gets `folder` of A, and `Things` gets the label `Thing` |
| 3. The load of A ends | `shared_rules` stays in the table, leading to `shared.py` of A |
| 4. `shared.py` of B runs `setdefault` | The table has `shared_rules`, so `setdefault` writes nothing |
| 5. `things.py` of B imports `folder` | It gets `folder` of A, and `Things` gets the label `Thing`, where B's code gives `Thing2` |
| 6. The plan compares the two graphs | Both have `Thing` on `things/one.yaml` |

The load of B ran two versions of `folder`: the manifest `Parts` of B's `shared.py` got the label `Part2` from B's own `folder`, and `Things` got `Thing` from A's. The plan, with exit status 0:

```
  (no state changes)
Summary: 0 op(s), 0 pending, 0 warning(s), 0 error(s)
```

What followed:

- `gse apply` runs a plan's changes and moves the **ledger**, the node in the database that records which commit the graph reflects, to the plan's target commit, also when the plan holds no changes. It moved the ledger to B and left `things/one.yaml` labelled `Thing`.
- The **check script**, `check_graph.py` of the agent guide, compiles the ledger's commit in a process of its own and compares the result with the database. It exited with status 1:

  ```
  FAIL: node 'things/one.yaml': labels are ['Thing'], the commit gives ['Thing2']
  ```

Three forms of commit B gave a wrong plan without an error:

| Commit B, after a commit A that sets `shared_rules` | `gse plan A B` under release 0.2.1 | A process of its own compiles B | After `gse apply` |
|---|---|---|---|
| A and B set the name with `setdefault`, and B changes the shared code | `(no state changes)`, exit status 0 | The graph of B's code | The database holds the graph of A's code under the commit id of B |
| B no longer sets the name, and `things.py` still imports it | The same | `ModuleNotFoundError: No module named 'shared_rules'` | The ledger is at a commit that does not compile, and the next plan from it stops with `does not compile, so there is no state to plan from` |
| B sets the name in a module that sorts after `things.py`, such as `manifests/z_shared.py` | The same | The same error | The same |

![In release 0.2.1 the name shared_rules that the load of commit A set was still in sys.modules when commit B loaded, so B's things.py ran A's folder, things/one.yaml kept the label Thing where B gives Thing2, and the plan showed no change.](diagrams/shared-code-name-kept.svg)

## 7. Release 0.2.2: a second name lasts until its load ends

In release 0.2.2 the loader does two things:

1. When `load_manifests` returns or raises, it removes from `sys.modules` every name that leads to one of the modules that the load ran. It finds those names by comparing each entry of the table with the modules it holds.
2. Each manifest module runs with the loader's own `__import__`, the function that every `import` statement calls. It refuses an import that leads to a manifest module of another compile, which another thread that loads at the same time can have put under the name. It recognises such a module by its `__name__`, such as `graphstage_manifests.shared`, which is a `str` subclass that also holds the number of its load.

The moments of the pair that change:

| Moment | Release 0.2.1 | Release 0.2.2 |
|---|---|---|
| 3. The load of A ends | `shared_rules` stays, leading to `shared.py` of A | The loader removes `shared_rules` |
| 4. `shared.py` of B runs `setdefault` | Writes nothing | Finds no entry, and enters `shared.py` of B |
| 5. `things.py` of B imports `folder` | `folder` of A, label `Thing` | `folder` of B, label `Thing2` |

The plan gives what a process of its own gives:

```
Phase 2 — set props / flip labels:
  - (things/one.yaml):Thing
  + (things/one.yaml):Thing2
Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)
```

In the other two forms of commit B of step 6, the plan stops with the error that B gives on its own, and exit status 2:

```
Errors (plan is UNAPPLIABLE):
  x MANIFEST_LOAD_ERROR manifests/things.py: ModuleNotFoundError: No module named 'shared_rules'
```

Consequences for authors:

- `setdefault` and the assignment do the same, because every load starts with no second name.
- An `import` of the name inside a method that the compile calls after the load, such as `matches`, runs when the name is gone. The loader's `__import__` refuses it before Python looks for a module of that name, so it fails in every process, also for a name with a dot, such as `shared.rules`, and for a name that an installed module has, such as `json`:

  ```python
  class Things(NodeManifest):
      label = "Thing"

      def matches(self, ctx):
          from shared_rules import PREFIX

          return ctx.path.startswith(PREFIX)
  ```

  ```
    x MANIFEST_LOAD_ERROR manifests/things.py: things.Things.matches() raised ImportError: 'shared_rules' is a second name of manifests/shared.py, and it lasts until the manifests of the commit have loaded; import it at the top of the manifest module (while reading things/one.yaml)
  ```

  In release 0.2.1 that import worked, and read whichever module stood under the name when `matches` ran. With the import at the top of `things.py`, `matches` reads the module of its own commit.
- The checks of a rules change (step 5) also run the rules of B over files of A, after the load. An import inside a method that only such files reach fails there without an error, and the rules of A decide for those files. Release 0.2.1 ran that import with A's shared module, which could turn an ordinary id edit into `REIDENTIFICATION_UNSUPPORTED`, the error for new rules that give an existing file another key, and let a delete pass that the rules of A block.

![In release 0.2.2 the loader removes shared_rules from sys.modules when each load ends, so commit B's things.py imports folder from B and the plan replaces Thing with Thing2; an import that leads to a manifest module of another compile is refused.](diagrams/shared-code-name-removed.svg)

### Threads

`gse` runs each command in one thread. A program that calls graphstage's functions from several threads at once, such as `materialize`, which compiles one commit and which the check script runs, or `build_plan`, which makes the plan of `gse plan`, has one `sys.modules` for all of them:

- The loader's own name for a running module is a key that matches only in the thread that runs the module, so two threads can run `manifests/shared.py` of two commits at once.
- A second name has one entry for the process, which leads to the module of whichever thread wrote it last.

Two threads that compile A and B of the pair of step 6 at once, with the name set by an assignment, can interleave like this:

| | Thread 1, loading A | Thread 2, loading B |
|---|---|---|
| 1 | `shared.py` of A sets `shared_rules` | |
| 2 | | `shared.py` of B sets `shared_rules`, which then leads to B's module |
| 3 | `things.py` of A imports `folder` from `shared_rules` | |

- Release 0.2.1: thread 1 got B's `folder`, and the graph of A with B's label `Thing2`, without an error.
- Release 0.2.2: the import of row 3 is refused with `ImportError: 'shared_rules' leads to manifests/shared.py as another compile ran it, with the rules of that commit; a second name serves one compile, so compile commits whose manifests share code one at a time`. When thread 2's load has ended and removed the name first, the import fails with `ModuleNotFoundError: No module named 'shared_rules'`. The commit is valid either way, and compiling it again alone gives its graph.

How often threads interleave like this depends on how often Python switches between them. When both threads set the name before either imports it, every round of 25 went that way under both releases. At Python's default switch interval of 5 ms, which is longer than a load of two small modules, 300 rounds came out right under both releases. With a switch every microsecond, a run of 300 rounds gave these counts, which vary from run to run:

| Rounds of 300 | Release 0.2.1 | Release 0.2.2 |
|---|---|---|
| A thread got the other commit's label, without an error | 82 | 0 |
| A thread got a `MANIFEST_LOAD_ERROR` for a valid commit | 7 | 40 |

## 8. Which classes of a module are manifests

The second question is what a module gets when it names a class that a factory of another module built. It rests on how the loader picks the manifests of a module.

After a module runs, the loader looks at each of its top-level names that is bound to a `NodeManifest` subclass, and decides whether that class is a manifest of the module. Only manifests reach the graph: a data file that several manifests match is one node with all their labels, and a file that no manifest matches is no node, with no error.

| The class | A manifest of the module? |
|---|---|
| A `class` statement of the module built it | Yes |
| A function of an installed package built it | Yes |
| The module imported it from a package | No, it is the package's. A subclass of it is a manifest |
| A `class` statement of an earlier manifest module built it | No, it is the earlier module's |

The loader marks each manifest class with the manifest module whose `class` statement built it, whichever module called the code that holds the statement. A class that a function of an installed package built has no such mark, and belongs to the module that binds it to a name. The `class Folder` statement inside `folder` is a statement of `shared.py`, so every class that `folder` returns is a class of `shared.py`:

| Line in `manifests/things.py` | Which statement built the class | Result |
|---|---|---|
| `class Things(folder("Thing", "things/")): pass` | The `class` statement of `things.py`, on top of the class that `folder` returns | The manifest `things.Things` |
| `Things = folder("Thing", "things/")` | The `class` statement inside `folder`, in `shared.py` | No manifest of `things.py` |

A class that is a manifest of no module has no effect on the graph. A loader that ignored the second line would leave the label `Thing` out of the graph, without an error when `things.py` has another manifest. So release 0.2.1 already made such a name a `MANIFEST_LOAD_ERROR` in a process of its own, whose message names two corrections: subclass the class with `class Things(...): pass`, or remove the name with `del Things`. In `gse plan A B`, where `setdefault` had kept the shared module of A, release 0.2.1 dropped the class: without an error in a `things.py` with another manifest, and with `defines no NodeManifest subclass` in one without. Release 0.2.2 gives the error for the name in both.

With `folder` defined in `things.py` itself, `Things = folder("Thing", "things/")` makes the manifest `things.Things`, because the `class` statement inside `folder` is then one of `things.py`.

![A class belongs to the module whose class statement built it: class Things(folder(...)): pass in things.py builds a manifest of things.py, and Things = folder(...) names a class that the class statement inside folder, in shared.py, built.](diagrams/shared-code-class-owner.svg)

## 9. Release 0.2.1: a shared class that only a subclass used

Release 0.2.1 made one exception to that error. It left the name alone when a manifest extended the class, because naming a base class and then subclassing it is ordinary Python:

```python
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    on_delete = "cascade"
```

The manifest `things.Things` extends `Base` with one more setting, and keeps its label and its files. With `on_delete = "cascade"`, a plan may delete the node of a deleted file that other files still refer to, which the default, `"block"`, refuses. The same exception passed a module whose author means two manifests:

```python
from shared_rules import folder

Things = folder("Thing", "things/")


class Special(Things):
    label = "Special"

    def matches(self, ctx):
        return ctx.path.startswith("things/special/")
```

`Special` extends `Things`, so release 0.2.1 took `Things` for a base and loaded `Special` as the only manifest of the module, with exit status 0:

| Data file | The author expects | Release 0.2.1 loaded |
|---|---|---|
| `things/one.yaml` | A node labelled `Thing` | No node |
| `things/special/two.yaml` | A node labelled `Thing` and `Special` | A node labelled `Special` |

What followed, with exit status 0 each time:

- On a database loaded from a commit whose `things.py` had `class Things(folder("Thing", "things/")): pass` beside the same `Special`, which gives the graph the author expects, the plan to a commit with this module deleted a node and removed a label:

  ```
  Phase 2 — set props / flip labels:
    - (things/special/two.yaml):Thing
  Phase 5 — delete nodes:
    - (things/one.yaml)
  Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)
  ```

- After `gse apply --init` of such a commit, the check script listed `not in the graph: things/one.yaml`, and showed nothing for the label `Thing` that `things/special/two.yaml` lost.

![manifests/things.py names Things = folder(Thing, things/) and subclasses it as Special with its own label and matches: the author expects things/one.yaml as a Thing and things/special/two.yaml as a Thing and a Special, and release 0.2.1 loaded Special alone, so one.yaml became no node and two.yaml lost Thing.](diagrams/shared-code-subclass-only.svg)

## 10. Release 0.2.2: a top-level name needs a manifest that stands for its class

In release 0.2.2, when a top-level name leads to a class with a `label` that an earlier module made, the loader leaves the name alone only when a manifest **stands for** the class: the manifest puts the class's label on the files that the class matches, so the graph loses nothing when the class itself is left out. The loader takes a manifest to stand for a class when it:

- is the class, or extends it;
- gives the same `label`;
- inherits `matches` from the class.

Each `label` is read from an instance of its class, as the compile reads a manifest's. When making an instance of the shared class fails, as for a base whose `__init__` raises unless the instance is of a subclass, the loader takes the `label` that its body or a base declares.

The manifest can belong to the same module or to a module before it, so `from shared_rules import *`, which binds the name `Parts` in `things.py`, still loads: the manifest `Parts` of `shared.py` stands for itself.

Any other name for such a class is a `MANIFEST_LOAD_ERROR`:

```
  x MANIFEST_LOAD_ERROR manifests/things.py: Things is a class that manifests/shared.py made, and no manifest extends it with its label and its matches unchanged; to make a manifest of it here, subclass it (`class Things(...): pass`), and `del Things` removes a name that is not meant as a manifest
```

| `manifests/things.py`, after `from shared_rules import folder` | Result |
|---|---|
| `class Things(folder("Thing", "things/")): pass` | The manifest `things.Things` |
| `Base = folder("Thing", "things/")`, and a `class Things(Base)` that sets `on_delete` | The manifest `things.Things`, which stands for `Base` |
| `Things = folder("Thing", "things/")` alone | The error |
| `Things = folder("Thing", "things/")`, and a `class Special(Things)` with its own `label`, its own `matches`, or both | The error |

![The loader leaves a name for a class with a label that another module made alone only when a manifest is the class or extends it, gives the same label and inherits matches; otherwise the module is a MANIFEST_LOAD_ERROR.](diagrams/shared-code-stands-for.svg)

The author of step 9 gets the two manifests with a `class` statement for each:

```python
from shared_rules import folder


class Things(folder("Thing", "things/")):
    pass


class Special(Things):
    label = "Special"

    def matches(self, ctx):
        return ctx.path.startswith("things/special/")
```

```
Phase 1 — create nodes:
  + (things/one.yaml :Thing) props: name
  + (things/special/two.yaml :Special:Thing) props: name
Summary: 2 op(s), 0 pending, 0 warning(s), 0 error(s)
```

### Correct modules that are refused

The loader cannot tell a base that is meant to stay out of the graph from a forgotten manifest, so it also refuses two kinds of module whose authors mean one manifest:

| Module | Its author means | Correction |
|---|---|---|
| `Base = folder("Thing", "things/")`, and a `class Tools(Base)` with `label = "Tool"` | One manifest, `Tools`, with the label replaced | `del Base` after the subclass, or the call inside the statement: `class Tools(folder("Thing", "things/")):` |
| `Base = folder("Thing", "things/")`, and a `class Things(Base)` whose `matches` returns `super().matches(ctx) or ctx.path.startswith("stuff/")` | One manifest that matches more files | `del Base` after the subclass |

Release 0.2.1 compiled both, so a database can be at a commit with one of them. For such a database, `gse plan` stops with `does not compile, so there is no state to plan from`, and the agent guide's [rebuild of the database](../AGENTS.md#11-rebuild-the-database) loads it again from a corrected commit.

### The mistake that still loads

The loader compares the labels of the two classes, checks that both use the same `matches` function, and runs neither `matches`. A subclass that keeps `label` and `matches` and changes a value that `matches` reads still stands for its base, as with a `folder` that keeps the prefix on the class:

```python
def folder(name, start):
    class Folder(NodeManifest):
        label = name
        prefix = start

        def matches(self, ctx):
            return ctx.path.startswith(self.prefix)

    return Folder
```

An author who means two manifests, `Base` for the files under `things/` and `Things` for those under `stuff/`, writes:

```python
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    prefix = "stuff/"
```

`gse plan` exits with status 0, makes `stuff/two.yaml` a node labelled `Thing`, and makes no node of `things/one.yaml`, which only `Base` matches:

```
Phase 1 — create nodes:
  + (stuff/two.yaml :Thing) props: name
Summary: 1 op(s), 0 pending, 0 warning(s), 0 error(s)
```

## 11. Code kept from another compile

Manifest code can also leave a function or a class in a place that outlives the load. The loader removes none of these places:

- an attribute of an installed package;
- the builtins, the names that every module sees without an import, such as `len`;
- a `sys.modules` name that leads to an object other than the module itself.

For example, these two modules share `folder` through the builtins in place of a second name, and a commit with them compiles without an error in a process of its own:

```python
# manifests/shared.py, after the definition of folder
import builtins

vars(builtins).setdefault("shared_folder", folder)
```

```python
# manifests/things.py
class Things(shared_folder("Thing", "things/")):
    pass
```

In `gse plan A B`, where B changes `folder`, the `folder` of A is still in the builtins when B loads. Release 0.2.1 showed no state changes, and release 0.2.2 stops the plan with exit status 2:

```
  x MANIFEST_LOAD_ERROR manifests/things.py: RuntimeError: a function of manifests/shared.py from another compile built the manifest class folder.<locals>.Folder in this one, with the rules of that commit; manifest modules share code under a second name, which an `import` statement reads (SPEC §2.4)
```

The loader refuses three of the ways in which kept code would give a commit the rules of another. Each is a `MANIFEST_LOAD_ERROR` whose message says that the class holds the rules of another commit:

- a kept function that builds a manifest class with a `class` statement, as in the example;
- a class, made by a `class` statement or by `type(...)`, on a base that a `class` statement of another compile built;
- a top-level name for a kept manifest class that a `type(...)` call of another compile made, such as `type("Things", (NodeManifest,), {"label": "Thing", "matches": in_things})` with a function `in_things` of the module, unless the same module made it from the code of packages alone.

The loader does not check other kept code:

| Kept code | What happens |
|---|---|
| A top-level name for a kept class that a `class` statement built, such as `Things = folder("Thing", "things/")` in a `things.py` that defines `folder` itself, where `folder` keeps the classes it builds in a package and returns one of an earlier compile | The class is dropped without an error. If `things.py` has another manifest, and a commit B changes the label to `Thing2`, `gse plan A B` deletes the node of `things/one.yaml`, where a process of its own labels it `Thing2`. Without another manifest, the plan stops with `defines no NodeManifest subclass`. Release 0.2.1 does the same |
| A class that a `type(...)` call of another compile of the same module made from the code of packages alone, which a package hands back to the module. The class and its bases hold no function that a manifest module defined, as with `type("Things", (Folder,), {"label": "Thing", "prefix": "things/"})` and a `Folder` of an installed package that defines `matches` | The loader takes it for the module's own. With a commit B that changes the label to `Thing2`, `gse plan A B` shows no state changes, where a process of its own labels the node `Thing2` |
| A `class` statement on a base that a `type(...)` call of another compile made, or that a kept function makes with `type(...)` | The class gets the label and `matches` of the other compile. With the modules of the example, where `folder` returns `type(name, (NodeManifest,), {"label": name, "matches": matches})` in place of its `class` statement, and a commit B that changes the label to `Thing2`, `gse plan A B` shows no state changes, where a process of its own labels the node `Thing2` |
| A kept function that builds no class, or a value, in a package attribute, the builtins or an object under a name | It runs with the code of the earlier commit. With `sys.modules.setdefault("shared_rules", types.SimpleNamespace(under=under))`, where `under(path)` tests a folder prefix, and a commit B that changes the prefix from `things/` to `stuff/`, `gse plan A B` shows no state changes, where a process of its own makes `stuff/two.yaml` the node |
| A module read with `importlib.import_module("shared_rules")` or from `sys.modules["shared_rules"]` | In one thread it is the module of the running load. In threads, a function that builds no class can run with another commit's code |

A loop at the top level of a module, such as `for kind in Rules.__subclasses__():` over a class `Rules` of a package, can leave a top-level name on a class of an earlier compile: `__subclasses__()` lists the classes of earlier compiles until Python's garbage collector frees them, and `kind` stays on the last class listed. The name then counts as any other top-level name for a kept class. A loop inside a function leaves no top-level name. `del kind` after a top-level loop removes the name too, but raises `NameError` when the loop ran zero times, as in the first compile of a process when no subclass of `Rules` exists yet.

## 12. Rules for authors

Each rule, with what happens when it is broken:

1. The sharing module gives itself the name at its top level: `sys.modules["shared_rules"] = sys.modules[__name__]`, or the same with `setdefault`. Another object under a `sys.modules` name stays for the process, and a later compile can run its code without an error.
2. In every commit, the sharing module sorts before each module that imports the name. Otherwise the importing module gets `ModuleNotFoundError: No module named 'shared_rules'`.
3. The sharing module has a manifest of its own, or is `manifests/__init__.py`. Otherwise: `manifests/helpers.py: defines no NodeManifest subclass`.
4. The `import` of the name stands at the top of the importing module. Inside a method, such as `matches`, it fails.
5. A class from a shared factory becomes a manifest through a `class` statement: `class Things(folder("Thing", "things/")): pass`. A plain name for the class is an error, unless a manifest stands for it.
6. No package attribute, builtin or object in `sys.modules` carries a manifest class, a function or a value of a manifest module from one compile to the next. Otherwise the later compile gets an error, or, in the cases of step 11 that the loader does not check, a wrong graph without one.
7. A program that compiles in threads compiles commits whose manifests share code one at a time, or compiles again after a `MANIFEST_LOAD_ERROR`. Otherwise a thread can get the error for a valid commit.

The `import` of the name can take these forms:

| Form | Result |
|---|---|
| `from shared_rules import folder`, or `from shared_rules import *` | Works |
| A name with a dot, `sys.modules["shared.rules"] = sys.modules[__name__]`, read with `from shared.rules import folder` | Works |
| `importlib.import_module("shared_rules")` at the top of the module | Works. The loader's check of `import` statements does not see it |
| `import shared.rules` | `ModuleNotFoundError: No module named 'shared'`: `import shared.rules` binds the name `shared`, so Python imports `shared` as well |
| A name that another module has, such as `json` | Works during the load. When the load ends, the loader removes the name: an `import json` inside `matches` then fails with the error of step 7, and code outside the manifests imports the real `json` again. Release 0.2.1 left the manifest module under `json` for the rest of the process |

## Designs for the two questions

Each option starts from release 0.2.1, and option 2 of each question is what the loader does since release 0.2.2. Sizes: S is under a day, M a few days, L a week or more. No repository is known to share manifest code: the manifests of the [demo repository](tutorial.md) import `graphstage` alone.

### How long a second name lasts

#### Option 1: leave the code, and have SPEC §2.4 rule out the three forms of step 6

The code stays as in release 0.2.1, and [SPEC §2.4](../SPEC.md#24-loading) gains two rules: set the name with an assignment, and keep the sharing module ahead of the importing modules in every commit.

![Option 1 of the first question: the code stays as in release 0.2.1, the name shared_rules from the load of A stays in sys.modules for the load of B, and two rules in SPEC rule out the commits for which that gives a wrong plan.](diagrams/shared-code-names-option-1.svg)

- **Gives**: every commit compiles as it did.
- **Costs**:
  - `gse plan` still writes a plan with 0 errors for a commit that breaks a rule. After the apply, the database differs from its commit, or the ledger is at a commit that does not compile, and only the check script reports it.
  - `setdefault` reads as the careful way to set a name, and is the form that breaks.
  - Threads run each other's shared code, mostly without an error.
- **Size**: S.

#### Option 2: each load removes its second names when it ends (what the loader does)

`load_manifests` removes the second names of its load when it ends, and the `import` statement of a manifest module refuses a manifest module of another compile.

![Option 2 of the first question, which the loader follows: each load removes its second names from sys.modules when it ends, and an import that leads to a manifest module of another compile is refused.](diagrams/shared-code-names-option-2.svg)

- **Gives**:
  - A plan gives for the target commit what a process of its own gives, in all three forms of commit B of step 6.
  - `setdefault` and the assignment behave alike.
  - A thread that imports the name with an `import` statement gets the graph of its own commit or an error.
- **Costs**:
  - Threads that compile at once and share code can get an error for a valid commit.
  - An `import` of the name inside a method fails.
  - The loader removes only the names that lead to the modules of its own load. Another object under a name stays.
  - Sharing still depends on path order and on one table for the whole process.
- **Size**: S, up to two days with the check for threads and its tests.

#### Option 3: refuse second names, so that shared code goes in an installed package

After each module's run, the loader looks for other entries of `sys.modules` that lead to the module, removes them, and raises a `MANIFEST_LOAD_ERROR` whose message says to put shared code in an installed package. SPEC §2.4 loses its rows on shared code.

![Option 3 of the first question: the loader refuses a module that enters itself in sys.modules under a second name, and shared code moves to an installed package outside the commit.](diagrams/shared-code-names-option-3.svg)

- **Gives**:
  - A plan and a process of its own agree, because every commit that sets a second name is refused.
  - The second question has no case left: a class that a function of an installed package built belongs to the module that names it (step 8).
  - SPEC, the agent guide and the error for a relative import say the same.
- **Costs**:
  - A commit has no way left to share manifest code. An installed package is outside the commit, so one commit can compile to another graph with another version of the package.
  - Commits that set a second name, the form that SPEC §2.4 has documented since release 0.2.1, stop compiling.
  - The loader finds only the module itself under another name. Another object under a name, such as a `types.SimpleNamespace` of shared functions, still carries code from one compile to the next.
- **Size**: S.

#### Option 4: each load keeps a table of its own second names, also across threads

After each module's run, the loader moves the module's second names out of `sys.modules` into a table of the load, and answers the `import` statements of that load's modules from it.

![Option 4 of the first question: the loader moves each load's second names out of sys.modules into a table of that load, and answers that load's imports from it.](diagrams/shared-code-names-option-4.svg)

- **Gives**:
  - Everything that option 2 gives.
  - Threads that compile different commits each see their own shared module.
  - An `import` inside a method keeps working.
- **Costs**:
  - It takes a few days in the most intricate module of the package.
  - A sharing module writes its name into `sys.modules`, and the loader can move the name only once the module's run has ended. Two threads can take each other's name in that window, unless the loader runs one manifest module at a time.
  - `importlib.import_module("shared_rules")` and a read of `sys.modules` stop finding the module once it has run.
  - A name with a dot, such as `shared.rules`, and a name that another module has, such as `json`, need a rule each.
- **Size**: M.

#### Option 5: imports between manifest modules that the loader resolves from the commit

`from . import shared` runs `manifests/shared.py` of the same load, ahead of its turn if need be. Manifest modules stop writing to `sys.modules`, and a module that leaves itself there under another name is refused. A module of helpers with no manifest becomes legal.

![Option 5 of the first question: from . import shared in things.py runs manifests/shared.py of the same commit, and manifest modules stop writing to sys.modules.](diagrams/shared-code-names-option-5.svg)

- **Gives**:
  - The author writes an ordinary import.
  - Path order, earlier compiles and threads stop mattering.
  - Shared code stays part of the commit.
- **Costs**:
  - It takes a few days to a week, for loading on demand, import cycles, helper modules, packages under `manifests/`, and the rule for which module owns a class that a shared function builds, which the second question would have to settle again.
  - It adds a public surface to keep.
  - Commits that set a second name stop compiling.
  - It is built ahead of need, since no repository is known to share manifest code.
- **Size**: M to L.

#### Option 6: compile each commit in a process of its own

`build_plan`, which `gse plan` runs, compiles the starting commit and the target commit in two child processes and compares what they return.

![Option 6 of the first question: gse plan compiles commit A and commit B in two child processes, each with a sys.modules of its own, and compares the two graphs.](diagrams/shared-code-names-option-6.svg)

- **Gives**:
  - Each commit compiles in a new interpreter, so nothing that its manifests or an installed package keep in a process reaches the other commit.
  - For `gse plan`, the cases of step 11 close too: code kept in a package attribute, the builtins or an object under a name stays in the child that kept it.
- **Costs**:
  - The checks of a rules change run each commit's rules over the other commit's files, and have to be rebuilt around the two children.
  - A program that calls graphstage's compile functions itself, such as `materialize`, still compiles in one process.
  - Each child adds about 0.1 s to a plan.
- **Size**: L.

#### Why the loader follows option 2

- It makes `gse plan A B` give what a process of its own gives in all three forms of commit B of step 6, at size S. Under option 1 those plans stay wrong, with exit status 0.
- It keeps the second name, the one way SPEC §2.4 gives a commit to share manifest code. Option 3 moves shared code out of the commit, into an installed package.
- A thread that imports the name gets the graph of its own commit or an error, where release 0.2.1 could hand it the other commit's graph without one.
- Options 4, 5 and 6 take days to weeks. What they add matters to programs that compile in threads, which `gse` does not do, to an `import` inside a method and, with option 6, to code that packages or the builtins keep.

#### What would make another option the better one

| If | Then |
|---|---|
| Manifest modules should not share code inside a commit at all | Option 3, which also leaves the second question with no case |
| Shared code becomes the usual way to write manifests | Option 5, which settles again which module owns a class that shared code builds |
| A program compiles commits that share code from several threads at once, such as a service that plans on request | Option 5 |
| An `import` of shared code inside `matches` should work | Option 4, or an option 5 whose loader also answers imports that run after the load |
| Manifests or installed packages keep other state in the process from one compile to the next | Option 6 |

### A top-level name for a class that a shared factory built

#### Option 1: leave the code and document the behaviour

The code stays as in release 0.2.1, and SPEC §2.4 says that a name for a class from another module's factory makes no manifest, also beside a subclass, and that the subclass alone sets the label and the files. A test pins what such modules load as.

![Option 1 of the second question: the loader leaves Things = folder(...) alone because Special extends it, and loads Special alone, so things/one.yaml is no node and two.yaml has only the label Special, with exit status 0; a module whose Things extends a named Base loads one.yaml as a Thing.](diagrams/shared-code-class-option-1.svg)

- **Gives**: every commit that compiles keeps compiling to the same graph.
- **Costs**:
  - The mistake of step 9 passes with exit status 0. The check script lists a file that became no node as matched by no manifest, exits with status 0, and shows nothing for a lost label.
  - The same two lines give two manifests with `folder` defined in the module itself or in an installed package, and one manifest with a shared `folder`, and only the reference says so.
- **Size**: S.

#### Option 2: refuse the name unless a manifest stands for the class (what the loader does)

The name is left alone when a manifest is the class or extends it, gives the same `label` and inherits `matches`. Every other name for such a class is the `MANIFEST_LOAD_ERROR` of step 10.

![Option 2 of the second question, which the loader follows: Special extends Things with another label and its own matches, so no manifest stands for Things and the module is a MANIFEST_LOAD_ERROR, while a module whose Things keeps the label and matches of a named Base still loads.](diagrams/shared-code-class-option-2.svg)

- **Gives**:
  - The mistake is an error that names the module, the class and the correction, before anything reaches the database.
  - A module that names a base and subclasses it once still loads.
- **Costs**:
  - Correct modules are refused, such as a named base whose subclass replaces the label or widens `matches`, and `del Base` corrects each.
  - One form of the mistake still loads.
  - A commit with a refused module that compiled under release 0.2.1 stops compiling.
- **Size**: S.

#### Option 3: refuse every top-level name for a class that another manifest module made

The loader drops the exception for a subclass in the same module. A name stays legal when an earlier module has the class as a manifest or as the base of one, so `from shared_rules import *`, which also binds `Parts` in `things.py`, still loads.

![Option 3 of the second question: any top-level name for a class that another manifest module built is a MANIFEST_LOAD_ERROR, also a named base that a subclass keeps whole.](diagrams/shared-code-class-option-3.svg)

- **Gives**:
  - The shortest rule: a `class` statement is the one way to make a manifest of another module's class.
  - Every form of the mistake is an error, the one that option 2 still loads included.
- **Costs**: it refuses modules that load to the right graph, such as `Base = folder("Thing", "things/")` with a `class Things(Base)` that sets `on_delete`. Their authors write the call inside the `class` statement, or add `del Base`.
- **Size**: S.

#### Option 4: report it as a compile warning

The module loads, and for each name that option 2 refuses, the loader passes the compiler a note that becomes a warning in the plan. `load_manifests` returns manifests or raises an error, and has no way to hand back a warning, so the loader needs a second way to reach the compiler.

![Option 4 of the second question: the module that names Things and subclasses it as Special loads as in release 0.2.1, and the plan carries a warning about the name, with exit status 0; a module whose Things stands for a named Base loads with no warning.](diagrams/shared-code-class-option-4.svg)

- **Gives**:
  - No correct module stops loading.
  - The warning shows in what `gse plan` prints, in its summary count and in `plan.json`. `gse apply --init` prints it too, and the agent guide's first load checks the plan for `0 warning(s)`.
- **Costs**:
  - `gse plan` exits with status 0 and `gse apply` applies a plan with warnings, so a script that goes by the exit status loads the wrong graph.
  - The check script builds the graph of its commit with `materialize`, which returns no warnings, so it passes.
  - The warning comes back in every later plan until the module changes.
  - It takes more code than either refusal.
- **Size**: S to M.

#### Option 5: make the class a manifest of the module that names it

`Things = folder("Thing", "things/")` loads as `things.Things`, as it does with `folder` defined in `things.py` itself.

![Option 5 of the second question: Things = folder(...) becomes a manifest of things.py, so things/one.yaml is a Thing and two.yaml a Thing and a Special, and a named Base beside its subclass becomes a second manifest.](diagrams/shared-code-class-option-5.svg)

- **Gives**:
  - The author of step 9 gets the graph they expect, and the line means the same wherever `folder` is defined.
  - The loader has one error fewer.
- **Costs**:
  - Modules written to the rule of release 0.2.1 change meaning without an error. `Base = folder(...)` with a `class Things(Base)` becomes two manifests. Under SPEC §3.5, `"block"` on any manifest that matches a file blocks its delete while another file refers to its node, so the default `on_delete="block"` of the base refuses deletes that the `"cascade"` of the subclass allowed.
  - The loader has to tell a class that `folder` builds while `things.py` runs from one that `shared.py` built for itself, such as `Parts`, which `things.py` can import by name. A `folder` that caches its classes and returns one class to two modules gives that class two owners.
- **Size**: M.

#### Why the loader follows option 2

- The mistake of step 9 becomes an error that names the module, the class and the correction, before anything reaches the database. Options 1 and 4 let it through with exit status 0, and the check script shows nothing for a lost label.
- A named base with a subclass that adds settings and keeps the base's label and `matches`, the use that release 0.2.1 made its exception for, still loads. Option 3 refuses it.
- A module written for release 0.2.1 loads to the same graph or stops with an error. Under option 5 some modules change meaning without one.
- The price is correct modules that are refused, each corrected by `del Base`, and one form of the mistake that still loads.

#### What would make another option the better one

| If | Then |
|---|---|
| Second names are refused, as option 3 of the first question does | The question falls away |
| Nobody will write manifest modules that share a factory | Option 1 is enough, and option 2 stays a cheap guard for other users of the package |
| A correct module that is refused is worse than a mistake that passes | Option 1 or 4 |
| Every form of the mistake should be an error, at the price of refusing more correct modules | Option 3 |
| `Things = folder(...)` should make a manifest wherever `folder` is defined | Option 5 |
