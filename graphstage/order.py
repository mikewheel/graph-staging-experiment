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
"""

from __future__ import annotations

from .ops import Changeset, StateOp


def order_state_ops(cs: Changeset) -> list[StateOp]:
    """The changeset's state ops in execution order: phase-major, stable
    lexicographic within each phase. Annotations are dropped — they emit
    nothing and apply to nothing."""
    raise NotImplementedError("milestone M6")


def phase_of(op: StateOp) -> int:
    """Which of the five phases executes this op."""
    raise NotImplementedError("milestone M6")
