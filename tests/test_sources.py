"""The walk of a commit: which files and folders are records, what lies around
each, and what is said about a data file that no manifest takes."""

from __future__ import annotations

import pytest

from graphstage.compiler import Compiler
from tests.support.commits import compiled, listed
from tests.support.repos import GRAPH, LINK, SUBMODULE, raw_repo
from tests.support.sources import IMPORTS

pytestmark = pytest.mark.compiler

RULES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    layout = any_of(File(), Folder("track.yaml"))

    def matches(self, ctx):
        return "surface" in ctx.data()


class Graph(GraphRules):
    nesting = "ignore"
    ignore_paths = ("lookups/**",)
"""
REFUGE = "id: refuge-quillbrook\n"
TRACK = "id: track-otter-loop\nsurface: gravel\n"


TRACKS_BY_PATH = """
class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("tracks/")
"""


def commit(tmp_path, files: dict[str, str], rules: str = RULES):
    return compiled(tmp_path, {"manifests/reserves.py": rules, **files})


# --- records ------------------------------------------------------------------


def test_a_folder_with_a_marker_is_one_record_with_the_files_of_its_layout(
    tmp_path,
):
    found = commit(
        tmp_path,
        {
            "refuges/quillbrook/refuge.yaml": REFUGE,
            "refuges/quillbrook/contact.yaml": "phone: '555'\n",
            "refuges/quillbrook/history.yaml": "founded: 1911\n",
            "refuges/quillbrook/map.png": "",
        },
    )

    assert list(found.sources) == ["refuges/quillbrook"]
    source = found.sources["refuges/quillbrook"]
    assert (source.kind, source.marker, source.parent) == ("folder", "refuge.yaml", None)
    assert [name for name, _ in source.files] == ["contact.yaml", "refuge.yaml"]
    assert source.path_of("contact.yaml") == "refuges/quillbrook/contact.yaml"
    assert not found.warnings


def test_the_parent_is_the_nearest_record_around_a_source(tmp_path):
    quillbrook = "wildlife/quillbrook"
    found = commit(
        tmp_path,
        {
            f"{quillbrook}/refuge.yaml": REFUGE,
            f"{quillbrook}/walks/north/track.yaml": TRACK,
            f"{quillbrook}/walks/north/spurs/heron.yaml": "id: track-heron-spur\nsurface: gravel\n",
            f"{quillbrook}/walks/south.yaml": "id: track-south\nsurface: gravel\n",
            "wildlife/coast.yaml": "id: track-coast\nsurface: sand\n",
        },
    )

    parents = {
        path: source.parent
        for path, source in found.sources.items()
    }
    assert parents == {
        quillbrook: None,
        f"{quillbrook}/walks/north": quillbrook,
        f"{quillbrook}/walks/north/spurs/heron.yaml": f"{quillbrook}/walks/north",
        f"{quillbrook}/walks/south.yaml": quillbrook,
        "wildlife/coast.yaml": None,
    }
    assert list(found.sources) == sorted(found.sources)


def test_a_folder_whose_marker_is_turned_down_is_a_plain_folder(tmp_path):
    """The data files in it are asked about, and what lies below belongs to
    the record around it."""
    found = commit(
        tmp_path,
        {
            "quillbrook/refuge.yaml": REFUGE,
            "quillbrook/walks/track.yaml": "id: track-otter-loop\n",
            "quillbrook/walks/heron.yaml": "id: track-heron-spur\nsurface: gravel\n",
        },
    )

    assert list(found.sources) == ["quillbrook", "quillbrook/walks/heron.yaml"]
    assert found.sources["quillbrook/walks/heron.yaml"].parent == "quillbrook"
    assert listed(found.warnings) == [
        "UNCLAIMED_FILE quillbrook/walks: track.yaml is not loaded, because no manifest takes it "
        "(the marker of Tracks, whose `matches` turned the folder down after it read surface, "
        "which is missing)"
    ]


def test_the_warning_about_a_marker_is_short_when_no_rule_read_a_field(
    tmp_path,
):
    rules = RULES.replace('"surface" in ctx.data()', "False")
    [warning] = commit(tmp_path, {"walks/track.yaml": TRACK}, rules).warnings

    assert warning.detail.endswith("(the marker of Tracks, whose `matches` turned the folder down)")


def test_a_record_reads_no_part_of_a_manifest_that_turned_it_down(tmp_path):
    """Its files decide what a path refers to and whether a record moved."""
    rules = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))


class Closed(NodeManifest):
    label = "Closed"
    layout = Folder("refuge.yaml", Part("closed.yaml", optional=True))

    def matches(self, ctx):
        return False
"""
    files = {
        "quillbrook/refuge.yaml": REFUGE,
        "quillbrook/contact.yaml": "phone: x\n",
        "quillbrook/closed.yaml": "since: x\n",
        "fernhollow/refuge.yaml": "id: refuge-fernhollow\nnote: quillbrook/closed.yaml\n",
    }
    found = commit(tmp_path, files, rules)

    assert dict(found.sources["quillbrook"].files).keys() == {"contact.yaml", "refuge.yaml"}
    assert not found.graph.edges
    [warning] = found.warnings
    assert warning.places == (("quillbrook/closed.yaml", ""),)


