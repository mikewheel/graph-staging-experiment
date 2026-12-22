"""Loading manifests from the commit being compiled (SPEC §2.4).

The rules are part of the commit, so the loader reads `manifests/**/*.py`
from the git tree of the ref and ignores the working directory. Each file is
run in a module namespace of its own, and the NodeManifest subclasses it
defines are collected. Modules load in sorted path order. A file's key does
not depend on that order, because all its manifests must agree on it.

A manifest may import the standard library, graphstage and installed
packages. An `import` statement that is relative, or that reads a module from
the repository's working directory, is refused.

Manifest modules share code through a second name that one of them gives
itself in `sys.modules`. The name serves one call of `load_manifests`, which
removes it when it ends, and an `import` statement refuses the manifest
module of another call.

Manifest code runs at compile time with the privileges of the compiling
process and no sandbox, so compile only repositories whose manifests are
trusted.
"""

from __future__ import annotations

import builtins
import os
import site
import sys
import sysconfig
import types
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache, cached_property, lru_cache
from itertools import count
from operator import attrgetter
from pathlib import Path
from threading import get_ident, local

import pygit2

from .errors import ManifestLoadError
from .gitio import MANIFEST_DIR, TreeView
from .manifest import (
    IDENTIFIER_RE,
    EdgeRule,
    FieldIdentity,
    IdentityStrategy,
    NodeManifest,
    PathIdentity,
)
from .text import failure, is_unicode, printable, shown, stable


# How error messages name what a tree holds at a path.
_ENTRY = {"link": "a symbolic link", "submodule": "a submodule", "file": "a file"}

"""
What manifest code can raise that the compiler reports as MANIFEST_LOAD_ERROR.
`sys.exit()` in a manifest would otherwise end the compile with its status.
"""
RAISED_BY_RULES = (Exception, SystemExit, GeneratorExit)

"""
The attribute with which the loader marks a class that a `class` statement of
a manifest module built: the module's name and the number of its run. A copy
of the class has it too.
"""
_BUILT_IN = "__graphstage_run__"

# What the name of a manifest module starts with, before its path below `manifests/`.
_PACKAGE = "graphstage_manifests."

# The number of the load that each thread is running, as its attribute `load`.
_RUNNING = local()


@dataclass(frozen=True)
class LoadedManifest:
    """One manifest class, instantiated, plus where it came from and what it
    declares.

    `dataset` is the module's path below `manifests/` without `.py`, and the
    name an EdgeRule's `target` uses: `sub/team` for `manifests/sub/team.py`.
    `qualname` ("<dataset>.<name>") names the manifest in error messages, by
    the module-level name the class is bound to.

    The compiler reads the declarations here and not from `manifest`, where
    one can be a property that answers differently each time.
    `identified_by` names the identity in error messages."""

    dataset: str
    qualname: str
    manifest: NodeManifest
    label: str
    identity: IdentityStrategy | None
    identified_by: str
    edges: tuple[EdgeRule, ...]
    on_delete: str


def load_manifests(repo: pygit2.Repository, ref) -> tuple[LoadedManifest, ...]:
    """Every manifest declared in a ``.py`` file under ``manifests/`` at `ref`,
    at any depth, in discovery order (sorted module paths, then definition
    order within a module).

    Raises ManifestLoadError on the first module that fails to exec or
    declares something invalid — callers turn that into CompileError
    MANIFEST_LOAD_ERROR.

    A second name that a module gave itself in `sys.modules` is gone when the
    call returns or raises, so a later call finds no code of this commit.
    """
    tree = ref if isinstance(ref, TreeView) else TreeView(repo, ref)
    root = tree.kind(MANIFEST_DIR.rstrip("/"))
    checkout = Path(repo.workdir).resolve() if repo.workdir else None

    if root not in (None, "folder"):
        """
        Without this check the commit would compile as one with no rules,
        and the plan would delete every node.
        """
        raise ManifestLoadError(
            MANIFEST_DIR.rstrip("/"),
            f"is {_ENTRY[root]} in this commit; rules are read from a folder of "
            "regular files, and links and submodules are not followed",
        )

    loading = _Loading()
    outer = getattr(_RUNNING, "load", None)
    _RUNNING.load = loading.number

    try:
        return tuple(_run_modules(tree, checkout, loading))
    finally:
        _RUNNING.load = outer
        _forget_second_names(loading)


