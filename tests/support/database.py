"""The database of the tests: which one it is, what it holds, a small graph to
load into it, and a stand-in for a server that gives chosen answers.

The tests delete everything in the database that they reach."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator, Mapping
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

from graphstage import ledger, settings
from graphstage.model import NodeRecord, Snapshot
from graphstage.ops import diff
from graphstage.plan import Plan, Side
from graphstage.values import value_from_driver

REPO_ROOT = Path(__file__).resolve().parents[2]

# --- which database -----------------------------------------------------------


def resolve_settings() -> settings.Neo4jSettings:
    """The settings of the environment and of the repository's `.env`, whatever
    folder the tests run in."""
    env_file = REPO_ROOT / ".env"

    return settings.resolve_settings(env_file if env_file.exists() else None)


def settings_to_wipe() -> settings.Neo4jSettings:
    """The settings of a database that may be wiped. Raises LookupError where
    they name none: without an address they fall back to the local default
    port, where somebody's own database may listen. It is the default database
    of the server, so they may not name another one."""
    chosen = resolve_settings()

    if not os.environ.get("NEO4J_URI"):
        raise LookupError("NEO4J_URI names no database that may be wiped")

    if chosen.database:
        raise LookupError("NEO4J_DATABASE is set, and it is the default database of the server that is wiped")

    return chosen


def driver_to_wipe() -> Iterator:
    """A live driver, closed after use, or a skip that explains itself, which is
    a failure when GRAPHSTAGE_NEEDS_NEO4J is set."""
    import pytest

    give_up = pytest.fail if os.environ.get("GRAPHSTAGE_NEEDS_NEO4J") else pytest.skip

    try:
        chosen = settings_to_wipe()
    except LookupError as exc:
        give_up(str(exc))

    driver = settings.connect(chosen)

    try:
        driver.verify_connectivity()
    except Exception as exc:
        driver.close()
        give_up(f"Neo4j is not reachable at {chosen.uri}: {type(exc).__name__}")

    yield driver
    driver.close()


# --- a small graph ------------------------------------------------------------

QUILLBROOK, FERNHOLLOW = "refuge-quillbrook", "refuge-fernhollow"
OTTER_LOOP, HERON_WALK = "track-otter-loop", "track-heron-walk"
TAMBERLY = "agency-tamberly-lands"

FIRST = Snapshot(
    {
        QUILLBROOK: NodeRecord({"Refuge"}, {"name": "Quillbrook", "founded": date(1987, 5, 2), "size": 12}),
        FERNHOLLOW: NodeRecord({"Refuge"}, {"name": "Fernhollow"}),
        OTTER_LOOP: NodeRecord({"Track", "Open"}, {"miles": 2.5}),
        TAMBERLY: NodeRecord({"Agency"}, {"name": "Tamberly Lands"}),
    },
    {
        (QUILLBROOK, "HAS_TRACK", OTTER_LOOP): {},
        (QUILLBROOK, "MANAGED_BY", TAMBERLY): {"role": "owner"},
        (FERNHOLLOW, "MANAGED_BY", TAMBERLY): {"role": "partner"},
    },
)

"""
The next commit. The plan between the two holds an op of every kind, and
Fernhollow is the node that it deletes.
"""
SECOND = Snapshot(
    {
        QUILLBROOK: NodeRecord({"Refuge"}, {"name": "Quillbrook Marsh", "founded": date(1987, 5, 2)}),
        OTTER_LOOP: NodeRecord({"Track", "Seasonal"}, {"miles": 2.5}),
        HERON_WALK: NodeRecord({"Track"}, {"miles": 4}),
        TAMBERLY: NodeRecord({"Agency"}, {"name": "Tamberly Lands"}),
    },
    {
        (QUILLBROOK, "HAS_TRACK", OTTER_LOOP): {},
        (QUILLBROOK, "HAS_TRACK", HERON_WALK): {},
        (QUILLBROOK, "MANAGED_BY", TAMBERLY): {"role": "partner"},
    },
)


def commit_id(name: str) -> str:
    """A full commit id for a commit that these tests only talk about."""
    return hashlib.sha1(name.encode()).hexdigest()


def side(
    name: str,
    rules: str | None = "rules-1",
    compile_version: int = 1,
) -> Side:
    return Side(commit_id(name), commit_id(f"tree of {name}"), rules, compile_version)


def plan_between(
    old: tuple[str, Snapshot] | None,
    new: tuple[str, Snapshot],
    foreign: str = "fail",
    **more: object,
) -> Plan:
    """The plan between two commits, each given by a name and its graph."""
    return Plan(
        source=None if old is None else side(old[0]),
        target=side(new[0]),
        foreign_relationships=foreign,
        ops=diff(Snapshot() if old is None else old[1], new[1]),
        **more,
    )


def first_plan(graph: Snapshot = FIRST) -> Plan:
    return plan_between(None, ("first", graph))


def second_plan(foreign: str = "fail") -> Plan:
    return plan_between(("first", FIRST), ("second", SECOND), foreign)


def tracks(*numbers: int, **props: object) -> Snapshot:
    """A graph of nothing but tracks."""
    return Snapshot({
        f"track-{number:05}": NodeRecord({"Track"}, props)
        for number in numbers
    })


# --- what the database holds --------------------------------------------------


def run(driver, cypher: str, **parameters: object) -> list:
    """Run one statement, as another program would."""
    return driver.execute_query(cypher, parameters).records


def contents(driver) -> tuple[list, list]:
    """Every node and every relationship but the ledger, in a form that tells
    1, 1.0 and true apart."""
    nodes = [
        (sorted(row["labels"]), _typed(_values(row["props"])))
        for row in run(
            driver,
            "MATCH (n) WHERE NOT n:_StagingMeta RETURN labels(n) AS labels, properties(n) AS props",
        )
    ]
    relationships = [
        (row["src"], row["type"], row["dst"], _typed(_values(row["props"])))
        for row in run(
            driver,
            "MATCH (a)-[r]->(b) "
            "RETURN coalesce(properties(a)._key, properties(a).name, elementId(a)) AS src, "
            "type(r) AS type, coalesce(properties(b)._key, properties(b).name, elementId(b)) AS dst, "
            "properties(r) AS props",
        )
    ]

    return sorted(nodes), sorted(relationships)


def contents_of(graph: Snapshot) -> tuple[list, list]:
    """What `contents` gives for a database that holds this graph and nothing
    else."""
    nodes = [
        (sorted({*node.labels, "_Staged"}), _typed({**node.props, "_key": key}))
        for key, node in graph.nodes.items()
    ]
    relationships = [
        (*edge, _typed({**props, "_staged": True}))
        for edge, props in graph.edges.items()
    ]

    return sorted(nodes), sorted(relationships)


def _values(props: Mapping[str, object]) -> dict[str, object]:
    return {
        name: value_from_driver(value)
        for name, value in props.items()
    }


def _typed(props: Mapping[str, object]) -> list[tuple[str, str]]:
    return sorted(
        (name, repr(value))
        for name, value in props.items()
    )


def ledger_props(driver) -> dict[str, object] | None:
    """The properties of the ledger node, or None without one."""
    rows = run(driver, "MATCH (m:_StagingMeta) RETURN properties(m) AS props")

    return rows[0]["props"] if rows else None


def call_before(
    monkeypatch,
    statement: str,
    call: Callable[[], object],
) -> None:
    """Make a call once, right before an apply sends a statement that ends like
    this."""
    import neo4j

    send = neo4j.Transaction.run
    called = []

    def run_behind_the_call(tx, query, *args):
        if statement in query and not called:
            called.append(query)
            call()

        return send(tx, query, *args)

    monkeypatch.setattr(neo4j.Transaction, "run", run_behind_the_call)


# --- a server that gives chosen answers ---------------------------------------


def server_error(code: str, message: str = "the server's reason") -> Exception:
    """The error that the driver builds from a failure that the server sends
    with this status code."""
    from neo4j.exceptions import Neo4jError

    build = getattr(Neo4jError, "_hydrate_neo4j", None) or Neo4jError.hydrate

    return build(code=code, message=message)


class _Rows(list):
    """The rows of a statement, as far as an apply reads its result."""

    def single(self) -> dict | None:
        return self[0] if self else None

    def value(self, name: str) -> list:
        return [
            row[name]
            for row in self
        ]

    def consume(self) -> None:
        return None


class ScriptedServer:
    """A driver for a server that holds one ledger with these properties, or
    none, and that finds every row it is sent.

    `errors` holds, by the start of a statement, "BEGIN" or "COMMIT", the errors
    that it raises for it, one after the other. `bookmarks` says whether a commit
    brings the session a bookmark. `answers` holds other rows for a statement,
    and `calls` what to call before one. `sent` lists the statements, and
    `transactions` the transactions that were begun."""

    def __init__(
        self,
        ledger_props: dict[str, object] | None = None,
        *,
        bookmarks: bool = True,
        errors: Mapping[str, list[Exception]] | None = None,
    ):
        self.ledger = ledger_props
        self.bookmarks = bookmarks
        self.errors = {
            start: list(raised)
            for start, raised in (errors or {}).items()
        }
        self.answers: dict[str, list[dict]] = {}
        self.calls: dict[str, Callable[[], None]] = {}
        self.sent: list[str] = []
        self.transactions: list[MagicMock] = []

    def session(self, database: str | None = None):
        """A session that has brought no bookmark until a transaction of it is
        committed."""
        import neo4j

        session = MagicMock()
        session.__enter__.return_value = session
        session.__exit__.return_value = False
        session.run.side_effect = self._run
        committed = []

        def begin(timeout: float | None = None):
            self._raise_for("BEGIN")
            tx = MagicMock()
            tx.closed.return_value = False
            tx.run.side_effect = self._run
            tx.commit.side_effect = lambda: (self._raise_for("COMMIT"), committed.append(tx))
            self.transactions.append(tx)

            return tx

        session.begin_transaction.side_effect = begin
        session.last_bookmarks.side_effect = lambda: neo4j.Bookmarks.from_raw_values(
            {"FB:1"} if committed and self.bookmarks else set()
        )

        return session

    def _raise_for(self, statement: str) -> None:
        self.sent.append(statement)

        for start, call in self.calls.items():
            if statement.startswith(start):
                call()

        for start, errors in self.errors.items():
            if statement.startswith(start) and errors:
                raise errors.pop(0)

    def _run(
        self,
        statement: str,
        parameters: Mapping[str, object] | None = None,
    ) -> _Rows:
        self._raise_for(statement)

        for start, rows in self.answers.items():
            if statement.startswith(start):
                return _Rows(rows)

        if statement == ledger.READ:
            return _Rows([] if self.ledger is None else [{"ledger": self.ledger}])

        if statement.startswith("SHOW CONSTRAINTS"):
            return _Rows([KEY_CONSTRAINT])

        if statement.endswith("AS rows"):
            return _Rows([{"rows": len(parameters["rows"])}])

        if statement.endswith("AS n"):
            return _Rows([{"n": 0}])

        return _Rows()


KEY_CONSTRAINT = {
    "name": "graphstage_staged_key",
    "entityType": "NODE",
    "labelsOrTypes": ["_Staged"],
    "properties": ["_key"],
    "ownedIndex": "graphstage_staged_key",
    "createStatement": "CREATE CONSTRAINT graphstage_staged_key",
}


def ledger_at(name: str, **more: object) -> dict[str, object]:
    """The properties of a ledger at a commit that these tests talk about."""
    return {
        "singleton": True,
        "applied_ref": commit_id(name),
        "rules": "rules-1",
        "compile_version": 1,
        "release": "0.3.0",
        "loads": 1,
        **more,
    }
