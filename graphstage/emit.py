"""Emit — openCypher, `_Staged`/`_key` addressing. (SPEC §6.)

Managed nodes carry marker label :_Staged and property _key. Emission is
uniform — per-dataset label matching died with datasets. One op becomes one
statement. Keys, property names and values travel as parameters. Labels and
relationship types have no parameter form in openCypher, so they are written
into the text behind a guard that refuses anything unsafe.

DeleteNode is plain DELETE, never DETACH: unknown foreign edges fail loudly,
which is a free drift alarm (SPEC §7's foreign-data contract).

Portability notes: `SET n += $map`, with its removal of every property whose
value in the map is null, is the one dialect risk; label mutation on Neptune
is unverified; UNWIND batching is the roadmap optimization AND the Neptune
transaction-model compatibility path. v0: one statement per op, 1:1 error
attribution. openCypher-targeted, Neo4j-verified, Neptune-intended.

Keep this the dumbest code in the repo — if emit is getting clever, the bug
is upstream.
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
)


@dataclass(frozen=True)
class Statement:
    """One Cypher statement plus its parameter map."""

    cypher: str
    params: dict = field(default_factory=dict)


def _safe(name: str, kind: str) -> str:
    """A label or relationship type written into Cypher text: bare when it is
    a plain identifier, backtick-quoted otherwise.

    Neo4j replaces `\\uXXXX` escapes in the query text before it parses the
    query, so a quoted name that holds `\\u0060` ends its own quoting. A name
    with a backslash or a backtick is refused, and so is an empty one. The
    compiler produces neither: labels and declared types are identifiers,
    and `canon()` yields letters, digits and underscores."""
    if IDENTIFIER_RE.fullmatch(name):
        return name

    if not name or "`" in name or "\\" in name:
        raise EmitError(f"cannot write the {kind} {name!r} into Cypher text")

    return f"`{name}`"


def emit_op(op: StateOp) -> list[Statement]:
    """The statement(s) for one state op, per the SPEC §6 templates.
    Annotations are not accepted here: they emit nothing by definition."""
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
            """
            changes = dict(set_) | dict.fromkeys(unset)

            if not changes:
                return []

            return [
                Statement(
                    "MATCH (n:_Staged {_key: $key}) SET n += $set",
                    {"key": key, "set": {
                        name: changes[name]
                        for name in sorted(changes)
                    }},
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