def test_a_folder_that_two_markers_claim_is_one_error(tmp_path):
    """What lies below it is not reported as well."""
    found = commit(
        tmp_path,
        {
            "quillbrook/refuge.yaml": REFUGE,
            "quillbrook/track.yaml": TRACK,
            "quillbrook/walks/heron.yaml": "surface: gravel\n",
        },
    )

    assert listed(found.errors) == [
        "MARKER_CONFLICT quillbrook: holds the markers refuge.yaml (Refuges) and track.yaml (Tracks), and a "
        "folder is one record; move one of the files to a folder of its own. "
        "1 data file below it is not compiled until this is corrected"
    ]
    assert not found.graph.nodes
    assert [
        name
        for name, _ in found.sources["quillbrook"].files
    ] == ["refuge.yaml", "track.yaml"]


def test_a_record_without_a_key_speaks_for_the_records_below_it(tmp_path):
    """They have no parent to name, so they wait and give no errors."""
    found = commit(
        tmp_path,
        {
            "quillbrook/refuge.yaml": "name: Quillbrook\n",
            "quillbrook/walks/otter/track.yaml": TRACK,
            "quillbrook/walks/otter/history.yaml": "opened: 1987\n",
            "quillbrook/walks/heron.yaml": "surface: gravel\n",
            "quillbrook/walks/marsh.yaml": "surface: gravel\n",
            "coast.yaml": "id: track-coast\nsurface: sand\n",
        },
    )

    [error] = found.errors
    assert (error.code, error.subject) == ("MISSING_IDENTITY_FIELD", "quillbrook/refuge.yaml")
    assert error.detail.endswith(". 4 data files below it are not compiled until this is corrected")
    assert list(found.sources) == ["coast.yaml", "quillbrook"]
    assert list(found.graph.nodes) == ["track-coast"]


def test_the_records_that_wait_are_counted_once(tmp_path):
    """Two rules of the folder raised, and one of the errors counts them."""
    rules = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")

    def matches(self, ctx):
        return ctx.data()["season"] == "spring"


class Closed(Refuges):
    label = "Closed"

    def matches(self, ctx):
        return ctx.data()["closed"] is True
