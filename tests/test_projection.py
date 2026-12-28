"""From the fields of a record to the properties and labels of its node: the
default projection, `flatten` and `ignore_fields`, and what `project` does with
the node builder."""

from __future__ import annotations

import textwrap
from datetime import date, datetime, time, timezone

import pytest

from tests.support.sources import QUILLBROOK, committed, problems

pytestmark = pytest.mark.compiler

TRACKS = """
class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return True
"""
OTTER_LOOP = "id: track-otter-loop\n"
BODY = 11  # the line of the module at which the lines that a test adds to `Tracks` begin


def track(
    tmp_path,
    fields: str,
    body: str = "",
    manifest: str = TRACKS,
    name: str = "otter.yaml",
):
    """The facts of the track `track-otter-loop` with these fields more, under
    a manifest with these lines more in its class."""
    lines = "".join(
        f"    {line}\n" if line else "\n"
        for line in body.strip("\n").splitlines()
    )
    data = committed(tmp_path, f"{manifest}\n{lines}", {name: OTTER_LOOP + fields})

    return data.facts(name)


def props(facts) -> dict:
    """The properties beside the id."""
    return {
        name: value
        for name, value in facts.props.items()
        if name != "id"
    }


# --- the default projection -------------------------------------------------------


def test_each_field_becomes_a_property_with_the_type_that_the_file_gives(
    tmp_path,
):
    facts = track(
        tmp_path,
        """
name: Otter Loop
length_km: 2.4
steps: 31
seasonal: false
opened: 1987-05-02
surveyed: 2026-11-02T09:00:00Z
gate_opens: 09:30
tags: [wetland, heron]
""",
    )

    assert problems(facts) == []
    assert props(facts) == {
        "name": "Otter Loop",
        "length_km": 2.4,
        "steps": 31,
        "seasonal": False,
        "opened": date(1987, 5, 2),
        "surveyed": datetime(2026, 11, 2, 9, tzinfo=timezone.utc),
        "gate_opens": time(9, 30),
        "tags": ["wetland", "heron"],
    }
    assert type(facts.props["tags"]) is list
    assert facts.origins["tags"] == "otter.yaml: tags"


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("closed:", "closed: has no value; leave the field out"),
        ("tags: []", "tags: is an empty list; leave the field out"),
        ("tags: [1, 2.5]", "tags: is a list of several types (fraction, whole number); write the whole"),
        ("tags: [heron, null]", "tags: is a list that holds an empty value"),
        (
            "shape: [[1, 2], [3, 4]]",
            "shape: is a list that holds lists, and a property holds one value or a list of values. "
            '`project` can make properties of it, and ignore_fields = ("shape",) leaves it out',
        ),
        ("shape: [{lat: 1}, [2]]", "shape: is a list that holds lists, and a property holds one value"),
        (
            "offices: [{village: Marsh}, 2]",
            "offices: is a list that holds a mapping, and a property holds one value or a list of values. "
            '`project` can make properties of it, and ignore_fields = ("offices",) leaves it out',
        ),
        ("address: {}", "address: is an empty mapping; leave the field out"),
    ],
)
def test_a_value_that_no_property_holds_is_one_problem_at_its_field(
    tmp_path,
    field,
    message,
):
    facts = track(tmp_path, f"name: Otter Loop\n{field}\n")

    [problem] = problems(facts)
    assert problem.startswith(f"BAD_VALUE otter.yaml: {message}")
    assert props(facts) == {"name": "Otter Loop"}


@pytest.mark.parametrize(
    ("name", "code", "message"),
    [
        ("_key", "RESERVED_NAME", "names the property _key, which graphstage writes for itself"),
        ("_staged", "RESERVED_NAME", "names the property _staged, which graphstage writes for itself"),
        ("a`b", "BAD_VALUE", "names the property 'a`b', and a name cannot hold a backtick"),
    ],
)
def test_a_field_whose_name_no_property_can_have_is_a_problem(
    tmp_path,
    name,
    code,
    message,
):
    [problem] = problems(track(tmp_path, f'"{name}": 1\n'))

    assert problem.startswith(f"{code} otter.yaml: {name}: {message}")


def test_one_run_shows_every_value_that_does_not_fit(tmp_path):
    facts = track(tmp_path, "closed:\ntags: []\nlength_km: 2.4\nmixed: [1, a]\n")

    assert [
        found.place
        for found in facts.problems
    ] == ["closed", "tags", "mixed"]
    assert props(facts) == {"length_km": 2.4}


def test_a_text_that_is_the_path_of_a_data_file_is_a_property_and_a_path_reference(
    tmp_path,
):
    facts = track(tmp_path, "startsAt: tracks/heron.yaml\nmap: heron.png\nalso: [a.yaml]\n")
    [reference] = facts.paths

    assert (reference.type, reference.path) == ("STARTS_AT", "tracks/heron.yaml")
    assert (reference.file, reference.place) == ("otter.yaml", "startsAt")
    assert facts.props["startsAt"] == "tracks/heron.yaml"


