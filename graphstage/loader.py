"""Loading the rules of a commit.

The rules are part of the commit, so the loader reads `manifests/**/*.py` from
its tree and ignores the working directory. It runs each file in a module of
its own, in the order of the paths, and collects the `GraphRules` class and the
`NodeManifest` classes that the files declare. `rules.py` checks what the
classes declare. `load_rules` reports every problem of every module in one run.

A manifest may import the standard library, graphstage and installed packages.
An import that is relative, or that reads a module from the repository's
working directory, is refused, by an `import` statement and by
`importlib.import_module` alike.

Manifest modules share code through a second name that one of them gives itself
in `sys.modules`. The name serves one call of `load_rules`, which removes it
when it ends, and an import refuses the manifest module of another call.

Manifest code runs with the privileges of the process that compiles, and
without a sandbox, so compile only repositories whose manifests you trust.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import inspect
import os
import re
import site
import sys
import sysconfig
import types
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from functools import cache, cached_property, lru_cache, partial
from importlib.util import resolve_name
from itertools import count
from operator import attrgetter
from pathlib import Path
from threading import get_ident, local

from .errors import RulesError
from .fingerprint import held_packages, imported_packages, namespace_of, rules_id
from .gitio import MANIFESTS, TreeView, is_data_name, join
from .manifest import File, GraphRules, NodeManifest, is_abstract
from .rules import (
    RAISED_BY_RULES,
    Declared,
    Rules,
    dataset_of,
    declared_by,
    declared_rules,
    path_of_code,
    raised_at,
)
from .text import MERGE_CONFLICT, conflict_line, failure, is_unicode

# How messages name what a tree holds at a path.
_ENTRY = {"link": "a symbolic link", "submodule": "a submodule", "file": "a file"}

"""
The attribute with which the loader marks a class that a `class` statement of a
manifest module built: the module's name and the number of its run. A copy of
the class has it too.
"""
_BUILT_IN = "__graphstage_run__"

# What the name of a manifest module starts with, before its path below `manifests/`.
_PACKAGE = "graphstage_manifests."

# The classes that a manifest module extends.
_BASES = (NodeManifest, GraphRules)

# The number of the load that each thread is running, as its attribute `load`.
_RUNNING = local()


def load_rules(tree: TreeView) -> Rules | None:
    """The rules of a commit, and None for a commit that has neither data
    files nor manifest modules.

    Raises RulesError with every problem that the manifests have. A second
    name that a module gave itself in `sys.modules` is gone when the call
    returns or raises, so a later call finds no code of this commit."""
    loading = _Loading(tree=tree)
    root = tree.kind(MANIFESTS)
    other = _in_other_letter_case(tree) if root is None else None

    if root not in (None, "folder"):
        loading.refuse(
            MANIFESTS,
            f"is {_ENTRY[root]} in this commit; rules are read from a folder of regular "
            "files, and links and submodules are not followed",
        )
    elif other is not None:
        loading.refuse(
            other,
            f"holds Python files, and rules are read from {MANIFESTS}/ in lower case; rename the folder "
            f"with `git mv {other} {MANIFESTS}-` and `git mv {MANIFESTS}- {MANIFESTS}`",
        )

    if loading.errors:
        raise RulesError(tuple(loading.errors))

    if not _holds_a_graph(tree):
        return None

    outer = getattr(_RUNNING, "load", None)
    _RUNNING.load = loading.number

    try:
        _run_modules(loading)
        declared = declared_rules(loading)

        if not loading.errors:
            return Rules(**declared, id=_id_of(loading))
    finally:
        _RUNNING.load = outer
        loading.forgotten.update(_forget_second_names(loading.started))

    raise RulesError(tuple(sorted(loading.errors, key=attrgetter("file"))))


def _id_of(loading: _Loading) -> str:
    """The id of the rules, from the packages that the modules name in an
    `import` statement, read with `importlib` or got in another way."""
    packages: set[str] = set()

    for run in loading.runs.values():
        packages.update(run.packages, held_packages(run.namespace))
        packages.update(
            name.partition(".")[0]
            for name, _ in run.imports
        )

    return rules_id(loading.tree.entry(MANIFESTS).oid, packages, loading.is_in_the_checkout)


def _in_other_letter_case(tree: TreeView) -> str | None:
    """A folder of the root such as `Manifests` that holds Python files. A
    disk that ignores letter case shows it as `manifests`."""
    return next(
        (
            name
            for name in tree.folder("")
            if name.lower() == MANIFESTS and any(
                path.endswith(".py")
                for path in _files(tree, name)
            )
        ),
        None,
    )


def _holds_a_graph(tree: TreeView) -> bool:
    """Whether a commit has a manifest module, or a data file outside
    `manifests/`."""
    return any(
        path.endswith(".py") if path.startswith(f"{MANIFESTS}/") else is_data_name(path)
        for path in _files(tree, "")
    )


def _files(tree: TreeView, folder: str) -> Iterator[str]:
    """The paths below a folder that are no folders. The walk goes as far as
    its caller reads it."""
    waiting = [folder]

    while waiting:
        folder = waiting.pop()

        for name, entry in tree.folder(folder).items():
            path = join(folder, name)

            if entry.kind == "folder":
                waiting.append(path)
            else:
                yield path


# --- one load -----------------------------------------------------------------


class _RunName(str):
    """The `__name__` of a manifest module, which the classes made in it carry
    as their `__module__`. Each run of the module has an object of its own,
    which holds the number of the load that ran it. A copy, as in a pickled
    log record, is a plain string."""

    load: int | None = None

    def __reduce__(self):
        return str, (str(self),)


def _path_of(name: str) -> str:
    """The path of the manifest module that runs under a name."""
    return f"{MANIFESTS}/{name.removeprefix(_PACKAGE)}.py"


def _run_name_of(module: object) -> _RunName | None:
    """The name under which the loader ran a manifest module, and None for
    any other value."""
    name = namespace_of(module).get("__name__")

    return name if type(name) is _RunName else None


class _ThreadKey(str):
    """The key of a running manifest module in `sys.modules`, where several
    threads can each have a module of the same name.

    The text of the name leads to the module only in the thread that runs it.
    The module's own `__name__`, which its classes carry, leads there in every
    thread, such as one that the manifest starts."""

    def __init__(self, name: _RunName):
        self.name = name
        self.thread = get_ident()

    def __eq__(self, other):
        if isinstance(other, _ThreadKey):
            return self.thread == other.thread and str.__eq__(self, other)

        return other is self.name or (self.thread == get_ident() and str.__eq__(self, other))

    __hash__ = str.__hash__


@dataclass
class _ModuleRun:
    """One run of a manifest module, and what it left behind."""

    module: types.ModuleType
    name: _RunName
    namespace: dict
    packages: frozenset[str]  # the first part of each name in its `import` statements
    built: list[type] = field(default_factory=list)  # classes of rules, by the module's `class` statements
    imports: dict[tuple, object] = field(default_factory=dict)  # what `__import__` returned
    number: int = field(default_factory=count().__next__)

    @cached_property
    def from_packages(self) -> set[int]:
        """The `id` of each object that the module imported, and of each one
        at the top level of an imported module.

        To be read after the run. A package can make a value when it is asked
        for one, or fail, and the `import` statement has to ask first."""
        imported: list[object] = []

        for (name, fromlist), module in self.imports.items():
            try:
                for value in _read_by_import(module, name, fromlist):
                    imported.append(value)
            except RAISED_BY_RULES:
                continue  # The statement stopped here too, and bound no later name.

        # A module that `sys.modules` or `importlib.util` gave is in the namespace only.
        loaded = set(map(id, list(sys.modules.values())))
        imported.extend(
            value
            for value in self.namespace.values()
            if id(value) in loaded
        )
        found = set(map(id, imported))

        for value in imported:
            if value is not self.module:  # A module can import itself, to name classes in a loop.
                found.update(map(id, list(namespace_of(value).values())))

        return found


@dataclass
class _Loading(Declared):
    """One call of `load_rules`: what the modules have declared so far, and
    what it takes to run them.

    `paths` holds the paths of the commit's manifest modules, `runs` those that
    ran to their end, and `failed` the source of each one that raised.
    `started` holds every run, also one that raised.
    `forgotten` holds the second names that the call removed from
    `sys.modules` when it ended, each with the path of its module."""

    tree: TreeView = field(kw_only=True)
    paths: list[str] = field(default_factory=list)
    runs: dict[str, _ModuleRun] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    started: list[_ModuleRun] = field(default_factory=list)
    forgotten: dict[str, str] = field(default_factory=dict)
    number: int = field(default_factory=count().__next__)

    @cached_property
    def checkout(self) -> Path | None:
        """The repository's working directory, which no manifest imports
        from. A bare repository has none."""
        workdir = self.tree.repo.workdir

        return Path(workdir).resolve() if workdir else None

    def is_in_the_checkout(self, place: str) -> bool:
        """Whether a file or a folder lies in the working directory and
        belongs to no installed package."""
        return self.checkout is not None and _under_the_checkout(place, self.checkout) is not None

    def ran(self, number: int) -> bool:
        """Whether a run of a module, by its number, is one of this load."""
        return any(
            run.number == number
            for run in self.runs.values()
        )

    def home_of(self, cls: type) -> str | None:
        """The path of the earlier manifest module that made a class, which
        carries the name of that run as its `__module__`."""
        made_in = getattr(cls, "__module__", None)

        for path, run in self.runs.items():
            if made_in is run.name:
                return path

        return None


# --- running the modules ------------------------------------------------------


def _run_modules(loading: _Loading) -> None:
    """Run the manifest modules in the order of their paths. A module that
    fails does not keep the later ones from running."""
    loading.paths = sorted(
        path
        for path in _files(loading.tree, MANIFESTS)
        if path.endswith(".py") or loading.tree.kind(path) != "file"  # a link can lead to modules
    )
    cause: dict[str, str] = {}  # from a module to the failed one that it waits for

    for path in loading.paths:
        source = _source(path, loading)

        try:
            run = None if source is None else _run_module(path, source, loading)
        except RAISED_BY_RULES as exc:
            run = None
            loading.failed[path] = source
            waits_for = _failed_module_behind(exc, path, loading)

            line = conflict_line(source) if isinstance(exc, SyntaxError) else None

            if line is not None:
                loading.refuse(path, f"{MERGE_CONFLICT}, line {line}", f"{path}:{line}")
            elif waits_for is None:
                loading.refuse(path, _failure(exc, source), raised_at(exc))
            else:
                cause[path] = cause.get(waits_for, waits_for)

        if run is None:
            loading.incomplete.add(path)

            continue

        before = len(loading.errors)
        classes = _declared_classes(path, run, loading)
        loading.runs[path] = run
        loading.classes.extend(classes)

        if len(loading.errors) > before:
            loading.incomplete.add(path)
        elif not classes and not path.endswith("/__init__.py"):
            loading.refuse(
                path,
                "declares neither a NodeManifest nor the GraphRules of the graph; put what it holds into a module "
                "that declares one, such as that of a base class",
            )

    _count_the_waiting(Counter(cause.values()), loading)


def _source(path: str, loading: _Loading) -> str | None:
    """The text of a manifest module, or None after noting why it has none."""
    kind = loading.tree.kind(path)

    if not is_unicode(path):
        loading.refuse(path, "the file's name is not valid UTF-8")
    elif kind != "file":
        loading.refuse(path, f"is {_ENTRY[kind]}; links and submodules are not followed")
    else:
        try:
            return loading.tree.read(path).decode("utf-8-sig")
        except UnicodeDecodeError:
            loading.refuse(path, "not valid UTF-8")

    return None


def _failure(exc: BaseException, source: str) -> str:
    """The text for an exception that ended a module, with what to write for a
    name or an argument of graphstage. Python shortens the file name of a
    syntax error to what follows the last slash."""
    if isinstance(exc, SyntaxError) and path_of_code(exc.filename):
        return f"{type(exc).__name__}: {exc.msg}, line {exc.lineno}"

    return failure(exc) + _advice_on_a_name(exc, source)


def _advice_on_a_name(exc: BaseException, source: str) -> str:
    """The end of a message about a name of graphstage that a module did not
    import, about a class that the module uses before its end, or about an
    argument that a class of graphstage does not take."""
    import graphstage

    if isinstance(exc, NameError) and exc.name in graphstage.__all__:
        return f"; write `from graphstage import {exc.name}`"

    if isinstance(exc, NameError) and exc.name and re.search(rf"^class {re.escape(exc.name)}\b", source, re.M):
        return (
            "; the definition of that class ends further down: name it by its label in a `target` or a `parent`, "
            'such as Label("Refuge"), and put a base class first'
        )

    if isinstance(exc, TypeError):
        called = re.match(r"(\w+)\.__init__\(\) (?:got an unexpected|takes|missing)", str(exc))
        declared = called and getattr(graphstage, called[1], None)

        if declared:
            return f"; {called[1]} takes {', '.join(inspect.signature(declared).parameters) or 'no argument'}"

    return ""


def _failed_module_behind(
    exc: BaseException,
    path: str,
    loading: _Loading,
) -> str | None:
    """The earlier module that failed and that would have given itself the
    name which an import did not find. The name stands in its source, in
    quotes, since that is how a module writes to `sys.modules`."""
    if not isinstance(exc, ModuleNotFoundError) or not exc.name:
        return None

    written = re.compile(rf"""["']{re.escape(exc.name)}(\.[\w.]+)?["']""")

    return next(
        (
            other
            for other, source in loading.failed.items()
            if other != path and written.search(source)
        ),
        None,
    )


def _count_the_waiting(waiting: Counter, loading: _Loading) -> None:
    """Say at the error of a module how many others wait for it."""
    for number, error in enumerate(loading.errors):
        others = waiting.pop(error.file, 0)

        if others:
            who = "1 module that imports" if others == 1 else f"{others} modules that import"
            were = "was" if others == 1 else "were"
            detail = f"{error.detail} ({who} from it {were} not checked)"
            loading.errors[number] = replace(error, detail=detail)


def _run_module(
    path: str,
    source: str,
    loading: _Loading,
) -> _ModuleRun:
    """Run the source of one manifest module.

    The source is compiled without the `__future__` imports of this file, so
    annotations in a manifest are evaluated unless the manifest opts out
    itself. The module sits in `sys.modules` while it runs, because
    `dataclasses` looks a class's module up there."""
    name = _RunName(f"{_PACKAGE}{dataset_of(path)}")
    name.load = loading.number
    module = types.ModuleType(name)
    parsed = ast.parse(source, f"<{path}>")
    code = compile(parsed, f"<{path}>", "exec", dont_inherit=True)
    run = _ModuleRun(module, name, module.__dict__, frozenset(imported_packages(parsed)))
    module.__dict__["__builtins__"] = _module_builtins(run, loading)
    loading.started.append(run)

    key = _ThreadKey(run.name)
    displaced = sys.modules.get(key)
    sys.modules[key] = module

    try:
        exec(code, module.__dict__)  # noqa: S102 — a manifest is code
        _refuse_held_modules(module, loading)
    except BaseException:
        """
        A later module that imports from this one would find the half of it
        that has run.
        """
        _forget_second_names([run])

        raise
    finally:
        if displaced is None:
            """
            A time limit can end the compile here, and a copy of `sys.modules`
            can bring the key back. It then belongs to no thread.
            """
            key.thread = None
            sys.modules.pop(key, None)
        else:
            sys.modules[key] = displaced

    return run


def _forget_second_names(runs: list[_ModuleRun]) -> dict[str, str]:
    """Remove from `sys.modules` every name that leads to one of these runs,
    and return the names, each with the path of its module.

    A manifest module shares its code under such a name. Left behind, the name
    would lead a later compile of the process to the code of this commit: a
    plan compiles its two commits one after the other.

    The modules are found by their identity, and no other value in
    `sys.modules` is asked anything: asked for its name, a module that
    `importlib.util.LazyLoader` made would run its import."""
    started = {
        id(run.module): run.name
        for run in runs
    }
    forgotten = {}

    for key in list(sys.modules):
        """
        The keys are copied in one step and each module is read by its key.
        A copy of the whole table compares keys, which runs the code of
        `_ThreadKey` and lets another thread change the table meanwhile.
        """
        name = started.get(id(sys.modules.get(key)))

        if name is None:
            continue

        sys.modules.pop(key, None)
        forgotten[str(key)] = _path_of(name)

    return forgotten


def _module_builtins(run: _ModuleRun, loading: _Loading) -> dict:
    """The builtins a manifest module runs with. Two of them are the loader's
    own: the function that every `class` statement calls, and the one that
    every `import` statement calls."""
    return {
        **vars(builtins),
        "__build_class__": _recorded_build_class(run),
        "__import__": _checked_import(run, loading),
    }


def _recorded_build_class(run: _ModuleRun) -> Callable:
    """A `__build_class__` that adds each new class of rules to `run.built`,
    and marks it with the run. What the loader finds there does not depend on
    when the garbage collector runs. Any other class is left out, because a
    method can build one for each record.

    It refuses to build a class of rules while the thread runs another load
    than the module's: a package, a builtin or an object in `sys.modules` has
    kept a function of the module, which would give the commit being compiled
    the rules of another."""

    def build_class(*args, **kwargs):
        cls = builtins.__build_class__(*args, **kwargs)
        gives_rules = _is_rules_class(cls)

        if gives_rules and getattr(_RUNNING, "load", None) not in (None, run.name.load):
            raise RuntimeError(
                f"a function of {_path_of(run.name)} from another compile built the class "
                f"{cls.__qualname__} in this one, with the rules of that commit; manifest "
                "modules share code under a second name, which an `import` statement reads"
            )

        if gives_rules:
            run.built.append(cls)  # A refused class stays out: the other load can still be reading the list.
            type.__setattr__(cls, _BUILT_IN, (run.name, run.number))

        return cls

    return build_class


def _checked_import(run: _ModuleRun, loading: _Loading) -> Callable:
    """An `__import__` that notes each import in `run.imports`.

    A manifest module that calls `importlib.import_module` gets here too.
    Refused are:

    - a relative import;
    - a module that Python found in the repository's working directory. Python
      looks in `sys.path`, which holds the current directory when the compiler
      runs inside the data repository. A module found there is whatever is
      checked out, so one commit would give different graphs on different days;
    - the manifest module of another load, which a thread that compiles another
      commit has under a second name;
    - a second name after the load, when it is gone. The methods of a module
      import through this function too, and an `import` of a second name inside
      `matches` fails in every process, with a message that says where the
      statement belongs."""

    def import_(name, globals=None, locals=None, fromlist=(), level=0):
        advice = _advice_on_import(name, fromlist, loading)

        if level:
            raise ImportError(
                f"a manifest cannot use a relative import: each module under manifests/ is run on its own{advice}"
            )

        if name in loading.forgotten:
            # Python would fail on the package of a dotted name, or import another module.
            raise ImportError(
                f"{name!r} is a second name of {loading.forgotten[name]}, and it lasts until the "
                "manifests of the commit have loaded; import it at the top of the manifest module"
            )

        try:
            module = builtins.__import__(name, globals, locals, fromlist, level)
        except ModuleNotFoundError as exc:
            exc.msg = f"{exc}{advice}"

            raise

        fromlist = tuple(fromlist or ())
        _refuse_other_loads(module, name, fromlist, run.name.load)

        if loading.checkout is not None:
            _refuse_the_checkout(module, name, fromlist, loading.checkout, advice)

        run.imports[name, fromlist] = module

        return checked_importlib if module is importlib else module

    checked_importlib = _checked_importlib(import_)

    return import_


def _checked_importlib(import_: Callable) -> types.ModuleType:
    """What a manifest module gets for `importlib`: its `import_module` and its
    `__import__` go the way of an `import` statement, and everything else is
    Python's own."""

    def import_module(name, package=None):
        # Without a `fromlist` the import of json.tool returns json.
        return import_(resolve_name(name, package), fromlist=("__name__",))

    module = types.ModuleType("importlib", importlib.__doc__)
    module.import_module = import_module
    module.__import__ = import_
    module.__getattr__ = partial(getattr, importlib)

    return module


def _refuse_held_modules(module: types.ModuleType, loading: _Loading) -> None:
    """Raise when a manifest module holds one that was read from the working
    directory without an import, as `importlib.util` can."""
    if loading.checkout is not None:
        for name, value in list(vars(module).items()):
            _refuse_the_checkout(value, name, (), loading.checkout, "")


def _names_in(name: str, fromlist) -> list[str]:
    """The names that one import statement can lead to a module by: `a.b` of
    `import a.b`, and `a`, `a.b` and `a.c` of `from a import b, c`."""
    return [name] + [
        f"{name}.{item}"
        for item in fromlist or ()
    ]


def _advice_on_import(
    name: str,
    fromlist,
    loading: _Loading,
) -> str:
    """What to write in place of an import of another manifest module, as the
    end of a message, and nothing for any other import."""
    for each in _names_in(name, fromlist):
        dataset = each.removeprefix(f"{MANIFESTS}.").strip(".").replace(".", "/")
        path = f"{MANIFESTS}/{dataset}.py"

        if path in loading.paths:
            return (
                f'; to name a class of {path} in a target or a parent, write "{dataset}" or a label, such as '
                f'Label("Refuge"); to use its code, write sys.modules["shared_rules"] = sys.modules[__name__] in '
                "it and import from shared_rules in a module that runs later"
            )

    return ""


def _refuse_other_loads(
    module: object,
    name: str,
    fromlist: tuple[str, ...],
    load: int | None,
) -> None:
    """Raise when an import leads to the manifest module of another load: by
    what `__import__` returned, or by what `sys.modules` holds under a name of
    the statement. A package is asked for no attribute here, since it can make
    a value when it is asked."""
    for found in (module, *map(sys.modules.get, _names_in(name, fromlist))):
        other = _run_name_of(found)

        if other is not None and other.load != load:
            raise ImportError(
                f"{name!r} leads to {_path_of(other)} as another compile ran it, with "
                "the rules of that commit; a second name serves one compile, so "
                "compile commits whose manifests share code one at a time"
            )


def _refuse_the_checkout(
    module: object,
    name: str,
    fromlist: tuple[str, ...],
    checkout: Path,
    advice: str,
) -> None:
    """Raise when an import passes through or binds a module that was read
    from the working directory."""
    for reached in _read_by_import(module, name, fromlist):
        is_a_module = issubclass(type(reached), types.ModuleType)
        place = _place_in_the_checkout(reached, checkout) if is_a_module else None

        if place is not None:
            raise ImportError(
                f"{getattr(reached, '__name__', name)!r} would be read from the working directory "
                f"({place}), which is not the commit being compiled; a manifest may import the "
                f"standard library, graphstage and installed packages{advice}"
            )


def _read_by_import(
    module: object,
    name: str,
    fromlist: tuple[str, ...],
) -> Iterator[object]:
    """What an import statement reads, beginning with what `__import__`
    returned: every package of `import a.b.c`, and `a`, `b` and `c` of
    `from a import b, c`. For `from a import *` the names are in `__all__`."""
    yield module

    if fromlist:
        names = getattr(module, "__all__", ()) if "*" in fromlist else fromlist

        for item in names:
            yield getattr(module, item, None)

        return

    for part in name.split(".")[1:]:
        module = getattr(module, part, None)

        yield module


def _place_in_the_checkout(
    module: types.ModuleType,
    checkout: Path,
) -> str | None:
    """Where under `checkout` the module was read from, as a path relative
    to it, or None for a module from anywhere else."""
    held = namespace_of(module)
    places = [held.get("__file__"), *(held.get("__path__") or ())]

    for place in places:
        found = _under_the_checkout(place, checkout) if isinstance(place, str) else None

        if found is not None:
            return found

    return None


@lru_cache(maxsize=1024)
def _under_the_checkout(place: str, checkout: Path) -> str | None:
    resolved = Path(place).resolve()
    installed = any(
        resolved.is_relative_to(folder)
        for folder in _installed_folders()
    )

    if installed or not resolved.is_relative_to(checkout):
        return None

    return os.path.relpath(resolved, checkout)


@cache
def _installed_folders() -> tuple[Path, ...]:
    """The folders of the standard library, of installed packages and of
    graphstage itself. A virtual environment kept inside the data repository
    puts the first two under the working directory."""
    names = ("stdlib", "platstdlib", "purelib", "platlib")
    found = [
        sysconfig.get_path(name)
        for name in names
    ]
    found.append(site.getusersitepackages())
    folders = {
        Path(folder).resolve()
        for folder in found
        if folder
    }
    folders.add(Path(__file__).resolve().parent)

    return tuple(sorted(folders))


# --- the classes that a module declares ---------------------------------------


def _is_rules_class(value: object) -> bool:
    """Whether a value extends NodeManifest or GraphRules. A lazy object that
    fails when it is asked does not."""
    try:
        return (
            isinstance(value, type)
            and issubclass(value, _BASES)
            and not any(value is base for base in _BASES)
        )
    except RAISED_BY_RULES:
        return False


def _on_a_class_of_another_compile(
    run: _ModuleRun,
    loading: _Loading,
    cls: type,
) -> str | None:
    """The module whose other compile built a base of a class with a `class`
    statement: "this module", or the path of another manifest module. None
    for a class with no such base, and for one that a `class` statement of
    another compile built, which is that compile's own.

    A class on such a base holds the rules of that commit. A package, a
    builtin or an object in `sys.modules` has kept the base, or a thread that
    compiles another commit has it."""
    built = vars(cls).get(_BUILT_IN)

    if built is not None and built != (run.name, run.number):
        return None

    for base in cls.__mro__:
        module, number = vars(base).get(_BUILT_IN, (None, None))

        if module == run.name and number != run.number:
            return "this module"

        if module is not None and module != run.name and not loading.ran(number):
            return _path_of(module)

    return None


def _made_by_a_call_of_another_compile(cls: type) -> str | None:
    """The path of the manifest module that names itself on a class which no
    `class` statement built, and None for any other class.

    For a class that belongs neither to the module that binds it nor to a
    module of its load. A function of another compile made it, and nothing
    tells whether it did so in this run."""
    made_in = getattr(cls, "__module__", None)

    if _BUILT_IN in vars(cls) or not isinstance(made_in, _RunName):
        return None

    return _path_of(made_in)


def _is_own(run: _ModuleRun, cls: type) -> bool:
    """Whether a class that a manifest module binds is its own and not a
    package's.

    The module's are the classes that its `class` statements built, and the
    copies and subclasses of these that a decorator returns. The package's are
    those that the module imports, those at the top level of a module that it
    imports, and those that stand where their `__module__` and `__qualname__`
    say. Any other is the manifest module's, such as one that a function of
    the package made.

    A class that a call in a manifest module made carries the name of that
    module. It is this module's when the name is the same and none of its
    functions is code of another compile, since a package can keep a class and
    hand it back in a later one."""
    for base in cls.__mro__:
        module, number = vars(base).get(_BUILT_IN, (None, None))

        if module == run.name:
            return number == run.number  # Python or a package can hand back a class of another run.

    made_in = getattr(cls, "__module__", None)

    if isinstance(made_in, _RunName):
        return made_in == run.name and not _code_of_another_load(cls, run)

    if id(cls) in run.from_packages:
        return False

    try:
        return attrgetter(cls.__qualname__)(sys.modules[made_in]) is not cls
    except RAISED_BY_RULES:
        return True  # No such module or name, or a module whose `__getattr__` fails.


def _code_of_another_load(cls: type, run: _ModuleRun) -> bool:
    """Whether a class, or a base of it, holds a function that a manifest
    module of another load defined."""
    made_in = (
        function.__globals__.get("__name__")
        for base in cls.__mro__
        for value in list(vars(base).values())
        for function in _held_functions(value)
        if type(function) is types.FunctionType
    )

    return any(
        type(name) is _RunName and name.load != run.name.load
        for name in made_in
    )


def _held_functions(value: object) -> tuple:
    """The functions of a property, that of a static or class method, or the
    value itself. The value is known by its type, since a lazy object can run
    code when it is asked what it is."""
    kind = type(value)

    if issubclass(kind, property):
        return value.fget, value.fset, value.fdel

    return (value.__func__ if issubclass(kind, (staticmethod, classmethod)) else value,)


def _gives_rules(cls: type) -> bool:
    """Whether the graph would change without a class: it is the rules of the
    graph, or a manifest with a label. The label is read from an instance, as
    a manifest's is, and a class that fails when it is asked counts."""
    if issubclass(cls, GraphRules):
        return True

    try:
        instance = cls()

        return instance.label is not None or instance.labels is not None
    except RAISED_BY_RULES:
        return True


def _labels_and_layout(cls: type) -> tuple[frozenset[str], object]:
    """The labels and the layout of a manifest class, read from an instance.
    For a class that fails when it is made, such as a base that refuses to be
    a manifest itself, they are those that its body or a base declares."""
    names = ("label", "labels", "layout", "identity")

    try:
        instance = cls()
        label, labels, layout, identity = [
            getattr(instance, name)
            for name in names
        ]
    except RAISED_BY_RULES:
        label, labels, layout, identity = [
            declared_by(cls, name)
            for name in names
        ]

    if layout is None and identity is not None:
        layout = File()

    return frozenset(labels if label is None else [label]), layout


def _stands_for(declared: type, cls: type) -> bool:
    """Whether a class that a module declares does all that another class
    would: it is the class, or it extends the class.

    A manifest that extends the class stands for it when the two have the same
    labels and the same `layout` and it inherits `matches`. A class without an
    identity and a layout leaves both to the one that extends it. `matches` is
    compared as the classes declare it and is not run, so a subclass that
    overrides an attribute which `matches` reads still stands for its base."""
    if declared is cls:
        return True

    if cls not in declared.__mro__:
        return False

    if issubclass(cls, GraphRules):
        return True

    if declared_by(declared, "matches") is not declared_by(cls, "matches"):
        return False

    try:
        labels, layout = _labels_and_layout(cls)
        own_labels, own_layout = _labels_and_layout(declared)

        return bool(own_labels == labels and (layout is None or own_layout == layout))
    except RAISED_BY_RULES:
        return False


_KEPT = (
    "holds the rules of that commit; a package may keep no class of a manifest module between "
    "compiles, and a loop that leaves the name belongs inside a function"
)


def _declared_classes(
    path: str,
    run: _ModuleRun,
    loading: _Loading,
) -> list[tuple[str, str, type]]:
    """The classes of rules that a module declares, in the order of their
    definitions, each with the path of the module and the module-level name
    that it is bound to.

    They are the subclasses of NodeManifest and of GraphRules that are bound
    to a module-level name and belong to no package. A class bound to two
    names is one declaration, under the first.

    A class of this run on a base that a `class` statement of another compile
    built is an error: it would give the commit the rules of another. So is a
    class that a call of a manifest module of another compile made, whose
    rules would go missing when it is dropped. A class that a `class`
    statement of another compile built is that compile's own, which Python or
    a package handed back, and declares nothing."""
    named: dict[type, str] = {}
    made_elsewhere: dict[str, tuple[type, str]] = {}
    holds_another = False  # a class with the rules of another compile

    for name, value in run.namespace.items():
        if not _is_rules_class(value):
            continue

        kept = _on_a_class_of_another_compile(run, loading, value)

        if kept is not None:
            loading.refuse(
                path,
                f"{name} extends a class that another compile of {kept} built, and {_KEPT}",
            )
            holds_another = True

            continue

        if _is_own(run, value):
            named.setdefault(value, name)

            continue

        home = loading.home_of(value)
        kept = _made_by_a_call_of_another_compile(value) if home is None else None

        if (home is None and kept is None) or not _gives_rules(value):
            continue

        if kept is None:
            made_elsewhere[name] = value, home
        else:
            loading.refuse(
                path,
                f"{name} is a class that another compile of {kept} made, and {_KEPT}",
            )
            holds_another = True

    if not holds_another:  # The class that such a one took the place of has no name either.
        _check_the_borrowed(path, named, made_elsewhere, loading)
        _check_the_unnamed(path, run, named, loading)

    return [
        (path, name, cls)
        for cls, name in named.items()
    ]


def _check_the_borrowed(
    path: str,
    named: dict[type, str],
    made_elsewhere: dict[str, tuple[type, str]],
    loading: _Loading,
) -> None:
    """Refuse a name for a class that a function of an earlier manifest module
    of the commit made, unless a class declared here or before stands for it.
    The class belongs to the module that made it, where no name leads to it,
    and its rules would be missing."""
    declared = [*named, *(cls for _, _, cls in loading.classes)]

    for name, (cls, home) in made_elsewhere.items():
        stood_for = any(
            _stands_for(other, cls)
            for other in declared
        )

        if not stood_for:
            loading.refuse(
                path,
                f"{name} is a class that {home} made, and no class of the commit extends it "
                "with its labels, its layout and its matches unchanged; to declare it here, "
                f"subclass it (`class {name}(...): pass`), and `del {name}` removes a name that "
                "is not meant as a declaration",
            )


def _check_the_unnamed(
    path: str,
    run: _ModuleRun,
    named: dict[type, str],
    loading: _Loading,
) -> None:
    """Refuse a class that a `class` statement built and that no name leads
    to: a `class` statement in a loop rebinds one name, and every class but
    the last would be dropped. Three kinds are left alone: a base of a named
    class, a class with `abstract=True`, and a class whose decorator bound a
    copy in its place, as `@dataclass(slots=True)` does."""
    in_use = {
        base
        for cls in named
        for base in cls.__mro__
    }
    copies = Counter(
        cls.__qualname__
        for cls in named
        if not any(cls is one for one in run.built)
    )
    left = Counter(
        (cls.__qualname__, "GraphRules" if issubclass(cls, GraphRules) else "NodeManifest")
        for cls in run.built
        if cls not in in_use and not is_abstract(cls)
    )
    unnamed = [
        f"{number - copies[name]} {base} subclass(es) named {name}"
        for (name, base), number in sorted(left.items())
        if number > copies[name]
    ]

    if unnamed:
        loading.refuse(
            path,
            f"leaves {', '.join(unnamed)} without a module-level name, as when a later class "
            "takes the name of an earlier one; bind each class to a top-level name of its own",
        )
