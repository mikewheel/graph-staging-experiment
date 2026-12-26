"""The graph as a value.

A `Snapshot` is the graph that one commit gives: its nodes by key, and its
relationships with their properties. Keys share one namespace across all kinds
of node, so a repository gives its ids a prefix for each kind.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import NoReturn

from .values import Value, clean, same_props

Key = str
Edge = tuple[Key, str, Key]  # where it starts, its type, where it ends

# The names that graphstage keeps for itself in the database.
STAGED_LABEL = "_Staged"  # of every node that it writes
LEDGER_LABEL = "_StagingMeta"  # of the ledger node
KEY_PROP = "_key"  # holds the key of a node
STAGED_MARK = "_staged"  # is true on every relationship that it writes
RESERVED_LABELS = frozenset({STAGED_LABEL, LEDGER_LABEL})
RESERVED_PROPS = frozenset({KEY_PROP, STAGED_MARK})


class FrozenProps(dict):
    """A property map in name order, with values as `clean` gives them. Nobody
    can change it, so the facts of a source, the graph and a plan share one."""

    __slots__ = ()

    def _refuse(self, *_: object, **__: object) -> NoReturn:
        raise TypeError("this property map cannot be changed; make a dict of it first")

    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse


def frozen_props(props: Mapping[str, Value]) -> FrozenProps:
    """The property map as one that nobody can change."""
    if isinstance(props, FrozenProps):
        return props

    return FrozenProps(
        (name, clean(props[name]))
        for name in sorted(props)
    )


def several_names(
    names: Iterable[str],
    field: str,
) -> Iterable[str]:
    """The names given for a field that holds several. One text is refused,
    because each of its letters would become a name."""
    if isinstance(names, str):
        raise TypeError(f"{field} must be a list of names, not {names!r}")

    return names


@dataclass(frozen=True, eq=False)
class NodeRecord:
    """The labels and the properties of one node. `_Staged` and `_key`, which
    every node has in the database, are left out."""

    labels: frozenset[str]
    props: Mapping[str, Value]

    def __post_init__(self) -> None:
        labels = several_names(self.labels, "NodeRecord.labels")
        object.__setattr__(self, "labels", frozenset(labels))
        object.__setattr__(self, "props", frozen_props(self.props))

    def __eq__(self, other: object) -> bool:
        """Values are compared with their types (`values.same_value`)."""
        if not isinstance(other, NodeRecord):
            return NotImplemented

        return self.labels == other.labels and same_props(self.props, other.props)

    __hash__ = None


@dataclass(frozen=True, eq=False)
class Snapshot:
    """The graph of one commit. Every relationship joins two nodes of the
    snapshot."""

    nodes: Mapping[Key, NodeRecord] = field(default_factory=dict)
    edges: Mapping[Edge, Mapping[str, Value]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        nodes = dict(self.nodes)
        edges = {
            tuple(edge): frozen_props(props)
            for edge, props in dict(self.edges).items()
        }

        for src, rel, dst in edges:
            for key in (src, dst):
                if key not in nodes:
                    raise ValueError(f"the edge ({src!r})-[{rel}]->({dst!r}) names no node {key!r}")

        object.__setattr__(self, "nodes", MappingProxyType(nodes))
        object.__setattr__(self, "edges", MappingProxyType(edges))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Snapshot):
            return NotImplemented

        return (
            dict(self.nodes) == dict(other.nodes)
            and self.edges.keys() == other.edges.keys()
            and all(
                same_props(props, other.edges[edge])
                for edge, props in self.edges.items()
            )
        )

    __hash__ = None