def test_a_field_that_a_rule_reads_gives_no_path_reference(tmp_path):
    facts = track(tmp_path, "near: heron.yaml\n", 'edges = [EdgeRule("near", "NEAR")]')

    assert facts.paths == ()
    assert facts.props["near"] == "heron.yaml"


# --- flatten and ignore_fields ----------------------------------------------------


def test_flatten_gives_a_property_for_each_name_of_a_mapping(tmp_path):
    fields = "address: {street: 4 Pennywhistle Lane, village: Tamberly}\n"

    assert props(track(tmp_path, fields, 'flatten = ("address",)')) == {
        "address_street": "4 Pennywhistle Lane",
        "address_village": "Tamberly",
    }
    assert props(track(tmp_path, fields, 'flatten = {"address": ""}')) == {
        "street": "4 Pennywhistle Lane",
        "village": "Tamberly",
    }


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ("address: 4 Pennywhistle Lane", "address: is text, and flatten takes a mapping"),
        ("address:", "address: has no value; leave the field out"),
        ("address: {street: [{name: Lane}]}", "address.street: is a list of mappings, and a property holds one"),
        ("address: {street: }", "address.street: has no value; leave the field out"),
    ],
)
def test_what_flatten_cannot_take_is_a_problem(tmp_path, fields, message):
    [problem] = problems(track(tmp_path, f"{fields}\n", 'flatten = ("address",)'))

    assert problem.startswith(f"BAD_VALUE otter.yaml: {message}")


def test_a_flattened_name_that_another_field_has_is_a_conflict(tmp_path):
    facts = track(
        tmp_path,
        "address_street: Dike Row\naddress: {street: 4 Pennywhistle Lane}\n",
        'flatten = ("address",)',
    )

    assert problems(facts) == [
        "PROPERTY_CONFLICT otter.yaml: address.street: the property address_street gets "
        "'4 Pennywhistle Lane' here and 'Dike Row' from otter.yaml: address_street"
    ]


def test_ignore_fields_leaves_out_a_name_of_a_flattened_mapping(tmp_path):
    facts = track(
        tmp_path,
        "address: {street: 4 Pennywhistle Lane, village: Tamberly, at: {lat: 1.5}}\n",
        'flatten = ("address",)\nignore_fields = ("address.street", "address.at")',
    )

    assert problems(facts) == []
    assert props(facts) == {"address_village": "Tamberly"}


def test_a_flattened_field_can_give_a_relationship_too(tmp_path):
    facts = track(
        tmp_path,
        "entrance: {lane: lane-dike, lat: 1.5}\n",
        'flatten = ("entrance",)\nedges = [EdgeRule("entrance", "STARTS_AT", key_from="lane")]',
    )

    assert problems(facts) == []
    assert props(facts) == {"entrance_lane": "lane-dike", "entrance_lat": 1.5}
    assert [
        (stated.type, stated.other)
        for stated in facts.statements
    ] == [("STARTS_AT", "lane-dike")]


def test_project_can_read_what_flatten_leaves_nested(tmp_path):
    body = """
flatten = ("address",)

def project(self, ctx, node):
    super().project(ctx, node)
    node.set("floors", len(ctx.data()["address"]["rooms"]), at="address.rooms")
"""

    assert props(track(tmp_path, "address: {village: Tamberly, rooms: [{floor: 1}, {floor: 2}]}\n", body)) == {
        "address_village": "Tamberly",
        "floors": 2,
    }


def test_an_ignored_field_is_left_out_whatever_it_holds(tmp_path):
    facts = track(
        tmp_path,
        "notes: [{by: warden}]\nclosed:\nname: Otter Loop\n",
        'ignore_fields = ("notes", "closed")',
    )

    assert problems(facts) == []
    assert props(facts) == {"name": "Otter Loop"}


# --- how to take a nested value -----------------------------------------------------


def test_the_message_for_a_mapping_shows_the_flatten_that_takes_it(tmp_path):
    fields = "address: {street: 4 Pennywhistle Lane, village: Tamberly}\n"
    [problem] = track(tmp_path, fields).problems

    assert (problem.code, problem.place) == ("BAD_VALUE", "address")
    assert problem.message == (
        "is a mapping, and a property holds one value or a list of values. "
        'flatten = ("address",) makes a property of each value in it, and '
        'ignore_fields = ("address",) leaves it out'
    )


