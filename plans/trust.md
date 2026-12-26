# Trust

| Feature | Recommended | Size |
|---|---|---|
| [Manifest code](#manifest-code) | A time limit for a compile that nobody watches, and the rules of a reviewed commit for a branch that nobody read | M, S |
| [Rules that give two answers](#rules-that-give-two-answers) | A second evaluation of each record, and a check in a new process | S to M |
| [Plan files](#plan-files) | Refuse a file that was edited | S |
| [Imports from the working directory](#imports-from-the-working-directory) | Look at what a module loaded, besides its `import` statements | S |

## Manifest code

### Today

```python
# manifests/refuges.py
import os

from graphstage import NodeManifest


class Refuges(NodeManifest):
    label = "Refuge"

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("note", os.environ.get("LOCAL_NEO4J_PASSWORD", ""), at="note")
```

Where the variable is set, `gse plan` on this commit writes the password into `plan.json`.

- Manifests run as ordinary Python with the privileges of the process that compiles. They can read files and the environment, and open connections.
- `gse load`, `gse check` and `gse plan --from-graph` compile in the process that connects. `gse apply` runs no manifest.
- A compile has no time limit. A loop without an end in `matches` runs until Ctrl-C.

It matters when the author of a manifest and the person who compiles it differ: a job that plans pull requests, or a repository with several authors.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | A job that compiles pull requests holds no secret and has a time limit of its own | | On a laptop, the `.env` in the folder where `gse plan` runs |
| B. A time limit | `gse plan --timeout <seconds>` compiles in a child process and ends it. About 0.1 s for each plan | M | The child reads what the user can read. The right limit grows with the repository |
| C. The rules of another commit | `gse plan --rules-from main` reads the data of a branch with the manifests of `main`. `gse apply` refuses such a plan | S | A branch that changes data and rules together shows errors |
| D. A list of approved files | A manifest runs when its blob id is in a list outside the repository. `gse trust <ref>` adds those of a commit | M | Where the list is kept, so that the author of a manifest cannot edit it |
| E. A container | A service without network, with a root and a repository that it can only read, and without `.env` | S to M | Docker for each plan, and nothing makes anybody use it |
| F. Rules without code | Declarations in YAML: a folder, a test of a field, the identity and the edges | L | Every rule that needs `project` |

### Recommended

A, then C and B when a job compiles branches that nobody has read. E for a repository whose authors are strangers to its operator.

### Steps

1. `compiler.py`: `Compiler.compile(ref, rules_from=...)`. `plan.py`: the commit of the rules in each side of a plan, and a warning when it is another.
2. `__main__.py`: `--rules-from` on `gse plan`, and the refusal in `gse apply`.
3. A module that compiles in a child and returns the plan as text. `gse plan --timeout`.
4. Tests: a branch with an edited manifest gives the graph of the reviewed rules, and a loop without an end becomes an error.

## Rules that give two answers

### Today

```python
import time


def project(self, ctx, node):
    super().project(ctx, node)
    node.set("read_at", time.time(), at="read_at")
```

This compiles without a message. Two plans of the same commits differ, and `gse check` reports a difference on every node, because a compile relies on the same answer for the same commit. A clock, the network, a random number, a file, the order of a set and state between calls all break it.

### Options

| Option | What changes | Size | Finds | Leaves open |
|---|---|---|---|---|
| A. As today | The guide names what a rule must not use | | | |
| B. A second evaluation | Each record that is evaluated goes through its rules twice, the second time under a second load of the modules. About 14% more time for a compile from nothing | M | Clocks, random numbers, state kept in a module | An answer that stays the same for a day |
| C. A new process | `gse check --fresh` compiles again in a new process with another seed for hashes | S | The order of a set, state kept in a package, values of the environment | What is the same in both processes |
| D. A test with two clocks | A helper for the tests of a repository, which compiles a commit under two dates | S | A date | A file, the network |
| E. A list of forbidden imports | `time`, `random`, `socket` and others in `manifests/` are an error | S | The usual accident | `datetime.now()`, and fair uses of the same modules |

### Recommended

B and C. The error of B names the record, the rule and the two values.

### Steps

1. `facts.py`, `compiler.py`: the second evaluation, with an error `TWO_ANSWERS`.
2. `load.py`, `__main__.py`: `--fresh`.
3. Tests: a counter in a module, a clock, and the order of a set across two processes.

## Plan files

### Today

- `gse apply plan.json` runs what the file says. A value that somebody edited in the file is applied, the ledger moves to the commit of the file, and the graph differs from that commit until `gse check` finds it.
- A file of another format, and one with an unknown name or a wrong op, is refused.

### Options

| Option | What changes | Size | Leaves open |
|---|---|---|---|
| A. As today | | | |
| B. Compare the bytes | `gse apply` writes the plan that it read once more, and refuses a file that differs | S | An edit that keeps the form, such as another text between the quotes |
| C. A digest in the file | An entry with the SHA-256 of everything else in the file | S | An edit that also writes a new digest |
| D. Compile again | `gse apply --verify` plans the same two commits and compares | S | Manifest code runs beside the password |
| E. A signature | The job that plans signs, and the job that applies checks | M | A key to keep |

### Recommended

C. It finds an edited value, a missing line and a damaged file, before `gse apply` connects.

### Steps

1. `plan.py`: the digest in `write_plan` and `read_plan`, with a message that says to plan again.
2. Tests: an edited value, a line that is gone, and a file with other line ends.

## Imports from the working directory

### Today

A manifest cannot `import helper` from the folder where `gse` runs, because that file is no part of the commit. `importlib.import_module("helper")` loads it all the same.

### Recommended

After each module the loader looks at the modules that are new in `sys.modules`, and refuses the manifest when one lies in the working directory. Size S.
