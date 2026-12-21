"""The Cypher statement of each op, as exact text (SPEC §6).

The expected strings are written by hand. Every managed node is addressed as
(:_Staged {_key}), one op gives one statement, and keys, property names and
values are parameters. Labels and relationship types are written into the
text, where openCypher has no parameter form: bare for a plain identifier,
quoted with backticks otherwise, and refused when the name could end its own
quoting."""

from __future__ import annotations

import enum

import pytest

from graphstage import (
    AddLabel,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    EmitError,
    RemoveLabel,
    SetProps,
    Statement,
    emit_op,
)

pytestmark = pytest.mark.compiler


def test_create_node_merges_on_key_and_stamps_labels():
    assert emit_op(CreateNode("alice", frozenset({"Person"}), {"id": "alice"})) == [
        Statement(
            "MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key\nSET n:Person",
            {"key": "alice", "props": {"id": "alice"}},
        )
    ]


def test_create_node_labels_are_sorted_in_the_text():
    (stmt,) = emit_op(CreateNode("frank", frozenset({"Person", "Employee"}), {"id": "frank"}))
    assert stmt.cypher.endswith("SET n:Employee:Person")


def test_create_node_without_labels_has_no_label_clause():
    (stmt,) = emit_op(CreateNode("bare", frozenset(), {"id": "x"}))
    assert stmt.cypher == "MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key"


def test_set_props_sends_removals_as_nulls_in_the_same_map():
    (stmt,) = emit_op(SetProps("frank", {"name": "Frank"}, ("employee_no", "badge")))

    assert stmt == Statement(
        "MATCH (n:_Staged {_key: $key}) SET n += $set",
        {"key": "frank", "set": {"badge": None, "employee_no": None, "name": "Frank"}},
    )
    assert list(stmt.params["set"]) == ["badge", "employee_no", "name"]


def test_set_props_removes_a_zero_before_it_sets_it():
    (stmt,) = emit_op(SetProps("k", {"a": -0.0, "b": 0, "c": [0.0], "d": 0.0}, ("e",)))

    assert stmt.cypher == "MATCH (n:_Staged {_key: $key}) SET n += $zeros, n += $set"
    assert stmt.params["zeros"] == {"a": None, "d": None}
    assert repr(stmt.params["set"]) == "{'a': -0.0, 'b': 0, 'c': [0.0], 'd': 0.0, 'e': None}"


def test_set_props_with_only_one_direction_emits_one_statement():
    assert len(emit_op(SetProps("k", {"a": 1}, ()))) == 1
    assert len(emit_op(SetProps("k", {}, ("a",)))) == 1
    assert emit_op(SetProps("k", {}, ())) == []


def test_label_ops():
    assert emit_op(AddLabel("frank", "Employee")) == [
        Statement("MATCH (n:_Staged {_key: $key}) SET n:Employee", {"key": "frank"})
    ]
    assert emit_op(RemoveLabel("frank", "Employee")) == [
        Statement("MATCH (n:_Staged {_key: $key}) REMOVE n:Employee", {"key": "frank"})
    ]


def test_edge_ops():
    assert emit_op(CreateEdge("alice", "MEMBER_OF", "analytics")) == [
        Statement(
            "MATCH (a:_Staged {_key: $src}), (b:_Staged {_key: $dst})\n"
            "MERGE (a)-[:MEMBER_OF]->(b)",
            {"src": "alice", "dst": "analytics"},
        )
    ]
    assert emit_op(DeleteEdge("alice", "MEMBER_OF", "analytics")) == [
        Statement(
            "MATCH (a:_Staged {_key: $src})-[r:MEMBER_OF]->(b:_Staged {_key: $dst})\n"
            "DELETE r",
            {"src": "alice", "dst": "analytics"},
        )
    ]


def test_delete_node_is_plain_delete_never_detach():
    """Unknown foreign edges must fail the delete loudly — a free drift
    alarm (SPEC §6/§7). DETACH would silently eat them."""
    (stmt,) = emit_op(DeleteNode("analytics"))
    assert stmt == Statement("MATCH (n:_Staged {_key: $key}) DELETE n", {"key": "analytics"})
    assert "DETACH" not in stmt.cypher


def test_property_names_stay_out_of_the_query_text():
    """A field may carry any name. Neo4j replaces `\\uXXXX` escapes in the
    query text before parsing it, so a name holding `\\u0060` would close a
    quoted identifier and the rest of the name would run as Cypher."""
    name = "zz\\u0060 WITH n MATCH (m) SET m.pwned = true //"

    (stmt,) = emit_op(SetProps("k", {"full name": "Ada"}, (name,)))

    assert stmt.cypher == "MATCH (n:_Staged {_key: $key}) SET n += $set"
    assert stmt.params == {"key": "k", "set": {"full name": "Ada", name: None}}


def test_labels_and_types_that_are_not_identifiers_are_quoted():
    (stmt,) = emit_op(AddLabel("k", "Weird Label"))
    assert stmt.cypher == "MATCH (n:_Staged {_key: $key}) SET n:`Weird Label`"

    (stmt,) = emit_op(CreateEdge("a", "1ST_CHOICE", "b"))
    assert "MERGE (a)-[:`1ST_CHOICE`]->(b)" in stmt.cypher


class Plain(str, enum.Enum):
    BOSS = "REPORTS_TO"


class Named(str, enum.Enum):
    BOSS = "REPORTS_TO"

    def __str__(self) -> str:
        return self.name


@pytest.mark.parametrize("kind", [Plain, Named])
def test_a_name_from_a_string_enum_is_written_by_its_value(kind):
    """A plan file holds the value, and so does the line `gse plan` prints."""
    for of in (
        lambda name: CreateNode("k", frozenset({name}), {}),
        lambda name: AddLabel("k", name),
        lambda name: RemoveLabel("k", name),
        lambda name: CreateEdge("a", name, "b"),
        lambda name: DeleteEdge("a", name, "b"),
    ):
        assert emit_op(of(kind.BOSS)) == emit_op(of("REPORTS_TO"))


@pytest.mark.parametrize(
    "op",
    [
        CreateEdge("a", "", "b"),
        AddLabel("k", ""),
        AddLabel("k", "back`tick"),
        RemoveLabel("k", "X\\u0060 DETACH DELETE n //"),
        CreateEdge("a", "KNOWS\\u0060]->(b) DETACH DELETE b //", "b"),
        DeleteEdge("a", "back\\slash", "b"),
    ],
)
def test_emit_refuses_a_name_that_could_end_its_own_quoting(op):
    """The compiler never produces one: labels and declared types are
    identifiers, and canon() yields letters, digits and underscores. This
    guards plans built by hand."""
    with pytest.raises(EmitError):
        emit_op(op)
