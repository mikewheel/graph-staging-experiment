"""Ordering — five phases, no runtime DAG. (SPEC §5.)

    P1 CreateNode -> P2 SetProps/AddLabel/RemoveLabel -> P3 CreateEdge
    -> P4 DeleteEdge -> P5 DeleteNode

Stable lexicographic sort within each phase -> deterministic plans.

DESIGN NOTE: ops carry *existence preconditions*, never *data-value
dependencies* — no op consumes another op's output. Existence stratifies
exactly by op type, so the five phases are a topological sort performed at
design time on five types, instead of at runtime on N ops. Terraform walks a
DAG per plan because its resources pass values to each other; we proved once
what it must re-derive every run. Tripwire: the first future op that consumes
another op's output (DB-generated IDs, computed cross-record fields) ends
this regime — hire the DAG walker.

The hazards stay unrepresentable under this ordering: an edge to a
never-created node was caught by policy upstream; an edge to a node deleted
in the same changeset cannot exist, because deleted means absent from the new
tree, and nothing derives edges from absent files. Pending/reverse
materializations land as ordinary CreateEdge in P3, after P1.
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
    and it is the same whatever order a dict or a set was built in."""
    return json.dumps(op_to_dict(op), sort_keys=True)


def order_state_ops(cs: Changeset) -> list[StateOp]:
    """The changeset's state ops in execution order: phase-major, stable
    lexicographic within each phase. Annotations are dropped — they emit
    nothing and apply to nothing."""
    return sorted(state_ops(cs), key=lambda op: (phase_of(op), _lexicographic(op)))