def _run_modules(
    tree: TreeView,
    checkout: Path | None,
    loading: _Loading,
) -> list[LoadedManifest]:
    """Run the manifest modules of a tree in path order, and return their
    manifests."""
    loaded: list[LoadedManifest] = []

    for path, source in tree.manifest_sources():
        if not is_unicode(path):
            raise ManifestLoadError(printable(path), "the file's name is not valid UTF-8")

        if tree.kind(path) != "file":
            raise ManifestLoadError(
                path,
                f"is {_ENTRY[tree.kind(path)]}; links and submodules are not followed",
            )

        if not is_unicode(source):
            raise ManifestLoadError(path, "not valid UTF-8")

        stem = path.removeprefix(MANIFEST_DIR).removesuffix(".py")
        filename = f"<{tree.sha[:7]}:{path}>"

        try:
            run = _run_module(f"{_PACKAGE}{stem}", source, filename, checkout, loading)
        except RAISED_BY_RULES as exc:
            raise ManifestLoadError(path, failure(exc)) from exc

        classes = _manifest_classes(path, run, loading)
        loading.manifests[path] = run, classes

        if not classes and not path.endswith("/__init__.py"):
            raise ManifestLoadError(path, "defines no NodeManifest subclass")

        loaded.extend(
            _validated(path, stem, name, cls)
            for name, cls in classes.items()
        )

    return loaded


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
    return f"{MANIFEST_DIR}{name.removeprefix(_PACKAGE)}.py"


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
    built: list[type]  # made by the module's `class` statements, in order
    imports: dict[tuple, object]  # what `__import__` returned, by the name and `from` list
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
    """One call of `load_manifests`: the modules that have run, by their
    paths, each with its manifest classes by name.

    `started` holds the run of every module that the call started, also of
    one that raised. `forgotten` holds the second names that the call
    removed from `sys.modules` when it ended, each with the path of its
    module."""

    manifests: dict[str, tuple[_ModuleRun, dict[str, type]]] = field(default_factory=dict)
    started: list[_ModuleRun] = field(default_factory=list)
    forgotten: dict[str, str] = field(default_factory=dict)
    number: int = field(default_factory=count().__next__)

    def ran(self, number: int) -> bool:
        """Whether a run of a module, by its number, is one of this load."""
        return any(
            run.number == number
            for run, _ in self.manifests.values()
        )

    def home_of(self, cls: type) -> str | None:
        """The path of the earlier manifest module that made a class, which
        carries the name of that run as its `__module__`."""
        made_in = getattr(cls, "__module__", None)

        for path, (run, _) in self.manifests.items():
            if made_in is run.name:
                return path

        return None

    def classes(self) -> list[type]:
        """The manifest classes of the modules that have run."""
        return [
            cls
            for _, classes in self.manifests.values()
            for cls in classes.values()
        ]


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