@pytest.mark.parametrize(
    ("fields", "wanted"),
    [
        (
            """
sources:
  - {url: https://tamberly.example/a, read: 2026-01-04}
  - {url: https://tamberly.example/b, read: 2026-03-09}
""",
            {
                "sources_url": ["https://tamberly.example/a", "https://tamberly.example/b"],
                "sources_read": [date(2026, 1, 4), date(2026, 3, 9)],
            },
        ),
        (
            "contact: {phone: 555 0142, open: [{day: Monday}, {day: Friday}]}\n",
            {"contact_phone": "555 0142", "contact_open_day": ["Monday", "Friday"]},
        ),
        (
            "contact: {phone: 555 0142, office: {open: [{day: Monday}, {day: Friday}]}}\n",
            {"contact_phone": "555 0142", "contact_office_open_day": ["Monday", "Friday"]},
        ),
    ],
)
def test_the_lines_in_the_message_for_a_nested_value_take_it(
    tmp_path,
    fields,
    wanted,
):
    """They also run on a record that lacks the field."""
    flatten = 'flatten = ("contact",)\n'
    [problem] = track(tmp_path, fields, flatten).problems
    lines = "\n".join(
        line.removeprefix("    ")
        for line in problem.message.splitlines()[1:]
    )
    lines = "def project(self, ctx, node):\n    super().project(ctx, node)\n" + textwrap.indent(lines, "    ")
    taken = track(tmp_path, fields, f"{flatten}\n{lines}")

    assert problems(taken) == []
    assert props(taken) == wanted
    assert problems(track(tmp_path, "", f"{flatten}\n{lines}")) == []
    assert problems(track(tmp_path, "contact: {fax: 1}\n", f"{flatten}\n{lines}")) == []


def test_the_lines_for_a_list_leave_out_a_name_that_an_entry_lacks(tmp_path):
    """The list of that name would be shorter, and its values would stand
    beside those of other entries."""
    [problem] = track(tmp_path, "sources: [{url: a, by: warden}, {url: b}]\n").problems

    assert [
        line.strip()
        for line in problem.message.splitlines()
        if "node.set" in line
    ] == ['node.set("sources_url", [entry["url"] for entry in record["sources"]], at="sources")']


def test_the_lines_for_a_large_mapping_end_with_a_whole_loop(tmp_path):
    """The message shows eight lines at most, and a loop takes two."""
    gates = ", ".join(
        f"{name}: {{code: 17}}"
        for name in ("north", "east", "south", "west")
    )
    [problem] = track(tmp_path, f"tamberly.example/gates: {{count: 4, {gates}}}\n").problems
    lines = problem.message.splitlines()[1:]
    compile("\n".join(["def project(self, ctx, node):", *lines]), "project.py", "exec")

    assert sum(
        "for name, value in" in line
        for line in lines
    ) == 3
    assert lines[-1].strip().startswith("node.set(")


@pytest.mark.parametrize(
    ("value", "ways"),
    [
        ("[{url: a}, {by: warden}]", 'EdgeRule("sources", ..., key_from=...) makes a relationship of each entry, '),
        ("[[1, 2], [3]]", ""),
    ],
)
def test_a_list_whose_entries_share_no_name_gets_no_lines(
    tmp_path,
    value,
    ways,
):
    [problem] = track(tmp_path, f"sources: {value}\n").problems

    assert problem.message.endswith(
        f"a property holds one value or a list of values. {ways}`project` can make properties of it, and "
        'ignore_fields = ("sources",) leaves it out'
    )


def test_the_lines_for_a_group_that_no_declaration_can_name_read_any_group(
    tmp_path,
):
    """They name no field of the group, because that of another record can
    have others."""
    [problem] = track(tmp_path, "'the {office}.': {phone: 555 0142, fax: 555 0143}\n").problems

    assert problem.place == "the {office}."
    assert problem.message == (
        "is a mapping, and a property holds one value or a list of values. "
        'ignore_fields = ("the {office}.",) leaves it out, and these lines give properties, in '
        "`def project(self, ctx, node):` after `super().project(ctx, node)`:\n"
        "    record = ctx.data()\n\n"
        '    if "the {office}." in record:\n'
        '        for name, value in record["the {office}."].items():\n'
        '            node.set(f"the {{office}}._{name}", value, at=f"the {{office}}..{name}")'
    )


def test_a_group_with_a_name_that_no_property_can_have_gets_no_lines(tmp_path):
    """The properties that `flatten` and the lines give start with that name."""
    [problem] = track(tmp_path, "the `gate`: {phone: 555 0142}\n").problems

    assert problem.message == (
        "is a mapping, and a property holds one value or a list of values. "
        '`project` can make properties of it, and ignore_fields = ("the `gate`",) leaves it out'
    )


@pytest.mark.parametrize("body", ["", 'edges = [EdgeRule("tamberly.example/walks.lane", "NEAR")]'])
def test_a_field_with_a_dot_in_its_name_gets_no_advice_that_cannot_work(
    tmp_path,
    body,
):
    """`flatten` and an EdgeRule take no such name. The EdgeRule looks for a
    field `tamberly`."""
    [mapping] = track(tmp_path, "tamberly.example/walks: {open: true}\n", body).problems
    [entries] = track(tmp_path, "tamberly.example/walks: [{open: true}]\n", body).problems

    for problem in (mapping, entries):
        assert "flatten" not in problem.message
        assert "EdgeRule" not in problem.message
        assert "node.set" in problem.message


