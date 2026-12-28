# Sharing code between manifest modules

Two files of rules, and one of them uses a function of the other:

```python
# manifests/shared.py
import sys

from graphstage import NodeManifest, PathIdentity

sys.modules["shared_rules"] = sys.modules[__name__]


def folder(name, prefix):
    class Folder(NodeManifest):
        label = name
        identity = PathIdentity()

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

With `parts/bolt.yaml`, `things/one.yaml` and the class of `GraphRules` that every graph has, they give two nodes:

```
Phase 1 — create nodes:
  + (parts/bolt.yaml :Part) props: name
  + (things/one.yaml :Thing) props: name
```

`gse plan A B` runs the rules of two commits in one Python process, and that raises two questions about the shared code:

1. How long does the name `shared_rules` last? The loader, the part of graphstage that runs the rules, removes it when the rules of its commit have loaded (steps 5 to 7).
2. Does a plain assignment, `Things = folder("Thing", "things/")`, declare a kind of node? It does not, and the loader refuses it when the rules of the class would be missing from the graph (steps 8 to 10).

The [designs](#designs-for-the-two-questions) weigh other answers to both.

## 1. Data files, manifests and a compile

The smallest data repository holds one data file and one file of rules:

```yaml
# things/one.yaml
name: One
```

```python
# manifests/things.py
from graphstage import GraphRules, NodeManifest, PathIdentity


class Graph(GraphRules):
    """The rules of the graph."""


class Things(NodeManifest):
    label = "Thing"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("things/")
```

`gse plan --init` prints one new node, marked `+`:

```
Plan: ∅ -> 7dda210
Phase 1 — create nodes:
  + (things/one.yaml :Thing) props: name
New names:
  label Thing: 1 node(s)
  property name: 1 node(s)
Summary: 1 op(s), 0 pending, 2 new name(s), 0 warning(s), 0 error(s)
```

| Term | Meaning |
|---|---|
| Data file | A YAML or JSON file outside `manifests/` |
| Manifest module | A Python file under `manifests/` |
| Manifest | A subclass of `NodeManifest` that a manifest module declares: the rules for one kind of node. `matches` says which data files are of the kind, `label` is the label of their nodes, and `identity` says where their keys come from |
| Key | The string that identifies a node from commit to commit. Here it is the path of the file, as `PathIdentity()` says |
| Compile | Turning one commit into its graph: run its manifest modules, then ask the manifests about each data file |
| Plan | The changes that take the graph of one commit to that of another. `gse plan A B` compiles A and B and writes the plan to `plan.json`, and `gse apply plan.json` makes the changes in Neo4j |

Every graph has one class of `GraphRules`. In the examples that follow it stands in `manifests/graph.py`, and the parts of the printed plan that do not matter are left out.

A larger compile, in which the keys come from an `id` field and one field becomes a relationship:

![Two data files and two manifests on the left compile to two nodes and an edge on the right](diagrams/files-to-graph.svg)

## 2. How the loader runs manifest modules

The loader is the function `load_rules` in `graphstage/loader.py`. One call of it runs every manifest module of one commit, and is a **load**. Every compile starts with a load:

1. The loader reads every `.py` file under `manifests/` from the commit, out of git. The files on disk play no part, so a commit compiles to the same graph whatever is checked out.
2. It runs the files one at a time, in the order of their paths: `manifests/shared.py` before `manifests/things.py`, and `manifests/z_shared.py` after both.
3. Each file runs as a new module, named after its path: `graphstage_manifests.shared` for `manifests/shared.py`.
4. After each run, it collects the classes that the module declares. Step 8 says which these are.
5. When every module has run, the load is over, and the compile calls `matches` for the data files.
6. A compile that evaluates records loads the modules again and runs the rules of a share of the records with them. A rule that gives two answers, such as one that reads a clock, is the error `TWO_ANSWERS`.

Python's `import` statement finds a module in the folders of its search path, and the manifest modules of a commit are in none of them. A manifest module therefore cannot import its neighbour by the neighbour's file name:

| In `manifests/things.py` | Error |
|---|---|
| `from shared import folder` | `ModuleNotFoundError: No module named 'shared'` |
| `from .shared import folder` | `ImportError: a manifest cannot use a relative import: each module under manifests/ is run on its own` |
| `from manifests.shared import folder` | `ModuleNotFoundError: No module named 'manifests'` |
| The same, when Python's search path holds the checked-out repository, as with `python -m graphstage` run in it | `ImportError: 'manifests.shared' would be read from the working directory (manifests/shared.py), which is not the commit being compiled; a manifest may import the standard library, graphstage and installed packages` |

Each of these is a **`MANIFEST_LOAD_ERROR`**, the compile error for rules that do not load. `gse plan` lists it, exits with status 2, and writes a plan that `gse apply` refuses. The message ends with advice for the two usual reasons for such an import, a class of the other module and its code:

```
Errors (plan is UNAPPLIABLE):
  x MANIFEST_LOAD_ERROR manifests/things.py: ModuleNotFoundError: No module named 'shared'; to name a class of manifests/shared.py in a target or a parent, write "shared" or a label, such as Label("Refuge"); to use its code, write sys.modules["shared_rules"] = sys.modules[__name__] in it and import from shared_rules in a module that runs later
      rule: manifests/things.py:1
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

