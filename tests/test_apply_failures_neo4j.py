"""An apply that the database refuses or that loses its connection, against a
real server. Each statement refused in turn is in test_apply_refusals.py.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from graphstage import ledger
from graphstage.constraints import create_constraints
from graphstage.db import Neo4jSettings, apply_plan, connect, read_ledger
from graphstage.errors import ApplyError, GraphStageError, LedgerError, StalePlanError
from graphstage.model import NodeRecord, Snapshot
from graphstage.plan import Plan
from tests.support.database import (
    FIRST,
    QUILLBROOK,
    SECOND,
    call_before,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_at,
    ledger_props,
    plan_between,
    resolve_settings,
    run,
    second_plan,
    tracks,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]

UNCHANGED = "; the graph and the ledger are unchanged"
LEDGER_LOCK = "MATCH (m:_StagingMeta) SET m._lock = true"
WANT_THE_LEDGER = "MATCH (m:_StagingMeta) SET m.wanted = true"


# --- a row that the database refuses ------------------------------------------


@pytest.fixture()
def one_name_for_a_track(db) -> Iterator[None]:
    """A constraint of another program, and a node of its own."""
    run(db, "CREATE CONSTRAINT foreign_track_name IF NOT EXISTS FOR (t:Track) REQUIRE t.name IS UNIQUE")
    run(db, "CREATE (:Track {name: 'Track 700'})")
    yield
    run(db, "DROP CONSTRAINT foreign_track_name IF EXISTS")


def test_a_refused_row_among_many_is_named_with_the_reason_of_the_database(
    db,
    one_name_for_a_track,
):
    before = contents(db)
    plan = first_plan(
        Snapshot({
            f"track-{number:03}": NodeRecord({"Track"}, {"name": f"Track {number}"})
            for number in range(1, 901)
        })
    )

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan)

    assert str(refused.value).startswith("the database refused `+ (track-700 :Track) props: name`: ")
    assert "already exists with label `Track` and property `name` = 'Track 700'" in str(refused.value)
    assert str(refused.value).endswith(UNCHANGED)
    assert refused.value.code == "Neo.ClientError.Schema.ConstraintValidationFailed"
    assert contents(db) == before
    assert ledger_props(db) is None


def test_an_op_whose_node_is_gone_is_named_among_many(db):
    before, after = tracks(*range(1, 40)), tracks(*range(1, 40), miles=4)
    apply_plan(db, first_plan(before))
    run(db, "MATCH (n:_Staged {_key: 'track-00033'}) DELETE n")
    left = contents(db)

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan_between(("first", before), ("second", after)))

    assert str(refused.value) == (
        "`~ (track-00033) set: miles` matched 0 in place of 1 in the database, so the graph is not "
        "the one that the plan starts from; `gse check` lists the differences, and "
        f"`gse plan --from-graph` plans from the graph as it is{UNCHANGED}"
    )
    assert (contents(db), read_ledger(db).applied_ref) == (left, commit_id("first"))


@pytest.mark.parametrize(
    "edit, op",
    [
        (
            "MATCH (n:_Staged {_key: 'track-00002'}) DELETE n",
            "`+ (track-00001)-[NEAR]->(track-00002)`",
        ),
        (
            "MATCH ()-[r:LEADS_TO]->() DELETE r",
            "`~ (track-00001)-[LEADS_TO]->(track-00003) set: miles`",
        ),
    ],
    ids=["the end of a new relationship", "a relationship to change"],
)
def test_what_a_relationship_needs_and_the_database_lacks_is_reported(
    db,
    edit,
    op,
):
    nodes = tracks(1, 2, 3).nodes
    leads = ("track-00001", "LEADS_TO", "track-00003")
    old = Snapshot(nodes, {leads: {}})
    new = Snapshot(nodes, {leads: {"miles": 1}, ("track-00001", "NEAR", "track-00002"): {}})
    apply_plan(db, first_plan(old))
    run(db, edit)
    left = contents(db)

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan_between(("first", old), ("second", new)))

    assert f"{op} matched 0 in place of 1" in str(refused.value)
    assert contents(db) == left


def test_a_delete_of_what_is_gone_already_passes(db):
    """As when a load that was stopped is run again."""
    apply_plan(db, first_plan())
    run(db, "MATCH (n:_Staged) DETACH DELETE n")
    apply_plan(db, plan_between(("first", FIRST), ("second", Snapshot())))

    assert read_ledger(db).applied_ref == commit_id("second")


# --- waiting for the ledger ---------------------------------------------------


def transactions_blocked_in(driver, start: str) -> list[str]:
    """The ids of the transactions that wait for a lock in a statement that
    starts with this text, once there is one."""
    deadline = time.monotonic() + 30

    while time.monotonic() < deadline:
        (row,) = run(
            driver,
            "SHOW TRANSACTIONS YIELD transactionId, currentQuery, status "
            "WHERE currentQuery STARTS WITH $start AND status STARTS WITH 'Blocked' "
            "RETURN collect(transactionId) AS ids",
            start=start,
        )

        if row["ids"]:
            return row["ids"]

        time.sleep(0.01)

    pytest.fail(f"no transaction came to wait for a lock in {start!r}")


def outcome_behind_a_holder(
    driver,
    meanwhile: Callable[[object], None],
    plan: Plan | None = None,
    hold: str = LEDGER_LOCK,
) -> object:
    """What comes out of an apply, of the second plan by default, that has to
    wait for the ledger, which another transaction holds. `meanwhile` gets that
    transaction once the apply waits."""
    outcomes = []

    def apply() -> None:
        try:
            outcomes.append(apply_plan(driver, plan or second_plan()))
        except GraphStageError as exc:
            outcomes.append(exc)

    waiting = threading.Thread(target=apply)

    with driver.session() as session, session.begin_transaction() as holder:
        holder.run(hold).consume()
        waiting.start()
        transactions_blocked_in(driver, hold)
        meanwhile(holder)

        if not holder.closed():
            holder.commit()

    waiting.join(timeout=30)
    (outcome,) = outcomes

    return outcome


def test_an_apply_that_waited_for_the_ledger_sees_where_it_went(db):
    apply_plan(db, first_plan())
    moved = "MATCH (m:_StagingMeta) SET m.applied_ref = $ref"
    refused = outcome_behind_a_holder(
        db,
        lambda holder: holder.run(moved, ref=commit_id("third")).consume(),
    )

    assert type(refused) is StalePlanError
    assert f"the ledger is at {commit_id('third')[:7]}" in str(refused)
    assert contents(db) == contents_of(FIRST)


def test_an_apply_that_waited_for_a_ledger_that_is_then_removed_says_so(db):
    apply_plan(db, first_plan())
    refused = outcome_behind_a_holder(
        db,
        lambda holder: holder.run("MATCH (m:_StagingMeta) DELETE m").consume(),
    )

    assert type(refused) is LedgerError
    assert "no ledger" in str(refused)
    assert contents(db) == contents_of(FIRST)
    assert ledger_props(db) is None


def test_a_first_load_that_waited_for_another_one_is_told_of_its_graph(new_db):
    """The other load has created its ledger, which nobody else can see before
    its commit."""
    create_constraints(new_db)
    refused = outcome_behind_a_holder(
        new_db,
        lambda holder: holder.run(ledger.CHANGE, changes=ledger_at("third")).consume(),
        first_plan(),
        ledger.CREATE,
    )

    assert type(refused) is LedgerError
    assert f"holds the graph of {commit_id('third')[:7]} already" in str(refused)
    assert contents(new_db) == ([], [])


def test_a_first_load_that_waited_for_one_that_failed_passes(new_db):
    create_constraints(new_db)
    applied = outcome_behind_a_holder(
        new_db,
        lambda holder: holder.rollback(),
        first_plan(),
        ledger.CREATE,
    )

    assert applied.loads == 1
    assert contents(new_db) == contents_of(FIRST)


@pytest.mark.parametrize("statement", [ledger.LOCK, ledger.CREATE], ids=["lock", "creation"])
def test_a_first_load_that_another_one_overtakes_names_the_graph_of_that_one(
    db,
    monkeypatch,
    statement,
):
    """It has found no ledger, and the advice to remove the nodes would be
    wrong."""
    call_before(monkeypatch, statement, lambda: apply_plan(db, first_plan()))

    with pytest.raises(LedgerError, match="holds the graph of .* already"):
        apply_plan(db, first_plan())

    assert contents(db) == contents_of(FIRST)
    assert read_ledger(db).loads == 1


def test_an_apply_whose_wait_for_the_ledger_is_ended_changes_nothing(db):
    """An operator ends the transaction."""
    apply_plan(db, first_plan())

    def end_the_wait(holder) -> None:
        waiting = transactions_blocked_in(db, LEDGER_LOCK)
        run(db, "TERMINATE TRANSACTIONS $ids", ids=waiting)
        time.sleep(0.5)

    refused = outcome_behind_a_holder(db, end_the_wait)

    assert type(refused) is ApplyError
    assert str(refused).startswith("the database refused the lock on the ledger: ")
    assert str(refused).endswith(UNCHANGED)
    assert refused.code.startswith("Neo.ClientError.Transaction.")
    assert not refused.retryable
    assert contents(db) == contents_of(FIRST)

    apply_plan(db, second_plan())

    assert contents(db) == contents_of(SECOND)


def test_an_apply_that_neo4j_ends_in_a_deadlock_runs_again_and_passes(db):
    """The rival holds a node that the apply changes, and comes to wait for the
    ledger while the apply holds it."""
    apply_plan(db, first_plan())
    session = db.session()
    rival = session.begin_transaction()
    rival.run("MATCH (n:_Staged {_key: $key}) SET n.held = true", key=QUILLBROOK).consume()
    waiting = threading.Thread(target=lambda: rival.run(WANT_THE_LEDGER).consume())
    asked = []

    def stopped() -> bool:
        asked.append(None)

        if len(asked) == 1:
            waiting.start()
            transactions_blocked_in(db, WANT_THE_LEDGER)
        elif not rival.closed():
            # The apply was ended, and asks before it tries again.
            waiting.join(timeout=30)
            rival.rollback()
            session.close()

        return False

    plan = plan_between(
        ("first", FIRST),
        ("second", Snapshot({**FIRST.nodes, QUILLBROOK: NodeRecord({"Refuge"}, {})}, FIRST.edges)),
    )
    apply_plan(db, plan, stopped=stopped)

    assert len(asked) == 4  # before the statement, between the tries, and twice in the second
    assert read_ledger(db).applied_ref == commit_id("second")
    assert "held" not in str(contents(db))


# --- a connection or a transaction that ends ----------------------------------


@pytest.fixture()
def lone_driver(db) -> Iterator:
    """A driver that the test has to itself, so that a connection which the
    server has closed stays out of the pool that the other tests share."""
    with connect(resolve_settings()) as driver:
        yield driver


def at_question(number: int, call: Callable[[], None]) -> Callable[[], bool]:
    """A `stopped` function that never stops the apply, and makes a call when it
    is asked for this time."""
    asked = []

    def stopped() -> bool:
        asked.append(None)

        if len(asked) == number:
            call()

        return False

    return stopped


def end_all_others(driver, how: str) -> None:
    """End every other open transaction, or its connection."""
    rows = [
        row
        for row in run(driver, "SHOW TRANSACTIONS YIELD transactionId, connectionId, currentQuery")
        if not (row["currentQuery"] or "").startswith("SHOW TRANSACTIONS")
    ]

    assert len(rows) == 1

    if how == "transaction":
        run(driver, "TERMINATE TRANSACTIONS $ids", ids=[rows[0]["transactionId"]])
    else:
        run(driver, "CALL dbms.killConnections($ids)", ids=[rows[0]["connectionId"]])


ONE_BATCH = tracks(1, 2, 3)  # asked before the statement and before the commit


def test_a_transaction_that_was_ended_before_its_commit_is_refused(db):
    with pytest.raises(ApplyError) as refused:
        apply_plan(
            db,
            first_plan(ONE_BATCH),
            stopped=at_question(2, lambda: end_all_others(db, "transaction")),
        )

    assert str(refused.value).startswith("the database refused the commit: ")
    assert str(refused.value).endswith(UNCHANGED)
    assert contents(db) == ([], [])


def test_a_transaction_whose_time_runs_out_before_its_commit_is_not_stored(db):
    """The server looks for such transactions every two seconds."""
    with pytest.raises(ApplyError) as refused:
        apply_plan(
            db,
            first_plan(ONE_BATCH),
            timeout=0.5,
            stopped=at_question(2, lambda: time.sleep(3)),
        )

    assert str(refused.value).startswith("the database refused the commit: the transaction ran longer than the 0.5 s")
    assert str(refused.value).endswith(UNCHANGED)
    assert contents(db) == ([], [])


@pytest.mark.parametrize("first_load", [False, True], ids=["later", "first"])
def test_an_apply_that_returns_after_its_connection_was_killed_is_stored(
    db,
    lone_driver,
    first_load,
):
    """Some releases of Neo4j 5 roll back and still send an answer, on which the
    driver's commit returns. Others close the socket, and the driver raises,
    and 5.1 carries the commit out."""
    from neo4j.exceptions import DriverError

    plan = first_plan(ONE_BATCH)

    if not first_load:
        apply_plan(db, first_plan(tracks(1)))
        plan = plan_between(("first", tracks(1)), ("second", ONE_BATCH))

    before = contents(db)

    try:
        apply_plan(
            lone_driver,
            plan,
            stopped=at_question(2, lambda: end_all_others(db, "connection")),
        )
    except DriverError:
        assert contents(db) == before

        apply_plan(db, plan)

    assert contents(db) == contents_of(ONE_BATCH)


def test_a_connection_lost_part_of_the_way_says_where_the_database_stands(
    db,
    lone_driver,
):
    from neo4j.exceptions import DriverError

    plan = first_plan(ONE_BATCH)

    with pytest.raises(DriverError) as lost:
        apply_plan(
            lone_driver,
            plan,
            transaction_rows=1,
            stopped=at_question(3, lambda: end_all_others(db, "connection")),
        )

    assert f"; this run of the plan stored 1 of 3 transactions, and a first load of {commit_id('first')[:7]} has" in str(
        lost.value
    )

    apply_plan(db, plan, takeover_wait=0)

    assert contents(db) == contents_of(ONE_BATCH)


def test_a_database_that_nobody_reaches_raises_the_error_of_the_driver():
    from neo4j.exceptions import ServiceUnavailable

    with connect(Neo4jSettings("bolt://127.0.0.1:1", "neo4j", "none", False)) as driver:
        with pytest.raises(ServiceUnavailable):
            apply_plan(driver, first_plan())


def test_a_password_that_the_database_refuses_raises_the_error_of_the_driver(
    db,
):
    from neo4j.exceptions import AuthError

    settings = resolve_settings()

    with connect(Neo4jSettings(settings.uri, settings.user, "not the password", False)) as driver:
        with pytest.raises(AuthError):
            apply_plan(driver, first_plan())

    assert contents(db) == ([], [])


# --- many threads of one driver -----------------------------------------------

"""
Run in a process of its own, which is ended if a thread stays stuck. Argument
1 is "first" for first loads of an empty database, "later" for a plan with an
op that a constraint of another program refuses, or "ledger" for applies that
wait for the ledger, which a second driver holds while it ends every
transaction that waits for it.
"""
REFUSALS_AT_ONCE = """
import os
import sys
import threading
import time
from collections import Counter

