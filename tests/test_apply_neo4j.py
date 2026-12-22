"""Apply against a real Neo4j (SPEC §7). The tests skip when no database
answers.

The oracle invariant is checked in the database: a database emptied and
loaded from one commit must equal a database brought there plan by plan,
compared with tests/support/graph_snapshot.snapshot(). The other tests cover
the ledger (a stale plan is refused, a plan with an error is refused before
anything is written), Ctrl-C, and data of other origin (a foreign property
survives, a foreign relationship stops the delete of its node, and one like a
planned edge is taken for it).

WARNING: these tests WIPE the configured database. Point .env at an empty
instance kept for them, such as the one the compose file provides.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from graphstage import (
    AddLabel,
    ApplyError,
    ApplyInterrupted,
    CompileError,
    CompileFailed,
    CreateNode,
    DeleteNode,
    EmitError,
    LedgerError,
    Plan,
    PlanUnappliable,
    RemoveLabel,
    SetProps,
    Snapshot,
    StalePlanError,
    apply_changeset,
    build_init_plan,
    build_plan,
    emit,
    materialize,
    order_state_ops,
    plan_from_json,
    plan_to_json,
)
from graphstage.__main__ import main
from graphstage.db import (
    CONSTRAINTS,
    UNIQUE,
    _change_schema,
    _create_constraint,
    _follows_an_error_of,
    _refuse_unmanaged_relationships,
    _transaction,
    apply_plan,
    cold_start,
    init_ledger,
)
from tests.support.compiler_harness import PARENT, mini_repo
from tests.support.fixture_repo import MAIN_LABELS
from tests.support.graph_snapshot import GraphSnapshot, _canon, _node_key, snapshot
from tests.support.neo4j_env import resolve_settings

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]


@pytest.fixture()
def db(neo4j_driver):
    """The driver, with the database wiped before and after each test."""

    def wipe():
        with neo4j_driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")

    wipe()
    yield neo4j_driver
    wipe()


def expected_db(snap: Snapshot, applied_ref: str) -> GraphSnapshot:
    """What the database must look like after applying `snap`: every managed
    node carries :_Staged and _key on top of its derived labels and file
    props, plus the (:_StagingMeta) ledger singleton."""

    def db_node(key: str):
        record = snap.nodes[key]

        return _node_key(
            [*record.labels, "_Staged"], {**record.props, "_key": key}
        )

    nodes = [db_node(key) for key in snap.nodes]
    nodes.append(_node_key(["_StagingMeta"], {"applied_ref": applied_ref, "singleton": True}))
    relationships = [
        (db_node(src), rel_type, _canon({}), db_node(dst))
        for (src, rel_type, dst) in snap.edges
    ]

    return GraphSnapshot(
        nodes=tuple(sorted(nodes, key=repr)),
        relationships=tuple(sorted(relationships, key=repr)),
    )


def sha(fx, label: str) -> str:
    return str(fx.commits[label])


# --- cold start ---------------------------------------------------------------


def test_cold_start_materializes_the_whole_tree(db, fixture_repo):
    """`gse apply --init <ref>`: materialize + emit-all onto a blank
    database, ledger stamped with the ref."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "D2"))
    expected = expected_db(
        materialize(fixture_repo.repo, fixture_repo.commits["D2"]), sha(fixture_repo, "D2")
    )
    assert snapshot(db) == expected


def test_cli_init_reports_what_it_wrote(db, fixture_repo):
    """A2 leaves bob's team unresolved. The driver fixture has loaded the
    database settings into the environment, so the command inherits them."""
    result = subprocess.run(
        [
            sys.executable, "-m", "graphstage",
            "apply", "--init", sha(fixture_repo, "A2"),
            "--repo", str(fixture_repo.path),
        ],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "Pending obligations (visible, not applied):",
        "  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]",
        f"ledger initialized at {sha(fixture_repo, 'A2')[:7]}; cold start applied: "
        "3 node(s), 1 edge(s)",
    ]
    assert snapshot(db) == expected_db(
        materialize(fixture_repo.repo, sha(fixture_repo, "A2")), sha(fixture_repo, "A2")
    )


def test_init_refuses_a_second_ledger(db, fixture_repo):
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A1"))

    with pytest.raises(LedgerError):
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A1"))


def test_init_refuses_a_tree_that_does_not_compile(db, fixture_repo):
    """B4-DUP holds two files with one key. The tree is compiled before the
    database is touched, so nothing is written."""
    with pytest.raises(CompileFailed):
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "B4-DUP"))

    assert snapshot(db).is_empty


# --- the database-level oracle ------------------------------------------------


def test_incremental_applies_match_wipe_and_rebuild_in_the_database(
    db,
    fixture_repo,
):
    """The heart of the original red suite, now at M7: cold-start at A0, then
    apply every per-commit plan through D2; after every commit the live graph
    equals the wipe-and-rebuild of that commit's tree."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))

    for label in MAIN_LABELS[: MAIN_LABELS.index("D2") + 1]:
        if PARENT[label] is None:
            continue

        plan = build_plan(repo, sha(fixture_repo, PARENT[label]), sha(fixture_repo, label))
        apply_plan(db, plan)
        expected = expected_db(materialize(repo, fixture_repo.commits[label]), sha(fixture_repo, label))
        assert snapshot(db) == expected, label


# --- ledger discipline (SPEC §7) ----------------------------------------------


def test_stale_plan_physically_cannot_fire(db, fixture_repo):
    """The CAS: a plan whose from_ref no longer matches the ledger aborts the
    whole transaction — graph and ledger both unmoved."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    plan = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    apply_plan(db, plan)
    after_first = snapshot(db)

    with pytest.raises(StalePlanError) as stale:
        apply_plan(db, plan)  # the ledger has moved to A1; this plan is stale

    assert snapshot(db) == after_first
    assert f"re-plan from {sha(fixture_repo, 'A1')}" in str(stale.value)


def test_init_refuses_managed_nodes_left_without_a_ledger(db, fixture_repo):
    """A cold start deletes nothing. Run over the remains of an earlier
    graph, it would leave every node the commit does not produce."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A3"))

    with db.session() as session:
        session.run("MATCH (m:_StagingMeta) DELETE m").consume()

    before = snapshot(db)

    with pytest.raises(LedgerError) as refused:
        init_ledger(db, repo, sha(fixture_repo, "A1"))

    left = len(materialize(repo, sha(fixture_repo, "A3")).nodes)

    assert f"no ledger and {left} managed (:_Staged) node(s)" in str(refused.value)
    assert snapshot(db) == before


def test_two_cold_starts_at_once_leave_one_ledger(db, fixture_repo):
    """The first cold start has created its ledger and not yet committed.
    The second cannot see that node, so only the database can stop it."""
    repo = fixture_repo.repo
    outcome: list[BaseException | None] = []

    def second_init() -> None:
        try:
            init_ledger(db, repo, sha(fixture_repo, "A1"))
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    waiting = threading.Thread(target=second_init)

    with db.session() as session:
        for name in CONSTRAINTS:
            _create_constraint(session, name)

        with session.begin_transaction() as first:
            first.run(
                "CREATE (m:_StagingMeta {singleton: true, applied_ref: $ref})",
                ref=sha(fixture_repo, "A0"),
            ).consume()
            waiting.start()
            time.sleep(1.5)  # long enough for the second init to reach its CREATE
            first.commit()

    waiting.join(timeout=30)

    assert [type(result) for result in outcome] == [LedgerError]
    assert snapshot(db) == expected_db(Snapshot.empty(), sha(fixture_repo, "A0"))


def test_a_plan_for_a_database_with_no_ledger_says_to_init(db, fixture_repo):
    plan = build_plan(fixture_repo.repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))

    with pytest.raises(LedgerError) as refused:
        apply_plan(db, plan)

    assert "no ledger; run `gse apply --init <ref>` first" in str(refused.value)
    assert snapshot(db) == GraphSnapshot(nodes=(), relationships=())


def test_two_ledger_nodes_are_reported_as_such(db, fixture_repo):
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))

    with db.session() as session:
        session.run("CREATE (:_StagingMeta {applied_ref: $ref})", ref=sha(fixture_repo, "A0")).consume()

    before = snapshot(db)

    with pytest.raises(LedgerError) as refused:
        apply_plan(db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1")))

    assert "has 2 (:_StagingMeta) ledger nodes" in str(refused.value)
    assert snapshot(db) == before


@pytest.mark.parametrize(
    "applied_ref, state",
    [
        (None, "has no applied_ref"),
        ("", "has no applied_ref"),
        ("main", "is at 'main', which is not a full commit id"),
        ("1234567", "is at '1234567', which is not a full commit id"),
        (1234567, "is at 1234567, which is not a full commit id"),
    ],
)
def test_a_ledger_at_no_full_commit_id_is_reported_as_such(
    db,
    fixture_repo,
    applied_ref,
    state,
):
    """No plan starts from such a ledger and no cold start replaces it, so the
    message has to give the repair."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))

    with db.session() as session:
        session.run("MATCH (m:_StagingMeta) SET m.applied_ref = $ref", ref=applied_ref).consume()

    before = snapshot(db)

    for attempt in (
        lambda: apply_plan(db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))),
        lambda: init_ledger(db, repo, sha(fixture_repo, "A0")),
    ):
        with pytest.raises(LedgerError) as refused:
            attempt()

        assert f"ledger {state}, so no plan can start from it" in str(refused.value)
        assert "set applied_ref to the full id of the commit" in str(refused.value)
        assert "or delete the graph and its ledger and load it again" in str(refused.value)

    assert snapshot(db) == before


@pytest.mark.parametrize("to_ref", [None, "", "main", "1" * 7])
def test_the_ledger_takes_no_ref_that_is_not_a_commit_id(
    db,
    fixture_repo,
    to_ref,
):
    """`gse plan` gives a commit by its full id, so no plan of its would start
    where such a ledger stands."""
    empty = snapshot(db)
    node = CreateNode("a", frozenset({"Thing"}), {})

    with pytest.raises(LedgerError, match="the ledger holds a full commit id"):
        cold_start(db, Plan(None, to_ref, [node]))

    assert snapshot(db) == empty

    started_at = sha(fixture_repo, "A0")
    init_ledger(db, fixture_repo.repo, started_at)
    before = snapshot(db)

    with pytest.raises(LedgerError, match="the ledger holds a full commit id"):
        apply_plan(db, Plan(started_at, to_ref, [node]))

    assert snapshot(db) == before


def test_an_apply_that_waited_for_the_ledger_sees_where_it_went(
    db,
    fixture_repo,
):
    """Two applies start from A0. While the first holds the ledger, the
    second waits. Once the first commits, the second must find the ledger
    moved, and leave the graph alone."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    second = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    outcome: list[BaseException | None] = []

    def apply_second() -> None:
        try:
            apply_plan(db, second)
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    waiting = threading.Thread(target=apply_second)

    with db.session() as session, session.begin_transaction() as first:
        first.run("MATCH (m:_StagingMeta) SET m._lock = true").consume()
        waiting.start()
        time.sleep(1.5)  # long enough for the second apply to reach the ledger
        first.run(
            "MATCH (m:_StagingMeta) SET m.applied_ref = $ref REMOVE m._lock",
            ref=sha(fixture_repo, "A3"),
        ).consume()
        first.commit()

    waiting.join(timeout=30)

    assert [type(result) for result in outcome] == [StalePlanError]
    assert snapshot(db) == expected_db(Snapshot.empty(), sha(fixture_repo, "A3"))


def test_unappliable_plan_is_refused_before_touching_the_database(
    db,
    fixture_repo,
):
    """`apply` refuses any plan containing a CompileError — the e2-block
    deletion never reaches the database."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "E2-BLOCK-1"))
    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"))

    with pytest.raises(PlanUnappliable):
        apply_plan(db, plan)

    assert snapshot(db) == before


# --- the foreign-data contract (SPEC §7) --------------------------------------


def test_foreign_props_are_preserved_and_ignored(db, fixture_repo):
    """Enrichment cohabitation: SetProps is `SET n += $set`, so properties
    the compiler never wrote survive updates untouched."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A3"))

    with db.session() as session:
        session.run("MATCH (n:_Staged {_key: 'alice'}) SET n.enriched_by = 'ml-pipeline'")

    apply_plan(db, build_plan(repo, sha(fixture_repo, "A3"), sha(fixture_repo, "A4")))

    with db.session() as session:
        row = session.run(
            "MATCH (n:_Staged {_key: 'alice'}) RETURN n.enriched_by AS foreign, n.name AS name"
        ).single()

    assert row["foreign"] == "ml-pipeline"
    assert row["name"] == "Alicia Nguyen"


def test_foreign_edges_block_managed_deletes_loudly(db, fixture_repo):
    """DeleteNode is plain DELETE, never DETACH: an edge the compiler doesn't
    know about makes the delete fail, the transaction roll back, and the
    ledger stay put — a free drift alarm, by design."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))

    with db.session() as session:
        session.run(
            "CREATE (f:Foreign {name: 'annotator'}) "
            "WITH f MATCH (t:_Staged {_key: 'analytics'}) CREATE (f)-[:ANNOTATES]->(t)"
        )

    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1"))

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan)

    assert "`- (analytics)` still has ANNOTATES" in str(refused.value)
    assert "rolled back" in str(refused.value)
    assert snapshot(db) == before  # rollback: graph AND ledger unmoved