@pytest.mark.parametrize(
    ("fields", "body", "close"),
    [
        ("adress: {street: 4 Pennywhistle Lane}\n", 'flatten = ("address",)', "address"),
        (
            "manager: [{agency: agency-fernhollow}]\n",
            'edges = [EdgeRule("managers", "MANAGED_BY", key_from="agency")]',
            "managers",
        ),
    ],
)
def test_a_misspelled_field_with_a_nested_value_names_the_one_that_a_rule_reads(
    tmp_path,
    fields,
    body,
    close,
):
    [problem] = track(tmp_path, fields, body).problems

    assert problem.message.endswith(f", and no rule reads this field; one reads {close}, which the record lacks")


@pytest.mark.parametrize("is_first", [True, False])
def test_a_manifest_replaces_no_value_that_another_one_gave_too(
    tmp_path,
    is_first,
):
    """The order of the two makes no difference."""
    one = '''
    def project(self, ctx, node):
        node.set("title", "Otter", at="id")
'''
    two = f'{one}        node.set("title", "Loop", at="id")\n'
    places = TRACKS.replace("Track", "Place")
    both = f"{TRACKS}{one}\n{places}{two}" if is_first else f"{TRACKS}{two}\n{places}{one}"

    assert [
        problem.split(" ")[0]
        for problem in problems(track(tmp_path, "", "", both))
    ] == ["PROPERTY_CONFLICT"]


TWO_PREFIXES = f"""{TRACKS}
    flatten = {{"address": ""}}


class Places(NodeManifest):
    label = "Place"
    flatten = {{"address": "place_"}}

    def matches(self, ctx):
        return True
"""


def test_each_manifest_flattens_a_field_with_its_own_prefix(tmp_path):
    facts = track(tmp_path, "address: {village: Tamberly}\n", "", TWO_PREFIXES)

    assert problems(facts) == []
    assert props(facts) == {"village": "Tamberly", "place_village": "Tamberly"}


@pytest.mark.parametrize(
    ("fields", "found"),
    [
        (
            "address: {rooms: [{floor: 1}], days: , 'a`b': 1, _key: 2}\n",
            [
                ("BAD_VALUE", "address.rooms"),
                ("BAD_VALUE", "address.days"),
                ("BAD_VALUE", "address.a`b"),
                ("RESERVED_NAME", "address._key"),
            ],
        ),
        ("address.rooms: 1\naddress: {rooms: [{floor: 1}]}\n", [("BAD_VALUE", "address.rooms")]),
        (
            "village: Reed\nplace_village: Fern\naddress: {village: Tamberly}\n",
            [("PROPERTY_CONFLICT", "address.village"), ("PROPERTY_CONFLICT", "address.village")],
        ),
    ],
    ids=["four mistakes", "beside a field with the same place", "two fields with the names of the properties"],
)
def test_a_mistake_in_a_mapping_with_two_prefixes_is_one_problem(
    tmp_path,
    fields,
    found,
):
    """A conflict with each of two fields is two."""
    assert [
        (problem.code, problem.place)
        for problem in track(tmp_path, fields, "", TWO_PREFIXES).problems
    ] == found


def test_a_nested_value_that_super_leaves_gets_the_same_help(tmp_path):
    body = "def project(self, ctx, node):\n    super().project(ctx, node)\n"
    fields = "address: {village: Tamberly}\nsources: [{url: a}]\n"

    assert problems(track(tmp_path, fields, body)) == [
        'UNREAD_FIELD otter.yaml: address: no rule reads this field; flatten = ("address",) makes a '
        'property of each value in it, and ignore_fields = ("address",) leaves it out',
        'UNREAD_FIELD otter.yaml: sources: no rule reads this field; EdgeRule("sources", ..., '
        'key_from=...) makes a relationship of each entry, ignore_fields = ("sources",) leaves it out, '
        "and these lines give properties, in `def project(self, ctx, node):` after "
        "`super().project(ctx, node)`:\n"
        "    record = ctx.data()\n\n"
        '    if "sources" in record:\n'
        '        node.set("sources_url", [entry["url"] for entry in record["sources"]], at="sources")',
    ]


def test_the_message_for_a_list_of_mappings_names_the_rule_for_relationships(
    tmp_path,
):
    [problem] = track(tmp_path, "managers: [{agency: agency-fernhollow}]\n").problems

    assert 'EdgeRule("managers", ..., key_from=...)' in problem.message
    assert 'ignore_fields = ("managers",) leaves it out' in problem.message


# --- project ------------------------------------------------------------------------


