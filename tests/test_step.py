"""The plan between two commits: its ops, and what is checked when a node
goes, gets another key or gets another parent."""

from __future__ import annotations

from datetime import date

import pytest

from graphstage.compiler import Compiler
from graphstage.ops import (
    AddLabel,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
)
from tests.support.commits import Files, listed, planned, with_imports, without
from tests.support.repos import graph_repo

pytestmark = pytest.mark.compiler

REFUGES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")
    edges = [EdgeRule("manager", "MANAGED_BY", target=Label("Agency"), on_missing="defer")]
    parent_edges = [ParentEdge("PARENT_OF", start="parent")]


class Tracks(NodeManifest):
    label = "Track"
    layout = Folder("track.yaml")
    identity = FieldIdentity("id")
    parent_edges = [ParentEdge("HAS_TRACK", start="parent")]
"""
AGENCIES = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
"""
NOTES = """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")
"""
BY_CODE = AGENCIES.replace('FieldIdentity("id")', 'FieldIdentity("code")')
BY_FILE = AGENCIES.replace('FieldIdentity("id")', "PathIdentity()")

QUILLBROOK = "refuges/quillbrook/refuge.yaml"
FERNHOLLOW = "refuges/fernhollow/refuge.yaml"
OTTER = "refuges/quillbrook/tracks/otter/track.yaml"
TAMBERLY = "agencies/tamberly.yaml"
NOTE = "notes/reeds.yaml"
RESERVES: Files = {
    "manifests/refuges.py": REFUGES,
    "manifests/agencies.py": AGENCIES,
    "manifests/notes.py": NOTES,
    QUILLBROOK: "id: refuge-quillbrook\nmanager: agency-tamberly\n",
    OTTER: "id: track-otter-loop\n",
    TAMBERLY: "id: agency-tamberly\ncode: a-1\nname: Tamberly Lands\n",
    "agencies/fern.yaml": "id: agency-fern\ncode: a-2\nname: Fern Trust\n",
}


def codes(plan) -> list[tuple[str, str]]:
    return [
        (entry.code, entry.subject)
        for entry in (*plan.errors, *plan.warnings)
    ]


def waiting(plan) -> list[tuple[str, str, str]]:
    return [
        (edge.src, edge.type, edge.dst)
        for edge in plan.pending
    ]


# --- the ops ------------------------------------------------------------------


def test_a_plan_changes_what_differs_and_nothing_else(tmp_path):
    """A record whose files, parent and references are the same is in no
    op."""
    changes = {
        QUILLBROOK: "id: refuge-quillbrook\nmanager: agency-fern\nopened: 1987-05-02\n",
        NOTE: "text: The reeds are back\n",
    }
    plan = planned(tmp_path, RESERVES, RESERVES | changes)

    assert not plan.errors and not plan.warnings
    assert plan.ops == (
        CreateNode(NOTE, frozenset({"Note"}), {"text": "The reeds are back"}),
        SetProps("refuge-quillbrook", {"manager": "agency-fern", "opened": date(1987, 5, 2)}, ()),
        CreateEdge("refuge-quillbrook", "MANAGED_BY", "agency-fern", {}),
        DeleteEdge("refuge-quillbrook", "MANAGED_BY", "agency-tamberly"),
    )


def test_a_plan_from_nothing_creates_the_graph(tmp_path):
    plan = planned(tmp_path, None, RESERVES)

    assert plan.source is None
    assert {type(op) for op in plan.ops} == {CreateNode, CreateEdge}
    assert plan.created == ("agency-fern", "agency-tamberly", "refuge-quillbrook", "track-otter-loop")
    assert plan.unused[0].startswith("manifests/notes.py: Notes takes no source")


def test_an_edit_of_the_manifests_reaches_the_files_that_did_not_change(
    tmp_path,
):
    rules = REFUGES.replace('label = "Track"', 'labels = ("Track", "Walk")').replace(
        'ParentEdge("HAS_TRACK", start="parent")',
        'ParentEdge("HAS_TRACK", start="parent", props={"by": "folder"})',
    )
    there = planned(tmp_path, RESERVES, RESERVES | {"manifests/refuges.py": rules})
    back = planned(tmp_path, RESERVES | {"manifests/refuges.py": rules}, RESERVES)

    assert there.ops == (
        AddLabel("track-otter-loop", "Walk"),
        SetEdgeProps("refuge-quillbrook", "HAS_TRACK", "track-otter-loop", {"by": "folder"}, ()),
    )
    assert back.ops == (
        RemoveLabel("track-otter-loop", "Walk"),
        SetEdgeProps("refuge-quillbrook", "HAS_TRACK", "track-otter-loop", {}, ("by",)),
    )


@pytest.mark.parametrize("before", [None, without(RESERVES, TAMBERLY)], ids=["from nothing", "from a commit"])
def test_every_plan_lists_the_references_that_wait(tmp_path, before):
    plan = planned(tmp_path, before, without(RESERVES, TAMBERLY) | {NOTE: "text: The reeds are back\n"})

    assert NOTE in plan.created
    assert [
        (edge.src, edge.dst, edge.places)
        for edge in plan.pending
    ] == [
        ("refuge-quillbrook", "agency-tamberly", ((QUILLBROOK, "manager"),))
    ]


def test_a_plan_lists_the_names_that_the_graph_did_not_have(tmp_path):
    plan = planned(
        tmp_path,
        RESERVES,
        RESERVES | {NOTE: f"text: The reeds are back\nagency: {TAMBERLY}\nname: Reeds\n"},
    )

    assert plan.names == (
        ("label", "Note", 1),
        ("relationship type", "AGENCY", 1),
        ("property", "agency", 1),
        ("property", "text", 1),
    )


def test_a_plan_lists_the_errors_of_both_sides(tmp_path):
    before = RESERVES | {TAMBERLY: "id: [\n"}
    after = RESERVES | {OTTER: "name: Otter Loop\n"}
    plan = planned(tmp_path, before, after)

    found = {
        (error.side, error.code, error.file)
        for error in plan.errors
    }
    assert found == {("from", "PARSE_ERROR", TAMBERLY), ("to", "MISSING_IDENTITY_FIELD", OTTER)}
    assert not plan.ops and not plan.names


def test_a_record_that_breaks_is_no_record_that_goes(tmp_path):
    """The file is still there, so nothing is said about a delete."""
    assert codes(planned(tmp_path, RESERVES, RESERVES | {TAMBERLY: "id: [\n"})) == [("PARSE_ERROR", TAMBERLY)]


# --- records that go while others name them -----------------------------------


def test_a_deleted_record_that_a_rule_under_fail_names_is_an_error(tmp_path):
    before = RESERVES | {"manifests/refuges.py": REFUGES.replace(', on_missing="defer"', "")}
    plan = planned(tmp_path, before, without(before, TAMBERLY))

    assert codes(plan) == [("DANGLING_REF", QUILLBROOK)]
    assert not plan.ops


@pytest.mark.parametrize(
    "after",
    [
        without(RESERVES, TAMBERLY),
        RESERVES | {"manifests/agencies.py": AGENCIES.replace('("agencies/")', '("agencies/fern")')},
    ],
    ids=["a deleted file", "a file that no manifest takes any more"],
)
def test_a_deleted_record_that_a_rule_under_defer_names_leaves_a_pending_reference(
    tmp_path,
    after,
):
    plan = planned(tmp_path, RESERVES, after)

    assert not plan.errors
    assert plan.ops == (
        DeleteEdge("refuge-quillbrook", "MANAGED_BY", "agency-tamberly"),
        DeleteNode("agency-tamberly", {"Agency"}),
    )
    assert waiting(plan) == [("refuge-quillbrook", "MANAGED_BY", "agency-tamberly")]


def test_a_relationship_that_started_at_the_deleted_record_waits_too(tmp_path):
    rules = REFUGES.replace('on_missing="defer"', 'on_missing="defer", incoming=True')
    before = RESERVES | {"manifests/refuges.py": rules}
    plan = planned(tmp_path, before, without(before, TAMBERLY))

    assert not plan.errors
    assert waiting(plan) == [("agency-tamberly", "MANAGED_BY", "refuge-quillbrook")]


@pytest.mark.parametrize("note", [NOTE, "notes/marsh.yaml"], ids=["at its path", "at another path"])
def test_a_deleted_record_that_a_field_without_a_rule_names_is_a_warning(
    tmp_path,
    note,
):
    """The note has its path as its key, so a move gives it another one."""
    text = f"agency: {TAMBERLY}\n"
    before = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n", NOTE: text}
    plan = planned(tmp_path, before, without(before, TAMBERLY, NOTE) | {note: text})

    assert not plan.errors
    assert "agency-tamberly" in plan.deleted
    assert DeleteEdge(NOTE, "AGENCY", "agency-tamberly") in plan.ops
    assert listed(plan.warnings)[0] == (
        f"BROKEN_PATH {note}: agency: no record has the path {TAMBERLY} any more, so this field gives no "
        "relationship; the record that had it, agency-tamberly, is gone"
    )


@pytest.mark.parametrize("tamberly", [{}, {TAMBERLY: "id: agency-lands\n"}], ids=["deleted", "another key"])
def test_a_node_whose_references_were_changed_goes(tmp_path, tamberly):
    after = without(RESERVES, TAMBERLY) | tamberly | {QUILLBROOK: "id: refuge-quillbrook\nmanager: agency-fern\n"}
    plan = planned(tmp_path, RESERVES, after)

    assert not plan.errors
    assert plan.deleted == ("agency-tamberly",)


def test_a_node_is_deleted_with_the_records_that_refer_to_it(tmp_path):
    plan = planned(tmp_path, RESERVES, without(RESERVES, TAMBERLY, "refuges/"))

    assert not plan.errors
    assert plan.deleted == ("agency-tamberly", "refuge-quillbrook", "track-otter-loop")


def test_the_records_in_the_folder_of_a_deleted_record_stay(tmp_path):
    before = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n"}
    plan = planned(tmp_path, before, without(before, QUILLBROOK))

    assert not plan.errors
    assert plan.deleted == ("refuge-quillbrook",)
    assert codes(plan) == [("PARENT_CHANGED", "refuges/quillbrook/tracks/otter")]


# --- records that take the place of others ------------------------------------

REKEYED = {TAMBERLY: "id: agency-lands\ncode: a-1\nname: Tamberly Lands\n"}


def test_a_reference_to_the_old_key_of_a_record_waits(tmp_path):
    plan = planned(tmp_path, RESERVES, RESERVES | REKEYED)

    assert codes(plan) == [("REIDENTIFICATION", TAMBERLY)]
    assert (plan.deleted, plan.created) == (("agency-tamberly",), ("agency-lands",))
    assert waiting(plan) == [("refuge-quillbrook", "MANAGED_BY", "agency-tamberly")]