def test_a_foreign_edge_like_a_planned_one_is_taken_for_it(db, fixture_repo):
    """Managed edges carry no mark. C4 points carol's `mentor` at bob and away
    from alicia. CreateEdge keeps the relationship another writer had made to
    bob, with its property, and DeleteEdge deletes both relationships to
    alicia."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "C3"))

    with db.session() as session:
        session.run(
            "MATCH (c:_Staged {_key: 'carol'}), (m:_Staged) WHERE m._key IN ['alicia', 'bob'] "
            "CREATE (c)-[:MENTOR {by: 'annotator'}]->(m)"
        ).consume()

    apply_plan(db, build_plan(repo, sha(fixture_repo, "C3"), sha(fixture_repo, "C4")))

    with db.session() as session:
        mentors = session.run(
            "MATCH (:_Staged {_key: 'carol'})-[r:MENTOR]->(m) RETURN m._key AS key, r.by AS by"
        ).values()

    assert mentors == [["bob", "annotator"]]


def test_a_statement_the_database_refuses_is_named_by_its_op(db, fixture_repo):
    """A constraint someone else put on the graph refuses one create. The
    error names the plan line, and nothing of the plan stays."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A1"))

    with db.session() as session:
        session.run("CREATE (:Person {name: 'Bob Okafor'})").consume()
        session.run(
            "CREATE CONSTRAINT foreign_person_name IF NOT EXISTS "
            "FOR (p:Person) REQUIRE p.name IS UNIQUE"
        ).consume()

    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2"))

    try:
        with pytest.raises(ApplyError) as refused:
            apply_plan(db, plan)
    finally:
        with db.session() as session:
            session.run("DROP CONSTRAINT foreign_person_name IF EXISTS").consume()

    assert "the database refused `+ (bob :Person) props: " in str(refused.value)
    assert "rolled back" in str(refused.value)
    assert snapshot(db) == before


@pytest.mark.parametrize("first_load", [False, True], ids=["apply", "cold"])
@pytest.mark.parametrize("raised", [ApplyError, KeyboardInterrupt])
def test_a_refused_statement_leaves_the_transaction_to_its_session(
    db,
    fixture_repo,
    monkeypatch,
    raised,
    first_load,
):
    """The driver's session has given the connection back by then, and
    another thread of the caller may hold it. With releases 6.4.0, 6.4.1,
    5.28.7 and 5.28.8 of the driver, closing the transaction reads from that
    connection (https://github.com/neo4j/neo4j-python-driver/issues/1388). A
    KeyboardInterrupt that arrives while the refusal is worded has the
    refusal as its context only."""
    import neo4j

    repo = fixture_repo.repo

    if not first_load:
        init_ledger(db, repo, sha(fixture_repo, "A1"))

    with db.session() as session:
        session.run("CREATE (:Person {name: 'Bob Okafor'})").consume()
        session.run(
            "CREATE CONSTRAINT foreign_person_name IF NOT EXISTS "
            "FOR (p:Person) REQUIRE p.name IS UNIQUE"
        ).consume()

    plan = build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2"))
    closed = []

    for name in ("__exit__", "close", "rollback"):
        monkeypatch.setattr(
            neo4j.Transaction,
            name,
            lambda tx, *args, name=name: closed.append(name),
        )

    def interrupted(op):
        raise KeyboardInterrupt

    if raised is KeyboardInterrupt:
        monkeypatch.setattr("graphstage.db.describe_op", interrupted)

    try:
        with pytest.raises(raised):
            if first_load:
                init_ledger(db, repo, sha(fixture_repo, "A2"))
            else:
                apply_plan(db, plan)
    finally:
        monkeypatch.undo()

        with db.session() as session:
            session.run("DROP CONSTRAINT foreign_person_name IF EXISTS").consume()

    assert closed == []


class KeptSession:
    """Stands in for a driver, and gives every call one session that stays
    open after the call."""

    def __init__(self, session):
        self.kept = session

    def session(self, database=None):
        return self

    def __enter__(self):
        return self.kept

    def __exit__(self, *raised):
        return False


def test_an_error_that_the_database_did_not_raise_is_rolled_back_at_once(
    db,
    fixture_repo,
):
    """The open transaction holds the write lock on the ledger. Here the
    session outlives each failed call, and the next call begins a transaction
    in it. One call is made in the caller's handler of a driver error."""
    from neo4j.exceptions import ServiceUnavailable

    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A1"))
    stale = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    plan = build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2"))

    def interrupted():
        raise KeyboardInterrupt

    with db.session() as session:
        caller = KeptSession(session)

        with pytest.raises(StalePlanError):
            apply_plan(caller, stale)

        with pytest.raises(StalePlanError):
            try:
                raise ServiceUnavailable("the first try lost its connection")
            except ServiceUnavailable:
                apply_plan(caller, stale)

        with pytest.raises(ApplyInterrupted):
            apply_plan(caller, plan, stopped=lambda: True)

        with pytest.raises(KeyboardInterrupt):
            apply_plan(caller, plan, stopped=interrupted)

        with pytest.raises(LedgerError):
            cold_start(caller, Plan(None, sha(fixture_repo, "A2"), []))

        with db.session() as other:
            open_now = other.run(
                "SHOW TRANSACTIONS YIELD currentQuery "
                "WHERE NOT coalesce(currentQuery, '') STARTS WITH 'SHOW' RETURN count(*) AS n"
            ).single()["n"]

        apply_plan(caller, plan)

    assert open_now == 0
    assert ledger_ref(db) == sha(fixture_repo, "A2")


def test_an_error_follows_a_driver_error_by_its_cause_or_its_context():
    """`raise ... from` gives an error its cause. An error raised in a
    handler without `from` has the context only."""
    from neo4j.exceptions import DriverError, Neo4jError

    kinds = (Neo4jError, DriverError)
    caused, in_handler = RuntimeError("cannot ask whether to stop"), KeyboardInterrupt()
    caused.__cause__ = Neo4jError()
    in_handler.__context__ = Neo4jError()

    assert _follows_an_error_of(Neo4jError(), kinds)
    assert _follows_an_error_of(caused, kinds)
    assert _follows_an_error_of(in_handler, kinds)
    assert not _follows_an_error_of(KeyboardInterrupt(), kinds)
    assert not _follows_an_error_of(caused, (KeyError,))


def test_the_walk_over_the_errors_ends_when_they_form_a_cycle():
    """`raise first from second` in a handler of `second`, which was raised
    from `first`, gives each error the other as its cause."""
    first, second = ValueError("first"), ValueError("second")
    first.__cause__, second.__cause__ = second, first
    answers = []
    walk = threading.Thread(
        target=lambda: answers.append(_follows_an_error_of(first, (KeyError,))),
        daemon=True,
    )
    walk.start()
    walk.join(5)

    assert answers == [False]


def test_the_walk_over_the_errors_goes_on_beside_the_error_of_the_caller():
    """An apply that is called in a handler of a driver error has that error
    as the context of its own errors. A refusal is the cause of the error
    that words it."""
    from neo4j.exceptions import DriverError, Neo4jError

    kinds = (Neo4jError, DriverError)
    handled = DriverError("the first try lost its connection")
    stale, worded = StalePlanError("stale"), ApplyError("refused")
    stale.__context__ = handled
    worded.__cause__, worded.__context__ = Neo4jError(), handled

    assert _follows_an_error_of(stale, kinds)
    assert not _follows_an_error_of(stale, kinds, handled)
    assert not _follows_an_error_of(handled, kinds, handled)
    assert _follows_an_error_of(worded, kinds, handled)

    worded.__cause__, worded.__context__ = handled, Neo4jError()

    assert _follows_an_error_of(worded, kinds, handled)


@pytest.mark.parametrize("failure", ["ServiceUnavailable", "ConstraintError"])
def test_the_error_of_a_failed_rollback_does_not_replace_the_first_error(
    failure,
):
    """The connection can be gone by the time of the rollback. After an
    interruption between a statement and its answer, the rollback reads the
    answer, which can be a refusal."""
    import neo4j.exceptions

    session = MagicMock()
    tx = session.begin_transaction.return_value
    tx.closed.return_value = False
    tx.rollback.side_effect = getattr(neo4j.exceptions, failure)("no rollback")

    with pytest.raises(StalePlanError):
        with _transaction(session):
            raise StalePlanError("the ledger is at another commit")

    assert tx.rollback.call_count == 1


def test_a_transaction_whose_generator_is_closed_is_left_to_the_driver():
    """An interruption between the error of the block and the end of the
    `with` statement leaves the generator at its `yield`, and Python closes
    it there. The error of the block can have been a refusal."""
    session = MagicMock()
    tx = session.begin_transaction.return_value
    tx.closed.return_value = False
    entered = _transaction(session)

    assert entered.__enter__() is tx

    entered.gen.close()

    assert tx.rollback.call_count == 0


def test_an_error_of_the_driver_leaves_the_transaction_to_its_session():
    """ServiceUnavailable is a DriverError and no Neo4jError."""
    from neo4j.exceptions import ServiceUnavailable

    session = MagicMock()
    tx = session.begin_transaction.return_value
    tx.closed.return_value = False

    with pytest.raises(ServiceUnavailable):
        with _transaction(session):
            raise ServiceUnavailable("the connection is gone")

    assert tx.rollback.call_count == 0


def test_a_refusal_in_the_callers_handler_of_a_driver_error_is_left_as_well():
    """A caller that applies again after a lost connection can do so in its
    handler of that error, which is then the context of the refusal."""
    from neo4j.exceptions import ClientError, ServiceUnavailable

    session = MagicMock()
    tx = session.begin_transaction.return_value
    tx.closed.return_value = False

    with pytest.raises(ApplyError):
        try:
            raise ServiceUnavailable("the first try lost its connection")
        except ServiceUnavailable:
            with _transaction(session):
                try:
                    raise ClientError("a constraint refuses the statement")
                except ClientError as exc:
                    raise ApplyError("the database refused an op") from exc

    assert tx.rollback.call_count == 0


"""
Run in a process of its own, which is ended if a thread stays stuck. Argument
1 is "cold" for first loads of an empty database, "apply" for a plan with an
op that a constraint of other origin refuses, or "ledger" for applies that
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

from graphstage import ApplyError, CreateNode, LedgerError, Plan
from graphstage.db import apply_plan, cold_start, resolve_settings

settings = resolve_settings()
auth = (settings.user, settings.password)
first = Plan(None, "a" * 40, [CreateNode("a", frozenset({"Thing"}), {"name": "a"})])
refused = Plan("a" * 40, "b" * 40, [CreateNode("b", frozenset({"Taken"}), {"name": "a"})])
outcomes = []


def load(driver, start):
    start.wait()

    try:
        if sys.argv[1] == "cold":
            cold_start(driver, first)
        else:
            apply_plan(driver, refused)

        outcomes.append("done")
    except (ApplyError, LedgerError) as exc:
        step = " at the lock" if "the lock on the ledger" in str(exc) else ""
        outcomes.append(type(exc).__name__ + step)


def end_the_waits(session, threads, deadline):
    while time.monotonic() < deadline and any(thread.is_alive() for thread in threads):
        waiting = session.run(
            "SHOW TRANSACTIONS YIELD transactionId, currentQuery "
            "WHERE currentQuery STARTS WITH 'MATCH (m:_StagingMeta) SET m._lock = true WITH m' "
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

        if sys.argv[1] != "cold":
            cold_start(driver, first)

        if sys.argv[1] == "apply":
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

        stuck = sum(
            thread.is_alive()
            for thread in threads
        )

        if stuck:
            print(f"{stuck} of 32 threads did not return")
            sys.stdout.flush()
            os._exit(3)

        if sys.argv[1] == "ledger":
            holder.rollback()

    print(sorted(Counter(outcomes).items()))
"""


@pytest.mark.parametrize(
    ("kind", "outcomes"),
    [
        ("cold", "[('LedgerError', 93), ('done', 3)]"),
        ("apply", "[('ApplyError', 96)]"),
        ("ledger", "[('ApplyError at the lock', 96)]"),
    ],
    ids=["cold", "apply", "ledger"],
)
def test_refusals_in_many_threads_of_one_driver_leave_no_thread_waiting(
    db,
    kind,
    outcomes,
):
    """32 threads share a driver with 8 connections, three times over. A
    connection that one thread gives back after a refusal goes to the next
    thread at once. The refusal is of an op of the plan, of a second ledger,
    or of the lock on the ledger."""
    taken = "CONSTRAINT foreign_taken_name IF EXISTS"

    with db.session() as session:
        session.run(
            "CREATE CONSTRAINT foreign_taken_name IF NOT EXISTS "
            "FOR (n:Taken) REQUIRE n.name IS UNIQUE"
        ).consume()

    try:
        result = subprocess.run(
            [sys.executable, "-c", REFUSALS_AT_ONCE, kind],
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parents[1],
            timeout=120,
        )
    finally:
        with db.session() as session:
            session.run(f"DROP {taken}").consume()

    assert (result.returncode, result.stdout.strip()) == (0, outcomes), result.stderr


# --- property types reach the database ----------------------------------------

THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_a_type_change_reaches_the_database(db, tmp_path):
    """`flag: true` becomes `flag: 1` and `count: 2` becomes `count: 2.0`.
    Python compares each pair equal; Neo4j stores a boolean, an integer and a
    float as different values, and the plan must move the stored ones."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": "id: a\nflag: true\ncount: 2\n",
    }
    child = parent | {"things/a.yaml": "id: a\nflag: 1\ncount: 2.0\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    init_ledger(db, repo, str(old))
    apply_plan(db, build_plan(repo, str(old), str(new)))

    assert snapshot(db) == expected_db(materialize(repo, new), str(new))

    with db.session() as session:
        row = session.run("MATCH (n:_Staged {_key: 'a'}) RETURN n.flag AS flag, n.count AS count").single()

    assert type(row["flag"]) is int and type(row["count"]) is float


@pytest.mark.parametrize(
    "value",
    [["x", "y"], [1, 2], [0.5, -0.0], [True, False], [], 2**63 - 1, -0.0, "", "a\x00b"],
    ids=repr,
)
def test_a_value_that_a_plan_may_hold_is_stored_as_it_is(db, value):
    """Through a plan file, into a created node and into an updated one."""
    thing = frozenset({"Thing"})
    plans = [
        Plan(None, "1" * 40, [CreateNode("a", thing, {"v": value}), CreateNode("b", thing, {"v": 0})]),
        Plan("1" * 40, "2" * 40, [SetProps("b", {"v": value}, ())]),
    ]
    start, update = (
        plan_from_json(plan_to_json(plan))
        for plan in plans
    )

    cold_start(db, start)
    apply_plan(db, update)

    with db.session() as session:
        stored = session.run("MATCH (n:_Staged) RETURN collect(n.v) AS stored").single()["stored"]

    assert list(map(repr, stored)) == [repr(value)] * 2


@pytest.mark.parametrize("old, new", [(0.0, -0.0), (-0.0, 0.0)])
def test_a_change_of_sign_on_a_zero_reaches_the_database(
    db,
    old,
    new,
    request,
):
    """Neo4j 2026.11 keeps the sign of the stored zero (SPEC §6), so on a
    release after Neo4j 5 the test is an expected failure."""
    with db.session() as session:
        kernel = session.run(
            "CALL dbms.components() YIELD name, versions "
            "WHERE name = 'Neo4j Kernel' RETURN versions[0] AS version"
        ).single()["version"]

    if not kernel.startswith("5."):
        request.applymarker(pytest.mark.xfail(reason=f"Neo4j {kernel} keeps the sign of a stored zero"))

    cold_start(db, Plan(None, "1" * 40, [CreateNode("a", frozenset({"Thing"}), {"v": old})]))
    apply_plan(db, Plan("1" * 40, "2" * 40, [SetProps("a", {"v": new}, ())]))

    with db.session() as session:
        stored = session.run("MATCH (n:_Staged) RETURN n.v AS v").single()["v"]

    assert repr(stored) == repr(new)


@pytest.mark.parametrize(
    "op",
    [SetProps("a", {}, ("_key",)), SetProps("a", {"_key": "b"}, ()), RemoveLabel("a", "_Staged")],
    ids=repr,
)
def test_an_op_that_would_unmanage_a_node_stops_the_apply(db, op):
    cold_start(db, Plan(None, "1" * 40, [CreateNode("a", frozenset({"Thing"}), {"v": 1})]))
    before = snapshot(db)

    with pytest.raises(EmitError, match="is reserved for graphstage"):
        apply_plan(db, Plan("1" * 40, "2" * 40, [CreateNode("c", frozenset(), {}), op]))

    assert snapshot(db) == before


def test_a_node_deleted_and_created_again_in_one_changeset_stops_the_apply(db):
    """The phases would write the new node over the old one and then delete
    it."""
    cold_start(db, Plan(None, "1" * 40, [CreateNode("a", frozenset({"Thing"}), {"v": 1})]))
    before = snapshot(db)
    joined = [DeleteNode("a"), CreateNode("a", frozenset({"Thing"}), {"v": 2})]

    with pytest.raises(EmitError, match="holds CreateNode and DeleteNode for the key 'a'"):
        apply_plan(db, Plan("1" * 40, "2" * 40, joined))

    assert snapshot(db) == before


def test_a_node_is_updated_after_its_create_and_before_its_delete(db):
    """The joined changesets of two ranges can create a node and update it,
    or update a node and delete it. The phases run them in that order,
    whatever order the list has."""
    created = [
        CreateNode("a", frozenset({"Thing", "Old"}), {"v": 1}),
        SetProps("a", {"v": 2}, ()),
        AddLabel("a", "New"),
        RemoveLabel("a", "Old"),
    ]
    deleted = [SetProps("a", {}, ("v",)), AddLabel("a", "Old"), DeleteNode("a")]

    cold_start(db, Plan(None, "1" * 40, created[::-1]))

    assert snapshot(db) == expected_db(apply_changeset(Snapshot.empty(), created), "1" * 40)

    apply_plan(db, Plan("1" * 40, "2" * 40, deleted[::-1]))

    assert snapshot(db) == expected_db(Snapshot.empty(), "2" * 40)


def test_two_updates_of_one_node_that_share_no_property_both_land(db):
    """The two updates of `a` are listed in one order and those of `b` in the
    other."""
    start = [
        CreateNode(key, frozenset({"Thing"}), {"v": 1, "w": 1, "x": 0.0, "y": 1, "z": 1})
        for key in ("a", "b")
    ]
    updates = [
        SetProps("a", {"v": 0.0}, ("w",)),
        SetProps("a", {"x": -0.0}, ("y",)),
        SetProps("b", {"x": -0.0}, ("y",)),
        SetProps("b", {"v": 0.0}, ("w",)),
    ]

    cold_start(db, Plan(None, "1" * 40, start))
    apply_plan(db, Plan("1" * 40, "2" * 40, updates))

    after = apply_changeset(apply_changeset(Snapshot.empty(), start), updates)

    assert after.nodes["a"].props == after.nodes["b"].props == {"v": 0.0, "x": -0.0, "z": 1}
    assert snapshot(db) == expected_db(after, "2" * 40)


@pytest.mark.parametrize(
    "field",
    [
        "full name",
        "caf\\u00e9",
        "c:\\users",
        "zz\\u0060 WITH n MATCH (m) SET m.pwned = true //",
    ],
)
def test_removing_a_field_removes_that_property_and_nothing_else(
    db,
    tmp_path,
    field,
):
    """Neo4j replaces `\\uXXXX` escapes in the query text before parsing it.
    Written into the text, the second name removed nothing, the third made
    the statement fail, and the fourth ran its tail as Cypher against every
    node."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": json.dumps({"id": "a", field: "x"}),
        "things/bystander.yaml": "id: bystander\n",
    }
    child = parent | {"things/a.yaml": "id: a\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    init_ledger(db, repo, str(old))
    apply_plan(db, build_plan(repo, str(old), str(new)))

    assert snapshot(db) == expected_db(materialize(repo, new), str(new))


# --- stopping an apply --------------------------------------------------------

ROLLED_BACK_LINE = (
    "error: interrupted before the commit; the transaction was rolled back, "
    "so the graph and the ledger are unchanged"
)
QUIT_LINE = (
    "error: interrupted twice: quit without waiting for the database, which rolls "
    "back the transaction unless its commit had already begun"
)

needs_signals = pytest.mark.skipif(
    sys.platform == "win32", reason="sends SIGINT to a child process"
)


def growth_plan(from_ref: str, nodes: int) -> Plan:
    """A plan that creates `nodes` nodes and moves the ledger off `from_ref`."""
    ops = [
        CreateNode(f"n{number:05}", {"Thing"}, {"id": f"n{number:05}"})
        for number in range(nodes)
    ]

    return Plan(from_ref, "f" * 40, ops)


def start_apply(plan_file: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "graphstage", "apply", str(plan_file)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )


def wait_until_running(
    driver,
    query_start: str,
    child: subprocess.Popen,
) -> None:
    """Return once the server is running a query that starts with the given
    text, which is how a test knows where a child `gse apply` has got to."""
    deadline = time.monotonic() + 30

    while time.monotonic() < deadline and child.poll() is None:
        with driver.session() as session:
            running = session.run(
                "SHOW TRANSACTIONS YIELD currentQuery "
                "WHERE currentQuery STARTS WITH $start RETURN count(*) AS n",
                start=query_start,
            ).single()["n"]

        if running:
            return

        time.sleep(0.01)

    child.kill()
    pytest.fail(f"gse apply never ran {query_start!r}: {child.communicate()}")


def test_an_apply_asked_to_stop_rolls_back(db, fixture_repo):
    """`stopped` is asked between statements. Once it says yes the
    transaction is rolled back, and the ledger with it."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    answers = iter([False, False, True])

    with pytest.raises(ApplyInterrupted, match="rolled back"):
        apply_plan(db, growth_plan(sha(fixture_repo, "A0"), 5), stopped=lambda: next(answers))

    assert snapshot(db) == before


def test_an_apply_is_asked_once_more_before_it_commits(db, fixture_repo):
    """A plan with no statements still asks, so a stop that arrived while the
    apply waited for the ledger takes effect."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)

    with pytest.raises(ApplyInterrupted):
        apply_plan(db, growth_plan(sha(fixture_repo, "A0"), 0), stopped=lambda: True)

    assert snapshot(db) == before


def test_an_apply_never_told_to_stop_commits(db, fixture_repo):
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    plan = growth_plan(sha(fixture_repo, "A0"), 3)
    asked = []

    apply_plan(db, plan, stopped=lambda: bool(asked.append("asked")))

    assert len(asked) == len(emit(order_state_ops(plan.changeset))) + 1
    assert ledger_ref(db) == plan.to_ref


def test_an_apply_is_asked_before_it_looks_at_the_nodes_it_deletes(
    db,
    fixture_repo,
):
    """The look for unmanaged relationships is a query of its own, so
    `stopped` is asked ahead of it as ahead of any statement."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    grown = growth_plan(sha(fixture_repo, "A0"), 2)
    apply_plan(db, grown)
    shrink = Plan(grown.to_ref, "e" * 40, [
        DeleteNode(op.key)
        for op in grown.changeset
    ])
    asked = []

    apply_plan(db, shrink, stopped=lambda: bool(asked.append("asked")))

    assert len(asked) == len(emit(order_state_ops(shrink.changeset))) + 2
    assert ledger_ref(db) == shrink.to_ref


def ledger_ref(driver) -> str:
    with driver.session() as session:
        return session.run("MATCH (m:_StagingMeta) RETURN m.applied_ref AS ref").single()["ref"]


def test_a_cold_start_asked_to_stop_leaves_no_ledger(db, fixture_repo):
    with pytest.raises(ApplyInterrupted):
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A3"), stopped=lambda: True)

    assert snapshot(db).is_empty


def test_cold_start_takes_only_a_cold_start_plan(db, fixture_repo):
    repo = fixture_repo.repo
    incremental = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))

    with pytest.raises(LedgerError, match="no from_ref"):
        cold_start(db, incremental)

    assert snapshot(db).is_empty


def test_cli_apply_stops_between_statements_on_ctrl_c(
    db,
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
):
    """Ctrl-C arrives while the third op is on its way to the database. The
    command rolls back at the next statement and exits the way a shell
    reports an interrupted command."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(plan_to_json(growth_plan(sha(fixture_repo, "A0"), 5)), encoding="utf-8")
    emit_module = sys.modules["graphstage.emit"]
    emit_op = emit_module.emit_op
    emitted = []

    def emit_op_under_ctrl_c(op):
        emitted.append(op)

        if len(emitted) == 3:
            signal.raise_signal(signal.SIGINT)

        return emit_op(op)

    monkeypatch.setattr(emit_module, "emit_op", emit_op_under_ctrl_c)
    handler = signal.getsignal(signal.SIGINT)

    try:
        status = main(["apply", str(plan_file)])
    except KeyboardInterrupt:
        pytest.fail("Ctrl-C reached the driver as a KeyboardInterrupt")

    printed = capsys.readouterr()

    assert status == 130
    assert printed.err.splitlines() == [ROLLED_BACK_LINE]
    assert printed.out == ""
    assert len(emitted) == 3
    assert signal.getsignal(signal.SIGINT) is handler
    assert snapshot(db) == before


@needs_signals
def test_cli_apply_interrupted_part_way_changes_nothing(
    db,
    fixture_repo,
    tmp_path,
):
    """A real SIGINT, sent once the first node statements are running."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        plan_to_json(growth_plan(sha(fixture_repo, "A0"), 10_000)), encoding="utf-8"
    )

    child = start_apply(plan_file)
    wait_until_running(db, "MERGE (n:_Staged", child)
    child.send_signal(signal.SIGINT)
    out, err = child.communicate(timeout=60)

    assert child.returncode == 130, err
    assert err.splitlines() == [ROLLED_BACK_LINE]
    assert out == ""
    assert snapshot(db) == before


@needs_signals
def test_cli_apply_waiting_for_the_ledger_quits_on_a_second_ctrl_c(
    db,
    fixture_repo,
    tmp_path,
):
    """Behind another apply's ledger lock no statement returns, so the first
    Ctrl-C has nowhere to take effect. The second ends the process, and the
    server drops the transaction with the connection."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    plan = growth_plan(sha(fixture_repo, "A0"), 3)
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(plan_to_json(plan), encoding="utf-8")

    with db.session() as session, session.begin_transaction() as holder:
        holder.run("MATCH (m:_StagingMeta) SET m._lock = true").consume()
        child = start_apply(plan_file)
        wait_until_running(db, "MATCH (m:_StagingMeta) SET m._lock = true WITH m", child)

        child.send_signal(signal.SIGINT)
        time.sleep(1.0)
        still_waiting = child.poll() is None

        child.send_signal(signal.SIGINT)
        out, err = child.communicate(timeout=30)
        holder.rollback()

    assert still_waiting
    assert child.returncode == 130, err
    assert err.splitlines() == [QUIT_LINE]
    assert out == ""
    assert snapshot(db) == before

    apply_plan(db, plan)  # the ledger is free again

    assert ledger_ref(db) == plan.to_ref


# --- what a cold start sets up and refuses ------------------------------------


@pytest.fixture()
def new_db(db):
    """The database as a new one is: no nodes and none of our constraints.
    The wipe between tests removes nodes and leaves constraints behind."""
    with db.session() as session:
        for name in CONSTRAINTS:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()
            session.run(f"DROP INDEX {name} IF EXISTS").consume()

    return db


# --- what a cold start sets up ---------------------------------------------------


def test_a_cold_start_creates_both_constraints(new_db, fixture_repo):
    """Managed nodes are unique by `_key`, which is also the index every
    statement finds its node through, and the ledger is one node."""
    import neo4j

    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))
    same_type = {"NODE_PROPERTY_UNIQUENESS": "UNIQUENESS"}  # as Neo4j 2026 calls it

    with new_db.session() as session:
        found = {
            (
                row["name"],
                same_type.get(row["type"], row["type"]),
                tuple(row["labelsOrTypes"]),
                tuple(row["properties"]),
            )
            for row in session.run("SHOW CONSTRAINTS YIELD name, type, labelsOrTypes, properties")
        }

        with pytest.raises(neo4j.exceptions.ConstraintError):
            session.run("CREATE (:_Staged {_key: 'alice'})").consume()

        with pytest.raises(neo4j.exceptions.ConstraintError):
            session.run("CREATE (:_StagingMeta {singleton: true, applied_ref: 'second'})").consume()

    assert found >= {
        ("graphstage_staged_key", "UNIQUENESS", ("_Staged",), ("_key",)),
        ("graphstage_one_ledger", "UNIQUENESS", ("_StagingMeta",), ("singleton",)),
    }


