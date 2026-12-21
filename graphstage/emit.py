"""The Cypher statement for each op (SPEC §6).

Every managed node carries the label `_Staged` and its key in the property
`_key`. One op becomes one statement, so a statement the database refuses
names its op. Keys, property names and values travel as parameters. Labels
and relationship types have no parameter form in openCypher, so they are
written into the text behind a check that refuses anything unsafe.

DeleteNode is a plain DELETE, so the database refuses to delete a node that
still has a relationship the plan did not remove (SPEC §7).

The statements are openCypher and are tested against Neo4j 5. `SET n += $map`,
which removes every property whose value in the map is null, is the
construct most likely to behave differently on another engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import EmitError
from .manifest import IDENTIFIER_RE
from .ops import (
    AddLabel,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    RemoveLabel,
    SetProps,
    StateOp,
    op_problem,
)
from .text import is_quotable


@dataclass(frozen=True)
class Statement:
    """One Cypher statement plus its parameter map."""

    cypher: str
    params: dict = field(default_factory=dict)


def _safe(name: str, kind: str) -> str:
    """A label or relationship type written into Cypher text: bare when it is
    a plain identifier, backtick-quoted otherwise.

    A name that could end its own quoting is refused. The compiler produces
    none: labels and declared types are identifiers, and `canon()` yields
    letters, digits and underscores."""
    name = str.__str__(name)  # An f-string shows a `(str, Enum)` member by its name.

    if IDENTIFIER_RE.fullmatch(name):
        return name

    if not is_quotable(name):
        raise EmitError(f"cannot write the {kind} {name!r} into Cypher text")

    return f"`{name}`"


def emit_op(op: StateOp) -> list[Statement]:
    """The statement(s) for one state op, per the SPEC §6 templates. Raises
    EmitError for an op that a plan cannot hold (SPEC §4). Annotations are not
    accepted here: they emit nothing by definition."""
    problem = op_problem(op)

    if problem is not None:
        raise EmitError(problem)

    return statements_of(op)


def statements_of(op: StateOp) -> list[Statement]:
    """`emit_op` without the check, for an op that has passed it."""
    match op:
        case CreateNode(key=key, labels=labels, props=props):
            text = "MERGE (n:_Staged {_key: $key}) SET n = $props, n._key = $key"

            if labels:
                text += "\nSET n:" + ":".join(
                    _safe(label, "label")
                    for label in sorted(labels)
                )

            return [Statement(text, {"key": key, "props": {k: props[k] for k in sorted(props)}})]
        case SetProps(key=key, set=set_, unset=unset):
            """
            `SET n += $map` removes a property whose value in the map is
            null, so removals ride in the same map and no property name from
            a data file reaches the query text.

            Neo4j takes 0.0 and -0.0 as equal and skips a write of one over
            the other, so a zero is removed before it is set.
            """
            changes = dict(set_) | dict.fromkeys(unset)

            if not changes:
                return []

            params = {"key": key, "set": {
                name: changes[name]
                for name in sorted(changes)
            }}
            zeros = [
                name
                for name, value in params["set"].items()
                if isinstance(value, float) and value == 0
            ]

            if not zeros:
                return [Statement("MATCH (n:_Staged {_key: $key}) SET n += $set", params)]

            return [
                Statement(
                    "MATCH (n:_Staged {_key: $key}) SET n += $zeros, n += $set",
                    {**params, "zeros": dict.fromkeys(zeros)},
                )
            ]
        case AddLabel(key=key, label=label):
            return [
                Statement(
                    f"MATCH (n:_Staged {{_key: $key}}) SET n:{_safe(label, 'label')}",
                    {"key": key},
                )
            ]
        case RemoveLabel(key=key, label=label):
            return [
                Statement(
                    f"MATCH (n:_Staged {{_key: $key}}) REMOVE n:{_safe(label, 'label')}",
                    {"key": key},
                )
            ]
        case CreateEdge(src_key=src, type=rel, dst_key=dst):
            return [
                Statement(
                    "MATCH (a:_Staged {_key: $src}), (b:_Staged {_key: $dst})\n"
                    f"MERGE (a)-[:{_safe(rel, 'relationship type')}]->(b)",
                    {"src": src, "dst": dst},
                )
            ]
        case DeleteEdge(src_key=src, type=rel, dst_key=dst):
            return [
                Statement(
                    f"MATCH (a:_Staged {{_key: $src}})-[r:{_safe(rel, 'relationship type')}]->"
                    "(b:_Staged {_key: $dst})\nDELETE r",
                    {"src": src, "dst": dst},
                )
            ]
        case DeleteNode(key=key):
            # Plain DELETE, never DETACH: foreign edges must fail this loudly.
            return [Statement("MATCH (n:_Staged {_key: $key}) DELETE n", {"key": key})]
        case _:
            raise TypeError(f"emit_op takes state ops only, got {op!r}")


def emit(ops: list[StateOp]) -> list[Statement]:
    """Statements for an already-ordered op list, preserving order."""
    return [
        statement
        for op in ops
        for statement in emit_op(op)
    ]