"""
    files = {"quillbrook/refuge.yaml": REFUGE, "quillbrook/marsh/refuge.yaml": REFUGE}
    found = commit(tmp_path, files, rules)

    counting = [
        error
        for error in found.errors
        if "1 data file below it is not compiled" in error.detail
    ]
    assert len(found.errors) == 2
    assert len(counting) == 1


# --- what is no part of the walk ----------------------------------------------


def test_only_the_manifests_folder_of_the_root_is_left_out(tmp_path):
    found = commit(
        tmp_path,
        {
            "manifests/otter.yaml": TRACK,
            "manifests/notes/otter.yaml": TRACK,
            "tracks/manifests/otter.yaml": TRACK,
        },
    )

    assert list(found.sources) == ["tracks/manifests/otter.yaml"]
    assert not found.warnings


def test_a_data_file_is_known_by_its_ending_in_any_case(tmp_path):
    found = commit(
        tmp_path,
        {
            "tracks/a.YAML": "id: a\nsurface: gravel\n",
            "tracks/b.Yml": "id: b\nsurface: gravel\n",
            "tracks/c.json": '{"id": "c", "surface": "gravel"}',
            "tracks/d.yaml.txt": "id: d\nsurface: gravel\n",
            "tracks/e.yaml/otter.yaml": "id: e\nsurface: gravel\n",
        },
    )

    assert set(found.graph.nodes) == {"a", "b", "c", "e"}
    assert not found.errors and not found.warnings


@pytest.mark.parametrize(
    ("pattern", "covered"),
    [
        ("tracks/otter.yaml", {"tracks/otter.yaml"}),
        ("tracks/*", {"tracks/otter.yaml", "tracks/ot[1].yaml", "tracks/sea-otter.yaml"}),
        ("tracks/*/*.yaml", {"tracks/north/otter.yaml"}),
        (
            "tracks/**",
            {"tracks/otter.yaml", "tracks/ot[1].yaml", "tracks/sea-otter.yaml", "tracks/north/otter.yaml"},
        ),
        ("**/otter.yaml", {"otter.yaml", "tracks/otter.yaml", "tracks/north/otter.yaml"}),
        ("tracks/**/otter.yaml", {"tracks/north/otter.yaml"}),
        ("tracks/ot[1].yaml", {"tracks/ot[1].yaml"}),
        ("tracks/otte?.yaml", set()),
    ],
)
def test_ignore_paths_leaves_data_files_out(tmp_path, pattern, covered):
    """`*` stays inside a folder, `**` crosses folders, and all other
    characters stand for themselves."""
    paths = [
        "otter.yaml",
        "tracks/otter.yaml",
        "tracks/ot[1].yaml",
        "tracks/sea-otter.yaml",
        "tracks/north/otter.yaml",
    ]
    files = {
        path: f"id: track-{number}\nsurface: gravel\n"
        for number, path in enumerate(paths)
    }
    found = commit(tmp_path, files, RULES.replace("lookups/**", pattern))

    assert set(paths) - set(found.sources) == covered
    assert not found.warnings


def test_a_marker_that_ignore_paths_covers_makes_no_record(tmp_path):
    files = {
        "quillbrook/refuge.yaml": REFUGE,
        "quillbrook/walks/otter.yaml": TRACK,
        "quillbrook/contact.yaml": "phone: '555'\n",
    }
    found = commit(tmp_path, files, RULES.replace("lookups/**", "quillbrook/*"))

    assert list(found.sources) == ["quillbrook/walks/otter.yaml"]
    assert found.sources["quillbrook/walks/otter.yaml"].parent is None


# --- data files that no manifest takes ----------------------------------------


@pytest.mark.parametrize(
    ("path", "text", "folder", "hint"),
    [
        (
            "refuges/fernhollow/refgue.yaml",
            "id: refuge-fernhollow\n",
            "refuges/fernhollow",
            "close to refuge.yaml, the marker of Refuges",
        ),
        (
            "refuges/fernhollow/contact.yaml",
            "phone: '555'\n",
            "refuges/fernhollow",
            "in the layout of Refuges, for a folder that holds refuge.yaml",
        ),
        (
            "refuges/fernhollow/refuge.json",
            "{}",
            "refuges/fernhollow",
            "close to refuge.yaml, the marker of Refuges",
        ),
        (
            "refuges/quillbrook/contact.json",
            "{}",
            "refuges/quillbrook",
            "close to contact.yaml, which the layout of Refuges names",
        ),
        (
            "refuges/quillbrook/contacts.yaml",
            "phone: '555'\n",
            "refuges/quillbrook",
            "close to contact.yaml, which the layout of Refuges names",
        ),
        (
            "refuges/quillbrook/otter.yaml",
            TRACK,
            "refuges/quillbrook",
            "not in the layout of Refuges; name it there in a `Part`, or move a record of its own into a folder inside "
            "this one, such as tracks/",
        ),
        (
            "tracks/heron.yaml",
            "id: track-heron-spur\nsurfase: gravel\n",
            "tracks",
            "`matches` read surface, which is missing",
        ),
        (
            "refuge.yaml",
            "id: refuge-fernhollow\n",
            "the root folder",
            "the marker of Refuges, and the root is no record",
        ),
    ],
)
def test_a_data_file_that_no_manifest_takes_is_a_warning_with_a_hint(
    tmp_path,
    path,
    text,
    folder,
    hint,
):
    found = commit(tmp_path, {"refuges/quillbrook/refuge.yaml": REFUGE, path: text})

    assert listed(found.warnings) == [
        f"UNCLAIMED_FILE {folder}: {path.rpartition('/')[2]} is not loaded, because no manifest takes "
        f"it ({hint})"
    ]
    assert found.warnings[0].places == ((path, ""),)
    assert not found.errors


REGIONS_WITHOUT_AN_IDENTITY = """
class Regions(NodeManifest):
    label = "Region"

    def matches(self, ctx):
        return ctx.path.startswith("regions/")
