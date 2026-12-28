"""The declarations that take the place of a `project`: a mapping at any depth
with `flatten`, a field in a mapping with an `EdgeRule`, the place in a list
with `position_as`, and a key within that of the record around."""

from __future__ import annotations

import pytest

from graphstage.compiler import Compiled
from graphstage.ops import CreateEdge, SetEdgeProps
from tests.support.commits import Files, compiled, listed, planned, without

pytestmark = pytest.mark.compiler

RULES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))
    {refuges}


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")


class Tracks(NodeManifest):
    label = "Track"
    identity = {identity}
    layout = any_of(File(), Folder("track.yaml"))
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]
    edges = [EdgeRule("crosses", "CROSSES")]

    def matches(self, ctx):
        return "tracks/" in ctx.path and "signs/" not in ctx.path


class Signs(NodeManifest):
    label = "Sign"
    identity = FieldIdentity("number", within_parent=True)
    edges = [EdgeRule("points_to", "POINTS_TO")]

    def matches(self, ctx):
        return "signs/" in ctx.path
"""
MARSH = "refuges/marsh"
FERN = "refuges/fern"
AGENCIES: Files = {
    f"agencies/{name}.yaml": f"id: agency-{name}\n"
    for name in ("lands", "water", "birds")
}


def rules(
    refuges: str = "pass",
    identity: str = 'FieldIdentity("number", within_parent=True)',
) -> Files:
    """The manifests, with these lines in the class of the refuges."""
    lines = refuges.strip().replace("\n", "\n    ")

    return {"manifests/reserves.py": RULES.format(refuges=lines, identity=identity)}


def marsh(fields: str, refuges: str, **files: str) -> Files:
    """A refuge with these fields under these rules, and three agencies."""
    return rules(refuges) | AGENCIES | {f"{MARSH}/refuge.yaml": f"id: refuge-marsh\n{fields}\n"} | files


def props(found: Compiled, key: str = "refuge-marsh") -> dict:
    """The properties of a node, without the field `id`."""
    return {
        name: value
        for name, value in found.graph.nodes[key].props.items()
        if name != "id"
    }


def edges(found: Compiled) -> dict[tuple[str, str, str], dict]:
    return {
        edge: dict(given)
        for edge, given in found.graph.edges.items()
    }


# --- flatten at any depth -----------------------------------------------------

CONTACT = """\
contact:
  phone: "555"
  office:
    street: 4 Dike Row
    gate: {code: 17, open: [Monday, Friday]}"""


@pytest.mark.parametrize(
    ("flatten", "names"),
    [
        (
            '("contact",)',
            ["contact_phone", "contact_office_street", "contact_office_gate_code", "contact_office_gate_open"],
        ),
        ('{"contact": "c_"}', ["c_phone", "c_office_street", "c_office_gate_code", "c_office_gate_open"]),
        ('{"contact": ""}', ["phone", "office_street", "office_gate_code", "office_gate_open"]),
    ],
    ids=["by name", "with a prefix", "without a prefix"],
)
def test_flatten_takes_the_mappings_in_a_mapping(tmp_path, flatten, names):
    found = compiled(tmp_path, marsh(CONTACT, f"flatten = {flatten}"))

    assert listed(found.errors) == []
    assert props(found) == dict(zip(names, ["555", "4 Dike Row", 17, ["Monday", "Friday"]]))
    assert found.sources[MARSH].facts.origins[names[2]] == "refuge.yaml: contact.office.gate.code"


@pytest.mark.parametrize(
    ("ignored", "left"),
    [
        ("contact.office", {"contact_phone": "555"}),
        ("contact.office.gate", {"contact_phone": "555", "contact_office_street": "4 Dike Row"}),
        (
            "contact.office.gate.open",
            {"contact_phone": "555", "contact_office_street": "4 Dike Row", "contact_office_gate_code": 17},
        ),
    ],
)
def test_ignore_fields_leaves_out_a_mapping_or_a_value_at_any_depth(
    tmp_path,
    ignored,
    left,
):
    found = compiled(tmp_path, marsh(CONTACT, f'flatten = ("contact",)\nignore_fields = ("{ignored}",)'))

    assert listed(found.errors) == []
    assert not any(
        "ignore_fields" in line
        for line in found.unused
    )
    assert props(found) == left


@pytest.mark.parametrize(
    ("fields", "ignored", "refuges"),
    [
        ('contact: {phone: "555", office: {gate: 17}}', ("contact.phone", "contact.office.gate"), ""),
        (
            "contact: {agency: agency-lands, office: {gate: 17, days: []}}",
            ("contact.office.gate", "contact.office.days"),
            'edges = [EdgeRule("contact.agency", "ASKS")]\n',
        ),
        (
            "contact: {offices: [{village: Marsh}, {village: Reed}]}",
            ("contact.offices[].village",),
            'flatten = ("contact",)\n',
        ),
        (
            "offices: [{village: Marsh}, {village: Reed, gate: {code: 17}}]",
            ("offices[].gate.code", "offices[].village"),
            "def project(self, ctx, node):\n    super().project(ctx, node)\n\n",
        ),
    ],
    ids=["a mapping", "one beside the field of a rule", "a list in a flattened mapping", "a list and a project"],
)
def test_a_value_of_which_ignore_fields_names_every_part_gives_nothing(
    tmp_path,
    fields,
    ignored,
    refuges,
):
    found = compiled(tmp_path, marsh(fields, f"{refuges}ignore_fields = {ignored}"))

    assert listed(found.errors) == []
    assert not any(
        "ignore_fields" in line
        for line in found.unused
    )
    assert props(found) == {}
    assert len(compiled(tmp_path, marsh(fields, f"{refuges}ignore_fields = {ignored[1:]}")).errors) == 1


def test_a_name_that_holds_a_dot_is_named_in_full(tmp_path):
    """In the place of an error and by `ignore_fields`."""
    fields = 'contact: {"gate.code": , "gate.open": , phone: "555"}'

    assert listed(compiled(tmp_path, marsh(fields, 'flatten = ("contact",)')).errors) == [
        f"BAD_VALUE {MARSH}/refuge.yaml: contact.gate.code: has no value; leave the field out",
        f"BAD_VALUE {MARSH}/refuge.yaml: contact.gate.open: has no value; leave the field out",
    ]

    ignored = 'ignore_fields = ("contact.gate.code", "contact.gate.open")'
    found = compiled(tmp_path, marsh(fields, f'flatten = ("contact",)\n{ignored}'))

    assert listed(found.errors) == []
    assert not any(
        "ignore_fields" in line
        for line in found.unused
    )
    assert props(found) == {"contact_phone": "555"}


def test_an_ignored_field_that_no_mapping_has_is_unused(tmp_path):
    refuges = 'flatten = ("contact",)\nignore_fields = ("contact.office.door",)'
    [line] = [
        line
        for line in compiled(tmp_path, marsh(CONTACT, refuges)).unused
        if "ignore_fields" in line
    ]

    assert line == (
        'manifests/reserves.py: Refuges.ignore_fields: "contact.office.door" applied to no source'
    )


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ("contact: {office: {street: }}", "contact.office.street: has no value; leave the field out"),
        ("contact: {office: {days: []}}", "contact.office.days: is an empty list; leave the field out"),
        (
            "contact: {office: {street: Dike Row}, office_street: Low Road}",
            "contact.office_street: the property contact_office_street gets 'Low Road' here and 'Dike Row' from "
            "refuge.yaml: contact.office.street",
        ),
    ],
    ids=["no value", "an empty list", "two places with one name"],
)
def test_a_value_in_an_inner_mapping_has_the_checks_of_any_other(
    tmp_path,
    fields,
    error,
):
    [found] = listed(compiled(tmp_path, marsh(fields, 'flatten = ("contact",)')).errors)

    assert found.partition(" ")[2] == f"{MARSH}/refuge.yaml: {error}"


def test_a_list_of_entries_in_a_flattened_mapping_says_what_takes_it(tmp_path):
    fields = "contact: {office: {agents: [{agency: agency-lands}]}}"
    [error] = compiled(tmp_path, marsh(fields, 'flatten = ("contact",)')).errors

    assert error.detail.partition(", and these lines")[0] == (
        "contact.office.agents: is a list of mappings, and a property holds one value or a list of values. "
        'EdgeRule("contact.office.agents", ..., key_from=...) makes a relationship of each entry, '
        'ignore_fields = ("contact.office.agents",) leaves it out'
    )
    taken = marsh(
        fields,
        'flatten = ("contact",)\nedges = [EdgeRule("contact.office.agents", "CONTACT", key_from="agency")]',
    )
    found = compiled(tmp_path, taken)

    assert listed(found.errors) == []
    assert edges(found) == {("refuge-marsh", "CONTACT", "agency-lands"): {}}


# --- the field of an EdgeRule in a mapping ------------------------------------


@pytest.mark.parametrize(
    ("value", "arguments", "given"),
    [
        ("agency-lands", "", {("refuge-marsh", "ASKS", "agency-lands"): {}}),
        (
            "[agency-lands, agencies/water.yaml]",
            "",
            {("refuge-marsh", "ASKS", "agency-lands"): {}, ("refuge-marsh", "ASKS", "agency-water"): {}},
        ),
        ("agency-lands", ", incoming=True", {("agency-lands", "ASKS", "refuge-marsh"): {}}),
        (
            "[{who: agency-lands, since: 2019}, {who: agency-water}]",
            ', key_from="who", props_from=("since",)',
            {("refuge-marsh", "ASKS", "agency-lands"): {"since": 2019}, ("refuge-marsh", "ASKS", "agency-water"): {}},
        ),
        (
            "{who: agency-lands, since: 2019}",
            ', key_from="who", props_from=("since",)',
            {("refuge-marsh", "ASKS", "agency-lands"): {"since": 2019}},
        ),
    ],
    ids=["a reference", "a list", "incoming", "entries", "one entry"],
)
@pytest.mark.parametrize("place", ["contact.agency", "contact.office.agency"])
def test_the_field_of_a_rule_can_lie_in_a_mapping(
    tmp_path,
    place,
    value,
    arguments,
    given,
):
    """The rule alone reads it: no `flatten` is needed, and no property is
    given."""
    inner = f"office: {{agency: {value}}}" if "office" in place else f"agency: {value}"
    rule = f'edges = [EdgeRule("{place}", "ASKS", target=Label("Agency"){arguments})]'
    found = compiled(tmp_path, marsh(f"contact: {{{inner}}}", rule))

    assert listed(found.errors) == []
    assert not any(
        "Refuges" in line
        for line in found.unused
    )
    assert edges(found) == given
    assert props(found) == {}
    assert {
        statement.place.partition("[")[0]
        for statement in found.sources[MARSH].facts.statements
    } == {place}


def test_flatten_gives_the_field_of_a_rule_as_a_property_too(tmp_path):
    fields = 'contact: {phone: "555", agency: agency-lands}'
    found = compiled(
        tmp_path,
        marsh(fields, 'flatten = ("contact",)\nedges = [EdgeRule("contact.agency", "ASKS")]'),
    )

    assert listed(found.errors) == []
    assert props(found) == {"contact_phone": "555", "contact_agency": "agency-lands"}
    assert edges(found) == {("refuge-marsh", "ASKS", "agency-lands"): {}}


@pytest.mark.parametrize(
    ("field", "advice", "taken"),
    [
        (
            'phone: "555"',
            '; flatten = ("contact",) makes a property of each value in contact, and ignore_fields = '
            '("contact.phone",) leaves it out',
            'edges = [EdgeRule("contact.agency", "ASKS")]\nflatten = ("contact",)',
        ),
        (
            "staff: [{agency: agency-birds}]",
            '; EdgeRule("contact.staff", ..., key_from=...) makes a relationship of each entry, ignore_fields = '
            '("contact.staff",) leaves it out, and these lines give properties, in `def project(self, ctx, node):` '
            "after `super().project(ctx, node)`:\n    record = ctx.data()\n\n"
            '    if "staff" in record.get("contact", {}):\n'
            '        node.set("contact_staff_agency", [entry["agency"] for entry in record["contact"]["staff"]], '
            'at="contact.staff")',
            'edges = [EdgeRule("contact.agency", "ASKS"), EdgeRule("contact.staff", "HAS", key_from="agency")]',
        ),
        ("phone: ", ", and it has no value; leave the field out", ""),
        ("phone: []", ", and it is an empty list; leave the field out", ""),
        ("phone: {}", ", and it is an empty mapping; leave the field out", ""),
    ],
    ids=["a value", "a list of mappings", "no value", "an empty list", "an empty mapping"],
)
def test_a_field_beside_that_of_a_rule_has_to_be_read_too(
    tmp_path,
    field,
    advice,
    taken,
):
    fields = f"contact: {{{field}, agency: agency-lands}}"
    [error] = compiled(tmp_path, marsh(fields, 'edges = [EdgeRule("contact.agency", "ASKS")]')).errors
    place = f"contact.{field.partition(':')[0]}"

    assert (error.code, error.detail) == ("UNREAD_FIELD", f"{place}: no rule reads this field{advice}")
    assert not taken or listed(compiled(tmp_path, marsh(fields, taken)).errors) == []


@pytest.mark.parametrize(
    ("props_from", "errors"),
    [
        (
            ', props_from=("since",)',
            [
                (
                    3,
                    "is a mapping, and a property holds one value or a list of values; write each value in it as a "
                    "field of the entry, such as since_day, and name that field in props_from",
                ),
                (
                    1,
                    "is a list that holds a mapping; write each value in it as a field of the entry, such as "
                    "since_year, and name that field in props_from",
                ),
            ],
        ),
        (
            "",
            [
                (
                    4,
                    "no rule reads this field; write each value in it as a field of the entry, such as since_day, "
                    'and name that field in props_from; ignore_fields = ("managers[].since",) leaves it out',
                ),
                (
                    1,
                    "no rule reads this field; props_from of the EdgeRule can give it to the relationship, and "
                    'ignore_fields = ("managers[].since",) leaves it out',
                ),
            ],
        ),
    ],
    ids=["a field that the rule names", "one that it does not name"],
)
def test_a_field_of_many_entries_is_one_error_for_each_way_to_take_it(
    tmp_path,
    props_from,
    errors,
):
    """The mappings hold values with other names, and the message shows one of
    the first."""
    files = marsh(
        "managers: [{agency: agency-lands, since: {month: 5}}, {agency: agency-water, since: {year: 2019}}]",
        f'edges = [EdgeRule("managers", "MANAGED_BY", key_from="agency"{props_from})]',
    )
    others = {
        "fern": "{day: 2}",
        "otter": "2019",
        "reed": "[{year: 2019}]",
    }
    files |= {
        f"refuges/{name}/refuge.yaml": f"id: refuge-{name}\nmanagers: [{{agency: agency-birds, since: {since}}}]\n"
        for name, since in others.items()
    }

    assert [
        (error.count, error.detail.removeprefix("managers[0].since: "))
        for error in compiled(tmp_path, files).errors
    ] == errors


@pytest.mark.parametrize(
    ("fields", "refuges"),
    [
        ("offices: [{{{name}: 7}}]", "pass"),
        ("offices: [{{{name}: 7}}]", "def project(self, ctx, node):\n    super().project(ctx, node)"),
        (
            "contact: {{agency: agency-lands, offices: [{{{name}: 7}}]}}",
            'edges = [EdgeRule("contact.agency", "ASKS")]',
        ),
    ],
    ids=["alone", "beside a project", "beside the field of a rule"],
)
def test_a_list_of_mappings_in_many_records_is_one_error(
    tmp_path,
    fields,
    refuges,
):
    """The message shows the lines for the first."""
    files = marsh(fields.format(name="village"), refuges) | {
        f"{FERN}/refuge.yaml": f"id: refuge-fern\n{fields.format(name='street')}\n",
    }
    [error] = compiled(tmp_path, files).errors

    assert error.count == 2
    assert 'entry["street"]' in error.detail


def test_a_text_and_a_mapping_in_one_unread_field_are_two_errors(tmp_path):
    files = marsh('contact: "555"', "def project(self, ctx, node):\n    pass") | {
        f"{FERN}/refuge.yaml": "id: refuge-fern\ncontact: {phone: 7}\n",
    }
    leaves_out = 'ignore_fields = ("contact",) leaves it out'

    assert [
        (error.file, error.detail)
        for error in compiled(tmp_path, files).errors
    ] == [
        (f"{FERN}/refuge.yaml", f"contact: no rule reads this field; `project` can read it, and {leaves_out}"),
        (
            f"{MARSH}/refuge.yaml",
            "contact: no rule reads this field; node.set or super().project(ctx, node) makes it a property, and "
            f"{leaves_out}",
        ),
    ]


def test_the_values_that_one_flatten_takes_are_one_error(tmp_path):
    contact = 'agency: agency-lands, phone: "555", office: {gate: 17}'
    files = marsh(f"contact: {{{contact}, fax: }}", 'edges = [EdgeRule("contact.agency", "ASKS")]') | {
        f"{FERN}/refuge.yaml": f"id: refuge-fern\ncontact: {{{contact}}}\n",
    }

    assert [
        (error.count, sorted({place for _, place in error.places}))
        for error in compiled(tmp_path, files).errors
    ] == [(4, ["contact.office", "contact.phone"]), (1, ["contact.fax"])]


@pytest.mark.parametrize(
    ("empty", "full", "advice"),
    [
        (
            "managers: [{agency: agency-lands, rank: }]",
            "managers: [{agency: agency-lands, rank: 1}]",
            "managers[0].rank: no rule reads this field, and it has no value; leave the field out",
        ),
        ("contact: {}", "contact: {fax: 1}", "contact: is an empty mapping; leave the field out"),
    ],
)
def test_a_field_without_a_value_is_an_error_beside_the_same_field_with_one(
    tmp_path,
    empty,
    full,
    advice,
):
    """Each record gets the advice that helps it."""
    rule = 'edges = [EdgeRule("managers", "MANAGED_BY", key_from="agency")]'
    files = marsh(empty, rule) | {f"{FERN}/refuge.yaml": f"id: refuge-fern\n{full}\n"}
    [other, error] = compiled(tmp_path, files).errors

    assert (error.file, error.detail) == (f"{MARSH}/refuge.yaml", advice)
    assert (other.file, other.count) == (f"{FERN}/refuge.yaml", 1)
    assert "leaves it out" in other.detail


@pytest.mark.parametrize(
    ("name", "advice"),
    [
        ("gate", "props_from of the EdgeRule can give it to the relationship"),
        ("gate.code", "`project` can read it"),
    ],
)
def test_a_field_of_an_entry_in_a_mapping_is_not_told_about_flatten(
    tmp_path,
    name,
    advice,
):
    """`flatten` leaves the entry to the rule, and `props_from` can name no
    field with a dot."""
    fields = f'contact: {{office: {{agency: agency-lands, "{name}": 17}}}}'
    rule = 'edges = [EdgeRule("contact.office", "ASKS", key_from="agency")]'

    assert listed(compiled(tmp_path, marsh(fields, rule)).errors) == [
        f"UNREAD_FIELD {MARSH}/refuge.yaml: contact.office.{name}: no rule reads this field; {advice}, and "
        f'ignore_fields = ("contact.office.{name}",) leaves it out'
    ]


def test_a_misspelled_field_in_a_mapping_is_compared_with_the_one_of_the_rule(
    tmp_path,
):
    fields = "contact: {agencey: agency-lands}"
    [error] = compiled(tmp_path, marsh(fields, 'edges = [EdgeRule("contact.agency", "ASKS")]')).errors

    assert error.detail == (
        "contact.agencey: no rule reads this field; a rule looked for agency and did not find it"
    )


def test_a_misspelled_mapping_names_the_one_of_the_rule(tmp_path):
    fields = "contacts: {agency: agency-lands}"
    [error] = compiled(tmp_path, marsh(fields, 'edges = [EdgeRule("contact.agency", "ASKS")]')).errors

    assert error.detail == (
        "contacts: is a mapping, and no rule reads this field; one reads contact, which the record lacks"
    )


def test_a_record_without_the_mapping_or_without_the_field_gives_no_relationship(
    tmp_path,
):
    refuges = 'flatten = ("contact",)\nedges = [EdgeRule("contact.agency", "ASKS")]'
    files = marsh("", refuges) | {
        f"{FERN}/refuge.yaml": 'id: refuge-fern\ncontact: {phone: "555"}\n',
    }
    found = compiled(tmp_path, files)

    assert listed(found.errors) == []
    assert edges(found) == {}
    assert "manifests/reserves.py: Refuges.edges[0] (contact.agency ASKS) applied to no source" in found.unused


@pytest.mark.parametrize("contact", ["{}", "{office: {}}"])
@pytest.mark.parametrize("flatten", ["", 'flatten = ("contact",)\n'], ids=["the rule alone", "flatten too"])
def test_an_empty_mapping_on_the_way_to_a_field_gives_nothing(
    tmp_path,
    contact,
    flatten,
):
    refuges = f'{flatten}edges = [EdgeRule("contact.office.agency", "ASKS")]'
    found = compiled(tmp_path, marsh(f"contact: {contact}", refuges))

    assert listed(found.errors) == []
    assert (props(found), edges(found)) == ({}, {})


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (
            "contact: agency-lands",
            "BAD_REFERENCE refuges/marsh/refuge.yaml: contact: is text, and a mapping with the field agency belongs "
            "here",
        ),
        (
            "contact: [agency-lands]",
            "BAD_REFERENCE refuges/marsh/refuge.yaml: contact: is a list, and a mapping with the field agency "
            "belongs here; key_from reads a field of each entry of a list",
        ),
        ("contact:", "BAD_VALUE refuges/marsh/refuge.yaml: contact: has no value; leave the field out"),
        (
            "contact: {agency: 2.5}",
            "BAD_REFERENCE refuges/marsh/refuge.yaml: contact.agency: is a fraction, and a key is text or a whole "
            "number; put it in quotes",
        ),
        (
            "contact: {agency: []}",
            "BAD_REFERENCE refuges/marsh/refuge.yaml: contact.agency: is an empty list; leave the field out",
        ),
        (
            "contact: {agency: agency-gone}",
            "DANGLING_REF refuges/marsh/refuge.yaml: contact.agency: no record has the key or the path agency-gone",
        ),
    ],
    ids=["text", "a list", "nothing", "a fraction", "an empty list", "no such record"],
)
def test_what_is_wrong_on_the_way_to_a_field_is_one_error_at_its_place(
    tmp_path,
    fields,
    message,
):
    assert listed(
        compiled(tmp_path, marsh(fields, 'edges = [EdgeRule("contact.agency", "ASKS")]')).errors
    ) == [message]


@pytest.mark.parametrize(
    ("field", "contact", "code", "advice"),
    [
        (
            "contact.agency",
            "[{agency: agency-lands}]",
            "BAD_VALUE",
            'EdgeRule("contact", ..., key_from=...) makes a relationship of each entry',
        ),
        (
            "contact.office.agency",
            "{office: [{agency: agency-lands}]}",
            "BAD_REFERENCE",
            "contact.office: is a list, and a mapping with the field agency belongs here; key_from reads a field of "
            "each entry of a list",
        ),
    ],
)
def test_a_list_of_entries_on_the_way_is_told_about_key_from_once(
    tmp_path,
    field,
    contact,
    code,
    advice,
):
    [error] = compiled(tmp_path, marsh(f"contact: {contact}", f'edges = [EdgeRule("{field}", "ASKS")]')).errors

    assert error.code == code
    assert advice in error.detail


@pytest.mark.parametrize(
    ("fields", "contact"),
    [
        ("", "{agency: agency-gone}"),
        ('"contact.phone": 5', "{agency: agency-lands, phone: 7}"),
    ],
    ids=["a reference", "a value with the place of a field of the marker"],
)
def test_a_mapping_in_a_part_of_the_folder_is_named_with_its_file(
    tmp_path,
    fields,
    contact,
):
    files = marsh(fields, 'edges = [EdgeRule("contact.agency", "ASKS")]') | {
        f"{MARSH}/contact.yaml": f"contact: {contact}\n",
    }
    [error] = compiled(tmp_path, files).errors

    assert (error.file, error.subject) == (f"{MARSH}/contact.yaml", f"{MARSH}/contact.yaml")


def test_a_field_whose_own_name_holds_the_dot_comes_first(tmp_path):
    fields = '"contact.agency": agency-lands\ncontact: {agency: agency-water}'
    refuges = 'flatten = ("contact",)\nedges = [EdgeRule("contact.agency", "ASKS")]'

    assert edges(compiled(tmp_path, marsh(fields, refuges))) == {
        ("refuge-marsh", "ASKS", "agency-lands"): {},
    }


@pytest.mark.parametrize(
    ("fields", "refuges", "unread", "given"),
    [
        (
            '"contact.agency": agency-lands\ncontact: {agency: agency-water}',
            'edges = [EdgeRule("contact.agency", "ASKS")]',
            "contact",
            {"contact.agency": "agency-lands", "contact_agency": "agency-water"},
        ),
        (
            '"contact.phone": 5\ncontact: {phone: 7}',
            "def project(self, ctx, node):\n    super().project(ctx, node)",
            "contact",
            {"contact.phone": 5, "contact_phone": 7},
        ),
        (
            '"contact.phone": 5\ncontact: {agency: agency-lands, phone: 7}',
            'edges = [EdgeRule("contact.agency", "ASKS")]',
            "contact.phone",
            {"contact.phone": 5, "contact_agency": "agency-lands", "contact_phone": 7},
        ),
    ],
    ids=["the field of a rule", "a field beside a project", "a field beside that of a rule"],
)
def test_a_value_is_told_apart_from_a_field_whose_own_name_is_its_place(
    tmp_path,
    fields,
    refuges,
    unread,
    given,
):
    [error] = compiled(tmp_path, marsh(fields, refuges)).errors
    found = compiled(tmp_path, marsh(fields, f'flatten = ("contact",)\n{refuges}'))

    assert (error.code, error.detail.partition(":")[0]) == ("UNREAD_FIELD", unread)
    assert listed(found.errors) == []
    assert props(found) == given


@pytest.mark.parametrize(
    ("fields", "field", "given"),
    [
        (
            '"contact.agency": agency-lands\ncontact: {agency: {id: agency-water}}',
            "contact.agency",
            {"contact.agency": "agency-lands", "contact_agency_id": "agency-water"},
        ),
        (
            'contact: {"info.agency": {id: agency-water}}',
            "contact.info.agency",
            {"contact_info.agency_id": "agency-water"},
        ),
    ],
    ids=["of another field", "of no field"],
)
def test_flatten_takes_a_mapping_that_has_the_place_of_a_rule_and_other_names(
    tmp_path,
    fields,
    field,
    given,
):
    """The rule reads another field, or none."""
    refuges = f'flatten = ("contact",)\nedges = [EdgeRule("{field}", "ASKS")]'
    found = compiled(tmp_path, marsh(fields, refuges))

    assert listed(found.errors) == []
    assert props(found) == given
    assert listed(compiled(tmp_path, marsh(fields.replace("{id: agency-water}", "[]"), refuges)).errors) == [
        f"BAD_VALUE {MARSH}/refuge.yaml: {field}: is an empty list; leave the field out"
    ]


def test_the_path_of_a_record_in_a_mapping_needs_a_rule(tmp_path):
    """A field of the record itself gives a relationship without one."""
    fields = "contact: {agency: agencies/lands.yaml}\nowner: agencies/lands.yaml"
    found = compiled(tmp_path, marsh(fields, 'flatten = ("contact",)'))

    assert edges(found) == {("refuge-marsh", "OWNER", "agency-lands"): {}}


def test_a_project_that_reads_the_rest_of_the_mapping_leaves_nothing_unread(
    tmp_path,
):
    refuges = '''
edges = [EdgeRule("contact.agency", "ASKS")]

def project(self, ctx, node):
    super().project(ctx, node)
    node.set("phone", ctx.data()["contact"]["phone"], at="contact.phone")
'''
    fields = 'contact: {phone: "555", agency: agency-lands}'
    found = compiled(tmp_path, marsh(fields, refuges))

    assert listed(found.errors) == []
    assert props(found) == {"phone": "555"}
    [error] = compiled(tmp_path, marsh(f"{fields[:-1]}, fax: 1}}", refuges)).errors
    assert error.detail == (
        "contact.fax: no rule reads this field; `project` can read it, and ignore_fields = (\"contact.fax\",) "
        "leaves it out"
    )


# --- the place in a list ------------------------------------------------------

STOPS = 'edges = [EdgeRule("near", "NEAR", position_as="position")]'


def test_position_as_counts_the_entries_of_a_list_from_one(tmp_path):
    fields = "near: [agency-water, agency-lands, agencies/birds.yaml]"

    assert edges(compiled(tmp_path, marsh(fields, STOPS))) == {
        ("refuge-marsh", "NEAR", "agency-water"): {"position": 1},
        ("refuge-marsh", "NEAR", "agency-lands"): {"position": 2},
        ("refuge-marsh", "NEAR", "agency-birds"): {"position": 3},
    }


@pytest.mark.parametrize(
    ("fields", "refuges", "given"),
    [
        ("near: agency-water", STOPS, {("refuge-marsh", "NEAR", "agency-water"): {"position": 1}}),
        (
            "way: {calls: [{at: agency-water, day: Monday}, {at: agency-lands}]}",
            'edges = [EdgeRule("way.calls", "CALLS_AT", key_from="at", props_from=("day",), position_as="number")]',
            {
                ("refuge-marsh", "CALLS_AT", "agency-water"): {"day": "Monday", "number": 1},
                ("refuge-marsh", "CALLS_AT", "agency-lands"): {"number": 2},
            },
        ),
        (
            "near: [agency-water, agency-lands]",
            'edges = [EdgeRule("near", "NEAR", incoming=True, position_as="position")]',
            {
                ("agency-water", "NEAR", "refuge-marsh"): {"position": 1},
                ("agency-lands", "NEAR", "refuge-marsh"): {"position": 2},
            },
        ),
    ],
    ids=["one value", "entries in a mapping", "incoming"],
)
def test_position_as_serves_each_form_of_a_rule(
    tmp_path,
    fields,
    refuges,
    given,
):
    found = compiled(tmp_path, marsh(fields, refuges))

    assert listed(found.errors) == []
    assert edges(found) == given


def test_another_order_of_the_list_changes_the_positions_alone(tmp_path):
    before = marsh("near: [agency-water, agency-lands, agency-birds]", STOPS)
    after = marsh("near: [agency-lands, agency-water, agency-birds]", STOPS)

    assert [
        (op.dst, op.set)
        for op in planned(tmp_path, before, after).ops
        if isinstance(op, SetEdgeProps)
    ] == [("agency-lands", {"position": 1}), ("agency-water", {"position": 2})]


@pytest.mark.parametrize(
    "fields",
    ["near: [agency-water, agency-lands, agency-water]", "near: [agency-water, agency-lands, agencies/water.yaml]"],
    ids=["the same text", "its id and its path"],
)
def test_a_record_that_stands_in_the_list_twice_is_an_error(tmp_path, fields):
    [error] = compiled(tmp_path, marsh(fields, STOPS)).errors

    assert (error.code, error.detail.partition(":")[0]) == ("EDGE_CONFLICT", "near[2]")


def test_a_record_that_stands_in_the_list_twice_can_have_records_of_its_own(
    tmp_path,
):
    [error] = compiled(tmp_path, marsh("near: [agency-water, agency-water]", STOPS)).errors

    assert error.detail == (
        "near[1]: gives the relationship that near[0] gives; a relationship holds one position, so write it once, "
        "or give each position a record of its own that lies between the two nodes"
    )


def test_a_pending_reference_has_its_position(tmp_path):
    deferred = 'edges = [EdgeRule("near", "NEAR", on_missing="defer", position_as="position")]'
    before = marsh("near: [agency-water, agency-late]", deferred)
    after = before | {"agencies/late.yaml": "id: agency-late\n"}
    [waits] = compiled(tmp_path, before).pending

    assert dict(waits.props) == {"position": 2}
    assert [
        op
        for op in planned(tmp_path, before, after).ops
        if isinstance(op, CreateEdge)
    ] == [CreateEdge("refuge-marsh", "NEAR", "agency-late", {"position": 2})]


# --- a key within that of the record around -----------------------------------

SIGNED = rules() | {
    f"{MARSH}/refuge.yaml": "id: refuge-marsh\n",
    f"{MARSH}/tracks/otter.yaml": "number: 1\n",
    f"{MARSH}/tracks/heron/track.yaml": "number: 2\n",
    f"{MARSH}/tracks/heron/signs/gate.yaml": "number: 1\n",
    f"{FERN}/refuge.yaml": "id: refuge-fern\n",
    f"{FERN}/tracks/otter.yaml": "number: 1\n",
}


def test_a_key_starts_with_that_of_the_record_around(tmp_path):
    """At any depth, and the own field stays a property as it is."""
    found = compiled(tmp_path, SIGNED)

    assert listed(found.errors) == []
    assert found.graph.nodes.keys() == {
        "refuge-marsh",
        "refuge-marsh/1",
        "refuge-marsh/2",
        "refuge-marsh/2/1",
        "refuge-fern",
        "refuge-fern/1",
    }
    assert found.graph.nodes["refuge-marsh/2/1"].props == {"number": 1}


@pytest.mark.parametrize(
    "reference",
    ["refuge-marsh/2", f"{MARSH}/tracks/heron", f"{MARSH}/tracks/heron/track.yaml"],
    ids=["its key", "its folder", "its file"],
)
def test_a_reference_holds_the_whole_key_or_the_path(tmp_path, reference):
    files = SIGNED | {f"{FERN}/tracks/otter.yaml": f"number: 1\ncrosses: {reference}\n"}

    assert ("refuge-fern/1", "CROSSES", "refuge-marsh/2") in compiled(tmp_path, files).graph.edges


@pytest.mark.parametrize(
    ("path", "field", "text", "whole"),
    [
        (f"{MARSH}/tracks/otter.yaml", "crosses", "2", "refuge-marsh/2"),
        (f"{MARSH}/tracks/otter.yaml", "crosses", "2/1", "refuge-marsh/2/1"),
        (f"{MARSH}/tracks/heron/signs/gate.yaml", "points_to", "2", "refuge-marsh/2"),
        (f"{MARSH}/tracks/heron/signs/gate.yaml", "points_to", "1", "refuge-marsh/1"),
        (f"{MARSH}/tracks/heron/track.yaml", "crosses", "1", "refuge-marsh/1"),
        (f"{MARSH}/refuge.yaml", "crosses", "2", "refuge-marsh/2"),
        (f"{MARSH}/tracks/otter.yaml", "crosses", "1", None),
        (f"{FERN}/tracks/otter.yaml", "crosses", "2", None),
    ],
    ids=[
        "beside it",
        "in the one beside it",
        "around it",
        "with the number of its own",
        "with one below it too",
        "below it",
        "its own",
        "elsewhere",
    ],
)
def test_a_reference_by_the_own_part_of_a_key_names_the_whole_one(
    tmp_path,
    path,
    field,
    text,
    whole,
):
    """From the record around outwards, and then in the record itself."""
    files = SIGNED | rules('edges = [EdgeRule("crosses", "CROSSES")]')
    found = compiled(tmp_path, files | {path: f"{files[path]}{field}: {text}\n"})
    hint = f"; write {whole}, the whole key" if whole else ""

    assert listed(found.errors) == [f"DANGLING_REF {path}: {field}: no record has the key or the path {text}{hint}"]


def test_references_by_the_own_part_of_a_key_are_one_error(tmp_path):
    """In all records that write one, whatever record is around them."""
    files = SIGNED | {
        f"{FERN}/tracks/reed.yaml": "number: 9\ncrosses: 1\n",
        f"{MARSH}/tracks/reed.yaml": "number: 9\ncrosses: [1, 2]\n",
    }
    [error] = compiled(tmp_path, files).errors

    assert (error.code, error.count) == ("DANGLING_REF", 3)
    assert error.detail.endswith("no record has the key or the path 1; write refuge-fern/1, the whole key")


@pytest.mark.parametrize("on_missing", ["fail", "defer"])
@pytest.mark.parametrize("text", ["refuge-marsh/", "refuge-marsh/2/", "/2", f"{MARSH}/"])
def test_a_reference_with_a_slash_at_an_end_is_told(
    tmp_path,
    text,
    on_missing,
):
    """The last part of a key can be that of a record that has none yet, and
    no part is empty."""
    changed = {
        name: content.replace('"CROSSES")', f'"CROSSES", on_missing="{on_missing}")')
        for name, content in SIGNED.items()
    }
    found = compiled(tmp_path, changed | {f"{FERN}/tracks/otter.yaml": f"number: 1\ncrosses: {text}\n"})

    assert [error.code for error in found.errors] == ["DANGLING_REF"] * (on_missing == "fail")
    assert [edge.dst for edge in found.pending] == [text] * (on_missing == "defer")


def test_two_records_of_one_folder_with_one_number_share_a_key(tmp_path):
    files = SIGNED | {f"{MARSH}/tracks/reed.yaml": "number: 1\n"}
    [error] = compiled(tmp_path, files).errors

    assert (error.code, error.key) == ("DUPLICATE_KEY", "refuge-marsh/1")
    assert error.places == ((f"{MARSH}/tracks/otter.yaml", ""), (f"{MARSH}/tracks/reed.yaml", ""))
    assert error.detail.endswith("; change all but one")


def test_the_records_of_a_copied_folder_are_no_mistakes_of_their_own(tmp_path):
    """Another key for one of the two folders gives each record in them its
    own."""
    copies = {
        path.replace(MARSH, "refuges/copy"): content
        for path, content in SIGNED.items()
        if path.startswith(MARSH)
    }
    [error] = compiled(tmp_path, SIGNED | copies).errors
    corrected = compiled(tmp_path, SIGNED | copies | {"refuges/copy/refuge.yaml": "id: refuge-copy\n"})

    assert (error.code, error.key, error.count) == ("DUPLICATE_KEY", "refuge-marsh", 2)
    assert not corrected.errors

    twice = {"refuges/copy/tracks/reed.yaml": "number: 1\n"}
    assert [
        error.key
        for error in compiled(tmp_path, SIGNED | copies | twice).errors
    ] == ["refuge-marsh", "refuge-marsh/1"]


def test_two_kinds_with_one_number_in_one_folder_share_a_key(tmp_path):
    files = SIGNED | {f"{MARSH}/signs/gate.yaml": "number: 1\n"}
    [error] = compiled(tmp_path, files).errors

    assert listed([error]) == [
        f"DUPLICATE_KEY {MARSH}/signs/gate.yaml: 2 sources have the key refuge-marsh/1, and a key is that of one node; "
        f"all records in {MARSH} share one range of keys, so give each kind a form of its own, such as track-1"
    ]


@pytest.mark.parametrize(
    ("path", "fields", "error"),
    [
        (
            "tracks/lost.yaml",
            "number: 1",
            "NEEDS_PARENT tracks/lost.yaml: has no key, because Tracks puts that of the record around it before the "
            "field number, and no folder around this one is a record",
        ),
        (
            f"{MARSH}/tracks/lost.yaml",
            "name: Lost",
            f"MISSING_IDENTITY_FIELD {MARSH}/tracks/lost.yaml: number is missing, so the record has no key",
        ),
        (
            f"{MARSH}/tracks/lost.yaml",
            "number: 2.5",
            f"BAD_VALUE {MARSH}/tracks/lost.yaml: number: is a fraction, and a key is text or a whole number; put it "
            "in quotes",
        ),
        (
            f"{MARSH}/tracks/lost.yaml",
            f"number: {'x' * 3990}",
            f"BAD_VALUE {MARSH}/tracks/lost.yaml: number: the key, which starts with that of the record around, is "
            "longer than 4,000 bytes, the most that a key has",
        ),
    ],
    ids=["no record around", "no field", "a fraction", "too long together"],
)
def test_a_record_without_a_whole_key_is_an_error(
    tmp_path,
    path,
    fields,
    error,
):
    assert listed(compiled(tmp_path, SIGNED | {path: f"{fields}\n"}).errors) == [error]


@pytest.mark.parametrize("reference", ["refuge-marsh/2", "refuge-marsh/2/1"])
@pytest.mark.parametrize(
    ("path", "broken"),
    [
        (f"{MARSH}/tracks/heron/track.yaml", "number: 2\nclosed:\n"),
        (f"{MARSH}/tracks/heron/track.yaml", "name: Heron\n# number: 2\n"),
        (f"{MARSH}/refuge.yaml", "# id: refuge-marsh\nname: Marsh\n"),
    ],
    ids=["its own mistake", "no number of its own", "no key around"],
)
def test_a_reference_to_a_record_whose_key_has_to_wait_is_no_second_error(
    tmp_path,
    reference,
    path,
    broken,
):
    files = SIGNED | {path: broken, f"{FERN}/tracks/otter.yaml": f"number: 1\ncrosses: {reference}\n"}

    assert {
        error.subject
        for error in compiled(tmp_path, files).errors
    } == {path}


def test_a_record_without_a_key_that_lies_elsewhere_hides_no_wrong_number(
    tmp_path,
):
    """The file of the agency holds the number of the missing track."""
    files = SIGNED | {
        f"{FERN}/tracks/otter.yaml": "number: 1\ncrosses: refuge-marsh/7\n",
        "agencies/water.yaml": "name: Water Board\noffices: 7\n",
    }

    assert [
        (error.code, error.subject)
        for error in compiled(tmp_path, files).errors
    ] == [("MISSING_IDENTITY_FIELD", "agencies/water.yaml"), ("DANGLING_REF", f"{FERN}/tracks/otter.yaml")]


def test_a_reference_into_a_record_that_no_file_holds_is_an_error_beside_others(
    tmp_path,
):
    files = SIGNED | {
        f"{MARSH}/tracks/heron/track.yaml": "number: 2\nclosed:\n",
        f"{FERN}/tracks/otter.yaml": "number: 1\ncrosses: refuge-gone/2\n",
    }

    assert (
        f"DANGLING_REF {FERN}/tracks/otter.yaml: crosses: no record has the key or the path refuge-gone/2"
        in listed(compiled(tmp_path, files).errors)
    )


# --- such a key from one commit to the next -----------------------------------


def moved(files: Files, was: str, now: str) -> Files:
    """The files with those of a folder, or one file, at another path."""
    return without(files, was) | {
        path.replace(was, now, 1): text
        for path, text in files.items()
        if path.startswith(was)
    }


def test_a_folder_that_moves_with_its_records_changes_no_node(tmp_path):
    plan = planned(tmp_path, SIGNED, moved(SIGNED, MARSH, "refuges/north/marsh"))

    assert (plan.ops, plan.warnings, plan.errors) == ((), (), ())


OTHER_RULES = {
    "manifests/reserves.py": SIGNED["manifests/reserves.py"].replace('label = "Agency"', 'label = "Office"'),
}


@pytest.mark.parametrize("new_rules", [{}, OTHER_RULES], ids=["the same rules", "other rules"])
def test_a_record_that_moves_to_another_folder_becomes_another_node(
    tmp_path,
    new_rules,
):
    after = moved(SIGNED, f"{MARSH}/tracks/heron", f"{FERN}/tracks/heron") | new_rules
    plan = planned(tmp_path, SIGNED, after)

    assert listed(plan.errors) == []
    assert (set(plan.deleted), set(plan.created)) == (
        {"refuge-marsh/2", "refuge-marsh/2/1"},
        {"refuge-fern/2", "refuge-fern/2/1"},
    )
    assert [
        warning.code
        for warning in plan.warnings
    ] == ["REIDENTIFICATION"]
    assert "The key was refuge-marsh/2 and is refuge-fern/2" in plan.warnings[0].detail


@pytest.mark.parametrize("new_rules", [{}, OTHER_RULES], ids=["the same rules", "other rules"])
def test_another_key_of_the_record_around_is_one_warning_for_all_in_it(
    tmp_path,
    new_rules,
):
    after = SIGNED | {f"{MARSH}/refuge.yaml": "id: refuge-reed\n"} | new_rules
    plan = planned(tmp_path, SIGNED, after)
    [warning] = plan.warnings

    assert listed(plan.errors) == []
    assert set(plan.created) == {"refuge-reed", "refuge-reed/1", "refuge-reed/2", "refuge-reed/2/1"}
    assert (warning.code, warning.count) == ("REIDENTIFICATION", 4)


OTTER = f"{MARSH}/tracks/otter.yaml"
NUMBERED = rules() | {f"{MARSH}/refuge.yaml": "id: refuge-marsh\n", f"{FERN}/refuge.yaml": "id: refuge-fern\n"}
CROSSING = f"{FERN}/tracks/crossing.yaml"


def crossing(*others: str, field: str = "crosses") -> Files:
    """A track in another refuge that refers to these."""
    return {CROSSING: f"number: 90\n{field}: [{', '.join(others)}]\n"}


def said_of(found, code: str = "DANGLING_REF") -> list[str]:
    """What became of the record of each reference that leads to none."""
    return [
        entry.detail.rpartition("; ")[2]
        for entry in (*found.errors, *found.warnings)
        if entry.code == code
    ]


@pytest.mark.parametrize("fields", ["name: Otter Loop\n", "disc: 1\nname: Otter Loop\n"])
@pytest.mark.parametrize(
    "now",
    [f"{MARSH}/tracks/7.yaml", f"{FERN}/tracks/loop.yaml"],
    ids=["in its folder", "in another one"],
)
def test_a_record_that_moves_and_gets_another_number_is_recognised(
    tmp_path,
    fields,
    now,
):
    """A new number is the usual case in another folder, where the old one is
    taken. `disc` holds the same as the number of before."""
    before = NUMBERED | {OTTER: f"number: 1\n{fields}"}
    after = NUMBERED | {now: f"number: 7\n{fields}"}
    key = "refuge-marsh/7" if now.startswith(MARSH) else "refuge-fern/7"

    for held, became in (
        (OTTER, f"the record that had it is at {now}"),
        ("refuge-marsh/1", f"the record that had it has the key {key} now"),
    ):
        assert said_of(planned(tmp_path, before | crossing(held), after | crossing(held))) == [became]

    assert listed(planned(tmp_path, before, after).warnings) == [
        f"REIDENTIFICATION {now}: {OTTER} moved here. The key was refuge-marsh/1 and is {key}: the node "
        f"refuge-marsh/1 is deleted, and {key} is created"
    ]


def tracks_of_marsh(*names: str) -> Files:
    """Tracks with these names in the order of their numbers. The name of a
    file starts with the number."""
    return {
        f"{MARSH}/tracks/{number:02}-{name}.yaml": f"number: {number}\nname: {name}\n"
        for number, name in enumerate(names, start=1)
    }


def test_a_new_first_record_moves_the_numbers_of_the_others_up(tmp_path):
    """Each node takes the fields of another record, so what other programs
    linked to it stays with the number. It is one change."""
    path = f"{MARSH}/tracks/01-fog.yaml"
    before = NUMBERED | tracks_of_marsh("fog", "moss", "reed")
    after = NUMBERED | tracks_of_marsh("dew", "fog", "moss", "reed")

    assert said_of(planned(tmp_path, before | crossing(path), after | crossing(path))) == [
        f"the record that had it is at {MARSH}/tracks/02-fog.yaml"
    ]

    plan = planned(tmp_path, before, after)
    [warning] = plan.warnings
    assert (plan.deleted, plan.created) == ((), ("refuge-marsh/4",))
    assert (warning.code, warning.count) == ("REIDENTIFICATION", 3)
    assert warning.detail == (
        f"{path} moved here. The key was refuge-marsh/1 and is refuge-marsh/2: another record takes over the node "
        "refuge-marsh/1, and this one takes over the node refuge-marsh/2"
    )


def test_a_record_that_takes_the_number_of_a_deleted_one_is_another_record(
    tmp_path,
):
    """The number says which node it is, and the file which record."""
    heron = f"{MARSH}/tracks/heron.yaml"
    before = NUMBERED | {heron: "number: 1\nname: Heron\n", OTTER: "number: 2\nname: Otter\n"}
    after = NUMBERED | {OTTER: "number: 1\nname: Otter\n"}
    follows = {CROSSING: f"number: 90\nfollows: {heron}\n"}
    gone = ["the record that had it, refuge-marsh/1, is gone"]

    assert said_of(planned(tmp_path, before | crossing(heron), after | crossing(heron))) == gone
    assert said_of(planned(tmp_path, before | follows, after | follows), "BROKEN_PATH") == gone


def test_a_record_that_moves_is_not_taken_for_the_one_that_takes_its_path(
    tmp_path,
):
    before = NUMBERED | crossing("refuge-marsh/1") | {OTTER: "number: 1\nname: Reed\n"}
    after = before | {OTTER: "number: 2\nname: Rush\n", f"{FERN}/tracks/otter.yaml": before[OTTER]}

    assert said_of(planned(tmp_path, before, after)) == ["the record that had it has the key refuge-fern/1 now"]


def test_a_renamed_file_with_the_same_number_and_an_edit_is_the_same_record(
    tmp_path,
):
    before = NUMBERED | crossing(OTTER) | {OTTER: "number: 1\nname: Otter\n"}
    after = without(before, OTTER) | {f"{MARSH}/tracks/loop.yaml": "number: 1\nname: Otter Loop\n"}

    assert said_of(planned(tmp_path, before, after)) == [f"the record that had it is at {MARSH}/tracks/loop.yaml"]


def test_records_that_say_no_more_than_a_number_move_with_the_one_around_them(
    tmp_path,
):
    """Both refuges have another folder and another id now, and each has a
    track with the number 1."""
    elsewhere = {
        "refuges/bog/refuge.yaml": "id: refuge-bog\n",
        "refuges/bog/tracks/crossing.yaml": "number: 90\ncrosses: [refuge-fern/1, refuge-marsh/1]\n",
    }
    before = rules() | elsewhere | {
        f"{FERN}/refuge.yaml": "id: refuge-fern\nname: Fern\n",
        f"{FERN}/tracks/otter.yaml": "number: 1\n",
        f"{MARSH}/refuge.yaml": "id: refuge-marsh\nname: Marsh\n",
        OTTER: "number: 1\n",
    }
    after = rules() | elsewhere | {
        "refuges/north/refuge.yaml": "id: haven-marsh\nname: Marsh\n",
        "refuges/north/tracks/otter.yaml": "number: 1\n",
        "refuges/south/refuge.yaml": "id: reserve-fern\nname: Fern\n",
        "refuges/south/tracks/otter.yaml": "number: 1\n",
    }

    assert said_of(planned(tmp_path, before, after)) == [
        "the record that had it has the key reserve-fern/1 now",
        "the record that had it has the key haven-marsh/1 now",
    ]


def test_a_record_is_found_in_the_folder_that_moved_and_not_in_a_new_one(
    tmp_path,
):
    """The new refuge has an equal file at an equal place."""
    by_path = NUMBERED | rules(identity="PathIdentity()") | crossing(OTTER) | {OTTER: "surface: gravel\n"}
    after = moved(by_path, MARSH, "refuges/reed") | {
        "refuges/bog/refuge.yaml": "id: refuge-bog\n",
        "refuges/bog/tracks/otter.yaml": by_path[OTTER],
    }

    assert said_of(planned(tmp_path, by_path, after)) == ["the record that had it is at refuges/reed/tracks/otter.yaml"]


def test_a_record_that_moves_is_not_taken_for_one_of_another_kind(tmp_path):
    """The track has another number now, and the sign in it has the file that
    the track had."""
    heron, elsewhere = f"{MARSH}/tracks/heron", f"{FERN}/tracks/heron"
    before = SIGNED | {f"{heron}/track.yaml": "number: 1\n", OTTER: "number: 2\n"}
    after = moved(before, heron, elsewhere) | {f"{elsewhere}/track.yaml": "number: 7\n"}

    assert listed(planned(tmp_path, before, after).warnings) == [
        f"REIDENTIFICATION {elsewhere}/signs/gate.yaml: {heron}/signs/gate.yaml moved here. The key was "
        "refuge-marsh/1/1 and is refuge-fern/7/1: the node refuge-marsh/1/1 is deleted, and refuge-fern/7/1 is created"
    ]


def test_a_record_that_gets_another_label_with_its_folder_is_the_same_record(
    tmp_path,
):
    archived = """
