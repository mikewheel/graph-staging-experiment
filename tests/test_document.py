"""The document that `ctx.data()` returns: it works as a dict, it cannot be
changed, and it notes what was read."""

from __future__ import annotations

import copy
import json
import operator

import pytest

from graphstage.document import Document, MissingField, Reads, SourceDocument, below, read_only

pytestmark = pytest.mark.compiler

RECORD = {
    "id": "refuge-quillbrook",
    "tags": ["wetland", "heron"],
    "contact": {"phone": "555 0142", "address": {"street": "4 Pennywhistle Lane"}},
    "managers": [
        {"agency": "agency-tamberly-lands", "role": "owner"},
        {"agency": "agency-fernhollow", "role": "warden"},
    ],
}


def document_of(record: dict, reads: Reads | None = None) -> Document:
    return read_only(record, (reads or Reads()).log)


def places(unread) -> list[str]:
    """The places of what `Reads.unread` gives."""
    return [
        below(mapping._place, path[-1])
        for mapping, path, _ in unread
    ]


def unread_after(read, record: dict = RECORD) -> list[str]:
    """The places that nothing read, once `read` ran on the document."""
    reads = Reads()
    document = document_of(record, reads)
    read(document)

    return places(reads.unread(document, ()))


# --- it works as a dict ---------------------------------------------------------


@pytest.mark.parametrize(
    "use",
    [
        lambda record: record["contact"]["phone"],
        lambda record: record.get("closed", "never"),
        lambda record: ("id" in record, "closed" in record),
        lambda record: list(record),
        lambda record: list(reversed(record)),
        lambda record: dict(record.items()),
        lambda record: (list(record.keys()), list(record.values())),
        lambda record: {**record},
        lambda record: dict(record),
        lambda record: dict(**record["contact"]),
        lambda record: record | {"id": "refuge-fernhollow"},
        lambda record: {"id": "refuge-fernhollow", "area": 12} | record,
        lambda record: (record == RECORD, record != RECORD, RECORD == record, record == {}),
        lambda record: ({"agency": "agency-fernhollow", "role": "warden"} in record["managers"]),
        lambda record: json.dumps(record),
        lambda record: json.dumps(record, indent=2, sort_keys=True),
        lambda record: (str(record), repr(record), f"{record}"),
        lambda record: "{id}".format_map(record),
        lambda record: operator.itemgetter("id", "tags")(record),
        lambda record: (len(record), bool(record), isinstance(record, dict)),
        lambda record: (record["tags"][0], record["tags"][:1], record["tags"] + ["dune"]),
        lambda record: isinstance(record["tags"], list),
        lambda record: sorted(
            manager["role"]
            for manager in record["managers"]
        ),
        lambda record: copy.copy(record["tags"]),
        lambda record: copy.copy(record),
    ],
)
def test_a_rule_can_use_the_document_as_a_plain_dict(use):
    assert use(document_of(RECORD)) == use(RECORD)


def test_a_match_statement_reads_a_document():
    match document_of(RECORD):
        case {"contact": {"phone": phone}, **rest}:
            assert phone == "555 0142"
            assert sorted(rest) == ["id", "managers", "tags"]
        case _:
            pytest.fail("the pattern does not match")


def test_a_deep_copy_can_be_changed_at_every_depth():
    record = document_of(RECORD)
    changed = copy.deepcopy(record)
    changed["managers"][0]["role"] = "tenant"
    changed["contact"]["address"]["village"] = "Tamberly"
    changed["tags"].append("dune")

    assert type(changed) is dict and type(changed["tags"]) is list
    assert record == RECORD


def test_a_copy_can_be_changed_and_its_values_cannot():
    changed = document_of(RECORD).copy()
    changed["area"] = 12

    with pytest.raises(TypeError):
        changed["contact"]["phone"] = "555 0143"


@pytest.mark.parametrize(
    "write",
    [
        lambda record: operator.setitem(record, "id", "x"),
        lambda record: operator.delitem(record, "id"),
        lambda record: operator.ior(record, {"id": "x"}),
        lambda record: record.update(id="x"),
        lambda record: record.setdefault("area", 12),
        lambda record: record.pop("id"),
        lambda record: record.popitem(),
        lambda record: record.clear(),
        lambda record: record.__init__({"id": "x"}),
        lambda record: operator.setitem(record["contact"], "phone", "x"),
        lambda record: operator.setitem(record["managers"][0], "role", "x"),
        lambda record: operator.setitem(record["tags"], 0, "x"),
        lambda record: operator.delitem(record["tags"], 0),
        lambda record: operator.iadd(record["tags"], ["x"]),
        lambda record: operator.imul(record["tags"], 2),
        lambda record: record["tags"].append("x"),
        lambda record: record["tags"].extend(["x"]),
        lambda record: record["tags"].insert(0, "x"),
        lambda record: record["tags"].remove("heron"),
        lambda record: record["tags"].pop(),
        lambda record: record["tags"].sort(),
        lambda record: record["tags"].reverse(),
        lambda record: record["tags"].clear(),
        lambda record: record["tags"].__init__(["x"]),
    ],
)
def test_no_write_changes_the_document(write):
    record = document_of(RECORD)

    with pytest.raises(TypeError, match=r"read-only; copy\.deepcopy"):
        write(record)

    assert record == RECORD


