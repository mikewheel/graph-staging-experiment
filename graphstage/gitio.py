"""Reading a commit from git.

The compiler asks for one folder or one file at a time, so a tree is read as
far as the rules need it. It never reads the working directory.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

import pygit2

from .errors import MissingObjectError, UnknownRefError
from .text import near, printable

DATA_SUFFIXES = (".yaml", ".yml", ".json")
MANIFESTS = "manifests"

_PARTIAL_CLONE = (
    "A partial clone (--filter) leaves objects out, and graphstage reads only what is on "
    "disk: use a full clone."
)


@dataclass(frozen=True)
class Entry:
    """What a folder holds under one name."""

    kind: str  # "file", "link" (a symbolic link), "folder" or "submodule"
    oid: str


def is_data_name(name: str) -> bool:
    """Whether a file name has the ending of a data file, in any letter case."""
    return name.lower().endswith(DATA_SUFFIXES)


def suffix_of(name: str) -> str:
    """The ending of a data file's name, in lower case."""
    return next(
        suffix
        for suffix in DATA_SUFFIXES
        if name.lower().endswith(suffix)
    )


def near_file(name: str, known: Iterable[str]) -> str | None:
    """The first of the known names of data files that `name` is close to, or
    that has another ending and the same name before it. None when there is
    none."""
    known = tuple(known)

    return near(name, known) or next(
        (
            other
            for other in known
            if other != name and other.rpartition(".")[0] == name.rpartition(".")[0]
        ),
        None,
    )


def join(folder: str, name: str) -> str:
    """The path of a name in a folder, where "" is the root."""
    return f"{folder}/{name}" if folder else name


def repository_of(
    repo: pygit2.Repository | str | os.PathLike,
) -> pygit2.Repository:
    """A repository that is given as one or as a path."""
    return repo if isinstance(repo, pygit2.Repository) else pygit2.Repository(os.fspath(repo))


def resolve_commit(repo: pygit2.Repository, ref) -> pygit2.Commit:
    """The commit that a ref, an Oid or a Commit names."""
    found = _resolve(repo, ref)

    try:
        return found.peel(pygit2.Commit)
    except (ValueError, pygit2.GitError) as exc:
        raise _unknown(repo, ref) from exc


def _resolve(repo: pygit2.Repository, ref) -> pygit2.Object:
    if isinstance(ref, pygit2.Object):
        return ref

    try:
        return repo[ref] if isinstance(ref, pygit2.Oid) else repo.revparse_single(str(ref))
    except (KeyError, ValueError, pygit2.GitError) as exc:
        raise _unknown(repo, ref) from exc


def _unknown(repo: pygit2.Repository, ref) -> UnknownRefError:
    if str(ref) == "HEAD" and repo.head_is_unborn:
        return UnknownRefError("'HEAD' does not name a commit, because this branch has no commit yet")

    return UnknownRefError(f"{str(ref)!r} does not name a commit in this repository")


def descends(
    repo: pygit2.Repository,
    commit: str,
    ancestor: str,
) -> bool:
    """Whether a commit is `ancestor` or comes after it."""
    try:
        return commit == ancestor or repo.descendant_of(commit, ancestor)
    except (KeyError, pygit2.GitError) as exc:
        raise MissingObjectError(
            f"the history between {ancestor[:7]} and {commit[:7]} cannot be read ({exc}). `git fsck` lists "
            "what is missing"
        ) from exc


class TreeView:
    """The files of one commit, or of a tree that no commit names, such as the
    result of a merge that nobody has stored.

    Paths are relative to the root of the repository, and "" is the root."""

    def __init__(self, repo: pygit2.Repository, ref):
        self.repo = repo
        found = _resolve(repo, ref)

        if isinstance(found, pygit2.Tree):
            self.commit, tree = None, found
        else:
            commit = resolve_commit(repo, ref)
            self.commit = str(commit.id)
            tree = self._object(str(commit.tree_id), f"commit {self.commit[:7]}, its root folder")

        self.id = str(tree.id)
        self._folders: dict[str, Mapping[str, Entry]] = {"": self._listed(tree)}
        self._children: dict[str, tuple[str, ...]] = {}

    @staticmethod
    def _listed(tree: pygit2.Tree) -> Mapping[str, Entry]:
        found = {}

        for entry in tree:
            kind = {"tree": "folder", "commit": "submodule"}.get(entry.type_str, "file")

            if entry.filemode == pygit2.enums.FileMode.LINK:
                kind = "link"

            found[entry.name] = Entry(kind, str(entry.id))

        return MappingProxyType(dict(sorted(found.items())))

    def folder(self, path: str) -> Mapping[str, Entry]:
        """What lies directly in a folder, by name, in name order. Empty for a
        path that is no folder."""
        if path not in self._folders:
            entry = self.entry(path)
            is_a_folder = entry is not None and entry.kind == "folder"
            self._folders[path] = self._listed(self._object(entry.oid, path)) if is_a_folder else {}

        return self._folders[path]

    def entry(self, path: str) -> Entry | None:
        folder, _, name = path.rpartition("/")

        return self.folder(folder).get(name)

    def kind(self, path: str) -> str | None:
        """"file", "link", "folder" or "submodule", and None for nothing."""
        if path == "":
            return "folder"

        entry = self.entry(path)

        return entry.kind if entry else None

    def children(self, path: str) -> tuple[str, ...]:
        """The names directly in a folder, in name order. Every record can ask
        for one folder, so they share its tuple."""
        if path not in self._children:
            self._children[path] = tuple(self.folder(path))

        return self._children[path]

    def read(self, path: str) -> bytes | None:
        """The content of a file, and None when there is no file at the path."""
        entry = self.entry(path)

        return self.blob(entry.oid, path) if entry and entry.kind == "file" else None

    def blob(self, oid: str, path: str = "") -> bytes:
        return self._object(oid, path).data

    def _object(self, oid: str, path: str) -> pygit2.Object:
        try:
            return self.repo[oid]
        except KeyError as exc:
            raise MissingObjectError(
                f"{printable(path)}: git object {oid} is not in this repository. {_PARTIAL_CLONE}"
            ) from exc
        except pygit2.GitError as exc:
            raise MissingObjectError(
                f"{printable(path)}: git object {oid} cannot be read ({exc}). The repository's "
                "object store is damaged, and `git fsck` lists what is."
            ) from exc