import neo4j

from graphstage.db import apply_plan, resolve_settings
from graphstage.errors import ApplyError, LedgerError
from graphstage.model import NodeRecord, Snapshot
from graphstage.ops import diff
from graphstage.plan import Plan, Side

settings = resolve_settings()
auth = (settings.user, settings.password)
sides = [Side(letter * 40, letter * 40, "rules", 1) for letter in "ab"]
graph = Snapshot({"a": NodeRecord({"Track"}, {"name": "a"})})
more = Snapshot({**graph.nodes, "b": NodeRecord({"Taken"}, {"name": "a"})})
first = Plan(None, sides[0], "fail", diff(Snapshot(), graph))
refused = Plan(*sides, "fail", diff(graph, more))
outcomes = []


def load(driver, start):
    start.wait()

    try:
        apply_plan(driver, first if sys.argv[1] == "first" else refused)
        outcomes.append("done")
    except (ApplyError, LedgerError) as exc:
        step = " at the lock" if "the lock on the ledger" in str(exc) else ""
        outcomes.append(type(exc).__name__ + step)


def end_the_waits(session, threads, deadline):
    while time.monotonic() < deadline and any(thread.is_alive() for thread in threads):
        waiting = session.run(
            "SHOW TRANSACTIONS YIELD transactionId, currentQuery, status "
            "WHERE currentQuery STARTS WITH 'MATCH (m:_StagingMeta) SET m._lock = true' "
            "AND status STARTS WITH 'Blocked' "
            "RETURN collect(transactionId) AS ids"
        ).single()["ids"]

        if waiting:
            session.run("TERMINATE TRANSACTIONS $ids", ids=waiting).consume()

        time.sleep(0.05)


