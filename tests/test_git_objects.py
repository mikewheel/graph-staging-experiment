"""What a repository can hold beside plain files with plain names: objects that
are missing or damaged, symbolic links and submodules, names that are not
UTF-8, and refs that lead to no commit."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest

from graphstage.compiler import Compiler
from graphstage.errors import MissingObjectError, UnknownRefError
from graphstage.gitio import descends, resolve_commit
from graphstage.plan import Plan, read_plan, render_plan, write_plan
from tests.support.commits import Moment, commit_all, compiled, listed, with_imports
from tests.support.repos import GRAPH, LINK, SUBMODULE, graph_repo, mini_repo, raw_repo
from tests.support.sources import IMPORTS

pytestmark = pytest.mark.compiler

AGENCIES = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
"""
BY_CONTENT = AGENCIES.replace('ctx.path.startswith("agencies/")', '"budget" in ctx.data()')
NOTES = """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")
"""
MODULE = "manifests/agencies.py"
TAMBERLY = "agencies/tamberly.yaml"
A_COMMIT, B_COMMIT = b"\x11" * 20, b"\x22" * 20


def entries(
    manifests: str,
    folders: dict[bytes, object],
) -> dict[bytes, object]:
    """The root folder of a commit with these manifests."""
    modules = {b"graph.py": GRAPH.encode(), b"agencies.py": (IMPORTS + manifests.lstrip()).encode()}

    return {b"manifests": modules, **folders}


def raw_plan(
    folder: Path,
    before: dict[bytes, object] | None,
    after: dict[bytes, object],
) -> Plan:
    """The plan between two commits that are given as entries."""
    repo, old, new = raw_repo(folder / "data", after, parent_entries=before)

    return Compiler(repo).plan(old, new)


# --- objects that are missing or damaged --------------------------------------


@pytest.mark.parametrize(
    ("left", "said"),
    [
        (None, "is not in this repository. A partial clone (--filter) leaves objects out"),
        (b"", "cannot be read"),
        (b"no git object", "cannot be read"),
    ],
    ids=["missing", "empty", "overwritten"],
)
@pytest.mark.parametrize("side", ["from", "to", "to alone"])
@pytest.mark.parametrize("path", [TAMBERLY, MODULE, "agencies", "manifests", ""])
def test_an_object_that_cannot_be_read_is_named(
    tmp_path,
    path,
    side,
    left,
    said,
):
    """A plan without it would delete or miss nodes. A partial clone lacks
    objects, and a full disk can leave an object empty or half written."""
    before = with_imports({MODULE: AGENCIES, TAMBERLY: "id: agency-tamberly\n"})
    after = {MODULE: before[MODULE] + "\n# The agencies.\n", TAMBERLY: "id: agency-tamberly\nstaff: 3\n"}
    repo, old, new = graph_repo(tmp_path / "data", after, parent_files=before)
    commit = old if side == "from" else new
    tree = repo[commit].tree
    oid = str(tree[path].id if path else tree.id)
    stored = Path(repo.path, "objects", oid[:2], oid[2:])

    if left is None:
        stored.unlink()
    else:
        stored.chmod(0o644)
        stored.write_bytes(left)

    with pytest.raises(MissingObjectError) as raised:
        Compiler(repo.path).plan(None if side == "to alone" else old, new)

    place = path or f"commit {str(commit)[:7]}, its root folder"
    assert str(raised.value).startswith(f"{place}: git object {oid} {said}")
    assert ("use a full clone" if left is None else "git fsck") in str(raised.value)


def test_a_history_with_a_missing_commit_is_named(tmp_path):
    files = {TAMBERLY: "id: agency-tamberly\n"}
    repo, (first, second, third) = commit_all(
        tmp_path / "data",
        [
            Moment(files | {"README.md": str(number)}, (), frozenset())
            for number in range(3)
        ],
    )

    assert descends(repo, third, first)
    assert not descends(repo, first, third)

    Path(repo.path, "objects", second[:2], second[2:]).unlink()

    with pytest.raises(MissingObjectError, match=f"^the history between {first[:7]} and {third[:7]} cannot be read"):
        descends(pygit2.Repository(repo.path), third, first)


# --- links and submodules -----------------------------------------------------


