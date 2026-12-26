"""The two constraints that a first load creates, and what it makes of an index
or a constraint that stands under one of their names.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import logging
import threading
import time
from unittest.mock import MagicMock

import pytest

from graphstage.constraints import CREATE, ONE_LEDGER, STAGED_KEY, UNIQUE, create_constraints
from graphstage.db import apply_plan, clear_graph, read_ledger
from graphstage.errors import ApplyError, LedgerError
from tests.support.database import (
    FIRST,
    SECOND,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_props,
    run,
    second_plan,
    server_error,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]


@pytest.fixture(autouse=True)
def no_constraint_is_left(new_db):
    """The tests put other things under the names of the constraints."""
    yield

    for name in [*UNIQUE, "held_under_another_name"]:
        run(new_db, f"DROP CONSTRAINT {name} IF EXISTS")
        run(new_db, f"DROP INDEX {name} IF EXISTS")


def called(driver, kind: str, name: str) -> dict | None:
    """The index or the constraint of this name, without what changes by
    itself."""
    rows = run(
        driver,
        f"SHOW {kind} YIELD name, type, entityType, labelsOrTypes, properties, createStatement "
        "WHERE name = $name",
        name=name,
    )

    return dict(rows[0]) if rows else None


def has_both(driver) -> bool:
    return all(
        (called(driver, "CONSTRAINTS", name) or {}).get("properties") == [key]
        for name, (_, key) in UNIQUE.items()
    )


def wrote_nothing(driver) -> bool:
    return contents(driver) == ([], []) and ledger_props(driver) is None


# --- a new database -----------------------------------------------------------


def test_a_first_load_creates_both_constraints(new_db):
    from neo4j.exceptions import ConstraintError

    apply_plan(new_db, first_plan())

    assert has_both(new_db)

    for refused in ("CREATE (:_StagingMeta {singleton: true})", "MATCH (n:_Staged) CREATE (:_Staged {_key: n._key})"):
        with pytest.raises(ConstraintError):
            run(new_db, refused)


def test_the_first_load_of_a_server_logs_no_warning(new_db, caplog):
    """A server warns of a label or a property that it has never stored, in
    the logger of the driver."""
    with caplog.at_level(logging.WARNING, logger="neo4j"):
        apply_plan(new_db, first_plan())
        apply_plan(new_db, second_plan())

    assert [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("neo4j")
    ] == []


def test_the_constraints_are_created_outside_a_transaction_function(
    new_db,
    monkeypatch,
):
    """A statement that is refused inside one can leave another thread of the
    caller waiting for good
    (https://github.com/neo4j/neo4j-python-driver/issues/1388)."""
    import neo4j

    monkeypatch.delattr(neo4j.Session, "execute_write")
    create_constraints(new_db)

    assert has_both(new_db)


def test_two_sessions_can_create_the_constraints_at_once(new_db):
    start = threading.Barrier(4)
    errors = []

    def create() -> None:
        start.wait()

        try:
            create_constraints(new_db)
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=create)
        for _ in range(4)
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert has_both(new_db)


def test_a_schema_statement_is_sent_again_after_a_deadlock_only(monkeypatch):
    """Neo4j ends one of two sessions that wait for each other."""
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    driver = MagicMock()
    send = driver.session.return_value.__enter__.return_value.run
    answer = MagicMock()
    answer.__iter__.side_effect = lambda: iter([])
    deadlock = server_error("Neo.TransientError.Transaction.DeadlockDetected")
    send.side_effect = [deadlock, deadlock, *[answer] * 5]
    create_constraints(driver)
    sent = [
        call.args[0]
        for call in send.call_args_list
    ]

    assert sent.count(CREATE[STAGED_KEY]) == 3
    assert sent.count(CREATE[ONE_LEDGER]) == 1

    send.reset_mock()
    send.side_effect = server_error("Neo.ClientError.Security.Forbidden")

    with pytest.raises(ApplyError, match="refused the constraint graphstage_staged_key: the server's reason"):
        create_constraints(driver)

    assert send.call_count == 1


def test_nodes_of_an_earlier_graph_that_share_a_key_are_reported_with_the_way_out(
    new_db,
):
    """Neo4j creates no constraint over them."""
    run(new_db, "UNWIND [1, 2] AS i CREATE (:_Staged {_key: 'track-otter-loop'})")

    with pytest.raises(LedgerError) as refused:
        apply_plan(new_db, first_plan())

    assert "no ledger, and nodes with the label _Staged that share a _key" in str(refused.value)
    assert "remove them first with `gse clear`" in str(refused.value)
    assert "`_key` = 'track-otter-loop'" in str(refused.value)

    clear_graph(new_db)
    apply_plan(new_db, first_plan())

    assert contents(new_db) == contents_of(FIRST)


