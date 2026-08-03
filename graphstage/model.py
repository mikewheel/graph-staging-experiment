"""The state model. (SPEC §1 — these definitions are normative.)

One global key namespace. PathIdentity keys are tree-unique by construction;
FieldIdentity keys are author-managed. Same key from multiple manifests on the
SAME file = one node, stacked labels (fixture D1). Same key from DIFFERENT
files = CompileError DUPLICATE_KEY (fixture B4). If you want namespacing,
prefix your ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field

Scalar = str | int | float | bool
Key = str

Edge = tuple[Key, str, Key]  # (src_key, REL_TYPE, dst_key)


@dataclass(frozen=True)
class NodeRecord:
    """Everything the graph knows about one node.

    `labels` are adjectives, not tattoos: derived on every compile from manifest
    predicates over file content, so they appear and vanish as content changes
    (fixture D1/D2). Never treat a label as identity — the key is identity.

    `props` is the totality of the file's fields, INCLUDING reference fields like
    `team` or `mentor`. Edges are derived views over these props; retaining the
    raw datum is what lets pending/reverse indexes be recomputed from state alone
    (SPEC §1.2) and keeps the author's file the honest record. Scalars only in v0.
    """

    labels: frozenset[str]
    props: dict[str, Scalar]

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", frozenset(self.labels))
        object.__setattr__(self, "props", dict(self.props))


@dataclass(frozen=True)
class Snapshot:
    """One complete photograph of the graph implied by one git tree.

    Two producers, one type: `materialize(repo, ref)` builds it by full compile
    (the ORACLE, and the full-refresh/cold-start path), and
    `apply_changeset(prev, cs)` builds it by advancing the previous photograph
    (the incremental path under test). Every correctness claim in this project
    reduces to equality between the two — that is the headline invariant (SPEC §8).

    Contains only graph truth: nodes and edges. Pending obligations and
    unresolved reference candidates are DERIVED views (SPEC §1.2), never stored,
    so state can never drift from its own bookkeeping.

    Frozen: snapshots are values. To change one, compile and apply a changeset.
    """

    nodes: dict[Key, NodeRecord] = field(default_factory=dict)
    edges: frozenset[Edge] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "edges", frozenset(self.edges))

    @classmethod
    def empty(cls) -> "Snapshot":
        return cls(nodes={}, edges=frozenset())
