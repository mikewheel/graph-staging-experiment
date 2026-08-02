"""Plans: a compiled changeset, addressed by the refs that produced it.

`gse plan <from> <to>` writes one of these as plan.json; `gse apply` replays
it under the compare-and-swap ledger check (SPEC §7). Serialization is
byte-deterministic: same repo, same refs -> the same file, always (SPEC §8).
"""

from __future__ import annotations

from dataclasses import dataclass

from .ops import Changeset


@dataclass(frozen=True)
class Plan:
    """from_ref is None only for a cold start (`apply --init`), where the
    changeset creates the whole graph from nothing."""

    from_ref: str | None
    to_ref: str
    changeset: Changeset


def build_plan(repo, from_ref, to_ref) -> Plan:
    """Compile the from->to range into a Plan. The previous state is
    materialize(from_ref) — legitimate because the oracle invariant makes the
    ledger state at a ref and the full rebuild of that ref the same value.
    Multi-commit ranges are the production usage pattern (SPEC §8)."""
    raise NotImplementedError("milestone M6")


def build_init_plan(repo, ref) -> Plan:
    """The cold-start plan: materialize(ref) emitted as creates, from_ref
    None. What `gse apply --init` replays onto an empty database."""
    raise NotImplementedError("milestone M6")


def plan_to_json(plan: Plan) -> str:
    """The canonical wire form: ops in phase order, annotations after,
    every collection sorted. Byte-deterministic."""
    raise NotImplementedError("milestone M6")


def plan_from_json(text: str) -> Plan:
    raise NotImplementedError("milestone M6")


def render_plan(plan: Plan) -> str:
    """The human-readable form `gse plan` prints: phases, annotations,
    errors — reviewable like a diff."""
    raise NotImplementedError("milestone M6")