def test_a_first_load_of_a_loaded_database_leaves_its_schema_alone(new_db):
    apply_plan(new_db, first_plan())
    run(new_db, f"DROP CONSTRAINT {ONE_LEDGER}")

    with pytest.raises(LedgerError, match="holds the graph of"):
        apply_plan(new_db, first_plan())

    assert called(new_db, "CONSTRAINTS", ONE_LEDGER) is None


# --- an index of the name -----------------------------------------------------

LEFTOVERS = {
    STAGED_KEY: f"CREATE INDEX {STAGED_KEY} FOR (n:_Staged) ON (n._key)",
    ONE_LEDGER: f"CREATE INDEX {ONE_LEDGER} FOR (m:_StagingMeta) ON (m.singleton)",
}


@pytest.mark.parametrize("name", LEFTOVERS)
def test_a_first_load_replaces_the_index_of_an_interrupted_one(new_db, name):
    """Neo4j builds the index of a constraint first, and can keep it when the
    client goes away. It refuses the constraint while that index is there."""
    run(new_db, LEFTOVERS[name])
    apply_plan(new_db, first_plan())

    assert has_both(new_db)
    assert contents(new_db) == contents_of(FIRST)


@pytest.mark.parametrize("moment", ["SHOW INDEXES", "DROP INDEX"])
@pytest.mark.parametrize("constrained", [True, False])
def test_a_first_load_goes_on_when_another_one_replaces_the_index(
    new_db,
    monkeypatch,
    moment,
    constrained,
):
    """The other load is faster by one statement: it drops the index of an
    interrupted one, and may have created the constraint too. Neo4j refuses
    to drop the index of a constraint."""
    import neo4j

    send = neo4j.Session.run
    replaced = []
    run(new_db, LEFTOVERS[STAGED_KEY])

    def run_after_the_other_load(session, query, *args):
        if query.startswith(moment) and not replaced:
            replaced.append(query)
            run(new_db, f"DROP INDEX {STAGED_KEY}")

            if constrained:
                run(new_db, CREATE[STAGED_KEY])

        return send(session, query, *args)

    monkeypatch.setattr(neo4j.Session, "run", run_after_the_other_load)
    apply_plan(new_db, first_plan())

    assert len(replaced) == 1
    assert has_both(new_db)


OTHER_INDEXES = [
    (STAGED_KEY, "INDEX {} FOR (t:Track) ON (t.name)"),
    (STAGED_KEY, "INDEX {} FOR (n:Other) ON (n._key)"),
    (STAGED_KEY, "INDEX {} FOR (n:_Staged) ON (n.id)"),
    (STAGED_KEY, "INDEX {} FOR (n:_Staged) ON (n._key, n.id)"),
    (STAGED_KEY, "TEXT INDEX {} FOR (n:_Staged) ON (n._key)"),
    (STAGED_KEY, "FULLTEXT INDEX {} FOR (n:_Staged) ON EACH [n._key]"),
    (STAGED_KEY, "INDEX {} FOR ()-[r:_Staged]-() ON (r._key)"),
    (ONE_LEDGER, "INDEX {} FOR (m:_StagingMeta) ON (m.applied_ref)"),
]


@pytest.mark.parametrize("name, index", OTHER_INDEXES)
def test_a_first_load_keeps_another_index_that_has_the_name_of_a_constraint(
    new_db,
    name,
    index,
):
    """An interrupted load leaves a RANGE index on the nodes of the label of
    the constraint, over its one property, and each of these differs from it."""
    run(new_db, "CREATE " + index.format(name))
    held = called(new_db, "INDEXES", name)

    with pytest.raises(ApplyError) as refused:
        apply_plan(new_db, first_plan())

    assert refused.value.code == "Neo.ClientError.Schema.IndexWithNameAlreadyExists"
    assert str(refused.value) == (
        f"the database refused the constraint {name}: There already exists an index called '{name}'; "
        "the graph and the ledger are unchanged"
    )
    assert called(new_db, "INDEXES", name) == held
    assert wrote_nothing(new_db)


@pytest.fixture()
def hidden(monkeypatch):
    """Have the database keep what a statement asks for from the user: with an
    error, or with an answer of no rows."""
    import neo4j

    send = neo4j.Session.run

    def hide(statement: str, answer: str) -> None:
        def run_without_the_right_to_read(session, query, *args):
            if not query.startswith(statement):
                return send(session, query, *args)

            if answer == "error":
                raise server_error("Neo.ClientError.Security.Forbidden")

            return send(session, "UNWIND [] AS nothing RETURN nothing")

        monkeypatch.setattr(neo4j.Session, "run", run_without_the_right_to_read)

    yield hide

    monkeypatch.undo()