def test_the_constraints_are_created_outside_a_transaction_function(
    new_db,
    fixture_repo,
    monkeypatch,
):
    """With releases 6.4.0, 6.4.1, 5.28.7 and 5.28.8 of the driver, a statement
    that is refused inside one can leave another thread of the caller waiting
    for good (https://github.com/neo4j/neo4j-python-driver/issues/1388)."""
    import neo4j

    monkeypatch.delattr(neo4j.Session, "execute_write")
    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

    assert constraints(new_db) >= set(CONSTRAINTS)


def test_a_schema_statement_is_sent_again_after_a_deadlock_only(monkeypatch):
    """Neo4j ends one of two sessions that wait for each other."""
    from neo4j.exceptions import ClientError, TransientError

    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    session = MagicMock()
    session.run.side_effect = [TransientError(), TransientError(), MagicMock()]
    _change_schema(session, "DROP INDEX things IF EXISTS")

    assert session.run.call_count == 3

    session.run.side_effect = ClientError()

    with pytest.raises(ClientError):
        _change_schema(session, "DROP INDEX things IF EXISTS")

    assert session.run.call_count == 4


def test_the_first_load_of_a_server_logs_no_warning(
    new_db,
    fixture_repo,
    monkeypatch,
    caplog,
):
    """A server warns of a property that it has never stored. This one has
    stored `applied_ref`, so the load writes another name."""
    import neo4j

    run = neo4j.Transaction.run
    unknown = f"ref_{uuid.uuid4().hex}"

    def run_with_the_other_name(tx, query, *args):
        return run(tx, query.replace("applied_ref", unknown), *args)

    monkeypatch.setattr(neo4j.Transaction, "run", run_with_the_other_name)
    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

    with new_db.session() as session:
        ledger = session.run("MATCH (m:_StagingMeta) RETURN properties(m) AS held").single()["held"]

    assert ledger == {"singleton": True, unknown: sha(fixture_repo, "A1")}
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("neo4j")
    ] == []


@pytest.mark.parametrize(
    "name, place",
    [
        ("graphstage_staged_key", "(n:_Staged) ON (n._key)"),
        ("graphstage_one_ledger", "(m:_StagingMeta) ON (m.singleton)"),
    ],
)
def test_a_first_load_replaces_the_index_of_an_interrupted_one(
    new_db,
    fixture_repo,
    name,
    place,
):
    """Neo4j builds the index of a constraint first, and can keep it when the
    client goes away. It refuses the constraint while that index is there."""
    with new_db.session() as session:
        session.run(f"CREATE INDEX {name} FOR {place}").consume()

    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

    assert constraints(new_db) >= set(CONSTRAINTS)


def test_a_first_load_leaves_an_index_that_another_load_has_replaced(
    new_db,
    fixture_repo,
    monkeypatch,
):
    """The other load is faster by one statement. Neo4j refuses to drop the
    index of a constraint."""
    import neo4j

    name = "graphstage_staged_key"
    run = neo4j.Session.run
    replaced = []

    with new_db.session() as session:
        session.run(f"CREATE INDEX {name} FOR (n:_Staged) ON (n._key)").consume()

    def run_after_the_other_load(session, query, *args):
        if query.startswith("DROP INDEX"):
            with new_db.session() as other:
                run(other, query).consume()
                run(other, f"CREATE CONSTRAINT {name} {CONSTRAINTS[name]}").consume()

            replaced.append(name)

        return run(session, query, *args)

    monkeypatch.setattr(neo4j.Session, "run", run_after_the_other_load)
    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

    assert replaced == [name]
    assert constraints(new_db) >= set(CONSTRAINTS)


@pytest.mark.parametrize("constrained", [True, False])
def test_a_first_load_goes_on_when_the_index_changes_before_it_reads_it(
    new_db,
    fixture_repo,
    monkeypatch,
    constrained,
):
    """Another load drops the index of an interrupted one, and with
    `constrained` creates the constraint too, before this load reads the
    index."""
    import neo4j

    name = "graphstage_staged_key"
    run = neo4j.Session.run
    sent = []

    with new_db.session() as session:
        session.run(f"CREATE INDEX {name} FOR (n:_Staged) ON (n._key)").consume()

    def run_after_the_other_load(session, query, *args):
        if query.startswith("SHOW INDEXES"):
            with new_db.session() as other:
                run(other, f"DROP INDEX {name}").consume()

                if constrained:
                    run(other, f"CREATE CONSTRAINT {name} {CONSTRAINTS[name]}").consume()

        sent.append(query.split()[0])

        return run(session, query, *args)

    monkeypatch.setattr(neo4j.Session, "run", run_after_the_other_load)
    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

    assert sent[:3] == ["CREATE", "SHOW", "CREATE"]
    assert "DROP" not in sent
    assert constraints(new_db) >= set(CONSTRAINTS)


@pytest.mark.parametrize(
    "answer",
    ["no rows", "an error"],
)
def test_a_first_load_keeps_an_index_that_it_cannot_read(
    new_db,
    fixture_repo,
    monkeypatch,
    answer,
):
    """The database shows this user no index, or refuses the question. The
    load ends with the refusal of the constraint, which names the index."""
    import neo4j
    from neo4j.exceptions import ClientError

    name = "graphstage_staged_key"
    run = neo4j.Session.run

    with new_db.session() as session:
        session.run(f"CREATE INDEX {name} FOR (n:_Staged) ON (n._key)").consume()

    held = index_called(new_db, name)

    def run_without_the_right_to_read(session, query, *args):
        if not query.startswith("SHOW INDEXES"):
            return run(session, query, *args)

        if answer == "an error":
            raise ClientError("this user may not read the indexes")

        return run(session, query, {"name": "hidden"})

    monkeypatch.setattr(neo4j.Session, "run", run_without_the_right_to_read)

    try:
        with pytest.raises(ClientError) as refused:
            init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

        monkeypatch.undo()

        assert refused.value.code == "Neo.ClientError.Schema.IndexWithNameAlreadyExists"
        assert index_called(new_db, name) == held
        assert snapshot(new_db).is_empty
    finally:
        monkeypatch.undo()

        with new_db.session() as session:
            session.run(f"DROP INDEX {name} IF EXISTS").consume()


OTHER_INDEXES = [
    ("graphstage_staged_key", "INDEX {} FOR (p:Person) ON (p.name)"),
    ("graphstage_staged_key", "INDEX {} FOR (n:Other) ON (n._key)"),
    ("graphstage_staged_key", "INDEX {} FOR (n:_Staged) ON (n.id)"),
    ("graphstage_staged_key", "INDEX {} FOR (n:_Staged) ON (n._key, n.id)"),
    ("graphstage_staged_key", "TEXT INDEX {} FOR (n:_Staged) ON (n._key)"),
    ("graphstage_staged_key", "FULLTEXT INDEX {} FOR (n:_Staged) ON EACH [n._key]"),
    ("graphstage_staged_key", "INDEX {} FOR ()-[r:_Staged]-() ON (r._key)"),
    ("graphstage_one_ledger", "INDEX {} FOR (m:_StagingMeta) ON (m.applied_ref)"),
]


@pytest.mark.parametrize("name, index", OTHER_INDEXES)
def test_a_first_load_keeps_another_index_that_has_the_name_of_a_constraint(
    new_db,
    fixture_repo,
    name,
    index,
):
    """An interrupted load leaves a RANGE index on the nodes of the
    constraint's label, over its one property, and each of these differs
    from it. Neo4j refuses the constraint while the index is there, and the
    load ends with that refusal before it writes."""
    from neo4j.exceptions import ClientError

    with new_db.session() as session:
        session.run("CREATE " + index.format(name)).consume()

    held = index_called(new_db, name)

    try:
        with pytest.raises(ClientError) as refused:
            init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

        assert refused.value.code == "Neo.ClientError.Schema.IndexWithNameAlreadyExists"
        assert name in refused.value.message
        assert index_called(new_db, name) == held
        assert name not in constraints(new_db)
        assert snapshot(new_db).is_empty
    finally:
        with new_db.session() as session:
            session.run(f"DROP INDEX {name} IF EXISTS").consume()


def test_cli_init_names_another_index_that_has_the_name_of_a_constraint(
    new_db,
    fixture_repo,
    capsys,
):
    name = "graphstage_staged_key"

    with new_db.session() as session:
        session.run(f"CREATE TEXT INDEX {name} FOR (p:Person) ON (p.name)").consume()

    held = index_called(new_db, name)

    try:
        status = main(["apply", "--init", sha(fixture_repo, "A1"), "--repo", str(fixture_repo.path)])
        printed = capsys.readouterr()
        (line,) = printed.err.splitlines()

        assert status == 2
        assert line.startswith("error: database at ")
        assert "IndexWithNameAlreadyExists" in line and f"'{name}'" in line
        assert printed.out == ""
        assert index_called(new_db, name) == held
        assert snapshot(new_db).is_empty
    finally:
        with new_db.session() as session:
            session.run(f"DROP INDEX {name} IF EXISTS").consume()


OTHER_CONSTRAINTS = [
    ("graphstage_staged_key", "FOR (p:Person) REQUIRE p.name IS UNIQUE"),
    ("graphstage_staged_key", "FOR (n:Other) REQUIRE n._key IS UNIQUE"),
    ("graphstage_staged_key", "FOR (n:_Staged) REQUIRE n.id IS UNIQUE"),
    ("graphstage_staged_key", "FOR (n:_Staged) REQUIRE (n._key, n.id) IS UNIQUE"),
    ("graphstage_staged_key", "FOR ()-[r:_Staged]-() REQUIRE r._key IS UNIQUE"),
    ("graphstage_one_ledger", "FOR (m:Other) REQUIRE m.singleton IS UNIQUE"),
    ("graphstage_one_ledger", "FOR (m:_StagingMeta) REQUIRE m.applied_ref IS UNIQUE"),
    ("graphstage_one_ledger", "FOR (n:_Staged) REQUIRE n._key IS UNIQUE"),
]


@pytest.mark.parametrize("name, constraint", OTHER_CONSTRAINTS)
def test_a_first_load_stops_at_another_constraint_that_has_the_name_of_its_own(
    new_db,
    fixture_repo,
    name,
    constraint,
):
    """`CREATE CONSTRAINT ... IF NOT EXISTS` goes by the name, so Neo4j keeps
    a constraint on another label, on another property, on two properties or
    on relationships, and reports no error. The load reads the constraint
    back and ends before it writes. A release of Neo4j that refuses a
    uniqueness constraint on relationships, as 5.1 and 5.3 do, skips that
    case."""
    from neo4j.exceptions import Neo4jError

    with new_db.session() as session:
        try:
            session.run(f"CREATE CONSTRAINT {name} {constraint}").consume()
        except Neo4jError:
            if "-[" not in constraint:
                raise

            pytest.skip("this release of Neo4j has no uniqueness constraints on relationships")

    held = constraint_called(new_db, name)
    label, key = UNIQUE[name]

    try:
        with pytest.raises(LedgerError) as refused:
            init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))

        assert str(refused.value) == (
            f"this database has another constraint under the name {name}: "
            f"{held['createStatement']}; graphstage needs the name for the uniqueness of {key} "
            f"on the nodes labelled {label}, so drop that constraint with "
            f"`DROP CONSTRAINT {name}`, and create it again under another name if something "
            "uses it"
        )
        assert constraint_called(new_db, name) == held
        assert snapshot(new_db).is_empty
    finally:
        with new_db.session() as session:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()


def test_cli_init_names_another_constraint_that_has_the_name_of_its_own(
    new_db,
    fixture_repo,
    capsys,
):
    name = "graphstage_staged_key"

    with new_db.session() as session:
        session.run(f"CREATE CONSTRAINT {name} FOR (p:Person) REQUIRE p.name IS UNIQUE").consume()

    try:
        status = main(["apply", "--init", sha(fixture_repo, "A1"), "--repo", str(fixture_repo.path)])
        printed = capsys.readouterr()
        (line,) = printed.err.splitlines()

        assert status == 2
        assert line.startswith(f"error: this database has another constraint under the name {name}: ")
        assert line.endswith(
            f"drop that constraint with `DROP CONSTRAINT {name}`, and create it again under "
            "another name if something uses it"
        )
        assert printed.out == ""
        assert snapshot(new_db).is_empty
    finally:
        with new_db.session() as session:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()


