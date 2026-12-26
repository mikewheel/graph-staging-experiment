"""The Cypher statement for each kind of op, as exact text, and how the ops of
a plan are put into batches.

Labels and relationship types stand in the text, as they are when they are
plain names and between backticks otherwise. Everything else travels in the
rows."""

from __future__ import annotations

import enum
from datetime import date, datetime, time, timezone

import pytest

from graphstage.errors import OpError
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
from graphstage.statements import Batch, batches

pytestmark = pytest.mark.compiler

CREATE_TRACK = """\
UNWIND $rows AS row
MERGE (n:_Staged {_key: row.key})
SET n = row.props, n._key = row.key
SET n:Track
RETURN count(*) AS rows"""

SET_PROPS = """\
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
SET n += row.props
RETURN count(*) AS rows"""

ADD_SEASONAL = """\
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
SET n:Seasonal
RETURN count(*) AS rows"""

REMOVE_SEASONAL = """\
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
REMOVE n:Seasonal
RETURN count(*) AS rows"""

CREATE_MANAGED_BY = """\
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
MERGE (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r = row.props, r._staged = true
RETURN count(*) AS rows"""

SET_MANAGED_BY = """\
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
SET r += row.changes
RETURN count(r) AS rows"""

DELETE_MANAGED_BY = """\
UNWIND $rows AS row
MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)
MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)
OPTIONAL MATCH (a)-[r:MANAGED_BY {_staged: true}]->(b)
DELETE r
RETURN count(r) AS rows"""

DELETE_NODE = """\
UNWIND $rows AS row
MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)
DELETE n
RETURN count(*) AS rows"""

REFUGE, AGENCY = "refuge-quillbrook", "agency-tamberly-lands"


@pytest.mark.parametrize(
    "op, text, row, exact",
    [
        (
            CreateNode("track-otter-loop", {"Track"}, {"name": "Otter Loop", "miles": 2.5}),
            CREATE_TRACK,
            {"key": "track-otter-loop", "props": {"name": "Otter Loop", "miles": 2.5}},
            True,
        ),
        (
            SetProps(REFUGE, {"opened": date(1987, 5, 2)}, ("opend", "dogs")),
            SET_PROPS,
            {"key": REFUGE, "props": {"opened": date(1987, 5, 2), "opend": None, "dogs": None}},
            True,
        ),
        (AddLabel(REFUGE, "Seasonal"), ADD_SEASONAL, {"key": REFUGE}, True),
        (RemoveLabel(REFUGE, "Seasonal"), REMOVE_SEASONAL, {"key": REFUGE}, True),
        (
            CreateEdge(REFUGE, "MANAGED_BY", AGENCY, {"role": "owner"}),
            CREATE_MANAGED_BY,
            {"src": REFUGE, "dst": AGENCY, "props": {"role": "owner"}},
            True,
        ),
        (
            SetEdgeProps(REFUGE, "MANAGED_BY", AGENCY, {"role": "owner"}, ("since",)),
            SET_MANAGED_BY,
            {"src": REFUGE, "dst": AGENCY, "changes": {"role": "owner", "since": None}},
            True,
        ),
        (DeleteEdge(REFUGE, "MANAGED_BY", AGENCY), DELETE_MANAGED_BY, {"src": REFUGE, "dst": AGENCY}, False),
        (DeleteNode(REFUGE), DELETE_NODE, {"key": REFUGE}, False),
    ],
    ids=lambda value: type(value).__name__ if hasattr(value, "__dataclass_fields__") else "",
)
def test_the_statement_of_an_op(op, text, row, exact):
    assert list(batches([op])) == [Batch(text, [row], type(op), exact)]


def test_a_node_is_deleted_with_its_relationships_when_asked():
    (kept,) = batches([DeleteEdge("a", "NEAR", "b")], detach=True)
    (batch,) = batches([DeleteNode(REFUGE)], detach=True)

    assert batch.text == DELETE_NODE.replace("DELETE n", "DETACH DELETE n")
    assert "DETACH" not in kept.text


def test_the_labels_of_a_node_stand_in_one_order_and_a_node_may_have_none():
    (several,) = batches([CreateNode("a", {"Site", "Refuge"}, {})])
    (none,) = batches([CreateNode("b", set(), {})])

    assert several.text == CREATE_TRACK.replace("SET n:Track", "SET n:Refuge:Site")
    assert none.text == CREATE_TRACK.replace("SET n:Track\n", "")


def test_the_values_of_a_row_are_plain_python_values():
    """The driver sends a date or a time as one, and takes a dict and a list
    for a map and a list."""
    props = {
        "day": date(1987, 5, 2),
        "moment": datetime(2026, 11, 2, 9, tzinfo=timezone.utc),
        "local": datetime(2026, 11, 2, 9),
        "opens": time(9, 30),
        "tags": ["wet", "wild"],
    }

    for op in (CreateNode("k", {"Refuge"}, props), CreateEdge("a", "NEAR", "b", props)):
        ((row,),) = [
            batch.rows
            for batch in batches([op])
        ]

        assert row["props"] == props
        assert type(row["props"]) is dict
        assert type(row["props"]["tags"]) is list


