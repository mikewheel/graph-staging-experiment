"""The graph that graphstage's marks stand on: reading it, and removing it."""

from __future__ import annotations

from dataclasses import dataclass

from . import ledger as ledgers
from .errors import ApplyError, ApplyInterrupted, LedgerError, StalePlanError
from .foreign import ForeignRelationship, clear_the_way
from .ledger import Ledger
from .model import KEY_PROP, STAGED_LABEL, STAGED_MARK, Edge, NodeRecord, Snapshot
from .text import arrow, visible
from .transactions import (
    Stopped,
    add_to_message,
    is_out_of_memory,
    read_transaction,
    refusals,
    stop_if_asked,
    write_transaction,
)
from .values import value_from_driver

CLEAR_ROWS = 5000  # nodes that one transaction of `clear_graph` deletes at most


@dataclass(frozen=True)
class StagedGraph:
    """What graphstage's marks stand on in the database. `strays` holds what no
    snapshot can, as pairs of the element id and a line about it: a staged
    node without a key or with that of another one, and a relationship that
    repeats another one or leads to or from no staged node with a key."""

    ledger: Ledger | None
    graph: Snapshot
    strays: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Cleared:
    """What `clear_graph` removed: staged nodes, and the relationships of other
    programs that went with them."""

    nodes: int
    foreign_relationships: int


# `WITH` keeps the look at the mark apart, so that the planner seeks the relationships by their ids.
_DELETE_RELATIONSHIPS = """\
MATCH ()-[r]->()
WHERE elementId(r) IN $ids
WITH r
WHERE r[$mark] = true
DELETE r"""

# A key is text, and `toStringOrNull` gives null for a list.
_GIVE_KEYS = """\
MATCH (n:_Staged)
WHERE elementId(n) IN $ids AND NOT coalesce(n._key = toStringOrNull(n._key), false)
SET n._key = elementId(n)
RETURN n._key AS key"""

_DELETE_NODES = "MATCH (n:_Staged) WHERE elementId(n) IN $keys DELETE n"


def remove_strays(
    tx,
    ids: list[str],
    *,
    detach: bool,
) -> list[ForeignRelationship]:
    """Delete the strays with these element ids. A node that somebody gave a
    key in the meantime stays.

    A node without a key first gets its element id as one, so that
    `clear_the_way` finds the relationships on it. They are deleted and
    returned with `detach`, and raise ForeignRelationships without."""
    what = "the removal of strays"

    with refusals(what):
        tx.run(_DELETE_RELATIONSHIPS, {"ids": ids, "mark": STAGED_MARK}).consume()
        keys = tx.run(_GIVE_KEYS, {"ids": ids}).value("key")

    detached = clear_the_way(tx, keys, detach=detach) if keys else []

    with refusals(what):
        tx.run(_DELETE_NODES, {"keys": keys}).consume()

    return detached


def read_graph(driver, database: str | None = None) -> StagedGraph:
    """The staged nodes with all their labels and properties, and the
    relationships with graphstage's mark. Raises StalePlanError when a load ran
    while the graph was read.

    Of several nodes with one key, and of several relationships of one type
    between two nodes, the snapshot holds the first, and `strays` the others."""

    def read(tx) -> StagedGraph:
        with refusals("the read of the graph"):
            before = ledgers.ledger_from(tx.run(ledgers.READ))
            nodes, strays = _read_nodes(tx)
            edges, stray_edges = _read_edges(tx)
            after = ledgers.ledger_from(tx.run(ledgers.READ))

        if before != after:
            raise StalePlanError("a load has changed the graph while it was read; read it again")

        return StagedGraph(before, Snapshot(nodes, edges), (*strays, *stray_edges))

    return read_transaction(driver, database, read)