def constraints_read_back(monkeypatch) -> list[str]:
    """The names of the constraints that a load asks the database to show,
    as a list that grows with each question."""
    import neo4j

    run = neo4j.Session.run
    asked = []

    def run_and_note(session, query, *args):
        if query.startswith("SHOW CONSTRAINTS"):
            asked.append(args[0]["name"])

        return run(session, query, *args)

    monkeypatch.setattr(neo4j.Session, "run", run_and_note)

    return asked


@pytest.mark.parametrize("name", ["graphstage_staged_key", "held_under_another_name"])
def test_a_first_load_goes_on_where_the_key_is_already_unique(
    new_db,
    fixture_repo,
    monkeypatch,
    name,
):
    """The constraint is there before the load, under the name that
    graphstage gives it or under another one, where Neo4j creates no second
    constraint. The load reads both of its names back and writes the graph."""
    with new_db.session() as session:
        session.run(f"CREATE CONSTRAINT {name} FOR (n:_Staged) REQUIRE n._key IS UNIQUE").consume()

    held = constraint_called(new_db, name)
    asked = constraints_read_back(monkeypatch)

    try:
        init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))
        monkeypatch.undo()

        assert asked == list(CONSTRAINTS)
        assert constraint_called(new_db, name) == held
        assert snapshot(new_db) == expected_db(
            materialize(fixture_repo.repo, sha(fixture_repo, "A1")),
            sha(fixture_repo, "A1"),
        )
    finally:
        monkeypatch.undo()

        with new_db.session() as session:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()


@pytest.mark.parametrize(
    "answer",
    ["no rows", "an error"],
)
def test_a_first_load_goes_on_past_a_constraint_that_it_cannot_read(
    new_db,
    fixture_repo,
    monkeypatch,
    answer,
):
    """The database shows this user no constraint, or refuses the question,
    while another constraint has the name."""
    import neo4j
    from neo4j.exceptions import ClientError

    name = "graphstage_staged_key"
    run = neo4j.Session.run
    asked = []

    with new_db.session() as session:
        session.run(f"CREATE CONSTRAINT {name} FOR (p:Person) REQUIRE p.name IS UNIQUE").consume()

    def run_without_the_right_to_read(session, query, *args):
        if not query.startswith("SHOW CONSTRAINTS"):
            return run(session, query, *args)

        asked.append(args[0]["name"])

        if answer == "an error":
            raise ClientError("this user may not read the constraints")

        return run(session, query, {"name": "hidden"})

    monkeypatch.setattr(neo4j.Session, "run", run_without_the_right_to_read)

    try:
        init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A1"))
        monkeypatch.undo()

        assert asked == list(CONSTRAINTS)
        assert ledger_ref(new_db) == sha(fixture_repo, "A1")
    finally:
        monkeypatch.undo()

        with new_db.session() as session:
            session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()


def twice_at_once(call) -> list[str]:
    """The outcomes of two calls that start at the same moment, sorted: the
    name of the exception, or "done"."""
    start = threading.Barrier(2)
    outcomes = []

    def run() -> None:
        start.wait()

        try:
            call()
            outcomes.append("done")
        except BaseException as exc:
            outcomes.append(type(exc).__name__)

    threads = [threading.Thread(target=run), threading.Thread(target=run)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=60)

    return sorted(outcomes)


def test_one_of_two_first_loads_at_once_is_told_of_the_other(
    new_db,
    fixture_repo,
):
    """Two sessions that create the same constraint deadlock in Neo4j."""

    def load() -> None:
        init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A3"))

    assert twice_at_once(load) == ["LedgerError", "done"]
    assert snapshot(new_db) == expected_db(
        materialize(fixture_repo.repo, sha(fixture_repo, "A3")),
        sha(fixture_repo, "A3"),
    )


def test_a_load_that_ends_while_another_looks_is_known_by_its_ledger(
    new_db,
    fixture_repo,
    monkeypatch,
):
    """The second load reads the database twice, and the first one runs from
    start to end in between. The refusal must not advise to delete its nodes."""
    import neo4j

    run = neo4j.Transaction.run
    reads = []

    def run_after_the_other_load(tx, query, *args):
        reads.append(query)

        if len(reads) == 2:
            init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A3"))

        return run(tx, query, *args)

    monkeypatch.setattr(neo4j.Transaction, "run", run_after_the_other_load)

    with pytest.raises(LedgerError, match="a \\(:_StagingMeta\\) ledger already exists"):
        init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A3"))


# --- a database that an earlier version started -----------------------------------


@pytest.fixture()
def older_db(new_db, fixture_repo):
    """A0 loaded as graphstage did before the ledger had a constraint."""
    init_ledger(new_db, fixture_repo.repo, sha(fixture_repo, "A0"))

    with new_db.session() as session:
        session.run("MATCH (m:_StagingMeta) REMOVE m.singleton").consume()
        session.run("DROP CONSTRAINT graphstage_one_ledger").consume()

    return new_db


def constraints(driver) -> set[str]:
    with driver.session() as session:
        return set(session.run("SHOW CONSTRAINTS YIELD name RETURN collect(name) AS names").single()["names"])


def index_called(driver, name: str) -> dict | None:
    """What SHOW INDEXES tells of the index of this name, or None without one."""
    with driver.session() as session:
        found = session.run(
            "SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint "
            "WHERE name = $name",
            {"name": name},
        ).single()

    return None if found is None else found.data()


def constraint_called(driver, name: str) -> dict | None:
    """What SHOW CONSTRAINTS tells of the constraint of this name, or None
    without one."""
    with driver.session() as session:
        found = session.run("SHOW CONSTRAINTS YIELD * WHERE name = $name", {"name": name}).single()

    return None if found is None else found.data()


def test_an_apply_holds_an_older_ledger_to_one_node(older_db, fixture_repo):
    import neo4j

    repo = fixture_repo.repo
    apply_plan(older_db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1")))

    assert snapshot(older_db) == expected_db(
        materialize(repo, sha(fixture_repo, "A1")),
        sha(fixture_repo, "A1"),
    )

    with older_db.session() as session, pytest.raises(neo4j.exceptions.ConstraintError):
        session.run("CREATE (:_StagingMeta {singleton: true})").consume()


@pytest.mark.parametrize(
    "ledgers, start, refusal",
    [
        (1, "A1", StalePlanError),
        (2, "A0", LedgerError),
    ],
)
def test_a_refused_apply_leaves_an_older_ledger_as_it_was(
    older_db,
    fixture_repo,
    ledgers,
    start,
    refusal,
):
    if ledgers == 2:
        with older_db.session() as session:
            session.run(
                "CREATE (:_StagingMeta {applied_ref: $ref})",
                ref=sha(fixture_repo, "A0"),
            ).consume()

    before = snapshot(older_db)
    plan = build_plan(fixture_repo.repo, sha(fixture_repo, start), sha(fixture_repo, "A2"))

    with pytest.raises(refusal):
        apply_plan(older_db, plan)

    assert snapshot(older_db) == before
    assert "graphstage_one_ledger" not in constraints(older_db)


@pytest.mark.parametrize(
    "name, index",
    [
        ("in_the_way", "INDEX in_the_way FOR (m:_StagingMeta) ON (m.singleton)"),
        ("graphstage_one_ledger", "TEXT INDEX graphstage_one_ledger FOR (p:Person) ON (p.name)"),
    ],
)
def test_an_older_ledger_moves_on_where_the_constraint_is_refused(
    older_db,
    fixture_repo,
    name,
    index,
):
    """A user who may not change the schema is refused it. Community Edition
    has no such users, and an index in the way is refused alike: one over the
    constraint's property, or another index that has the constraint's name.
    The index stays."""
    repo = fixture_repo.repo

    with older_db.session() as session:
        session.run(f"CREATE {index}").consume()

    held = index_called(older_db, name)

    try:
        apply_plan(older_db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1")))

        assert ledger_ref(older_db) == sha(fixture_repo, "A1")
        assert "graphstage_one_ledger" not in constraints(older_db)
        assert index_called(older_db, name) == held
    finally:
        with older_db.session() as session:
            session.run(f"DROP INDEX {name}").consume()

    apply_plan(older_db, build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2")))

    assert "graphstage_one_ledger" in constraints(older_db)
    assert snapshot(older_db) == expected_db(
        materialize(repo, sha(fixture_repo, "A2")),
        sha(fixture_repo, "A2"),
    )


def test_an_older_ledger_moves_on_past_another_constraint_that_has_the_name(
    older_db,
    fixture_repo,
):
    """Neo4j keeps the constraint and reports no error. `singleton` says that
    the ledger's own constraint is there, so the ledger stays without it
    until an apply has created that constraint."""
    repo = fixture_repo.repo
    name = "graphstage_one_ledger"

    with older_db.session() as session:
        session.run(f"CREATE CONSTRAINT {name} FOR (p:Person) REQUIRE p.name IS UNIQUE").consume()

    held = constraint_called(older_db, name)

    try:
        apply_plan(older_db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1")))

        with older_db.session() as session:
            ledger = session.run("MATCH (m:_StagingMeta) RETURN properties(m) AS held").single()["held"]

        assert ledger == {"applied_ref": sha(fixture_repo, "A1")}
        assert constraint_called(older_db, name) == held
    finally:
        with older_db.session() as session:
            session.run(f"DROP CONSTRAINT {name}").consume()

    apply_plan(older_db, build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2")))

    assert constraint_called(older_db, name)["labelsOrTypes"] == ["_StagingMeta"]
    assert snapshot(older_db) == expected_db(
        materialize(repo, sha(fixture_repo, "A2")),
        sha(fixture_repo, "A2"),
    )


def test_an_apply_that_waited_for_an_older_one_leaves_the_ledger_to_the_next(
    older_db,
    fixture_repo,
    monkeypatch,
):
    """An apply of the earlier version ends after this one has looked at the
    ledger and before it locks it. `singleton` says that the constraint is
    there, so only an apply that has created the constraint may set it."""
    import neo4j

    repo = fixture_repo.repo
    plans = [
        build_plan(repo, sha(fixture_repo, start), sha(fixture_repo, end))
        for start, end in (("A0", "A1"), ("A1", "A2"), ("A2", "A3"))
    ]
    run = neo4j.Transaction.run
    other = [plans[0]]

    def run_after_the_older_apply(tx, query, *args):
        while other:
            plan = other.pop()

            with older_db.session() as session:
                for statement in emit(order_state_ops(plan.changeset)):
                    session.run(statement.cypher, statement.params).consume()

                session.run("MATCH (m:_StagingMeta) SET m.applied_ref = $ref", ref=plan.to_ref).consume()

        return run(tx, query, *args)

    monkeypatch.setattr(neo4j.Transaction, "run", run_after_the_older_apply)
    apply_plan(older_db, plans[1])

    with older_db.session() as session:
        ledger = session.run("MATCH (m:_StagingMeta) RETURN properties(m) AS held").single()["held"]

    assert ledger == {"applied_ref": sha(fixture_repo, "A2")}

    apply_plan(older_db, plans[2])

    assert "graphstage_one_ledger" in constraints(older_db)
    assert snapshot(older_db) == expected_db(
        materialize(repo, sha(fixture_repo, "A3")),
        sha(fixture_repo, "A3"),
    )


def test_an_apply_to_an_older_ledger_replaces_the_index_of_an_interrupted_one(
    older_db,
    fixture_repo,
):
    with older_db.session() as session:
        session.run("CREATE INDEX graphstage_one_ledger FOR (m:_StagingMeta) ON (m.singleton)").consume()

    plan = build_plan(fixture_repo.repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    apply_plan(older_db, plan)

    assert "graphstage_one_ledger" in constraints(older_db)


def test_one_of_two_applies_at_once_to_an_older_ledger_is_stale(
    older_db,
    fixture_repo,
):
    plan = build_plan(fixture_repo.repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))

    assert twice_at_once(lambda: apply_plan(older_db, plan)) == ["StalePlanError", "done"]
    assert "graphstage_one_ledger" in constraints(older_db)


# --- cold starts that are refused -------------------------------------------------


@pytest.mark.parametrize("label", ["A0", "A1"])
def test_a_second_cold_start_is_told_that_a_ledger_exists(
    db,
    fixture_repo,
    label,
):
    """A0 holds rules and no node, A1 holds nodes. Either way the refusal
    names the ledger. It must not tell the user to delete the managed nodes
    of a graph that has one."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, label))
    before = snapshot(db)

    with pytest.raises(LedgerError) as refused:
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, label))

    at = sha(fixture_repo, label)[:7]

    assert f"a (:_StagingMeta) ledger already exists, at {at}; refusing to re-init" in str(refused.value)
    assert "DETACH DELETE" not in str(refused.value)
    assert snapshot(db) == before


def test_cold_start_refuses_a_plan_that_carries_errors(db):
    plan = Plan(
        None,
        "f" * 40,
        [
            CreateNode("a", {"Thing"}, {"id": "a"}),
            CompileError("DANGLING_REF", "a", "field 'team' -> 'ghost' resolves to no node"),
        ],
    )

    with pytest.raises(PlanUnappliable):
        cold_start(db, plan)

    assert snapshot(db).is_empty


def test_the_database_argument_names_the_database_that_is_written(
    db,
    fixture_repo,
):
    """The server has no database of this name, so each call fails there.
    Writing the default database instead would be the wrong graph changed."""
    import neo4j

    repo = fixture_repo.repo
    incremental = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))

    with pytest.raises(neo4j.exceptions.ClientError, match="nosuchdatabase"):
        init_ledger(db, repo, sha(fixture_repo, "A1"), "nosuchdatabase")

    with pytest.raises(neo4j.exceptions.ClientError, match="nosuchdatabase"):
        cold_start(db, growth_plan(None, 2), "nosuchdatabase")

    with pytest.raises(neo4j.exceptions.ClientError, match="nosuchdatabase"):
        apply_plan(db, incremental, "nosuchdatabase")

    assert snapshot(db).is_empty


# --- unmanaged relationships on a node the plan deletes ---------------------------


def test_an_unmanaged_relationship_out_of_a_deleted_node_is_named_too(
    db,
    fixture_repo,
):
    """The foreign edge starts at the managed node here. The suite's case
    has it ending there."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))

    with db.session() as session:
        session.run(
            "MATCH (t:_Staged {_key: 'analytics'}) CREATE (t)-[:OWNS]->(:Foreign {name: 'dashboard'})"
        ).consume()

    before = snapshot(db)

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1")))

    assert "`- (analytics)` still has OWNS" in str(refused.value)
    assert "rolled back" in str(refused.value)
    assert snapshot(db) == before


def test_a_relationship_like_a_planned_edge_is_named_if_the_plan_leaves_it(
    db,
    fixture_repo,
):
    """The plan deletes the MEMBER_OF from `alicia` to the team. Someone has
    deleted that edge and given the team one from a node of their own, which
    has the same key."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))

    with db.session() as session:
        session.run(f"{TEAM}<-[edge:MEMBER_OF]-() DELETE edge").consume()
        session.run(f"{TEAM} CREATE (:Foreign {{_key: 'alicia'}})-[:MEMBER_OF]->(team)").consume()

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1")))

    assert "`- (analytics)` still has MEMBER_OF" in str(refused.value)


def test_unmanaged_relationships_are_looked_for_before_any_node_is_deleted(
    db,
    fixture_repo,
):
    """Three nodes are deleted and the foreign edge is on the first. Looked
    for after that node's DELETE has run, the edge would be found by the
    database at commit, which names the node by an internal id."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    grown = growth_plan(sha(fixture_repo, "A0"), 3)
    apply_plan(db, grown)

    with db.session() as session:
        session.run(
            "MATCH (n:_Staged {_key: 'n00000'}) CREATE (:Foreign {name: 'annotator'})-[:ANNOTATES]->(n)"
        ).consume()

    before = snapshot(db)
    shrink = Plan(grown.to_ref, "e" * 40, [
        DeleteNode(op.key)
        for op in grown.changeset
    ])

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, shrink)

    assert "`- (n00000)` still has ANNOTATES" in str(refused.value)
    assert snapshot(db) == before


def write_just_before_the_last_statement(db, plan: Plan, cypher: str):
    """A `stopped` function that never stops the apply. Another session writes
    when it is asked ahead of the plan's last statement."""
    asked = []
    last = len(emit(order_state_ops(plan.changeset))) + 1  # one more for the look

    def stopped() -> bool:
        asked.append(None)

        if len(asked) == last:
            with db.session() as other:
                other.run(cypher).consume()

        return False

    return stopped


TEAM = "MATCH (team:_Staged {_key: 'analytics'})"


@pytest.mark.parametrize(
    "cypher, named",
    [
        (f"{TEAM} CREATE (:Foreign)-[:ANNOTATES]->(team)", "ANNOTATES"),
        (f"{TEAM} MATCH (a:_Staged {{_key: 'alicia'}}) CREATE (a)-[:MEMBER_OF]->(team)", "MEMBER_OF"),
    ],
)
def test_a_relationship_written_after_the_look_is_named_too(
    db,
    fixture_repo,
    cypher,
    named,
):
    """The plan deletes a team and alicia's MEMBER_OF. The database refuses
    the commit, and names the node by an internal id."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))
    plan = build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1"))

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan, stopped=write_just_before_the_last_statement(db, plan, cypher))

    assert f": `- (analytics)` still has {named}; the transaction was rolled" in str(refused.value)
    assert ledger_ref(db) == plan.from_ref


def test_a_doubled_edge_that_the_plan_deletes_is_not_blamed(db, fixture_repo):
    """The plan would delete both copies of alicia's MEMBER_OF. The rollback
    restores them, and only ANNOTATES was in the way."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))
    plan = build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1"))

    with db.session() as session:
        session.run(
            f"{TEAM} MATCH (a:_Staged {{_key: 'alicia'}}) CREATE (a)-[:MEMBER_OF]->(team)"
        ).consume()

    cypher = f"{TEAM} CREATE (:Foreign)-[:ANNOTATES]->(team)"

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan, stopped=write_just_before_the_last_statement(db, plan, cypher))

    assert ": `- (analytics)` still has ANNOTATES; the transaction was rolled" in str(refused.value)


@pytest.mark.parametrize("failure", ["ServiceUnavailable", "TransientError"])
def test_a_failed_second_look_leaves_the_reason_of_the_refusal(
    db,
    fixture_repo,
    monkeypatch,
    failure,
):
    """After the refused commit the connection is lost, or the database
    refuses the query."""
    import neo4j

    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))
    plan = build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1"))
    looks = []

    def look(runner, plan, rolled_back=False) -> None:
        looks.append(runner)

        if len(looks) > 1:
            raise getattr(neo4j.exceptions, failure)("gone")

    monkeypatch.setattr("graphstage.db._refuse_unmanaged_relationships", look)
    cypher = f"{TEAM} CREATE (:Foreign)-[:ANNOTATES]->(team)"

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan, stopped=write_just_before_the_last_statement(db, plan, cypher))

    assert len(looks) == 2
    assert "the database refused the plan at commit: Cannot delete node" in str(refused.value)