def test_a_reference_by_path_follows_a_record_that_has_another_key(tmp_path):
    before = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n", NOTE: f"agency: {TAMBERLY}\n"}
    plan = planned(tmp_path, before, before | REKEYED)

    assert codes(plan) == [("REIDENTIFICATION", TAMBERLY)]
    assert plan.deleted == ("agency-tamberly",)
    assert [
        op
        for op in plan.ops
        if isinstance(op, (CreateEdge, DeleteEdge))
    ] == [
        CreateEdge(NOTE, "AGENCY", "agency-lands", {}),
        DeleteEdge(NOTE, "AGENCY", "agency-tamberly"),
    ]


def test_a_record_that_moves_to_the_path_of_a_deleted_one_gets_its_references_by_path_alone(
    tmp_path,
):
    before = RESERVES | {NOTE: f"agency: {TAMBERLY}\n"}
    plan = planned(tmp_path, before, without(before, "agencies/") | {TAMBERLY: RESERVES["agencies/fern.yaml"]})

    assert not plan.errors and not plan.warnings
    assert plan.ops == (
        CreateEdge(NOTE, "AGENCY", "agency-fern", {}),
        DeleteEdge(NOTE, "AGENCY", "agency-tamberly"),
        DeleteEdge("refuge-quillbrook", "MANAGED_BY", "agency-tamberly"),
        DeleteNode("agency-tamberly", {"Agency"}),
    )
    assert waiting(plan) == [("refuge-quillbrook", "MANAGED_BY", "agency-tamberly")]


@pytest.mark.parametrize(
    ("after", "waits"),
    [
        (
            {
                QUILLBROOK: "id: refuge-fernhollow\nmanager: agency-tamberly\n",
                FERNHOLLOW: "id: refuge-quillbrook\n",
            },
            "refuge-fernhollow",
        ),
        (
            {
                QUILLBROOK: "id: refuge-fernhollow\n",
                FERNHOLLOW: "id: refuge-quillbrook\nmanager: agency-tamberly\nname: Fernhollow\n",
            },
            "refuge-quillbrook",
        ),
        ({QUILLBROOK: "id: refuge-fernhollow\nmanager: agency-tamberly\n"}, "refuge-fernhollow"),
        (
            {
                QUILLBROOK: "id: refuge-marsh\nmanager: agency-tamberly\n",
                FERNHOLLOW: "id: refuge-quillbrook\n",
            },
            "refuge-marsh",
        ),
    ],
    ids=[
        "exchanged keys",
        "exchanged keys and references",
        "the key of a record that goes",
        "a key that another record takes",
    ],
)
def test_a_reference_waits_with_the_key_that_its_record_has_now(
    tmp_path,
    after,
    waits,
):
    """The relationship of before was one of the node refuge-quillbrook."""
    before = RESERVES | {FERNHOLLOW: "id: refuge-fernhollow\n"}
    plan = planned(tmp_path, before, without(before, TAMBERLY, FERNHOLLOW) | after)

    assert not plan.errors
    assert "agency-tamberly" in plan.deleted
    assert DeleteEdge("refuge-quillbrook", "MANAGED_BY", "agency-tamberly") in plan.ops
    assert waiting(plan) == [(waits, "MANAGED_BY", "agency-tamberly")]


def test_a_path_to_a_deleted_record_is_a_warning_in_a_record_that_moves_over_another_one(
    tmp_path,
):
    """The path is the key here, so the moved record takes a node that the
    graph has already."""
    marsh = "notes/marsh.yaml"
    text = f"agency: {TAMBERLY}\n"
    before = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n", NOTE: text, marsh: "text: Dry\n"}
    plan = planned(tmp_path, before, without(before, TAMBERLY, NOTE) | {marsh: text})

    assert codes(plan) == [("BROKEN_PATH", marsh), ("REIDENTIFICATION", marsh)]
    assert plan.deleted == ("agency-tamberly", NOTE)


# --- paths that led to a record -----------------------------------------------

BY_PATH = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n", NOTE: f"agency: {TAMBERLY}\n"}


@pytest.mark.parametrize(
    "text",
    [RESERVES[TAMBERLY], f"{RESERVES[TAMBERLY]}founded: 1974-04-01\n"],
    ids=["moved", "moved and edited"],
)
def test_a_path_whose_record_moved_away_is_a_warning_with_the_new_path(
    tmp_path,
    text,
):
    plan = planned(tmp_path, BY_PATH, without(BY_PATH, TAMBERLY) | {"agencies/lands.yaml": text})

    [warning] = plan.warnings
    assert listed([warning]) == [
        f"BROKEN_PATH {NOTE}: agency: no record has the path {TAMBERLY} any more, so this field gives no "
        "relationship; the record that had it is at agencies/lands.yaml"
    ]
    assert (warning.key, warning.places) == (NOTE, ((NOTE, "agency"),))
    assert DeleteEdge(NOTE, "AGENCY", "agency-tamberly") in plan.ops


def test_a_path_whose_record_moved_and_has_its_path_as_its_key_is_a_warning_too(
    tmp_path,
):
    before = RESERVES | {QUILLBROOK: f"id: refuge-quillbrook\nguide: {NOTE}\n", NOTE: "text: Dry\n"}
    plan = planned(tmp_path, before, without(before, NOTE) | {"notes/marsh.yaml": "text: Dry\n"})

    assert codes(plan) == [("BROKEN_PATH", QUILLBROOK), ("REIDENTIFICATION", "notes/marsh.yaml")]
    assert plan.warnings[0].detail.endswith("the record that had it is at notes/marsh.yaml")


def test_the_path_of_a_part_that_is_gone_leads_to_the_record_that_had_it(
    tmp_path,
):
    contact = "refuges/quillbrook/contact.yaml"
    rules = REFUGES.replace('Folder("refuge.yaml")', 'Folder("refuge.yaml", Part("contact.yaml", optional=True))')
    before = BY_PATH | {"manifests/refuges.py": rules, contact: "phone: '555'\n", NOTE: f"contact: {contact}\n"}

    [warning] = planned(tmp_path, before, without(before, contact)).warnings
    assert warning.detail.endswith(f"the record that had it is at {QUILLBROOK}")


def test_a_path_leads_to_the_record_with_the_key_and_not_to_the_one_at_its_place(
    tmp_path,
):
    """The refuge at the old place says more of what the first one said, and
    the node is that of the key."""
    contact = "refuges/quillbrook/contact.yaml"
    before = BY_PATH | {
        "manifests/refuges.py": REFUGES.replace(
            'Folder("refuge.yaml")', 'Folder("refuge.yaml", Part("contact.yaml", optional=True))'
        ),
        QUILLBROOK: "id: refuge-quillbrook\nname: Quillbrook\nopened: 1987\n",
        contact: 'phone: "5550134"\n',
        NOTE: f"contact: {contact}\n",
    }
    after = without(before, contact) | {
        QUILLBROOK: "id: refuge-reed\nname: Quillbrook\nopened: 1987\n",
        FERNHOLLOW: "id: refuge-quillbrook\n",
    }
    [warning] = [
        warning
        for warning in planned(tmp_path, before, after).warnings
        if warning.code == "BROKEN_PATH"
    ]

    assert warning.detail.endswith(f"the record that had it is at {FERNHOLLOW}")


def test_a_new_record_with_a_path_that_another_one_left_is_a_warning(tmp_path):
    """Two branches can do that, and neither of them alone has the
    mistake."""
    before = without(BY_PATH, NOTE)
    after = without(BY_PATH, TAMBERLY) | {"agencies/lands.yaml": RESERVES[TAMBERLY]}

    assert codes(planned(tmp_path, before, after)) == [("BROKEN_PATH", NOTE)]


def test_paths_into_a_renamed_folder_are_one_warning(tmp_path):
    notes = {
        f"notes/{name}.yaml": f"agency: agencies/{name}.yaml\n"
        for name in ("tamberly", "fern")
    }
    before = without(BY_PATH, NOTE) | notes
    rules = AGENCIES.replace('"agencies/"', '("agencies/", "offices/")')
    after = {
        path.replace("agencies/", "offices/"): text
        for path, text in before.items()
    }
    plan = planned(
        tmp_path,
        before | {"manifests/agencies.py": rules},
        after | {"manifests/agencies.py": rules},
    )

    assert [
        (warning.code, warning.count, warning.places)
        for warning in plan.warnings
    ] == [
        ("BROKEN_PATH", 2, (("notes/fern.yaml", "agency"), ("notes/tamberly.yaml", "agency")))
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"agencies/lands.yaml": f"{RESERVES[TAMBERLY]}formerly: {TAMBERLY}\n", NOTE: "text: Dry\n"},
        {"agencies/lands.yaml": RESERVES[TAMBERLY], NOTE: "agency: agencies/lands.yaml\n"},
    ],
    ids=["a record that keeps its own old path", "the new path"],
)
def test_a_move_that_breaks_no_path_has_no_warning(tmp_path, change):
    plan = planned(tmp_path, BY_PATH, without(BY_PATH, TAMBERLY) | change)

    assert not plan.warnings and not plan.errors


def test_a_plan_with_an_error_names_no_other_record_for_one_that_moved(
    tmp_path,
):
    """Where the record is now is said once both commits compile."""
    close = {"agencies/tamberley.yaml": "id: agency-other\ncode: a-3\n", "agencies/lands.yaml": RESERVES[TAMBERLY]}
    after = without(BY_PATH, TAMBERLY) | close | {"agencies/marsh.yaml": "code: a-4\n"}
    plan = planned(tmp_path, BY_PATH, after)

    assert ([error.code for error in plan.errors], plan.warnings) == (["MISSING_IDENTITY_FIELD"], ())


def test_where_a_record_moved_says_more_than_a_path_that_is_close(tmp_path):
    """The commit alone has a warning at this place too, about the file with
    the close name."""
    close = {"agencies/tamberley.yaml": "id: agency-other\ncode: a-3\n", "agencies/lands.yaml": RESERVES[TAMBERLY]}
    plan = planned(tmp_path, BY_PATH, without(BY_PATH, TAMBERLY) | close)

    [warning] = plan.warnings
    assert warning.detail.endswith("the record that had it is at agencies/lands.yaml")