def _is_manifest_class(value: object) -> bool:
    """Whether a value is a subclass of NodeManifest. A lazy object that fails
    when it is asked is none."""
    try:
        return (
            isinstance(value, type)
            and issubclass(value, NodeManifest)
            and value is not NodeManifest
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


def _has_a_label(cls: type) -> bool:
    """Whether a class gives its instances a `label`, read from an instance
    as a manifest's is. A class that fails when it is asked counts as one
    with a label."""
    try:
        return getattr(cls(), "label", None) is not None
    except RAISED_BY_RULES:
        return True


def _declared_by(cls: type, name: str) -> object:
    """What the nearest class in the bases of `cls` holds under a name, as it
    stands in the body of that class."""
    for base in cls.__mro__:
        if name in vars(base):
            return vars(base)[name]

    return None


def _stands_for(manifest: type, cls: type) -> bool:
    """Whether a manifest puts the label of a class on the files that the
    class matches: it is the class, or it extends the class, gives the same
    `label` and inherits `matches`.

    The labels are read from an instance, as a manifest's is. A class that
    fails when it is made, such as a base that refuses to be a manifest
    itself, gives the label that its body or a base declares. `matches` is
    compared as the classes declare it and is not run, so a subclass that
    overrides an attribute which `matches` reads still stands for its base."""
    if manifest is cls:
        return True

    if cls not in manifest.__mro__:
        return False

    if _declared_by(manifest, "matches") is not _declared_by(cls, "matches"):
        return False

    try:
        ours = manifest().label
    except RAISED_BY_RULES:
        return False

    try:
        theirs = cls().label
    except RAISED_BY_RULES:
        theirs = _declared_by(cls, "label")

    try:
        return bool(ours == theirs)
    except RAISED_BY_RULES:
        return False


def _manifest_classes(
    path: str,
    run: _ModuleRun,
    loading: _Loading,
) -> dict[str, type[NodeManifest]]:
    """The manifest classes a module defines, by the module-level name each
    is bound to, in definition order.

    A manifest is a NodeManifest subclass that is bound to a module-level
    name and belongs to no package. A class bound to two names is one
    manifest, under the first.

    A manifest class that a `class` statement built and that no name leads
    to is an error: a `class` statement in a loop rebinds one name, and
    every class but the last would be dropped. Two kinds are left alone: a
    base of a named manifest, and a class whose decorator bound a copy in
    its place, as `@dataclass(slots=True)` does.

    A class of this run on a base that a `class` statement of another
    compile built is an error too: it would give the commit the rules of
    another. So is a class with a label that a call of a manifest module of
    another compile made, which would take its label out of the graph when
    dropped. A class that a `class` statement of another compile built is
    that compile's own, which Python or a package handed back, and makes no
    manifest.

    A class with a label that a function of an earlier manifest module of the
    commit made for this one belongs to the module that made it. Its name is
    left alone when a manifest of this module, or of a module before it,
    stands for the class: it extends the class, gives the same label and
    inherits `matches`. Any other name for it is an error, because the label
    would be missing from the files that the class matches.
    """
    named: dict[type, str] = {}
    made_elsewhere: dict[str, tuple[type, str]] = {}

    for name, value in run.namespace.items():
        if not _is_manifest_class(value):
            continue

        kept = _on_a_class_of_another_compile(run, loading, value)

        if kept is not None:
            raise ManifestLoadError(
                path,
                f"{name} extends a class that another compile of {kept} built, and "
                "holds the rules of that commit; a package may keep no manifest class "
                "between compiles (SPEC §2.4), and a loop that leaves the name belongs "
                "inside a function",
            )

        if _is_own(run, value):
            named.setdefault(value, name)

            continue

        home = loading.home_of(value)
        kept = _made_by_a_call_of_another_compile(value) if home is None else None

        if kept is not None and _has_a_label(value):
            raise ManifestLoadError(
                path,
                f"{name} is a class that another compile of {kept} made, and holds the "
                "rules of that commit; a package may keep no manifest class between "
                "compiles (SPEC §2.4), and a loop that leaves the name belongs inside a "
                "function",
            )

        if home is not None and _has_a_label(value):
            made_elsewhere[name] = value, home

    manifests = [*named, *loading.classes()]

    for name, (cls, home) in made_elsewhere.items():
        stood_for = any(
            _stands_for(manifest, cls)
            for manifest in manifests
        )

        if not stood_for:
            raise ManifestLoadError(
                path,
                f"{name} is a class that {home} made, and no manifest extends it with its "
                f"label and its matches unchanged; to make a manifest of it here, subclass "
                f"it (`class {name}(...): pass`), and `del {name}` removes a name that is "
                "not meant as a manifest",
            )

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
        cls.__qualname__
        for cls in run.built
        if _is_manifest_class(cls) and cls not in in_use
    )
    unnamed = [
        f"{count - copies[name]} NodeManifest subclass(es) named {name}"
        for name, count in sorted(left.items())
        if count > copies[name]
    ]

    if unnamed:
        raise ManifestLoadError(
            path,
            f"leaves {', '.join(unnamed)} without a module-level name; bind each "
            "manifest class to a top-level name of its own",
        )

    return {
        name: cls
        for cls, name in named.items()
    }


def _forget_second_names(loading: _Loading) -> None:
    """Remove from `sys.modules` every name that leads to a manifest module
    that a load started, and note each with the path of its module.

    A manifest module shares its code under such a name (SPEC §2.4). Left
    behind, the name would lead a later compile of the process to the code of
    this commit: `gse plan` compiles the starting commit and the target
    commit one after the other.

    The modules are found by their identity, and no other value in
    `sys.modules` is asked anything: asked for its name, a module that
    `importlib.util.LazyLoader` made would run its import."""
    started = {
        id(run.module): run.name
        for run in loading.started
    }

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
            loading.forgotten[str(key)] = _path_of(name)


def _run_module(
    module_name: str,
    source: str,
    filename: str,
    checkout: Path | None,
    loading: _Loading,
) -> _ModuleRun:
    """Run one manifest module's source.

    The source is compiled without the `__future__` imports of this file, so
    annotations in a manifest are evaluated unless the manifest opts out
    itself. The module sits in `sys.modules` while it runs, because
    `dataclasses` looks a class's module up there. `checkout` is the
    repository's working directory, which the module may not import from."""
    name = _RunName(module_name)
    name.load = loading.number
    module = types.ModuleType(name)
    code = compile(source, filename, "exec", dont_inherit=True)
    run = _ModuleRun(module, name, module.__dict__, [], {})
    module.__dict__["__builtins__"] = _module_builtins(checkout, run, loading)
    loading.started.append(run)

    key = _ThreadKey(run.name)
    displaced = sys.modules.get(key)
    sys.modules[key] = module

    try:
        exec(code, module.__dict__)  # noqa: S102 — the whole design executes rules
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