def test_project_sets_what_it_computes_beside_the_fields_of_the_record(
    tmp_path,
):
    facts = track(
        tmp_path,
        "length_km: 3.2\ntags: [wetland, heron]\n",
        """
def project(self, ctx, node):
    super().project(ctx, node)
    record = ctx.data()
    node.set("length_miles", round(record["length_km"] / 1.6), at="length_km")
    node.set("tags", record["tags"][:1])
""",
    )

    assert problems(facts) == []
    assert props(facts) == {"length_km": 3.2, "length_miles": 2, "tags": ["wetland"]}
    assert facts.origins == {
        "id": "otter.yaml: id",
        "length_km": "otter.yaml: length_km",
        "length_miles": f"manifests/refuges.py:{BODY + 3}",
        "tags": f"manifests/refuges.py:{BODY + 4}",
    }


def test_without_super_a_field_is_a_property_only_when_project_sets_it(
    tmp_path,
):
    facts = track(
        tmp_path,
        "name: Otter Loop\nlength_km: 3.2\naddress: {village: Tamberly}\nclosed:\n",
        """
def project(self, ctx, node):
    node.set("title", ctx.data()["name"])
    ctx.data()["id"]
""",
    )

    assert facts.props == {"title": "Otter Loop"}
    assert problems(facts) == [
        "UNREAD_FIELD otter.yaml: length_km: no rule reads this field; node.set or "
        'super().project(ctx, node) makes it a property, and ignore_fields = ("length_km",) leaves it out',
        "UNREAD_FIELD otter.yaml: address: no rule reads this field; `project` can read it, and "
        'ignore_fields = ("address",) leaves it out',
        "UNREAD_FIELD otter.yaml: closed: no rule reads this field, and it has no value; leave the field out",
    ]


def test_super_leaves_a_nested_value_for_the_lines_after_it(tmp_path):
    fields = "shape: [[1, 2], [3, 4]]\nsources: [{url: a, read: 2026}]\n"
    body = """
def project(self, ctx, node):
    super().project(ctx, node)
    record = ctx.data()
    node.set("corners", len(record["shape"]), at="shape")
    node.set("source_urls", [source["url"] for source in record["sources"]], at="sources")
"""
    facts = track(tmp_path, fields, body)

    assert props(facts) == {"corners": 2, "source_urls": ["a"]}
    assert [
        (found.code, found.place)
        for found in facts.problems
    ] == [("UNREAD_FIELD", "sources[0].read")]
    assert problems(track(tmp_path, fields, f'ignore_fields = ("sources[].read",)\n{body}')) == []


def test_a_value_that_project_computes_and_no_property_holds_is_a_problem_at_its_place(
    tmp_path,
):
    facts = track(
        tmp_path,
        "address: {street: }\nlength_km: 3.2\n",
        """
def project(self, ctx, node):
    super().project(ctx, node)
    node.set("street", ctx.data()["address"]["street"], at="address.street")
    node.set("ratio", float("nan"))
    node.set("_key", 1)
    node.set("length_m", ctx.data()["length_km"] * 1000)
""",
    )

    assert problems(facts) == [
        "BAD_VALUE otter.yaml: address.street: the property street has no value; leave the field out",
        "BAD_VALUE otter.yaml: : the property ratio is nan, which is no finite number",
        "RESERVED_NAME otter.yaml: : node.set names the property _key, which graphstage writes for itself",
    ]
    assert facts.problems[0].rule == f"manifests/refuges.py:{BODY + 2}"
    assert facts.props["length_m"] == 3200.0


def test_two_values_from_two_places_are_a_conflict_and_equal_ones_are_not(
    tmp_path,
):
    body = """
def project(self, ctx, node):
    record = ctx.data()
    node.set("id", record["id"])
    node.set("name", record["name"])
    node.set("name", record["title"], at="title")
"""

    assert problems(track(tmp_path, "name: Otter Loop\ntitle: Otter Loop\n", body)) == []
    assert problems(track(tmp_path, "name: Otter Loop\ntitle: Heron Path\n", body)) == [
        "PROPERTY_CONFLICT otter.yaml: title: the property name gets 'Heron Path' here and "
        f"'Otter Loop' from manifests/refuges.py:{BODY + 3}"
    ]


def test_a_loop_that_sets_one_property_to_several_values_is_a_conflict(
    tmp_path,
):
    body = """
def project(self, ctx, node):
    super().project(ctx, node)

    for warden in ctx.data()["wardens"]:
        node.set("warden", warden["name"])
"""

    assert problems(track(tmp_path, "wardens: [{name: Ines}, {name: Ines}]\n", body)) == []
    assert problems(track(tmp_path, "wardens: [{name: Ines}, {name: Odo}]\n", body)) == [
        "PROPERTY_CONFLICT otter.yaml: : the property warden gets 'Odo' here and 'Ines' before; give "
        "it one list of all values"
    ]