@pytest.mark.parametrize("answer", ["no rows", "error"])
def test_a_first_load_keeps_an_index_that_it_cannot_read(
    new_db,
    hidden,
    answer,
):
    """The load ends with the refusal of the constraint, which names the
    index."""
    run(new_db, LEFTOVERS[STAGED_KEY])
    held = called(new_db, "INDEXES", STAGED_KEY)
    hidden("SHOW INDEXES", answer)

    with pytest.raises(ApplyError) as refused:
        apply_plan(new_db, first_plan())

    assert refused.value.code == "Neo.ClientError.Schema.IndexWithNameAlreadyExists"
    assert called(new_db, "INDEXES", STAGED_KEY) == held
    assert wrote_nothing(new_db)


# --- a constraint of the name -------------------------------------------------

OTHER_CONSTRAINTS = [
    (STAGED_KEY, "FOR (t:Track) REQUIRE t.name IS UNIQUE"),
    (STAGED_KEY, "FOR (n:Other) REQUIRE n._key IS UNIQUE"),
    (STAGED_KEY, "FOR (n:_Staged) REQUIRE n.id IS UNIQUE"),
    (STAGED_KEY, "FOR (n:_Staged) REQUIRE (n._key, n.id) IS UNIQUE"),
    (STAGED_KEY, "FOR ()-[r:_Staged]-() REQUIRE r._key IS UNIQUE"),
    (ONE_LEDGER, "FOR (m:Other) REQUIRE m.singleton IS UNIQUE"),
    (ONE_LEDGER, "FOR (m:_StagingMeta) REQUIRE m.applied_ref IS UNIQUE"),
    (ONE_LEDGER, "FOR (n:_Staged) REQUIRE n._key IS UNIQUE"),
]


@pytest.mark.parametrize("name, constraint", OTHER_CONSTRAINTS)
def test_a_first_load_stops_at_another_constraint_that_has_the_name_of_its_own(
    new_db,
    name,
    constraint,
):
    """`CREATE CONSTRAINT ... IF NOT EXISTS` goes by the name, so Neo4j keeps
    the other one and reports no error. A release that refuses a uniqueness
    constraint on relationships, as 5.1 and 5.3 do, skips that case."""
    from neo4j.exceptions import Neo4jError

    try:
        run(new_db, f"CREATE CONSTRAINT {name} {constraint}")
    except Neo4jError:
        if "-[" not in constraint:
            raise

        pytest.skip("this release of Neo4j has no uniqueness constraints on relationships")

    held = called(new_db, "CONSTRAINTS", name)
    label, key = UNIQUE[name]

    with pytest.raises(LedgerError) as refused:
        apply_plan(new_db, first_plan())

    assert str(refused.value) == (
        f"this database has another constraint under the name {name}: {held['createStatement']}; "
        f"graphstage needs the name for the uniqueness of {key} on the nodes labelled {label}, so "
        f"drop that constraint with `DROP CONSTRAINT {name}`, and create it again under another "
        "name if something uses it"
    )
    assert called(new_db, "CONSTRAINTS", name) == held
    assert wrote_nothing(new_db)


@pytest.mark.parametrize("answer", ["no rows", "error"])
def test_a_load_goes_on_past_constraints_that_it_cannot_read(
    new_db,
    hidden,
    answer,
):
    """The user may not read the constraints. With an error, a later load goes
    on as well."""
    hidden("SHOW CONSTRAINTS", answer)
    apply_plan(new_db, first_plan())

    if answer == "error":
        apply_plan(new_db, second_plan())

        assert contents(new_db) == contents_of(SECOND)


# --- the key of the staged nodes, before a later load -------------------------


def test_a_later_load_needs_the_index_of_the_key(new_db):
    apply_plan(new_db, first_plan())
    run(new_db, f"DROP CONSTRAINT {STAGED_KEY}")

    with pytest.raises(LedgerError, match="no constraint that holds _key unique") as refused:
        apply_plan(new_db, second_plan())

    assert read_ledger(new_db).applied_ref == commit_id("first")

    run(new_db, str(refused.value).split("`")[1])
    apply_plan(new_db, second_plan())

    assert contents(new_db) == contents_of(SECOND)


def test_a_constraint_on_the_key_does_its_work_under_another_name(new_db):
    """Neo4j creates no second constraint beside it."""
    run(new_db, "CREATE CONSTRAINT held_under_another_name FOR (n:_Staged) REQUIRE n._key IS UNIQUE")
    apply_plan(new_db, first_plan())
    apply_plan(new_db, second_plan())

    assert called(new_db, "CONSTRAINTS", STAGED_KEY) is None
    assert contents(new_db) == contents_of(SECOND)