def test_more_than_five_held_nodes_are_counted_not_listed(db, fixture_repo):
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    grown = growth_plan(sha(fixture_repo, "A0"), 7)
    apply_plan(db, grown)

    with db.session() as session:
        session.run("MATCH (n:_Staged) CREATE (:Foreign)-[:ANNOTATES]->(n)").consume()

    shrink = Plan(grown.to_ref, "e" * 40, [
        DeleteNode(op.key)
        for op in grown.changeset
    ])

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, shrink)

    message = str(refused.value)

    assert "`- (n00004)` still has ANNOTATES (and 2 more); the transaction was rolled back" in message
    assert "n00005" not in message

    with db.session() as session:
        session.run("MATCH (:Foreign)-[r]->(n:_Staged {_key: 'n00006'}) DELETE r").consume()
        session.run("MATCH (:Foreign)-[r]->(n:_Staged {_key: 'n00005'}) DELETE r").consume()

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, shrink)

    assert "`- (n00004)` still has ANNOTATES; the transaction was rolled back" in str(refused.value)


def test_a_relationship_deleted_during_the_look_is_left_out():
    """Another session deletes a relationship of a node while the query
    runs, and Neo4j returns its row with a null type. The runner stands in
    for a transaction that gets such a row."""
    plan = Plan("a" * 40, "b" * 40, [DeleteNode("a")])
    gone = {"key": "a", "src": None, "type": None, "dst": None, "found": 1}
    there = {"key": "a", "src": "x", "type": "ANNOTATES", "dst": "a", "found": 1}
    runner = MagicMock()
    runner.run.return_value = [gone]

    _refuse_unmanaged_relationships(runner, plan)

    runner.run.return_value = [gone, there]

    with pytest.raises(ApplyError) as refused:
        _refuse_unmanaged_relationships(runner, plan)

    assert ": `- (a)` still has ANNOTATES; the transaction was rolled" in str(refused.value)


# --- a refusal at commit ------------------------------------------------------------