def test_a_path_that_is_close_is_named_beside_a_record_that_is_gone(tmp_path):
    """A file that got another name and another key in one commit looks like
    that. A slip in another record has a warning of its own."""
    close = {"agencies/tamberley.yaml": "id: agency-other\ncode: a-3\n"}
    slip = {"notes/slip.yaml": "agency: agencies/fernn.yaml\n"}
    plan = planned(tmp_path, BY_PATH | slip, without(BY_PATH, TAMBERLY) | close | slip)

    assert listed(plan.warnings) == [
        f"BROKEN_PATH {NOTE}: agency: no record has the path {TAMBERLY} any more, so this field gives no "
        "relationship; the record that had it, agency-tamberly, is gone; agencies/tamberley.yaml is close",
        "BROKEN_PATH notes/slip.yaml: agency: no record has the path agencies/fernn.yaml, so this field gives no "
        "relationship; agencies/fern.yaml is close",
    ]
    assert (plan.warnings[0].side, plan.warnings[1].side) == (None, "to")


@pytest.mark.parametrize("now", ["agencies/tamberly/agency.yaml", "agencies/lands.yaml"], ids=["a folder", "a file"])
def test_the_path_that_a_warning_names_gives_the_relationship_back(
    tmp_path,
    now,
):
    """The path of a folder is plain text in a field without a rule."""
    layout = 'identity = FieldIdentity("id")\n    layout = any_of(File(), Folder("agency.yaml"))'
    rules = {"manifests/agencies.py": AGENCIES.replace('identity = FieldIdentity("id")', layout)}
    before = BY_PATH | rules
    after = without(before, TAMBERLY) | {now: before[TAMBERLY]}

    [warning] = planned(tmp_path, before, after).warnings
    assert warning.detail.endswith(f"; the record that had it is at {now}")

    corrected = planned(tmp_path, before, after | {NOTE: f"agency: {now}\n"})
    assert corrected.ops == (SetProps(NOTE, {"agency": now}, ()),)
    assert not corrected.warnings


def test_a_field_and_a_reference_that_waits_are_two_warnings(tmp_path):
    """The one gives no relationship any more, and the other one gives it when
    its record is back."""
    before = BY_PATH | {QUILLBROOK: f"id: refuge-quillbrook\nmanager: {TAMBERLY}\n"}
    plan = planned(tmp_path, before, without(before, TAMBERLY) | {"agencies/lands.yaml": before[TAMBERLY]})

    assert [
        (warning.subject, warning.count, warning.detail.partition("any more, ")[2].partition(";")[0])
        for warning in plan.warnings
    ] == [
        (NOTE, 1, "so this field gives no relationship"),
        (QUILLBROOK, 1, "so the relationship waits"),
    ]


def test_a_reference_that_waits_hides_no_other_warning_of_its_record(tmp_path):
    """A `node.refer` without `at` speaks of the record as a whole, as the
    warning about several kinds does."""
    waits = """
class Visited(NodeManifest):
    label = "Visited"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.refer("NEAR", "agencies/tamberly.yaml", on_missing="defer")
"""
    before = RESERVES | {"manifests/visited.py": waits, NOTE: "text: Dry\n", QUILLBROOK: "id: refuge-quillbrook\n"}
    after = without(before, TAMBERLY) | {"agencies/lands.yaml": before[TAMBERLY]}

    assert sorted(codes(planned(tmp_path, before, after))) == [("BROKEN_PATH", NOTE), ("SEVERAL_KINDS", NOTE)]


@pytest.mark.parametrize("reference", [TAMBERLY, "agency-tamberly"])
@pytest.mark.parametrize("field", ["agency", "asks"], ids=["without a rule", "with a rule"])
def test_a_record_whose_file_no_manifest_takes_any_more_is_told_with_the_file(
    tmp_path,
    reference,
    field,
):
    """A slip in `matches` is the usual reason, and the file is still there."""
    asks = NOTES.replace("identity = PathIdentity()", 'identity = PathIdentity()\n    edges = [EdgeRule("asks", "ASKS")]')
    before = RESERVES | {
        "manifests/notes.py": asks,
        NOTE: f"{field}: {reference}\n",
        QUILLBROOK: "id: refuge-quillbrook\n",
    }
    plan = planned(tmp_path, before, before | {"manifests/agencies.py": AGENCIES.replace('"agencies/"', '"agency/"')})
    told = [
        entry.detail
        for entry in (*plan.errors, *plan.warnings)
        if entry.subject == NOTE
    ]

    because = f"; the record that had it is gone, because no manifest takes {TAMBERLY} now"

    assert len(told) == (field == "asks" or reference == TAMBERLY)
    assert all(
        detail.endswith(because)
        for detail in told
    )


def test_a_manifest_that_takes_no_record_any_more_is_one_mistake(
    tmp_path,
    monkeypatch,
):
    """The warning about the files names one of them alone here, as it names
    1,000 of more."""
    monkeypatch.setattr("graphstage.sources.MOST_PLACES", 1)
    before = RESERVES | {
        "manifests/refuges.py": REFUGES.replace(', on_missing="defer"', ""),
        FERNHOLLOW: "id: refuge-fernhollow\nmanager: agency-fern\n",
    }
    elsewhere = {"manifests/agencies.py": AGENCIES.replace('"agencies/"', '"agency/"')}
    [error] = planned(tmp_path, before, before | elsewhere).errors

    assert [path for path, _ in error.places] == [FERNHOLLOW, QUILLBROOK]
    assert error.detail.endswith("is gone, because no manifest takes agencies/fern.yaml now")


def test_a_reference_to_a_record_that_is_gone_names_one_that_is_close(
    tmp_path,
):
    """A corrected name stands in the key, in the name of the file and in a
    field, so the record of before is not recognised."""
    rules = {"manifests/refuges.py": REFUGES.replace(', on_missing="defer"', "")}
    after = without(RESERVES, TAMBERLY) | rules | {
        "agencies/tamberley.yaml": "id: agency-tamberley\ncode: a-1\nname: Tamberley Lands\n",
    }

    assert listed(planned(tmp_path, RESERVES | rules, after).errors) == [
        f"DANGLING_REF {QUILLBROOK}: manager: no record has the key or the path agency-tamberly; the record that had "
        f"it, {TAMBERLY}, is gone; agency-tamberley is close"
    ]


def test_two_records_with_equal_files_are_told_apart_by_the_ends_of_their_paths(
    tmp_path,
):
    """The first of them is deleted, and the other one moves."""
    before = RESERVES | {
        "notes/north/alder.yaml": "text: Open\n",
        "notes/north/birch.yaml": "text: Open\n",
        NOTE: "first: notes/north/alder.yaml\nsecond: notes/north/birch.yaml\n",
    }
    after = without(before, "notes/north/") | {"notes/south/birch.yaml": "text: Open\n"}

    assert [
        warning.detail.partition("; ")[2]
        for warning in planned(tmp_path, before, after).warnings
        if warning.code == "BROKEN_PATH"
    ] == [
        "the record that had it is gone",
        "the record that had it is at notes/south/birch.yaml",
    ]


# --- records with another key -------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "warnings"),
    [
        (
            {},
            {"agencies/fern.yaml": "id: agency-fernhollow\n"},
            [
                "REIDENTIFICATION agencies/fern.yaml: The key was agency-fern and is agency-fernhollow: "
                "the node agency-fern is deleted, and agency-fernhollow is created"
            ],
        ),
        (
            {"agencies/dale.yaml": "id: agency-dale\nname: Dale Reserves\n"},
            {
                "agencies/fern.yaml": "id: agency-dale\nname: Fern Trust\n",
                "agencies/dale.yaml": "id: agency-fern\nname: Dale Reserves\n",
            },
            [
                "REIDENTIFICATION agencies/dale.yaml: The key was agency-dale and is agency-fern: "
                "another record takes over the node agency-dale, and this one takes over the node agency-fern",
                "REIDENTIFICATION agencies/fern.yaml: The key was agency-fern and is agency-dale: "
                "another record takes over the node agency-fern, and this one takes over the node agency-dale",
            ],
        ),
        (
            {"agencies/dale.yaml": "id: agency-dale\nname: Dale Reserves\n"},
            {"agencies/fern.yaml": "id: agency-dale\nname: Fern Trust\n", "agencies/dale.yaml": None},
            [
                "REIDENTIFICATION agencies/fern.yaml: The key was agency-fern and is agency-dale: "
                "the node agency-fern is deleted, and this one takes over the node agency-dale"
            ],
        ),
        (
            {},
            {
                "agencies/fern.yaml": "id: agency-dale\nname: Fern Trust\n",
                "agencies/ash.yaml": "id: agency-fern\nname: Ash Trust\n",
            },
            [
                "REIDENTIFICATION agencies/fern.yaml: The key was agency-fern and is agency-dale: "
                "another record takes over the node agency-fern, and agency-dale is created"
            ],
        ),
        (
            {NOTE: "text: The reeds are back\n"},
            {NOTE: None, "notes/marsh.yaml": "text: The reeds are back\n"},
            [
                f"REIDENTIFICATION notes/marsh.yaml: {NOTE} moved here. The key was {NOTE} and is "
                f"notes/marsh.yaml: the node {NOTE} is deleted, and notes/marsh.yaml is created"
            ],
        ),
    ],
    ids=["an edit", "an exchange", "the key of a record that goes", "a new record with the old key", "a move"],
)
def test_a_record_with_another_key_is_a_warning(
    tmp_path,
    before,
    after,
    warnings,
):
    start = RESERVES | before
    end = {
        path: text
        for path, text in (start | after).items()
        if text is not None
    }
    plan = planned(tmp_path, start, end)

    assert not plan.errors
    assert listed(plan.warnings) == warnings


@pytest.mark.parametrize(
    ("after", "changes"),
    [
        ("213", set()),
        ("_13", {DeleteNode}),
        ("_123", set()),
        ("4231", {CreateNode}),
    ],
    ids=["exchanged", "one over another", "each to the next place", "one makes place for a new one"],
)
def test_files_that_move_with_the_keys_in_them_are_no_records_with_another_key(
    tmp_path,
    after,
    changes,
):
    """The files 1.yaml, 2.yaml and so on hold the agencies with these
    numbers."""
    before, after = (
        RESERVES | {
            f"agencies/{place}.yaml": f"id: agency-{number}\n"
            for place, number in enumerate(numbers, start=1)
            if number != "_"
        }
        for numbers in ("123", after)
    )
    plan = planned(tmp_path, before, after)

    assert not plan.warnings and not plan.errors
    assert {type(op) for op in plan.ops} == changes


def test_a_new_prefix_of_many_keys_is_one_warning(tmp_path):
    after = RESERVES | {
        "agencies/fern.yaml": "id: org-fern\nname: Fern Trust\n",
        TAMBERLY: "id: org-tamberly\nname: Tamberly Lands\n",
        QUILLBROOK: "id: refuge-quillbrook\nmanager: org-tamberly\n",
    }
    [warning] = planned(tmp_path, RESERVES, after).warnings

    assert (warning.code, warning.count) == ("REIDENTIFICATION", 2)
    assert warning.detail.startswith("The key was agency-fern and is org-fern: ")