def test_a_value_that_is_a_problem_already_is_none_a_second_time(tmp_path):
    body = """
def project(self, ctx, node):
    super().project(ctx, node)
    record = ctx.data()
    node.set("tags", sorted(record["tags"]))
    node.set("title", record["name"], at="name")
    node.set("initial", record["name"].upper()[0], at="name")
"""

    assert problems(track(tmp_path, "tags: []\nname:\n", body)) == [
        "BAD_VALUE otter.yaml: tags: is an empty list; leave the field out",
        "BAD_VALUE otter.yaml: name: has no value; leave the field out",
    ]


@pytest.mark.parametrize(
    "call",
    [
        'node.set("where", place)',
        'node.set("where", place, at="place")',
        'node.set("where", [place])',
        'node.refer("STANDS_AT", place)',
        'node.refer("STANDS_AT", "track-heron", props={"where": place})',
    ],
)
def test_a_mapping_that_a_rule_hands_on_is_one_problem(tmp_path, call):
    """The fields in it count as read."""
    body = f"""
def project(self, ctx, node):
    super().project(ctx, node)
    place = ctx.data()["place"]
    {call}
"""
    [problem] = track(tmp_path, "place: {lane: Otter Lane, side: left}\n", body).problems

    assert "a mapping" in problem.message


@pytest.mark.parametrize(
    ("lines", "problem"),
    [
        (
            'return {"title": ctx.data()["name"]}',
            "RULE_ERROR : : project returned a mapping, and it returns nothing; node.set gives a property",
        ),
        ('node.title = ctx.data()["name"]', "RULE_ERROR : : AttributeError: 'Node' object has no attribute 'title'"),
    ],
)
def test_a_property_that_is_given_another_way_than_by_set_is_an_error(
    tmp_path,
    lines,
    problem,
):
    [found] = problems(track(tmp_path, "name: Otter Loop\n", f"def project(self, ctx, node):\n    {lines}"))

    assert found.startswith(problem)


def test_a_node_that_a_manifest_keeps_does_not_change_a_later_time(tmp_path):
    lines = """
    kept = []

    def project(self, ctx, node):
        super().project(ctx, node)

        for other in self.kept:
            other.set("late", 1)

        self.kept.append(node)
"""
    data = committed(tmp_path, TRACKS + lines, {"a.yaml": "id: track-a\n", "b.yaml": "id: track-b\n"})
    first = data.facts("a.yaml")
    data.facts("b.yaml")

    assert first.props == {"id": "track-a"}
    assert first.origins == {"id": "a.yaml: id"}


def test_a_name_of_a_class_of_its_own_is_held_as_text(tmp_path):
    lines = """
    def project(self, ctx, node):
        from enum import Enum

        names = Enum("Names", {"LENGTH": "length"}, type=str)
        node.set(names.LENGTH, ctx.data()["length_km"])
        node.label(names.LENGTH)
        str(ctx.data())
"""
    facts = track(tmp_path, "length_km: 2.4\n", manifest=TRACKS + lines)

    assert facts.props == {"length": 2.4}
    assert [*map(type, facts.props), *map(type, facts.labels)] == [str, str, str]


def test_a_truth_value_and_a_number_are_two_values(tmp_path):
    body = """
def project(self, ctx, node):
    super().project(ctx, node)
    node.set("steps", True, at="id")
"""

    assert [
        found.code
        for found in track(tmp_path, "steps: 1\n", body).problems
    ] == ["PROPERTY_CONFLICT"]


# --- labels ---------------------------------------------------------------------------

LABEL_OF_THE_SEASON = """
def project(self, ctx, node):
    super().project(ctx, node)

    if "season" in ctx.data():
        node.label(ctx.data()["season"], at="season")
"""


def test_a_label_from_the_data_joins_those_of_the_manifest(tmp_path):
    assert track(tmp_path, "season: Winter\n", LABEL_OF_THE_SEASON).labels == {"Track", "Winter"}
    assert track(tmp_path, "", LABEL_OF_THE_SEASON).labels == {"Track"}


def test_a_text_that_can_be_no_label_is_a_problem(tmp_path):
    [problem] = problems(track(tmp_path, "season: late winter\n", LABEL_OF_THE_SEASON))

    assert problem == (
        "BAD_VALUE otter.yaml: season: node.label is given 'late winter', and a label is a "
        "name of letters, digits and underscores that starts with a letter"
    )


def test_a_label_outside_a_closed_list_is_a_problem_that_names_the_close_one(
    tmp_path,
):
    graph = """
class Graph(GraphRules):
    node_labels = ("Winter", "Summer")
"""
    facts = track(tmp_path, "season: Wintre\n", LABEL_OF_THE_SEASON, graph + TRACKS)

    assert problems(facts) == [
        "UNLISTED_LABEL otter.yaml: season: node.label gives Wintre, a label that no manifest "
        "declares and that node_labels does not list; Winter is close"
    ]
    assert track(tmp_path, "season: Track\n", LABEL_OF_THE_SEASON, graph + TRACKS).problems == ()


# --- node.refer and node.problem --------------------------------------------------------