class Archived(NodeManifest):
    label = "Archived"

    def matches(self, ctx):
        return ctx.path.startswith("archive/")
"""
    by_path = NUMBERED | rules(identity="PathIdentity()") | {OTTER: "surface: gravel\n"}
    by_path["manifests/reserves.py"] += archived
    plan = planned(tmp_path, by_path, moved(by_path, OTTER, "archive/tracks/otter.yaml"))
    [warning] = plan.warnings

    assert (plan.deleted, plan.created) == ((OTTER,), ("archive/tracks/otter.yaml",))
    assert warning.code == "REIDENTIFICATION"


def test_a_reference_into_a_record_that_lost_its_key_is_no_second_mistake(
    tmp_path,
):
    before = SIGNED | crossing("refuge-marsh", "refuge-marsh/1", "refuge-marsh/2/1")
    plan = planned(tmp_path, before, before | {f"{MARSH}/refuge.yaml": "name: Marsh\n"})

    assert [error.code for error in plan.errors] == ["MISSING_IDENTITY_FIELD"]


@pytest.mark.parametrize("identity", ['FieldIdentity("number", within_parent=True)', "PathIdentity()"])
def test_a_plan_with_other_rules_and_a_record_without_a_key_lists_the_errors(
    tmp_path,
    identity,
):
    before = NUMBERED | rules(identity=identity) | {OTTER: "number: 1\n"}
    after = before | rules(identity='FieldIdentity("code")') | {CROSSING: "code: a\ncrosses: refuge-nowhere\n"}

    assert [
        (error.code, error.subject)
        for error in planned(tmp_path, before, after).errors
    ] == [("DANGLING_REF", CROSSING), ("MISSING_IDENTITY_FIELD", OTTER)]


def test_rules_that_give_a_record_another_key_warn_of_no_record_in_it(
    tmp_path,
):
    """The plan is refused, so it changes no key."""
    before = SIGNED | {
        f"{MARSH}/refuge.yaml": "id: refuge-marsh\ncode: marsh\n",
        f"{FERN}/refuge.yaml": "id: refuge-fern\ncode: fern\n",
    }
    other = SIGNED["manifests/reserves.py"].replace('FieldIdentity("id")', 'FieldIdentity("code")', 1)
    plan = planned(tmp_path, before, before | {"manifests/reserves.py": other})

    assert ([error.code for error in plan.errors], plan.warnings) == (["REIDENTIFICATION_UNSUPPORTED"], ())


def test_rules_that_put_the_key_of_the_record_around_before_the_own_one_are_refused(
    tmp_path,
):
    """The files did not change, so whatever other programs added to the nodes
    would be lost."""
    before = SIGNED | rules(identity='FieldIdentity("code")') | {
        f"{MARSH}/tracks/otter.yaml": "number: 1\ncode: 7\n",
        f"{MARSH}/tracks/heron/track.yaml": "number: 2\ncode: 8\n",
        f"{FERN}/tracks/otter.yaml": "number: 1\ncode: 9\n",
    }
    [error] = planned(tmp_path, before, before | rules()).errors

    assert (error.code, error.count) == ("REIDENTIFICATION_UNSUPPORTED", 3)
    assert "the key refuge-fern/1 in place of 9" in error.detail


def test_an_error_about_a_reference_names_the_key_that_the_record_has_now(
    tmp_path,
):
    before = SIGNED | {f"{FERN}/tracks/otter.yaml": "number: 1\ncrosses: refuge-marsh/2\n"}
    after = before | {f"{MARSH}/tracks/heron/track.yaml": "number: 5\n"}
    [error] = planned(tmp_path, before, after).errors

    assert error.detail == (
        "crosses: no record has the key or the path refuge-marsh/2; the record that had it has the key "
        "refuge-marsh/5 now"
    )
