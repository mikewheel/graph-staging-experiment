"""What a repository may declare, and what the loader says about the rest.

The first half calls the classes of `graphstage.manifest` as an author does.
The second half commits manifest modules and reads the rules that the loader
makes of them. How the loader finds the classes is in
`test_manifest_loading.py`.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from enum import Enum
from pathlib import Path

import pytest

from graphstage import fingerprint
from graphstage.errors import RulesError
from graphstage.gitio import TreeView
from graphstage.loader import load_rules
from graphstage.manifest import (
    EdgeRule,
    FieldIdentity,
    File,
    Folder,
    Ignored,
    Label,
    NodeManifest,
    ParentEdge,
    Part,
    PathIdentity,
    any_of,
    canon,
    property_problem,
)
from graphstage.rules import Rules
from tests.support.commits import compiled
from tests.support.repos import graph_repo

pytestmark = pytest.mark.compiler

NAMES = (
    "EdgeRule, FieldIdentity, File, Folder, GraphRules, Ignored, Label, NodeManifest, "
    "ParentEdge, Part, PathIdentity, any_of"
)
IMPORTS = f"from graphstage import {NAMES}\n\n\n"


def rules_of(tmp_path, modules: dict[str, str]) -> Rules:
    """The rules of a commit with these modules under `manifests/`."""
    return load_rules(committed(tmp_path, modules))


def refusals(tmp_path, modules: dict[str, str]) -> list[str]:
    """The errors of a commit with these modules, each as a line."""
    with pytest.raises(RulesError) as failed:
        rules_of(tmp_path, modules)

    return [
        f"{error.subject}: {error.detail}"
        for error in failed.value.errors
    ]


def committed(tmp_path, modules: dict[str, str]) -> TreeView:
    files = {
        f"manifests/{name}": IMPORTS + text
        for name, text in modules.items()
    }
    repo, _, head = graph_repo(tmp_path / "data", files)

    return TreeView(repo, head)


# --- relationships --------------------------------------------------------------


def test_the_fields_of_an_entry_keep_their_names_as_properties():
    rule = EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"))

    assert rule.props_from == (("role", "role"), ("since", "since"))


def test_a_mapping_gives_a_property_another_name_than_its_field():
    rule = EdgeRule("links", type_from="type", key_from="to", props_from={"since": "member_since"})

    assert rule.props_from == (("since", "member_since"),)


@pytest.mark.parametrize(
    "declare, message",
    [
        (lambda: EdgeRule(""), "EdgeRule: field must be the name of a field"),
        (lambda: EdgeRule(("near", "far"), "NEAR"), "EdgeRule: field must be the name of a field"),
        (lambda: EdgeRule("region"), 'EdgeRule("region"): takes a type, such as "IN_REGION", or'),
        (lambda: EdgeRule("region"), "and has neither"),
        (lambda: EdgeRule("links", "NEAR", type_from="type", key_from="to"), "and has both"),
        (lambda: EdgeRule("region", "IN REGION"), "type must be a name of letters, digits and"),
        (
            lambda: EdgeRule("links", type_from="type"),
            "type_from names fields of an entry, so the rule needs key_from too",
        ),
        (
            lambda: EdgeRule("region", "IN_REGION", props_from=("since",)),
            "props_from names fields of an entry, so the rule needs key_from too",
        ),
        (
            lambda: EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from="role"),
            "props_from must be a tuple of names, got the text 'role'; write ('role',)",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from={"_staged": "miles"}),
            "props_from names the property _staged, which graphstage writes for itself",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from={"_key": "miles"}),
            "props_from names the property _key, which graphstage writes for itself",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from=("mi`les",)),
            "props_from names the property 'mi`les', and a name cannot hold a backtick, a",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from=("mi\nles",)),
            "props_from names the property 'mi\\nles', and a name cannot hold a backtick, a",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from=("miles", 3)),
            "props_from must be a tuple of names, got ('miles', 3)",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from=("miles", "")),
            "props_from must be a tuple of names, got ('miles', '')",
        ),
        (
            lambda: EdgeRule("managers[]", "MANAGED_BY", key_from="agency"),
            "field names the field 'managers[]'; write 'managers', also for a field that holds a list",
        ),
        (
            lambda: EdgeRule("address..region", "IN_REGION"),
            "field names the field 'address..region', and takes the name of a field, or names with a dot between "
            "them, such as 'contact.agency'",
        ),
        (
            lambda: EdgeRule("managers[].agency", "MANAGED_BY"),
            "field names the field 'managers[].agency', which lies in the entries of a list; write 'managers' and "
            "key_from='agency'",
        ),
        (
            lambda: EdgeRule("contact.agents[0]", "CONTACT", key_from="agency"),
            "field names the field 'contact.agents[0]'; write 'contact.agents', also for a field that holds a list",
        ),
        (
            lambda: EdgeRule("near", "NEAR", position_as="_key"),
            "position_as names the property _key, which graphstage writes for itself",
        ),
        (
            lambda: EdgeRule("near", "NEAR", position_as=1),
            "position_as names the property 1, and a name is text that is not empty",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from=("place",), position_as="place"),
            "position_as and props_from both give the property place; choose another name for one of them",
        ),
        (
            lambda: FieldIdentity("number", within_parent="yes"),
            "within_parent must be True or False, got 'yes'",
        ),
        (
            lambda: EdgeRule("links", type_from="type", key_from="to.id"),
            "key_from names the field 'to.id', and takes one name",
        ),
        (
            lambda: EdgeRule("links", type_from="types[]", key_from="to"),
            "type_from names the field 'types[]'; write 'types'",
        ),
        (
            lambda: EdgeRule("links", "NEAR", key_from="to", props_from={"miles": "way.miles"}),
            "props_from names the field 'way.miles', and takes one name",
        ),
        (
            lambda: FieldIdentity("contact.id"),
            "field names the field 'contact.id', and a key comes from a field at the top of the record, whose name "
            "holds no dot and no bracket; give the record such a field, or write PathIdentity() to take its path",
        ),
        (lambda: FieldIdentity("ids[]"), "field names the field 'ids[]', and a key comes from a field at the top"),
        (lambda: EdgeRule("links", "NEAR", key_from=0), "key_from must be the name of a field"),
        (lambda: EdgeRule("links", "NEAR", key_from=""), "key_from must be the name of a field"),
        (
            lambda: EdgeRule("region", "IN_REGION", on_missing="ignore"),
            "on_missing must be \"fail\" or \"defer\", got 'ignore'",
        ),
        (lambda: EdgeRule("region", "IN_REGION", incoming="yes"), "incoming must be True or False"),
        (
            lambda: EdgeRule("region", "IN_REGION", target=("regions", "states")),
            "target is a tuple; any_of(...) takes one of several, got ('regions', 'states')",
        ),
        (lambda: EdgeRule("region", "IN_REGION", target=dict), "target must be a manifest class"),
        (
            lambda: EdgeRule("region", "IN_REGION", target=NodeManifest),
            "target must be a manifest class",
        ),
        (lambda: EdgeRule("region", "IN_REGION", target=""), "target must be a manifest class"),
        (
            lambda: EdgeRule("region", "IN_REGION", target=any_of(File(), Folder("a.yaml"))),
            "target must be a manifest class",
        ),
    ],
)
def test_an_edge_rule_says_what_is_wrong_with_an_argument(declare, message):
    with pytest.raises(ValueError) as refused:
        declare()

    assert message in str(refused.value)


def test_a_label_or_a_type_from_an_enum_is_held_as_its_text():
    """A member of a string enum prints as `Name.PLACE`, and the text of a
    plan would name another label than the database gets."""

    class Name(str, Enum):
        PLACE = "Place"

    held = [
        Label(Name.PLACE).name,
        EdgeRule("near", Name.PLACE).type,
        ParentEdge(Name.PLACE, start="parent").type,
    ]

    assert [
        f"{text}"
        for text in held
    ] == ["Place", "Place", "Place"]


def test_a_name_from_an_enum_is_held_as_its_text(tmp_path):
    """`flatten` joins a name to others, and a message prints it."""

    class Name(str, Enum):
        AT = "at"
        FILE = "refuge.yaml"

    rule = EdgeRule(Name.AT, type_from=Name.AT, key_from=Name.AT, props_from=(Name.AT,))
    folder = Folder(Name.FILE, Part("contact.yaml", into=Name.AT))
    held = [
        rule.field,
        rule.type_from,
        rule.key_from,
        *rule.props_from[0],
        folder.parts[0].into,
        FieldIdentity(Name.AT).field,
        Part(Name.FILE).name,
        Ignored(Name.FILE).name,
        folder.marker,
    ]

    assert [
        f"{text}"
        for text in held
    ] == ["at"] * 7 + ["refuge.yaml"] * 3

    names = 'from enum import Enum\n\n\nclass Name(str, Enum):\n    AT = "at"\n\n\n'
    tracks = """\
