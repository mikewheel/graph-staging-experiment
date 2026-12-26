"""Loading the rules of a commit.

The rules are part of the commit, so the loader reads `manifests/**/*.py` from
its tree and ignores the working directory. It runs each file in a module of
its own, in the order of the paths, and collects the `GraphRules` class and the
`NodeManifest` classes that the files declare. Then it checks what the classes
declare. `load_rules` reports every problem of every module in one run.

A manifest may import the standard library, graphstage and installed packages.
An `import` statement that is relative, or that reads a module from the
repository's working directory, is refused.

Manifest modules share code through a second name that one of them gives itself
in `sys.modules`. The name serves one call of `load_rules`, which removes it
when it ends, and an `import` statement refuses the manifest module of another
call.

Manifest code runs with the privileges of the process that compiles, and
without a sandbox, so compile only repositories whose manifests you trust.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import importlib.util
import json
import os
import re
import site
import sys
import sysconfig
import types
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from functools import cache, cached_property, lru_cache
from itertools import count
from operator import attrgetter
from pathlib import Path
from threading import get_ident, local

import yaml

from .errors import RulesError
from .gitio import MANIFESTS, TreeView, is_data_name, join
from .manifest import (
    PLAIN_NAME,
    AnyOf,
    EdgeRule,
    FieldIdentity,
    File,
    Folder,
    GraphRules,
    Label,
    NodeManifest,
    ParentEdge,
    PathIdentity,
    call_problem,
    choice_problem,
    gate_problem,
    is_abstract,
    is_plain_name,
    names_problem,
)
from .ops import CompileError
from .text import failure, is_unicode, near, shown

# How messages name what a tree holds at a path.
_ENTRY = {"link": "a symbolic link", "submodule": "a submodule", "file": "a file"}

"""
What a rule can raise that is reported as an error of the commit. `sys.exit()`
in a manifest would otherwise end the program that compiles.
"""
RAISED_BY_RULES = (Exception, SystemExit, GeneratorExit)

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


# --- what a load gives --------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    """The nodes that a `target` or a `parent` takes. `any` holds the
    alternatives, and a node passes when it carries every label of one of
    them. `text` names the gate in messages, such as "Refuge or Campground"."""

    text: str
    any: tuple[frozenset[str], ...]

    def passes(self, labels: Iterable[str]) -> bool:
        carried = frozenset(labels)

        return any(
            alternative <= carried
            for alternative in self.any
        )


@dataclass(frozen=True)
class Loaded:
    """One manifest and what it declares.

    `dataset` is the path of its module below `manifests/` without `.py`, and
    the name that a `target` uses: `parks/refuges` for
    `manifests/parks/refuges.py`. `qualname` names the manifest in messages:
    the dataset, a dot, and the module's name for the class.

    The compiler reads the declarations here, and from `manifest` only the
    methods. An attribute of the instance can be a property that answers
    differently each time."""

    dataset: str
    qualname: str
    manifest: NodeManifest
    labels: frozenset[str]
    identity: FieldIdentity | PathIdentity | None
    file: bool  # its layout takes a data file
    folder: Folder | None  # its layout takes a folder
    edges: tuple[EdgeRule, ...]
    parent_edges: tuple[ParentEdge, ...]
    parent_required: bool | Callable[[object], object]  # a method takes the context
    on_delete: str
    flatten: Mapping[str, str]  # from a field to the prefix of its properties
    ignore_fields: tuple[str, ...]
    projects: bool  # it defines `project`


@dataclass(frozen=True)
class Rules:
    """The rules of one commit: its manifests, in the order of the paths and
    then of their definitions, and what its `GraphRules` class declares.

    `id` is a digest of the manifests and of what they run on. Two commits
    with one id give equal records equal nodes. `gates` holds each `target`
    and each `parent` of the declared rules, as written, with its gate."""

    manifests: tuple[Loaded, ...]
    ignore_paths: tuple[str, ...]
    nesting: ParentEdge | str
    relationship_types: frozenset[str] | None
    node_labels: frozenset[str] | None
    foreign_relationships: str
    id: str
    gates: dict[object, Gate]

    def gate(self, written: object) -> Gate | None:
        """The gate of a `target` as a rule writes it, and None for a target
        that takes any node. Raises ValueError for one that cannot work, which
        `node.refer` can be given while a rule runs."""
        problem = gate_problem(written)

        if problem is not None:
            raise ValueError(f"target {problem}")

        if written is not None and written not in self.gates:
            try:
                self.gates[written] = _gate(written, self.manifests, self.node_labels)
            except _Refused as exc:
                raise ValueError(f"target {exc}") from None

        return self.gates.get(written)


def load_rules(tree: TreeView) -> Rules | None:
    """The rules of a commit, and None for a commit that has neither data
    files nor manifest modules.

    Raises RulesError with every problem that the manifests have. A second
    name that a module gave itself in `sys.modules` is gone when the call
    returns or raises, so a later call finds no code of this commit."""
    root = tree.kind(MANIFESTS)

    if root not in (None, "folder"):
        loading = _Loading(tree)
        loading.refuse(
            MANIFESTS,
            f"is {_ENTRY[root]} in this commit; rules are read from a folder of regular "
            "files, and links and submodules are not followed",
        )

        raise RulesError(tuple(loading.errors))

    if not _holds_a_graph(tree):
        return None

    loading = _Loading(tree)
    outer = getattr(_RUNNING, "load", None)
    _RUNNING.load = loading.number

    try:
        _run_modules(loading)
        rules = _checked_rules(loading)
    finally:
        _RUNNING.load = outer
        loading.forgotten.update(_forget_second_names(loading.started))

    if rules is None:
        raise RulesError(tuple(sorted(loading.errors, key=attrgetter("file"))))

    return rules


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


def raised_at(exc: BaseException) -> str | None:
    """The line of a manifest module at which an exception was raised, such as
    `manifests/refuges.py:12`, or None for one that passed through none. When
    several lines called one another, it is the last."""
    place = None
    trace = exc.__traceback__

    while trace is not None:
        path = _path_of_code(trace.tb_frame.f_code.co_filename)
        place = place if path is None else f"{path}:{trace.tb_lineno}"
        trace = trace.tb_next

    if place is None and isinstance(exc, SyntaxError):
        path = _path_of_code(exc.filename)
        place = path and f"{path}:{exc.lineno}"

    return place


def _path_of_code(filename: str | None) -> str | None:
    """The path of the manifest module that code was compiled from. Python
    looks for no source file under a name in angle brackets, so a traceback
    shows no line of the working directory."""
    if filename is None or not filename.startswith(f"<{MANIFESTS}/"):
        return None

    return filename[1:-1]


# --- one load -----------------------------------------------------------------


class _RunName(str):
    """The `__name__` of a manifest module, which the classes made in it carry
    as their `__module__`. Each run of the module has an object of its own,
    which holds the number of the load that ran it. A copy, as in a pickled
    log record, is a plain string."""

    load: int | None = None

    def __reduce__(self):
        return str, (str(self),)


def _dataset_of(path: str) -> str:
    """The path of a manifest module below `manifests/`, without `.py`."""
    return path.removeprefix(f"{MANIFESTS}/").removesuffix(".py")


def _path_of(name: str) -> str:
    """The path of the manifest module that runs under a name."""
    return f"{MANIFESTS}/{name.removeprefix(_PACKAGE)}.py"


def _run_name_of(module: object) -> _RunName | None:
    """The name under which the loader ran a manifest module, and None for
    any other value. A lazy object can fail when it is asked what it is."""
    try:
        name = vars(module).get("__name__") if isinstance(module, types.ModuleType) else None
    except RAISED_BY_RULES:
        return None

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
    built: list[type] = field(default_factory=list)  # by the module's `class` statements, in order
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

        # A module that `importlib` gave is in the namespace only.
        loaded = set(map(id, list(sys.modules.values())))
        imported.extend(
            value
            for value in self.namespace.values()
            if id(value) in loaded and value is not self.module
        )
        found = set(map(id, imported))

        for value in imported:
            found.update(map(id, _top_level(value)))

        return found


@dataclass
class _Loading:
    """One call of `load_rules`.

    `paths` holds the paths of the commit's manifest modules, and `modules`
    the modules that have run, by their paths, each with the classes that it
    declares by name. `started` holds the run of every module that the call
    started, also of one that raised. `failed` holds the source of each module
    that did not run to its end, and `incomplete` the path of each module that
    may declare something the call does not have. `forgotten` holds the second
    names that the call removed from `sys.modules` when it ended, each with
    the path of its module."""

    tree: TreeView
    paths: list[str] = field(default_factory=list)
    modules: dict[str, tuple[_ModuleRun, dict[str, type]]] = field(default_factory=dict)
    started: list[_ModuleRun] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    incomplete: set[str] = field(default_factory=set)
    errors: list[CompileError] = field(default_factory=list)
    forgotten: dict[str, str] = field(default_factory=dict)
    number: int = field(default_factory=count().__next__)

    def refuse(
        self,
        path: str,
        detail: str,
        rule: str | None = None,
    ) -> None:
        """Note a problem of a module, once."""
        error = CompileError("MANIFEST_LOAD_ERROR", path, detail, file=path, rule=rule)

        if error not in self.errors:
            self.errors.append(error)

    @cached_property
    def checkout(self) -> Path | None:
        """The repository's working directory, which no manifest imports
        from. A bare repository has none."""
        workdir = self.tree.repo.workdir

        return Path(workdir).resolve() if workdir else None

    def ran(self, number: int) -> bool:
        """Whether a run of a module, by its number, is one of this load."""
        return any(
            run.number == number
            for run, _ in self.modules.values()
        )

    def home_of(self, cls: type) -> str | None:
        """The path of the earlier manifest module that made a class, which
        carries the name of that run as its `__module__`."""
        made_in = getattr(cls, "__module__", None)

        for path, (run, _) in self.modules.items():
            if made_in is run.name:
                return path

        return None

    def classes(self) -> list[tuple[str, str, type]]:
        """The path, the name and the class of everything that the modules
        have declared so far."""
        return [
            (path, name, cls)
            for path, (_, classes) in self.modules.items()
            for name, cls in classes.items()
        ]


# --- running the modules ------------------------------------------------------


def _run_modules(loading: _Loading) -> None:
    """Run the manifest modules in the order of their paths. A module that
    fails does not keep the later ones from running."""
    loading.paths = sorted(
        path
        for path in _files(loading.tree, MANIFESTS)
        if path.endswith(".py")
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

            if waits_for is None:
                loading.refuse(path, _failure(exc), raised_at(exc))
            else:
                cause[path] = cause.get(waits_for, waits_for)

        if run is None:
            loading.incomplete.add(path)

            continue

        before = len(loading.errors)
        classes = _declared_classes(path, run, loading)
        loading.modules[path] = run, classes

        if len(loading.errors) > before:
            loading.incomplete.add(path)
        elif not classes and not path.endswith("/__init__.py"):
            loading.refuse(path, "declares neither a NodeManifest nor the GraphRules of the graph")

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


def _failure(exc: BaseException) -> str:
    """The text for an exception that ended a module. Python shortens the file
    name of a syntax error to what follows the last slash."""
    if isinstance(exc, SyntaxError) and _path_of_code(exc.filename):
        return f"{type(exc).__name__}: {exc.msg}, line {exc.lineno}"

    return failure(exc)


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
    name = _RunName(f"{_PACKAGE}{_dataset_of(path)}")
    name.load = loading.number
    module = types.ModuleType(name)
    parsed = ast.parse(source, f"<{path}>")
    code = compile(parsed, f"<{path}>", "exec", dont_inherit=True)
    run = _ModuleRun(module, name, module.__dict__, frozenset(_imports(parsed)))
    module.__dict__["__builtins__"] = _module_builtins(run, loading)
    loading.started.append(run)

    key = _ThreadKey(run.name)
    displaced = sys.modules.get(key)
    sys.modules[key] = module

    try:
        exec(code, module.__dict__)  # noqa: S102 — a manifest is code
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

        if isinstance(key, str):
            forgotten[str(key)] = _path_of(name)

    return forgotten


def _module_builtins(run: _ModuleRun, loading: _Loading) -> dict:
    """The builtins a manifest module runs with.

    Their `__build_class__`, which every `class` statement calls, adds the
    new class to `run.built`, and marks a class of rules with the run. The
    loader holds the classes there, so what it finds does not depend on when
    the garbage collector runs. It refuses to build a class of rules while
    the thread runs another load than the module's: a package, a builtin or
    an object in `sys.modules` has kept a function of the module, which would
    give the commit being compiled the rules of another.

    Their `import` notes each import in `run.imports`, and refuses a relative
    import and a module that Python found in the repository's working
    directory. Python resolves an import through `sys.path`, which holds the
    current directory when the compiler runs inside the data repository. A
    helper module found there holds whatever is checked out, so the same
    commit would compile to different graphs on different days.

    It also refuses the manifest module of another load, which a thread that
    compiles another commit has under a second name. The module's methods
    import through it too, after the load, when the second names of the
    commit are gone: an `import` of one inside `matches` fails in every
    process, and the error says where the statement belongs."""
    forgotten = loading.forgotten
    checkout = loading.checkout
    paths = loading.paths

    def in_its_place(name: str, fromlist) -> str:
        """What to write in place of an import of another manifest module, as
        the end of a message, and nothing for any other import."""
        for each in _names_in(name, fromlist):
            dataset = each.removeprefix(f"{MANIFESTS}.").strip(".").replace(".", "/")
            path = f"{MANIFESTS}/{dataset}.py"

            if path in paths:
                return (
                    f'; to name the classes of {path} in a target or a parent, write "{dataset}" '
                    'or a label, such as Label("Refuge")'
                )

        return ""

    def gone(name: str) -> ImportError:
        return ImportError(
            f"{name!r} is a second name of {forgotten[name]}, and it lasts until the "
            "manifests of the commit have loaded; import it at the top of the manifest module"
        )

    def recording_build_class(*args, **kwargs):
        cls = builtins.__build_class__(*args, **kwargs)
        running = getattr(_RUNNING, "load", None)

        if _is_rules_class(cls) and running not in (None, run.name.load):
            raise RuntimeError(
                f"a function of {_path_of(run.name)} from another compile built the class "
                f"{cls.__qualname__} in this one, with the rules of that commit; manifest "
                "modules share code under a second name, which an `import` statement reads"
            )

        run.built.append(cls)

        if _is_rules_class(cls):
            type.__setattr__(cls, _BUILT_IN, (run.name, run.number))

        return cls

    def checked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level:
            raise ImportError(
                "a manifest cannot use a relative import: each module under manifests/ "
                "is run on its own, so shared code belongs in an installed package"
                f"{in_its_place(name, fromlist)}"
            )

        if name in forgotten:
            # Python would fail on the package of a dotted name, or import another module.
            raise gone(name)

        try:
            module = builtins.__import__(name, globals, locals, fromlist, level)
        except ModuleNotFoundError as exc:
            exc.msg = f"{exc}{in_its_place(name, fromlist)}"

            raise

        run.imports[name, tuple(fromlist or ())] = module

        for other in map(_run_name_of, _modules_named(module, name, fromlist)):
            if other is not None and other.load != run.name.load:
                raise ImportError(
                    f"{name!r} leads to {_path_of(other)} as another compile ran it, with "
                    "the rules of that commit; a second name serves one compile, so "
                    "compile commits whose manifests share code one at a time"
                )

        if checkout is None:
            return module

        for reached in _modules_reached(module, name, fromlist):
            place = _place_in_the_checkout(reached, checkout)

            if place is not None:
                imported = getattr(reached, "__name__", name)

                raise ImportError(
                    f"{imported!r} would be read from the working directory ({place}), "
                    "which is not the commit being compiled; a manifest may import the "
                    "standard library, graphstage and installed packages"
                    f"{in_its_place(name, fromlist)}"
                )

        return module

    return {
        **vars(builtins),
        "__build_class__": recording_build_class,
        "__import__": checked_import,
    }


def _names_in(name: str, fromlist) -> list[str]:
    """The names that one import statement can lead to a module by: `a.b` of
    `import a.b`, and `a`, `a.b` and `a.c` of `from a import b, c`."""
    names = [name]
    names.extend(
        f"{name}.{item}"
        for item in fromlist or ()
    )

    return names


def _modules_named(
    module: object,
    name: str,
    fromlist,
) -> list[object]:
    """What `__import__` returned for one import statement, and what
    `sys.modules` holds under the names in the statement. A package is asked
    for no attribute here, since it can make a value when it is asked."""
    return [module, *map(sys.modules.get, _names_in(name, fromlist))]


def _modules_reached(
    module: types.ModuleType,
    name: str,
    fromlist,
) -> list[types.ModuleType]:
    """The modules one import statement passes through or binds: every
    package of `import a.b.c`, and `a` plus each submodule named in
    `from a import b, c`."""
    reached = [module]

    if fromlist:
        named = (
            getattr(module, item, None)
            for item in fromlist
            if item != "*"
        )
        reached.extend(
            item
            for item in named
            if isinstance(item, types.ModuleType)
        )

        return reached

    for part in name.split(".")[1:]:
        module = getattr(module, part, None)

        if not isinstance(module, types.ModuleType):
            break

        reached.append(module)

    return reached


def _place_in_the_checkout(
    module: types.ModuleType,
    checkout: Path,
) -> str | None:
    """Where under `checkout` the module was read from, as a path relative
    to it, or None for a module from anywhere else."""
    places = [getattr(module, "__file__", None), *(getattr(module, "__path__", None) or ())]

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


def _read_by_import(
    module: object,
    name: str,
    fromlist: tuple,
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


def _top_level(value: object) -> list[object]:
    """What a module has at its top level, and nothing for any other value. A
    lazy object can fail when it is asked what it is."""
    try:
        return list(vars(value).values()) if isinstance(value, types.ModuleType) else []
    except RAISED_BY_RULES:
        return []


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
    copies and subclasses of these that a decorator returns.

    The package's are the classes that the module imports by name, those at
    the top level of a module it imports, and those that are found where
    their `__module__` and `__qualname__` say. Any other is the manifest
    module's, such as one that a function of the package made. The time when
    it was made does not tell the two apart: a process imports a package
    once, and the function can return the same class each time.

    A class that a call in a manifest module made carries the name of that
    module. It is this module's when the name is the same and none of its
    functions is code of another compile. A package can keep a class from a
    call of another compile, and hand it to another manifest module or back
    to this one."""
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
    for base in cls.__mro__:
        for value in list(vars(base).values()):
            for function in _functions_of(value):
                made_in = function.__globals__.get("__name__")

                if type(made_in) is _RunName and made_in.load != run.name.load:
                    return True

    return False


