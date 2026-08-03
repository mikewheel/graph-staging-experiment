"""Cypher emission — SPEC §6's templates as exact text. (Red until M6.)

These strings are hand-written goldens, one of the three places SPEC §8
licenses them (error content, Cypher text, spot-pins). Emit is supposed to be
the dumbest code in the repo, and dumb code is pinnable code: managed nodes
addressed uniformly as (:_Staged {_key}), one statement per op (SetProps: its
SET and REMOVE halves), parameters for values, interpolation only where
openCypher forces it (labels, types, REMOVEd property names) — bare for plain
identifiers, backtick-quoted otherwise, refused only when empty."""

from __future__ import annotations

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


def test_set_props_emits_set_and_remove_halves():
    assert emit_op(SetProps("frank", {"name": "Frank"}, ("employee_no", "badge"))) == [
        Statement(
            "MATCH (n:_Staged {_key: $key}) SET n += $set",
            {"key": "frank", "set": {"name": "Frank"}},
        ),
        Statement(
            "MATCH (n:_Staged {_key: $key}) REMOVE n.badge, n.employee_no",
            {"key": "frank"},
        ),
    ]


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


def test_emit_quotes_non_identifier_names_instead_of_crashing():
    """Legal data must never crash plan emission (audit 2026-08-02): a YAML
    field may carry any string name, so REMOVE — the one place prop names hit
    Cypher text — backtick-quotes non-identifiers, doubling embedded
    backticks per openCypher. Same treatment for labels and types from
    hand-built plans."""
    (stmt,) = emit_op(SetProps("k", {}, ("full name",)))
    assert stmt.cypher == "MATCH (n:_Staged {_key: $key}) REMOVE n.`full name`"
    (stmt,) = emit_op(AddLabel("k", "Weird Label"))
    assert stmt.cypher == "MATCH (n:_Staged {_key: $key}) SET n:`Weird Label`"
    (stmt,) = emit_op(SetProps("k", {}, ("back`tick",)))
    assert "REMOVE n.`back``tick`" in stmt.cypher
    (stmt,) = emit_op(CreateEdge("a", "1ST-CHOICE", "b"))
    assert "MERGE (a)-[:`1ST-CHOICE`]->(b)" in stmt.cypher


@pytest.mark.parametrize(
    "op",
    [
        CreateEdge("a", "", "b"),
        AddLabel("k", ""),
        SetProps("k", {}, ("",)),
    ],
)
def test_emit_refuses_only_the_unrenderable(op):
    """The one guard dumb code keeps: an EMPTY name cannot be rendered, quoted
    or otherwise. (Compile never produces one — canon()-empty fields stay
    inert — so this only fires on hand-built or tampered plans.)"""
    with pytest.raises(EmitError):
        emit_op(op)