with (
    neo4j.GraphDatabase.driver(settings.uri, auth=auth, max_connection_pool_size=8) as driver,
    neo4j.GraphDatabase.driver(settings.uri, auth=auth) as other,
    other.session() as holding,
    other.session() as ending,
):
    for _ in range(3):
        with driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n").consume()

        if sys.argv[1] != "first":
            apply_plan(driver, first)

        if sys.argv[1] == "later":
            with driver.session() as session:
                session.run("CREATE (:Taken {name: 'a'})").consume()

        if sys.argv[1] == "ledger":
            holder = holding.begin_transaction()
            holder.run("MATCH (m:_StagingMeta) SET m._lock = true").consume()

        start = threading.Barrier(32)
        threads = [
            threading.Thread(target=load, args=(driver, start), daemon=True)
            for _ in range(32)
        ]

        for thread in threads:
            thread.start()

        deadline = time.monotonic() + 20

        if sys.argv[1] == "ledger":
            end_the_waits(ending, threads, deadline)

        for thread in threads:
            thread.join(max(0, deadline - time.monotonic()))

        stuck = sum(thread.is_alive() for thread in threads)

        if stuck:
            print(f"{stuck} of 32 threads did not return")
            sys.stdout.flush()
            os._exit(3)

        if sys.argv[1] == "ledger":
            holder.rollback()

    print(sorted(Counter(outcomes).items()))
"""


@pytest.mark.parametrize(
    "kind, outcomes",
    [
        ("first", "[('LedgerError', 93), ('done', 3)]"),
        ("later", "[('ApplyError', 96)]"),
        ("ledger", "[('ApplyError at the lock', 96)]"),
    ],
)
def test_refusals_in_many_threads_of_one_driver_leave_no_thread_waiting(
    db,
    kind,
    outcomes,
):
    """32 threads share a driver with 8 connections, three times over. A
    connection that one thread gives back after a refusal goes to the next
    thread at once."""
    run(db, "CREATE CONSTRAINT foreign_taken_name IF NOT EXISTS FOR (n:Taken) REQUIRE n.name IS UNIQUE")

    try:
        result = subprocess.run(
            [sys.executable, "-c", REFUSALS_AT_ONCE, kind],
            capture_output=True,
            text=True,
            timeout=120,
        )
    finally:
        run(db, "DROP CONSTRAINT foreign_taken_name IF EXISTS")

    assert (result.returncode, result.stdout.strip()) == (0, outcomes), result.stderr
