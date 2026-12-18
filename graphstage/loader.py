"""Manifest loading — from the git tree, never the working directory.

This is load-bearing for fixture F1/F2 and the e2-block branch: the rules ARE
part of the commit, so the compiler must read manifest code from the tree of
the ref being compiled. Mechanics (SPEC §2): read blob text, exec into an
isolated module namespace, collect NodeManifest subclasses. Discovery order is
sorted paths, and the unanimity rule makes identity independent of order by
construction.

Security posture (SPEC §2): manifest code executes at compile time with the
compiler's privileges. v0 is for single-author repos; run compiles inside the
container. Multi-tenant hardening is roadmap, not a v0 promise.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass

import pygit2

from .errors import ManifestLoadError
from .gitio import TreeView
from .manifest import (
    IDENTIFIER_RE,
    EdgeRule,
    FieldIdentity,
    NodeManifest,
    PathIdentity,
)
from .text import is_unicode, printable


@dataclass(frozen=True)
class LoadedManifest:
    """One manifest class, instantiated, plus where it came from.

    `dataset` is the module stem (manifests/<dataset>.py) — the name EdgeRule
    targets refer to. `qualname` ("<dataset>.<ClassName>") names the manifest
    in error messages."""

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
    for path, source in tree.manifest_sources():
        if not is_unicode(path):
            raise ManifestLoadError(printable(path), "the file's name is not valid UTF-8")

        if not is_unicode(source):
            raise ManifestLoadError(path, "not valid UTF-8")

        stem = path.removeprefix("manifests/").removesuffix(".py")
        module_name = f"graphstage_manifests.{stem}"

        try:
            namespace = _run_module(module_name, source, f"<{tree.sha[:7]}:{path}>")
        except Exception as exc:
            raise ManifestLoadError(path, f"{type(exc).__name__}: {exc}") from exc

        classes = [
            obj
            for obj in namespace.values()
            if isinstance(obj, type)
            and issubclass(obj, NodeManifest)
            and obj is not NodeManifest
            and obj.__module__ == module_name
        ]
        if not classes and not path.endswith("/__init__.py"):
            raise ManifestLoadError(path, "defines no NodeManifest subclass")
        for cls in classes:  # definition order — dicts preserve it
            loaded.append(
                LoadedManifest(
                    dataset=stem,
                    qualname=f"{stem}.{cls.__name__}",
                    manifest=_validated(path, cls),
                )
            )
    return tuple(loaded)


def _run_module(module_name: str, source: str, filename: str) -> dict:
    """Run one manifest module's source and return its namespace.

    The source is compiled without the `__future__` imports of this file, so
    annotations in a manifest are evaluated unless the manifest opts out
    itself. The module sits in `sys.modules` while it runs, because
    `dataclasses` looks a class's module up there."""
    module = types.ModuleType(module_name)
    code = compile(source, filename, "exec", dont_inherit=True)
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


def _validated(path: str, cls: type[NodeManifest]) -> NodeManifest:
    """An instance of `cls` whose declarations the compiler can use.

    The instance is checked, so a value set in `__init__` or returned by a
    property is held to the same rules as a class attribute."""
    name = cls.__name__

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
