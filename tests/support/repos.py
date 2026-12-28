"""Small repositories, made for one test each.

`mini_repo` commits files given as text and `raw_repo` a tree given byte by
byte, for what git can hold and a dict of texts cannot say. `graph_repo` is
`mini_repo` for the tests that are about manifests or data and leave the rules
of the graph as a whole at their defaults: it adds the module that declares
them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pygit2

from tests.support.fixture_repo import _tree_from_snapshot

GRAPH = '''\
from graphstage import GraphRules


class Graph(GraphRules):
    """The rules of the whole graph."""
'''

LINK, SUBMODULE = b"120000", b"160000"
_SIG_TIME = 1_767_225_600  # 2026-01-01, so that a repository has the same ids on every run


def mini_repo(
    dest,
    files: dict[str, str | bytes],
    *,
    parent_files: dict[str, str | bytes] | None = None,
):
    """A repository of one commit that holds `files`, or of two when
    `parent_files` is given. Returns the repository, the id of the parent
    commit or None, and the id of the head commit."""
    repo = pygit2.init_repository(str(dest), initial_head="main")
    parent = None

    if parent_files is not None:
        parent = _commit(repo, _tree_from_snapshot(repo, parent_files))

    return repo, parent, _commit(repo, _tree_from_snapshot(repo, files), parent, "refs/heads/main")


def files_in(folder: Path) -> dict[str, str]:
    """The text files below a folder, by their paths from there."""
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def graph_repo(
    dest,
    files: dict[str, str | bytes],
    *,
    parent_files: dict[str, str | bytes] | None = None,
):
    """`mini_repo` with `manifests/graph.py` in each commit whose manifests hold
    no class that extends GraphRules."""
    return mini_repo(
        dest,
        with_graph_rules(files),
        parent_files=None if parent_files is None else with_graph_rules(parent_files),
    )


def with_graph_rules(
    files: dict[str, str | bytes],
) -> dict[str, str | bytes]:
    declared = any(
        re.search(r"class \w+\([^)]*GraphRules", str(text))
        for path, text in files.items()
        if path.startswith("manifests/")
    )

    return files if declared else {"manifests/graph.py": GRAPH, **files}


def raw_tree(repo, entries: dict[bytes, object]) -> pygit2.Oid:
    """A tree holding what TreeBuilder will not write: names that are not
    UTF-8, symbolic links and submodules.

    A value is a dict (a folder), bytes (a file's content), `(LINK, target)`
    or `(SUBMODULE, twenty_byte_commit_id)`."""
    records = []

    for name, value in entries.items():
        if isinstance(value, dict):
            records.append((name + b"/", b"40000", name, raw_tree(repo, value).raw))
        elif isinstance(value, tuple) and value[0] == SUBMODULE:
            records.append((name, SUBMODULE, name, value[1]))
        elif isinstance(value, tuple):
            records.append((name, value[0], name, repo.create_blob(value[1]).raw))
        else:
            records.append((name, b"100644", name, repo.create_blob(value).raw))

    # Git sorts a folder as if its name ended in a slash.
    body = b"".join(
        mode + b" " + name + b"\0" + raw
        for _, mode, name, raw in sorted(records)
    )

    return repo.write(pygit2.enums.ObjectType.TREE, body)


def raw_repo(
    dest,
    entries: dict[bytes, object],
    *,
    parent_files: dict[str, str | bytes] | None = None,
    parent_entries: dict[bytes, object] | None = None,
):
    """`mini_repo` for a head commit whose tree is given as `raw_tree`
    entries. The parent commit is given as files or as entries too."""
    repo = pygit2.init_repository(str(dest), initial_head="main")
    parent = None

    if parent_files is not None:
        parent = _commit(repo, _tree_from_snapshot(repo, parent_files))
    elif parent_entries is not None:
        parent = _commit(repo, raw_tree(repo, parent_entries))

    return repo, parent, _commit(repo, raw_tree(repo, entries), parent, "refs/heads/main")


def _commit(
    repo: pygit2.Repository,
    tree: pygit2.Oid,
    parent: pygit2.Oid | None = None,
    ref: str | None = None,
) -> pygit2.Oid:
    """A commit of a tree. The head commit, which goes on a branch, is a
    minute younger than its parent."""
    when = _SIG_TIME if ref is None else _SIG_TIME + 60
    signature = pygit2.Signature("mini", "mini@graph-staging.local", when, 0)
    message = "parent" if ref is None else "head"

    return repo.create_commit(
        ref,
        signature,
        signature,
        message,
        tree,
        [parent] if parent else [],
    )