@pytest.mark.parametrize(
    ("now", "kind"),
    [
        ((SUBMODULE, A_COMMIT), "a submodule"),
        ((LINK, b"fern.yaml"), "a symbolic link"),
    ],
)
def test_a_record_that_becomes_a_link_or_a_submodule_is_an_error(
    tmp_path,
    now,
    kind,
):
    """The commit still has something at the path, so the node is not deleted
    as that of a record that is gone."""
    fern = {b"fern.yaml": b"id: agency-fern\n"}
    plan = raw_plan(
        tmp_path,
        entries(AGENCIES, {b"agencies": fern | {b"tamberly.yaml": b"id: agency-tamberly\n"}}),
        entries(AGENCIES, {b"agencies": fern | {b"tamberly.yaml": now}}),
    )

    assert listed(plan.errors) == [
        f"PARSE_ERROR {TAMBERLY}: is {kind}, and a record is read from files of its own"
    ]


@pytest.mark.parametrize(
    "vendor",
    [
        {},
        {b"lib.yaml": (SUBMODULE, B_COMMIT)},
        {b"kit.yaml": (SUBMODULE, A_COMMIT)},
        {b"lib.yaml": b"id: lib\n"},
        {b"lib.yaml": (LINK, b"../agencies/tamberly.yaml")},
    ],
    ids=["removed", "at another commit", "with another name", "now a file", "now a link"],
)
def test_a_submodule_that_no_manifest_takes_changes_nothing(tmp_path, vendor):
    agencies = {b"tamberly.yaml": b"id: agency-tamberly\n"}
    plan = raw_plan(
        tmp_path,
        entries(AGENCIES, {b"agencies": agencies, b"vendor": {b"lib.yaml": (SUBMODULE, A_COMMIT)}}),
        entries(AGENCIES, {b"agencies": agencies | {b"fern.yaml": b"id: agency-fern\n"}, b"vendor": vendor}),
    )

    assert not plan.errors
    assert plan.created == ("agency-fern",)
    assert len(plan.ops) == 1


@pytest.mark.parametrize("ignored", [False, True])
def test_a_manifest_that_looks_into_every_file_needs_the_links_left_out(
    tmp_path,
    ignored,
):
    """`matches` cannot say whether a link is a record, so the commit has to:
    `ignore_paths` takes the link out."""
    graph = '\n\nclass Graph(GraphRules):\n    ignore_paths = ("drafts/**", "vendor/**")\n' if ignored else ""
    root = entries(
        BY_CONTENT + graph,
        {
            b"agencies": {b"tamberly.yaml": b"id: agency-tamberly\nbudget: 7\n"},
            b"drafts": {b"tamberly.yaml": (LINK, b"../agencies/tamberly.yaml")},
            b"vendor": {b"lib.json": (SUBMODULE, A_COMMIT)},
        },
    )

    if ignored:
        del root[b"manifests"][b"graph.py"]

    repo, _, head = raw_repo(tmp_path / "data", root)
    found = Compiler(repo).compile(head)

    assert [
        (error.code, error.file)
        for error in found.errors
    ] == ([] if ignored else [("PARSE_ERROR", "drafts/tamberly.yaml"), ("PARSE_ERROR", "vendor/lib.json")])
    assert list(found.graph.nodes) == ["agency-tamberly"]


# --- names --------------------------------------------------------------------


def test_a_record_with_a_file_name_that_is_not_utf8_is_a_node(tmp_path):
    """Git stores a name as bytes. The key comes from the file."""
    plan = raw_plan(
        tmp_path,
        None,
        entries(AGENCIES, {b"agencies": {b"Jos\xe9.yaml": b"id: agency-jose\n"}}),
    )

    assert not plan.errors
    assert plan.created == ("agency-jose",)


def test_a_path_that_moved_is_told_once_in_a_file_whose_name_is_not_utf8(
    tmp_path,
):
    """The misspelled path in the second commit has a warning of its own."""
    jose = {b"Jos\xe9.yaml": b"id: agency-jose\nmentor: agencies/tamberly.yaml\n"}
    moved = {
        b"tamberley.yaml": b"id: agency-other\n",
        b"lands.yaml": b"id: agency-tamberly\n",
    }
    plan = raw_plan(
        tmp_path,
        entries(AGENCIES, {b"agencies": jose | {b"tamberly.yaml": b"id: agency-tamberly\n"}}),
        entries(AGENCIES, {b"agencies": jose | moved}),
    )

    assert not plan.errors
    (warning,) = plan.warnings
    assert warning.detail.endswith("the record that had it is at agencies/lands.yaml")