def test_refer_states_a_relationship_with_its_properties_and_its_place(
    tmp_path,
):
    facts = track(
        tmp_path,
        "wardens: [{name: Ines, since: 2019-04-01}]\n",
        """
def project(self, ctx, node):
    super().project(ctx, node)

    for number, warden in enumerate(ctx.data()["wardens"]):
        node.refer(
            "WATCHED_BY",
            f"person-{warden['name'].lower()}",
            target=Label("Track"),
            props={"since": warden["since"]},
            on_missing="defer",
            incoming=True,
            at=f"wardens[{number}]",
        )
""",
    )
    [stated] = facts.statements

    assert problems(facts) == []
    assert (stated.type, stated.other, stated.incoming) == ("WATCHED_BY", "person-ines", True)
    assert (stated.on_missing, stated.gate.text) == ("defer", "Track")
    assert stated.props == {"since": date(2019, 4, 1)}
    assert (stated.file, stated.place, stated.giver) == ("otter.yaml", "wardens[0]", "node.refer")
    assert stated.rule == f"manifests/refuges.py:{BODY + 4}"


@pytest.mark.parametrize(
    ("call", "problem"),
    [
        (
            'node.refer("NEAR", None, at="near")',
            "BAD_REFERENCE otter.yaml: near: the reference has no value",
        ),
        (
            'node.refer("NEAR", 2.5)',
            "BAD_REFERENCE : : the reference is a fraction, and a key is text or a "
            "whole number; put it in quotes",
        ),
        (
            'node.refer("close to", "track-heron", at="near")',
            "BAD_VALUE otter.yaml: near: the type 'close to' of node.refer cannot be a relationship type, "
            "which is a name of letters, digits and underscores that starts with a letter",
        ),
        (
            'node.refer("NEAR", "track-heron", props={"miles": None}, at="near")',
            "BAD_VALUE otter.yaml: near: props['miles'] has no value; leave the field out",
        ),
        (
            'node.refer("NEAR", "track-heron", props={"_staged": True}, at="near")',
            "RESERVED_NAME otter.yaml: near: props['_staged'] names the property _staged, which "
            "graphstage writes for itself",
        ),
    ],
)
def test_a_reference_that_does_not_fit_is_a_problem_and_no_relationship(
    tmp_path,
    call,
    problem,
):
    body = f"""
def project(self, ctx, node):
    super().project(ctx, node)
    {call}
"""
    facts = track(tmp_path, "near: track-heron\n", body)

    assert problems(facts) == [problem]
    assert facts.statements == ()


def test_a_rule_can_stop_after_a_problem_of_its_own(tmp_path):
    """What it leaves undone is no further problem."""
    graph = 'class Graph(GraphRules):\n    nesting = "fail"\n'
    lines = """
    def project(self, ctx, node):
        record = ctx.data()

        if record["length_km"] <= 0:
            node.problem("a track has a length above zero", at="length_km")
            return

        node.refer("STARTS_IN", ctx.parent.key)
        node.set("name", record["name"])
"""
    files = {"otter.yaml": f"{OTTER_LOOP}length_km: 0\nname: Otter Loop\n"}

    assert problems(committed(tmp_path, graph + TRACKS + lines, files).facts("otter.yaml", QUILLBROOK)) == [
        "REFUSED otter.yaml: length_km: a track has a length above zero"
    ]


def test_a_manifest_reports_problems_of_its_own_and_carries_on(tmp_path):
    facts = track(
        tmp_path,
        "length_km: -2\nopened: 1887-05-02\n",
        """
def project(self, ctx, node):
    record = ctx.data()

    if record["length_km"] <= 0:
        node.problem("a track has a length above zero", at="length_km")

    if not isinstance(record["length_km"], float):
        node.problem("a track has a length with one decimal", at="length_km")

    if record["opened"].year < 1900:
        node.problem("is before the first refuge", at="opened", code="BAD_YEAR")

    node.set("id", record["id"])
""",
    )

    assert problems(facts) == [
        "REFUSED otter.yaml: length_km: a track has a length above zero",
        "REFUSED otter.yaml: length_km: a track has a length with one decimal",
        "BAD_YEAR otter.yaml: opened: is before the first refuge",
    ]
    assert facts.props == {"id": "track-otter-loop"}


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ('node.refer("NEAR", "x", on_missing="ignore")', 'on_missing must be "fail" or "defer", got'),
        ('node.refer("NEAR", "x", incoming="yes")', "incoming must be True or False, got 'yes'"),
        ('node.refer("NEAR", "x", target=Label("Trakc"))', "names a label that no manifest gives"),
        ('node.refer("NEAR", "x", role="owner")', "unexpected keyword argument 'role'"),
        ('node.problem("x", code="too long")', "code must be a name in upper case"),
        ('node.problem("x", code="BAD_VALUE")', "BAD_VALUE is a code of graphstage"),
        ('node.set("steps", 3, at=0)', "at must be a place of the record"),
    ],
)
def test_a_wrong_argument_is_an_error_at_the_line_of_the_manifest(
    tmp_path,
    call,
    message,
):
    [found] = track(tmp_path, "", f"def project(self, ctx, node):\n    {call}").problems

    assert (found.code, found.rule) == ("RULE_ERROR", f"manifests/refuges.py:{BODY + 1}")
    assert message in found.message


