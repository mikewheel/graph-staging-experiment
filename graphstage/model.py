"""The state model (SPEC §1).

Keys share one namespace. PathIdentity keys are unique because paths are, and
FieldIdentity keys are the author's to keep unique. One key from several
manifests on the same file is one node with every label. One key from two
files is a DUPLICATE_KEY error. A prefix on the ids of a dataset gives it a
namespace of its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

Scalar = str | int | float | bool
Value = Scalar | list[Scalar]  # of a property; data files give scalars only
Key = str

Edge = tuple[Key, str, Key]  # (src_key, REL_TYPE, dst_key)


def same_scalar(a: Value, b: Value) -> bool:
    """Whether two property values have the same type and the same value.

    Python compares `True == 1` and `1 == 1.0` as equal. Neo4j stores a
    boolean, an integer and a float as three different values, so a change
    between them is a property update. Lists are compared by their elements
    in the same way.
    """
    return type(a) is type(b) and repr(a) == repr(b)


def own_props(props: dict[str, Value]) -> dict[str, Value]:
    """A copy of a property map that shares no list with the caller's. A
    tuple becomes a list, which is what a plan file and the database give
    back for one."""
    return {
        name: list(value) if isinstance(value, (list, tuple)) else value
        for name, value in dict(props).items()
    }


def several_names(
    names: Iterable[str],
    field: str,
) -> Iterable[str]:
    """The names given for a field that holds several. One string is refused,
    because each of its letters would become a name."""
    if isinstance(names, str):
        raise TypeError(f"{field} must be a list of strings, not {names!r}")

    return names


def same_props(a: dict[str, Value], b: dict[str, Value]) -> bool:
    """Whether two property maps hold the same fields with the same typed values."""
    return a.keys() == b.keys() and all(
        same_scalar(a[name], b[name])
        for name in a
    )


@dataclass(frozen=True)
class NodeRecord:
    """What the graph holds about one node.

    `labels` are computed on every compile from the manifests that match the
    file, so a node gains and loses labels as its file changes. The key
    identifies the node.

    `props` holds every top-level field of the file, including the fields
    that hold references, such as `team` or `mentor`. Edges are derived from
    these values, which is why open obligations can be computed from the
    state alone (SPEC §1.2). The compiler's values are scalars, and a record
    that a caller builds can hold flat lists as well (SPEC §4).
    """

    labels: frozenset[str]
    props: dict[str, Value]

    def __post_init__(self) -> None:
        labels = several_names(self.labels, "NodeRecord.labels")
        object.__setattr__(self, "labels", frozenset(labels))
        object.__setattr__(self, "props", own_props(self.props))

    def __eq__(self, other: object) -> bool:
        """Equality compares property values with their types (see `same_scalar`)."""
        if not isinstance(other, NodeRecord):
            return NotImplemented

        return self.labels == other.labels and same_props(self.props, other.props)


@dataclass(frozen=True)
class Snapshot:
    """The graph that one commit implies.

    Two functions produce one: `materialize(repo, ref)` builds it from
    nothing, and `apply_changeset(prev, changeset)` advances the snapshot of
    an earlier commit. The tests check that the two agree (SPEC §8).

    A snapshot holds nodes and edges. Open obligations and unresolved path
    references are computed from the properties when needed (SPEC §1.2).

    Snapshots are frozen values. `apply_changeset` returns a new one.
    """

    nodes: dict[Key, NodeRecord] = field(default_factory=dict)
    edges: frozenset[Edge] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "edges", frozenset(self.edges))

    @classmethod
    def empty(cls) -> "Snapshot":
        return cls(nodes={}, edges=frozenset())
