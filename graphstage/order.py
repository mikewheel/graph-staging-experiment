"""The order ops run in (SPEC §5). ::

    1 CreateNode -> 2 SetProps/AddLabel/RemoveLabel -> 3 CreateEdge
    -> 4 DeleteEdge -> 5 DeleteNode

Ops are sorted by phase, and by canonical JSON within a phase, so a plan is
the same on every run.

An op needs other things to exist and uses no value another op produces. What
must exist follows from the type of the op, so one fixed order of five phases
serves every plan. A tool whose resources pass values to each other sorts a
dependency graph for each plan, and an op that consumed another op's output,
such as an id the database generates, would need that here too.

The compiler leaves nothing for the order to get wrong: a reference to a node
that is never created is refused or deferred before ordering, and no edge
leads to a node deleted in the same changeset, because edges derive from the
files of the new commit. `ops.changeset_problem` refuses a caller's changeset
with two ops that the phases would run wrongly, such as a CreateNode and a
DeleteNode of one key. The plan writer, the plan reader and the apply ask it.
"""

from __future__ import annotations

import json

from .ops import (
    AddLabel,
    Changeset,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    RemoveLabel,
    SetProps,
    StateOp,
    op_to_dict,
    state_ops,
)

_PHASE: dict[type, int] = {
    CreateNode: 1,
    SetProps: 2,
    AddLabel: 2,
    RemoveLabel: 2,
    CreateEdge: 3,
    DeleteEdge: 4,
    DeleteNode: 5,
}


def phase_of(op: StateOp) -> int:
    """Which of the five phases executes this op."""
    try:
        return _PHASE[type(op)]
    except KeyError:
        raise TypeError(f"not a state op: {op!r}") from None


def _lexicographic(op: StateOp) -> str:
    """The canonical serialized form is the tiebreak. It orders any two ops,
    and it is the same whatever order a dict or a set was built in. A value
    that JSON has no form for sorts by its `repr`; `emit_op` refuses it."""
    return json.dumps(op_to_dict(op), sort_keys=True, default=repr)


def order_state_ops(cs: Changeset) -> list[StateOp]:
    """The changeset's state ops in execution order: phase-major, stable
    lexicographic within each phase. Annotations are dropped — they emit
    nothing and apply to nothing."""
    return sorted(state_ops(cs), key=lambda op: (phase_of(op), _lexicographic(op)))
