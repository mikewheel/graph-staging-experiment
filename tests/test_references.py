"""References by key and by path: which record each leads to, in one commit and
from one commit to the next."""

from __future__ import annotations

import pytest

from graphstage.compiler import Compiled
from graphstage.plan import Plan
from tests.support.commits import Files, compiled, listed, planned, without

pytestmark = pytest.mark.compiler

"""
Refuges and tracks are folders, regions and people are files. The path of a
region is its key, and the others have an id.
"""
RULES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))
    edges = [
        EdgeRule("region", "IN_REGION", target=Label("Region")),
        EdgeRule("near", "NEAR"),
        EdgeRule("supplier", "SUPPLIES", incoming=True),
        EdgeRule("managers", "MANAGED_BY", key_from="who", props_from=("role",)),
        EdgeRule("links", type_from="type", key_from="to"),
        EdgeRule("planned", "PLANNED", target=Label("Track"), on_missing="defer"),
    ]


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("people/")


class Regions(NodeManifest):
    label = "Region"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("regions/")


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    layout = any_of(File(), Folder("track.yaml"))
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]

    def matches(self, ctx):
        return "tracks/" in ctx.path
"""
MARSH = "refuges/marsh"
ANA = "people/ana.yaml"
HARBOR = "regions/harbor.yaml"
NOTE = "refuges/note/refuge.yaml"  # the record that refers to the others
RECORDS: Files = {
    "manifests/reserves.py": RULES,
    f"{MARSH}/refuge.yaml": "id: refuge-marsh\n",
    f"{MARSH}/contact.yaml": "phone: '555'\n",
    f"{MARSH}/history.yaml": "founded: 1987\n",
    ANA: "id: person-ana\n",
    HARBOR: "name: Harbor\n",
    NOTE: "id: refuge-note\n",
}


def with_note(fields: str, **files: str) -> Files:
    """The records, with these fields in the one that refers to others."""
    return RECORDS | {NOTE: f"id: refuge-note\n{fields}\n"} | files


def of_the_note(found: Compiled) -> dict[tuple[str, str, str], dict]:
    return {
        edge: dict(props)
        for edge, props in found.graph.edges.items()
        if "refuge-note" in (edge[0], edge[2])
    }


# --- which record a reference leads to ----------------------------------------


@pytest.mark.parametrize(
    ("reference", "key"),
    [
        ("person-ana", "person-ana"),
        (ANA, "person-ana"),
        ("refuge-marsh", "refuge-marsh"),
        (MARSH, "refuge-marsh"),
        (f"{MARSH}/refuge.yaml", "refuge-marsh"),
        (f"{MARSH}/contact.yaml", "refuge-marsh"),
        (HARBOR, HARBOR),
    ],
    ids=["an id", "a file", "the id of a folder", "a folder", "its marker", "a part of it", "a path that is a key"],
)
def test_each_form_of_a_rule_takes_the_key_and_the_path_of_a_record(
    tmp_path,
    reference,
    key,
):
    fields = f"""\
near: {reference}
supplier: [{reference}]
managers: [{{who: {reference}, role: warden}}]
links: {{type: LINKS_TO, to: {reference}}}"""
    found = compiled(tmp_path, with_note(fields))

    assert listed(found.errors) == []
    assert of_the_note(found) == {
        ("refuge-note", "NEAR", key): {},
        (key, "SUPPLIES", "refuge-note"): {},
        ("refuge-note", "MANAGED_BY", key): {"role": "warden"},
        ("refuge-note", "LINKS_TO", key): {},
    }


@pytest.mark.parametrize("reference", ["person-ana", ANA])
def test_the_field_of_a_reference_is_a_property_as_it_is_written(
    tmp_path,
    reference,
):
    found = compiled(tmp_path, with_note(f"near: {reference}"))

    assert found.graph.nodes["refuge-note"].props == {"id": "refuge-note", "near": reference}


@pytest.mark.parametrize("reference", ["person-ana", ANA])
def test_node_refer_takes_the_key_and_the_path_of_a_record(
    tmp_path,
    reference,
):
    project = f"""

    def project(self, ctx, node):
        super().project(ctx, node)

        if node.refer("KNOWS", "{reference}", props={{"since": 2019}}) is not None:
            raise ValueError
