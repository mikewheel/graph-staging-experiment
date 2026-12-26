"""The order in which the ops of a plan run.

1. create nodes
2. set properties, add and remove labels
3. create relationships, set their properties
4. delete relationships
5. delete nodes

A relationship is created once both its nodes exist, and a node is deleted once
its relationships are gone. No op uses a value that another op gives, so this
one order serves every plan. Within a phase, ops stand in the order of the keys
that they name.
"""

from __future__ import annotations

from collections.abc import Iterable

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
from .text import shown

_PHASES: dict[type, int] = {
    CreateNode: 1,
    SetProps: 2,
    AddLabel: 2,
    RemoveLabel: 2,
    CreateEdge: 3,
    SetEdgeProps: 3,
    DeleteEdge: 4,
    DeleteNode: 5,
}
_ON_ONE_NODE = (SetProps, AddLabel, RemoveLabel)


def phase_of(op: StateOp) -> int:
    """The phase that runs this op, from 1 to 5."""
    try:
        return _PHASES[type(op)]
    except KeyError:
        raise TypeError(f"not a state op: {shown(op)}") from None


def in_order(ops: Iterable[StateOp]) -> tuple[StateOp, ...]:
    """The ops by phase, and by key within a phase. The result does not depend
    on the order in which they are given."""
    return tuple(sorted(ops, key=_position))


def _position(op: StateOp) -> tuple:
    phase = phase_of(op)

    if phase in (3, 4):
        return (phase, op.src, op.type, op.dst)

    if phase == 2:
        return (phase, op.key, _ON_ONE_NODE.index(type(op)), getattr(op, "label", ""))

    return (phase, op.key)