@pytest.mark.parametrize("name", ["south", "norther", "north-marsh", "far-north", "north/marsh"])
def test_a_folder_with_a_new_name_is_one_warning_for_the_records_in_it(
    tmp_path,
    name,
):
    """Their paths are their keys. A record of another folder has an entry of
    its own."""
    before = RESERVES | {
        "notes/reeds.yaml": "text: The reeds are back\n",
        "notes/north/hides/1.yaml": "text: Closed\n",
        "notes/north/hides/2.yaml": "text: Open\n",
        "notes/north/marsh.yaml": "text: Dry\n",
    }
    after = without(before, "notes/") | {
        "notes/birds.yaml": before["notes/reeds.yaml"],
        f"notes/{name}/hides/1.yaml": before["notes/north/hides/1.yaml"],
        f"notes/{name}/hides/2.yaml": before["notes/north/hides/2.yaml"],
        f"notes/{name}/marsh.yaml": before["notes/north/marsh.yaml"],
    }
    plan = planned(tmp_path, before, after)

    assert [
        (warning.code, warning.subject, warning.count)
        for warning in plan.warnings
    ] == [
        ("REIDENTIFICATION", "notes/birds.yaml", 1),
        ("REIDENTIFICATION", f"notes/{name}/hides/1.yaml", 3),
    ]


@pytest.mark.parametrize("name", ["refuges/fen", "refuges/marsh-lands", "refuges/marsh-north", "reserves/marsh"])
def test_a_record_with_a_new_path_and_those_in_it_are_one_warning(
    tmp_path,
    name,
):
    """The path is its key, and the keys of the records in it start with
    that."""
    before = {
        "manifests/refuges.py": NUMBERED.replace('FieldIdentity("id")', "PathIdentity()"),
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        **{
            f"refuges/marsh/tracks/loop/{file}": text
            for file, text in LOOP.items()
        },
    }
    after = {
        path.replace("refuges/marsh", name): text
        for path, text in before.items()
    }
    [warning] = planned(tmp_path, before, after).warnings

    assert (warning.code, warning.subject, warning.count) == ("REIDENTIFICATION", name, 3)


def test_files_with_new_names_are_a_warning_each(tmp_path):
    """The folder that they lie in is a record, and their paths are their
    keys."""
    before = {
        "manifests/notes.py": NOTES.replace('"notes/"', '("notes/", "refuges/marsh/notes/")'),
        "manifests/refuges.py": NUMBERED.replace('FieldIdentity("id")', "PathIdentity()"),
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/notes/1.yaml": "text: Dry\n",
        "refuges/marsh/notes/2.yaml": "text: Wet\n",
    }
    after = without(before, "refuges/marsh/notes/") | {
        "refuges/marsh/notes/dry.yaml": "text: Dry\n",
        "refuges/marsh/notes/wet.yaml": "text: Wet\n",
    }

    assert codes(planned(tmp_path, before, after)) == [
        ("REIDENTIFICATION", "refuges/marsh/notes/dry.yaml"),
        ("REIDENTIFICATION", "refuges/marsh/notes/wet.yaml"),
    ]


def test_a_record_that_moves_to_the_place_of_another_one_takes_its_node(
    tmp_path,
):
    before = RESERVES | {"notes/a.yaml": "text: Closed\n", "notes/b.yaml": "text: Open\n"}
    after = RESERVES | {"notes/b.yaml": "text: Closed\n"}

    assert listed(planned(tmp_path, before, after).warnings) == [
        "REIDENTIFICATION notes/b.yaml: notes/a.yaml moved here. The key was notes/a.yaml and is "
        "notes/b.yaml: the node notes/a.yaml is deleted, and this one takes over the node notes/b.yaml"
    ]


MOVED = "agencies/north/fern.yaml"


@pytest.mark.parametrize(
    ("others", "text", "is_seen"),
    [
        ({}, "id: agency-north\ncode: a-2\nname: Fern Trust\n", True),
        ({}, "# Since May\nname: Fern Trust\ncode: a-2\nid: agency-north\n", True),
        ({}, "id: agency-north\ncode: a-3\nname: Fern Trust\n", False),
        ({}, "id: agency-north\n", False),
        ({}, "id: agency-north\ncode: a-2\nname: Fern Trust\nnote: notes/reeds.yaml\n", False),
        ({"agencies/dale.yaml": "id: agency-dale\ncode: a-2\nname: Fern Trust\n"}, None, False),
    ],
    ids=["another id", "another order", "another code", "an id alone", "another path", "a third one that says the same"],
)
def test_a_record_that_moves_and_gets_another_id_is_a_warning(
    tmp_path,
    others,
    text,
    is_seen,
):
    before = RESERVES | others
    text = text or "id: agency-north\ncode: a-2\nname: Fern Trust\n"
    plan = planned(tmp_path, before, without(before, "agencies/fern.yaml") | {MOVED: text})

    assert (plan.deleted, plan.created) == (("agency-fern",), ("agency-north",))
    assert listed(plan.warnings) == [
        f"REIDENTIFICATION {MOVED}: agencies/fern.yaml moved here. The key was agency-fern and is agency-north: "
        "the node agency-fern is deleted, and agency-north is created"
    ] * is_seen


@pytest.mark.parametrize(
    "field",
    ["name: agency-dale", "name: agency-north", "code: a-9"],
    ids=["like the old id", "like the new one", "like none of them"],
)
def test_a_field_that_holds_the_same_as_the_id_is_a_field_like_any_other(
    tmp_path,
    field,
):
    before = RESERVES | {"agencies/dale.yaml": f"id: agency-dale\n{field}\n"}
    after = RESERVES | {"agencies/north.yaml": f"id: agency-north\n{field}\n"}

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "agencies/north.yaml")]


def test_a_record_whose_name_changes_with_its_id_is_followed_too(tmp_path):
    """A record that has the name of before is the better match."""
    before = RESERVES | {"agencies/dale.yaml": "id: dale\nname: dale\ncode: a-9\n"}
    renamed = {"agencies/north.yaml": "id: north\nname: north\ncode: a-9\n"}
    kept = {"agencies/south.yaml": "id: south\nname: dale\ncode: a-9\n"}

    assert codes(planned(tmp_path, before, RESERVES | renamed)) == [("REIDENTIFICATION", "agencies/north.yaml")]
    assert codes(planned(tmp_path, before, RESERVES | renamed | kept)) == [("REIDENTIFICATION", "agencies/south.yaml")]


def test_no_two_records_are_followed_to_one(tmp_path):
    before = RESERVES | {
        "agencies/dale.yaml": "id: dale\nname: north\ncode: a-9\n",
        "agencies/south.yaml": "id: south\nname: south\ncode: a-9\n",
    }
    after = RESERVES | {"agencies/north.yaml": "id: north\nname: north\ncode: a-9\n"}
    [warning] = planned(tmp_path, before, after).warnings

    assert warning.detail.startswith("agencies/dale.yaml moved here. ")


def test_a_record_with_a_number_as_its_id_is_followed_too(tmp_path):
    rules = {"manifests/agencies.py": AGENCIES}
    before = rules | {"agencies/dale.yaml": "id: 201\nname: Dale Trust\n"}
    after = rules | {"agencies/north/dale.yaml": "id: 202\nname: Dale Trust\n"}

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "agencies/north/dale.yaml")]


def test_a_number_that_reads_like_the_old_id_is_a_field_like_any_other(
    tmp_path,
):
    rules = {"manifests/agencies.py": AGENCIES}
    before = rules | {"agencies/dale.yaml": 'id: "1987"\nopened: 1987\n'}
    after = rules | {"agencies/north/dale.yaml": 'id: "1988"\nopened: 1987\n'}

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "agencies/north/dale.yaml")]


def test_records_without_a_field_of_their_own_are_not_taken_for_one_another(
    tmp_path,
):
    before = RESERVES | {"agencies/dale.yaml": "id: agency-dale\n"}
    after = RESERVES | {"agencies/ash.yaml": "id: agency-ash\n"}

    assert not planned(tmp_path, before, after).warnings


def test_the_records_in_a_folder_that_moves_with_another_id_keep_their_parent(
    tmp_path,
):
    after = {
        path.replace("refuges/quillbrook", "refuges/marsh"): text.replace("refuge-quillbrook", "refuge-marsh")
        for path, text in RESERVES.items()
    }

    assert codes(planned(tmp_path, RESERVES, after)) == [("REIDENTIFICATION", "refuges/marsh")]


def test_a_record_that_stays_at_its_path_is_not_followed_to_its_old_text(
    tmp_path,
):
    before = RESERVES | {NOTE: "text: Dry\n"}
    plan = planned(tmp_path, before, before | {NOTE: "text: Wet\n", "notes/marsh.yaml": "text: Dry\n"})

    assert not plan.warnings
    assert plan.created == ("notes/marsh.yaml",)


def test_a_key_that_changes_with_the_tree_is_a_warning(tmp_path):
    """The manifests are the same, and a file that one of them asks for makes
    another one take the records."""
    by_season = """
class Open(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/") and not ctx.exists("closed.txt")


class Closed(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("code")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/") and ctx.exists("closed.txt")
"""
    before = without(RESERVES, "refuges/") | {"manifests/agencies.py": by_season}
    plan = planned(tmp_path, before, before | {"closed.txt": ""})

    assert codes(plan) == [("REIDENTIFICATION", "agencies/fern.yaml"), ("REIDENTIFICATION", TAMBERLY)]
    assert plan.created == ("a-1", "a-2")


def test_each_of_several_equal_records_that_move_is_followed(
    tmp_path,
):
    before = RESERVES | {"notes/a.yaml": "text: Closed\n", "notes/b.yaml": "text: Closed\n"}
    after = RESERVES | {"notes/c.yaml": "text: Closed\n", "notes/d.yaml": "text: Closed\n"}

    assert codes(planned(tmp_path, before, after)) == [
        ("REIDENTIFICATION", "notes/c.yaml"),
        ("REIDENTIFICATION", "notes/d.yaml"),
    ]


@pytest.mark.parametrize(
    "moved",
    ["refuges/quillbrook-marsh", "reserves/north/quillbrook"],
)
def test_a_moved_record_keeps_its_node(tmp_path, moved):
    """Its key is in its file, and so are those of the records in it."""
    after = {
        path.replace("refuges/quillbrook", moved): text
        for path, text in RESERVES.items()
    }
    plan = planned(tmp_path, RESERVES, after)

    assert plan.is_empty and not plan.warnings


