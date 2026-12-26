"""The Cypher statements that write the ops of a plan.

One text serves every op of a kind with the same labels, the same label or the
same relationship type. It takes a list of rows, one for each op, and returns
under the name `rows` how many of them it matched. Keys, property names and
values travel in the rows. Labels and relationship types have no parameter form
in Cypher, so they are written into the text, with every character escaped that
could end their quoting.

A node is found by its label `_Staged` and its key in `_key`. Every
relationship that graphstage writes has the property `_staged`, and every
statement for a relationship matches on it, so a relationship that another
program wrote between the same two nodes is left alone. Properties are added to
those that are there, since a load that is run again finds nodes which another
program may have written on in the meantime.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import batched, groupby

from .errors import OpError
from .manifest import is_plain_name
from .ops import (
    AddLabel,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    StateOp,
)
from .order import in_order, phase_of
from .text import is_name, shown

"""
The hint makes the planner seek each node in the index of `_key`. Its own choice
follows from counts of the nodes, which can be out of date after a first load.
"""
_NODE = "MATCH (n:_Staged {_key: row.key}) USING INDEX SEEK n:_Staged(_key)"

"""
Each end has a clause of its own, because Neo4j warns of a cartesian product
when one clause holds both.
"""
_ENDS = (
    "MATCH (a:_Staged {_key: row.src}) USING INDEX SEEK a:_Staged(_key)\n"
    "MATCH (b:_Staged {_key: row.dst}) USING INDEX SEEK b:_Staged(_key)"
)


@dataclass(frozen=True)
class Batch:
    """One statement with its rows. `exact` says that the statement has to
    match as many rows as it was sent. A delete may match fewer, because a load
    that is run again has done some of its deletes before."""

    text: str
    rows: list[dict]
    op: type[StateOp]
    exact: bool


def batches(
    ops: Iterable[StateOp],
    rows: int = 1000,
) -> Iterator[Batch]:
    """The statements for the ops of a plan, in the order in which they run,
    with at most `rows` rows each. The rows of a text stand in the order of
    their keys. Raises OpError for a label or a type that the database does not
    take, and ValueError for `rows` below 1."""
    for _, phase in groupby(in_order(ops), key=phase_of):
        by_text: dict[str, list[StateOp]] = {}

        for op in phase:
            by_text.setdefault(_text(op), []).append(op)

        for text in sorted(by_text):
            group = by_text[text]
            exact = not isinstance(group[0], (DeleteEdge, DeleteNode))

            for part in batched(group, rows):
                yield Batch(text, list(map(_row, part)), type(group[0]), exact)


def _text(op: StateOp) -> str:
    match op:
        case CreateNode(labels=labels):
            names = "".join(
                f":{_written(label, 'label')}"
                for label in sorted(labels)
            )
            body = "MERGE (n:_Staged {_key: row.key})\nSET n += row.props"
            body += f"\nSET n{names}" if names else ""
        case SetProps():
            body = f"{_NODE}\nSET n += row.props"
        case AddLabel(label=label):
            body = f"{_NODE}\nSET n:{_written(label, 'label')}"
        case RemoveLabel(label=label):
            body = f"{_NODE}\nREMOVE n:{_written(label, 'label')}"
        case DeleteNode():
            body = f"{_NODE}\nDELETE n"
        case CreateEdge():
            body = f"{_ENDS}\nMERGE (a)-[{_relationship(op)}]->(b)\nSET r += row.props"
        case SetEdgeProps():
            body = f"{_ENDS}\nOPTIONAL MATCH (a)-[{_relationship(op)}]->(b)\nSET r += row.changes"
        case DeleteEdge():
            body = f"{_ENDS}\nOPTIONAL MATCH (a)-[{_relationship(op)}]->(b)\nDELETE r"

    # An optional match gives a row also where there is no relationship.
    counted = "r" if isinstance(op, (SetEdgeProps, DeleteEdge)) else "*"

    return f"UNWIND $rows AS row\n{body}\nRETURN count({counted}) AS rows"


def _relationship(op: CreateEdge | SetEdgeProps | DeleteEdge) -> str:
    return f"r:{_written(op.type, 'relationship type')} {{_staged: true}}"


def _written(name: str, kind: str) -> str:
    """A label or a relationship type as it stands in a statement: as it is
    when it is a plain name, and between backticks otherwise. A backtick in it
    is doubled. Neo4j replaces `\\uXXXX` in the text of a query before it parses
    it, so a backslash is written in that form."""
    name = str.__str__(name)  # A member of a string enum prints as something else.

    if is_plain_name(name):
        return name

    if not is_name(name):
        raise OpError(f"the {kind} {shown(name)} is no name that the database takes")

    escaped = name.replace("\\", "\\u005C").replace("`", "``")

    return f"`{escaped}`"


def _row(op: StateOp) -> dict:
    """What one op gives to its statement. A property to remove is a null in
    the map of the new values, since `SET n += map` removes those."""
    match op:
        case CreateNode(key=key, props=props):
            return {"key": key, "props": dict(props)}
        case SetProps(key=key, set=changed, unset=unset):
            return {"key": key, "props": {**changed, **dict.fromkeys(unset)}}
        case CreateEdge(props=props):
            return {"src": op.src, "dst": op.dst, "props": dict(props)}
        case SetEdgeProps(set=changed, unset=unset):
            return {"src": op.src, "dst": op.dst, "changes": {**changed, **dict.fromkeys(unset)}}
        case DeleteEdge():
            return {"src": op.src, "dst": op.dst}
        case _:
            return {"key": op.key}
