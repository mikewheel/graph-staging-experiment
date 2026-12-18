"""Reads a whole Neo4j graph into one comparable value.

This is the measuring instrument for the wipe-and-rebuild oracle: two loading
strategies are equivalent exactly when their snapshots are equal. Nodes are
identified by their labels and properties (never by internal ids, which change
between loads), and everything is sorted so equality is order-independent.
"""

from __future__ import annotations

from dataclasses import dataclass


def _canon(value):
    """Property values as hashable, order-stable tuples. A scalar carries its
    type, because Python compares `True == 1 == 1.0` and Neo4j stores three
    different values."""
    if isinstance(value, dict):
        return tuple(sorted((
            (k, _canon(v))
            for k, v in value.items()
        ), key=repr))

    if isinstance(value, (list, tuple)):
        return tuple(_canon(v) for v in value)

    return (type(value).__name__, value)


def _node_key(labels, props):
    return (tuple(sorted(labels)), _canon(props))


@dataclass(frozen=True)
class GraphSnapshot:
    nodes: tuple
    relationships: tuple

    @property
    def is_empty(self) -> bool:
        return not self.nodes and not self.relationships


def snapshot(driver, database: str | None = None) -> GraphSnapshot:
    with driver.session(database=database) as session:
        nodes = sorted(
            (
                _node_key(record["labels"], record["props"])
                for record in session.run(
                    "MATCH (n) RETURN labels(n) AS labels, properties(n) AS props"
                )
            ),
            key=repr,
        )
        relationships = sorted(
            (
                (
                    _node_key(record["src_labels"], record["src_props"]),
                    record["rel_type"],
                    _canon(record["rel_props"]),
                    _node_key(record["dst_labels"], record["dst_props"]),
                )
                for record in session.run(
                    "MATCH (a)-[rel]->(b) "
                    "RETURN labels(a) AS src_labels, properties(a) AS src_props, "
                    "type(rel) AS rel_type, properties(rel) AS rel_props, "
                    "labels(b) AS dst_labels, properties(b) AS dst_props"
                )
            ),
            key=repr,
        )

    return GraphSnapshot(nodes=tuple(nodes), relationships=tuple(relationships))