@pytest.mark.parametrize(
    ("identity", "warnings"),
    [
        ('FieldIdentity("id")', []),
        (
            "PathIdentity()",
            [
                "REIDENTIFICATION tracks/otter: tracks/otter.yaml moved here. The key was tracks/otter.yaml "
                "and is tracks/otter: the node tracks/otter.yaml is deleted, and tracks/otter is created"
            ],
        ),
    ],
)
def test_a_data_file_that_becomes_a_folder_is_the_same_record(
    tmp_path,
    identity,
    warnings,
):
    rules = f"""
class Tracks(NodeManifest):
    label = "Track"
    identity = {identity}
    layout = any_of(File(), Folder("track.yaml"))

    def matches(self, ctx):
        return "surface" in ctx.data()
"""
    text = "id: track-otter-loop\nsurface: gravel\n"
    plan = planned(
        tmp_path,
        {"manifests/tracks.py": rules, "tracks/otter.yaml": text},
        {"manifests/tracks.py": rules, "tracks/otter/track.yaml": text},
    )

    assert plan.is_empty == (not warnings)
    assert listed(plan.warnings) == warnings


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (AGENCIES, BY_CODE),
        (AGENCIES, BY_FILE),
        (BY_FILE, AGENCIES),
    ],
    ids=["another field", "the path in place of a field", "a field in place of the path"],
)
def test_rules_that_give_unchanged_files_another_key_are_refused(
    tmp_path,
    before,
    after,
):
    """It is one error for all records, and nothing is said about the
    references to them."""
    plan = planned(
        tmp_path,
        RESERVES | {"manifests/agencies.py": before},
        RESERVES | {"manifests/agencies.py": after},
    )

    [error] = plan.errors
    assert (error.code, error.count, error.subject) == ("REIDENTIFICATION_UNSUPPORTED", 2, "agencies/fern.yaml")
    assert error.rule == "agencies.Agencies"
    assert "whatever other programs added to the old one would be lost" in error.detail
    assert not plan.ops


@pytest.mark.parametrize(
    "change",
    [
        {"manifests/agencies.py": BY_CODE},
        {"manifests/notes.py": NOTES.replace("PathIdentity()", 'FieldIdentity("id")')},
    ],
    ids=["the same keys from another field", "a manifest without records"],
)
def test_another_identity_that_changes_no_key_is_no_mistake(tmp_path, change):
    before = without(RESERVES, "agencies/", "refuges/") | {
        "agencies/fern.yaml": "id: agency-fern\ncode: agency-fern\n",
    }
    plan = planned(tmp_path, before, before | change)

    assert plan.is_empty and not plan.warnings


@pytest.mark.parametrize("backwards", [False, True], ids=["a part of now", "a part of before"])
def test_rules_that_take_the_key_from_a_part_that_only_one_side_reads_are_refused(
    tmp_path,
    backwards,
):
    by_name = """
class Walks(NodeManifest):
    label = "Walk"
    layout = Folder("walk.yaml")
    identity = FieldIdentity("name")
"""
    by_number = by_name.replace('"walk.yaml"', '"walk.yaml", Part("register.yaml")').replace('"name"', '"number"')
    files = without(RESERVES, "refuges/") | {
        "walks/otter/walk.yaml": "name: walk-otter\n",
        "walks/otter/register.yaml": "number: walk-17\n",
    }
    before, after = (by_number, by_name) if backwards else (by_name, by_number)
    plan = planned(tmp_path, files | {"manifests/refuges.py": before}, files | {"manifests/refuges.py": after})

    assert codes(plan)[0] == ("REIDENTIFICATION_UNSUPPORTED", "walks/otter")


@pytest.mark.parametrize(
    ("fern", "tamberly"),
    [
        ("agencies/north/fern.yaml", "agencies/north/tamberly.yaml"),
        ("agencies/tamberly.yaml", "agencies/fern.yaml"),
    ],
    ids=["to another folder", "each to the path of the other"],
)
def test_rules_that_give_other_keys_are_refused_when_the_files_move_too(
    tmp_path,
    fern,
    tamberly,
):
    moved = without(RESERVES, "agencies/") | {
        fern: RESERVES["agencies/fern.yaml"],
        tamberly: RESERVES["agencies/tamberly.yaml"],
    }
    [error] = planned(tmp_path, RESERVES, moved | {"manifests/agencies.py": BY_CODE}).errors

    assert error.code == "REIDENTIFICATION_UNSUPPORTED"
    assert {path for path, _ in error.places} == {fern, tamberly}


@pytest.mark.parametrize(
    "rules",
    [BY_FILE, BY_CODE.replace('label = "Agency"', 'labels = ("Agency", "Office")')],
    ids=["the path in place of a field", "another field and one more label"],
)
def test_rules_that_give_moved_files_another_key_are_refused(tmp_path, rules):
    """The id would be the key at the new path too, and the kind is the
    same."""
    after = {
        path.replace("agencies/", "agencies/north/"): text
        for path, text in RESERVES.items()
    }
    [error] = planned(tmp_path, RESERVES, after | {"manifests/agencies.py": rules}).errors

    assert (error.code, error.count) == ("REIDENTIFICATION_UNSUPPORTED", 2)


def test_a_path_that_was_a_key_is_refused_beside_an_edit_of_the_record_around(
    tmp_path,
):
    """It starts with the path of the refuge, and does not follow from it."""
    before = RESERVES | {"manifests/refuges.py": REFUGES.replace('FieldIdentity("id")', "PathIdentity()")}
    after = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\nname: Quillbrook\n"}

    assert codes(planned(tmp_path, before, after)) == [
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/quillbrook/tracks/otter"),
    ]


def test_a_record_without_a_key_under_the_new_rules_is_not_refused_too(
    tmp_path,
):
    before = RESERVES | {"agencies/fern.yaml": "id: agency-fern\n"}

    assert codes(planned(tmp_path, before, before | {"manifests/agencies.py": BY_CODE})) == [
        ("MISSING_IDENTITY_FIELD", "agencies/fern.yaml"),
        ("REIDENTIFICATION_UNSUPPORTED", TAMBERLY),
    ]


@pytest.mark.parametrize("part", ["", ', Part("signs.yaml")'], ids=["one file", "two files"])
@pytest.mark.parametrize("backwards", [False, True], ids=["a data file now", "a folder now"])
def test_a_layout_that_gives_an_unchanged_file_another_path_is_refused(
    tmp_path,
    backwards,
    part,
):
    """The path is the key, and no file moved."""
    a_folder, a_file = (
        {
            "manifests/tracks.py": f"""
class Tracks(NodeManifest):
    label = "Track"
    identity = PathIdentity()
    layout = {layout}

    def matches(self, ctx):
        return ctx.path.startswith("tracks/") and "signs" not in ctx.path
""",
            "tracks/heron/track.yaml": "length_km: 2\n",
            "tracks/heron/signs.yaml": "gate: teal\n",
        }
        for layout in (f'Folder("track.yaml"{part})', "File()")
    )
    before, after = (a_file, a_folder) if backwards else (a_folder, a_file)

    assert codes(planned(tmp_path, before, after))[0] == (
        "REIDENTIFICATION_UNSUPPORTED",
        "tracks/heron" if backwards else "tracks/heron/track.yaml",
    )


def test_nothing_is_said_about_the_references_that_refused_keys_break(
    tmp_path,
):
    """They are right as soon as the keys are the old ones. Another mistake is
    listed beside the refusal."""
    before = RESERVES | {"manifests/refuges.py": REFUGES.replace(', on_missing="defer"', "")}
    after = before | {"manifests/agencies.py": BY_CODE, FERNHOLLOW: "id: refuge-fernhollow\nmanager: agency-gone\n"}

    assert codes(planned(tmp_path, before, before | {"manifests/agencies.py": BY_CODE})) == [
        ("REIDENTIFICATION_UNSUPPORTED", "agencies/fern.yaml"),
    ]
    assert codes(planned(tmp_path, before, after)) == [
        ("DANGLING_REF", FERNHOLLOW),
        ("REIDENTIFICATION_UNSUPPORTED", "agencies/fern.yaml"),
    ]


def test_a_path_that_a_move_breaks_is_told_beside_a_refused_key(tmp_path):
    """The path is wrong under any key."""
    before = RESERVES | {
        "manifests/refuges.py": REFUGES.replace(', on_missing="defer"', ""),
        QUILLBROOK: f"id: refuge-quillbrook\nmanager: {TAMBERLY}\n",
    }
    after = without(before, TAMBERLY) | {
        "manifests/agencies.py": BY_CODE,
        "agencies/north/tamberly.yaml": before[TAMBERLY],
    }

    assert codes(planned(tmp_path, before, after)) == [
        ("DANGLING_REF", QUILLBROOK),
        ("REIDENTIFICATION_UNSUPPORTED", "agencies/fern.yaml"),
    ]


PLACES = """
class Refuges(NodeManifest):
    labels = ("Place", "Refuge")
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")
"""
ONE_MORE = """
class Reserves(NodeManifest):
    labels = ("Place", "Reserve")
    identity = FieldIdentity("code")

    def matches(self, ctx):
        return ctx.path.startswith("reserves/")
"""


@pytest.mark.parametrize(
    ("before", "after", "code"),
    [
        (PLACES, PLACES + ONE_MORE, "REIDENTIFICATION"),
        (PLACES + ONE_MORE, ONE_MORE, "REIDENTIFICATION"),
        (PLACES, ONE_MORE, "REIDENTIFICATION_UNSUPPORTED"),
    ],
    ids=["to a new kind", "to a kind of before", "and the one kind has another name"],
)
def test_a_record_that_moves_to_another_kind_gets_the_key_of_that_kind(
    tmp_path,
    before,
    after,
    code,
):
    """The kinds have a label in common."""
    record = "id: fern\ncode: m-1\n"
    plan = planned(
        tmp_path,
        {"manifests/places.py": before, "refuges/fern.yaml": record},
        {"manifests/places.py": after, "reserves/fern.yaml": record},
    )

    assert codes(plan) == [(code, "reserves/fern.yaml")]


NUMBERED = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))
    edges = [EdgeRule("gate", "HAS_GATE")]


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("number", within_parent=True)
    layout = Folder("track.yaml")


class Signs(NodeManifest):
    label = "Sign"
    identity = FieldIdentity("number", within_parent=True)

    def matches(self, ctx):
        return "/signs/" in ctx.path
