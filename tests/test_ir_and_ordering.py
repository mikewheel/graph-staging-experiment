"""IR discipline and the five-phase ordering — SPEC §4, §5. (Red until M6.)

Ops carry existence preconditions, never data-value dependencies, so ordering
is a topological sort performed at design time on five op types: P1
CreateNode -> P2 SetProps/AddLabel/RemoveLabel -> P3 CreateEdge -> P4
DeleteEdge -> P5 DeleteNode, stable lexicographic within each phase.
Exclusivity (§4) is a property of what compile produces — asserted here over
every fixture changeset, not trusted."""

from __future__ import annotations

import random

import pytest

from graphstage import (
    AddLabel,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    PendingEdge,
    RemoveLabel,
    SetProps,
    order_state_ops,
    phase_of,
    state_ops,
)
from tests.support.compiler_harness import changeset_at
from tests.support.fixture_repo import MAIN_LABELS

pytestmark = pytest.mark.compiler

MIXED = [
    DeleteNode("zeta"),
    CreateEdge("alpha", "REL", "beta"),
    SetProps("mid", {"x": 1}, ("y",)),
    CreateNode("beta", frozenset({"L"}), {"id": "b"}),
    DeleteEdge("quux", "REL", "zeta"),
    AddLabel("mid", "Extra"),
    RemoveLabel("mid", "Old"),
    CreateNode("alpha", frozenset({"L"}), {"id": "a"}),
    PendingEdge("alpha", "REL", "ghost"),
    CompileWarning("PENDING_BACKLOG", "-", "1 open obligation"),
]


def test_phase_of_stratifies_exactly_by_op_type():
    assert phase_of(CreateNode("k", frozenset(), {})) == 1
    assert phase_of(SetProps("k", {}, ())) == 2
    assert phase_of(AddLabel("k", "L")) == 2
    assert phase_of(RemoveLabel("k", "L")) == 2
    assert phase_of(CreateEdge("a", "R", "b")) == 3
    assert phase_of(DeleteEdge("a", "R", "b")) == 4
    assert phase_of(DeleteNode("k")) == 5


def test_ordering_is_phase_major_and_lexicographic_within_phase():
    ordered = order_state_ops(MIXED)
    phases = [phase_of(op) for op in ordered]
    assert phases == sorted(phases), "phases must be monotone"
    assert ordered[0] == CreateNode("alpha", frozenset({"L"}), {"id": "a"})
    assert ordered[1] == CreateNode("beta", frozenset({"L"}), {"id": "b"})
    assert ordered[-1] == DeleteNode("zeta")


def test_ordering_drops_annotations():
    ordered = order_state_ops(MIXED)
    assert len(ordered) == 8
    assert all(
        not isinstance(op, (PendingEdge, CompileWarning))
        for op in ordered
    )


def test_ordering_is_deterministic_under_input_shuffling():
    """Determinism is a test, not an aspiration (SPEC §8): the changeset is
    an unordered bag, and ordering must not leak input order."""
    baseline = order_state_ops(MIXED)
    rng = random.Random(0)

    for _ in range(5):
        shuffled = list(MIXED)
        rng.shuffle(shuffled)
        assert order_state_ops(shuffled) == baseline


FIXTURE_CHANGESET_LABELS = [
    label
    for label in MAIN_LABELS
    if label != "F2"  # F2 refuses in v0
] + ["B3-AGREE"]


@pytest.mark.parametrize("label", FIXTURE_CHANGESET_LABELS)
def test_exclusivity_by_construction(label, fixture_repo):
    """Per key, a changeset contains exactly one of {CreateNode | DeleteNode |
    mutations | nothing}; edge ops arise from disjoint differences (§4)."""
    ops = state_ops(changeset_at(fixture_repo, label))

    kinds_by_key: dict[str, set[str]] = {}

    for op in ops:
        if isinstance(op, (CreateNode, DeleteNode, SetProps, AddLabel, RemoveLabel)):
            kinds_by_key.setdefault(op.key, set()).add(type(op).__name__)

    for key, kinds in kinds_by_key.items():
        if "CreateNode" in kinds or "DeleteNode" in kinds:
            assert len(kinds) == 1, f"{label}: {key} mixes {sorted(kinds)}"

    created = {
        (op.src_key, op.type, op.dst_key)
        for op in ops
        if isinstance(op, CreateEdge)
    }
    deleted = {
        (op.src_key, op.type, op.dst_key)
        for op in ops
        if isinstance(op, DeleteEdge)
    }
    assert created.isdisjoint(deleted), f"{label}: an edge is both created and deleted"


@pytest.mark.parametrize("label", FIXTURE_CHANGESET_LABELS)
def test_ordered_plans_respect_existence_preconditions(label, fixture_repo):
    """In an ordered plan every CreateEdge comes after every CreateNode, and
    every DeleteNode after every DeleteEdge — the hazards the five phases
    make unrepresentable (§5)."""
    ordered = order_state_ops(changeset_at(fixture_repo, label))
    phases = [phase_of(op) for op in ordered]
    assert phases == sorted(phases)
