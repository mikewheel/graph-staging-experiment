"""The two uniqueness constraints that a loaded database has.

Staged nodes are unique by `_key`, and the index of that constraint is how
every statement finds its nodes. Every ledger node has `singleton: true`, so
the second constraint allows one ledger: of two first loads that begin
together, the second waits as it creates its ledger, and is refused.
"""

from __future__ import annotations

import time
from contextlib import suppress

from .errors import LedgerError
from .model import KEY_PROP, LEDGER_LABEL, STAGED_LABEL
from .transactions import refusals

STAGED_KEY = "graphstage_staged_key"
ONE_LEDGER = "graphstage_one_ledger"
UNIQUE = {
    STAGED_KEY: (STAGED_LABEL, KEY_PROP),
    ONE_LEDGER: (LEDGER_LABEL, "singleton"),
}
CREATE = {
    name: f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE"
    for name, (label, key) in UNIQUE.items()
}

_EXISTS = "Neo.ClientError.Schema.EquivalentSchemaRuleAlreadyExists"
_INDEX_HAS_THE_NAME = "Neo.ClientError.Schema.IndexWithNameAlreadyExists"
_NOT_UNIQUE = "Neo.DatabaseError.Schema.ConstraintCreationFailed"


def create_constraints(driver, database: str | None = None) -> None:
    """Create both constraints where they are missing. Raises ApplyError when
    the database refuses one, and LedgerError when another constraint has its
    name or nodes of an earlier graph share a key."""
    with driver.session(database=database) as session:
        for name in UNIQUE:
            with refusals(f"the constraint {name}"):
                _create(session, name)


def require_key_constraint(driver, database: str | None = None) -> None:
    """Raise LedgerError unless a constraint holds `_key` unique among the
    staged nodes, under any name. Without its index every statement would read
    all nodes. A user who may not read the constraints is let through."""
    with driver.session(database=database) as session:
        found = _constraints(session)

    held = found is None or any(
        _holds(STAGED_KEY, constraint)
        for constraint in found
    )

    if held:
        return

    raise LedgerError(
        f"this database has no constraint that holds {KEY_PROP} unique among the nodes labelled "
        f"{STAGED_LABEL}, which a first load creates; create it again with `{CREATE[STAGED_KEY]}`"
    )


def _create(session, name: str) -> None:
    """Create one constraint.

    Neo4j first builds an index of the same name. If the client or the server
    goes away before the constraint is there, the index can stay behind, and
    Neo4j refuses the constraint until somebody drops it. That index is
    dropped here. Any other index of the name stays, and so does one that
    this user may not read, and the refusal that names it is raised.

    `IF NOT EXISTS` goes by the name, so Neo4j leaves another constraint of
    the name in place and reports no error. The constraint is read back."""
    from neo4j.exceptions import Neo4jError

    label, key = UNIQUE[name]

    try:
        _change_schema(session, CREATE[name])
    except Neo4jError as exc:
        if exc.code == _NOT_UNIQUE:
            raise LedgerError(
                f"this database has no ledger, and nodes with the label {label} that share a {key}; "
                f"remove them first with `gse clear`. The database says: {exc.message}"
            ) from exc

        if exc.code != _INDEX_HAS_THE_NAME:
            raise

        try:
            standing = _index_in_the_way(session, name)
        except Neo4jError as unread:
            raise exc from unread

        if standing == "other":
            raise

        if standing == "leftover":
            # Refused once another session has created the constraint, which then holds the index.
            with suppress(Neo4jError):
                _change_schema(session, f"DROP INDEX {name} IF EXISTS")

        _change_schema(session, CREATE[name])

    for constraint in _constraints(session) or ():
        if constraint["name"] == name and not _holds(name, constraint):
            raise LedgerError(
                f"this database has another constraint under the name {name}: "
                f"{constraint['createStatement']}; graphstage needs the name for the uniqueness of "
                f"{key} on the nodes labelled {label}, so drop that constraint with "
                f"`DROP CONSTRAINT {name}`, and create it again under another name if something "
                "uses it"
            )


def _change_schema(session, statement: str) -> None:
    """Run one schema statement in a transaction of its own, because Neo4j does
    not mix schema and data changes. Two sessions that change the schema at
    the same time can deadlock, and the one that Neo4j ends tries again.

    `execute_write` would try again by itself. After a refused statement it
    reads from a connection that it has given back, which can leave another
    thread waiting for good (https://github.com/neo4j/neo4j-python-driver/issues/1388)."""
    from neo4j.exceptions import Neo4jError

    for wait in (0.1, 0.2, 0.4, 0.8, 1.6, None):
        try:
            session.run(statement).consume()

            return
        except Neo4jError as exc:
            if exc.code == _EXISTS:  # another session has just created it
                return

            if wait is None or not exc.is_retryable():
                raise

        time.sleep(wait)


def _index_in_the_way(session, name: str) -> str | None:
    """The index that stands under the name of a constraint without one:
    "leftover" for what an interrupted `_create` leaves, and "other" for any
    other. None means that no index of the name is left, or that a constraint
    owns it, as after another load has created the constraint."""
    label, key = UNIQUE[name]
    found = session.run(
        "SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint "
        "WHERE name = $name",
        {"name": name},
    ).single()

    if found is None or found["owningConstraint"] is not None:
        return None

    shape = (found["type"], found["entityType"], found["labelsOrTypes"], found["properties"])

    return "leftover" if shape == ("RANGE", "NODE", [label], [key]) else "other"


def _constraints(session) -> list | None:
    """The constraints of the database, or None for a user who may not read
    them."""
    from neo4j.exceptions import Neo4jError

    try:
        return list(
            session.run(
                "SHOW CONSTRAINTS YIELD name, entityType, labelsOrTypes, properties, ownedIndex, "
                "createStatement"
            )
        )
    except Neo4jError:
        return None


def _holds(name: str, constraint) -> bool:
    """Whether a constraint does the work of the one that graphstage calls
    `name`. Neo4j holds values unique through an index that the constraint
    owns, whatever the server's version calls the constraint's type."""
    label, key = UNIQUE[name]
    shape = (constraint["entityType"], constraint["labelsOrTypes"], constraint["properties"])

    return shape == ("NODE", [label], [key]) and constraint["ownedIndex"] is not None