# --- what counts as reading -----------------------------------------------------


@pytest.mark.parametrize(
    ("read", "unread"),
    [
        (lambda record: None, ["id", "tags", "contact", "managers"]),
        (lambda record: record["id"], ["tags", "contact", "managers"]),
        (lambda record: (record.get("id"), "tags" in record), ["contact", "managers"]),
        (lambda record: len(record), ["id", "tags", "contact", "managers"]),
        (
            lambda record: list(record),
            [
                "contact.phone",
                "contact.address",
                "managers[0].agency",
                "managers[0].role",
                "managers[1].agency",
                "managers[1].role",
            ],
        ),
        (
            lambda record: [record.items(), record["contact"].values(), record["managers"][0].keys()],
            ["contact.address.street"],
        ),
        (lambda record: json.dumps(record), []),
        (lambda record: str(record), []),
        (lambda record: record == {}, []),
        (lambda record: record["contact"] == record["managers"][0], ["id", "tags"]),
        (lambda record: copy.deepcopy(record), []),
        (lambda record: [list(record), copy.deepcopy(record["managers"]), str(record["contact"])], []),
    ],
)
def test_what_a_rule_reads_is_noted(read, unread):
    assert unread_after(read) == unread


def test_a_name_that_is_read_in_one_entry_counts_as_read_in_all_of_them():
    read = unread_after(
        lambda record: [record["managers"][1]["agency"]],
        {"managers": RECORD["managers"]},
    )

    assert read == ["managers[0].role", "managers[1].role"]


def test_an_unread_field_comes_with_the_close_name_that_a_rule_looked_for():
    reads = Reads()
    document = document_of({"opend": "1987", "managers": [{"rol": "owner"}]}, reads)
    document.get("opened")

    for manager in document["managers"]:
        manager.get("role")

    assert [
        (path, close)
        for _, path, close in reads.unread(document, ())
    ] == [(("opend",), "opened"), (("managers", "rol"), "role")]


def test_the_notes_can_be_shown():
    reads = Reads()
    document_of(RECORD, reads)["id"]

    assert repr(reads) == "Reads(taken=set())"


def test_a_name_that_the_record_has_was_not_looked_for_in_vain():
    reads = Reads()
    document = document_of({"name": "Quillbrook", "names": "Quillbrook Fen"}, reads)
    document["name"]

    [(mapping, path, close)] = reads.unread(document, ())

    assert (mapping is document, path, close) == (True, ("names",), None)


def test_a_field_whose_name_holds_a_dot_is_told_apart_from_the_value_at_the_same_place():
    reads = Reads(taken={("contact.phone",)})
    document = document_of({"contact.phone": 1, "contact": {"phone": 2, "fax": 3}}, reads)
    document["contact"]["fax"]

    assert [
        path
        for _, path, _ in reads.unread(document, ())
    ] == [("contact", "phone")]


def test_a_place_that_is_ignored_covers_all_that_lies_below_it():
    reads = Reads()
    document = document_of(RECORD, reads)
    list(document)

    assert places(reads.unread(document, {"contact", "managers[].role"})) == [
        "managers[0].agency",
        "managers[1].agency",
    ]


@pytest.mark.parametrize(
    ("ignored", "unread"),
    [
        ({"contact.phone", "contact.address"}, ["managers"]),
        ({"contact.phone", "contact.address.street"}, ["managers"]),
        ({"contact.phone"}, ["contact", "managers"]),
        ({"managers[].agency", "managers[].role"}, ["contact"]),
        ({"managers[].role"}, ["contact", "managers"]),
    ],
)
def test_a_mapping_is_read_when_each_value_in_it_is_ignored(ignored, unread):
    reads = Reads()
    document = document_of(RECORD, reads)

    assert places(reads.unread(document, {"id", "tags"} | ignored)) == unread