def _module_builtins(
    checkout: Path | None,
    run: _ModuleRun,
    loading: _Loading,
) -> dict:
    """The builtins a manifest module runs with.

    Their `__build_class__`, which every `class` statement calls, adds the
    new class to `run.built`, and marks a manifest class with the run. The
    loader holds the classes there, so what it finds does not depend on when
    the garbage collector runs. It refuses to build a manifest class while
    the thread runs another load than the module's: a package, a builtin or
    an object in `sys.modules` has kept a function of the module, which
    would give the commit being compiled the rules of another.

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

    def gone(name: str) -> ImportError:
        return ImportError(
            f"{name!r} is a second name of {forgotten[name]}, and it lasts until the "
            "manifests of the commit have loaded; import it at the top of the manifest module"
        )

    def recording_build_class(*args, **kwargs):
        cls = builtins.__build_class__(*args, **kwargs)
        running = getattr(_RUNNING, "load", None)

        if _is_manifest_class(cls) and running not in (None, run.name.load):
            raise RuntimeError(
                f"a function of {_path_of(run.name)} from another compile built the "
                f"manifest class {cls.__qualname__} in this one, with the rules of that "
                "commit; manifest modules share code under a second name, which an "
                "`import` statement reads (SPEC §2.4)"
            )

        run.built.append(cls)

        if _is_manifest_class(cls):
            type.__setattr__(cls, _BUILT_IN, (run.name, run.number))

        return cls

    def checked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level:
            raise ImportError(
                "a manifest cannot use a relative import: each module under manifests/ "
                "is run on its own, so shared code belongs in an installed package"
            )

        if name in forgotten:
            # Python would fail on the package of a dotted name, or import a module of the same name.
            raise gone(name)

        try:
            module = builtins.__import__(name, globals, locals, fromlist, level)
        except ModuleNotFoundError as exc:
            if exc.name not in forgotten:
                raise

            raise gone(exc.name) from exc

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
                )

        return module

    return {
        **vars(builtins),
        "__build_class__": recording_build_class,
        "__import__": checked_import,
    }


def _modules_named(
    module: object,
    name: str,
    fromlist,
) -> list[object]:
    """What `__import__` returned for one import statement, and what
    `sys.modules` holds under the names in the statement. A package is asked
    for no attribute here, since it can make a value when it is asked."""
    names = [name]
    names.extend(
        f"{name}.{item}"
        for item in fromlist or ()
    )

    return [module, *map(sys.modules.get, names)]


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


def _validated(
    path: str,
    dataset: str,
    name: str,
    cls: type[NodeManifest],
) -> LoadedManifest:
    """An instance of `cls` with declarations that the compiler can use.

    The instance is checked, so a value set in `__init__` or returned by a
    property is held to the same rules as a class attribute."""
    try:
        manifest = cls()
    except RAISED_BY_RULES as exc:
        raise ManifestLoadError(path, f"{name} could not be instantiated: {failure(exc)}") from exc

    def declared(attribute: str) -> object:
        try:
            return getattr(manifest, attribute, None)
        except RAISED_BY_RULES as exc:
            raise ManifestLoadError(path, f"{name}.{attribute} raised {failure(exc)}") from exc

    label = declared("label")

    if not isinstance(label, str) or not IDENTIFIER_RE.fullmatch(label):
        raise ManifestLoadError(
            path,
            f"{name}.label must be a Cypher-safe identifier starting with a letter, "
            f"got {shown(label)} (the leading-letter rule also keeps the reserved "
            "_Staged/_StagingMeta namespace out of reach)",
        )

    identity = declared("identity")

    if identity is PathIdentity or identity is FieldIdentity:
        raise ManifestLoadError(path, f"{name}.identity must be an instance, e.g. PathIdentity()")

    if identity is not None and not isinstance(identity, (FieldIdentity, PathIdentity)):
        raise ManifestLoadError(
            path, f"{name}.identity must be FieldIdentity(...), PathIdentity(), or None"
        )

    on_delete = declared("on_delete")

    if not isinstance(on_delete, str) or on_delete not in ("block", "cascade"):
        raise ManifestLoadError(
            path, f'{name}.on_delete must be "block" or "cascade", got {shown(on_delete)}'
        )

    edges = declared("edges")
    is_a_sequence_of_rules = isinstance(edges, (list, tuple)) and all(
        isinstance(rule, EdgeRule)
        for rule in edges
    )

    if not is_a_sequence_of_rules:
        raise ManifestLoadError(
            path,
            f"{name}.edges must be a list or tuple of EdgeRule instances, got {shown(edges)}",
        )

    return LoadedManifest(
        dataset=dataset,
        qualname=f"{dataset}.{name}",
        manifest=manifest,
        label=label,
        identity=identity,
        identified_by=_described(identity),
        edges=tuple(edges),
        on_delete=on_delete,
    )


def _described(identity: IdentityStrategy | None) -> str:
    """What an identity says of itself, or the name of its class if it cannot."""
    if identity is None:
        return ""

    try:
        return stable(str(identity.describe()))
    except RAISED_BY_RULES:
        return type(identity).__name__