def _functions_of(value: object) -> list[types.FunctionType]:
    """The functions that a value in the body of a class holds: the value
    itself, the function of a static or class method, or those of a
    property. The value is known by its type, since a lazy object can run
    code when it is asked what it is."""
    kind = type(value)

    try:
        if issubclass(kind, (staticmethod, classmethod)):
            held = [value.__func__]
        elif issubclass(kind, property):
            held = [value.fget, value.fset, value.fdel]
        else:
            held = [value]
    except RAISED_BY_RULES:
        return []

    return [
        function
        for function in held
        if type(function) is types.FunctionType
    ]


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


def _declared_by(cls: type, name: str) -> object:
    """What the nearest class in the bases of `cls` holds under a name, as it
    stands in the body of that class."""
    for base in cls.__mro__:
        if name in vars(base):
            return vars(base)[name]

    return None


def _labels_and_layout(cls: type) -> tuple[frozenset[str], object]:
    """The labels and the layout of a manifest class, read from an instance.
    For a class that fails when it is made, such as a base that refuses to be
    a manifest itself, they are those that its body or a base declares."""
    names = ("label", "labels", "layout")

    try:
        instance = cls()
        label, labels, layout = [
            getattr(instance, name)
            for name in names
        ]
    except RAISED_BY_RULES:
        label, labels, layout = [
            _declared_by(cls, name)
            for name in names
        ]

    return frozenset(labels if label is None else [label]), layout