def test_a_refusal_at_commit_is_an_apply_error_that_says_nothing_changed(
    db,
    fixture_repo,
):
    """The transaction is terminated from another session after the last
    statement, so the commit is what the server refuses."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)

    def terminate_the_apply() -> bool:
        with db.session() as other:
            ids = [
                row["transactionId"]
                for row in other.run("SHOW TRANSACTIONS YIELD transactionId, currentQuery")
                if not (row["currentQuery"] or "").startswith("SHOW TRANSACTIONS")
            ]
            other.run("TERMINATE TRANSACTIONS $ids", ids=ids).consume()

        return False

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, growth_plan(sha(fixture_repo, "A0"), 0), stopped=terminate_the_apply)

    assert "the database refused the plan at commit: " in str(refused.value)
    assert "rolled back, so the graph and the ledger are unchanged" in str(refused.value)
    assert snapshot(db) == before


# --- a refusal inside the transaction, whatever the statement ---------------------

UNCHANGED = "; the transaction was rolled back, so the graph and the ledger are unchanged"
RUN_AGAIN = "; the database reports the cause as temporary, so run the same command again"
LEDGER_LOCK = "MATCH (m:_StagingMeta) SET m._lock = true WITH m"
WANT_THE_LEDGER = "MATCH (m:_StagingMeta) SET m.wanted = true"


def server_error(code: str):
    """The error that the driver builds from a failure the server sends with
    this status code."""
    from neo4j.exceptions import Neo4jError

    build = getattr(Neo4jError, "_hydrate_neo4j", None) or Neo4jError.hydrate

    return build(code=code, message="the server's reason")


class Rows(list):
    """The rows of a statement, as far as an apply reads its result."""

    def single(self):
        return self[0] if self else None

    def consume(self) -> None:
        return None


def session_that_refuses(
    statement: str,
    error: Exception,
    ledger: str | None,
):
    """A session double whose transaction raises `error` for the statement
    that starts with `statement`, or for the commit when that is "COMMIT".
    Every other statement gets the answer of a database that holds one ledger
    at `ledger`, or none, and nothing else."""
    session = MagicMock()
    session.run.return_value = Rows()
    tx = session.begin_transaction.return_value
    tx.closed.return_value = False

    def run(query, *args):
        if query.startswith(statement):
            raise error

        if query.startswith("MATCH (n:_Staged) RETURN count(n)"):
            return Rows([{"n": 0}])

        if query.startswith(LEDGER_LOCK) and ledger:
            return Rows([{"applied_ref": ledger}])

        return Rows()

    tx.run.side_effect = run

    if statement == "COMMIT":
        tx.commit.side_effect = error

    return session


REFUSED_IN_TURN = [
    (apply_plan, LEDGER_LOCK, "the lock on the ledger"),
    (apply_plan, "MATCH (m:_StagingMeta) SET m += $moved", "the move of the ledger"),
    (
        apply_plan,
        "UNWIND $keys AS key MATCH (n:_Staged",
        "the look for relationships that the plan does not manage",
    ),
    (apply_plan, "MATCH (n:_Staged {_key: $key}) DELETE n", "`- (a)`"),
    (apply_plan, "COMMIT", "the plan at commit"),
    (cold_start, "MATCH (n:_Staged) RETURN count(n)", "the count of the managed nodes"),
    (cold_start, "MATCH (m:_StagingMeta) RETURN properties(m)", "the read of the ledger"),
    (cold_start, "CREATE (m:_StagingMeta", "the creation of the ledger"),
    (cold_start, "MERGE (n:_Staged {_key: $key})", "`+ (a :Thing) props: id`"),
    (cold_start, "COMMIT", "the plan at commit"),
]


@pytest.mark.parametrize(
    "code, retryable",
    [
        ("Neo.TransientError.Transaction.LockAcquisitionTimeout", True),
        ("Neo.ClientError.Security.Forbidden", False),
    ],
    ids=["retryable", "final"],
)
@pytest.mark.parametrize(
    "call, statement, step",
    REFUSED_IN_TURN,
    ids=[
        f"{call.__name__}: {step}"
        for call, _, step in REFUSED_IN_TURN
    ],
)
def test_a_refusal_inside_the_transaction_is_an_apply_error_whatever_the_statement(
    call,
    statement,
    step,
    code,
    retryable,
):
    """Each statement of an apply and of a first load is refused in turn, and
    then the commit: once with a wait for a lock that ran out, and once with
    a permission that the user lacks. The error names the op or the step, and
    carries the database's code, the driver's answer to whether another try
    can pass, and the driver's error. The refused transaction is left to the
    driver."""
    error = server_error(code)
    first_load = call is cold_start
    start = None if first_load else "a" * 40
    op = CreateNode("a", {"Thing"}, {"id": "a"}) if first_load else DeleteNode("a")
    session = session_that_refuses(statement, error, start)
    tx = session.begin_transaction.return_value

    with pytest.raises(ApplyError) as refused:
        call(KeptSession(session), Plan(start, "b" * 40, [op]))

    assert type(refused.value) is ApplyError
    assert str(refused.value) == f"the database refused {step}: the server's reason{UNCHANGED}"
    assert (refused.value.code, refused.value.retryable) == (code, retryable)
    assert refused.value.__cause__ is error
    assert error.is_retryable() is retryable
    assert (tx.rollback.call_count, tx.close.call_count) == (0, 0)


def test_a_refused_look_after_a_refused_commit_leaves_the_refusal_of_the_commit():
    """The commit is refused for a node that still has a relationship, and
    the database then refuses the query that would name the relationship."""
    commit = server_error("Neo.ClientError.Schema.ConstraintValidationFailed")
    session = session_that_refuses("COMMIT", commit, "a" * 40)
    looks = []

    def run(query, *args):
        if not query.startswith("UNWIND $keys"):
            return Rows()

        looks.append(query)

        raise server_error("Neo.TransientError.Transaction.LockAcquisitionTimeout")

    session.run.side_effect = run

    with pytest.raises(ApplyError) as refused:
        apply_plan(KeptSession(session), Plan("a" * 40, "b" * 40, [DeleteNode("a")]))

    assert len(looks) == 1
    assert str(refused.value) == f"the database refused the plan at commit: the server's reason{UNCHANGED}"
    assert (refused.value.code, refused.value.retryable) == (commit.code, False)
    assert refused.value.__cause__ is commit


@pytest.mark.parametrize(
    "code",
    [
        "Neo.TransientError.General.DatabaseUnavailable",
        "Neo.DatabaseError.Transaction.TransactionCommitFailed",
    ],
)
@pytest.mark.parametrize("call", [apply_plan, cold_start], ids=["apply", "cold"])
def test_an_error_at_commit_that_is_no_refusal_leaves_open_whether_the_plan_was_applied(
    call,
    code,
):
    """Neo4j that is shutting down when COMMIT arrives carries the commit out
    and answers DatabaseUnavailable. An error at commit that is neither a
    ClientError nor a temporary error of the transaction raises the driver's
    IncompleteCommit from the database's error, and the transaction is left
    to the driver."""
    from neo4j.exceptions import IncompleteCommit

    error = server_error(code)
    first_load = call is cold_start
    start = None if first_load else "a" * 40
    op = CreateNode("a", {"Thing"}, {"id": "a"}) if first_load else DeleteNode("a")
    session = session_that_refuses("COMMIT", error, start)
    tx = session.begin_transaction.return_value

    with pytest.raises(IncompleteCommit) as unsettled:
        call(KeptSession(session), Plan(start, "b" * 40, [op]))

    assert type(unsettled.value) is IncompleteCommit
    assert str(unsettled.value) == (
        f"the database answered the commit with {code}: the server's reason, so the plan may "
        "or may not have been applied; apply it again, and if that is refused with the ledger "
        "at bbbbbbb, the plan was applied"
    )
    assert unsettled.value.__cause__ is error
    assert (tx.rollback.call_count, tx.close.call_count) == (0, 0)


def test_an_apply_error_with_a_message_alone_has_no_code_and_is_not_retryable():
    """Other projects subclass ApplyError and raise it with a message alone,
    and a subclass can give itself a code. The code and the answer to whether
    to try again are keyword arguments, and come through a copy made by
    pickling."""
    import pickle

    class Theirs(ApplyError):
        pass

    class Unchained(ApplyError):
        def __init__(self, message: str):
            Exception.__init__(self, message)

    class CodeInTheBody(ApplyError):
        code = "THEIRS"

    class CodeAsAProperty(ApplyError):
        @property
        def code(self):
            return "THEIRS"

    class CodeSetFirst(ApplyError):
        def __init__(self, message: str):
            self.code = "THEIRS"
            super().__init__(message)

    for error in (
        ApplyError("refused"),
        Theirs("refused"),
        Unchained("refused"),
        ApplyError(),
        ApplyError("refused", "twice"),
    ):
        assert (error.code, error.retryable) == (None, False)

    for error in (CodeInTheBody("refused"), CodeAsAProperty("refused"), CodeSetFirst("refused")):
        assert (error.code, error.retryable) == ("THEIRS", False)

    assert vars(ApplyError("refused")) == {}
    assert str(Theirs("refused")) == "refused"
    assert ApplyError("refused", "twice").args == ("refused", "twice")

    carried = ApplyError("refused", code="Neo.TransientError.Transaction.DeadlockDetected", retryable=True)
    copied = pickle.loads(pickle.dumps(carried))

    assert (str(copied), copied.code, copied.retryable) == (
        "refused",
        "Neo.TransientError.Transaction.DeadlockDetected",
        True,
    )
    assert (Theirs("refused", retryable=True).code, Theirs("refused", retryable=True).retryable) == (None, True)


def transactions_blocked_in(driver, query_start: str) -> list[str]:
    """The ids of the transactions that wait for a lock in a query that
    starts with the given text, once there is one."""
    deadline = time.monotonic() + 30

    while time.monotonic() < deadline:
        with driver.session() as session:
            ids = session.run(
                "SHOW TRANSACTIONS YIELD transactionId, currentQuery, status "
                "WHERE currentQuery STARTS WITH $start AND status STARTS WITH 'Blocked' "
                "RETURN collect(transactionId) AS ids",
                start=query_start,
            ).single()["ids"]

        if ids:
            return ids

        time.sleep(0.01)

    pytest.fail(f"no transaction came to wait for a lock in {query_start!r}")


def test_an_apply_whose_wait_for_the_ledger_is_ended_says_that_nothing_changed(
    db,
    fixture_repo,
):
    """One session holds the ledger, and another ends the transaction of the
    apply that waits for it, as an operator can. Neo4j refuses the lock."""
    import neo4j

    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    outcome: list[BaseException | None] = []

    def apply_behind_the_holder() -> None:
        try:
            apply_plan(db, plan)
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    waiting = threading.Thread(target=apply_behind_the_holder)

    with db.session() as session, session.begin_transaction() as holder:
        holder.run("MATCH (m:_StagingMeta) SET m._lock = true").consume()
        waiting.start()
        ids = transactions_blocked_in(db, LEDGER_LOCK)

        with db.session() as other:
            other.run("TERMINATE TRANSACTIONS $ids", ids=ids).consume()

        waiting.join(timeout=30)
        holder.rollback()

    (refused,) = outcome

    assert type(refused) is ApplyError
    assert str(refused).startswith("the database refused the lock on the ledger: ")
    assert str(refused).endswith(UNCHANGED)
    assert refused.code.startswith("Neo.ClientError.Transaction.")
    assert refused.retryable is False
    assert isinstance(refused.__cause__, neo4j.exceptions.ClientError)
    assert snapshot(db) == before

    apply_plan(db, plan)

    assert ledger_ref(db) == plan.to_ref


class Rival:
    """Another transaction, for a deadlock with an apply. It takes a lock that
    the apply will need, and then waits in a thread for one that the apply
    holds. The apply closes the circle, and Neo4j ends it."""

    def __init__(self, driver):
        self.driver = driver
        self.session = driver.session()
        self.tx = self.session.begin_transaction()
        self.waiting: threading.Thread | None = None

    def write(self, cypher: str) -> None:
        self.tx.run(cypher).consume()

    def wait_to_write(self, cypher: str) -> None:
        """Start the write in a thread, the first time only, and return once
        the database has it waiting for a lock."""
        if self.waiting is None:
            self.waiting = threading.Thread(target=self.write, args=(cypher,))
            self.waiting.start()
            transactions_blocked_in(self.driver, cypher)

    def close(self) -> None:
        """Roll back, once the write that waited has gone through."""
        if self.waiting is not None:
            self.waiting.join(timeout=30)

        self.session.close()


@pytest.fixture()
def rival(db):
    other = Rival(db)
    yield other
    other.close()


def test_an_apply_that_neo4j_ends_in_a_deadlock_can_be_run_again(
    db,
    fixture_repo,
    rival,
):
    """The rival holds alice's node, and comes to wait for the ledger while
    the apply holds it. The apply then needs the node for A4, which changes
    alice's name."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A3"))
    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "A3"), sha(fixture_repo, "A4"))
    rival.write("MATCH (n:_Staged {_key: 'alice'}) SET n.held = true")

    def stopped() -> bool:
        rival.wait_to_write(WANT_THE_LEDGER)

        return False

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan, stopped=stopped)

    rival.close()

    assert str(refused.value).startswith("the database refused `~ (alice) set: name`: ")
    assert str(refused.value).endswith(UNCHANGED)
    assert refused.value.code == "Neo.TransientError.Transaction.DeadlockDetected"
    assert refused.value.retryable is True
    assert snapshot(db) == before

    apply_plan(db, plan)

    assert ledger_ref(db) == plan.to_ref


def test_a_move_of_the_ledger_that_neo4j_ends_in_a_deadlock_can_be_run_again(
    older_db,
    fixture_repo,
    rival,
    monkeypatch,
):
    """The apply gives an older ledger its `singleton`, which the constraint
    holds to one node. The rival holds that value through a ledger node of its
    own that it has not committed, and comes to wait for the ledger while the
    apply holds it."""
    import neo4j

    repo = fixture_repo.repo
    before = snapshot(older_db)
    plan = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    run = neo4j.Transaction.run

    def run_behind_the_rival(tx, query, *args):
        if query.startswith("MATCH (m:_StagingMeta) SET m += $moved"):
            rival.write("CREATE (:_StagingMeta {singleton: true})")
            rival.wait_to_write(WANT_THE_LEDGER)

        return run(tx, query, *args)

    monkeypatch.setattr(neo4j.Transaction, "run", run_behind_the_rival)

    with pytest.raises(ApplyError) as refused:
        apply_plan(older_db, plan)

    monkeypatch.undo()
    rival.close()

    assert str(refused.value).startswith("the database refused the move of the ledger: ")
    assert str(refused.value).endswith(UNCHANGED)
    assert refused.value.code == "Neo.TransientError.Transaction.DeadlockDetected"
    assert refused.value.retryable is True
    assert snapshot(older_db) == before

    apply_plan(older_db, plan)

    assert snapshot(older_db) == expected_db(
        materialize(repo, sha(fixture_repo, "A1")),
        sha(fixture_repo, "A1"),
    )