A manifest module shares its code by entering itself in `sys.modules` a second time, under a name it chooses. The modules that run after it import that name as they would any module.

An installed package is the other place for shared code. It is outside the commit, so the commit gives another graph when another version of the package is installed.

### A base class

The least that modules share is a base class with settings that every kind of node has:

```python
# manifests/shared.py
import sys

from graphstage import FieldIdentity, NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")
```

```python
# manifests/things.py
from shared_rules import Record


class Things(Record):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")
```

`things/one.yaml` with `id: thing-one` becomes `(thing-one :Thing)`. With `abstract=True`, `Record` is a base that is no kind of node itself, and the loader leaves names for it alone. Most of what follows concerns classes that have a label.

### A factory

A **factory** is a function that builds a manifest from arguments, as `folder` at the top of the page does:

| Line | What it does |
|---|---|
| `sys.modules["shared_rules"] = sys.modules[__name__]` | `__name__` is the running module's own name, so `sys.modules[__name__]` is the module itself. The assignment enters it a second time, as `shared_rules` |
| `def folder(name, prefix)` | Each call builds a new class with the label and the folder it is given |
| `class Parts(folder("Part", "parts/")): pass` | A manifest of `shared.py`, for the files under `parts/`. Every manifest module declares at least one manifest, abstract or not, or the `GraphRules` |
| `from shared_rules import folder` | Python finds `shared_rules` in the table, and reads `folder` from `shared.py` |
| `class Things(folder("Thing", "things/")): pass` | A manifest of `things.py`, built on the class that `folder` returns |

- The extra entry is a **second name**, such as `shared_rules`.
- The module that sets it is the **sharing module**, and a module that imports under it is an **importing module**.

The entries of `sys.modules` for the two modules, at three moments of the load:

| Moment | Entries, each with the module it leads to |
|---|---|
| `shared.py` starts | `graphstage_manifests.shared` → `shared.py` |
| `shared.py` has set its second name | `graphstage_manifests.shared` → `shared.py`, and `shared_rules` → `shared.py` |
| `things.py` starts | `shared_rules` → `shared.py`, and `graphstage_manifests.things` → `things.py` |

The loader's own name for a module leaves the table when the module's run ends. The second name stays until the load ends.

