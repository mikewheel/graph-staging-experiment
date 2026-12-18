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
        namespace: dict = {"__name__": module_name}

        try:
            code = compile(source, f"<{tree.sha[:7]}:{path}>", "exec")
            exec(code, namespace)  # noqa: S102 — the whole design executes rules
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


def _validated(path: str, cls: type[NodeManifest]) -> NodeManifest:
    name = cls.__name__

    label = getattr(cls, "label", None)
    if not isinstance(label, str) or not IDENTIFIER_RE.fullmatch(label):
        raise ManifestLoadError(
            path,
            f"{name}.label must be a Cypher-safe identifier starting with a letter, "
            f"got {label!r} (the leading-letter rule also keeps the reserved "
            "_Staged/_StagingMeta namespace out of reach)",
        )

    identity = getattr(cls, "identity", None)
    if identity is PathIdentity or identity is FieldIdentity:
        raise ManifestLoadError(path, f"{name}.identity must be an instance, e.g. PathIdentity()")
    if identity is not None and not isinstance(identity, (FieldIdentity, PathIdentity)):
        raise ManifestLoadError(
            path, f"{name}.identity must be FieldIdentity(...), PathIdentity(), or None"
        )

    on_delete = getattr(cls, "on_delete", "block")
    if on_delete not in ("block", "cascade"):
        raise ManifestLoadError(
            path, f'{name}.on_delete must be "block" or "cascade", got {on_delete!r}'
        )

    edges = getattr(cls, "edges", ())
    if not all(isinstance(rule, EdgeRule) for rule in edges):
        raise ManifestLoadError(path, f"{name}.edges must contain only EdgeRule instances")

    try:
        return cls()
    except Exception as exc:
        raise ManifestLoadError(path, f"{name} could not be instantiated: {exc}") from exc