class Tracks(NodeManifest):
    label = "Track"
    layout = Folder("track.yaml")
    flatten = (Name.AT,)
    ignore_fields = (Name.AT,)
"""
    (loaded,) = rules_of(tmp_path, {"tracks.py": names + tracks}).manifests

    assert [
        f"{text}"
        for text in (*loaded.flatten, *loaded.flatten.values(), *loaded.ignore_fields)
    ] == ["at", "at_", "at"]


def test_a_parent_edge_has_to_say_where_it_starts():
    with pytest.raises(ValueError) as refused:
        ParentEdge("HAS_TRACK")

    assert str(refused.value) == (
        'ParentEdge("HAS_TRACK"): start must be "parent", for (parent)-[HAS_TRACK]->(record), or "child", for '
        "(record)-[HAS_TRACK]->(parent), got None"
    )


@pytest.mark.parametrize(
    "declare, message",
    [
        (lambda: ParentEdge("HAS TRACK", start="parent"), "ParentEdge: type must be a name of"),
        (
            lambda: ParentEdge("HAS_TRACK", start="Parent"),
            "or \"child\", for (record)-[HAS_TRACK]->(parent), got 'Parent'",
        ),
        (
            lambda: ParentEdge("HAS_TRACK", start="parent", parent=["refuges"]),
            "parent is a list; any_of(...) takes one of several",
        ),
        (
            lambda: ParentEdge("HAS_TRACK", start="parent", props=lambda ctx: {}),
            "props is called with (ctx, parent), and takes (ctx)",
        ),
        (
            lambda: ParentEdge("HAS_TRACK", start="parent", props=["since"]),
            "props must be a function that takes (ctx, parent), got ['since']",
        ),
        (
            lambda: ParentEdge("HAS_TRACK", start="parent", props={"miles": None}),
            "props['miles'] has no value; leave the field out",
        ),
    ],
)
def test_a_parent_edge_says_what_is_wrong_with_an_argument(declare, message):
    with pytest.raises(ValueError) as refused:
        declare()

    assert message in str(refused.value)


def test_the_properties_of_a_parent_edge_are_its_own():
    given = {"miles": 2.5}
    rule = ParentEdge("HAS_TRACK", start="parent", props=given)
    given["miles"] = 3.0

    assert dict(rule.props) == {"miles": 2.5}


def test_the_type_of_a_path_reference_comes_from_the_name_of_its_field():
    assert [
        canon(field)
        for field in ("mentor", "reportsTo", "works-with")
    ] == [
        "MENTOR",
        "REPORTS_TO",
        "WORKS_WITH",
    ]


@pytest.mark.parametrize("field", ["supérieur", "né", "größe", "上司"])
def test_a_field_with_other_letters_than_a_to_z_gives_no_type(field):
    """`né` and `nà` would both give the type `N`."""
    assert canon(field) == ""


# --- layouts, labels and keys ---------------------------------------------------


def test_a_folder_keeps_its_parts_and_its_ignored_files_apart():
    layout = Folder("refuge.yaml", Ignored("history.yaml"), Part("sources.yaml", into="sources"))

    assert layout.marker == "refuge.yaml"
    assert layout.parts == (Part("sources.yaml", optional=False, into="sources"),)
    assert layout.ignored == ("history.yaml",)


@pytest.mark.parametrize(
    "declare, message",
    [
        (lambda: Folder("refuge"), 'Folder: takes the name of one data file, without a folder'),
        (lambda: Part("notes/contact.yaml"), "Part: takes the name of one data file"),
        (lambda: Ignored("history.txt"), "a data file ends in .yaml, .yml or .json"),
        (
            lambda: Folder("refuge.yaml", "contact.yaml"),
            'Folder("refuge.yaml"): each further argument is a Part("contact.yaml")',
        ),
        (
            lambda: Folder("refuge.yaml", Part("contact.yaml"), Ignored("contact.yaml")),
            'Folder("refuge.yaml"): names the file contact.yaml twice',
        ),
        (lambda: Part("contact.yaml", "contact"), "optional must be True or False, got 'contact'"),
        (lambda: Part("sources.yaml", into=""), "into must be the name of a field"),
        (lambda: any_of(), "any_of: needs at least one alternative"),
        (lambda: any_of(File(), File()), 'any_of(File(), Folder("track.yaml")), one of each'),
        (
            lambda: any_of(File(), Folder("track.yaml"), Folder("walk.yaml")),
            'any_of(File(), Folder("track.yaml")), one of each',
        ),
        (lambda: any_of(File(), "tracks"), 'any_of(File(), Folder("track.yaml")), one of each'),
        (lambda: any_of("tracks", None), "None takes any node, so leave the target out"),
        (lambda: any_of("tracks", 3), "any_of: an alternative must be a manifest class"),
        (lambda: Label("Seasonal Track"), "Label: a label is a name of letters, digits and"),
        (lambda: FieldIdentity(None), "FieldIdentity: field must be the name of a field"),
    ],
)
def test_a_layout_or_a_label_says_what_is_wrong_with_an_argument(
    declare,
    message,
):
    with pytest.raises(ValueError) as refused:
        declare()

    assert message in str(refused.value)


def test_alternatives_inside_alternatives_are_one_list():
    places = any_of("refuges", Label("Forest"))

    assert any_of(places, "tracks") == any_of("refuges", Label("Forest"), "tracks")


@pytest.mark.parametrize(
    "name, problem",
    [
        ("miles", None),
        ("length in miles", None),
        ("größe", None),
        ("_key", "names the property _key, which graphstage writes for itself"),
        ("_staged", "names the property _staged, which graphstage writes for itself"),
        ("", "names the property '', and a name is text that is not empty"),
        (5, "names the property 5, and a name is text that is not empty"),
        ("mi`les", "and a name cannot hold a backtick, a backslash or a character that does not print"),
        ("mi\\les", "and a name cannot hold a backtick, a backslash or a character that does not print"),
        ("mi\nles", "and a name cannot hold a backtick, a backslash or a character that does not print"),
        ("\ud800", "and a name cannot hold a backtick, a backslash or a character that does not print"),
    ],
)
def test_a_property_name_from_a_data_file_follows_one_rule(name, problem):
    found = property_problem(name)

    assert found is None if problem is None else found.endswith(problem)


# --- what the loader makes of a repository --------------------------------------

REFUGES = '''\
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))
    flatten = ("address",)
    edges = [
        EdgeRule("managers", "MANAGED_BY", target="agencies", key_from="agency"),
        EdgeRule("links", type_from="type", key_from="to", props_from=("miles",)),
    ]
'''
TRACKS = '''\
class Tracks(NodeManifest):
    labels = ("Place", "Track")
    layout = any_of(File(), Folder("track.yaml"))
    parent_edges = [ParentEdge("HAS_TRACK", parent="refuges", start="parent")]
    parent_required = True
    flatten = {"surface": ""}
    ignore_fields = ("notes", "sources[].url")

    def matches(self, ctx):
        return "tracks" in ctx.path

    def project(self, ctx, node):
        super().project(ctx, node)
'''
AGENCIES = '''\
class Agencies(NodeManifest):
    label = "Agency"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
'''


def test_the_rules_hold_what_the_manifests_declare(tmp_path):
    rules = rules_of(
        tmp_path,
        {
            "reserves/agencies.py": AGENCIES,
            "reserves/refuges.py": REFUGES.replace("agencies", "reserves/agencies"),
        },
    )
    agencies, refuges = rules.manifests

    assert (agencies.dataset, agencies.qualname) == ("reserves/agencies", "reserves/agencies.Agencies")
    assert (agencies.file, agencies.folder, agencies.identity) == (True, None, PathIdentity())
    assert agencies.parent_required is False
    assert not agencies.projects
    assert refuges.labels == {"Refuge"}
    assert refuges.identity == FieldIdentity("id")
    assert (refuges.file, refuges.folder.marker) == (False, "refuge.yaml")
    assert [rule.field for rule in refuges.edges] == ["managers", "links"]
    assert dict(refuges.flatten) == {"address": "address_"}


def test_a_manifest_can_take_files_and_folders_and_set_every_attribute(
    tmp_path,
):
    rules = rules_of(
        tmp_path,
        {"agencies.py": AGENCIES, "refuges.py": REFUGES, "tracks.py": TRACKS},
    )
    tracks = rules.manifests[-1]

    assert tracks.labels == {"Place", "Track"}
    assert (tracks.file, tracks.folder) == (True, Folder("track.yaml"))
    assert (tracks.parent_required, tracks.projects) == (True, True)
    assert dict(tracks.flatten) == {"surface": ""}
    assert tracks.ignore_fields == ("notes", "sources[].url")


@pytest.mark.parametrize("body", ["label = Kind.TRACK", "labels = (Kind.TRACK,)"])
def test_a_label_that_a_manifest_takes_from_an_enum_is_held_as_its_text(
    tmp_path,
    body,
):
    kind = 'from enum import Enum\n\n\nclass Kind(str, Enum):\n    TRACK = "Track"\n\n\n'
    tracks = f'class Tracks(NodeManifest):\n    {body}\n    layout = Folder("track.yaml")\n'
    (loaded,) = rules_of(tmp_path, {"tracks.py": kind + tracks}).manifests
    (label,) = loaded.labels

    assert f"{label}" == "Track"


def test_a_graph_without_settings_takes_the_defaults(tmp_path):
    rules = rules_of(tmp_path, {"graph.py": "class Graph(GraphRules):\n    pass\n"})

    assert rules.manifests == ()
    assert rules.nesting == ParentEdge("PARENT_OF", start="parent")
    assert (rules.ignore_paths, rules.foreign_relationships) == ((), "fail")
    assert (rules.relationship_types, rules.node_labels) == (None, None)


def test_the_settings_of_the_graph_are_read(tmp_path):
    """The rule for `links` takes its types from the data, so they are
    compared with `relationship_types` when a record is read."""
    settings = '''\
class Graph(GraphRules):
    ignore_paths = ["lookups/**", "*.JSON", "docs/site.yml"]
    nesting = "ignore"
    relationship_types = ("NEAR", "MANAGED_BY")
    node_labels = ("Seasonal",)
    foreign_relationships = "detach"
'''
    rules = rules_of(
        tmp_path,
        {"agencies.py": AGENCIES, "graph.py": settings, "refuges.py": REFUGES},
    )

    assert rules.ignore_paths == ("lookups/**", "*.JSON", "docs/site.yml")
    assert rules.nesting == "ignore"
    assert rules.relationship_types == {"NEAR", "MANAGED_BY"}
    assert rules.node_labels == {"Seasonal"}
    assert rules.foreign_relationships == "detach"


@pytest.mark.parametrize(
    "setting, message",
    [
        ('ignore_paths = "lookups/**"', "ignore_paths must be a tuple of names, got the text"),
        ('ignore_paths = ("lookups/",)', "ignore_paths holds 'lookups/', which covers no data file"),
        ('ignore_paths = ("**/lookups",)', "ignore_paths holds '**/lookups', which covers no data"),
        ('ignore_paths = ("/lookups/**",)', "ignore_paths holds '/lookups/**', which covers no data"),
        ('ignore_paths = ("./a.yaml",)', "ignore_paths holds './a.yaml', which covers no data file"),
        ('nesting = "NEAR"', 'nesting must be a rule such as ParentEdge("PARENT_OF", start="parent")'),
        (
            'nesting = ParentEdge("HAS_TRACK", parent=Label("Refuge"), start="parent")',
            "nesting has a parent, and it speaks for every pair that no manifest names",
        ),
        ('relationship_types = ("HAS TRACK",)', "relationship_types holds 'HAS TRACK', and each"),
        ('node_labels = ("_Staged",)', "node_labels holds '_Staged', and each has to be a name"),
        ("foreign_relationships = True", 'foreign_relationships must be "fail" or "detach"'),
        ('nestng = "fail"', "nestng is no setting of GraphRules; nesting is one"),
        ('reader = "strict"', "reader is no setting of GraphRules; the settings are ignore_paths,"),
    ],
)
def test_a_setting_of_the_graph_that_cannot_work_is_refused(
    tmp_path,
    setting,
    message,
):
    (error,) = refusals(tmp_path, {"graph.py": f"class Graph(GraphRules):\n    {setting}\n"})

    assert error.startswith(f"manifests/graph.py: Graph.{message}")


def test_a_graph_rules_class_that_fails_when_it_is_made_is_one_error(tmp_path):
    fails = '''\
class Graph(GraphRules):
    def __init__(self):
        raise LookupError("no settings here")
'''

    assert refusals(tmp_path, {"graph.py": fails}) == [
        "manifests/graph.py: Graph could not be instantiated: LookupError: no settings here"
    ]


def test_a_second_graph_rules_class_is_refused(tmp_path):
    second = "class Reserves(GraphRules):\n    pass\n"
    (error,) = refusals(
        tmp_path,
        {"graph.py": "class Graph(GraphRules):\n    pass\n", "reserves.py": second},
    )

    assert error == (
        "manifests/reserves.py: declares GraphRules a second time: Graph in manifests/graph.py and "
        "Reserves in manifests/reserves.py; a repository has one such class, so move the settings of "
        "both into it"
    )


# --- attributes of a manifest ---------------------------------------------------


def manifest(body: str) -> dict[str, str]:
    """A module with one manifest for data files whose class holds `body`."""
    return {
        "tracks.py": f'''\
class Tracks(NodeManifest):
    label = "Track"
    {body}

    def matches(self, ctx):
        return ctx.path.startswith("tracks/")
'''
    }


@pytest.mark.parametrize(
    "body, message",
    [
        ('labels = ("Place", "Track")', "labels is set, and so is label; set one of the two"),
        ('label = None; labels = "Track"', "labels must be a tuple of names, got the text 'Track'"),
        ('label = None; labels = ("Track", "Long Track")', "labels holds 'Long Track', and each"),
        ("label = None; labels = ()", 'label is missing; write label = "Refuge", or labels ='),
        ('layout = "track.yaml"', 'layout must be File(), Folder("refuge.yaml", ...) or any_of('),
        ('layout = any_of("tracks")', 'layout must be File(), Folder("refuge.yaml", ...) or any_of('),
        (
            'parent_edges = [EdgeRule("near", "NEAR")]',
            "parent_edges must be a list of ParentEdge, and holds EdgeRule(field='near'",
        ),
        ('edges = (EdgeRule("near", "NEAR"))', "edges is one EdgeRule; write a list, as in [EdgeRule"),
        ('edges = {"near": "NEAR"}', "edges must be a list of EdgeRule, got {'near': 'NEAR'}"),
        ('label = ("Place", "Track")', "label holds one label, got ('Place', 'Track'); `labels` takes"),
        ('nesting = "ignore"', "nesting is a setting of the class that extends GraphRules, and of no"),
        (
            'on_missing = "defer"',
            "on_missing is an argument of EdgeRule, and no attribute of a manifest; give it to each EdgeRule(...)",
        ),
        ("optional = True", "optional is an argument of Part, and no attribute of a manifest; give it to each Part("),
        ('parent_required = "yes"', "parent_required must be True, False or a method (self, ctx)"),
        ("parent_required = lambda self: True", "parent_required is called with (ctx), and takes"),
        ('flatten = "address"', "flatten must be a tuple of names, got the text 'address'"),
        (
            'flatten = ("address.at",)',
            "flatten names the field 'address.at'; write 'address', which takes each mapping in it too. For a mapping "
            "in the entries of a list, write its values as fields of the entry, such as since_year, and name them in "
            "props_from. `project` reads a field whose own name holds a dot or a bracket",
        ),
        (
            'flatten = ("managers[].since",)',
            "flatten names the field 'managers[].since'; write 'managers', which takes each mapping in it too. For a "
            "mapping in the entries of a list, write its values as fields of the entry",
        ),
        (
            'flatten = {"managers[]": ""}',
            "flatten names the field 'managers[]'; write 'managers', which takes each mapping in it too. For a "
            "mapping in the entries of a list, write its values as fields of the entry",
        ),
        ('flatten = (".address",)', "flatten names the field '.address', and takes one name"),
        ('flatten = ("size [km]",)', "flatten names the field 'size [km]', and takes one name, where this is a path"),
        ('flatten = {"address": None}', "flatten must give each field a prefix that is text"),
        (
            'flatten = {"address": "at`"}',
            "flatten gives the values in 'address' the prefix 'at`', and a name cannot hold a backtick, a backslash "
            "or a character that does not print",
        ),
        ('flatten = ("the `gate`",)', "flatten gives the values in 'the `gate`' the prefix 'the `gate`_', and a name"),
        ('ignore_fields = "notes"', "ignore_fields must be a tuple of names, got the text 'notes'"),
        (
            "project = lambda self, node: None",
            "project is called with (ctx, node), and takes (node); write `def project(self, ctx, node)`",
        ),
    ],
)
def test_an_attribute_that_cannot_work_is_refused(tmp_path, body, message):
    (error,) = refusals(tmp_path, manifest(body))

    assert error.startswith(f"manifests/tracks.py: Tracks.{message}")


@pytest.mark.parametrize(
    "path, meant",
    [("tags[]", "tags"), ("sources[].tags[]", "sources[].tags"), ("grid[][]", "grid")],
)
def test_a_path_to_the_entries_of_a_list_is_refused_with_that_of_the_list(
    tmp_path,
    path,
    meant,
):
    assert refusals(tmp_path, manifest(f'ignore_fields = ("notes", "{path}")')) == [
        f"manifests/tracks.py: Tracks.ignore_fields holds '{path}'; write '{meant}', also for a field that holds a list"
    ]


@pytest.mark.parametrize(
    "record, path",
    [
        ({"p.m.": {"from": "13:00"}}, "p.m."),
        ({"length [km]": {"up": 3, "down": 5}}, "length [km]"),
        ({"length[1]": {"up": 3, "down": 5}}, "length[1]"),
        ({"contact": {"near": "track-fern", "Tel.": "5550134"}}, "contact.Tel."),
        ({"contact": {"near": "track-fern", ".htaccess": "none"}}, "contact..htaccess"),
        ({"links": [{"to": "track-fern", "way.info": "wet"}]}, "links[].way.info"),
    ],
)
def test_the_path_that_a_plan_says_to_ignore_leaves_the_field_out(
    tmp_path,
    record,
    path,
):
    """Whatever the own name of the field is: the loader takes a dot at its
    start and at its end too."""
    rules = """