![While a commit loads, manifests/shared.py runs first and enters itself in sys.modules a second time as shared_rules, and manifests/things.py runs next and imports folder under that name; the loader's own name for each module lasts while that module runs.](diagrams/shared-code-second-name.svg)

## 5. `gse plan A B` runs two compiles in one process

`gse plan A B` compiles commit A and commit B and compares their graphs. Both compiles run in one Python process, one after the other, so both use the same `sys.modules`. Each command makes these loads:

| Command | Loads, in order |
|---|---|
| `gse plan A B` and `gse show <key> A..B` | A, then B |
| `gse plan --init B`, and `gse load B` on an empty database | B |
| `gse load B` on a database that is at A | B, then A |
| `gse check` and `gse show <key> B` | One commit |
| `gse apply plan.json` | None: it makes the changes that the plan file holds |

A **process of its own** is a new Python process that compiles one commit, as `gse plan --init B` does. Its table holds nothing from an earlier compile, so its result is the graph of that commit alone. A plan from A to B is right when it leads to that graph for B.

When B changes no file under `manifests/`, the loads of A and B run the same code, so a name that the load of A leaves in the table would give B the rules that B has anyway.

![gse plan A B compiles commit A, then commit B, in one Python process with one sys.modules; gse plan --init B compiles B alone in a new process.](diagrams/shared-code-one-process.svg)

## 6. If a second name stayed until the process ended

`sys.modules` keeps an entry until code deletes it. A loader that removed nothing would let the compile of B find the name that the compile of A had set. One pair of commits shows the effect:

- Commit A holds `things/one.yaml` and the two modules at the top of the page, with `setdefault` in place of the assignment: `sys.modules.setdefault("shared_rules", sys.modules[__name__])`.
- Commit B changes one line of `folder`, so that every label ends in `2`: `label = name + "2"`.

With the assignment, B's `shared.py` would overwrite the entry that A left, and B's `things.py` would get B's `folder`. `setdefault` writes nothing when the name has an entry, so the entry of A stays.

A process of its own gives `things/one.yaml` the label `Thing` at A and `Thing2` at B, so a right plan replaces `Thing` with `Thing2`. With a name that stays, `gse plan A B` goes like this:

| Moment | What happens |
|---|---|
| 1. `shared.py` of A runs `setdefault` | The table has no `shared_rules`, so `setdefault` enters `shared.py` of A under it |
| 2. `things.py` of A imports `folder` | It gets `folder` of A, and `Things` gets the label `Thing` |
| 3. The load of A ends | `shared_rules` stays in the table, leading to `shared.py` of A |
| 4. `shared.py` of B runs `setdefault` | The table has `shared_rules`, so `setdefault` writes nothing |
| 5. `things.py` of B imports `folder` | It gets `folder` of A, and `Things` gets the label `Thing`, where B's code gives `Thing2` |
| 6. The plan compares the two graphs | Both have `Thing` on `things/one.yaml` |

The load of B runs two versions of `folder`: B's `shared.py` builds `Parts` with its own, and `things.py` builds `Things` with A's. The plan has exit status 0:

```
  (no state changes)
```

What follows from such a plan:

- `gse apply` makes a plan's changes and moves the **ledger**, the node in the database that records which commit the graph reflects, to the plan's target, also when the plan holds no changes. It moves the ledger to B and leaves `things/one.yaml` labelled `Thing`.
- `gse check` compiles the ledger's commit in a process of its own and compares it with the database. It exits with status 1 and names the difference:

  ```
    (things/one.yaml) label Thing2: in the commit alone
    (things/one.yaml) label Thing: in the database alone
  ```

Three forms of commit B would give a wrong plan without an error:

| Commit B, after a commit A that sets `shared_rules` | `gse plan A B`, if names stayed | A process of its own compiles B | After `gse apply` |
|---|---|---|---|
| A and B set the name with `setdefault`, and B changes the shared code | `(no state changes)`, exit status 0 | The graph of B's code | The database holds the graph of A's code under the commit id of B |
| B no longer sets the name, and `things.py` still imports it | The same | `ModuleNotFoundError: No module named 'shared_rules'` | The ledger is at a commit that does not compile |
| B sets the name in a module that sorts after `things.py`, such as `manifests/z_shared.py` | The same | The same error | The same |

![If the name shared_rules that the load of commit A set were still in sys.modules when commit B loads, B's things.py would run A's folder, things/one.yaml would keep the label Thing where B gives Thing2, and the plan would show no change.](diagrams/shared-code-name-kept.svg)

## 7. A second name lasts until its load ends

The loader does two things:

1. When `load_rules` returns or raises, it removes from `sys.modules` every name that leads to one of the modules that the load ran. It finds those names by comparing each entry of the table with the modules it holds.
2. Each manifest module runs with the loader's own `__import__`, the function that every `import` statement calls and that `importlib.import_module` leads to in a manifest. It refuses an import that leads to a manifest module of another compile, which another thread that loads at the same time can have put under the name. It recognises such a module by its `__name__`, such as `graphstage_manifests.shared`, which is a `str` subclass that also holds the number of its load.

The moments of the pair that change:

| Moment | If names stayed | What the loader does |
|---|---|---|
| 3. The load of A ends | `shared_rules` stays, leading to `shared.py` of A | The loader removes `shared_rules` |
| 4. `shared.py` of B runs `setdefault` | Writes nothing | Finds no entry, and enters `shared.py` of B |
| 5. `things.py` of B imports `folder` | `folder` of A, label `Thing` | `folder` of B, label `Thing2` |

The plan gives what a process of its own gives:

```
Phase 2 — set props / flip labels:
  + (things/one.yaml):Thing2
  - (things/one.yaml):Thing
```

In the other two forms of commit B, the plan stops with the error that B gives on its own, and exit status 2:

```
Errors (plan is UNAPPLIABLE):
  x MANIFEST_LOAD_ERROR manifests/things.py: ModuleNotFoundError: No module named 'shared_rules'
      rule: manifests/things.py:1
```

Consequences for authors:

- `setdefault` and the assignment do the same, because every load starts with no second name.
- An `import` of the name inside a method that the compile calls after the load, such as `matches`, runs when the name is gone. The loader's `__import__` refuses it before Python looks for a module of that name. It fails in every process, also for a name with a dot, such as `shared.rules`, and for a name that an installed module has, such as `json`:

  ```python
  class Things(NodeManifest):
      label = "Thing"
      identity = PathIdentity()

      def matches(self, ctx):
          from shared_rules import PREFIX

          return ctx.path.startswith(PREFIX)
  ```

  ```
    x RULE_ERROR things/one.yaml: ImportError: 'shared_rules' is a second name of manifests/shared.py, and it lasts until the manifests of the commit have loaded; import it at the top of the manifest module
        rule: manifests/things.py:9
  ```

  With the import at the top of `things.py`, `matches` reads the module of its own commit.

![The loader removes shared_rules from sys.modules when each load ends, so commit B's things.py imports folder from B and the plan replaces Thing with Thing2; an import that leads to a manifest module of another compile is refused.](diagrams/shared-code-name-removed.svg)

### Threads

`gse` compiles in one thread. A program that calls `Compiler.compile` or `Compiler.plan` from several threads at once has one `sys.modules` for all of them:

- The loader's own name for a running module is a key that matches only in the thread that runs the module, so two threads can run `manifests/shared.py` of two commits at once.
- A second name has one entry for the process, which leads to the module of whichever thread wrote it last.

Two threads that compile A and B at once, with the name set by an assignment, can interleave like this:

| | Thread 1, loading A | Thread 2, loading B |
|---|---|---|
| 1 | `shared.py` of A sets `shared_rules` | |
| 2 | | `shared.py` of B sets `shared_rules`, which then leads to B's module |
| 3 | `things.py` of A imports `folder` from `shared_rules` | |

The import of row 3 would give thread 1 B's `folder`, and the graph of A B's label `Thing2`. The loader refuses it:

```
ImportError: 'shared_rules' leads to manifests/shared.py as another compile ran it, with the rules of that commit; a second name serves one compile, so compile commits whose manifests share code one at a time
```

When thread 2's load has ended and removed the name first, the import fails with `ModuleNotFoundError: No module named 'shared_rules'`. The commit is valid either way, and compiling it again alone gives its graph.

How often threads interleave depends on how often Python switches between them:

| 300 rounds of two threads | Right graphs | An error for a valid commit | A wrong graph |
|---|---|---|---|
| Python's default, a switch every 5 ms, which is longer than a load of two small modules | 300 | 0 | 0 |
| A switch every microsecond | About a third | About two thirds | 0 |

## 8. Which classes a module declares

The second question is what a module gets when it names a class that a factory of another module built. It rests on how the loader collects the classes of a module.

After a module runs, the loader looks at each of its top-level names that is bound to a subclass of `NodeManifest` or `GraphRules`, and decides whether the module declares that class:

| The class | Does the module declare it? |
|---|---|
| A `class` statement of the module built it | Yes |
| A function of an installed package built it | Yes |
| The module imported it from a package | No, it is the package's. A subclass of it is a declaration |
| A `class` statement of an earlier manifest module built it | No, it is the earlier module's |

The loader marks each class with the manifest module whose `class` statement built it, whichever module called the code that holds the statement. A class that a function of an installed package built has no such mark, and belongs to the module that binds it to a name. The `class Folder` statement inside `folder` is a statement of `shared.py`, so every class that `folder` returns is a class of `shared.py`:

| Line in `manifests/things.py` | Which statement built the class | Result |
|---|---|---|
| `class Things(folder("Thing", "things/")): pass` | The `class` statement of `things.py`, on top of the class that `folder` returns | The manifest `things.Things` |
| `Things = folder("Thing", "things/")` | The `class` statement inside `folder`, in `shared.py` | Nothing that `things.py` declares |

A class that no module declares has no effect on the graph. A loader that ignored the second line would leave the label `Thing` out of the graph. The loader therefore makes such a name a `MANIFEST_LOAD_ERROR`, with one exception, which step 10 describes.

With `folder` defined in `things.py` itself, `Things = folder("Thing", "things/")` declares the manifest `things.Things`, because the `class` statement inside `folder` is then one of `things.py`.

![A class belongs to the module whose class statement built it: class Things(folder(...)): pass in things.py builds a manifest of things.py, and Things = folder(...) names a class that the class statement inside folder, in shared.py, built.](diagrams/shared-code-class-owner.svg)

## 9. If any subclass excused the name

Naming a base class and then subclassing it is ordinary Python, and one manifest is what this author means:

```python
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    flatten = ("size",)
```

`Things` extends `Base` with one more setting, and keeps its label and its files. With `flatten = ("size",)`, a field such as `size: {height: 3}` becomes the property `size_height`, where the default gives an error, because no property holds a mapping.

The same shape can hold a mistake. This author means two manifests:

```python
from shared_rules import folder

Things = folder("Thing", "things/")


class Special(Things):
    label = "Special"

    def matches(self, ctx):
        return ctx.path.startswith("things/special/")
```

A loader that took every class with a subclass for a base would load `Special` alone, with exit status 0:

| Data file | The author expects | Such a loader gives |
|---|---|---|
| `things/one.yaml` | A node labelled `Thing` | No node |
| `things/special/two.yaml` | A node labelled `Thing` and `Special` | A node labelled `Special` |

From a commit that declares both, the plan to this one would delete a node and remove a label:

```
Phase 2 — set props / flip labels:
  - (things/special/two.yaml):Thing
Phase 5 — delete nodes:
  - (things/one.yaml :Thing)
Warnings:
  ! UNCLAIMED_FILE things: one.yaml is not loaded, because no manifest takes it (correct its path, or the `identity`, `layout` or `matches` of a manifest, or name it in ignore_paths)
```

The warning names the file that became no node. Nothing names the label that `things/special/two.yaml` lost, and `gse check` finds the database equal to its commit.

![manifests/things.py names Things = folder(Thing, things/) and subclasses it as Special with its own label and matches: the author expects things/one.yaml as a Thing and things/special/two.yaml as a Thing and a Special, and a loader that any subclass satisfies would load Special alone, so one.yaml would be no node and two.yaml would lose Thing.](diagrams/shared-code-subclass-only.svg)

## 10. A top-level name needs a class that stands for its class

When a top-level name leads to a class that an earlier module made, the loader leaves the name alone only when a declared class **stands for** it: the graph then loses nothing when the class itself is left out. A manifest stands for a class when it is the class, or when it extends it and

- gives the same labels;
- has the same `layout`, the form that a record of the kind has on disk, unless the class has neither a `layout` nor an `identity`;
- inherits `matches`.

For a class of `GraphRules`, extending it is enough. Classes without a label, such as abstract ones, need nothing that stands for them.

The labels and the layout are read from an instance of each class, as the compile reads those of a manifest. When making an instance of the shared class fails, as for a base whose `__init__` raises unless the instance is of a subclass, the loader takes what its body or a base declares.

The manifest can belong to the same module or to a module before it, so `from shared_rules import *`, which binds the name `Parts` in `things.py`, still loads: the manifest `Parts` of `shared.py` stands for itself.

Any other name for such a class is a `MANIFEST_LOAD_ERROR`:

```
  x MANIFEST_LOAD_ERROR manifests/things.py: Things is a class that manifests/shared.py made, and no class of the commit extends it with its labels, its layout and its matches unchanged; to declare it here, subclass it (`class Things(...): pass`), and `del Things` removes a name that is not meant as a declaration
```

| `manifests/things.py`, after `from shared_rules import folder` | Result |
|---|---|
| `class Things(folder("Thing", "things/")): pass` | The manifest `things.Things` |
| `Base = folder("Thing", "things/")`, and a `class Things(Base)` that sets `flatten` | The manifest `things.Things`, which stands for `Base` |
| `Things = folder("Thing", "things/")` alone | The error |
| `Things = folder("Thing", "things/")`, and a `class Special(Things)` with its own `label`, `layout` or `matches` | The error |

![The loader leaves a name for a class with a label that another module made alone only when a declared class is that class, or extends it with the same labels, the same layout and the matches it inherits; otherwise the module is a MANIFEST_LOAD_ERROR.](diagrams/shared-code-stands-for.svg)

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
```

### Correct modules that are refused

The loader cannot tell a base that is meant to stay out of the graph from a forgotten manifest, so it also refuses modules whose authors mean one manifest:

| Module | Its author means | Correction |
|---|---|---|
| `Base = folder("Thing", "things/")`, and a `class Tools(Base)` with `label = "Tool"` | One manifest, `Tools`, with the label replaced | `del Base` after the subclass, or the call inside the statement: `class Tools(folder("Thing", "things/")):` |
| `Base = folder("Thing", "things/")`, and a `class Things(Base)` whose `matches` returns `super().matches(ctx) or ctx.path.startswith("stuff/")` | One manifest that matches more files | `del Base` after the subclass |

### The mistake that still loads

The loader compares the labels and the layouts of the two classes, checks that both use the same `matches` function, and runs neither `matches`. A subclass that keeps all three and changes a value that `matches` reads still stands for its base, as with a `folder` that keeps the prefix on the class:

```python
def folder(name, start):
    class Folder(NodeManifest):
        label = name
        identity = PathIdentity()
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

`gse plan` exits with status 0 and makes a node of `stuff/two.yaml` alone. A warning names the file that only `Base` matches:

```
Phase 1 — create nodes:
  + (stuff/two.yaml :Thing) props: name
Warnings:
  ! UNCLAIMED_FILE things: one.yaml is not loaded, because no manifest takes it (correct its path, or the `identity`, `layout` or `matches` of a manifest, or name it in ignore_paths)
```

## 11. Code kept from another compile

Manifest code can also leave a function or a class in a place that outlives the load. The loader removes none of these places:

- an attribute of an installed package;
- the builtins, the names that every module sees without an import, such as `len`;
- a `sys.modules` name that leads to an object other than the module itself.

For example, these two modules share `folder` through the builtins in place of a second name, which works in the first load of a process:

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

In the second load, the `folder` of the first is still in the builtins, and the loader stops the compile. In `gse plan A B`, where B changes `folder`, B would get the `folder` of A in the same way:

```
  x MANIFEST_LOAD_ERROR manifests/things.py: when it runs for the second time in one process, RuntimeError: a function of manifests/shared.py from another compile built the class folder.<locals>.Folder in this one, with the rules of that commit; manifest modules share code under a second name, which an `import` statement reads
      rule: manifests/shared.py:9
```

The loader refuses three of the ways in which kept code would give a commit the rules of another. Each is a `MANIFEST_LOAD_ERROR` whose message says that the class holds the rules of another commit:

- a kept function that builds a class of rules with a `class` statement, as in the example;
- a class, made by a `class` statement or by `type(...)`, on a base that a `class` statement of another compile built;
- a top-level name for a kept class that a `type(...)` call of another compile made, such as `type("Things", (NodeManifest,), {"label": "Thing", "matches": in_things})` with a function `in_things` of the module.

The loader does not check other kept code. In each row, commit B changes the label to `Thing2` or a prefix, and `gse plan A B` differs from a process of its own:

| Kept code | `gse plan A B` |
|---|---|
| A class that a `class` statement built, bound to a top-level name: `Things = folder("Thing", "things/")` in a `things.py` that defines `folder` itself, where `folder` keeps its classes in a package and returns one of an earlier compile | An error in the compile of A, because its second load gets the class of the first: `TWO_ANSWERS` with another manifest in `things.py`, and `declares neither a NodeManifest nor the GraphRules of the graph` without one |
| A class that `type(...)` made from the code of packages alone, which a package hands back to the module: `type("Things", (Folder,), {"label": "Thing", "prefix": "things/"})` with a `Folder` of an installed package that defines `matches` | No state changes: the loader takes the class for the module's own, with the label of A |
| A `class` statement on a base that a kept function made with `type(...)`: the modules of the example, where `folder` returns `type(name, (NodeManifest,), {"label": name, "matches": matches})` | No state changes: the class gets the label and `matches` of A |
| A kept function that builds no class, or a value: `sys.modules.setdefault("shared_rules", types.SimpleNamespace(under=under))`, where `under(path)` tests a prefix | No state changes: the function runs with the code of A |
| A module read from `sys.modules["shared_rules"]` | Right in one thread, where it is the module of the running load. In threads, a function that builds no class can run with another commit's code |

A loop at the top level of a module, such as `for kind in Rules.__subclasses__():` over a class `Rules` of a package, can leave a top-level name on a class of an earlier compile: `__subclasses__()` lists the classes of earlier compiles until Python's garbage collector frees them, and `kind` stays on the last class listed. The name then counts as any other top-level name for a kept class. A loop inside a function leaves no top-level name.

## 12. Rules for authors

Each rule, with what happens when it is broken:

1. The sharing module gives itself the name at its top level: `sys.modules["shared_rules"] = sys.modules[__name__]`, or the same with `setdefault`. Another object under a `sys.modules` name stays for the process, and a later compile can run its code without an error.
2. In every commit, the sharing module sorts before each module that imports the name. Otherwise the importing module gets `ModuleNotFoundError: No module named 'shared_rules'`. A name that starts with an underscore, such as `manifests/_shared.py`, sorts before every name in lower case.
3. The sharing module declares a manifest, which may be abstract, or the `GraphRules`, or is an `__init__.py`. Otherwise: `manifests/helpers.py: declares neither a NodeManifest nor the GraphRules of the graph; put what it holds into a module that declares one, such as that of a base class`.
4. The `import` of the name stands at the top of the importing module. Inside a method, such as `matches`, it fails.
5. A class from a shared factory becomes a manifest through a `class` statement: `class Things(folder("Thing", "things/")): pass`. A plain name for the class is an error, unless a declared class stands for it.
6. No package attribute, builtin or object in `sys.modules` carries a class, a function or a value of a manifest module from one compile to the next. Otherwise the later compile gets an error, or, in the cases that the loader does not check, a wrong graph without one.
7. A module that starts with `from __future__ import annotations` and reads the type hints of its own classes does so at its top level: `HINTS = typing.get_type_hints(Fields)`. Python looks the names of the hints up in `sys.modules`, where the module stands only while it loads. Inside a method, such as `project`, the call raises a `NameError`.
8. A program that compiles in threads compiles commits whose manifests share code one at a time, or compiles again after a `MANIFEST_LOAD_ERROR`.

The `import` of the name can take these forms:

| Form | Result |
|---|---|
| `from shared_rules import folder`, or `from shared_rules import *` | Works |
| A name with a dot, `sys.modules["shared.rules"] = sys.modules[__name__]`, read with `from shared.rules import folder` | Works |
| `importlib.import_module("shared_rules")` at the top of the module | Works, under the same checks as an `import` statement |
| `import shared.rules` | `ModuleNotFoundError: No module named 'shared'`: `import shared.rules` binds the name `shared`, so Python imports `shared` as well |
| A name that another module has, such as `json` | Works during the load. When the load ends, the loader removes the name: an `import json` inside `matches` then fails, and code outside the manifests imports the real `json` again |

The reference has the short form of these rules under [How modules are loaded](../SPEC.md#how-modules-are-loaded).

## Designs for the two questions

Each option starts from a loader that leaves second names in place and lets any subclass excuse a top-level name, as in steps 6 and 9. Option 2 of each question is what the loader does. Sizes: S is under a day, M a few days, L a week or more.

### How long a second name lasts

#### Option 1: leave the code, and rule out the three forms of step 6 in the reference

The reference gains two rules: set the name with an assignment, and keep the sharing module ahead of the importing modules in every commit.

![Option 1 of the first question: the name shared_rules from the load of A stays in sys.modules for the load of B, and two rules in the reference rule out the commits for which that gives a wrong plan.](diagrams/shared-code-names-option-1.svg)

- **Gives**: a loader without code for second names.
- **Costs**:
  - `gse plan` still writes a plan with 0 errors for a commit that breaks a rule. After the apply, the database differs from its commit, or the ledger is at a commit that does not compile, and only `gse check` reports it.
  - `setdefault` reads as the careful way to set a name, and is the form that breaks.
  - Threads run each other's shared code, mostly without an error.
- **Size**: S.

#### Option 2: each load removes its second names when it ends (what the loader does)

`load_rules` removes the second names of its load when it ends, and the `import` statement of a manifest module refuses a manifest module of another compile.

![Option 2 of the first question, which the loader follows: each load removes its second names from sys.modules when it ends, and an import that leads to a manifest module of another compile is refused.](diagrams/shared-code-names-option-2.svg)

- **Gives**:
  - A plan gives for the target commit what a process of its own gives, in all three forms of commit B.
  - `setdefault` and the assignment behave alike.
  - A thread that imports the name with an `import` statement gets the graph of its own commit or an error.
- **Costs**:
  - Threads that compile at once and share code can get an error for a valid commit.
  - An `import` of the name inside a method fails.
  - The loader removes only the names that lead to the modules of its own load. Another object under a name stays.
  - Sharing still depends on path order and on one table for the whole process.
- **Size**: S, up to two days with the check for threads and its tests.

#### Option 3: refuse second names, so that shared code goes in an installed package

After each module's run, the loader looks for other entries of `sys.modules` that lead to the module, removes them, and raises a `MANIFEST_LOAD_ERROR` whose message says to put shared code in an installed package.

![Option 3 of the first question: the loader refuses a module that enters itself in sys.modules under a second name, and shared code moves to an installed package outside the commit.](diagrams/shared-code-names-option-3.svg)

- **Gives**:
  - A plan and a process of its own agree, because every commit that sets a second name is refused.
  - The second question has no case left: a class that a function of an installed package built belongs to the module that names it.
- **Costs**:
  - A commit has no way left to share manifest code. An installed package is outside the commit, so one commit can compile to another graph with another version of the package.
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
  - A read of `sys.modules["shared_rules"]` stops finding the module once it has run.
  - A name with a dot, such as `shared.rules`, and a name that another module has, such as `json`, need a rule each.
- **Size**: M.

#### Option 5: imports between manifest modules that the loader resolves from the commit

`from . import shared` runs `manifests/shared.py` of the same load, ahead of its turn if need be. Manifest modules stop writing to `sys.modules`, and a module that leaves itself there under another name is refused. A module of helpers that declares nothing becomes legal.

![Option 5 of the first question: from . import shared in things.py runs manifests/shared.py of the same commit, and manifest modules stop writing to sys.modules.](diagrams/shared-code-names-option-5.svg)

- **Gives**:
  - The author writes an ordinary import.
  - Path order, earlier compiles and threads stop mattering.
  - Shared code stays part of the commit.
- **Costs**:
  - It takes a few days to a week, for loading on demand, import cycles, helper modules, packages under `manifests/`, and the rule for which module owns a class that a shared function builds, which the second question would have to settle again.
  - It adds a public surface to keep.
- **Size**: M to L.

#### Option 6: compile each commit in a process of its own

`Compiler.plan`, which `gse plan` runs, compiles the two commits in two child processes and compares what they return.

![Option 6 of the first question: gse plan compiles commit A and commit B in two child processes, each with a sys.modules of its own, and compares the two graphs.](diagrams/shared-code-names-option-6.svg)

- **Gives**:
  - Each commit compiles in a new interpreter, so nothing that its manifests or an installed package keep in a process reaches the other commit.
  - For `gse plan`, the cases of step 11 close too: code kept in a package attribute, the builtins or an object under a name stays in the child that kept it.
- **Costs**:
  - A compiler evaluates a file that two commits share once. Two children evaluate it twice, and each hands its whole graph to the parent.
  - A program that calls `Compiler.compile` itself still compiles in one process.
  - Each child adds about 0.1 s to a plan for its start.
- **Size**: L.

#### Why the loader follows option 2

- It makes `gse plan A B` give what a process of its own gives in all three forms of commit B, at size S. Under option 1 those plans stay wrong, with exit status 0.
- It keeps a way for a commit to share manifest code. Option 3 moves shared code out of the commit, into an installed package.
- A thread that imports the name gets the graph of its own commit or an error.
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

The reference says that a name for a class from another module's factory declares nothing, also beside a subclass, and that the subclass alone sets the label and the files. A test pins what such modules load as.

![Option 1 of the second question: the loader leaves Things = folder(...) alone because Special extends it, and loads Special alone, so things/one.yaml is no node and two.yaml has only the label Special, with exit status 0; a module whose Things extends a named Base loads one.yaml as a Thing.](diagrams/shared-code-class-option-1.svg)

- **Gives**: every module that names a base and subclasses it loads.
- **Costs**:
  - The mistake of step 9 passes with exit status 0. A warning names a file that became no node, and nothing names a lost label.
  - The same two lines give two manifests with `folder` defined in the module itself or in an installed package, and one manifest with a shared `folder`, and only the reference says so.
- **Size**: S.

#### Option 2: refuse the name unless a declared class stands for the class (what the loader does)

The name is left alone when a manifest is the class, or extends it with the same labels, the same layout and the `matches` it inherits. Every other name for such a class is the `MANIFEST_LOAD_ERROR` of step 10.

![Option 2 of the second question, which the loader follows: Special extends Things with another label and its own matches, so no manifest stands for Things and the module is a MANIFEST_LOAD_ERROR, while a module whose Things keeps the label and matches of a named Base still loads.](diagrams/shared-code-class-option-2.svg)

- **Gives**:
  - The mistake is an error that names the module, the class and the correction, before anything reaches the database.
  - A module that names a base and subclasses it once still loads.
- **Costs**:
  - Correct modules are refused, such as a named base whose subclass replaces the label or widens `matches`, and `del Base` corrects each.
  - One form of the mistake still loads, with a warning when it leaves a file without a node.
- **Size**: S.

#### Option 3: refuse every top-level name for a class that another manifest module made

The loader drops the exception for a subclass in the same module. A name stays legal when an earlier module declares the class or a subclass of it, so `from shared_rules import *`, which also binds `Parts` in `things.py`, still loads.

![Option 3 of the second question: any top-level name for a class that another manifest module built is a MANIFEST_LOAD_ERROR, also a named base that a subclass keeps whole.](diagrams/shared-code-class-option-3.svg)

- **Gives**:
  - The shortest rule: a `class` statement is the one way to declare another module's class.
  - Every form of the mistake is an error, the one that option 2 still loads included.
- **Costs**: it refuses modules that load to the right graph, such as `Base = folder("Thing", "things/")` with a `class Things(Base)` that sets `flatten`. Their authors write the call inside the `class` statement, or add `del Base`.
- **Size**: S.

#### Option 4: report it as a compile warning

The module loads, and for each name that option 2 refuses, the loader passes the compiler a note that becomes a warning in the plan. `load_rules` returns the rules or raises an error, so the loader needs a second way to reach the compiler.

![Option 4 of the second question: the module that names Things and subclasses it as Special loads, and the plan carries a warning about the name, with exit status 0; a module whose Things stands for a named Base loads with no warning.](diagrams/shared-code-class-option-4.svg)

- **Gives**:
  - No correct module stops loading.
  - The warning shows in what `gse plan` prints, in its summary count and in `plan.json`.
- **Costs**:
  - `gse plan` exits with status 0 and `gse apply` applies a plan with warnings, so a script that goes by the exit status loads the wrong graph.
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
  - `Base = folder(...)` with a `class Things(Base)` becomes two manifests that take the same files. The settings of both apply, so a subclass cannot replace one of its base: with `flatten = ("size",)` in the base and `flatten = {"size": ""}` in the subclass, a node gets both `size_height` and `height`.
  - The loader has to tell a class that `folder` builds while `things.py` runs from one that `shared.py` built for itself, such as `Parts`, which `things.py` can import by name. A `folder` that caches its classes and returns one class to two modules gives that class two owners.
- **Size**: M.

#### Why the loader follows option 2

- The mistake of step 9 becomes an error that names the module, the class and the correction, before anything reaches the database. Options 1 and 4 let it through with exit status 0.
- A named base with a subclass that adds settings and keeps the labels, the layout and `matches` still loads, as ordinary Python does. Option 3 refuses it, and option 5 gives it another meaning.
- The price is correct modules that are refused, each corrected by `del Base`, and one form of the mistake that still loads.

#### What would make another option the better one

| If | Then |
|---|---|
| Second names are refused, as option 3 of the first question does | The question falls away |
| Nobody will write manifest modules that share a factory | Option 1 is enough, and option 2 stays a cheap guard |
| A correct module that is refused is worse than a mistake that passes | Option 1 or 4 |
| Every form of the mistake should be an error, at the price of refusing more correct modules | Option 3 |
| `Things = folder(...)` should declare a manifest wherever `folder` is defined | Option 5 |