@pytest.mark.parametrize(
    ("manifests", "code"),
    [(NOTES, "BAD_VALUE"), (AGENCIES, "UNCLAIMED_FILE")],
    ids=["as a key", "in a warning"],
)
def test_a_name_that_is_not_utf8_is_spelled_with_an_escape(
    tmp_path,
    manifests,
    code,
):
    """It cannot be a key, because the database holds text alone. The plan
    file and the printed plan take it."""
    plan = raw_plan(tmp_path, None, entries(manifests, {b"notes": {b"Jos\xe9.yaml": b"text: Reeds\n"}}))
    [entry] = (*plan.errors, *plan.warnings)

    assert entry.code == code
    assert "notes/Jos\\udce9.yaml" in (entry.file, *dict(entry.places))
    assert read_plan(write_plan(plan).encode().decode()) == plan
    assert "Jos\\udce9.yaml" in render_plan(plan).encode().decode()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({}, {b"caf\xe9.png": b"1"}),
        ({b"caf\xe9.png": b"1"}, {b"caf\xe9.png": b"2"}),
        ({b"caf\xe9.png": b"1"}, {}),
    ],
    ids=["added", "changed", "deleted"],
)
def test_a_picture_with_a_name_that_is_not_utf8_changes_nothing(
    tmp_path,
    before,
    after,
):
    agencies = {b"tamberly.yaml": b"id: agency-tamberly\n"}
    plan = raw_plan(
        tmp_path,
        entries(AGENCIES, {b"agencies": agencies | before}),
        entries(AGENCIES, {b"agencies": agencies | after}),
    )

    assert plan.is_empty and not plan.warnings


@pytest.mark.parametrize(
    "path",
    [
        "notes/zoë.yaml",
        "notes/日本.yml",
        "notes/.archive/old.yaml",
        "notes/Mary Ann.json",
        "notes/v1.2/part-7.yaml",
        "notes/.yaml",
        "notes/a.YAML",
        "notes/-a: #b.yaml",
    ],
)
def test_a_reference_by_path_finds_the_file_whatever_its_name_is(
    tmp_path,
    path,
):
    files = {MODULE: AGENCIES + NOTES, TAMBERLY: f'id: agency-tamberly\nreport: "{path}"\n', path: "{}\n"}
    found = compiled(tmp_path, files)

    assert not found.errors
    assert list(found.graph.edges) == [("agency-tamberly", "REPORT", path)]


# --- refs ---------------------------------------------------------------------


@pytest.fixture
def tagged(tmp_path):
    """A repository of two commits with a tag on the head commit, on one of
    its files and on its tree."""
    repo, _, head = mini_repo(tmp_path / "data", {"readme.md": "Reserves\n"}, parent_files={})
    tree = repo[head].tree
    kinds = pygit2.enums.ObjectType
    tagger = pygit2.Signature("mini", "mini@graph-staging.local", 0, 0)

    for name, oid, kind in (
        ("autumn", head, kinds.COMMIT),
        ("on-a-file", tree["readme.md"].id, kinds.BLOB),
        ("on-a-tree", tree.id, kinds.TREE),
    ):
        repo.create_tag(name, oid, kind, tagger, name)

    return repo


def test_a_commit_can_be_named_in_every_way_that_git_knows(tagged):
    head = tagged.head.target

    for ref in ("HEAD", "main", "refs/heads/main", "autumn", str(head), str(head)[:10], head, tagged[head]):
        assert resolve_commit(tagged, ref).id == head

    assert resolve_commit(tagged, "main~1").id == tagged[head].parent_ids[0]


@pytest.mark.parametrize(
    "ref",
    ["", "autum", "main~2", "main..autumn", "HEAD:readme.md", "on-a-file", "0" * 40, pygit2.Oid(hex="0" * 40)],
    ids=str,
)
def test_a_ref_that_leads_to_no_commit_is_unknown(tagged, ref):
    with pytest.raises(UnknownRefError, match="does not name a commit in this repository"):
        resolve_commit(tagged, ref)

    with pytest.raises(UnknownRefError):
        Compiler(tagged).compile(ref)


@pytest.mark.parametrize("ref", ["HEAD^{tree}", "on-a-tree"])
def test_a_tree_is_no_commit(tagged, ref):
    with pytest.raises(UnknownRefError):
        resolve_commit(tagged, ref)