def test_cli_apply_says_to_run_the_command_again_after_a_deadlock(
    db,
    fixture_repo,
    tmp_path,
    rival,
    monkeypatch,
    capsys,
):
    """The driver calls a deadlock retryable. The exit status is 2, as for
    every refusal, and the second run applies the plan."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A3"))
    before = snapshot(db)
    plan_file = plan_file_for(fixture_repo, tmp_path, "A3", "A4")
    rival.write("MATCH (n:_Staged {_key: 'alice'}) SET n.held = true")
    emit_module = sys.modules["graphstage.emit"]
    emit_op = emit_module.emit_op

    def emit_op_behind_the_rival(op):
        rival.wait_to_write(WANT_THE_LEDGER)

        return emit_op(op)

    monkeypatch.setattr(emit_module, "emit_op", emit_op_behind_the_rival)
    status = main(["apply", str(plan_file)])
    rival.close()
    printed = capsys.readouterr()
    first, *rest = printed.err.splitlines()

    assert status == 2
    assert first.startswith("error: the database refused `~ (alice) set: name`: ")
    assert all(line.startswith("  ") for line in rest)
    assert printed.err.endswith(UNCHANGED + RUN_AGAIN + "\n")
    assert printed.out == ""
    assert snapshot(db) == before

    assert main(["apply", str(plan_file)]) == 0
    assert ledger_ref(db) == sha(fixture_repo, "A4")


# --- a commit that brings no new bookmark -----------------------------------------


def session_whose_commit_brings(
    before: set[str],
    after: set[str],
    ledger: str | None,
):
    """A session double whose transaction runs every statement and commits
    without an error. The session's bookmarks are `before` until the commit
    and `after` from then on."""
    import neo4j

    session = session_that_refuses("a statement that no load sends", RuntimeError(), ledger)
    tx = session.begin_transaction.return_value
    session.last_bookmarks.side_effect = lambda: neo4j.Bookmarks.from_raw_values(
        after if tx.commit.called else before
    )

    return session


@pytest.mark.parametrize(
    "start, before, after, incomplete",
    [
        ("a" * 40, {"FB:1"}, {"FB:1"}, True),
        (None, {"FB:1"}, {"FB:1"}, True),
        (None, set(), set(), True),
        ("a" * 40, {"FB:1"}, {"FB:2"}, False),
        (None, set(), {"FB:1"}, False),
        ("b" * 40, {"FB:1"}, {"FB:1"}, False),
    ],
    ids=[
        "apply, the bookmark from before",
        "cold, the bookmark from before",
        "cold, no bookmark at all",
        "apply, a new bookmark",
        "cold, a first bookmark",
        "apply from the commit to itself, the bookmark from before",
    ],
)
def test_a_commit_without_a_new_bookmark_is_incomplete_unless_the_plan_stays_at_its_commit(
    start,
    before,
    after,
    incomplete,
):
    """The driver's commit returns each time. The load goes by the session's
    bookmarks: a commit that changed the database brings a new one, and a
    plan from a commit to itself changes nothing."""
    from neo4j.exceptions import IncompleteCommit

    target = "b" * 40
    call = cold_start if start is None else apply_plan
    session = session_whose_commit_brings(before, after, start)
    tx = session.begin_transaction.return_value
    plan = Plan(start, target, [CreateNode("a", {"Thing"}, {"id": "a"})])

    if incomplete:
        with pytest.raises(IncompleteCommit) as unsettled:
            call(KeptSession(session), plan)

        assert type(unsettled.value) is IncompleteCommit
        assert "so the plan may or may not have been applied; apply it again" in str(unsettled.value)
        assert f"refused with the ledger at {target[:7]}" in str(unsettled.value)
    else:
        call(KeptSession(session), plan)

    assert (tx.commit.call_count, tx.rollback.call_count) == (1, 0)


@pytest.fixture()
def lone_driver(db):
    """A driver that the test has to itself, so that a connection which the
    server has closed stays out of the pool that the other tests share."""
    import neo4j

    settings = resolve_settings()

    with neo4j.GraphDatabase.driver(
        settings.uri,
        auth=(settings.user, settings.password),
    ) as driver:
        yield driver


def kill_before_the_commit(
    db,
    plan: Plan,
    killed: list,
):
    """A `stopped` function that never stops the load. Asked for the last
    time, after the last statement of a plan that deletes no node, it has
    another session close the connection of every open transaction, as an
    administrator does with `CALL dbms.killConnection`. The ids of the
    connections go into `killed`."""
    last = len(emit(order_state_ops(plan.changeset))) + 1
    asked = []

    def stopped() -> bool:
        asked.append(None)

        if len(asked) == last:
            with db.session() as other:
                connections = [
                    row["connectionId"]
                    for row in other.run("SHOW TRANSACTIONS YIELD currentQuery, connectionId")
                    if not (row["currentQuery"] or "").startswith("SHOW TRANSACTIONS")
                ]
                other.run("CALL dbms.killConnections($ids)", ids=connections).consume()

            killed.extend(connections)

        return False

    return stopped


def recorded_commits(patch) -> list[str]:
    """What each commit of the driver itself does from here on: "returned",
    or the name of the error it raised."""
    import neo4j

    commit = neo4j.Transaction.commit
    outcomes = []

    def recorded(tx):
        try:
            commit(tx)
        except BaseException as exc:
            outcomes.append(type(exc).__name__)

            raise

        outcomes.append("returned")

    patch.setattr(neo4j.Transaction, "commit", recorded)

    return outcomes


@pytest.mark.parametrize("first_load", [False, True], ids=["apply", "cold"])
def test_a_load_that_returns_after_its_connection_was_killed_has_stored_the_plan(
    db,
    lone_driver,
    fixture_repo,
    monkeypatch,
    first_load,
):
    """Neo4j 5.1 still carries the commit out. Neo4j 5.6 to 5.10 close the
    socket, and the driver raises. Neo4j 5.2 to 5.5 and 5.11 and later,
    `neo4j:5` among them, roll back and send an answer without a bookmark, on
    which the driver's commit returns. Now and then such a server closes the
    socket ahead of that answer, and the driver raises there as well."""
    from neo4j.exceptions import DriverError, IncompleteCommit

    repo = fixture_repo.repo
    target = sha(fixture_repo, "A3")

    if first_load:
        plan = build_init_plan(repo, target)
    else:
        init_ledger(db, repo, sha(fixture_repo, "A0"))
        plan = build_plan(repo, sha(fixture_repo, "A0"), target)

    before = snapshot(db)
    applied = expected_db(materialize(repo, target), target)
    load = cold_start if first_load else apply_plan
    killed = []
    raised = None

    with monkeypatch.context() as patch:
        commits = recorded_commits(patch)

        try:
            load(lone_driver, plan, stopped=kill_before_the_commit(db, plan, killed))
        except DriverError as exc:
            raised = exc

    assert len(killed) == 1

    if raised is None:
        assert snapshot(db) == applied
    else:
        assert snapshot(db) == before

        if commits == ["returned"]:
            assert type(raised) is IncompleteCommit

        load(db, plan)

        assert snapshot(db) == applied


@pytest.mark.parametrize("ops", ["none", "one that changes nothing"])
def test_a_plan_from_a_commit_to_itself_is_applied(
    db,
    fixture_repo,
    ops,
):
    """`gse plan HEAD HEAD` compiles to no ops. A commit that changed nothing
    brings no new bookmark on Neo4j 5, and an op that repeats what the graph
    holds changes nothing."""
    repo = fixture_repo.repo
    ref = sha(fixture_repo, "A3")
    init_ledger(db, repo, ref)
    before = snapshot(db)
    plan = build_plan(repo, ref, ref)

    if ops != "none":
        team = materialize(repo, ref).nodes["analytics"]
        plan = Plan(ref, ref, [SetProps("analytics", dict(team.props), ())])

    apply_plan(db, plan)

    assert len(plan.changeset) == (0 if ops == "none" else 1)
    assert snapshot(db) == before


# --- `gse apply` end to end ---------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]


def plan_file_for(fixture_repo, tmp_path, old: str, new: str) -> Path:
    plan_file = tmp_path / "plan.json"
    plan = build_plan(fixture_repo.repo, sha(fixture_repo, old), sha(fixture_repo, new))
    plan_file.write_text(plan_to_json(plan), encoding="utf-8")

    return plan_file


def gse_apply(plan_file: Path, **env: str) -> subprocess.CompletedProcess:
    """The settings the driver fixture loaded are in the environment, so the
    command inherits them."""
    return subprocess.run(
        [sys.executable, "-m", "graphstage", "apply", str(plan_file)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env={**os.environ, **env},
    )


def test_cli_apply_moves_the_graph_and_says_so(db, fixture_repo, tmp_path):
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))

    result = gse_apply(plan_file_for(fixture_repo, tmp_path, "A0", "A1"))

    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        f"applied: ledger moved {sha(fixture_repo, 'A0')[:7]} -> {sha(fixture_repo, 'A1')[:7]}\n"
    )
    assert result.stderr == ""
    assert snapshot(db) == expected_db(
        materialize(repo, sha(fixture_repo, "A1")), sha(fixture_repo, "A1")
    )


def test_cli_apply_reports_a_refused_plan_on_one_line(
    db,
    fixture_repo,
    tmp_path,
):
    """A relationship someone else put on a node the plan deletes. The
    command prints the refusal as one `error:` line and exits 2."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))

    with db.session() as session:
        session.run(
            "CREATE (f:Foreign {name: 'annotator'}) "
            "WITH f MATCH (t:_Staged {_key: 'analytics'}) CREATE (f)-[:ANNOTATES]->(t)"
        ).consume()

    before = snapshot(db)

    result = gse_apply(plan_file_for(fixture_repo, tmp_path, "D2", "E1"))

    assert result.returncode == 2, result.stderr
    assert result.stderr.splitlines() == [
        "error: the plan deletes a node that has relationships the plan does not manage: "
        "`- (analytics)` still has ANNOTATES; the transaction was rolled back, so the graph "
        "and the ledger are unchanged"
    ]
    assert result.stdout == ""
    assert snapshot(db) == before


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("init", [False, True])
def test_cli_apply_says_when_the_commit_got_no_answer(
    db,
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
    init,
    committed,
):
    """The connection is lost after COMMIT was sent, and the database has
    carried it out or has not. Running the command again settles it."""
    import neo4j

    target = sha(fixture_repo, "A0" if init else "A1")

    if init:
        command = ["apply", "--init", target, "--repo", str(fixture_repo.path)]
    else:
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
        command = ["apply", str(plan_file_for(fixture_repo, tmp_path, "A0", "A1"))]

    commit = neo4j.Transaction.commit

    def commit_without_an_answer(tx):
        if committed:
            commit(tx)

        raise neo4j.exceptions.IncompleteCommit("the connection is gone")

    with monkeypatch.context() as patch:
        patch.setattr(neo4j.Transaction, "commit", commit_without_an_answer)
        status = main(command)

    (line,) = capsys.readouterr().err.splitlines()

    assert status == 2
    assert line.endswith(unsettled_commit(target))

    again = main(command)
    printed = capsys.readouterr()

    assert again == (2 if committed else 0)
    assert (f"at {target[:7]}" in printed.err) is committed
    assert snapshot(db) == expected_db(materialize(fixture_repo.repo, target), target)


@pytest.mark.parametrize("init", [False, True])
def test_cli_apply_names_the_answer_to_a_commit_that_may_have_been_carried_out(
    db,
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
    init,
):
    """The database carries the commit out and answers DatabaseUnavailable,
    as Neo4j does when it is shutting down. The command names the answer and
    says that the plan may have been applied, and the same command is then
    refused with the ledger at the plan's commit."""
    import neo4j

    target = sha(fixture_repo, "A0" if init else "A1")

    if init:
        command = ["apply", "--init", target, "--repo", str(fixture_repo.path)]
    else:
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
        command = ["apply", str(plan_file_for(fixture_repo, tmp_path, "A0", "A1"))]

    commit = neo4j.Transaction.commit

    def commit_while_shutting_down(tx):
        commit(tx)

        raise server_error("Neo.TransientError.General.DatabaseUnavailable")

    with monkeypatch.context() as patch:
        patch.setattr(neo4j.Transaction, "commit", commit_while_shutting_down)
        status = main(command)

    (line,) = capsys.readouterr().err.splitlines()

    assert status == 2
    assert line.endswith(
        ": the database answered the commit with Neo.TransientError.General.DatabaseUnavailable: "
        "the server's reason, so the plan may or may not have been applied; run the same "
        f"command again, and if it is refused with the ledger at {target[:7]}, the plan was applied"
    )

    assert main(command) == 2
    assert f"at {target[:7]}" in capsys.readouterr().err
    assert snapshot(db) == expected_db(materialize(fixture_repo.repo, target), target)


def unsettled_commit(target: str) -> str:
    """The end of the line that `gse apply` prints when it cannot tell whether
    the database carried the commit out."""
    return (
        ": the connection was lost during the commit, so the plan may or may not have been "
        f"applied; run the same command again, and if it is refused with the ledger at {target[:7]}, "
        "the plan was applied"
    )


@pytest.mark.parametrize("init", [False, True])
def test_cli_apply_says_applied_after_a_killed_connection_only_if_the_plan_was_stored(
    db,
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
    init,
):
    """The server closes the connection after the last statement. The command
    then fails and leaves the graph as it was, and the same command applies
    the plan, or it has applied the plan. Where the driver's own commit
    returned with nothing stored, as it does on `neo4j:5`, the command prints
    its line for a commit that got no answer."""
    repo = fixture_repo.repo
    target = sha(fixture_repo, "A3")

    if init:
        plan = build_init_plan(repo, target)
        command = ["apply", "--init", target, "--repo", str(fixture_repo.path)]
    else:
        init_ledger(db, repo, sha(fixture_repo, "A0"))
        plan = build_plan(repo, sha(fixture_repo, "A0"), target)
        command = ["apply", str(plan_file_for(fixture_repo, tmp_path, "A0", "A3"))]

    before = snapshot(db)
    applied = expected_db(materialize(repo, target), target)
    killed = []

    @contextmanager
    def held_interrupt():
        yield kill_before_the_commit(db, plan, killed)

    with monkeypatch.context() as patch:
        patch.setattr("graphstage.__main__._held_interrupt", held_interrupt)
        commits = recorded_commits(patch)
        status = main(command)

    printed = capsys.readouterr()

    assert len(killed) == 1

    if status == 0:
        assert printed.err == ""
        assert snapshot(db) == applied
    else:
        assert status == 2
        assert printed.out == ""
        assert len(printed.err.splitlines()) == 1
        assert snapshot(db) == before

        if commits == ["returned"]:
            assert printed.err.endswith(unsettled_commit(target) + "\n")

        assert main(command) == 0
        assert snapshot(db) == applied


def test_cli_apply_reports_a_password_the_database_refuses(
    db,
    fixture_repo,
    tmp_path,
):
    """The server answers and says no, which the driver raises as a
    Neo4jError and not as the DriverError of an unreachable database."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A0"))
    before = snapshot(db)
    settings = resolve_settings()

    result = gse_apply(
        plan_file_for(fixture_repo, tmp_path, "A0", "A1"),
        LOCAL_NEO4J_URI=settings.uri,
        LOCAL_NEO4J_USER=settings.user,
        LOCAL_NEO4J_PASSWORD=settings.password + "-wrong",
    )

    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith(
        f"error: database at {settings.uri} (user {settings.user!r}): AuthError: "
    )
    assert snapshot(db) == before


def test_the_database_reason_for_refusing_a_statement_is_passed_on(
    db,
    fixture_repo,
):
    """The op says which line of the plan failed. Why it failed is in the
    database's own message: here, which node already has the name."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A1"))

    with db.session() as session:
        session.run("CREATE (:Person {name: 'Bob Okafor'})").consume()
        session.run(
            "CREATE CONSTRAINT foreign_person_name IF NOT EXISTS "
            "FOR (p:Person) REQUIRE p.name IS UNIQUE"
        ).consume()

    try:
        with pytest.raises(ApplyError) as refused:
            apply_plan(db, build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2")))
    finally:
        with db.session() as session:
            session.run("DROP CONSTRAINT foreign_person_name IF EXISTS").consume()

    assert "already exists with label `Person` and property `name` = 'Bob Okafor'" in str(refused.value)


def test_cli_init_stops_between_statements_on_ctrl_c(
    db,
    fixture_repo,
    monkeypatch,
    capsys,
):
    """Ctrl-C arrives while the second op of a cold start is on its way to
    the database. Nothing of the cold start stays, the ledger included."""
    emit_module = sys.modules["graphstage.emit"]
    emit_op = emit_module.emit_op
    emitted = []

    def emit_op_under_ctrl_c(op):
        emitted.append(op)

        if len(emitted) == 2:
            signal.raise_signal(signal.SIGINT)

        return emit_op(op)

    monkeypatch.setattr(emit_module, "emit_op", emit_op_under_ctrl_c)
    handler = signal.getsignal(signal.SIGINT)

    try:
        status = main(["apply", "--init", sha(fixture_repo, "A3"), "--repo", str(fixture_repo.path)])
    except KeyboardInterrupt:
        pytest.fail("Ctrl-C reached the driver as a KeyboardInterrupt")

    printed = capsys.readouterr()

    assert status == 130
    assert printed.err.splitlines() == [ROLLED_BACK_LINE]
    assert printed.out == ""
    assert len(emitted) == 2
    assert signal.getsignal(signal.SIGINT) is handler
    assert snapshot(db).is_empty