"""
OF_A_CODE = NUMBERED.replace('FieldIdentity("id")', 'FieldIdentity("code")')
GATE = "refuges/marsh/tracks/loop/signs/gate.yaml"
LOOP = {"track.yaml": "number: 1\nplace: 9\n", "signs/gate.yaml": "number: 7\n"}
A_GATE: Files = {
    "manifests/refuges.py": NUMBERED,
    "refuges/marsh/refuge.yaml": "id: marsh\ncode: r-1\n",
    "refuges/fern/refuge.yaml": "id: fern\ncode: r-2\ngate: marsh/1/7\n",
    **{
        f"refuges/marsh/tracks/loop/{name}": text
        for name, text in LOOP.items()
    },
}


def test_the_records_in_one_with_a_refused_key_are_no_mistakes_of_their_own(
    tmp_path,
):
    """Their keys start with its key, and so does what the other refuge
    holds."""
    [error] = planned(tmp_path, A_GATE, A_GATE | {"manifests/refuges.py": OF_A_CODE}).errors

    assert (error.code, error.count, error.subject) == ("REIDENTIFICATION_UNSUPPORTED", 2, "refuges/fern")


@pytest.mark.parametrize(
    ("reference", "goes"),
    [
        ("marsh/1", {"refuges/marsh/tracks/loop/": "refuges/fern/tracks/loop/"}),
        ("refuges/marsh/contact.yaml", {"refuges/marsh/contact.yaml": ""}),
    ],
    ids=["the key of a track that moves", "a part that goes"],
)
def test_a_reference_that_no_key_makes_right_is_told_beside_a_refused_key(
    tmp_path,
    reference,
    goes,
):
    [(old, new)] = goes.items()
    before = A_GATE | {
        "refuges/marsh/contact.yaml": 'phone: "5550134"\n',
        "refuges/fern/refuge.yaml": f"id: fern\ncode: r-2\ngate: {reference}\n",
    }
    after = without(before, old) | {
        path.replace(old, new): text
        for path, text in before.items()
        if new and path.startswith(old)
    }

    assert codes(planned(tmp_path, before, after | {"manifests/refuges.py": OF_A_CODE})) == [
        ("DANGLING_REF", "refuges/fern/refuge.yaml"),
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/fern"),
    ]


def test_a_record_in_a_folder_that_the_rules_make_no_record_any_more_is_no_mistake(
    tmp_path,
):
    """The sign is in the refuge itself then, with a key that starts with that
    of the refuge."""
    of_folders = NUMBERED.replace(
        '''FieldIdentity("number", within_parent=True)
    layout = Folder("track.yaml")
''',
        '''PathIdentity()
    layout = Folder("track.yaml")

    def matches(self, ctx):
        return ctx.path.endswith(("/loop", "/track.yaml"))
''',
    )
    before = A_GATE | {
        "manifests/refuges.py": of_folders,
        "refuges/fern/refuge.yaml": "id: fern\ngate: refuges/marsh/tracks/loop/7\n",
    }
    after = before | {"manifests/refuges.py": of_folders.replace('Folder("track.yaml")', "File()")}

    assert codes(planned(tmp_path, before, after)) == [
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/marsh/tracks/loop/track.yaml"),
    ]


def test_another_number_by_the_rules_is_refused_with_the_key_that_it_starts_with(
    tmp_path,
):
    of_a_place = OF_A_CODE.replace('FieldIdentity("number"', 'FieldIdentity("place"', 1)

    assert codes(planned(tmp_path, A_GATE, A_GATE | {"manifests/refuges.py": of_a_place})) == [
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/fern"),
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/marsh/tracks/loop"),
    ]


@pytest.mark.parametrize("reference", ["marsh/1/7", GATE, "marsh/1"], ids=["a key", "a path", "the track"])
def test_nothing_is_said_about_a_reference_into_a_folder_that_waits(
    tmp_path,
    reference,
):
    """The track moved out of its refuge, so it has no key. The sign in it is
    where it was in its folder, and is not compiled."""
    before = A_GATE | {"refuges/fern/refuge.yaml": f"id: fern\ngate: {reference}\n"}
    after = without(before, "refuges/marsh/tracks/") | {
        f"tracks/loop/{name}": text
        for name, text in LOOP.items()
    }

    assert codes(planned(tmp_path, before, after)) == [("NEEDS_PARENT", "tracks/loop")]


def test_an_edited_key_beside_an_edit_of_the_manifests_is_a_warning(tmp_path):
    plan = planned(
        tmp_path,
        RESERVES,
        RESERVES | {
            "manifests/notes.py": NOTES + "\n# Notes of the wardens.\n",
            "agencies/fern.yaml": "id: agency-fernhollow\n",
        },
    )

    assert codes(plan) == [("REIDENTIFICATION", "agencies/fern.yaml")]
    assert plan.ops


def test_a_moved_record_with_its_path_as_its_key_is_a_warning_under_other_rules_too(
    tmp_path,
):
    before = RESERVES | {NOTE: "text: The reeds are back\n"}
    after = without(before, NOTE) | {
        "manifests/notes.py": NOTES + "\n# Notes of the wardens.\n",
        "notes/marsh.yaml": before[NOTE],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "notes/marsh.yaml")]


def test_a_moved_record_that_had_its_path_as_its_key_and_has_a_field_is_a_warning_under_other_rules_too(
    tmp_path,
):
    before = RESERVES | {"notes/dale.yaml": "id: agency-dale\n"}
    after = without(before, "notes/dale.yaml") | {
        "manifests/notes.py": NOTES + "\n# Notes of the wardens.\n",
        "agencies/dale.yaml": before["notes/dale.yaml"],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "agencies/dale.yaml")]


def test_a_record_that_moves_to_another_kind_is_a_warning_under_other_rules_too(
    tmp_path,
):
    """The move gave it the other key, whatever changed in the manifests."""
    after = without(RESERVES, "agencies/fern.yaml") | {
        "manifests/notes.py": NOTES + "\n# Notes of the wardens.\n",
        "notes/fern.yaml": RESERVES["agencies/fern.yaml"],
    }

    assert codes(planned(tmp_path, RESERVES, after)) == [("REIDENTIFICATION", "notes/fern.yaml")]


def test_a_numbered_record_in_another_one_is_a_warning_under_other_rules_too(
    tmp_path,
):
    """Its key would have started with that of the other refuge."""
    before = without(A_GATE, "refuges/marsh/tracks/") | {
        "refuges/fern/refuge.yaml": "id: fern\n",
        "refuges/marsh/tracks/loop/track.yaml": "id: track-loop\nnumber: 1\n",
    }
    after = without(before, "refuges/marsh/tracks/") | {
        "manifests/refuges.py": NUMBERED.replace('FieldIdentity("number", within_parent=True)', 'FieldIdentity("id")'),
        "refuges/fern/tracks/loop/track.yaml": before["refuges/marsh/tracks/loop/track.yaml"],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "refuges/fern/tracks/loop")]


# --- records in one with another key ------------------------------------------

OF_A_PLACE = NUMBERED.replace('FieldIdentity("number"', 'FieldIdentity("place"', 1)
TRACKS_BY_ID = NUMBERED.replace('FieldIdentity("number", within_parent=True)', 'FieldIdentity("id")')
REFUGES_IN_FILES = TRACKS_BY_ID.replace(
    '''    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))
''',
    '''    def matches(self, ctx):
        return ctx.path.endswith("/refuge.yaml")

''',
)
MARSH_LOOP = "refuges/marsh/tracks/loop/track.yaml"


def test_an_edited_key_in_a_record_with_a_refused_one_is_told(tmp_path):
    """The reference to it is wrong under the old rules too."""
    before = {
        "manifests/refuges.py": TRACKS_BY_ID,
        "refuges/marsh/refuge.yaml": "id: marsh\ncode: r-1\n",
        "refuges/fern/refuge.yaml": "id: fern\ncode: r-2\ngate: otter\n",
        MARSH_LOOP: "id: otter\n",
    }
    after = before | {
        "manifests/refuges.py": TRACKS_BY_ID.replace('FieldIdentity("id")', 'FieldIdentity("code")', 1),
        MARSH_LOOP: "id: heron\n",
    }

    assert codes(planned(tmp_path, before, after)) == [
        ("DANGLING_REF", "refuges/fern/refuge.yaml"),
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/fern"),
    ]


def test_an_id_that_starts_with_that_of_the_record_around_is_refused_like_any_other(
    tmp_path,
):
    """That one gets another id by an edit, and the manifests take the key of
    the track from another field."""
    before = {
        "manifests/refuges.py": TRACKS_BY_ID,
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        MARSH_LOOP: "id: marsh/loop\ncode: t-1\n",
    }
    after = before | {
        "manifests/refuges.py": NUMBERED.replace('FieldIdentity("number", within_parent=True)', 'FieldIdentity("code")'),
        "refuges/marsh/refuge.yaml": "id: reed\n",
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION_UNSUPPORTED", "refuges/marsh/tracks/loop")]


@pytest.mark.parametrize("rules", [TRACKS_BY_ID, REFUGES_IN_FILES], ids=["a folder", "a data file now"])
def test_a_numbered_record_that_leaves_its_refuge_is_a_warning_under_other_rules_too(
    tmp_path,
    rules,
):
    """The rules of before would give it no key there."""
    before = without(A_GATE, "refuges/") | {
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        MARSH_LOOP: "id: track-loop\nnumber: 1\n",
    }
    after = without(before, "refuges/marsh/tracks/") | {
        "manifests/refuges.py": rules,
        "tracks/loop/track.yaml": before[MARSH_LOOP],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "tracks/loop")]


def test_another_number_by_the_rules_is_refused_in_a_refuge_that_keeps_its_key(
    tmp_path,
):
    assert codes(planned(tmp_path, A_GATE, A_GATE | {"manifests/refuges.py": OF_A_PLACE})) == [
        ("REIDENTIFICATION_UNSUPPORTED", "refuges/marsh/tracks/loop"),
    ]


def test_another_number_by_the_rules_is_refused_where_the_key_of_the_refuge_goes(
    tmp_path,
):
    """The refuge at the old place says more of what the first one said."""
    before = {
        "manifests/refuges.py": NUMBERED,
        "refuges/marsh/refuge.yaml": "id: marsh\nname: Marsh\nopened: 1987\n",
        MARSH_LOOP: LOOP["track.yaml"],
    }
    after = {
        "manifests/refuges.py": OF_A_PLACE,
        "refuges/marsh/refuge.yaml": "id: reed\nname: Marsh\nopened: 1987\n",
        "refuges/fern/refuge.yaml": "id: marsh\n",
        "refuges/fern/tracks/loop/track.yaml": LOOP["track.yaml"],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION_UNSUPPORTED", "refuges/fern/tracks/loop")]


@pytest.mark.parametrize(
    ("rules", "marsh", "around", "refused"),
    [
        (OF_A_PLACE.replace('FieldIdentity("id")', 'FieldIdentity("code")'), "id: marsh\n", "fern", ["refuges/fern"]),
        (OF_A_PLACE, "id: reed\n", "marsh", []),
    ],
    ids=["in another refuge", "in a refuge with another id"],
)
def test_another_number_by_the_rules_is_replaced_where_the_start_is_another_one(
    tmp_path,
    rules,
    marsh,
    around,
    refused,
):
    before = A_GATE | {"refuges/fern/refuge.yaml": "id: fern\ncode: r-2\n"}
    after = without(before, "refuges/marsh/") | {
        "manifests/refuges.py": rules,
        "refuges/marsh/refuge.yaml": f"{marsh}code: r-1\n",
        **{
            f"refuges/{around}/tracks/loop/{name}": text
            for name, text in LOOP.items()
        },
    }

    assert [
        error.subject
        for error in planned(tmp_path, before, after).errors
    ] == refused


@pytest.mark.parametrize(
    ("sign", "found"),
    [
        ("number: 7\n", ("REIDENTIFICATION_UNSUPPORTED", GATE)),
        ("number: 7\nname: Gate\n", ("DANGLING_REF", "refuges/fern/refuge.yaml")),
    ],
    ids=["the same file", "an edited one"],
)
def test_a_number_that_starts_with_another_key_by_the_rules_alone_is_refused(
    tmp_path,
    sign,
    found,
):
    """The manifests make a file of the folder of the track, so the sign in it
    lies in the refuge itself. The track keeps its key. An edited sign is
    replaced, and the reference to it leads to nothing."""
    of_folders = NUMBERED.replace(
        '''FieldIdentity("number", within_parent=True)
    layout = Folder("track.yaml")
''',
        '''FieldIdentity("id")
    layout = Folder("track.yaml")

    def matches(self, ctx):
        return ctx.path.endswith(("/loop", "/track.yaml"))
''',
    )
    before = A_GATE | {
        "manifests/refuges.py": of_folders,
        "refuges/fern/refuge.yaml": "id: fern\ngate: track-loop/7\n",
        MARSH_LOOP: "id: track-loop\n",
    }
    after = before | {"manifests/refuges.py": of_folders.replace('Folder("track.yaml")', "File()"), GATE: sign}

    assert codes(planned(tmp_path, before, after)) == [found]


def test_a_record_with_a_new_one_around_it_is_a_warning_under_other_rules_too(
    tmp_path,
):
    """The new refuge lies between the sign and the refuge that it was in."""
    before = {
        "manifests/refuges.py": NUMBERED,
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        "refuges/marsh/north/signs/gate.yaml": "number: 7\n",
    }
    after = before | {
        "manifests/refuges.py": NUMBERED + "\n# Since May.\n",
        "refuges/marsh/north/refuge.yaml": "id: north\n",
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "refuges/marsh/north/signs/gate.yaml")]


def test_a_track_that_gets_a_number_in_place_of_its_id_is_a_warning(tmp_path):
    before = without(A_GATE, "refuges/") | {
        "manifests/refuges.py": TRACKS_BY_ID,
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        MARSH_LOOP: "id: track-loop\n",
    }
    after = before | {"manifests/refuges.py": NUMBERED, MARSH_LOOP: "id: track-loop\nnumber: 1\n"}

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION", "refuges/marsh/tracks/loop")]


@pytest.mark.parametrize("backwards", [False, True], ids=["numbers now", "paths now"])
def test_paths_and_numbers_that_take_the_place_of_each_other_are_one_warning(
    tmp_path,
    backwards,
):
    by_number = NUMBERED.replace('FieldIdentity("id")', "PathIdentity()")
    by_path = by_number.replace('FieldIdentity("number", within_parent=True)', "PathIdentity()")
    paths, numbers = (
        {
            "manifests/refuges.py": rules,
            "refuges/marsh/refuge.yaml": "name: Marsh\n",
            "refuges/marsh/tracks/heron/track.yaml": f"{heron}name: Heron\n",
            "refuges/marsh/tracks/otter/track.yaml": f"{otter}name: Otter\n",
        }
        for rules, heron, otter in ((by_path, "", ""), (by_number, "number: 1\n", "number: 2\n"))
    )
    [warning] = planned(tmp_path, *((numbers, paths) if backwards else (paths, numbers))).warnings

    assert (warning.code, warning.count) == ("REIDENTIFICATION", 2)


def test_tracks_that_get_other_numbers_in_two_refuges_are_two_warnings(
    tmp_path,
):
    before = without(A_GATE, "refuges/") | {
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        "refuges/fern/refuge.yaml": "id: fern\n",
        "refuges/reed/refuge.yaml": "id: reed\n",
        "refuges/marsh/tracks/heron/track.yaml": "number: 1\nname: Heron\n",
        "refuges/marsh/tracks/otter/track.yaml": "number: 2\nname: Otter\n",
    }
    after = without(before, "refuges/marsh/tracks/") | {
        "refuges/fern/tracks/heron/track.yaml": "number: 3\nname: Heron\n",
        "refuges/reed/tracks/otter/track.yaml": "number: 4\nname: Otter\n",
    }

    assert codes(planned(tmp_path, before, after)) == [
        ("REIDENTIFICATION", "refuges/fern/tracks/heron"),
        ("REIDENTIFICATION", "refuges/reed/tracks/otter"),
    ]


def test_a_path_to_a_record_that_is_gone_is_not_told_with_the_one_that_has_its_number(
    tmp_path,
):
    tracks = "refuges/marsh/tracks"
    before = without(A_GATE, "refuges/") | {
        "manifests/notes.py": NOTES,
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        f"{tracks}/heron/track.yaml": "number: 1\nname: Heron\n",
        f"{tracks}/otter/track.yaml": "number: 2\nname: Otter\n",
        NOTE: f"track: {tracks}/heron/track.yaml\n",
    }
    after = without(before, f"{tracks}/heron/") | {f"{tracks}/otter/track.yaml": "number: 1\nname: Otter\n"}
    [warning] = [
        warning
        for warning in planned(tmp_path, before, after).warnings
        if warning.code == "BROKEN_PATH"
    ]

    assert warning.detail.endswith("the record that had it, marsh/1, is gone")


@pytest.mark.parametrize(
    "gone",
    [GATE, "refuges/marsh/tracks/", "refuges/marsh/"],
    ids=["the sign", "the track around it too", "the refuge too"],
)
def test_a_reference_to_a_record_that_is_gone_from_its_refuge_is_an_error(
    tmp_path,
    gone,
):
    assert codes(planned(tmp_path, A_GATE, without(A_GATE, gone))) == [("DANGLING_REF", "refuges/fern/refuge.yaml")]


def test_a_reference_that_starts_with_the_old_key_of_a_refuge_is_an_error(
    tmp_path,
):
    [error] = planned(tmp_path, A_GATE, A_GATE | {"refuges/marsh/refuge.yaml": "id: reed\n"}).errors

    assert error.code == "DANGLING_REF"
    assert error.detail.endswith("the record that had it has the key reed/1/7 now")


def test_nothing_is_said_about_a_record_in_a_folder_that_becomes_one_without_a_key(
    tmp_path,
):
    """The sign stays where it is, and is not compiled until the refuge around
    it has an id. PyYAML writes such a letter by its number."""
    before = {
        "manifests/refuges.py": TRACKS_BY_ID,
        "refuges/fern/refuge.yaml": "id: fern\ngate: gate-é\n",
        "refuges/marsh/signs/gate.yaml": 'id: "gate-\\xE9"\n',
    }
    after = before | {"refuges/marsh/refuge.yaml": "name: Marsh\n"}

    assert codes(planned(tmp_path, before, after)) == [("MISSING_IDENTITY_FIELD", "refuges/marsh/refuge.yaml")]


def test_a_reference_to_a_record_beside_a_folder_without_a_key_is_an_error(
    tmp_path,
):
    before = {
        "manifests/refuges.py": NUMBERED,
        "refuges/fern/refuge.yaml": "id: fern\ngate: marsh-north\n",
        "refuges/marsh/refuge.yaml": "id: marsh\n",
        "refuges/marsh-north/refuge.yaml": "id: marsh-north\n",
    }
    after = without(before, "refuges/marsh-north/") | {"refuges/marsh/refuge.yaml": "name: Marsh\n"}

    assert codes(planned(tmp_path, before, after)) == [
        ("DANGLING_REF", "refuges/fern/refuge.yaml"),
        ("MISSING_IDENTITY_FIELD", "refuges/marsh/refuge.yaml"),
    ]


def test_nothing_is_said_about_a_sign_that_waits_when_another_refuge_has_the_id_of_its_own(
    tmp_path,
):
    """The track around the refuge moved out of its own refuge, and waits
    with all that lies in it."""
    loop = {
        "track.yaml": "number: 1\n",
        "north/refuge.yaml": "id: north\nname: North\n",
        "north/signs/gate.yaml": "number: 7\n",
    }
    before, after = (
        {
            "manifests/refuges.py": NUMBERED,
            "refuges/marsh/refuge.yaml": "id: marsh\n",
            "refuges/reed/refuge.yaml": "id: reed\ngate: north/7\n",
            "refuges/otter/refuge.yaml": f"id: {otter}\nname: Otter\nopened: 1987\n",
            **{
                f"{folder}/{name}": text
                for name, text in loop.items()
            },
        }
        for folder, otter in (("refuges/marsh/tracks/loop", "otter"), ("tracks/loop", "north"))
    )

    assert codes(planned(tmp_path, before, after)) == [("NEEDS_PARENT", "tracks/loop")]


def test_a_track_that_stays_when_its_refuge_with_a_refused_key_moves_is_told(
    tmp_path,
):
    """Another refuge takes the folder, so the reference is wrong under the
    old rules too."""
    before = {
        "manifests/refuges.py": NUMBERED,
        "refuges/fern/refuge.yaml": "id: fern\ncode: r-2\ngate: marsh/1\n",
        "refuges/marsh/refuge.yaml": "id: marsh\ncode: r-1\n",
        MARSH_LOOP: "number: 1\n",
    }
    after = before | {
        "manifests/refuges.py": OF_A_CODE,
        "refuges/north/refuge.yaml": before["refuges/marsh/refuge.yaml"],
        "refuges/marsh/refuge.yaml": "id: reed\ncode: r-3\n",
    }

    assert ("DANGLING_REF", "refuges/fern/refuge.yaml") in codes(planned(tmp_path, before, after))


def test_nothing_is_said_about_a_track_in_a_refuge_with_a_refused_key_that_moves_up(
    tmp_path,
):
    """The marker goes to the folder around, and the track stays where it
    is."""
    before = {
        "manifests/refuges.py": NUMBERED,
        "fern/refuge.yaml": "id: fern\ncode: r-2\ngate: marsh/1\n",
        "refuges/marsh/refuge.yaml": "id: marsh\ncode: r-1\n",
        MARSH_LOOP: "number: 1\n",
    }
    after = without(before, "refuges/marsh/refuge.yaml") | {
        "manifests/refuges.py": OF_A_CODE,
        "refuges/refuge.yaml": before["refuges/marsh/refuge.yaml"],
    }

    assert codes(planned(tmp_path, before, after)) == [("REIDENTIFICATION_UNSUPPORTED", "fern")]


# --- records under another parent ---------------------------------------------

TWO_REFUGES = RESERVES | {FERNHOLLOW: "id: refuge-fernhollow\n"}


@pytest.mark.parametrize(
    ("moved", "message"),
    [
        (
            "refuges/fernhollow/tracks/otter",
            "was under refuge-quillbrook and is under refuge-fernhollow",
        ),
        ("tracks/otter", "was under refuge-quillbrook and has no parent now"),
    ],
)
def test_a_record_that_moves_to_another_parent_is_a_warning(
    tmp_path,
    moved,
    message,
):
    after = without(TWO_REFUGES, OTTER) | {f"{moved}/track.yaml": TWO_REFUGES[OTTER]}
    plan = planned(tmp_path, TWO_REFUGES, after)

    assert listed(plan.warnings) == [f"PARENT_CHANGED {moved}: {message}"]
    assert DeleteEdge("refuge-quillbrook", "HAS_TRACK", "track-otter-loop") in plan.ops


def test_the_records_that_change_from_one_parent_to_another_are_one_warning(
    tmp_path,
):
    """A marker that is gone is the usual reason."""
    before = RESERVES | {
        "refuges/quillbrook/tracks/heron/track.yaml": "id: track-heron-spur\n",
        QUILLBROOK: "id: refuge-quillbrook\n",
    }
    [warning] = planned(tmp_path, before, without(before, QUILLBROOK)).warnings

    assert (warning.code, warning.count) == ("PARENT_CHANGED", 2)


def test_a_parent_that_moves_or_gets_another_key_is_the_same_parent(tmp_path):
    before = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n"}
    renamed = before | {QUILLBROOK: "id: refuge-quillbrook-marsh\n"}
    moved = {
        path.replace("refuges/", "reserves/"): text
        for path, text in renamed.items()
    }

    assert [
        entry.code
        for entry in planned(tmp_path, before, renamed).warnings
    ] == ["REIDENTIFICATION"]
    edited = moved | {"reserves/quillbrook/refuge.yaml": "id: refuge-quillbrook-marsh\nname: Marsh\n"}

    assert not planned(tmp_path, renamed, moved).warnings
    assert not planned(tmp_path, renamed, edited).warnings


def test_a_folder_that_gave_no_relationship_can_change(tmp_path):
    rules = REFUGES.replace('parent_edges = [ParentEdge("HAS_TRACK", start="parent")]', "parent_edges = []") + """