"""
    rules = RULES.replace('        EdgeRule("planned"', '        EdgeRule("plans"').replace(
        "\n\nclass People", f"{project}\n\nclass People", 1
    )
    found = compiled(tmp_path, without(RECORDS, MARSH) | {"manifests/reserves.py": rules})

    assert listed(found.errors) == []
    assert of_the_note(found) == {("refuge-note", "KNOWS", "person-ana"): {"since": 2019}}


@pytest.mark.parametrize("reference", [ANA, "person-ana"])
def test_the_target_of_a_rule_holds_for_both_forms(tmp_path, reference):
    [error] = compiled(tmp_path, with_note(f"region: {reference}")).errors

    assert (error.code, error.detail) == (
        "DANGLING_REF",
        f"region: {reference} is no Region; its labels are Person",
    )


# --- one record, named twice --------------------------------------------------


def test_a_text_that_is_the_key_of_one_record_and_the_path_of_another_is_refused(
    tmp_path,
):
    twin = "people/twin.yaml"
    files = with_note(f"near: [{ANA}, {twin}]") | {twin: f"id: {ANA}\n"}
    found = compiled(tmp_path, files)

    assert listed(found.errors) == [
        f"AMBIGUOUS_REF {NOTE}: near[0]: {ANA} is the key of the record at {twin} and the path of the record "
        f"person-ana; write {twin} for the first, or person-ana for the second"
    ]
    assert not compiled(tmp_path, files | {NOTE: "id: refuge-note\nnear: [person-ana]\n"}).errors


@pytest.mark.parametrize(
    ("names", "advice"),
    [
        (
            ("people/1/person.yaml", "people/2/person.yaml"),
            "write people/1/person.yaml for the first, or people/2/person.yaml for the second",
        ),
        (("people/1.yaml", "people/2.yaml"), "give one of them another key"),
    ],
    ids=["folders", "files"],
)
def test_the_advice_for_an_ambiguous_text_is_no_ambiguous_one(
    tmp_path,
    names,
    advice,
):
    """Each of the two records has the path of the other one as its key, as
    numbered ones can whose folders have the numbers of before."""
    rules = RULES.replace(
        'label = "Person"\n',
        'label = "Person"\n    layout = any_of(File(), Folder("person.yaml"))\n',
    )
    first, second = (
        name.removesuffix("/person.yaml")
        for name in names
    )
    files = with_note(f"near: {second}") | {
        "manifests/reserves.py": rules,
        names[0]: f"id: {second}\n",
        names[1]: f"id: {first}\n",
    }
    [error] = compiled(tmp_path, files).errors

    assert (error.code, error.detail) == (
        "AMBIGUOUS_REF",
        f"near: {second} is the key of the record at {first} and the path of the record {first}; {advice}",
    )


@pytest.mark.parametrize(
    ("fields", "place", "first"),
    [
        (f"near: [person-ana, {ANA}]", "near[1]", "near[0]"),
        (f"near: [{MARSH}, {MARSH}/refuge.yaml]", "near[1]", "near[0]"),
        (f"managers: [{{who: {ANA}, role: warden}}, {{who: person-ana}}]", "managers[1]", "managers[0]"),
    ],
    ids=["a key and a path", "a folder and its marker", "entries"],
)
def test_one_record_under_two_names_in_one_field_is_an_error(
    tmp_path,
    fields,
    place,
    first,
):
    """As two entries with one text are. Joined, they would be one
    relationship where the file states two."""
    found = compiled(tmp_path, with_note(fields))
    [error] = found.errors

    assert (error.code, error.file, error.place) == ("EDGE_CONFLICT", NOTE, place)
    assert f"gives the relationship that {first} gives, because " in error.detail
    assert error.detail.endswith(" are one record; write it once")
    assert of_the_note(found) == {}


def test_two_fields_can_give_one_relationship(tmp_path):
    fields = f"managers: {{who: {ANA}, role: warden}}\nlinks: {{type: MANAGED_BY, to: person-ana}}"
    found = compiled(tmp_path, with_note(fields))

    assert listed(found.errors) == []
    assert of_the_note(found) == {("refuge-note", "MANAGED_BY", "person-ana"): {"role": "warden"}}


# --- references that lead to no record ----------------------------------------


@pytest.mark.parametrize(
    ("written", "message"),
    [
        (f"./{ANA}", f"write {ANA}, the whole path from the root of the repository"),
        (f"/{ANA}", f"write {ANA}, the whole path from the root of the repository"),
        ("people/ana", f"write {ANA}, the whole path from the root of the repository"),
        (f"{MARSH}/", f"write {MARSH}, the whole path from the root of the repository"),
        ("../marsh", f"write {MARSH}, the whole path from the root of the repository"),
        ("../marsh/refuge.yaml", f"write {MARSH}/refuge.yaml, the whole path from the root of the repository"),
        ("people/anna.yaml", f"{ANA} is close"),
        ("people/ana.yml", f"{ANA} is close"),
        ("refuge/marsh", f"{MARSH} is close"),
        ("person-anna", "person-ana is close"),
        (f"{MARSH}/history.yaml", "that file is no record, because no manifest takes it"),
        ("notes/a.yaml", "that file is no record, because no manifest takes it"),
        ("notes", "that folder is no record, because no manifest takes it"),
        ("people", "that folder is no record, because no manifest takes it"),
        ("people/ben.yaml", None),
        ("../../outside.yaml", None),
        ("/", None),
        ("person-ben", None),
    ],
)
def test_a_reference_that_leads_nowhere_says_what_to_write(
    tmp_path,
    written,
    message,
):
    found = compiled(tmp_path, with_note(f"near: {written}") | {"notes/a.yaml": "text: Dry\n"})
    [error] = found.errors

    assert (error.code, error.file, error.place) == ("DANGLING_REF", NOTE, "near")
    assert error.detail == (
        f"near: no record has the key or the path {written}{'' if message is None else f'; {message}'}"
    )


@pytest.mark.parametrize(
    "reference",
    [ANA, "person-ana", f"{MARSH}/tracks/reed/track.yaml", f"{MARSH}/tracks/reed", "track-reed", MARSH],
)
def test_a_reference_to_a_record_with_a_mistake_is_no_second_mistake(
    tmp_path,
    reference,
):
    """Ana has a field that no property can hold, and the marsh has no key, so
    what lies in its folder is not compiled."""
    broken = {
        ANA: "id: person-ana\nphones: {office: '555'}\n",
        f"{MARSH}/refuge.yaml": "name: Marsh\n",
        f"{MARSH}/tracks/reed/track.yaml": "id: track-reed\n",
    }
    found = compiled(tmp_path, with_note(f"near: {reference}") | broken)

    assert [
        (error.code, error.file)
        for error in found.errors
    ] == [("BAD_VALUE", ANA), ("MISSING_IDENTITY_FIELD", f"{MARSH}/refuge.yaml")]


def test_a_reference_that_may_wait_waits_for_a_record_at_its_path(tmp_path):
    path = f"{MARSH}/tracks/reed.yaml"
    files = with_note(f"planned: [{path}, {ANA}]")
    before = compiled(tmp_path, files)
    after = compiled(tmp_path, files | {path: "id: track-reed\n"})

    assert not before.errors and not after.errors
    assert [
        (edge.src, edge.type, edge.dst, edge.missing, edge.reason, edge.gate)
        for edge in before.pending
    ] == [
        ("refuge-note", "PLANNED", path, "dst", "no_source", ""),
        ("refuge-note", "PLANNED", ANA, "dst", "gate", "Track"),
    ]
    assert [edge.dst for edge in after.pending] == [ANA]
    assert of_the_note(after) == {("refuge-note", "PLANNED", "track-reed"): {}}


# --- the record around a record -----------------------------------------------


@pytest.mark.parametrize(
    ("reference", "types"),
    [
        ("ctx.parent.key", ["CROSSES"]),
        ("ctx.parent.path", ["CROSSES"]),
        ('ctx.parent.path + "/refuge.yaml"', ["CROSSES"]),
        ('"people/ana.yaml"', ["CROSSES", "PARENT_OF"]),
    ],
)
def test_a_reference_to_the_parent_takes_the_place_of_the_one_of_the_graph(
    tmp_path,
    reference,
    types,
):
    rules = RULES.replace('    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]\n', "") + f"""

    def project(self, ctx, node):
        super().project(ctx, node)
        node.refer("CROSSES", {reference})
