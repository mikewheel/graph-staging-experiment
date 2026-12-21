"""Trees the compiler cannot read as plain files: symbolic links, submodules,
and objects a partial clone left out.

The compiler reads the regular files of one commit from the object store on
disk. It does not follow a link, enter a submodule or fetch, and it says so
wherever going on would change the graph.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pygit2
import pytest

from graphstage import (
    CompileFailed,
    FileContext,
    GraphStageError,
    MissingObjectError,
    TreeView,
    UnknownRefError,
    apply_changeset,
    build_init_plan,
    build_plan,
    compile_delta,
    compile_errors,
    git_delta,
    gitio,
    materialize,
    resolve_commit,
    state_ops,
)
from tests.support.compiler_harness import LINK, SUBMODULE, mini_repo, raw_repo

pytestmark = pytest.mark.compiler

THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

PARENT = {
    "manifests/things.py": THINGS,
    "things/a.yaml": "id: a\n",
    "things/b.yaml": "id: b\nbuddy: things/a.yaml\n",
}
DATA = {b"a.yaml": b"id: a\n", b"b.yaml": b"id: b\nbuddy: things/a.yaml\n"}
A_COMMIT = b"\x11" * 20


def errors_of_both(tmp_path, entries: dict[bytes, object]) -> list:
    """The errors of compiling PARENT -> a head commit with `entries`, after
    checking that the rebuild of the head reports the same ones and that the
    plan changes nothing."""
    repo, old, new = raw_repo(tmp_path, entries, parent_files=PARENT)

    with pytest.raises(CompileFailed) as rebuild:
        materialize(repo, new)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert compile_errors(cs) == list(rebuild.value.errors)
    assert state_ops(cs) == []

    return compile_errors(cs)


@pytest.mark.parametrize(
    "manifests, what",
    [
        ((LINK, b"rules"), "a symbolic link"),
        ((SUBMODULE, A_COMMIT), "a submodule"),
        (b"not a folder\n", "a file"),
    ],
)
def test_rules_that_are_not_a_folder_of_the_commit_are_refused(
    tmp_path,
    manifests,
    what,
):
    """Read as a commit with no rules, this would be a plan that deletes
    every node."""
    entries = {
        b"manifests": manifests,
        b"rules": {b"things.py": THINGS.encode()},
        b"things": DATA,
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests")
    assert f"is {what} in this commit" in error.detail


@pytest.mark.parametrize(
    "module, what",
    [
        ((LINK, b"../rules/things.py"), "a symbolic link"),
        ((SUBMODULE, A_COMMIT), "a submodule"),
    ],
)
def test_a_manifest_module_that_is_not_a_file_is_refused(
    tmp_path,
    module,
    what,
):
    entries = {
        b"manifests": {b"things.py": module},
        b"rules": {b"things.py": THINGS.encode()},
        b"things": DATA,
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/things.py")
    assert f"is {what}" in error.detail


def test_a_claimed_data_file_that_is_a_link_is_refused(tmp_path):
    entries = {
        b"manifests": {b"things.py": THINGS.encode()},
        b"things": DATA | {b"c.yaml": (LINK, b"a.yaml")},
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/c.yaml")
    assert "is a symbolic link" in error.detail


def test_links_and_submodules_no_manifest_claims_are_ignored(tmp_path):
    entries = {
        b"manifests": {b"things.py": THINGS.encode()},
        b"things": DATA,
        b"notes": {b"alias.yaml": (LINK, b"../things/a.yaml")},
        b"vendor": {b"lib.json": (SUBMODULE, A_COMMIT)},
        b"shared.yaml": (SUBMODULE, A_COMMIT),
    }
    repo, old, new = raw_repo(tmp_path, entries, parent_files=PARENT)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert cs == []
    assert set(materialize(repo, new).nodes) == {"a", "b"}


B_COMMIT = b"\x22" * 20
WITH_A_SUBMODULE = {
    b"manifests": {b"things.py": THINGS.encode()},
    b"things": DATA,
    b"vendor": {b"lib.yaml": (SUBMODULE, A_COMMIT)},
}


@pytest.mark.parametrize(
    "vendor",
    [
        {},
        {b"lib.yaml": (SUBMODULE, B_COMMIT)},
        {b"kit.yaml": (SUBMODULE, A_COMMIT)},
        {b"lib.yaml": b"id: lib\n"},
        {b"lib.yaml": (LINK, b"../things/a.yaml")},
    ],
    ids=["removed", "moved to another commit", "renamed", "now a file", "now a link"],
)
def test_a_plan_passes_over_a_submodule_that_leaves_a_data_path(
    tmp_path,
    vendor,
):
    """The old commit holds a submodule where a data file could be. It was no
    node, so whatever the range does to it changes nothing in the graph."""
    child = WITH_A_SUBMODULE | {b"vendor": vendor, b"things": DATA | {b"c.yaml": b"id: c\n"}}
    repo, old, new = raw_repo(tmp_path, child, parent_entries=WITH_A_SUBMODULE)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert compile_errors(cs) == []
    assert [op.key for op in state_ops(cs)] == ["c"]


@pytest.mark.parametrize(
    "now, kind",
    [
        ((SUBMODULE, A_COMMIT), "a submodule"),
        ((LINK, b"b.yaml"), "a link"),
    ],
)
def test_a_node_file_replaced_by_a_submodule_or_a_link(tmp_path, now, kind):
    """A submodule where a node's file was deletes the node, as the rebuild
    has it. A link there is refused, as any claimed link is."""
    parent = {b"manifests": {b"things.py": THINGS.encode()}, b"things": DATA}
    child = parent | {b"things": {b"a.yaml": now, b"b.yaml": b"id: b\n"}}
    repo, old, new = raw_repo(tmp_path, child, parent_entries=parent)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    if kind == "a link":
        assert [
            (e.code, e.subject)
            for e in compile_errors(cs)
        ] == [("PARSE_ERROR", "things/a.yaml")]
    else:
        assert compile_errors(cs) == []
        assert apply_changeset(materialize(repo, old), cs) == materialize(repo, new)
        assert set(materialize(repo, new).nodes) == {"b"}


def without(repo, *objects: pygit2.Oid) -> pygit2.Repository:
    """The repository reopened after removing loose objects from its store,
    which is how a partial clone looks to a reader that does not fetch."""
    for oid in objects:
        (Path(repo.path) / "objects" / str(oid)[:2] / str(oid)[2:]).unlink()

    return pygit2.Repository(repo.path)


@pytest.mark.parametrize(
    "path, named",
    [
        ("things/a.yaml", "things/a.yaml: git object"),
        ("manifests/things.py", "manifests/things.py: git object"),
        ("things", "things/: git object"),
        ("", "its tree is not in this repository"),
    ],
)
def test_an_object_missing_from_the_repository_is_named(tmp_path, path, named):
    """A blobless clone has the old commit's trees and none of its files."""
    child = PARENT | {"things/a.yaml": "id: a\nsize: 3\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=PARENT)
    old_tree = repo[old].tree
    repo = without(repo, old_tree[path].id if path else old_tree.id)

    with pytest.raises(MissingObjectError) as failure:
        build_plan(repo, str(old), str(new))

    assert named in str(failure.value)
    assert "partial clone" in str(failure.value)


@pytest.mark.parametrize("left", [b"", b"not a git object"], ids=["empty", "overwritten"])
@pytest.mark.parametrize("path", ["things/a.yaml", "manifests/things.py", "things"])
def test_a_damaged_object_is_named(tmp_path, path, left):
    """A crash or a full disk can leave an object file empty or half written.
    Reading it ended in a traceback from the git library."""
    child = PARENT | {"things/a.yaml": "id: a\nsize: 3\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=PARENT)
    oid = str(repo[old].tree[path].id)
    stored = Path(repo.path) / "objects" / oid[:2] / oid[2:]
    stored.chmod(0o644)
    stored.write_bytes(left)
    repo = pygit2.Repository(repo.path)

    with pytest.raises(MissingObjectError) as failure:
        build_plan(repo, str(old), str(new))

    assert f"{path}{'/' if path == 'things' else ''}: git object {oid} cannot be read" in str(failure.value)
    assert "git fsck" in str(failure.value)


def test_a_tree_view_lists_its_tree_once(tmp_path, monkeypatch):
    """Every read is answered from one listing of the tree. Asking git for a
    path at a time costs a parse of the folder per file in it."""
    repo, _, head = mini_repo(tmp_path, PARENT)
    listings = []
    list_tree = gitio._list_tree
    monkeypatch.setattr(gitio, "_list_tree", lambda *args: listings.append(args) or list_tree(*args))
    tree = TreeView(repo, head)

    assert tree.data_paths() == ["things/a.yaml", "things/b.yaml"]
    assert [
        path
        for path, _ in tree.manifest_sources()
    ] == ["manifests/things.py"]
    assert tree.read("things/a.yaml") == "id: a\n"
    assert tree.read("things/missing.yaml") is None and tree.read("things") is None
    assert [
        tree.kind(path)
        for path in ("things", "things/a.yaml", "missing")
    ] == ["folder", "file", None]
    assert tree.has_data_file("things/b.yaml") and not tree.has_data_file("manifests/things.py")
    assert len(listings) == 1


# --- objects missing from the target commit, links, children() and raw() ------

# --- objects missing from the target commit ---------------------------------------


@pytest.mark.parametrize(
    "path, named",
    [
        ("things/a.yaml", "things/a.yaml: git object"),
        ("things", "cannot compare the two commits"),
        ("", "its tree is not in this repository"),
    ],
)
def test_an_object_missing_from_the_target_commit_is_named(
    tmp_path,
    path,
    named,
):
    """The commit planned from is whole, so its rebuild succeeds. The first
    read that fails is of the commit planned to: its diff or one of its
    files."""
    child = PARENT | {"things/a.yaml": "id: a\nsize: 3\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=PARENT)
    new_tree = repo[new].tree
    repo = without(repo, new_tree[path].id if path else new_tree.id)

    with pytest.raises(MissingObjectError) as failure:
        build_plan(repo, str(old), str(new))

    assert named in str(failure.value)
    assert "partial clone" in str(failure.value)


def test_a_cold_start_names_a_commit_whose_tree_is_missing(tmp_path):
    repo, _, head = mini_repo(tmp_path, PARENT)
    repo = without(repo, repo[head].tree.id)

    with pytest.raises(MissingObjectError, match="its tree is not in this repository"):
        build_init_plan(repo, str(head))


# --- refs -------------------------------------------------------------------------


@pytest.mark.parametrize("ref", ["main..topic", "HEAD^{tree}", "HEAD:things/a.yaml", "", "no-such-ref"])
def test_a_ref_that_names_no_commit_is_an_unknown_ref(tmp_path, ref):
    repo, _, _ = mini_repo(tmp_path, PARENT)

    with pytest.raises(UnknownRefError, match="does not name a commit"):
        resolve_commit(repo, ref)


def test_an_object_id_that_names_no_commit_is_an_unknown_ref(tmp_path):
    repo, _, head = mini_repo(tmp_path, PARENT)

    for oid in (pygit2.Oid(hex="0" * 40), repo[head].tree.id):
        with pytest.raises(UnknownRefError):
            resolve_commit(repo, oid)


def test_a_tag_on_a_file_is_an_unknown_ref(tmp_path):
    repo, _, head = mini_repo(tmp_path, PARENT)
    tagger = pygit2.Signature("mini", "mini@graph-staging.local", 0, 0)
    repo.create_tag(
        "on-a-file", repo[head].tree["things/a.yaml"].id, pygit2.enums.ObjectType.BLOB, tagger, "a file"
    )

    with pytest.raises(UnknownRefError):
        resolve_commit(repo, "on-a-file")


# --- a link under a predicate that reads content ---------------------------------

BY_CONTENT = THINGS.replace(
    'return ctx.path.startswith("things/")',
    'return ctx.path.startswith("things/") or "serial" in ctx.data()',
)


def test_a_content_predicate_reads_an_unclaimed_link_as_no_mapping(tmp_path):
    """The predicate calls data() on every data file, the link included. A
    link's content is its target path, which is no mapping, so it reads as
    empty and the link stays out of the graph."""
    rules = {"manifests/things.py": BY_CONTENT}
    entries = {
        b"manifests": {b"things.py": BY_CONTENT.encode()},
        b"things": {b"a.yaml": b"id: a\n"},
        b"notes": {b"alias.yaml": (LINK, b"../things/a.yaml")},
    }
    repo, old, new = raw_repo(tmp_path, entries, parent_files=rules | {"things/a.yaml": "id: a\n"})

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert cs == []
    assert set(materialize(repo, new).nodes) == {"a"}
    assert TreeView(repo, new).read("notes/alias.yaml") == "../things/a.yaml"


# --- ctx.children() and ctx.raw() --------------------------------------------------


def context(tmp_path, files: dict, path: str) -> FileContext:
    repo, _, head = mini_repo(tmp_path, files)
    tree = TreeView(repo, head)

    return FileContext(path, tree.read(path), tree=tree)


def test_children_lists_a_folder_by_repo_relative_paths(tmp_path):
    files = {
        "top.yaml": "id: top\n",
        "things/b.yaml": "id: b\n",
        "things/a.yaml": "id: a\n",
        "things/sub/c.yaml": "id: c\n",
    }
    ctx = context(tmp_path, files, "things/a.yaml")

    in_things = ["things/a.yaml", "things/b.yaml", "things/sub"]

    assert ctx.children("things") == in_things
    assert ctx.children("things/") == in_things
    assert ctx.children("/things/") == in_things
    assert ctx.children("things/sub") == ["things/sub/c.yaml"]
    assert ctx.children("") == ["things", "top.yaml"]
    assert ctx.children(".") == ["things", "top.yaml"]
    assert ctx.children("/") == ["things", "top.yaml"]


def test_children_of_a_file_or_of_nothing_is_empty(tmp_path):
    ctx = context(tmp_path, {"things/a.yaml": "id: a\n"}, "things/a.yaml")

    assert ctx.children("things/a.yaml") == []
    assert ctx.children("no-such-folder") == []
    assert ctx.children("things/no-such-folder") == []
    assert FileContext("a.yaml", "id: a\n").children("things") == []


COUNTING = '''\
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/") and not ctx.children("archive")
'''


def test_a_predicate_may_ask_for_the_children_of_a_folder_that_is_not_there(
    tmp_path,
):
    """No archive/ folder at either commit: the answer is an empty list, in
    the rebuild and when the plan compares the two trees."""
    parent = {"manifests/things.py": COUNTING, "things/a.yaml": "id: a\n"}
    child = parent | {"things/b.yaml": "id: b\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert [op.key for op in cs] == ["things/b.yaml"]


def test_raw_gives_back_the_bytes_of_a_file_that_is_not_utf8(tmp_path):
    """A predicate may sniff a file's bytes before it claims it."""
    latin_1 = b"id: a\nname: caf\xe9\n"
    ctx = context(tmp_path, {"things/a.yaml": latin_1, "things/b.yaml": "id: b\n"}, "things/a.yaml")

    assert ctx.raw() == latin_1
    assert context(tmp_path / "utf8", {"things/b.yaml": "name: café\n"}, "things/b.yaml").raw() == "name: café\n".encode()


def test_git_delta_names_a_starting_commit_whose_tree_is_missing(tmp_path):
    """`git_delta` is public, and a caller may ask for a diff without having
    rebuilt the starting commit first, as `build_plan` does."""
    child = PARENT | {"things/a.yaml": "id: a\nsize: 3\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=PARENT)
    repo = without(repo, repo[old].tree.id)

    with pytest.raises(MissingObjectError, match="its tree is not in this repository"):
        git_delta(repo, old, new)


# --- folders named like data files or rule modules ----------------------------

EVERYTHING = '''\
from graphstage import NodeManifest


class Everything(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return True
'''


def test_a_status_the_compiler_does_not_read_is_a_package_error(tmp_path):
    """Git reports a changed file type as a delete and an add, unless the diff
    asks for the status T."""
    _, old, new = mini_repo(tmp_path, PARENT | {"things/a.yaml": "id: a\nn: 1\n"}, parent_files=PARENT)

    class TypeChanges(pygit2.Repository):
        def diff(self, *trees):
            side = SimpleNamespace(path="things/a.yaml")

            return SimpleNamespace(
                deltas=[SimpleNamespace(status_char=lambda: "T", old_file=side, new_file=side)]
            )

    with pytest.raises(GraphStageError, match="unexpected git delta status 'T' for things/a.yaml"):
        git_delta(TypeChanges(str(tmp_path)), old, new)


def test_a_folder_named_like_a_data_file_is_no_data_file(tmp_path):
    """`things/archive.yaml/` is a folder. The files in it are data files and
    the folder is not one: it is no node, and no parse error."""
    rules = {"manifests/things.py": EVERYTHING}
    files = rules | {
        "things/archive.yaml/a.yaml": "id: a\n",
        "things/group.json/b.json": '{"id": "b"}\n',
        "things/c.yml": "id: c\n",
    }
    repo, old, new = mini_repo(tmp_path, files, parent_files=rules)

    assert TreeView(repo, new).data_paths() == [
        "things/archive.yaml/a.yaml",
        "things/c.yml",
        "things/group.json/b.json",
    ]
    assert set(materialize(repo, new).nodes) == {
        "things/archive.yaml/a.yaml",
        "things/c.yml",
        "things/group.json/b.json",
    }
    assert [
        op.key
        for op in build_plan(repo, str(old), str(new)).changeset
    ] == [
        "things/archive.yaml/a.yaml",
        "things/c.yml",
        "things/group.json/b.json",
    ]


def test_a_folder_named_like_a_rule_module_is_no_rule_module(tmp_path):
    """`manifests/shared.py/` is a folder of the rules folder, and the
    loader reads modules, not folders."""
    files = {
        "manifests/things.py": EVERYTHING,
        "manifests/shared.py/notes.txt": "not a module\n",
        "things/a.yaml": "id: a\n",
    }
    repo, _, head = mini_repo(tmp_path, files)

    assert [
        path
        for path, _ in TreeView(repo, head).manifest_sources()
    ] == ["manifests/things.py"]
    assert set(materialize(repo, head).nodes) == {"things/a.yaml"}