class Graph(GraphRules):
    nesting = "ignore"
"""
    before = TWO_REFUGES | {"manifests/refuges.py": rules}
    after = without(before, OTTER) | {"refuges/fernhollow/tracks/otter/track.yaml": before[OTTER]}
    plan = planned(tmp_path, before, after)

    assert plan.is_empty and not plan.warnings


def test_a_record_whose_folder_becomes_that_of_another_record_is_a_warning(
    tmp_path,
):
    """The marker of another refuge moved over the marker of this one, so the
    path of the folder is the same and its record is another one."""
    after = without(TWO_REFUGES, "refuges/fernhollow/") | {QUILLBROOK: TWO_REFUGES[FERNHOLLOW]}

    assert listed(planned(tmp_path, TWO_REFUGES, after).warnings) == [
        "PARENT_CHANGED refuges/quillbrook/tracks/otter: was under refuge-quillbrook and is under "
        "refuge-fernhollow"
    ]


# --- values of several types --------------------------------------------------


def with_areas(*areas: str) -> Files:
    return RESERVES | {
        f"agencies/{number}.yaml": f"id: agency-{number}\narea: {area}\n"
        for number, area in enumerate(areas)
    }


def test_a_value_of_a_rarer_type_is_a_warning_when_the_plan_brings_it(
    tmp_path,
):
    before = with_areas("12", "14.5", "10")
    after = with_areas("12", "14.5", '"10 ha"')

    assert listed(planned(tmp_path, before, after).warnings) == [
        "MIXED_TYPES agencies/2.yaml: the property area of the Agency nodes has values of several types: "
        "number on 2, text on 1"
    ]
    assert not planned(tmp_path, after, after | {NOTE: "text: The reeds are back\n"}).warnings
    assert not planned(tmp_path, after, with_areas("13", "14.5", '"10 ha"')).warnings


def test_a_refused_plan_has_no_warning_about_types(tmp_path):
    """It changes no node."""
    before = RESERVES | {
        f"agencies/{number}.yaml": f"id: agency-{number}\ncode: b-{number}\narea: {area}\n"
        for number, area in enumerate(("2", '"3"'))
    }
    plan = planned(tmp_path, before, before | {"manifests/agencies.py": BY_CODE})

    assert codes(plan) == [("REIDENTIFICATION_UNSUPPORTED", "agencies/0.yaml")]


def test_a_date_as_text_comes_with_the_ways_to_write_a_date(tmp_path):
    files = with_areas("1987-05-02", "1987-05-03") | {
        "agencies/2.json": '{"id": "agency-2", "area": "1987-05-04"}',
    }
    [warning] = planned(tmp_path, None, files).warnings

    assert warning.detail.endswith(
        "date on 2, text on 1; YAML has a date or a time without quotes, and `project` can make one of the text of a "
        "JSON file"
    )


def test_two_types_that_are_as_frequent_are_a_warning_for_both(tmp_path):
    [warning] = planned(tmp_path, None, with_areas("12", '"10 ha"')).warnings

    assert (warning.count, warning.detail.partition(": ")[2]) == (2, "number on 1, text on 1")


def test_the_values_of_one_property_of_a_relationship_are_compared_too(
    tmp_path,
):
    rules = AGENCIES + """
    edges = [EdgeRule("partners", "WORKS_WITH", key_from="agency", props_from=("since",))]