def test_the_entries_of_a_list_are_read_whichever_of_them_is_no_mapping():
    """The places inside of one that is a list are those of other entries."""
    entries = [["agency-x"], {"agency": "agency-fernhollow", "role": "owner"}, [{"agency": "agency-x"}]]
    reads = Reads()
    document = document_of({"managers": entries}, reads)
    reads.note_entries(document["managers"], ["agency", "role"])

    assert places(reads.unread(document, ())) == ["managers[2][0].agency"]


def test_what_lies_in_a_value_with_a_problem_is_not_unread():
    """The problem can be that a name is misspelled there, or that the value
    is a list where a mapping belongs."""
    reads = Reads()
    record = {
        "opend": 1987,
        "surface": "gravel",
        "managers": [{"agncy": "agency-x"}, {"rank": 1}, [[{"agency": "agency-x"}]]],
        "contact": {"office": [{"agency": "agency-x"}], "fax": 7},
    }
    document = document_of(record, reads)
    document.get("opened")
    document["managers"]
    document["contact"]["office"]

    assert places(reads.unread(document, (), {"", "managers[0]", "managers[2]", "contact.office"})) == [
        "surface",
        "managers[1].rank",
        "contact.fax",
    ]


# --- places -----------------------------------------------------------------------


def test_a_missing_name_is_a_key_error_that_knows_its_place():
    record = document_of({"managers": [{"agncy": "agency-fernhollow", "role": "owner"}]})

    with pytest.raises(KeyError) as missing:
        record["managers"][0]["agency"]

    assert isinstance(missing.value, MissingField)
    assert (missing.value.name, missing.value.place) == ("agency", "managers[0]")
    assert missing.value.close == "agncy"


def test_a_name_that_a_rule_has_read_is_not_offered_for_a_missing_one():
    record = document_of({"tag": "wetland"})
    record["tag"]

    with pytest.raises(MissingField) as missing:
        record["tags"]

    assert missing.value.close is None


@pytest.mark.parametrize(
    ("place", "located"),
    [
        ("contact.phone", ("contact.yaml", "contact.phone")),
        ("managers[1].role", ("refuge.yaml", "managers[1].role")),
        ("managers[1].since", ("refuge.yaml", "managers[1]")),
        ("managers[7]", ("refuge.yaml", "managers")),
        ("contact.address.village", ("contact.yaml", "contact.address")),
        ("a.b", ("contact.yaml", "a.b")),
        ("a.b[0].c.d", ("contact.yaml", "a.b[0].c.d")),
        ("a.b[0].c.e", ("contact.yaml", "a.b[0]")),
        ("contact.gate.code", ("contact.yaml", "contact.gate.code")),
        ("contact.gate.width", ("contact.yaml", "contact.gate")),
        ("contact.gate.lock.key", ("contact.yaml", "contact.gate.lock.key")),
        ("contact.gate.lock.maker", ("contact.yaml", "contact.gate.lock")),
        ("length_miles", ("refuge.yaml", "")),
        ("", ("refuge.yaml", "")),
    ],
)
def test_a_place_leads_to_its_file_and_to_the_part_of_it_that_exists(
    place,
    located,
):
    """A name can hold a dot, also in a mapping."""
    contact = {**RECORD["contact"], "gate": 1, "gate.code": 2, "gate.lock": {"key": 3}}
    record = {**RECORD, "contact": contact, "a.b": [{"c.d": 4}]}
    files = {
        name: "contact.yaml" if name in ("contact", "a.b") else "refuge.yaml"
        for name in record
    }

    assert SourceDocument(document_of(record), files, "refuge.yaml").locate(place) == located


@pytest.mark.parametrize(
    ("place", "is_there"),
    [
        ("contact.address.street", True),
        ("managers[].role", True),
        ("managers[].since", False),
        ("managers.role", False),
        ("tags[]", False),
        ("tags[].url", False),
        ("managers[]", False),
        ("links[].to.key", True),
        ("links[].to.path", True),
        ("links[].to", True),
        ("links[].from.key", False),
        ("managers[0].role", False),
        ("tags[0]", False),
        ("size.width[1]", True),
        ("size.tags[]", True),
        ("notes[]", True),
        ("notes[][]", False),
    ],
)
def test_a_place_without_positions_is_looked_for_in_every_entry(
    place,
    is_there,
):
    record = {
        **RECORD,
        "links": [{"to": {"path": "x"}}, {"to.key": "y"}],
        "size": {"width[1]": 2, "tags[]": ["wide"]},
        "notes[]": ["closed"],
    }
    files = dict.fromkeys(record, "refuge.yaml")

    assert SourceDocument(document_of(record), files, "refuge.yaml").has(place) is is_there