def _read_nodes(tx) -> tuple[dict[str, NodeRecord], list[tuple[str, str]]]:
    """A node that somebody deletes during the read can still have a row,
    without labels and properties, and the same goes for a relationship in
    `_read_edges`."""
    nodes, strays = {}, []

    rows = tx.run(
        "MATCH (n:_Staged) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    )

    for row in rows:
        if STAGED_LABEL not in row["labels"]:
            continue

        props = _values(row["props"])
        key = props.pop(KEY_PROP, None)

        name = f"the node {row['id']}"

        if not isinstance(key, str):
            strays.append((row["id"], f"{name} has the label {STAGED_LABEL} and no key in {KEY_PROP}"))
        elif key in nodes:
            strays.append((row["id"], f"{name} has the key {visible(key)} of another node"))
        else:
            nodes[key] = NodeRecord(frozenset(row["labels"]) - {STAGED_LABEL}, props)

    return nodes, strays


def _read_edges(
    tx,
) -> tuple[dict[Edge, dict[str, object]], list[tuple[str, str]]]:
    edges: dict[Edge, dict[str, object]] = {}
    strays = []
    rows = tx.run(
        "MATCH (a)-[r]->(b) WHERE r[$mark] = true "
        "RETURN a:_Staged AND b:_Staged AS staged, a._key AS src, type(r) AS type, b._key AS dst, "
        "elementId(a) AS src_id, elementId(b) AS dst_id, elementId(r) AS id, properties(r) AS props",
        {"mark": STAGED_MARK},
    )

    for row in rows:
        if row["type"] is None or STAGED_MARK not in row["props"]:
            continue

        have_keys = isinstance(row["src"], str), isinstance(row["dst"], str)
        src, dst = (
            row[end] if has_a_key else row[f"{end}_id"]
            for end, has_a_key in zip(("src", "dst"), have_keys)
        )
        edge = (src, row["type"], dst)

        if not (row["staged"] and all(have_keys)):
            strays.append((
                row["id"],
                f"{arrow(*edge)} has graphstage's mark and an end that is no node of the graph",
            ))
        elif edge in edges:
            strays.append((row["id"], f"{arrow(*edge)} is there again, as the relationship {row['id']}"))
        else:
            edges[edge] = _values(row["props"])
            del edges[edge][STAGED_MARK]

    return edges, strays


def _values(props: dict[str, object]) -> dict[str, object]:
    return {
        name: value_from_driver(value)
        for name, value in props.items()
    }


def clear_graph(
    driver,
    database: str | None = None,
    *,
    timeout: float | None = None,
    stopped: Stopped = None,
) -> Cleared:
    """Remove the ledger, then the staged nodes with all their relationships,
    in several transactions. Other nodes stay, and so do the constraints. A
    transaction that the server lacks the memory for is tried with half as many
    nodes, and one that runs for longer than `timeout` seconds is ended.

    A call that ends early leaves a graph without a ledger, and another call
    removes the rest."""
    from neo4j.exceptions import DriverError

    nodes = others = 0
    rows = CLEAR_ROWS

    def delete_ledger(tx) -> None:
        with refusals("the removal of the ledger"):
            tx.run(ledgers.DELETE).consume()

    def delete_nodes(tx) -> tuple[int, int]:
        with refusals("the removal of the staged nodes"):
            row = tx.run(_CLEAR, {"rows": rows, "mark": STAGED_MARK}).single()

            if list(tx.run(ledgers.READ)):
                raise LedgerError(
                    "a first load began while the graph was removed, and the rest of the removal "
                    "would take its nodes; run `gse clear` again when that load has ended"
                )

        return row["nodes"], row["others"]

    try:
        write_transaction(driver, database, delete_ledger, stopped=stopped, timeout=timeout)

        while True:
            stop_if_asked(stopped)

            try:
                deleted, detached = write_transaction(
                    driver,
                    database,
                    delete_nodes,
                    stopped=stopped,
                    timeout=timeout,
                )
            except ApplyError as exc:
                if rows == 1 or not is_out_of_memory(exc.code):
                    raise

                rows //= 2

                continue

            if not deleted:
                return Cleared(nodes, others)

            nodes += deleted
            others += detached
    except (ApplyError, ApplyInterrupted, DriverError) as exc:
        add_to_message(exc, "run `gse clear` again to remove what is left of the graph")

        raise


_CLEAR = """\
MATCH (n:_Staged)
WITH n LIMIT $rows
OPTIONAL MATCH (n)-[r]-()
WHERE coalesce(r[$mark], false) <> true
WITH collect(DISTINCT n) AS nodes, count(DISTINCT r) AS others
FOREACH (n IN nodes | DETACH DELETE n)
RETURN size(nodes) AS nodes, others"""