"""


@pytest.mark.parametrize(
    "rules",
    [TRACKS_BY_PATH, REGIONS_WITHOUT_AN_IDENTITY],
    ids=["another path", "no identity"],
)
def test_the_hint_names_the_ways_out_when_no_manifest_looks_into_a_file(
    tmp_path,
    rules,
):
    [warning] = commit(tmp_path, {"regions/harbor.yaml": "id: region-harbor\n"}, rules).warnings

    assert warning.detail.endswith(
        "(correct its path, or the `identity`, `layout` or `matches` of a manifest, or name it in ignore_paths)"
    )


def test_a_file_beside_folders_that_are_records_is_told_their_layout(tmp_path):
    files = {"refuges/quillbrook/refuge.yaml": REFUGE, "refuges/fernhollow.yaml": "id: refuge-fernhollow\n"}
    refuges = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")


class Seasonal(NodeManifest):
    label = "Seasonal"

    def matches(self, ctx):
        return "season" in ctx.data()
"""
    [warning] = commit(tmp_path, files, refuges).warnings

    assert warning.detail == (
        "fernhollow.yaml is not loaded, because no manifest takes it (beside folders with refuge.yaml, the marker "
        "of Refuges; move it to fernhollow/refuge.yaml, or set layout = any_of(File(), Folder(\"refuge.yaml\")))"
    )


def test_a_file_of_a_kind_that_takes_files_too_is_told_what_was_read(tmp_path):
    files = {"walks/otter/track.yaml": TRACK, "walks/heron.yaml": "id: track-heron\n"}
    [warning] = commit(tmp_path, files).warnings

    assert warning.detail.endswith("(`matches` read surface, which is missing)")


def test_the_data_files_of_one_folder_are_one_warning(tmp_path):
    files = {
        f"refuges/quillbrook/{name}.yaml": "phone: '555'\n"
        for name in ("contacts", "leases", "permits", "wardens")
    }
    found = commit(tmp_path, {"refuges/quillbrook/refuge.yaml": REFUGE, **files})

    [warning] = found.warnings
    assert warning.count == 4
    assert warning.places == tuple((path, "") for path in files)
    assert warning.detail == (
        "4 data files are not loaded, because no manifest takes them\n"
        "contacts.yaml: close to contact.yaml, which the layout of Refuges names\n"
        "leases.yaml and 2 more: not in the layout of Refuges; name it there in a `Part`, or move a record of its own "
        "into a folder inside this one, such as tracks/"
    )


def test_the_warnings_of_several_folders_are_in_the_order_of_their_paths(
    tmp_path,
):
    paths = ["b/lease.yaml", "a/north/lease.yaml", "a/lease.yaml", "lease.yaml"]
    found = commit(tmp_path, dict.fromkeys(paths, "phone: '555'\n"))

    assert [
        warning.subject
        for warning in found.warnings
    ] == ["the root folder", "a", "a/north", "b"]


@pytest.mark.parametrize("is_ignored", [False, True])
def test_links_and_submodules_are_not_followed(tmp_path, is_ignored):
    """Those that lead to a folder are listed, because data files can lie
    there, and so is one that has the name of a data file."""
    graph = GRAPH + '    ignore_paths = ("copy/**", "vendored/*", "away/**", "maps/**")\n'
    repo, _, head = raw_repo(
        tmp_path / "data",
        {
            b"manifests": {
                b"graph.py": (graph if is_ignored else GRAPH).encode(),
                b"reserves.py": (IMPORTS + TRACKS_BY_PATH).encode(),
            },
            b"tracks": {b"otter.yaml": TRACK.encode()},
            b"copy": (LINK, b"tracks"),
            b"copy.yaml": (LINK, b"tracks/otter.yaml"),
            b"README": (LINK, b"tracks/otter.yaml"),
            b"lost": (LINK, b"nowhere"),
            b"maps": {b"away": (LINK, b"../../maps"), b"all": (LINK, b"..")},
            b"vendored": (SUBMODULE, b"\1" * 20),
        },
    )
    found = Compiler(repo).compile(head)

    assert list(found.sources) == ["tracks/otter.yaml"]
    assert [
        warning.places
        for warning in found.warnings
    ] == ([(("copy.yaml", ""),)] if is_ignored else [
        (("copy", ""), ("copy.yaml", ""), ("vendored", "")),
        (("maps/all", ""), ("maps/away", "")),
    ])
    assert found.unused == (
        ('GraphRules.ignore_paths: "away/**" covers no data file',) if is_ignored else ()
    )


def test_the_warning_about_a_submodule_says_how_to_leave_it_out(tmp_path):
    repo, _, head = raw_repo(
        tmp_path / "data",
        {b"manifests": {b"graph.py": GRAPH.encode()}, b"shared": {b"vendored": (SUBMODULE, b"\1" * 20)}},
    )

    assert listed(Compiler(repo).compile(head).warnings) == [
        "UNCLAIMED_FILE shared: vendored is not loaded, because no manifest takes it (a submodule, whose files are "
        'not read; ignore_paths = ("shared/vendored/**",) leaves it out)'
    ]