# --- names in the text --------------------------------------------------------


def test_a_name_that_is_not_plain_is_quoted():
    (label,) = batches([AddLabel("k", "Wildlife Refuge")])
    (edge,) = batches([CreateEdge("a", "1ST_CHOICE", "b")])

    assert "\nSET n:`Wildlife Refuge`\n" in label.text
    assert "MERGE (a)-[r:`1ST_CHOICE` {_staged: true}]->(b)" in edge.text


def test_a_property_name_stays_out_of_the_text():
    """Neo4j replaces `\\uXXXX` in the text of a query before it parses it, so
    a name that holds `\\u0060` would end its own quoting, and the rest of the
    name would run as Cypher."""
    name = "zz\\u0060 WITH n MATCH (m) SET m.pwned = true //"
    (batch,) = batches([SetProps("k", {"full name": "Ada"}, (name,))])

    assert batch.text == SET_PROPS
    assert batch.rows == [{"key": "k", "props": {"full name": "Ada", name: None}}]


@pytest.mark.parametrize(
    "op, name",
    [
        (CreateEdge("a", "", "b"), "relationship type ''"),
        (AddLabel("k", "back`tick"), "label 'back`tick'"),
        (CreateNode("k", {"back`tick"}, {}), "label 'back`tick'"),
        (RemoveLabel("k", "X\\u0060 DETACH DELETE n //"), r"label 'X\\u0060 DETACH DELETE n //'"),
        (SetEdgeProps("a", "back\\slash", "b", {"a": 1}), r"relationship type 'back\\slash'"),
        (DeleteEdge("a", "back\\slash", "b"), r"relationship type 'back\\slash'"),
    ],
)
def test_a_name_that_could_end_its_own_quoting_is_refused(op, name):
    with pytest.raises(OpError) as refused:
        list(batches([op]))

    assert str(refused.value) == f"cannot write the {name} into a Cypher statement"


class Kind(str, enum.Enum):
    BOSS = "REPORTS_TO"

    def __str__(self) -> str:
        return self.name


def test_a_name_from_a_text_enum_is_written_by_its_value():
    for make in (
        lambda name: CreateNode("k", {name}, {}),
        lambda name: AddLabel("k", name),
        lambda name: CreateEdge("a", name, "b"),
    ):
        assert list(batches([make(Kind.BOSS)])) == list(batches([make("REPORTS_TO")]))


# --- batches ------------------------------------------------------------------


def test_ops_with_one_text_are_one_batch_with_its_rows_in_the_order_of_their_keys():
    ops = [
        DeleteNode("old"),
        CreateEdge("b", "NEAR", "a"),
        CreateNode("b", {"Refuge"}, {}),
        CreateEdge("a", "MANAGED_BY", "c"),
        CreateNode("c", {"Agency"}, {}),
        CreateEdge("a", "NEAR", "b"),
        SetEdgeProps("d", "NEAR", "e", {"miles": 2}),
        CreateNode("a", {"Refuge"}, {}),
        AddLabel("d", "Site"),
        SetProps("d", {"n": 1}),
        DeleteEdge("old", "NEAR", "d"),
        SetProps("Z", {"n": 1}),
    ]
    found = [
        (batch.op, [
            row.get("key") or (row["src"], row["dst"])
            for row in batch.rows
        ])
        for batch in batches(ops)
    ]

    assert found == [
        (CreateNode, ["c"]),
        (CreateNode, ["a", "b"]),
        (SetProps, ["Z", "d"]),
        (AddLabel, ["d"]),
        (CreateEdge, [("a", "c")]),
        (CreateEdge, [("a", "b"), ("b", "a")]),
        (SetEdgeProps, [("d", "e")]),
        (DeleteEdge, [("old", "d")]),
        (DeleteNode, ["old"]),
    ]
    assert list(batches(reversed(ops))) == list(batches(ops))


def test_a_batch_holds_no_more_rows_than_asked():
    ops = [
        DeleteNode(f"refuge-{n:02}")
        for n in range(25)
    ]
    cut = list(batches(ops, rows=10))

    assert [len(batch.rows) for batch in cut] == [10, 10, 5]
    assert [
        row["key"]
        for batch in cut
        for row in batch.rows
    ] == [op.key for op in ops]
    assert len(list(batches(ops))) == 1
    assert list(batches([])) == []


@pytest.mark.parametrize("rows", [0, -1])
def test_a_batch_without_rows_is_refused(rows):
    """An empty answer would pass for a plan that was applied."""
    with pytest.raises(ValueError):
        list(batches([DeleteNode("k")], rows=rows))