class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    edges = [EdgeRule("contact.near", "NEAR"), EdgeRule("links", "LINKS_TO", key_from="to")]
    ignore_fields = IGNORED

    def matches(self, ctx):
        return ctx.path.startswith("tracks/")
"""
    track = json.dumps({"id": "track-fern", **record})
    before, after = (
        compiled(tmp_path, {"manifests/tracks.py": rules.replace("IGNORED", ignored), "tracks/fern.json": track})
        for ignored in ("()", f'("{path}",)')
    )
    [error] = before.errors

    assert f'ignore_fields = ("{path}",) leaves it out' in error.detail
    assert not after.errors
    assert dict(after.graph.nodes["track-fern"].props) == {"id": "track-fern"}


@pytest.mark.parametrize(
    "method, message",
    [
        (
            "",
            "is missing, and a kind without a layout has data files as its records and says which ones, such as "
            '`def matches(self, ctx)` with `return ctx.path.startswith("refuges/")`. A kind whose records are folders '
            'has `layout = Folder("refuge.yaml")` and needs no `matches`',
        ),
        ("layout = File()", "is missing, and a manifest whose layout takes a data file says which files"),
        ("matches = 'tracks/'", "must be a function that takes (ctx), got 'tracks/'"),
        ("def matches(ctx): return True", "is called with (ctx), and takes ()"),
        ("async def matches(self, ctx): return True", "is an `async def`, and nothing awaits"),
        ("def matches(self, ctx): yield True", "holds a `yield`, so a call of it runs none of its"),
    ],
)
def test_a_manifest_for_data_files_needs_a_matches_that_can_answer(
    tmp_path,
    method,
    message,
):
    text = f'class Tracks(NodeManifest):\n    label = "Track"\n    identity = FieldIdentity("id")\n    {method}\n'
    (error,) = refusals(tmp_path, {"tracks.py": text})

    assert error.startswith(f"manifests/tracks.py: Tracks.matches {message}")


def test_a_manifest_that_adds_a_label_says_to_which_records(tmp_path):
    seasonal = 'class Seasonal(NodeManifest):\n    label = "Seasonal"\n'
    (error,) = refusals(tmp_path, {"tracks.py": seasonal})

    assert error.startswith(
        "manifests/tracks.py: Seasonal.matches is missing, and a manifest without an identity and a layout says "
        "which records of other manifests get its label"
    )


@pytest.mark.parametrize(
    "body, close",
    [
        ('lables = ("Track",)', "labels"),
        ('Label = "Track"', "label"),
        ("edge = []", "edges"),
        ("parent_edge = []", "parent_edges"),
        ("parentRequired = True", "parent_required"),
        ('ignorefields = ("notes",)', "ignore_fields"),
        ("def match(self, ctx): return False", "matches"),
        ("def projcet(self, ctx, node): pass", "project"),
        ("def parent_require(self, ctx): return True", "parent_required"),
    ],
)
def test_a_misspelled_attribute_is_refused_with_the_name_it_is_close_to(
    tmp_path,
    body,
    close,
):
    """It would be an attribute of the author's own, and the rule that it
    states would be missing without a message."""
    (error,) = refusals(tmp_path, manifest(body))
    written = body.removeprefix("def ").partition("(")[0].partition(" =")[0]

    assert error == (
        f"manifests/tracks.py: Tracks.{written} is no attribute of a manifest, and {close} is; a "
        "helper of your own needs another name"
    )


@pytest.mark.parametrize(
    "body, misspelled",
    [
        ('lable = "Track"\n    def matches(self, ctx): return True', "lable"),
        ('Labels = ("Track",)\n    def matches(self, ctx): return True', "Labels"),
        ('label = "Track"\n    def match(self, ctx): return True', "match"),
        ('label = "Track"\n    identety = FieldIdentity("id")', "identety"),
        ('label = "Track"\n    identity = FieldIdentity("id")\n    layot = Folder("track.yaml")', "layot"),
    ],
)
def test_what_is_missing_under_a_misspelled_name_is_one_error(
    tmp_path,
    body,
    misspelled,
):
    (error,) = refusals(tmp_path, {"tracks.py": f"class Tracks(NodeManifest):\n    {body}\n"})

    assert error.startswith(f"manifests/tracks.py: Tracks.{misspelled} is no attribute of a manifest")


@pytest.mark.parametrize(
    "body, refused",
    [
        ('identity = "id"', ["identity"]),
        ('layout = "track.yaml"', ["layout"]),
        ('identity = FieldIdentity("id")\n    layout = "track.yaml"', ["layout"]),
        ('identity = "id"\n    layout = File()', ["identity", "matches"]),
    ],
)
def test_a_missing_matches_is_no_second_error_beside_a_refused_value(
    tmp_path,
    body,
    refused,
):
    """Whether the manifest needs one depends on the value that was meant. A
    `File` needs one in each case."""
    errors = refusals(tmp_path, {"tracks.py": f'class Tracks(NodeManifest):\n    label = "Track"\n    {body}\n'})

    assert [
        error.split()[1]
        for error in errors
    ] == [
        f"Tracks.{attribute}"
        for attribute in refused
    ]


def test_a_helper_with_a_close_name_does_not_hide_what_is_missing(tmp_path):
    """`lable` is a method here, and so no attempt at `label`."""
    body = "def lable(self): return 1\n    def matches(self, ctx): return True"
    (error,) = refusals(tmp_path, {"tracks.py": f"class Tracks(NodeManifest):\n    {body}\n"})

    assert "Tracks.label is missing" in error


@pytest.mark.parametrize(
    "body",
    [
        "def edge(self): pass",
        "def nesting(self): pass",
        'folder = "tracks/"',
        "def level(self): pass",
        "table = {}",
        "pages = 3",
        '_label = "Track"',
    ],
)
def test_a_helper_of_the_author_has_any_other_name(tmp_path, body):
    assert len(rules_of(tmp_path, manifest(body)).manifests) == 1


# --- base classes ---------------------------------------------------------------

RECORD = '''\
class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")
    folder = None

    def matches(self, ctx):
        return ctx.path.startswith(self.folder)


'''
EXTENDS_RECORD = RECORD + '''\
class Agencies(Record):
    label = "Agency"
    folder = "agencies/"


class Regions(Record):
    label = "Region"
    folder = "regions/"
'''


def test_an_abstract_class_is_no_manifest_and_its_subclasses_are(tmp_path):
    rules = rules_of(tmp_path, {"places.py": EXTENDS_RECORD})

    assert [
        (loaded.qualname, loaded.identity)
        for loaded in rules.manifests
    ] == [
        ("places.Agencies", FieldIdentity("id")),
        ("places.Regions", FieldIdentity("id")),
    ]


def test_a_module_can_hold_abstract_classes_alone(tmp_path):
    assert rules_of(tmp_path, {"record.py": RECORD}).manifests == ()


@pytest.mark.parametrize("label", ['label = "Record"', 'labels = ("Record",)'])
def test_an_abstract_class_with_a_label_is_refused(tmp_path, label):
    text = RECORD.replace("folder = None", label)
    (error,) = refusals(tmp_path, {"record.py": text})

    assert "is set, and a class with abstract=True puts no label on a node" in error


def test_another_keyword_than_abstract_is_named_in_the_error(tmp_path):
    (error,) = refusals(tmp_path, {"record.py": RECORD.replace("abstract", "abstrct")})

    assert "got an unexpected keyword argument 'abstrct'" in error


def test_a_base_class_without_a_label_is_told_about_abstract(tmp_path):
    (error,) = refusals(tmp_path, {"record.py": RECORD.replace(", abstract=True", "")})

    assert "Record.label is missing" in error
    assert "`class Record(NodeManifest, abstract=True)`" in error


def test_a_mistake_in_a_base_class_is_one_error(tmp_path):
    """Both manifests inherit it, and the author corrects it once."""
    wrong = 'folder = None\n    parent_required = "yes"\n    lables = ("Record",)'
    errors = refusals(tmp_path, {"places.py": EXTENDS_RECORD.replace("folder = None", wrong)})

    assert [
        error.partition(", ")[0]
        for error in errors
    ] == [
        "manifests/places.py: Record.lables is no attribute of a manifest",
        "manifests/places.py: Record.parent_required must be True",
    ]


def test_a_wrong_rule_that_two_manifests_inherit_is_one_error(tmp_path):
    rule = 'folder = None\n    edges = [EdgeRule("near", "NEAR", target="tracks")]'
    (error,) = refusals(tmp_path, {"places.py": EXTENDS_RECORD.replace("folder = None", rule)})

    assert error.startswith(
        'manifests/places.py: Agencies.edges: EdgeRule("near", "NEAR"): target "tracks"'
    )


def test_a_mistake_in_a_constructor_is_named_at_the_class_that_makes_it(
    tmp_path,
):
    """The base class has the attribute too, with a value that is right."""
    own = '''label = "Region"

    def __init__(self):
        self.parent_required = "yes"
'''
    text = EXTENDS_RECORD.replace("folder = None", "parent_required = True")
    (error,) = refusals(tmp_path, {"places.py": text.replace('label = "Region"', own)})

    assert error.startswith("manifests/places.py: Regions.parent_required must be True, False or a method (self, ctx)")


# --- which nodes a rule takes ---------------------------------------------------


def with_target(target: str, more: str = "") -> dict[str, str]:
    """Modules for refuges, tracks and agencies, and a rule with a target."""
    alerts = f'''\
class Closures(NodeManifest):
    label = "Closure"
    edges = [EdgeRule("place", "CLOSES", target={target})]

    def matches(self, ctx):
        return ctx.path.startswith("closures/")
'''

    return {
        "agencies.py": AGENCIES,
        "closures.py": more + alerts,
        "places.py": EXTENDS_RECORD.replace("Agencies", "Reserves").replace('"Agency"', '"Reserve"'),
        "refuges.py": REFUGES,
        "tracks.py": TRACKS,
    }


CAMPS = '''\
class Camps(NodeManifest):
    labels = ("Place", "Camp")
    layout = Folder("camp.yaml")


'''


@pytest.mark.parametrize(
    "target, text, alternatives",
    [
        ("Camps", "Camp:Place", [{"Camp", "Place"}]),
        ('Label("Track")', "Track", [{"Track"}]),
        ('"tracks"', "Place:Track", [{"Place", "Track"}]),
        ('"places"', "Reserve or Region", [{"Reserve"}, {"Region"}]),
        (
            'any_of("places", Label("Track"), Label("Reserve"))',
            "Reserve or Region or Track",
            [{"Reserve"}, {"Region"}, {"Track"}],
        ),
        ('Label("Seasonal")', "Seasonal", [{"Seasonal"}]),
    ],
)
def test_a_target_stands_for_sets_of_labels(
    tmp_path,
    target,
    text,
    alternatives,
):
    graph = 'class Graph(GraphRules):\n    node_labels = ("Seasonal",)\n'
    rules = rules_of(tmp_path, {**with_target(target, CAMPS), "graph.py": graph})
    (closures,) = [
        loaded
        for loaded in rules.manifests
        if loaded.qualname == "closures.Closures"
    ]
    gate = rules.gates[closures.edges[0].target]

    assert gate.text == text
    assert list(gate.any) == alternatives


def test_a_node_passes_a_target_with_every_label_of_one_alternative(tmp_path):
    gate = rules_of(tmp_path, with_target('any_of("tracks", "refuges")')).gate(
        any_of("tracks", "refuges")
    )

    assert gate.passes({"Place", "Track", "Seasonal"})
    assert gate.passes(["Refuge"])
    assert not gate.passes({"Place"})


NO_MODULE = "names no module under manifests/ that has a manifest"


@pytest.mark.parametrize(
    "target, message",
    [
        ('"agency"', f'"agency" {NO_MODULE}'),
        ('"graph"', f'"graph" {NO_MODULE}'),
        ('"track"', f'"track" {NO_MODULE}; tracks is close'),
        ('"camps"', f'"camps" {NO_MODULE}; "reserves/camps" is one'),
        ('"manifests/tracks.py"', f'"manifests/tracks.py" {NO_MODULE}; "tracks" is one'),
        ('"tracks.Tracks"', f'"tracks.Tracks" {NO_MODULE}; "tracks" is one'),
        ('"Refuge"', f'"Refuge" {NO_MODULE}; Refuge is a label, which is Label("Refuge")'),
        (
            'Label("Trakc")',
            'Label("Trakc") names a label that no manifest gives and that node_labels does not '
            "list; Track is close",
        ),
        ("Untold", "Untold is a class that is no manifest of this commit"),
        (
            'any_of("lakes", "refuges", Label("Lake"))',
            f'"lakes" {NO_MODULE}; Label("Lake") names a label that no manifest gives and that '
            "node_labels does not list",
        ),
    ],
)
def test_a_target_that_leads_to_no_manifest_is_refused(
    tmp_path,
    target,
    message,
):
    untold = 'Untold = type("Untold", (NodeManifest,), {"label": "Untold"})\nKEPT = [Untold]\n'
    keeps = f"{untold}del Untold\n\n\n"
    modules = with_target(target.replace("Untold", "KEPT[0]"), keeps) | {"reserves/camps.py": CAMPS}
    (error,) = refusals(tmp_path, modules)

    assert error == (
        f'manifests/closures.py: Closures.edges: EdgeRule("place", "CLOSES"): target {message}'
    )


def test_a_rule_that_takes_its_type_from_the_data_is_named_by_its_field(
    tmp_path,
):
    refuges = REFUGES.replace('type_from="type"', 'type_from="type", target="lakes"')
    (error,) = refusals(tmp_path, {"agencies.py": AGENCIES, "refuges.py": refuges})

    assert error == (
        f'manifests/refuges.py: Refuges.edges: EdgeRule("links"): target "lakes" {NO_MODULE}'
    )


def test_an_abstract_class_is_no_target(tmp_path):
    (error,) = refusals(tmp_path, with_target("Record", RECORD))

    assert "target is Record, a class with abstract=True, which has no labels" in error


@pytest.mark.parametrize("target", ["Camps", '"closures"', 'Label("Camp")'])
def test_a_manifest_with_a_wrong_label_is_not_reported_as_missing_too(
    tmp_path,
    target,
):
    camps = CAMPS.replace('("Place", "Camp")', '("Camp", "Camp Spot")')
    (error,) = refusals(tmp_path, with_target(target, camps))

    assert error.startswith("manifests/closures.py: Camps.labels holds 'Camp Spot'")


def test_a_wrong_target_is_reported_beside_other_problems(tmp_path):
    """The classes with the problems have labels, so nothing hides a label
    that no class gives."""
    camps = CAMPS.replace('layout = Folder("camp.yaml")', 'layout = Folder("camp.yaml"); edges = 1')
    graph = "class Graph(GraphRules):\n    foreign_relationships = True\n"
    errors = refusals(tmp_path, {**with_target('Label("Trakc")', camps), "graph.py": graph})

    assert [
        error.partition(" must")[0].partition(" names")[0]
        for error in errors
    ] == [
        "manifests/closures.py: Camps.edges",
        'manifests/closures.py: Closures.edges: EdgeRule("place", "CLOSES"): target Label("Trakc")',
        "manifests/graph.py: Graph.foreign_relationships",
    ]


def test_a_manifest_reports_its_other_problems_beside_a_wrong_label(tmp_path):
    errors = refusals(tmp_path, manifest('label = "Long Track"; parent_required = "yes"'))

    assert [
        error.partition(" must")[0]
        for error in errors
    ] == ["manifests/tracks.py: Tracks.label", "manifests/tracks.py: Tracks.parent_required"]


@pytest.mark.parametrize(
    "graph, message",
    [
        ('    node_labels = "Seasonal"\n', "Graph.node_labels must be a tuple of names"),
        (
            '    node_labels = ("Seasonal",)\n\n\nclass Reserves(GraphRules):\n    pass\n',
            "declares GraphRules a second time",
        ),
        (
            '    node_labels = ("Seasonal",)\n\n    def __init__(self):\n        1 / 0\n',
            "Graph could not be instantiated",
        ),
    ],
)
def test_a_label_can_be_in_a_list_that_was_not_read(tmp_path, graph, message):
    modules = {**with_target('Label("Seasonal")'), "graph.py": f"class Graph(GraphRules):\n{graph}"}
    (error,) = refusals(tmp_path, modules)

    assert error.startswith(f"manifests/graph.py: {message}")


def test_the_parent_of_a_parent_edge_is_checked_as_a_target_is(tmp_path):
    (error,) = refusals(tmp_path, {"tracks.py": TRACKS})

    assert error == (
        'manifests/tracks.py: Tracks.parent_edges: ParentEdge("HAS_TRACK"): parent "refuges" '
        f"{NO_MODULE}"
    )


def test_a_target_can_be_named_while_a_rule_runs(tmp_path):
    """`node.refer` takes a target that no declared rule has."""
    rules = rules_of(tmp_path, with_target("None"))

    assert rules.gate(None) is None
    assert rules.gate(Label("Track")).text == "Track"

    with pytest.raises(ValueError, match="tracks is close"):
        rules.gate("track")

    with pytest.raises(ValueError, match="target is a tuple; any_of"):
        rules.gate(("tracks", "refuges"))


# --- what manifests declare together --------------------------------------------


def alerts(*pieces: str) -> dict[str, str]:
    """Modules with a second manifest for the marker `refuge.yaml`."""
    second = f'''\
class Alerts(NodeManifest):
    label = "Alert"
    layout = Folder("refuge.yaml", {", ".join(pieces)})
'''

    return {"agencies.py": AGENCIES, "alerts.py": second, "refuges.py": REFUGES}


@pytest.mark.parametrize(
    "piece, other",
    [
        ('Part("history.yaml", into="history")', 'Ignored("history.yaml")'),
        ('Part("contact.yaml", into="contact")', 'Part("contact.yaml")'),
        ('Ignored("contact.yaml")', 'Part("contact.yaml")'),
    ],
)
def test_two_manifests_of_one_marker_name_a_file_the_same_way(
    tmp_path,
    piece,
    other,
):
    assert refusals(tmp_path, alerts(piece)) == [
        f"manifests/refuges.py: refuges.Refuges has {other} in the layout of refuge.yaml, and "
        f"alerts.Alerts has {piece}; manifests with one marker name a file the same way"
    ]


def test_a_part_can_be_optional_for_one_of_two_manifests(tmp_path):
    assert len(rules_of(tmp_path, alerts('Part("contact.yaml")')).manifests) == 3


def test_a_type_that_the_list_leaves_out_is_refused_at_its_rule(tmp_path):
    graph = '''\
class Graph(GraphRules):
    relationship_types = ("MANAGED_BYE", "NEAR", "PARENT_OF")
'''
    modules = {
        "agencies.py": AGENCIES,
        "graph.py": graph,
        "refuges.py": REFUGES,
        "tracks.py": TRACKS,
    }

    assert refusals(tmp_path, modules) == [
        'manifests/refuges.py: Refuges.edges: EdgeRule("managers", "MANAGED_BY") gives '
        "relationships of the type MANAGED_BY, which relationship_types leaves out; MANAGED_BYE "
        "is close",
        'manifests/tracks.py: Tracks.parent_edges: ParentEdge("HAS_TRACK") gives relationships of '
        "the type HAS_TRACK, which relationship_types leaves out",
    ]


def test_the_type_of_nesting_has_to_be_in_the_list_too(tmp_path):
    graph = 'class Graph(GraphRules):\n    relationship_types = ("NEAR",)\n'
    (error,) = refusals(tmp_path, {"graph.py": graph})

    assert error == (
        "manifests/graph.py: Graph.nesting gives relationships of the type PARENT_OF, which "
        "relationship_types leaves out; list it, or set nesting to a ParentEdge with a listed "
        'type, to "fail" or to "ignore"'
    )


# --- the rules id ---------------------------------------------------------------


@pytest.fixture
def installed(tmp_path, monkeypatch) -> Path:
    """A folder of installed packages. `reserve_kit.walks` imports
    `reserve_words`."""
    folder = tmp_path / "installed"
    texts = {
        "reserve_kit/__init__.py": "",
        "reserve_kit/walks.py": "import reserve_words\n\nSIZE = 3\n",
        "reserve_kit/data/words.txt": "track\n",
        "reserve_words.py": "",
    }

    for path, text in texts.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)

    monkeypatch.syspath_prepend(str(folder))

    yield folder

    forget_packages()


def forget_packages() -> None:
    """Leave the packages of a test unloaded, as in a new process."""
    fingerprint._digest.cache_clear()

    for name in list(sys.modules):
        if name.partition(".")[0] in ("reserve_kit", "reserve_words"):
            del sys.modules[name]


def test_the_id_follows_the_manifests_and_no_data_file(tmp_path):
    rules = {"manifests/agencies.py": IMPORTS + AGENCIES}
    repo, first, second = graph_repo(
        tmp_path,
        {**rules, "agencies/a.yaml": "id: b\n"},
        parent_files={**rules, "agencies/a.yaml": "id: a\n"},
    )
    changed, _, third = graph_repo(
        tmp_path / "changed",
        {**rules, "manifests/notes.txt": "Read by a manifest, or by nobody.\n"},
    )
    ids = [
        load_rules(TreeView(*each)).id
        for each in ((repo, first), (repo, second), (changed, third))
    ]

    assert ids[0] == ids[1] != ids[2]


@pytest.mark.parametrize(
    "imports, path, follows",
    [
        ("import reserve_kit", "reserve_kit/walks.py", True),
        ("import reserve_kit", "reserve_kit/data/words.txt", True),
        ("import reserve_kit", "reserve_kit/__pycache__/walks.cpython-312.pyc", False),
        ("import reserve_kit.walks", "reserve_words.py", False),
        ("import reserve_words", "reserve_words.py", True),
        ("from reserve_kit.walks import SIZE", "reserve_kit/walks.py", True),
        ("import importlib\n\nkit = importlib.import_module('reserve_kit')", "reserve_kit/walks.py", True),
        ("import importlib\n\nSIZE = importlib.import_module('reserve_kit.walks').SIZE", "reserve_kit/walks.py", True),
    ],
)
def test_the_id_follows_the_files_of_the_packages_that_a_manifest_imports(
    tmp_path,
    installed,
    imports,
    path,
    follows,
):
    """A new version of a package can give another graph under the same
    manifests."""
    tree = committed(tmp_path, {"agencies.py": f"{imports}\n\n\n{AGENCIES}"})
    before = load_rules(tree).id
    assert load_rules(tree).id == before

    forget_packages()
    (installed / path).parent.mkdir(exist_ok=True)
    (installed / path).write_text("SIZE = 4\n")

    assert (load_rules(tree).id != before) is follows


@pytest.mark.parametrize(
    "statement",
    [
        "import reserve_kit",
        "importlib.import_module('reserve_kit.walks')",
        "importlib.import_module('.walks', 'reserve_kit')",
        "importlib.import_module(name='reserve_kit.walks')",
        "__import__('reserve_kit')",
    ],
)
def test_the_id_follows_a_package_that_only_a_method_imports(
    tmp_path,
    installed,
    statement,
):
    inside = AGENCIES.replace("return ctx", f"{statement}\n\n        return ctx")
    tree = committed(tmp_path, {"agencies.py": f"import importlib\n\n\n{inside}"})
    before = load_rules(tree).id
    forget_packages()
    (installed / "reserve_kit" / "data" / "words.txt").write_text("walk\n")

    assert load_rules(tree).id != before


@pytest.mark.parametrize(
    "statement",
    [
        "if False:\n    import helpers",
        "try:\n    import helpers\nexcept ImportError:\n    helpers = None",
        "import importlib\n\ntry:\n    importlib.import_module('helpers')\nexcept ImportError:\n    pass",
        "sys.modules['helpers.rules'] = sys.modules[__name__]\nfrom helpers.rules import sys",
    ],
    ids=["an import that never runs", "a refused import", "one of importlib", "a second name with a dot"],
)
def test_the_id_follows_no_file_of_the_working_directory(
    tmp_path,
    monkeypatch,
    statement,
):
    """Python looks for `helpers` in the folder in which `gse` runs. The files
    there can differ while the commit is the same."""
    sys.modules.pop("helpers", None)  # of the case before
    tree = committed(tmp_path, {"agencies.py": f"import sys\n{statement}\n\n\n{AGENCIES}"})
    before = load_rules(tree).id
    monkeypatch.syspath_prepend(str(tmp_path / "data"))
    assert load_rules(tree).id == before

    fingerprint._digest.cache_clear()
    (tmp_path / "data" / "helpers").mkdir()
    (tmp_path / "data" / "helpers" / "rules.yaml").write_text("id: a\n")
    importlib.invalidate_caches()

    assert load_rules(tree).id == before


PRINTS_THE_ID = '''\
import sys

import pygit2

from graphstage.gitio import TreeView
from graphstage.loader import load_rules

print(load_rules(TreeView(pygit2.Repository(sys.argv[1]), sys.argv[2])).id)
'''


def test_a_commit_has_one_id_whatever_the_process_loaded_before(
    tmp_path,
    installed,
):
    """A database that one process loaded takes the plan of another. The
    second commit loads more of the package that the first one imports."""
    repo, first, second = graph_repo(
        tmp_path / "data",
        {"manifests/agencies.py": f"import reserve_kit.walks\n{IMPORTS}{AGENCIES}"},
        parent_files={"manifests/agencies.py": f"import reserve_kit\n{IMPORTS}{AGENCIES}"},
    )
    orders = [(first, second), (second, first)]
    found = []

    for order in orders:
        forget_packages()
        found.append({
            ref: load_rules(TreeView(repo, ref)).id
            for ref in order
        })

    printed = {
        subprocess.run(
            [sys.executable, "-c", PRINTS_THE_ID, repo.path, str(second)],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("1", "2")
    }

    assert found[0] == found[1]
    assert printed == {found[0][second]}
