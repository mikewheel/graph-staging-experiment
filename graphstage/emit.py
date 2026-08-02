"""Emit — openCypher, `_Staged`/`_key` addressing. (SPEC §6.)

Managed nodes carry marker label :_Staged and property _key. Emission is
uniform — per-dataset label matching died with datasets. One op becomes one
statement (SetProps: up to two — its SET and REMOVE halves), parameterized
where openCypher allows and interpolated (labels, types, removed property
names) where it does not.

DeleteNode is plain DELETE, never DETACH: unknown foreign edges fail loudly,
which is a free drift alarm (SPEC §7's foreign-data contract).

Keep this the dumbest code in the repo — if emit is getting clever, the bug
is upstream.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .ops import StateOp


@dataclass(frozen=True)
class Statement:
    """One Cypher statement plus its parameter map."""

    cypher: str
    params: dict = field(default_factory=dict)


def emit_op(op: StateOp) -> list[Statement]:
    """The statement(s) for one state op, per the SPEC §6 templates.
    Annotations are not accepted here: they emit nothing by definition."""
    raise NotImplementedError("milestone M6")


def emit(ops: list[StateOp]) -> list[Statement]:
    """Statements for an already-ordered op list, 1:1-ish (SetProps may
    contribute two), preserving order."""
    raise NotImplementedError("milestone M6")
