"""The relationships that a plan leaves on a node that it deletes: those that
another program wrote."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import ForeignRelationships
from .model import STAGED_LABEL, STAGED_MARK
from .text import arrow
from .transactions import refusals

LISTED = 100  # relationships that ForeignRelationships holds
NAMED = 5  # of them in its message


@dataclass(frozen=True)
class ForeignRelationship:
    """A relationship on the staged node `key`. `other` is the key of the node
    at its other end when that is staged, and the element id of any other
    node. A staged node without a key has its element id in place of one."""

    key: str
    type: str
    outgoing: bool
    other: str
    other_labels: tuple[str, ...]

    def __str__(self) -> str:
        """The relationship with the labels of a node that has no key, such as
        `(:Person 4:5d2f:17)-[VISITED]->(refuge-otterbank)`."""
        other = self.other

        if STAGED_LABEL not in self.other_labels:
            labels = "".join(
                f":{label}"
                for label in self.other_labels
            )
            other = f"{labels} {other}".lstrip()

        if self.outgoing:
            return arrow(self.key, self.type, other)

        return arrow(other, self.type, self.key)


_LOOK = """\
UNWIND $keys AS key
MATCH (n:_Staged {_key: key}) USING INDEX SEEK n:_Staged(_key)
MATCH (n)-[r]-(other)
WHERE $marked_too OR coalesce(r[$mark], false) <> true
WITH r, elementId(r) AS id, key, type(r) AS type, startNode(r) = n AS outgoing,
  CASE WHEN other:_Staged AND other._key = toStringOrNull(other._key) THEN other._key
    ELSE elementId(other) END AS other,
  labels(other) AS other_labels
RETURN id, key, type, outgoing, other, other_labels
ORDER BY key, type, other"""

"""
A write to a node makes most programs that add a relationship to it wait. Once
the node is deleted, the database refuses that relationship.
"""
_LOCK_AND_LOOK = _LOOK.replace("\nMATCH (n)-", "\nSET n._lock = true\nWITH n, key\nMATCH (n)-")
_LOCK_AND_DELETE = _LOCK_AND_LOOK.replace("\nRETURN", "\nDELETE r\nRETURN")


def refuse_foreign_relationships(tx, keys: list[str]) -> None:
    """Raise ForeignRelationships if one of these staged nodes has a
    relationship without graphstage's mark."""
    _refuse(tx, _LOOK, keys, marked_too=False)


def clear_the_way(
    tx,
    keys: list[str],
    *,
    detach: bool,
) -> list[ForeignRelationship]:
    """Prepare the delete of these staged nodes, whose planned relationships
    are deleted already. A relationship that is left is in the way, with
    graphstage's mark or without. With `detach` they are deleted and returned.
    Otherwise the first of them raise ForeignRelationships."""
    if detach:
        return _each_once(_rows(tx, _LOCK_AND_DELETE, keys, marked_too=True))

    _refuse(tx, _LOCK_AND_LOOK, keys, marked_too=True)

    return []


def _refuse(
    tx,
    look: str,
    keys: list[str],
    *,
    marked_too: bool,
) -> None:
    # A relationship between two of the nodes has a row for each of them.
    rows = _rows(tx, f"{look}\nLIMIT {2 * LISTED + 1}", keys, marked_too=marked_too)
    found = _each_once(rows)

    if not found:
        return

    more = len(found) > LISTED
    found = found[:LISTED]
    named = ", ".join(map(str, found[:NAMED]))

    if len(found) > NAMED:
        named += f" and {'more than ' if more else ''}{len(found) - NAMED} more"

    raise ForeignRelationships(
        f"the plan deletes nodes that have relationships which it does not delete: {named}; delete "
        "those first, or let them go with the nodes with `--foreign detach`",
        relationships=tuple(found),
        more=more,
    )


def _rows(
    tx,
    look: str,
    keys: list[str],
    *,
    marked_too: bool,
) -> list:
    """The property `_staged` is named by a parameter. The server warns of a
    name in the text that no relationship of the database has."""
    with refusals("the look for relationships of other programs"):
        return list(tx.run(look, {"keys": keys, "mark": STAGED_MARK, "marked_too": marked_too}))


def _each_once(rows: list) -> list[ForeignRelationship]:
    """The relationships of the rows of a look. One between two of the nodes
    has a row for each, and one that another session deletes during the look
    has a null for its type."""
    return list(
        {
            row["id"]: ForeignRelationship(
                row["key"],
                row["type"],
                row["outgoing"],
                row["other"],
                tuple(sorted(row["other_labels"])),
            )
            for row in rows
            if row["type"] is not None
        }.values()
    )
