"""A commit as a whole: keys, references and relationships between its
records, the lists that go with its graph, and what a compiler keeps between
two compiles."""

from __future__ import annotations

from datetime import date
from unittest.mock import ANY

import pytest

from graphstage.compiler import COMPILE_VERSION, Compiler
from graphstage.errors import MissingObjectError, RulesError, UnknownRefError
from graphstage.gitio import TreeView
from graphstage.model import NodeRecord
from tests.support.commits import Files, compiled, listed, with_imports, without
from tests.support.fixture_repo import _tree_from_snapshot
from tests.support.repos import GRAPH, LINK, graph_repo, mini_repo, raw_repo, with_graph_rules
from tests.support.sources import IMPORTS

pytestmark = pytest.mark.compiler

RULES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))
    edges = [
        EdgeRule("region", "IN_REGION", target=Label("Region")),
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role",), target=Label("Agency")),
        EdgeRule("near", "NEAR", target=Label("Refuge"), on_missing="defer"),
    ]


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")
    edges = [
        EdgeRule("looks_after", "MANAGED_BY", key_from="refuge", props_from=("since", "role"), incoming=True),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")


class Regions(NodeManifest):
    label = "Region"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("regions/")


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    layout = Folder("track.yaml")
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]
"""
MANIFESTS = {"manifests/reserves.py": RULES}
QUILLBROOK = "refuges/quillbrook/refuge.yaml"
TAMBERLY = "agencies/tamberly.yaml"
HARBOR = "regions/harbor.yaml"
RESERVES: Files = MANIFESTS | {
    QUILLBROOK: "id: refuge-quillbrook\nregion: regions/harbor.yaml\nopened: 1987-05-02\n",
    "refuges/quillbrook/contact.yaml": "phone: '555'\n",
    "refuges/quillbrook/tracks/otter/track.yaml": "id: track-otter-loop\n",
    TAMBERLY: "id: agency-tamberly-lands\n",
    HARBOR: "name: Harbor\n",
}


# --- the graph ----------------------------------------------------------------


def test_a_commit_compiles_to_the_nodes_and_relationships_of_its_records(
    tmp_path,
):
    managed = RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands, role: owner}]\n"
    found = compiled(tmp_path, RESERVES | {QUILLBROOK: managed})

    assert listed(found.errors) == []
    assert dict(found.graph.nodes) == {
        "refuge-quillbrook": NodeRecord(
            frozenset({"Refuge"}),
            {
                "id": "refuge-quillbrook",
                "region": "regions/harbor.yaml",
                "opened": date(1987, 5, 2),
                "phone": "555",
            },
        ),
        "track-otter-loop": NodeRecord(frozenset({"Track"}), {"id": "track-otter-loop"}),
        "agency-tamberly-lands": NodeRecord(frozenset({"Agency"}), {"id": "agency-tamberly-lands"}),
        "regions/harbor.yaml": NodeRecord(frozenset({"Region"}), {"name": "Harbor"}),
    }
    assert found.graph.edges == {
        ("refuge-quillbrook", "IN_REGION", "regions/harbor.yaml"): {},
        ("refuge-quillbrook", "MANAGED_BY", "agency-tamberly-lands"): {"role": "owner"},
        ("refuge-quillbrook", "HAS_TRACK", "track-otter-loop"): {},
    }
    assert found.compile_version == COMPILE_VERSION
    assert found.foreign_relationships == "fail"


@pytest.mark.parametrize(
    "file",
    [("notes/a.json", b"{}"), ("notes/a.json", b"\xef\xbb\xbf{}\n"), ("notes/a.yaml", b"{}\n")],
    ids=["JSON", "JSON with a byte order mark", "YAML"],
)
def test_a_record_without_fields_is_a_node_without_properties(tmp_path, file):
    path, content = file
    notes = """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return True
"""
    found = compiled(tmp_path, {"manifests/notes.py": notes, path: content})

    assert not found.errors
    assert found.graph.nodes == {path: NodeRecord({"Note"}, {})}


def test_the_rules_of_a_manifest_apply_to_the_records_that_it_takes_alone(
    tmp_path,
):
    """Another manifest gives its records the same label and has no rule for
    the field."""
    outposts = """