def _stands_for(declared: type, cls: type) -> bool:
    """Whether a class that a module declares does all that another class
    would: it is the class, or it extends the class.

    A manifest that extends the class stands for it when the two have the same
    labels and the same `layout` and it inherits `matches`. `matches` is
    compared as the classes declare it and is not run, so a subclass that
    overrides an attribute which `matches` reads still stands for its base."""
    if declared is cls:
        return True

    if cls not in declared.__mro__:
        return False

    if issubclass(cls, GraphRules):
        return True

    if _declared_by(declared, "matches") is not _declared_by(cls, "matches"):
        return False

    try:
        return bool(_labels_and_layout(declared) == _labels_and_layout(cls))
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
) -> dict[str, type]:
    """The classes of rules that a module declares, by the module-level name
    each is bound to, in the order of their definitions.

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

    return {
        name: cls
        for cls, name in named.items()
    }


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
    declared = [*named, *(cls for _, _, cls in loading.classes())]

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
        if _is_rules_class(cls) and cls not in in_use and not is_abstract(cls)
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


# --- what the classes declare -------------------------------------------------


class _Refused(Exception):
    """What is wrong with a declaration, as the rest of a sentence that starts
    with its name."""


def _refuse(problem: str | None) -> None:
    if problem is not None:
        raise _Refused(problem)


"""
One function for each kind of declaration. Each takes the value as written and
returns it in the one form that the compiler reads, or raises `_Refused`.
"""


def _one_of(*choices: str) -> Callable[[object], str]:
    def check(value: object) -> str:
        _refuse(choice_problem(value, *choices))

        return value

    return check


def _names(value: object) -> tuple[str, ...]:
    _refuse(names_problem(value))

    return tuple(value)


def _patterns(value: object) -> tuple[str, ...]:
    """A pattern has to be able to cover a data file by its path from the root
    of the repository. One in the style of a `.gitignore` covers none."""
    for pattern in _names(value):
        last = pattern.rpartition("/")[2]

        if pattern.startswith(("/", "./")) or not ("*" in last or is_data_name(last)):
            raise _Refused(
                f"holds {shown(pattern)}, which covers no data file; a pattern is a path from the "
                'root of the repository, such as "lookups/**" or "lookups/regions.yaml"'
            )

    return tuple(value)


def _plain_names(value: object) -> frozenset[str] | None:
    if value is None:
        return None

    for name in _names(value):
        if not is_plain_name(name):
            raise _Refused(f"holds {shown(name)}, and each has to be {PLAIN_NAME}")

    return frozenset(map(str.__str__, value))


def _label(value: object) -> str | None:
    if value is None:
        return None

    if isinstance(value, (tuple, list)):
        raise _Refused(f"holds one label, got {shown(value)}; `labels` takes several")

    if not is_plain_name(value):
        raise _Refused(f"must be {PLAIN_NAME}, got {shown(value)}")

    return str.__str__(value)


def _identity(value: object) -> FieldIdentity | PathIdentity | None:
    if value is None or type(value) in (FieldIdentity, PathIdentity):
        return value

    raise _Refused(f'must be FieldIdentity("id"), PathIdentity() or None, got {shown(value)}')


def _layout(value: object) -> tuple[bool, Folder | None]:
    """Whether a layout takes a data file, and the folder that it takes."""
    forms = value.alternatives if isinstance(value, AnyOf) else (value,)
    folders = [
        form
        for form in forms
        if isinstance(form, Folder)
    ]
    takes_a_file = any(
        isinstance(form, File)
        for form in forms
    )

    if not folders and not takes_a_file:
        raise _Refused(
            'must be File(), Folder("refuge.yaml", ...) or any_of(File(), Folder(...)), got '
            f"{shown(value)}"
        )

    return takes_a_file, folders[0] if folders else None


def _list_of(kind: type) -> Callable[[object], tuple]:
    def check(value: object) -> tuple:
        name = kind.__name__

        if isinstance(value, kind):
            raise _Refused(f"is one {name}; write a list, as in [{name}(...)]")

        if not isinstance(value, (list, tuple)):
            raise _Refused(f"must be a list of {name}, got {shown(value)}")

        for rule in value:
            if not isinstance(rule, kind):
                raise _Refused(f"must be a list of {name}, and holds {shown(rule)}")

        return tuple(value)

    return check


def _prefixes(value: object) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        return types.MappingProxyType({
            name: f"{name}_"
            for name in _names(value)
        })

    _refuse(names_problem(list(value)))

    for name, prefix in value.items():
        if not isinstance(prefix, str):
            raise _Refused(f"must give each field a prefix that is text, got {shown(value)}")

    return types.MappingProxyType(dict(value))


def _nesting(value: object) -> ParentEdge | str:
    if value in ("fail", "ignore"):
        return value

    if not isinstance(value, ParentEdge):
        raise _Refused(
            'must be a rule such as ParentEdge("PARENT_OF", start="parent"), "fail" or "ignore", got '
            f"{shown(value)}"
        )

    if value.parent is not None:
        raise _Refused(
            "has a parent, and it speaks for every pair that no manifest names; a rule for one "
            "kind of parent belongs in the parent_edges of the child's manifest"
        )

    return value


def _method(name: str, *arguments: str) -> Callable[[object], object]:
    def check(value: object) -> object:
        problem = call_problem(value, *arguments)

        if problem is not None:
            raise _Refused(f"{problem}; write `def {name}({', '.join(('self', *arguments))})`")

        return value

    return check


def _yes_no_or_method(value: object) -> object:
    if isinstance(value, bool):
        return value

    if not callable(value):
        raise _Refused(f"must be True, False or a method (self, ctx), got {shown(value)}")

    return _method("parent_required", "ctx")(value)


_METHODS = ("matches", "project", "parent_required")
_ATTRIBUTES = (
    "label",
    "labels",
    "identity",
    "layout",
    "edges",
    "parent_edges",
    "parent_required",
    "on_delete",
    "flatten",
    "ignore_fields",
)
_SETTINGS = {
    "ignore_paths": _patterns,
    "nesting": _nesting,
    "relationship_types": _plain_names,
    "node_labels": _plain_names,
    "foreign_relationships": _one_of("fail", "detach"),
}


class _Declaration:
    """A class of rules, made once, whose attributes are each read once: one
    can be a property that answers differently each time."""

    def __init__(
        self,
        path: str,
        name: str,
        cls: type,
        loading: _Loading,
    ):
        self.path = path
        self.name = name
        self.cls = cls
        self.loading = loading
        self.sound = True
        self.instance = None

        try:
            self.instance = cls()
        except RAISED_BY_RULES as exc:
            self.sound = False
            loading.refuse(path, f"{name} could not be instantiated: {failure(exc)}", self.qualname)

    @property
    def qualname(self) -> str:
        return f"{_dataset_of(self.path)}.{self.name}"

    def read(
        self,
        attribute: str,
        check: Callable[[object], object],
    ) -> object:
        """The value of an attribute in the form that `check` gives it, or
        None after noting what is wrong with it."""
        try:
            return check(getattr(self.instance, attribute))
        except _Refused as exc:
            self.refuse(attribute, str(exc))
        except RAISED_BY_RULES as exc:
            self.refuse(attribute, f"raised {failure(exc)}")

        return None

    def refuse(self, attribute: str, problem: str) -> None:
        """Note a problem at the class that holds the attribute, so that a
        mistake in a base class is one problem and not one for each class that
        extends it."""
        path, name = self._holder(attribute)
        rule = f"{_dataset_of(path)}.{name}"
        self.loading.refuse(path, f"{name}.{attribute} {problem}", rule)
        self.sound = False

    def lacks(self, problem: str, *attributes: str) -> None:
        """Note that the class sets none of these attributes. When it has one
        of them under a misspelled name, that is noted already."""
        misspelled = {
            meant
            for base in self.cls.__mro__
            for meant in _misspelled(base).values()
        }
        self.sound = False

        if misspelled.isdisjoint(attributes):
            self.refuse(attributes[0], problem)

    def _holder(self, attribute: str) -> tuple[str, str]:
        if attribute not in getattr(self.instance, "__dict__", {}):
            for base in self.cls.__mro__:
                for path, name, cls in self.loading.classes():
                    if cls is base and attribute in vars(base):
                        return path, name

        return self.path, self.name


def _checked_rules(loading: _Loading) -> Rules | None:
    """The rules that the modules declare, or None when the load has errors.
    The checks all run, so that one run reports every problem."""
    for path, name, cls in loading.classes():
        _check_the_names(path, name, cls, loading)

    settings = _settings(loading)
    manifests = tuple(
        loaded
        for path, name, cls in loading.classes()
        if issubclass(cls, NodeManifest)
        and (loaded := _loaded(path, name, cls, loading)) is not None
    )
    _check_the_layouts(manifests, loading)
    _check_the_types(manifests, settings, loading)
    gates = _checked_gates(manifests, settings, loading)

    if loading.errors:
        return None

    return Rules(**settings, manifests=manifests, gates=gates, id=_rules_id(loading))


def _check_the_names(
    path: str,
    name: str,
    cls: type,
    loading: _Loading,
) -> None:
    """Refuse an attribute that states a rule under a name which graphstage
    does not read. It would be the author's own, and the rule would be missing
    without a message."""
    problems_of = _unknown_settings if issubclass(cls, GraphRules) else _lost_attributes
    declared = {
        other
        for _, _, other in loading.classes()
        if other is not cls
    }

    for owner in cls.__mro__:
        if owner in declared:
            continue

        for attribute, problem in problems_of(owner):
            loading.refuse(path, f"{name}.{attribute} {problem}", f"{_dataset_of(path)}.{name}")


def _unknown_settings(owner: type) -> Iterator[tuple[str, str]]:
    """Every name in the body of a GraphRules class that is none of its
    settings, apart from those that start with an underscore."""
    for attribute in vars(owner):
        if attribute.startswith("_") or attribute in _SETTINGS:
            continue

        close = near(attribute, _SETTINGS)
        known = f"{close} is one" if close else f"the settings are {', '.join(_SETTINGS)}"

        yield attribute, f"is no setting of GraphRules; {known}"


def _lost_attributes(owner: type) -> Iterator[tuple[str, str]]:
    """The names in the body of a manifest class that are misspelled, and
    those that belong to GraphRules."""
    for attribute, close in _misspelled(owner).items():
        yield attribute, (
            f"is no attribute of a manifest, and {close} is; a helper of your own needs another "
            "name"
        )

    for attribute, value in vars(owner).items():
        if attribute in _SETTINGS and not _is_a_method(value):
            yield attribute, "is a setting of the class that extends GraphRules, and of no manifest"


def _misspelled(owner: type) -> dict[str, str]:
    """The names in the body of a manifest class that are close to one that
    graphstage reads, each with that one. A method is compared with the
    methods of a manifest, and any other value with its attributes."""
    found = {}

    for attribute, value in vars(owner).items():
        if attribute.startswith("_") or attribute in _ATTRIBUTES:
            continue

        close = near(attribute, _METHODS if _is_a_method(value) else _ATTRIBUTES)

        if close is not None:
            found[attribute] = close

    return found


def _is_a_method(value: object) -> bool:
    return isinstance(value, (types.FunctionType, staticmethod, classmethod))


def _settings(loading: _Loading) -> dict[str, object]:
    """What the one GraphRules class of the commit declares, by the names of
    its attributes. Empty when there is none, and when there are several.

    A class that another class of the commit extends is a base and declares
    nothing itself."""
    classes = [
        (path, name, cls)
        for path, name, cls in loading.classes()
        if issubclass(cls, GraphRules)
    ]
    extended = {
        base
        for _, _, cls in classes
        for base in cls.__mro__[1:]
    }
    declared = [
        each
        for each in classes
        if each[2] not in extended
    ]

    if len(declared) == 1:
        declaration = _Declaration(*declared[0], loading)

        if declaration.instance is not None:
            return _read_settings(declaration)

        loading.incomplete.add(declaration.path)
    elif declared:
        listed = " and ".join(
            f"{name} in {path}"
            for path, name, _ in declared
        )
        loading.refuse(
            declared[1][0],
            f"declares GraphRules a second time: {listed}; a repository has one such class, so "
            "move the settings of both into it",
        )
        loading.incomplete.add(declared[1][0])
    elif not _may_declare_the_graph(loading):
        loading.refuse(
            MANIFESTS,
            "no module declares the rules of the graph as a whole; write `from graphstage import "
            "GraphRules` and `class Graph(GraphRules): pass` in one, such as manifests/graph.py",
        )

    return {}


def _may_declare_the_graph(loading: _Loading) -> bool:
    """Whether a module with an error can be the one that declares the
    GraphRules: its text names them, or was not read."""
    return any(
        "GraphRules" in loading.failed.get(path, "GraphRules")
        for path in loading.incomplete
    )


def _read_settings(declaration: _Declaration) -> dict[str, object]:
    settings = {"node_labels": declaration.read("node_labels", _plain_names)}

    if not declaration.sound:  # A target can name a label that the list was to hold.
        declaration.loading.incomplete.add(declaration.path)

    for name, check in _SETTINGS.items():
        if name not in settings:
            settings[name] = declaration.read(name, check)

    nesting, allowed = settings["nesting"], settings["relationship_types"]

    if isinstance(nesting, ParentEdge) and allowed is not None and nesting.type not in allowed:
        declaration.refuse(
            "nesting",
            f"gives relationships {_unlisted(nesting.type, allowed)}; list it, or set nesting to a "
            'ParentEdge with a listed type, to "fail" or to "ignore"',
        )

    return settings


def _loaded(
    path: str,
    name: str,
    cls: type[NodeManifest],
    loading: _Loading,
) -> Loaded | None:
    """A manifest with its declarations checked. None for a class with
    `abstract=True`, which is no manifest, and for one without labels. Where
    another declaration has a problem, None or nothing stands in its place,
    so that the checks of what manifests declare together still run."""
    if is_abstract(cls):
        for attribute in ("label", "labels"):
            if _declared_by(cls, attribute) is not None:
                loading.refuse(
                    path,
                    f"{name}.{attribute} is set, and a class with abstract=True puts no label on "
                    "a node; set it on the classes that extend this one",
                    f"{_dataset_of(path)}.{name}",
                )

        return None

    declaration = _Declaration(path, name, cls, loading)

    if declaration.instance is None:
        loading.incomplete.add(path)

        return None

    labels = _labels(declaration)

    if labels is None:
        loading.incomplete.add(path)

    read = declaration.read
    matches = read("matches", _method("matches", "ctx"))
    project = read("project", _method("project", "ctx", "node"))
    takes_a_file, folder = read("layout", _layout) or (False, None)
    found = Loaded(
        dataset=_dataset_of(path),
        qualname=declaration.qualname,
        manifest=declaration.instance,
        labels=labels,
        identity=read("identity", _identity),
        file=takes_a_file,
        folder=folder,
        edges=read("edges", _list_of(EdgeRule)) or (),
        parent_edges=read("parent_edges", _list_of(ParentEdge)) or (),
        parent_required=read("parent_required", _yes_no_or_method),
        on_delete=read("on_delete", _one_of("block", "cascade")),
        flatten=read("flatten", _prefixes),
        ignore_fields=read("ignore_fields", _names),
        projects=getattr(project, "__func__", None) is not NodeManifest.project,
    )

    if takes_a_file and getattr(matches, "__func__", None) is NodeManifest.matches:
        declaration.lacks(
            "is missing, and a manifest whose layout takes a data file says which files are "
            "its records, such as `def matches(self, ctx)` with "
            '`return ctx.path.startswith("refuges/")`',
            "matches",
        )

    return found if labels else None


def _labels(declaration: _Declaration) -> frozenset[str] | None:
    """The labels of a manifest, from the one of `label` and `labels` that it
    sets, or None after noting what is wrong with them. They are the first
    attributes to be read."""
    label = declaration.read("label", _label)
    labels = declaration.read("labels", _plain_names)

    if label is not None and labels is not None:
        declaration.refuse(
            "labels",
            "is set, and so is label; set one of the two (`label = None` takes back one that a "
            "base class sets)",
        )
    elif label is None and not labels and declaration.sound:
        declaration.lacks(
            'is missing; write label = "Refuge", or labels = ("Place", "Refuge"). A base class '
            f"that is no manifest is a `class {declaration.name}(NodeManifest, abstract=True)`",
            "label",
            "labels",
        )

    return (labels or frozenset([label])) if declaration.sound else None


# --- what the manifests declare together --------------------------------------


def _each_rule(
    manifests: tuple[Loaded, ...],
) -> Iterator[tuple[Loaded, str, EdgeRule | ParentEdge]]:
    """Every EdgeRule and ParentEdge once, with its manifest and the name by
    which messages call it. Classes that extend one base share its rules."""
    seen = set()

    for loaded in manifests:
        for attribute, shown_as in (("edges", ("field", "type")), ("parent_edges", ("type",))):
            for rule in getattr(loaded, attribute):
                if id(rule) in seen:
                    continue

                seen.add(id(rule))
                name = loaded.qualname.removeprefix(f"{loaded.dataset}.")
                arguments = ", ".join(
                    f'"{getattr(rule, each)}"'
                    for each in shown_as
                    if getattr(rule, each) is not None
                )
                called = f"{type(rule).__name__}({arguments})"

                yield loaded, f"{name}.{attribute}: {called}", rule


def _path_of_module(loaded: Loaded) -> str:
    return f"{MANIFESTS}/{loaded.dataset}.py"


def _check_the_layouts(
    manifests: tuple[Loaded, ...],
    loading: _Loading,
) -> None:
    """Refuse two manifests that name one marker and give one file of its
    folder two meanings."""
    named: dict[tuple[str, str], tuple[str, Loaded]] = {}

    for loaded in manifests:
        if loaded.folder is None:
            continue

        marker = loaded.folder.marker
        meanings = {
            name: f'Ignored("{name}")'
            for name in loaded.folder.ignored
        }

        for part in loaded.folder.parts:
            into = f', into="{part.into}"' if part.into else ""
            meanings[part.name] = f'Part("{part.name}"{into})'

        for name, meaning in meanings.items():
            first, other = named.setdefault((marker, name), (meaning, loaded))

            if meaning != first:
                loading.refuse(
                    _path_of_module(loaded),
                    f"{loaded.qualname} has {meaning} in the layout of {marker}, and "
                    f"{other.qualname} has {first}; manifests with one marker name a file the "
                    "same way",
                    loaded.qualname,
                )


def _check_the_types(
    manifests: tuple[Loaded, ...],
    settings: dict[str, object],
    loading: _Loading,
) -> None:
    """Refuse a rule whose relationship type `relationship_types` leaves
    out."""
    allowed = settings.get("relationship_types")

    if allowed is None:
        return

    for loaded, called, rule in _each_rule(manifests):
        if rule.type is not None and rule.type not in allowed:
            loading.refuse(
                _path_of_module(loaded),
                f"{called} gives relationships {_unlisted(rule.type, allowed)}",
                loaded.qualname,
            )


def _unlisted(type_: str, allowed: frozenset[str]) -> str:
    return f"of the type {type_}, which relationship_types leaves out{_close(type_, allowed)}"


def _checked_gates(
    manifests: tuple[Loaded, ...],
    settings: dict[str, object],
    loading: _Loading,
) -> dict[object, Gate]:
    """The gate of each `target` and `parent`. A name that a module with a
    problem of its own may declare is not reported as missing."""
    gates: dict[object, Gate] = {}
    incomplete = set(map(_dataset_of, loading.incomplete))

    for loaded, called, rule in _each_rule(manifests):
        argument = "target" if isinstance(rule, EdgeRule) else "parent"
        written = getattr(rule, argument)

        if written is None:
            continue

        try:
            gates[written] = _gate(written, manifests, settings.get("node_labels"), incomplete)
        except _Refused as exc:
            loading.refuse(_path_of_module(loaded), f"{called}: {argument} {exc}", loaded.qualname)

    return gates


def _gate(
    written: object,
    manifests: tuple[Loaded, ...],
    node_labels: frozenset[str] | None,
    incomplete: Iterable[str] = (),
) -> Gate:
    """The gate that a target stands for. `incomplete` names the modules whose
    manifests are not all at hand."""
    each = written.alternatives if isinstance(written, AnyOf) else (written,)
    found, problems = [], []

    for one in each:
        try:
            found.extend(_alternatives(one, manifests, node_labels, incomplete))
        except _Refused as exc:
            problems.append(str(exc))

    _refuse("; ".join(problems) or None)
    found = list(dict.fromkeys(found))
    text = " or ".join(
        ":".join(sorted(labels))
        for labels in found
    )

    return Gate(text, tuple(found))


def _alternatives(
    one: object,
    manifests: tuple[Loaded, ...],
    node_labels: frozenset[str] | None,
    incomplete: Iterable[str],
) -> list[frozenset[str]]:
    """The sets of labels that a manifest class, a `Label` or the name of a
    module stands for."""
    labels = {
        label
        for loaded in manifests
        for label in loaded.labels
    }

    if isinstance(one, Label):
        known = labels | (node_labels or set())

        if one.name not in known and not incomplete:
            raise _Refused(
                f'Label("{one.name}") names a label that no manifest gives and that node_labels '
                f"does not list{_close(one.name, known)}"
            )

        return [frozenset([one.name])]

    if isinstance(one, str):
        found = [
            loaded.labels
            for loaded in manifests
            if loaded.dataset == one
        ]

        if not found and one not in incomplete:
            is_a_label = f'; {one} is a label, which is Label("{one}")' if one in labels else ""

            raise _Refused(
                f'"{one}" names no module under {MANIFESTS}/ that has a manifest'
                f"{is_a_label or _close_module(one, manifests)}"
            )

        return found

    found = [
        loaded.labels
        for loaded in manifests
        if type(loaded.manifest) is one
    ]

    if not found and not incomplete:
        raise _Refused(f"{one.__name__} is a class that is no manifest of this commit")

    return found


def _close(name: str, known: Iterable[str]) -> str:
    """The end of a message about an unknown name."""
    close = near(name, sorted(known))

    return f"; {close} is close" if close else ""


def _close_module(name: str, manifests: tuple[Loaded, ...]) -> str:
    """The end of a message about a name that leads to no module. The name can
    leave out a module's folder, or be the path of its file or the name of a
    class in it."""
    modules = sorted({
        loaded.dataset
        for loaded in manifests
    })
    parts = re.split(r"[/.]", name)
    meant = [
        module
        for module in modules
        if module.rpartition("/")[2] in parts
    ]

    return _close(name, modules) or (f'; "{meant[0]}" is one' if meant else "")


# --- the rules id -------------------------------------------------------------


def _rules_id(loading: _Loading) -> str:
    """A digest of everything under `manifests/` and of what the manifests run
    on, by which a load knows that the rules of a graph are still the same."""
    libyaml = yaml._yaml.get_version_string() if yaml.__with_libyaml__ else None
    parts = {
        "manifests": loading.tree.entry(MANIFESTS).oid,
        "packages": _packages(loading),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "pyyaml": yaml.__version__,
        "libyaml": libyaml,
    }

    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _packages(loading: _Loading) -> dict[str, str]:
    """The digest of each installed package that the manifests import, apart
    from the standard library and graphstage.

    Only the manifests say which packages count. The packages that these
    import in turn depend on what else the process has loaded, and one commit
    has to have one id in every process."""
    names = {
        name
        for run, _ in loading.modules.values()
        for name in (*run.packages, *_modules_in(run))
    }

    return {
        name: _digest(_places(name))
        for name in names - sys.stdlib_module_names - {"graphstage"}
    }


def _imports(source: ast.AST) -> Iterator[str]:
    """The first part of each name that the import statements of a module
    read, also of those inside its functions."""
    for node in ast.walk(source):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.partition(".")[0]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module.partition(".")[0]


def _modules_in(run: _ModuleRun) -> Iterator[str]:
    """The first part of the name of each module that a manifest module holds,
    such as one that `importlib` gave."""
    for value in run.namespace.values():
        name = _namespace_of(value).get("__name__")

        if isinstance(name, str):
            yield name.partition(".")[0]


def _namespace_of(value: object) -> dict:
    """What a module holds, and nothing for any other value. It is read past
    the module's own `__getattribute__`: a module that
    `importlib.util.LazyLoader` made would run its import."""
    if not issubclass(type(value), types.ModuleType):
        return {}

    return object.__getattribute__(value, "__dict__")


def _places(name: str) -> tuple[str, ...]:
    """The folders of a package, or the file of a module that is one file.
    Empty for a module that a program made, and for one that is not
    installed."""
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):  # A module that a program made has no spec.
        return ()

    if spec is None:
        return ()

    if spec.submodule_search_locations:
        return tuple(spec.submodule_search_locations)

    return (spec.origin,) if spec.has_location else ()


@cache
def _digest(places: tuple[str, ...]) -> str:
    """The digest of a package's files, read once in a process. It runs the
    code that it has loaded, whatever changes on disk later."""
    digest = hashlib.sha256()

    for place in map(Path, places):
        files = sorted(place.rglob("*")) if place.is_dir() else [place]

        for file in files:
            if "__pycache__" in file.parts or not file.is_file():
                continue

            content = hashlib.sha256(file.read_bytes()).hexdigest()
            digest.update(f"{file.relative_to(place.parent).as_posix()} {content}\n".encode())

    return digest.hexdigest()
