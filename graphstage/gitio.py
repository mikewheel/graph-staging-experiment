"""Git plumbing: trees in, raw deltas out.

Two disciplines live here, both load-bearing:

- Candidate discovery (SPEC §1.3): data files are tree paths ending in
  `.yaml`, `.yml` or `.json` outside manifests/. Everything else is invisible
  to the compiler — no node, no error. A stray README cannot detonate a
  path-based predicate.

- Raw deltas (SPEC §3): statuses old_ref -> new_ref with rename detection
  OFF — `find_similar()` is never called. Renames MUST arrive as D+A;
  fixture B1 tests exactly this, and pygit2's similarity heuristic would
  helpfully break the test if allowed.
"""

from __future__ import annotations

from typing import Literal

import pygit2

from .errors import MissingObjectError, UnknownRefError

DATA_SUFFIXES = (".yaml", ".yml", ".json")
MANIFEST_DIR = "manifests/"

GitDelta = list[tuple[Literal["A", "M", "D"], str]]

_PARTIAL_CLONE = (
    "A partial clone (--filter) leaves objects out, and the compiler reads only "
    "what is on disk: compile in a full clone."
)


def _stored(repo: pygit2.Repository, oid: pygit2.Oid, path: str) -> pygit2.Object:
    """The object `oid`, which the tree holds at `path`."""
    try:
        return repo[oid]
    except KeyError as exc:
        raise MissingObjectError(
            f"{path}: git object {oid} is not in this repository. {_PARTIAL_CLONE}"
        ) from exc


def _tree_of(commit: pygit2.Commit) -> pygit2.Tree:
    try:
        return commit.tree
    except (KeyError, pygit2.GitError) as exc:
        raise MissingObjectError(
            f"commit {str(commit.id)[:7]}: its tree is not in this repository. {_PARTIAL_CLONE}"
        ) from exc


def resolve_commit(repo: pygit2.Repository, ref) -> pygit2.Commit:
    """A commit from whatever callers hold: a rev string ('main', a SHA), an
    Oid, or a Commit. Raises UnknownRefError when the ref names no commit."""
    if isinstance(ref, pygit2.Commit):
        return ref

    try:
        if isinstance(ref, pygit2.Oid):
            return repo[ref].peel(pygit2.Commit)

        return repo.revparse_single(str(ref)).peel(pygit2.Commit)
    except (KeyError, ValueError, pygit2.GitError) as exc:
        raise UnknownRefError(f"{str(ref)!r} does not name a commit in this repository") from exc


def is_data_path(path: str) -> bool:
    return path.endswith(DATA_SUFFIXES) and not path.startswith(MANIFEST_DIR)


def is_manifest_path(path: str) -> bool:
    return path.startswith(MANIFEST_DIR) and path.endswith(".py")


def tree_paths(repo: pygit2.Repository, tree: pygit2.Tree) -> list[str]:
    """Every blob path in the tree, sorted."""
    out: list[str] = []

    def walk(node: pygit2.Tree, prefix: str) -> None:
        for entry in node:
            path = f"{prefix}{entry.name}"
            if entry.type_str == "tree":
                walk(_stored(repo, entry.id, f"{path}/"), f"{path}/")
            else:
                out.append(path)

    walk(tree, "")
    return sorted(out)


def read_blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str) -> str | None:
    """One blob's text as of one tree, or None if absent."""
    if path not in tree:
        return None
    entry = tree[path]
    if entry.type_str != "blob":
        return None
    # Bytes that are not UTF-8 survive as surrogates, so the read never
    # raises; the parser reports such a file as PARSE_ERROR.
    return _stored(repo, entry.id, path).data.decode("utf-8", "surrogateescape")


class TreeView:
    """One commit's tree, seen the way the compiler needs it: manifest sources
    by sorted path, candidate data files on demand, single-blob reads."""

    def __init__(self, repo: pygit2.Repository, ref):
        self.repo = repo
        self.commit = resolve_commit(repo, ref)
        self.tree = _tree_of(self.commit)

    @property
    def sha(self) -> str:
        return str(self.commit.id)

    def manifest_sources(self) -> list[tuple[str, str]]:
        """[(path, source)] for every ``manifests/*.py``, in sorted-path
        (discovery) order."""
        return [
            (path, read_blob(self.repo, self.tree, path))
            for path in tree_paths(self.repo, self.tree)
            if is_manifest_path(path)
        ]

    def data_paths(self) -> list[str]:
        """Every candidate data-file path, sorted."""
        return [p for p in tree_paths(self.repo, self.tree) if is_data_path(p)]

    def kind(self, path: str) -> str | None:
        """What this tree holds at `path`: "file", "link" (a symbolic link),
        "folder", "submodule", or None for nothing."""
        if path not in self.tree:
            return None

        entry = self.tree[path]

        if entry.type_str == "tree":
            return "folder"

        if entry.type_str == "commit":
            return "submodule"

        return "link" if entry.filemode == pygit2.enums.FileMode.LINK else "file"

    def has_data_file(self, path: str) -> bool:
        """Existence-gate for auto-hydration: is this exact path a candidate
        data file in THIS tree? (One tree lookup; no walk.)"""
        return is_data_path(path) and path in self.tree and self.tree[path].type_str == "blob"

    def read(self, path: str) -> str | None:
        return read_blob(self.repo, self.tree, path)


def git_delta(repo: pygit2.Repository, old_ref, new_ref) -> GitDelta:
    """Raw A/M/D statuses old_ref -> new_ref, rename detection OFF.

    `old_ref=None` means "before the first commit": every file arrives as an
    add (the same swap trick the fixture's diff_for uses — diffing a first
    commit against the empty tree the wrong way round reports everything as
    deleted).
    """
    new_tree = _tree_of(resolve_commit(repo, new_ref))
    old_tree = None if old_ref is None else _tree_of(resolve_commit(repo, old_ref))

    try:
        if old_tree is None:
            diff = new_tree.diff_to_tree(swap=True)
        else:
            diff = repo.diff(old_tree, new_tree)
    except (KeyError, pygit2.GitError) as exc:
        raise MissingObjectError(
            f"cannot compare the two commits ({exc}). {_PARTIAL_CLONE}"
        ) from exc

    # NEVER diff.find_similar(): the compiler must see renames as D+A.

    out: GitDelta = []
    for delta in diff.deltas:
        status = delta.status_char()
        if status == "A":
            out.append(("A", delta.new_file.path))
        elif status == "M":
            out.append(("M", delta.new_file.path))
        elif status == "D":
            out.append(("D", delta.old_file.path))
        else:
            raise ValueError(
                f"unexpected git delta status {status!r} for "
                f"{delta.old_file.path} -> {delta.new_file.path}; "
                "the compiler only speaks raw A/M/D"
            )
    return out