class Outposts(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("outpost.yaml")
"""
    outpost = "id: refuge-marsh\nregion: regions/harbour.yaml\n"
    found = compiled(
        tmp_path,
        RESERVES | {"manifests/outposts.py": outposts, "refuges/marsh/outpost.yaml": outpost},
    )

    assert not found.errors
    assert found.graph.nodes["refuge-marsh"] == NodeRecord(
        {"Refuge"},
        {"id": "refuge-marsh", "region": "regions/harbour.yaml"},
    )


def test_a_plan_says_what_a_load_does_with_relationships_of_other_programs(
    tmp_path,
):
    detach = '\nclass Graph(GraphRules):\n    foreign_relationships = "detach"\n'
    compiler, old, new = two_commits(tmp_path, RESERVES, RESERVES | {"manifests/reserves.py": RULES + detach})

    assert compiler.plan(old, new).foreign_relationships == "detach"
    assert compiler.plan(new, old).foreign_relationships == "fail"


def test_a_commit_without_data_and_manifests_has_an_empty_graph(tmp_path):
    """A repository can start from it: the plan to the first records creates
    them all."""
    repo, empty, head = mini_repo(
        tmp_path / "data",
        with_graph_rules(with_imports(RESERVES)),
        parent_files={"README.md": "Reserves\n"},
    )
    compiler = Compiler(repo)
    found = compiler.compile(empty)

    assert found.rules is None
    assert not found.graph.nodes and not found.errors and not found.warnings
    assert compiler.plan(empty, head).ops == compiler.plan(None, head).ops


# --- keys ---------------------------------------------------------------------


@pytest.mark.parametrize("copies", [["agencies/tamberly-2.yaml"], ["agencies/a.yaml", "agencies/z.yaml"]])
def test_a_key_that_several_records_have_is_one_error_with_all_places(
    tmp_path,
    copies,
):
    """A reference to the key is no second mistake."""
    found = compiled(
        tmp_path,
        RESERVES | dict.fromkeys(copies, "id: agency-tamberly-lands\n") | {
            QUILLBROOK: RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands, role: owner}]\n",
        },
    )
    paths = sorted([TAMBERLY, *copies])

    [error] = found.errors
    assert listed([error]) == [
        f"DUPLICATE_KEY {paths[0]}: {len(paths)} sources have the key agency-tamberly-lands, and a key "
        "is that of one node; change all but one"
    ]
    assert [path for path, _ in error.places] == paths
    assert "agency-tamberly-lands" not in found.graph.nodes
    assert "refuge-quillbrook" in found.graph.nodes


# --- references ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "message"),
    [
        ("agency-tamberley", "no record has the key or the path agency-tamberley"),
        (
            "agency-tamberly-land",
            "no record has the key or the path agency-tamberly-land; agency-tamberly-lands is close",
        ),
        ("track-otter-loop", "track-otter-loop is no Agency; its labels are Track, Walk"),
        (HARBOR, f"{HARBOR} is no Agency; its labels are Region"),
    ],
)
def test_a_reference_without_its_node_is_an_error_at_its_place(
    tmp_path,
    key,
    message,
):
    text = RESERVES[QUILLBROOK] + f"managers:\n- {{agency: agency-tamberly-lands}}\n- {{agency: {key}}}\n"
    rules = RULES.replace('label = "Track"', 'labels = ("Walk", "Track")')
    found = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules, QUILLBROOK: text})

    [error] = found.errors
    assert (error.code, error.file, error.place) == ("DANGLING_REF", QUILLBROOK, "managers[1]")
    assert error.detail == f"managers[1]: {message}"
    assert error.key == "refuge-quillbrook"
    assert error.rule == "manifests/reserves.py: Refuges.edges[1] (managers MANAGED_BY)"


def test_a_key_with_another_number_is_no_misspelling(tmp_path):
    files = MANIFESTS | {
        "agencies/a.yaml": "id: agency-12\n",
        "refuges/a/refuge.yaml": "id: refuge-a\nmanagers: [{agency: agency-13}, {agency: agenci-12}]\n",
    }

    assert [
        error.detail
        for error in compiled(tmp_path, files).errors
    ] == [
        "managers[0]: no record has the key or the path agency-13",
        "managers[1]: no record has the key or the path agenci-12; agency-12 is close",
    ]


def test_a_reference_that_one_of_two_rules_refuses_is_an_error(tmp_path):
    """The other rule of the field gives the same relationship."""
    region = 'EdgeRule("region", "IN_REGION", target=Label("Region")),'
    rules = RULES.replace(region, region + ' EdgeRule("region", "IN_REGION", target=Label("Agency")),')
    [error] = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules}).errors

    assert (error.code, error.place) == ("DANGLING_REF", "region")


def test_a_reference_that_may_wait_is_pending_until_its_node_is_there(
    tmp_path,
):
    near = RESERVES[QUILLBROOK] + "near: [refuge-fernhollow, track-otter-loop]\n"
    found = compiled(tmp_path, RESERVES | {QUILLBROOK: near})

    assert not found.errors
    assert [
        (edge.dst, edge.missing, edge.reason, edge.gate, edge.places)
        for edge in found.pending
    ] == [
        ("refuge-fernhollow", "dst", "no_source", "", ((QUILLBROOK, "near[0]"),)),
        ("track-otter-loop", "dst", "gate", "Refuge", ((QUILLBROOK, "near[1]"),)),
    ]
    arrived = compiled(
        tmp_path,
        RESERVES | {QUILLBROOK: near, "refuges/fernhollow/refuge.yaml": "id: refuge-fernhollow\n"},
    )
    assert [edge.dst for edge in arrived.pending] == ["track-otter-loop"]
    assert ("refuge-quillbrook", "NEAR", "refuge-fernhollow") in arrived.graph.edges


def test_the_references_that_wait_are_in_the_order_of_their_places(tmp_path):
    rules = RULES.replace('target=Label("Region")', 'target=Label("Region"), on_missing="defer"')
    text = "id: refuge-quillbrook\nregion: regions/marsh.yaml\nnear: [refuge-fernhollow]\n"
    found = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules, QUILLBROOK: text})

    assert [
        place
        for edge in found.pending
        for _, place in edge.places
    ] == ["near[0]", "region"]


def test_a_record_with_a_mistake_has_no_pending_references(tmp_path):
    text = RESERVES[QUILLBROOK] + "near: [refuge-fernhollow]\nphones: {office: '555'}\n"
    found = compiled(tmp_path, RESERVES | {QUILLBROOK: text})

    assert found.errors and not found.pending


def test_a_pending_relationship_has_the_properties_that_it_will_have(tmp_path):
    rules = RULES.replace('incoming=True', 'incoming=True, on_missing="defer"')
    looks_after = "looks_after: [{refuge: refuge-fernhollow, since: 2019-04-01, role: owner}]\n"
    found = compiled(
        tmp_path,
        RESERVES | {"manifests/reserves.py": rules, TAMBERLY: RESERVES[TAMBERLY] + looks_after},
    )

    [edge] = found.pending
    assert (edge.src, edge.type, edge.dst) == ("refuge-fernhollow", "MANAGED_BY", "agency-tamberly-lands")
    assert edge.missing == "src"
    assert edge.props == {"since": date(2019, 4, 1), "role": "owner"}


@pytest.mark.parametrize("on_missing", ["fail", "defer"])
def test_a_reference_to_a_record_with_a_mistake_is_no_second_mistake(
    tmp_path,
    on_missing,
):
    rules = RULES.replace('target=Label("Agency")', f'target=Label("Agency"), on_missing="{on_missing}"')
    text = RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands}]\n"
    broken = RESERVES[TAMBERLY] + "phones: {office: '555'}\n"
    found = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules, QUILLBROOK: text, TAMBERLY: broken})

    assert [
        (error.code, error.file)
        for error in found.errors
    ] == [("BAD_VALUE", TAMBERLY)]
    assert not found.pending
    assert not [
        edge
        for edge in found.graph.edges
        if edge[1] == "MANAGED_BY"
    ]


@pytest.mark.parametrize("on_missing", ["fail", "defer"])
@pytest.mark.parametrize(
    ("broken", "code"),
    [
        ("id: [refuge-fernhollow\n", "PARSE_ERROR"),
        ("name: refuge-fernhollow\n", "MISSING_IDENTITY_FIELD"),
        ("id: refuge-fernhollow\nseason: 5\n", "RULE_ERROR"),
    ],
    ids=["a file that is no YAML", "no key", "a slip in matches"],
)
def test_a_reference_to_a_record_whose_key_is_not_known_yet_is_no_second_mistake(
    tmp_path,
    broken,
    code,
    on_missing,
):
    """Nor is one to a record in its folder, which nobody looked at. A key
    that is in none of these files is missing."""
    rules = f"""
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")
    edges = [EdgeRule("near", "NEAR", on_missing="{on_missing}")]

    def matches(self, ctx):
        return ctx.data().get("season", "").strip() != "closed"


class Graph(GraphRules):
    nesting = "ignore"
"""
    found = compiled(
        tmp_path,
        {
            "manifests/refuges.py": rules,
            "refuges/fernhollow/refuge.yaml": broken + "near: [refuge-marsh]\n",
            "refuges/fernhollow/islands/reed/refuge.yaml": "id: refuge-reed\n",
            "refuges/marsh/refuge.yaml": "id: refuge-marsh\n",
            QUILLBROOK: "id: refuge-quillbrook\n"
            "near: [refuge-fernhollow, refuge-reed, refuge-dale, refuge-marsh]\n"
            "2nd guide: refuges/fernhollow/refuge.yaml\n",
        },
    )
    missing = [("DANGLING_REF", "near[2]")] if on_missing == "fail" else []

    assert [
        (error.code, error.place)
        for error in found.errors
    ] == [(code, ANY), *missing]
    assert [edge.dst for edge in found.pending] == (["refuge-dale"] if on_missing == "defer" else [])
    assert list(found.graph.edges) == [("refuge-quillbrook", "NEAR", "refuge-marsh")]


@pytest.mark.parametrize(
    ("file", "broken"),
    [
        ("agencies/fern.yaml", 'id: Fern Trust "North"\n  name: Fern\n'),
        ("agencies/fern.json", '{"id": "Fern Trust \\"North\\"", "name": Fern}'),
        ("agencies/fern.json", '{"id": "Fern Trust \\"North\\"", "id": "again"}'),
    ],
)
def test_a_key_with_spaces_and_quotes_is_found_in_a_file_that_cannot_be_read(
    tmp_path,
    file,
    broken,
):
    text = "id: refuge-quillbrook\nmanagers: [{agency: 'Fern Trust \"North\"'}, {agency: Fern Trust South}]\n"
    found = compiled(tmp_path, RESERVES | {file: broken, QUILLBROOK: text})

    assert [
        (error.code, error.place)
        for error in found.errors
    ] == [("PARSE_ERROR", ANY), ("DANGLING_REF", "managers[1]")]


@pytest.mark.parametrize(
    ("file", "keyless"),
    [
        ("refuges/marsh/refuge.yaml", "name: Marsh\nmanagers:\n  agency: agency-gone\n"),
        ("refuges/marsh/refuge.yaml", "managers:\n\n- role: owner\n  agency: agency-gone\nname: Marsh\n"),
        ("agencies/marsh.json", '{\n  "looks_after": [\n    {"refuge": "agency-gone"}\n  ],\n  "name": "Marsh"\n}\n'),
    ],
    ids=["a mapping", "a list", "JSON"],
)
def test_a_record_without_a_key_hides_no_wrong_reference_that_it_shares(
    tmp_path,
    file,
    keyless,
):
    """What it holds in the field of a rule is the key of another record."""
    text = RESERVES[QUILLBROOK] + "managers: [{agency: agency-gone}]\n"

    assert [
        (error.code, error.file)
        for error in compiled(tmp_path, RESERVES | {QUILLBROOK: text, file: keyless}).errors
    ] == [("MISSING_IDENTITY_FIELD", file), ("DANGLING_REF", QUILLBROOK)]


def test_a_field_that_is_the_key_of_another_kind_can_hold_the_key_that_is_missed(
    tmp_path,
):
    rules = RULES.replace("identity = PathIdentity()", 'identity = FieldIdentity("region")')
    files = {
        "manifests/reserves.py": rules,
        QUILLBROOK: "id: refuge-quillbrook\nregion: North Shore\n",
        HARBOR: "region: North Shore\nname: [\n",
    }

    assert [
        error.code
        for error in compiled(tmp_path, RESERVES | files).errors
    ] == ["PARSE_ERROR"]


def test_a_reference_to_a_key_that_two_records_have_is_no_second_mistake(
    tmp_path,
):
    """Also when one of the two has not the label that the rule asks for."""
    files = {
        QUILLBROOK: RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands}]\n",
        "a/track.yaml": RESERVES[TAMBERLY],
    }

    assert [
        error.code
        for error in compiled(tmp_path, RESERVES | files).errors
    ] == ["DUPLICATE_KEY"]


@pytest.mark.parametrize(
    ("key", "file"),
    [(HARBOR, HARBOR), ("regions/marsh", "regions/marsh/region.yaml")],
    ids=["a file", "a folder"],
)
def test_the_path_of_a_record_that_is_no_yaml_is_no_missing_key(
    tmp_path,
    key,
    file,
):
    """The records have their path as their key."""
    layout = 'identity = PathIdentity()\n    layout = any_of(File(), Folder("region.yaml"))'
    files = {
        "manifests/reserves.py": RULES.replace('label = "Region"', f'label = "Region"\n    {layout}'),
        QUILLBROOK: f"id: refuge-quillbrook\nregion: {key}\n",
        file: "name: [\n",
    }

    assert [
        error.code
        for error in compiled(tmp_path, RESERVES | files).errors
    ] == ["PARSE_ERROR"]


def test_a_marker_that_is_a_link_is_an_error_beside_the_others(tmp_path):
    repo, _, head = raw_repo(
        tmp_path / "data",
        {
            b"manifests": {b"graph.py": GRAPH.encode(), b"reserves.py": (IMPORTS + RULES).encode()},
            b"fernhollow": {b"refuge.yaml": (LINK, b"../quillbrook/refuge.yaml")},
            b"quillbrook": {b"refuge.yaml": b"id: refuge-quillbrook\nmanagers: [{agency: agency-x}]\n"},
        },
    )

    assert [
        (error.code, error.file)
        for error in Compiler(repo).compile(head).errors
    ] == [("PARSE_ERROR", "fernhollow/refuge.yaml"), ("DANGLING_REF", "quillbrook/refuge.yaml")]


# --- relationships that several rules state -----------------------------------


def test_a_relationship_that_both_records_state_is_one_with_the_properties_of_both(
    tmp_path,
):
    found = compiled(
        tmp_path,
        RESERVES | {
            QUILLBROOK: RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands, role: owner}]\n",
            TAMBERLY: RESERVES[TAMBERLY] + "looks_after: [{refuge: refuge-quillbrook, since: 2019-04-01}]\n",
        },
    )

    assert not found.errors
    assert found.graph.edges["refuge-quillbrook", "MANAGED_BY", "agency-tamberly-lands"] == {
        "role": "owner",
        "since": date(2019, 4, 1),
    }


def test_two_values_for_a_property_of_one_relationship_are_an_error(tmp_path):
    found = compiled(
        tmp_path,
        RESERVES | {
            QUILLBROOK: RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands, role: owner}]\n",
            TAMBERLY: RESERVES[TAMBERLY] + "looks_after: [{refuge: refuge-quillbrook, role: warden}]\n",
        },
    )

    assert listed(found.errors) == [
        f"EDGE_CONFLICT {QUILLBROOK}: managers[0]: "
        "(refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) is stated twice; role is 'owner' here "
        f"and 'warden' in {TAMBERLY}: looks_after[0]; write one value, or give each its own type or its own "
        "record between the two"
    ]
    assert not [
        edge
        for edge in found.graph.edges
        if edge[1] == "MANAGED_BY"
    ]


def test_one_record_that_gives_two_values_for_a_property_is_an_error(tmp_path):
    near = 'EdgeRule("near", "NEAR",'
    rules = RULES.replace(near, f'EdgeRule("owner", "MANAGED_BY", key_from="agency", props_from=("role",)), {near}')
    text = """
managers: [{agency: agency-tamberly-lands, role: ranger}]
owner: {agency: agency-tamberly-lands, role: owner}
"""
    files = RESERVES | {"manifests/reserves.py": rules, QUILLBROOK: f"{RESERVES[QUILLBROOK]}{text}"}

    assert listed(compiled(tmp_path, files).errors) == [
        f"EDGE_CONFLICT {QUILLBROOK}: owner: (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) "
        f"is stated twice; role is 'owner' here and 'ranger' in {QUILLBROOK}: managers[0]; write one value, "
        "or give each its own type or its own record between the two"
    ]


def test_a_number_and_a_truth_value_are_two_values_of_a_relationship(tmp_path):
    """Python takes `1` and `True` for one, and the graph has two types."""
    near = 'EdgeRule("near", "NEAR",'
    rules = RULES.replace(near, f'EdgeRule("owner", "MANAGED_BY", key_from="agency", props_from=("role",)), {near}')
    text = """
managers: [{agency: agency-tamberly-lands, role: 1}]
owner: {agency: agency-tamberly-lands, role: true}
"""
    files = RESERVES | {"manifests/reserves.py": rules, QUILLBROOK: f"{RESERVES[QUILLBROOK]}{text}"}
    [error] = compiled(tmp_path, files).errors

    assert error.code == "EDGE_CONFLICT"
    assert "is stated twice; role is True here and 1 in " in error.detail


def test_the_places_of_a_relationship_that_no_field_gives_are_the_paths_of_its_records(
    tmp_path,
):
    rules = RULES.replace('start="parent")', 'start="parent", props={"state": "open"})') + """
    def project(self, ctx, node):
        super().project(ctx, node)
        node.refer("HAS_TRACK", ctx.parent.key, incoming=True, props={"state": "closed"})
"""

    assert listed(compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules}).errors) == [
        "EDGE_CONFLICT refuges/quillbrook/tracks/otter: "
        "(refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop) is stated twice; state is 'open' here and "
        "'closed' in refuges/quillbrook/tracks/otter; write one value, or give each its own type or its own "
        "record between the two"
    ]


def test_the_relationships_of_a_copied_record_are_no_second_mistake(tmp_path):
    """Both records have the key and give the relationship, one with another
    role."""
    text = RESERVES[QUILLBROOK] + "managers: [{agency: agency-tamberly-lands, role: owner}]\n"
    found = compiled(
        tmp_path,
        RESERVES | {QUILLBROOK: text, "refuges/marsh/refuge.yaml": text.replace("owner", "warden")},
    )

    assert [error.code for error in found.errors] == ["DUPLICATE_KEY"]


# --- references by path -------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "key"),
    [
        (TAMBERLY, "agency-tamberly-lands"),
        (QUILLBROOK, "refuge-quillbrook"),
        ("refuges/quillbrook/contact.yaml", "refuge-quillbrook"),
    ],
)
def test_the_path_of_a_file_refers_to_the_record_that_reads_it(
    tmp_path,
    path,
    key,
):
    found = compiled(tmp_path, RESERVES | {HARBOR: f"mainOffice: {path}\n"})

    assert ("regions/harbor.yaml", "MAIN_OFFICE", key) in found.graph.edges
    assert found.graph.nodes["regions/harbor.yaml"].props == {"mainOffice": path}


def test_a_path_refers_only_when_it_is_written_as_it_is_in_the_tree(tmp_path):
    office = "agencies/Fernhollow (north) é [1].yaml"
    fields = {
        "office": office,
        "dotted": f"./{office}",
        "rooted": f"/{office}",
        "folder": "agencies",
        "padded": f"{office} ",
    }
    text = "".join(
        f"{name}: '{path}'\n"
        for name, path in fields.items()
    )
    found = compiled(tmp_path, RESERVES | {office: "id: agency-fernhollow\n", HARBOR: text})

    assert [
        edge
        for edge in found.graph.edges
        if edge[0] == HARBOR
    ] == [(HARBOR, "OFFICE", "agency-fernhollow")]
    assert found.graph.nodes[HARBOR].props == fields


def test_a_path_that_no_record_reads_is_a_plain_value(tmp_path):
    found = compiled(
        tmp_path,
        RESERVES | {
            HARBOR: "map: regions/harbor.png\nlease: lookups/lease.yaml\n",
            "regions/harbor.png": "",
            "lookups/lease.yaml": "until: 2031-01-01\n",
        },
    )

    assert not found.errors
    assert not [
        edge
        for edge in found.graph.edges
        if edge[0] == "regions/harbor.yaml"
    ]


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        ("agencies/tamberley.yaml", TAMBERLY),
        ("agencies/tamberly.yml", TAMBERLY),
        ("agency/tamberly.yaml", None),
        ("agencie/tamberly.yaml", TAMBERLY),
        ("refuges/quilbrook/refuge.yaml", QUILLBROOK),
        ("refuges/quillbrook/track/otter/track.yaml", "refuges/quillbrook/tracks/otter/track.yaml"),
    ],
    ids=["in the name", "in the ending", "another word", "in the folder", "in the folder of a record", "in between"],
)
def test_a_path_one_slip_away_from_that_of_a_record_is_a_warning(
    tmp_path,
    written,
    meant,
):
    found = compiled(tmp_path, RESERVES | {HARBOR: f"office: {written}\n"})

    assert listed(found.warnings) == ([] if meant is None else [
        f"BROKEN_PATH {HARBOR}: office: no record has the path {written}, so this field gives no relationship; "
        f"{meant} is close"
    ])
    assert not found.errors


def test_the_path_of_a_file_that_is_no_record_has_no_warning(tmp_path):
    """A record can hold the paths of files that the repository lacks, and of
    files that are no part of the graph."""
    fields = {
        "source": "exports/raw.json",
        "converted_from": "agencies/tamberly.json",
        "next_office": "agencies/office-13.yaml",
        "draft": "agencies/tamberley.yaml",
        "page": "https://example.org/agencies/tamberly.json",
        "formerly": "regions/harbour.yaml",
    }
    text = "".join(
        f"{name}: {path}\n"
        for name, path in fields.items()
    )
    graph = '''
class Graph(GraphRules):
    ignore_paths = ("agencies/tamberley.yaml",)
'''
    files = {
        "manifests/reserves.py": RULES + graph,
        HARBOR: text,
        "agencies/tamberley.yaml": "id: agency-tamberley\n",
        "agencies/office-12.yaml": "id: agency-office-12\n",
    }

    assert listed(compiled(tmp_path, RESERVES | files).warnings) == []


@pytest.mark.parametrize(
    ("field", "type_", "code"),
    [("office", "OFFICE", "UNLISTED_TYPE"), ("2nd office", "2ND_OFFICE", "BAD_VALUE")],
)
def test_the_name_of_a_field_with_a_path_has_to_give_a_type_that_the_graph_allows(
    tmp_path,
    field,
    type_,
    code,
):
    graph = """
class Graph(GraphRules):
    relationship_types = ("IN_REGION", "MANAGED_BY", "NEAR", "HAS_TRACK")
    nesting = "ignore"
"""
    files = RESERVES | {"manifests/reserves.py": RULES + graph, HARBOR: f"{field}: {TAMBERLY}\n"}
    [error] = compiled(tmp_path, files).errors

    assert (error.code, error.file, error.place) == (code, HARBOR, field)
    assert error.detail.startswith(
        f"{field}: holds the path of agency-tamberly-lands, and {type_}, from the name of the field, "
    )


@pytest.mark.parametrize("field", ["導師", "tuteur_né"])
def test_a_field_whose_name_gives_no_type_at_all_is_named_in_the_error(
    tmp_path,
    field,
):
    """A type from the letters that are left would be another word."""
    files = RESERVES | {HARBOR: f"{field}: {TAMBERLY}\n"}
    [error] = compiled(tmp_path, files).errors

    assert error.code == "BAD_VALUE"
    assert error.detail == (
        f"{field}: holds the path of agency-tamberly-lands, and the name of the field gives no relationship type, "
        "because it holds a character outside ASCII, or no letter; an EdgeRule for the field names the type"
    )


def test_a_record_that_names_its_own_path_gets_no_relationship_with_itself(
    tmp_path,
):
    found = compiled(tmp_path, RESERVES | {TAMBERLY: f"id: agency-tamberly-lands\nfile: {TAMBERLY}\n"})

    assert not found.errors
    assert found.graph.nodes["agency-tamberly-lands"].props["file"] == TAMBERLY
    assert found.graph.edges.keys() == {
        ("refuge-quillbrook", "IN_REGION", HARBOR),
        ("refuge-quillbrook", "HAS_TRACK", "track-otter-loop"),
    }


# --- mistakes -----------------------------------------------------------------


def test_a_commit_with_ten_mistakes_lists_them_all_in_one_run(tmp_path):
    rules = RULES + """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("pages", len(ctx.data().get("pages")))
"""
    files = RESERVES | {
        "manifests/reserves.py": rules,
        "agencies/a.yaml": "id: [\n",
        "agencies/b.yaml": "name: Bellwether Lands\n",
        "agencies/c.yaml": "id: agency-tamberly-lands\n",
        "agencies/d.yaml": "id: agency-d\nphones: {office: '555'}\n",
        "refuges/e/refuge.yaml": "id: refuge-e\nregion: regions/harbour.yaml\n",
        "refuges/f/refuge.yaml": "id: refuge-f\nregion: track-otter-loop\n",
        "refuges/g/refuge.yaml": "id: refuge-g\nphone: '555'\n",
        "refuges/g/contact.yaml": "phone: '556'\n",
        "refuges/h/refuge.yaml": "id: refuge-h\n",
        "refuges/h/track.yaml": "id: track-h\n",
        "refuges/i/refuge.yaml": "id: refuge-i\nmanagers: [{agency: agency-j, role: owner}]\n",
        "agencies/j.yaml": "id: agency-j\nlooks_after: [{refuge: refuge-i, role: warden}]\n",
        "notes/k.yaml": "title: Reeds\n",
    }
    found = compiled(tmp_path, files)

    assert [
        (error.code, error.subject)
        for error in found.errors
    ] == [
        ("PARSE_ERROR", "agencies/a.yaml"),
        ("MISSING_IDENTITY_FIELD", "agencies/b.yaml"),
        ("DUPLICATE_KEY", "agencies/c.yaml"),
        ("BAD_VALUE", "agencies/d.yaml"),
        ("RULE_ERROR", "notes/k.yaml"),
        ("DANGLING_REF", "refuges/e/refuge.yaml"),
        ("DANGLING_REF", "refuges/f/refuge.yaml"),
        ("PART_CONFLICT", "refuges/g/contact.yaml"),
        ("MARKER_CONFLICT", "refuges/h"),
        ("EDGE_CONFLICT", "refuges/i/refuge.yaml"),
    ]
    assert all(
        error.count == 1 or error.code == "DUPLICATE_KEY"
        for error in found.errors
    )


def test_one_mistake_in_many_records_is_one_error(tmp_path):
    """The record and the position in a list make no other mistake, and
    another key does."""
    files = MANIFESTS | {
        f"refuges/{name}/refuge.yaml": f"id: refuge-{name}\nmanagers: [{{agency: {one}}}, {{agency: {other}}}]\n"
        for name, one, other in (("a", "agency-x", "agency-y"), ("b", "agency-w", "agency-x"))
    }
    found = compiled(tmp_path, files)

    assert [
        (error.detail, error.count)
        for error in found.errors
    ] == [
        ("managers[0]: no record has the key or the path agency-x", 2),
        ("managers[1]: no record has the key or the path agency-y", 1),
        ("managers[0]: no record has the key or the path agency-w", 1),
    ]
    assert found.errors[0].places == (
        ("refuges/a/refuge.yaml", "managers[0]"),
        ("refuges/b/refuge.yaml", "managers[1]"),
    )


def test_the_places_of_a_mistake_in_a_list_are_in_the_order_of_the_list(
    tmp_path,
):
    entries = "".join(
        f"- {{agency: agency-{number}, role: {{}}}}\n"
        for number in range(12)
    )
    [error] = compiled(tmp_path, MANIFESTS | {QUILLBROOK: f"id: refuge-quillbrook\nmanagers:\n{entries}"}).errors

    assert error.places == tuple(
        (QUILLBROOK, f"managers[{number}].role")
        for number in range(12)
    )


def test_two_mistakes_of_one_kind_are_two_errors(tmp_path):
    files = {"agencies/a.yaml": "id: [\n", "agencies/b.yaml": "id: agency-b\nid: agency-c\n"}
    found = compiled(tmp_path, RESERVES | files)

    assert [
        (error.code, error.file, error.count)
        for error in found.errors
    ] == [("PARSE_ERROR", "agencies/a.yaml", 1), ("PARSE_ERROR", "agencies/b.yaml", 1)]


def test_a_rule_that_raises_for_many_records_is_one_error(tmp_path):
    """The messages differ, and the line of the rule is the same."""
    rules = RULES + """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")

    def project(self, ctx, node):
        node.set("pages", int(ctx.data()["pages"]))
"""
    notes = {
        f"notes/{number}.yaml": f"pages: about {number}\n"
        for number in range(1200)
    }
    [error] = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules} | notes).errors

    assert (error.code, error.count) == ("RULE_ERROR", 1200)
    assert "about 0" in error.detail
    assert len(error.places) == 1000


def test_a_missing_field_is_one_error_for_each_rule_and_name(tmp_path):
    """One line of the rule reads both fields. The name that each record has
    in place of the missing one differs."""
    rules = """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("notes/")

    def project(self, ctx, node):
        for name in ("pages", "author"):
            node.set(name, ctx.data()[name])
"""
    notes = {
        "notes/a.yaml": "page: 3\nauthor: Fern\n",
        "notes/b.yaml": "pagess: 3\nauthor: Fern\n",
        "notes/c.yaml": "pages: 3\n",
    }

    assert [
        (error.code, error.detail.partition(" is missing")[0].rpartition(": ")[2], error.count)
        for error in compiled(tmp_path, RESERVES | {"manifests/notes.py": rules} | notes).errors
    ] == [
        ("MISSING_FIELD", "pages", 2),
        ("MISSING_FIELD", "author", 1),
    ]


# --- a record of several kinds ------------------------------------------------

BY_FOLDER = """
class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return self.folder in ctx.path.split("/")


class Refuges(Record):
    label = "Refuge"
    folder = "refuges"
"""
IN_A_REFUGE = {
    "refuges/quillbrook.yaml": "id: refuge-quillbrook\n",
    "refuges/quillbrook/tracks/heron-walk.yaml": "id: track-heron-walk\n",
    "refuges/quillbrook/tracks/otter-loop.yaml": "id: track-otter-loop\n",
}


def test_records_that_two_kinds_take_are_one_warning(tmp_path):
    tracks = 'class Tracks(Record):\n    label = "Track"\n    folder = "tracks"\n'
    found = compiled(tmp_path, {"manifests/reserves.py": BY_FOLDER + tracks, **IN_A_REFUGE})

    assert found.graph.nodes["track-heron-walk"].labels == {"Refuge", "Track"}
    assert listed(found.warnings) == [
        "SEVERAL_KINDS refuges/quillbrook/tracks/heron-walk.yaml: Refuges and Tracks each take this record, so its "
        "node has the labels of all of them; narrow a `matches`, or set identity = None on a manifest that only "
        "adds a label",
    ]
    assert found.warnings[0].count == 2


@pytest.mark.parametrize(
    "more",
    [
        'class Walks(NodeManifest):\n    label = "Walk"\n\n    def matches(self, ctx):\n        return True\n',
        'class Marshes(Refuges):\n    label = "Marsh"\n',
    ],
    ids=["a label without an identity", "a kind that extends the other"],
)
def test_a_second_label_that_is_meant_gives_no_warning(tmp_path, more):
    found = compiled(tmp_path, {"manifests/reserves.py": BY_FOLDER + more, **IN_A_REFUGE})

    assert found.graph.nodes["track-heron-walk"].labels > {"Refuge"}
    assert not found.warnings


# --- rules that applied to nothing --------------------------------------------


def test_a_rule_that_applied_to_no_source_is_listed(tmp_path):
    """A Part that may be absent is no such rule."""
    ignoring = '\nclass Graph(GraphRules):\n    ignore_paths = ("lookups/**",)\n'
    rules = RULES.replace("optional=True))", 'optional=True), Ignored("history.yaml"))')
    files = without(RESERVES, "agencies/", "refuges/quillbrook/contact.yaml") | {
        "manifests/reserves.py": rules + ignoring
    }

    assert compiled(tmp_path, files).unused == (
        "manifests/reserves.py: Refuges.edges[1] (managers MANAGED_BY) applied to no source",
        "manifests/reserves.py: Refuges.edges[2] (near NEAR) applied to no source",
        'manifests/reserves.py: Refuges.layout: Ignored("history.yaml") applied to no source',
        "manifests/reserves.py: Agencies takes no source; its records are data files, and without an identity and a "
        "layout it adds its label to the records of other manifests",
        'GraphRules.ignore_paths: "lookups/**" covers no data file',
    )


REFUGES_OF_BOTH_FORMS = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = any_of(File(), Folder("refuge.yaml"))

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")


class Seasonal(NodeManifest):
    label = "Seasonal"
    BODY

    def matches(self, ctx):
        return "season" in ctx.data()
"""


@pytest.mark.parametrize(
    "body",
    ['identity = FieldIdentity("id")', 'identity = FieldIdentity("id")\n    layout = File()', "layout = File()"],
    ids=["an identity", "both", "a layout"],
)
def test_a_manifest_for_data_files_is_told_how_it_adds_its_label_to_folders(
    tmp_path,
    body,
):
    """Once it has neither of the two, the label is on the folder."""
    files = {
        "manifests/refuges.py": REFUGES_OF_BOTH_FORMS.replace("BODY", body),
        "refuges/marsh/refuge.yaml": "id: refuge-marsh\nseason: spring\n",
    }
    files_without_both = files | {"manifests/refuges.py": REFUGES_OF_BOTH_FORMS.replace("BODY", "pass")}

    assert compiled(tmp_path, files).unused == (
        "manifests/refuges.py: Seasonal takes no source; its records are data files, and without an identity and a "
        "layout it adds its label to the records of other manifests",
    )
    assert compiled(tmp_path, files_without_both).graph.nodes["refuge-marsh"].labels == {"Refuge", "Seasonal"}


def test_a_manifest_that_turns_every_data_file_down_is_unused_without_a_reason(
    tmp_path,
):
    """No folder is a record here, so its `matches` is the reason."""
    files = {
        "manifests/refuges.py": REFUGES_OF_BOTH_FORMS.replace("BODY", 'identity = FieldIdentity("id")'),
        "refuges/marsh.yaml": "id: refuge-marsh\n",
    }

    assert compiled(tmp_path, files).unused == ("manifests/refuges.py: Seasonal takes no source",)


@pytest.mark.parametrize(
    "path",
    [
        "contact.phone.",
        "contact..phone",
        ".contact.phone",
        "contact[phone]",
        "tags[]",
        "tags[0]",
        "links[]",
        "links[0].way",
    ],
)
def test_a_path_that_leaves_no_field_out_is_unused(tmp_path, path):
    """`contact.Tel.` leaves one out, because the field has that name."""
    rules = """
class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    flatten = ("contact",)
    edges = [EdgeRule("links", "LINKS_TO", key_from="to", props_from=("way",))]
    ignore_fields = ("contact.Tel.", "PATH")

    def matches(self, ctx):
        return ctx.path.startswith("tracks/")
"""
    track = """
id: track-fern
tags: [wet, dry]
contact:
  phone: "5550134"
  Tel.: "5550135"
links:
  - to: track-fern
    way: north
"""
    found = compiled(tmp_path, {"manifests/tracks.py": rules.replace("PATH", path), "tracks/fern.yaml": track})

    assert dict(found.graph.nodes["track-fern"].props) == {
        "id": "track-fern",
        "tags": ["wet", "dry"],
        "contact_phone": "5550134",
    }
    assert found.unused == (f'manifests/tracks.py: Tracks.ignore_fields: "{path}" applied to no source',)


def test_a_pattern_is_unused_when_it_covers_no_data_file(tmp_path):
    ignoring = '\nclass Graph(GraphRules):\n    ignore_paths = ("lookups/**", "maps/**")\n'
    files = RESERVES | {
        "manifests/reserves.py": RULES + ignoring,
        "lookups/closed.txt": "",
        "maps/harbor.json": "{}",
    }

    assert [
        line
        for line in compiled(tmp_path, files).unused
        if "ignore_paths" in line
    ] == ['GraphRules.ignore_paths: "lookups/**" covers no data file']


SEASONAL = """
class Seasonal(NodeManifest):
    label = "Seasonal"

    def matches(self, ctx):
        return "season" in ctx.data()


class Graph(GraphRules):
    ignore_paths = ("lookups/**",)
"""


@pytest.mark.parametrize(
    ("broken", "lists_manifests"),
    [({TAMBERLY: "name: Tamberly Lands\n"}, True), ({QUILLBROOK: "name: Quillbrook\n"}, False)],
    ids=["a file", "a folder with records below it"],
)
def test_beside_an_error_only_what_does_not_follow_from_it_is_unused(
    tmp_path,
    broken,
    lists_manifests,
):
    """The rules of a record with a mistake did not all run, and a record that
    waits can be one that a manifest takes."""
    rules = RULES + SEASONAL
    found = compiled(tmp_path, RESERVES | {"manifests/reserves.py": rules} | broken)

    assert found.errors
    assert found.unused == (
        *([
            "manifests/reserves.py: Seasonal takes no source; it adds its label to the records of other manifests, "
            "and an identity makes it a kind of its own"
        ] if lists_manifests else []),
        'GraphRules.ignore_paths: "lookups/**" covers no data file',
    )


def test_what_a_base_class_declares_is_one_line_for_all_that_extend_it(
    tmp_path,
):
    """And no line when it applied in one of them."""
    rules = """
class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")
    edges = [EdgeRule("manager", "MANAGED_BY"), EdgeRule("near", "NEAR", on_missing="defer")]
    ignore_fields = ("notes",)

    def matches(self, ctx):
        return ctx.path.startswith(self.folder)


class Agencies(Record):
    label = "Agency"
    folder = "agencies/"


class Harbors(Record):
    label = "Harbor"
    folder = "harbors/"
"""
    files = {
        "manifests/reserves.py": rules,
        "agencies/a.yaml": "id: agency-a\n",
        "harbors/a.yaml": "id: harbor-a\nmanager: agency-a\n",
    }

    assert compiled(tmp_path, files).unused == (
        "manifests/reserves.py: Record.edges[1] (near NEAR) applied to no source",
        'manifests/reserves.py: Record.ignore_fields: "notes" applied to no source',
    )


def test_a_field_of_props_from_that_no_entry_has_is_unused(tmp_path):
    """The other field of the rule is used, and a rule that applied to nothing
    is listed without its fields."""
    looks_after = "looks_after: [{refuge: refuge-quillbrook, role: warden}]\n"
    found = compiled(tmp_path, RESERVES | {TAMBERLY: RESERVES[TAMBERLY] + looks_after})

    assert found.unused == (
        "manifests/reserves.py: Refuges.edges[1] (managers MANAGED_BY) applied to no source",
        "manifests/reserves.py: Refuges.edges[2] (near NEAR) applied to no source",
        'manifests/reserves.py: Agencies.edges[0] (looks_after MANAGED_BY): props_from "since" applied to no source',
    )


# --- what a compiler keeps ----------------------------------------------------


def two_commits(tmp_path, before: Files, after: Files):
    repo, old, new = graph_repo(tmp_path / "data", with_imports(after), parent_files=with_imports(before))

    return Compiler(repo), old, new


def test_a_plan_evaluates_an_unchanged_source_once(tmp_path, evaluated):
    compiler, old, new = two_commits(tmp_path, RESERVES, RESERVES | {TAMBERLY: RESERVES[TAMBERLY] + "village: Quill\n"})
    compiler.plan(old, new)

    assert sorted(evaluated) == [
        TAMBERLY,
        TAMBERLY,
        "refuges/quillbrook",
        "refuges/quillbrook/tracks/otter",
        HARBOR,
    ]


def test_a_compiler_keeps_the_facts_of_two_commits(tmp_path, evaluated):
    """A process that goes through a long history would hold every version of
    every record otherwise."""
    versions = [
        RESERVES | {HARBOR: f"name: Harbor {number}\n"}
        for number in range(3)
    ]
    compiler, first, second = two_commits(tmp_path, *versions[:2])
    third = _tree_from_snapshot(compiler.repo, with_graph_rules(with_imports(versions[2])))

    for commit in (first, second, third):
        compiler.compile(commit)

    evaluated.clear()
    compiler.compile(second)
    compiler.compile(third)
    assert evaluated == []

    compiler.compile(first)
    assert evaluated == [HARBOR]


def test_two_graphs_share_the_nodes_of_unchanged_records(tmp_path):
    """The comparison of two commits passes over a node that is one object in
    both."""
    compiler, old, new = two_commits(tmp_path, RESERVES, RESERVES | {HARBOR: "name: North Harbor\n"})
    before, after = compiler.compile(old).graph, compiler.compile(new).graph

    assert [
        key
        for key in before.nodes
        if before.nodes[key] is not after.nodes[key]
    ] == [HARBOR]


def test_another_key_of_the_parent_evaluates_what_lies_in_it(
    tmp_path,
    evaluated,
):
    renamed = RESERVES[QUILLBROOK].replace("refuge-quillbrook", "refuge-quillbrook-marsh")
    compiler, old, new = two_commits(tmp_path, RESERVES, RESERVES | {QUILLBROOK: renamed})
    compiler.compile(old)
    evaluated.clear()
    compiler.compile(new)

    assert evaluated == ["refuges/quillbrook", "refuges/quillbrook/tracks/otter"]


ASKING = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("asked", {question})
"""


@pytest.mark.parametrize(
    ("question", "change", "before", "after"),
    [
        ("ctx.path", {}, "refuges/quillbrook", "reserves/quillbrook"),
        ('ctx.exists("closed.txt")', {"closed.txt": ""}, False, True),
        ('len(ctx.children("notes"))', {"notes/b.txt": ""}, 1, 2),
    ],
)
def test_a_rule_that_asks_about_the_tree_is_asked_again_when_the_answer_differs(
    tmp_path,
    question,
    change,
    before,
    after,
):
    """The files of the record are the same in both commits."""
    files = {"manifests/refuges.py": ASKING.format(question=question), "notes/a.txt": ""}
    text = "id: refuge-quillbrook\n"
    place = after if question == "ctx.path" else "refuges/quillbrook"
    compiler, old, new = two_commits(
        tmp_path,
        files | {QUILLBROOK: text},
        files | change | {f"{place}/refuge.yaml": text},
    )

    for ref, answer in ((old, before), (new, after), (old, before)):
        assert compiler.compile(ref).graph.nodes["refuge-quillbrook"].props["asked"] == answer


def test_a_moved_folder_keeps_its_facts_when_no_rule_looked_at_its_path(
    tmp_path,
    evaluated,
):
    moved = without(RESERVES, "refuges/") | {
        path.replace("refuges/", "reserves/north/"): text
        for path, text in RESERVES.items()
        if path.startswith("refuges/")
    }
    compiler, old, new = two_commits(tmp_path, RESERVES, moved)
    compiler.compile(old)
    evaluated.clear()

    assert compiler.compile(new).graph == compiler.compile(old).graph
    assert not evaluated


def test_a_plan_between_equal_trees_has_no_op_and_lists_what_waits(tmp_path):
    waiting = RESERVES | {
        QUILLBROOK: RESERVES[QUILLBROOK] + "near: refuge-fernhollow\n",
        "drafts/otter.yaml": "id: track-otter-loop\n",
    }
    compiler, old, new = two_commits(tmp_path, waiting, waiting)
    plan = compiler.plan(old, new)

    assert plan.is_empty
    assert (plan.source.commit, plan.target.commit) == (str(old), str(new))
    assert plan.source.rules == plan.target.rules and plan.target.rules
    assert [edge.dst for edge in plan.pending] == ["refuge-fernhollow"]
    assert [
        warning.subject
        for warning in plan.warnings
    ] == ["drafts"]


# --- what a side of a plan can be ---------------------------------------------


def test_a_side_of_a_plan_can_be_a_compiled_commit_or_a_bare_tree(
    tmp_path,
    evaluated,
):
    compiler, old, new = two_commits(tmp_path, RESERVES, RESERVES | {TAMBERLY: RESERVES[TAMBERLY] + "village: Quill\n"})
    expected = compiler.plan(old, new)
    before, after = compiler.compile(old), compiler.compile(new)
    evaluated.clear()

    assert compiler.plan(before, after) == expected
    assert not evaluated

    bare = compiler.plan(before, compiler.repo[new].tree.id)
    assert bare.ops == expected.ops
    assert (bare.target.commit, bare.target.tree) == (None, expected.target.tree)


def test_a_plan_leads_to_a_commit(tmp_path):
    compiler, old, _ = two_commits(tmp_path, RESERVES, RESERVES)

    with pytest.raises(UnknownRefError, match="a plan leads to a commit"):
        compiler.plan(old, None)


def test_a_compiler_takes_the_path_of_a_repository(tmp_path):
    repo, _, head = graph_repo(tmp_path / "data", with_imports(RESERVES))

    assert Compiler(tmp_path / "data").compile("main") == Compiler(repo).compile(head)


@pytest.mark.parametrize("side", ["from", "to"])
def test_manifests_that_do_not_load_are_the_errors_of_their_side(
    tmp_path,
    side,
):
    """The other side is compiled too, so a plan lists what is wrong with
    both."""
    broken = RESERVES | {"manifests/reserves.py": RULES.replace('label = "Track"', "")}
    dangling = RESERVES | {QUILLBROOK: "id: refuge-quillbrook\nregion: regions/harbour.yaml\n"}
    sides = (broken, dangling) if side == "from" else (dangling, broken)
    compiler, old, new = two_commits(tmp_path, *sides)
    plan = compiler.plan(old, new)
    other = "to" if side == "from" else "from"

    assert {
        (error.side, error.code)
        for error in plan.errors
    } == {
        (side, "MANIFEST_LOAD_ERROR"),
        (other, "DANGLING_REF"),
    }
    assert not plan.ops

    with pytest.raises(RulesError, match="Tracks"):
        compiler.compile(old if side == "from" else new)


@pytest.mark.parametrize(
    "change, code",
    [
        ({"manifests/reserves.py": RULES.replace('label = "Track"', "")}, "MANIFEST_LOAD_ERROR"),
        ({QUILLBROOK: "id: refuge-quillbrook\nregion: regions/harbour.yaml\n"}, "DANGLING_REF"),
    ],
)
def test_the_errors_of_equal_trees_are_those_of_both_sides(
    tmp_path,
    change,
    code,
):
    compiler, old, new = two_commits(tmp_path, RESERVES | change, RESERVES | change)

    assert sorted(
        (error.side, error.code)
        for error in compiler.plan(old, new).errors
    ) == [("from", code), ("to", code)]


def test_an_object_that_the_repository_lacks_ends_the_compile(tmp_path):
    """It says that the clone is damaged or partial, which no edit of a
    record would mend."""
    repo, _, head = graph_repo(tmp_path / "data", with_imports(RESERVES))
    blob = TreeView(repo, head).entry(TAMBERLY).oid
    (tmp_path / "data/.git/objects" / blob[:2] / blob[2:]).unlink()

    with pytest.raises(MissingObjectError, match=TAMBERLY):
        Compiler(str(tmp_path / "data")).compile(head)


def test_references_that_wait_at_one_place_are_in_the_order_of_their_ends(
    tmp_path,
):
    """A rule that goes through a set gives them in another order in each
    process."""
    rules = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return True

    def project(self, ctx, node):
        super().project(ctx, node)

        for key in ("refuge-c", "refuge-a", "refuge-b"):
            node.refer("RUNS", key, on_missing="defer")
"""
    found = compiled(tmp_path, {"manifests/agencies.py": rules, TAMBERLY: "id: agency-tamberly\n"})

    assert [
        edge.dst
        for edge in found.pending
    ] == ["refuge-a", "refuge-b", "refuge-c"]


def test_a_rule_that_catches_the_lack_of_an_object_ends_the_compile_too(
    tmp_path,
):
    """The file would count as one that no manifest takes, and the next plan
    would delete its node."""
    rules = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        try:
            return ctx.data()["kind"] == "agency"
        except Exception:
            return False
"""
    files = {"manifests/agencies.py": rules, TAMBERLY: "id: agency-tamberly\nkind: agency\n"}
    repo, _, head = graph_repo(tmp_path / "data", with_imports(files))
    blob = TreeView(repo, head).entry(TAMBERLY).oid
    (tmp_path / "data/.git/objects" / blob[:2] / blob[2:]).unlink()

    with pytest.raises(MissingObjectError, match=TAMBERLY):
        Compiler(str(tmp_path / "data")).compile(head)
