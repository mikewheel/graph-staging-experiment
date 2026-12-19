"""Manifest loading — from the git tree, never the working directory.

This is load-bearing for fixture F1/F2 and the e2-block branch: the rules ARE
part of the commit, so the compiler must read manifest code from the tree of
the ref being compiled. Mechanics (SPEC §2): read blob text, exec into an
isolated module namespace, collect NodeManifest subclasses. Discovery order is
sorted paths, and the unanimity rule makes identity independent of order by
construction. A manifest may import the standard library, graphstage and
installed packages; an import that Python would serve from the repository's
working directory is refused.

Security posture (SPEC §2): manifest code executes at compile time with the
compiler's privileges. v0 is for single-author repos; run compiles inside the
container. Multi-tenant hardening is roadmap, not a v0 promise.
"""

from __future__ import annotations

import builtins
import os
import site
import sys
import sysconfig
import types
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pygit2

from .errors import ManifestLoadError
from .gitio import MANIFEST_DIR, TreeView
from .manifest import (
    IDENTIFIER_RE,
    EdgeRule,
    FieldIdentity,
    NodeManifest,
    PathIdentity,
)
from .text import is_unicode, printable


# How error messages name what a tree holds at a path.
_ENTRY = {"link": "a symbolic link", "submodule": "a submodule", "file": "a file"}


@dataclass(frozen=True)
class LoadedManifest:
    """One manifest class, instantiated, plus where it came from.

    `dataset` is the module stem (manifests/<dataset>.py) — the name EdgeRule
    targets refer to. `qualname` ("<dataset>.<name>") names the manifest in
    error messages, by the module-level name the class is bound to."""

    dataset: str
    qualname: str
    manifest: NodeManifest


def load_manifests(repo: pygit2.Repository, ref) -> tuple[LoadedManifest, ...]:
    """Every manifest declared in ``manifests/*.py`` at `ref`, in discovery
    order (sorted module paths, then definition order within a module).

    Raises ManifestLoadError on the first module that fails to exec or
    declares something invalid — callers turn that into CompileError
    MANIFEST_LOAD_ERROR.
    """
    tree = ref if isinstance(ref, TreeView) else TreeView(repo, ref)
    loaded: list[LoadedManifest] = []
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

        stem = path.removeprefix("manifests/").removesuffix(".py")
        module_name = f"graphstage_manifests.{stem}"
        earlier = set(_subclasses(NodeManifest))

        try:
            namespace = _run_module(module_name, source, f"<{tree.sha[:7]}:{path}>", checkout)
        except Exception as exc:
            raise ManifestLoadError(path, f"{type(exc).__name__}: {exc}") from exc

        classes = _manifest_classes(path, module_name, namespace, earlier)

        if not classes and not path.endswith("/__init__.py"):
            raise ManifestLoadError(path, "defines no NodeManifest subclass")

        for name, cls in classes.items():
            loaded.append(
                LoadedManifest(
                    dataset=stem,
                    qualname=f"{stem}.{name}",
                    manifest=_validated(path, name, cls),
                )
            )

    return tuple(loaded)


def _subclasses(cls: type) -> list[type]:
    """Every subclass of `cls` alive in this process, at any depth."""
    found: list[type] = []

    for sub in cls.__subclasses__():
        found.append(sub)
        found.extend(_subclasses(sub))

    return found


def _manifest_classes(
    path: str,
    module_name: str,
    namespace: dict,
    earlier: set[type],
) -> dict[str, type[NodeManifest]]:
    """The manifest classes a module defines, by the module-level name each
    is bound to, in definition order.

    A class bound to two names is one manifest, under the first. A manifest
    class left without a module-level name is an error: a `class` statement
    in a loop rebinds one name, and every class but the last would be
    dropped. `earlier` holds the classes that existed before the module ran.
    """
    named: dict[type, str] = {}

    for name, value in namespace.items():
        is_manifest_class = (
            isinstance(value, type)
            and issubclass(value, NodeManifest)
            and value.__module__ == module_name
        )

        if is_manifest_class:
            named.setdefault(value, name)

    unnamed = sorted(
        {
            cls.__name__
            for cls in _subclasses(NodeManifest)
            if cls not in earlier and cls not in named and cls.__module__ == module_name
        }
    )

    if unnamed:
        raise ManifestLoadError(
            path,
            f"defines NodeManifest subclass {', '.join(unnamed)} with no module-level "
            "name of its own; bind each manifest class to a separate top-level name",
        )

    return {
        name: cls
        for cls, name in named.items()
    }


def _run_module(
    module_name: str,
    source: str,
    filename: str,
    checkout: Path | None = None,
) -> dict:
    """Run one manifest module's source and return its namespace.

    The source is compiled without the `__future__` imports of this file, so
    annotations in a manifest are evaluated unless the manifest opts out
    itself. The module sits in `sys.modules` while it runs, because
    `dataclasses` looks a class's module up there. `checkout` is the
    repository's working directory, which the module may not import from."""
    module = types.ModuleType(module_name)
    code = compile(source, filename, "exec", dont_inherit=True)

    if checkout is not None:
        module.__dict__["__builtins__"] = _builtins_without_the_checkout(checkout)

    displaced = sys.modules.get(module_name)
    sys.modules[module_name] = module

    try:
        exec(code, module.__dict__)  # noqa: S102 — the whole design executes rules
    finally:
        if displaced is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = displaced

    return module.__dict__


def _builtins_without_the_checkout(checkout: Path) -> dict:
    """The builtins a manifest module runs with. Their `import` refuses a
    module that Python found in the repository's working directory.

    Python resolves an import through `sys.path`, which holds the current
    directory when the compiler runs inside the data repository. A helper
    module found there holds whatever is checked out, so the same commit
    would compile to different graphs on different days."""

    def checked_import(name, globals=None, locals=None, fromlist=(), level=0):
        module = builtins.__import__(name, globals, locals, fromlist, level)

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

    return {**vars(builtins), "__import__": checked_import}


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


@cache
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


def _validated(path: str, name: str, cls: type[NodeManifest]) -> NodeManifest:
    """An instance of `cls` whose declarations the compiler can use.

    The instance is checked, so a value set in `__init__` or returned by a
    property is held to the same rules as a class attribute."""
    try:
        manifest = cls()
    except Exception as exc:
        raise ManifestLoadError(path, f"{name} could not be instantiated: {exc}") from exc

    def declared(attribute: str) -> object:
        try:
            return getattr(manifest, attribute, None)
        except Exception as exc:
            raise ManifestLoadError(
                path, f"{name}.{attribute} raised {type(exc).__name__}: {exc}"
            ) from exc

    label = declared("label")

    if not isinstance(label, str) or not IDENTIFIER_RE.fullmatch(label):
        raise ManifestLoadError(
            path,
            f"{name}.label must be a Cypher-safe identifier starting with a letter, "
            f"got {label!r} (the leading-letter rule also keeps the reserved "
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
            path, f'{name}.on_delete must be "block" or "cascade", got {on_delete!r}'
        )

    edges = declared("edges")
    is_a_sequence_of_rules = isinstance(edges, (list, tuple)) and all(
        isinstance(rule, EdgeRule)
        for rule in edges
    )

    if not is_a_sequence_of_rules:
        raise ManifestLoadError(
            path,
            f"{name}.edges must be a list or tuple of EdgeRule instances, got {edges!r}",
        )

    return manifest