"""
    before, after = (
        with_areas("1", "2") | {
            "manifests/agencies.py": rules,
            "agencies/a.yaml": f"id: agency-a\npartners: [{{agency: agency-1, since: {since}}}]\n",
            "agencies/c.yaml": "id: agency-c\npartners: [{agency: agency-0, since: 1987}]\n",
            "agencies/b.yaml": "id: agency-b\npartners: [{agency: agency-0, since: 2001}]\n",
        }
        for since in ("1999", "'spring 1999'")
    )

    assert not planned(tmp_path, None, before).warnings
    assert listed(planned(tmp_path, before, after).warnings) == [
        "MIXED_TYPES agencies/a.yaml: the property since of the WORKS_WITH relationships has values of several "
        "types: number on 2, text on 1"
    ]
    assert not planned(tmp_path, after, after | {NOTE: "text: The reeds are back\n"}).warnings


def test_a_list_is_of_another_type_than_a_list_of_other_values(tmp_path):
    [warning] = planned(tmp_path, None, with_areas("[12, 14]", "[13]", '["marsh"]', "[1.5]")).warnings

    assert warning.detail.endswith("several types: list of number on 3, list of text on 1")


def test_a_node_that_gets_a_label_is_compared_with_those_that_have_it(
    tmp_path,
):
    listed_too = AGENCIES + """
class Listed(NodeManifest):
    label = "Listed"

    def matches(self, ctx):
        return ctx.path in (NAMES)
"""
    before, after = (
        with_areas("12", "14", '"10 ha"') | {"manifests/agencies.py": listed_too.replace("NAMES", names)}
        for names in ('"agencies/0.yaml", "agencies/1.yaml"', '"agencies/0.yaml", "agencies/1.yaml", "agencies/2.yaml"')
    )
    plan = planned(tmp_path, before, after)

    assert plan.ops == (AddLabel("agency-2", "Listed"),)
    assert listed(plan.warnings) == [
        "MIXED_TYPES agencies/2.yaml: the property area of the Agency nodes has values of several types: "
        "number on 2, text on 1"
    ]


def test_the_types_of_values_are_compared_within_nodes_of_one_kind(tmp_path):
    """Nodes are of one kind when their manifests with an identity declare the
    same labels."""
    after = with_areas("12", "14") | {NOTE: "area: marsh\n"}

    assert not planned(tmp_path, None, after).warnings


@pytest.mark.parametrize("path", ["agencies/0.yaml", "agencies/1.yaml"])
def test_a_manifest_that_adds_a_label_to_some_nodes_makes_no_kind_of_them(
    tmp_path,
    path,
):
    listed_too = f"""
class Listed(NodeManifest):
    label = "Listed"

    def matches(self, ctx):
        return ctx.path == "{path}"
"""
    files = with_areas("12", '"10 ha"')
    files["manifests/agencies.py"] += listed_too

    [warning] = planned(tmp_path, None, files).warnings

    assert (warning.count, warning.detail) == (
        2,
        "the property area of the Agency nodes has values of several types: number on 1, text on 1",
    )


def test_a_plan_does_not_depend_on_what_a_compiler_saw_before(tmp_path):
    repo, old, new = graph_repo(
        tmp_path / "data",
        with_imports(without(RESERVES, OTTER)),
        parent_files=with_imports(RESERVES),
    )
    compiler = Compiler(repo)
    compiler.plan(None, new)
    compiler.plan(new, old)

    assert compiler.plan(old, new) == Compiler(repo).plan(old, new)


def test_two_manifests_that_project_a_record_name_a_lost_path_once(tmp_path):
    closed = """
class Closed(NodeManifest):
    label = "Closed"

    def matches(self, ctx):
        return ctx.path.startswith("notes/")

    def project(self, ctx, node):
        super().project(ctx, node)
"""
    projected = f"{NOTES}\n    def project(self, ctx, node):\n        super().project(ctx, node)\n"
    rules = {
        "manifests/agencies.py": AGENCIES,
        "manifests/closed.py": closed,
        "manifests/notes.py": projected,
    }
    before = rules | {NOTE: "author: agencies/fern.yaml\n", "agencies/fern.yaml": "id: agency-fern\n"}
    after = without(before, "agencies/") | {"agencies/north/fern.yaml": "id: agency-fern\n"}
    [warning] = planned(tmp_path, before, after).warnings

    assert (warning.code, warning.count) == ("BROKEN_PATH", 1)