"""
    found = compiled(tmp_path, RECORDS | {
        "manifests/reserves.py": rules,
        f"{MARSH}/tracks/reed.yaml": "id: track-reed\n",
    })

    assert listed(found.errors) == []
    assert sorted(
        type_
        for _, type_, _ in found.graph.edges
    ) == types


# --- from one commit to the next ----------------------------------------------

BY_PATH, BY_ID = f"near: {ANA}", "near: person-ana"
MOVED = "people/staff/ana.yaml"
TO_ANA = ("refuge-note", "NEAR", "person-ana")


def changed(folder, before: Files, after: Files) -> tuple[Plan, list[str]]:
    """The plan, and its ops as short texts without those of properties."""
    plan = planned(folder, before, after)
    ops = [
        f"{type(op).__name__} {getattr(op, 'key', None) or (op.src, op.type, op.dst)}"
        for op in plan.ops
        if type(op).__name__ != "SetProps"
    ]

    return plan, ops


def test_a_reference_by_id_follows_a_record_that_moves(tmp_path):
    before = with_note(BY_ID)
    plan, ops = changed(tmp_path, before, without(before, ANA) | {MOVED: before[ANA]})

    assert not plan.errors and not plan.warnings and ops == []


def test_a_reference_by_path_to_a_record_that_moved_is_an_error_with_its_new_path(
    tmp_path,
):
    before = with_note(BY_PATH)
    plan, _ = changed(tmp_path, before, without(before, ANA) | {MOVED: before[ANA]})

    assert listed(plan.errors) == [
        f"DANGLING_REF {NOTE}: near: no record has the key or the path {ANA}; the record that had it is at {MOVED}"
    ]
    assert plan.errors[0].side == "to"


def test_a_reference_by_path_holds_when_the_other_record_gets_another_id(
    tmp_path,
):
    """The relationship leads to the node that the record is now."""
    before = with_note(BY_PATH)
    plan, ops = changed(tmp_path, before, before | {ANA: "id: person-ana-lucia\n"})

    assert not plan.errors
    assert ops == [
        "CreateNode person-ana-lucia",
        "CreateEdge ('refuge-note', 'NEAR', 'person-ana-lucia')",
        f"DeleteEdge {TO_ANA}",
        "DeleteNode person-ana",
    ]


def test_a_reference_by_id_to_a_record_with_another_id_is_an_error_with_the_new_one(
    tmp_path,
):
    before = with_note(BY_ID)
    plan, _ = changed(tmp_path, before, before | {ANA: "id: person-ana-lucia\n"})

    assert listed(plan.errors) == [
        f"DANGLING_REF {NOTE}: near: no record has the key or the path person-ana; the record that had it has the "
        "key person-ana-lucia now"
    ]


@pytest.mark.parametrize(
    ("reference", "leads_to"),
    [(BY_PATH, "person-ben"), (BY_ID, "person-ana")],
    ids=["a path", "an id"],
)
def test_a_record_that_takes_the_path_of_another_one_gets_its_references_by_path(
    tmp_path,
    reference,
    leads_to,
):
    before = with_note(reference)
    after = before | {ANA: "id: person-ben\nborn: 1980\n", MOVED: before[ANA]}
    plan, ops = changed(tmp_path, before, after)
    moved = [f"CreateEdge ('refuge-note', 'NEAR', '{leads_to}')", f"DeleteEdge {TO_ANA}"]

    assert not plan.errors and not plan.warnings
    assert ops == ["CreateNode person-ben", *(moved if leads_to == "person-ben" else [])]


def test_a_record_whose_path_is_its_key_becomes_another_node_when_it_moves(
    tmp_path,
):
    before = with_note(f"region: {HARBOR}")
    moved = without(before, HARBOR) | {"regions/north/harbor.yaml": before[HARBOR]}
    plan, _ = changed(tmp_path, before, moved)

    assert listed(plan.errors) == [
        f"DANGLING_REF {NOTE}: region: no record has the key or the path {HARBOR}; the record that had it is at "
        "regions/north/harbor.yaml"
    ]
    corrected, ops = changed(
        tmp_path, before, moved | {NOTE: "id: refuge-note\nregion: regions/north/harbor.yaml\n"}
    )
    assert not corrected.errors
    assert ops == [
        "CreateNode regions/north/harbor.yaml",
        "CreateEdge ('refuge-note', 'IN_REGION', 'regions/north/harbor.yaml')",
        f"DeleteEdge ('refuge-note', 'IN_REGION', '{HARBOR}')",
        f"DeleteNode {HARBOR}",
    ]


@pytest.mark.parametrize(
    ("reference", "now"),
    [
        (MARSH, "refuges/reed-marsh"),
        (f"{MARSH}/refuge.yaml", "refuges/reed-marsh/refuge.yaml"),
        (f"{MARSH}/contact.yaml", "refuges/reed-marsh/refuge.yaml"),
    ],
    ids=["the folder", "its marker", "a part"],
)
def test_the_new_path_of_a_folder_has_the_form_of_the_old_one(
    tmp_path,
    reference,
    now,
):
    before = with_note(f"near: {reference}")
    after = without(before, f"{MARSH}/") | {
        path.replace(MARSH, "refuges/reed-marsh"): text
        for path, text in before.items()
        if path.startswith(f"{MARSH}/")
    }
    [error] = planned(tmp_path, before, after).errors

    assert error.detail.endswith(f"; the record that had it is at {now}")


@pytest.mark.parametrize(
    ("reference", "became"),
    [
        (BY_PATH, "the record that had it, person-ana, is gone"),
        (BY_ID, f"the record that had it, {ANA}, is gone"),
    ],
    ids=["a path", "an id"],
)
def test_a_reference_to_a_record_that_the_commit_deletes_is_an_error(
    tmp_path,
    reference,
    became,
):
    before = with_note(reference)
    [error] = planned(tmp_path, before, without(before, ANA)).errors

    assert (error.code, error.file) == ("DANGLING_REF", NOTE)
    assert error.detail.endswith(f"; {became}")


def test_the_references_into_a_folder_with_a_new_name_are_one_error(tmp_path):
    people = {
        f"people/p{number}.yaml": f"id: person-{number}\n"
        for number in range(4)
    }
    before = with_note(f"near: [{', '.join(people)}]") | people
    after = without(before, "people/") | {
        path.replace("people/", "people/staff/"): text
        for path, text in before.items()
        if path.startswith("people/")
    }
    [error] = planned(tmp_path, before, after).errors

    assert (error.code, error.count) == ("DANGLING_REF", 4)
    assert "the record that had it is at people/staff/p0.yaml" in error.detail


def test_a_reference_to_the_old_id_of_a_record_that_lost_it_is_no_second_mistake(
    tmp_path,
):
    before = with_note(BY_ID)
    errors = planned(tmp_path, before, before | {ANA: "name: Ana\n"}).errors

    assert [error.code for error in errors] == ["MISSING_IDENTITY_FIELD"]


def test_a_record_that_had_no_key_and_is_gone_has_none_in_the_message(
    tmp_path,
):
    before = with_note(BY_PATH) | {ANA: "name: Ana\n"}
    errors = planned(tmp_path, before, without(before, ANA)).errors

    assert [
        error.detail.rpartition("; ")[2]
        for error in errors
        if error.code == "DANGLING_REF"
    ] == ["the record that had it is gone"]


def test_a_reference_that_waits_because_its_record_moved_is_a_warning(
    tmp_path,
):
    reed = f"{MARSH}/tracks/reed.yaml"
    moved = f"{MARSH}/tracks/north/reed.yaml"
    before = with_note(f"planned: [{reed}, {MARSH}/tracks/none.yaml]") | {reed: "id: track-reed\n"}
    plan = planned(tmp_path, before, without(before, reed) | {moved: before[reed]})

    assert not plan.errors
    assert listed(plan.warnings) == [
        f"BROKEN_PATH {NOTE}: planned[0]: no record has the path {reed} any more, so the relationship waits; the "
        f"record that had it is at {moved}"
    ]
    assert {edge.dst for edge in plan.pending} == {reed, f"{MARSH}/tracks/none.yaml"}


@pytest.mark.parametrize("reference", ["track-reed", f"{MARSH}/tracks/reed.yaml"])
def test_a_reference_that_waits_for_a_record_that_is_gone_is_pending_alone(
    tmp_path,
    reference,
):
    reed = f"{MARSH}/tracks/reed.yaml"
    before = with_note(f"planned: {reference}") | {reed: "id: track-reed\n"}
    plan = planned(tmp_path, before, without(before, reed))

    assert not plan.errors and not plan.warnings
    assert [edge.dst for edge in plan.pending] == [reference]