# --- several manifests on one record --------------------------------------------------------

PLACES = """
class Places(NodeManifest):
    label = "Place"

    def matches(self, ctx):
        return True
"""


def test_a_manifest_that_adds_a_label_leaves_the_properties_to_the_default(
    tmp_path,
):
    facts = track(tmp_path, "name: Otter Loop\n", manifest=PLACES + TRACKS)

    assert facts.matched == ("refuges.Tracks", "refuges.Places")
    assert facts.labels == {"Place", "Track"}
    assert props(facts) == {"name": "Otter Loop"}


def test_the_default_runs_once_with_the_settings_of_all_manifests(tmp_path):
    places = PLACES + '\n    flatten = ("address",)\n'
    facts = track(
        tmp_path,
        "address: {village: Tamberly}\nnotes: [{}]\n",
        'ignore_fields = ("notes",)',
        places + TRACKS,
    )

    assert problems(facts) == []
    assert props(facts) == {"address_village": "Tamberly"}


def test_the_default_does_not_run_beside_a_project(tmp_path):
    facts = track(
        tmp_path,
        "name: Otter Loop\n",
        'def project(self, ctx, node):\n    node.set("title", ctx.data()["name"].upper())',
        PLACES + TRACKS,
    )

    assert facts.props == {"title": "OTTER LOOP"}


@pytest.mark.parametrize("layout", ["", "    layout = File()\n"], ids=["no layout", "a layout"])
@pytest.mark.parametrize("first", ["", "        super().project(ctx, node)\n"], ids=["alone", "after super"])
def test_a_project_without_an_identity_adds_to_the_default_of_the_kind(
    tmp_path,
    layout,
    first,
):
    """`super()` is harmless there: one place gives one value twice."""
    facts = track(
        tmp_path,
        "guide: Ana Brook\nlength_km: 2.4\n",
        manifest=f"""{PLACES}
{layout}
    def project(self, ctx, node):
{first}        node.set("guide_words", len(ctx.data()["guide"].split()), at="guide")
{TRACKS}""",
    )

    assert problems(facts) == []
    assert props(facts) == {"guide": "Ana Brook", "length_km": 2.4, "guide_words": 2}


def test_a_project_without_an_identity_can_read_what_the_default_cannot_take(
    tmp_path,
):
    """What neither takes is an error under the name of the kind of node, which
    is where `flatten` belongs."""
    places = PLACES + """
    def project(self, ctx, node):
        node.set("warden", ctx.data()["crew"]["warden"], at="crew.warden")
"""
    read = track(tmp_path, "crew: {warden: Ana Brook}\n", manifest=places + TRACKS)
    missed = track(tmp_path, "crew: {warden: Ana Brook}\nnotes: {gate: open}\n", manifest=places + TRACKS)

    assert (problems(read), props(read)) == ([], {"warden": "Ana Brook"})
    assert [
        (found.code, found.place, found.rule)
        for found in missed.problems
    ] == [("UNREAD_FIELD", "notes", "manifests/refuges.py: Tracks")]
    assert 'flatten = ("notes",) makes a property of each value in it' in missed.problems[0].message


def test_the_projects_of_two_manifests_join_and_two_values_of_them_conflict(
    tmp_path,
):
    places = PLACES + '\n    def project(self, ctx, node):\n        node.set("name", ctx.data()["{}"])\n'
    fields = "name: Otter Loop\ntitle: Heron Path\n"
    body = "def project(self, ctx, node):\n    super().project(ctx, node)"

    assert track(tmp_path, fields, body, places.format("name") + TRACKS).problems == ()
    assert [
        (found.code, found.place)
        for found in track(tmp_path, fields, body, places.format("title") + TRACKS).problems
    ] == [("PROPERTY_CONFLICT", "name")]


def test_a_base_class_shares_a_project_that_calls_super(tmp_path):
    base = """
class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")
    ignore_fields = ("notes",)

    def matches(self, ctx):
        return True

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("title", ctx.data()["name"].upper(), at="name")


class Tracks(Record):
    label = "Track"
"""
    facts = track(
        tmp_path,
        "name: Otter Loop\nnotes: [{}]\nlength_km: 2.4\n",
        """
def project(self, ctx, node):
    super().project(ctx, node)
    node.set("length_km", ctx.data()["length_km"] * 2)
""",
        base,
    )

    assert problems(facts) == []
    assert props(facts) == {"name": "Otter Loop", "title": "OTTER LOOP", "length_km": 4.8}
