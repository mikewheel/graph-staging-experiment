"""What an apply makes of an error at each of its statements and at the commit.
A stand-in for the server gives the answers, so no database is needed.
"""

from __future__ import annotations

import pickle
import threading
from collections.abc import Callable

import pytest

from graphstage import ledger, transactions
from graphstage.db import apply_plan, read_graph
from graphstage.errors import (
    ApplyError,
    ApplyInterrupted,
    ForeignRelationships,
    LedgerError,
    PlanUnappliable,
    StalePlanError,
)
from graphstage.model import Snapshot
from graphstage.ops import CompileError
from graphstage.plan import Plan, Side
from graphstage.transactions import write_transaction
from tests.support.database import (
    FIRST,
    ScriptedServer,
    commit_id,
    first_plan,
    ledger_at,
    plan_between,
    second_plan,
    server_error,
    side,
    tracks,
)

pytest.importorskip("neo4j")
pytestmark = pytest.mark.compiler

UNCHANGED = "; the graph and the ledger are unchanged"
DEADLOCK = "Neo.TransientError.Transaction.DeadlockDetected"
FORBIDDEN = "Neo.ClientError.Security.Forbidden"
CONSTRAINT_FAILED = "Neo.ClientError.Schema.ConstraintValidationFailed"
LOCK_CLIENT_STOPPED = "Neo.ClientError.Transaction.LockClientStopped"
CREATE_NODES = "UNWIND $rows AS row\nMERGE (n:_Staged"


@pytest.fixture(autouse=True)
def waits(monkeypatch) -> list[float]:
    """The seconds between the tries of a transaction, which no test waits."""
    waited = []
    monkeypatch.setattr(transactions.time, "sleep", waited.append)

    return waited


@pytest.fixture()
def takes(monkeypatch) -> Callable[[ScriptedServer, str, float], None]:
    """Say how many seconds a statement takes on a server. No other time
    passes."""
    now = [0.0]
    monkeypatch.setattr(transactions.time, "monotonic", lambda: now[0])

    def put(server: ScriptedServer, statement: str, seconds: float) -> None:
        def pass_the_time() -> None:
            now[0] += seconds

        server.calls[statement] = pass_the_time

    return put


def one_node(name: str = "first") -> Plan:
    """From a commit of nothing to one with a single track."""
    return plan_between((name, Snapshot()), ("second", tracks(1)))


def rollbacks(server: ScriptedServer) -> int:
    """How often a transaction was rolled back or closed by hand."""
    return sum(
        tx.rollback.call_count + tx.close.call_count
        for tx in server.transactions
    )


# --- before anything is sent --------------------------------------------------


def test_a_plan_with_errors_or_without_a_commit_reaches_no_database():
    nowhere = Side(None, commit_id("a tree"), "rules-1", 1)
    server = ScriptedServer()
    broken = Plan(None, side("first"), "fail", errors=(CompileError("DUPLICATE_KEY", "a", "two files"),))

    with pytest.raises(PlanUnappliable, match="DUPLICATE_KEY"):
        apply_plan(server, broken)

    with pytest.raises(LedgerError, match="leads to a tree without a commit"):
        apply_plan(server, Plan(None, nowhere, "fail"))

    with pytest.raises(LedgerError, match="starts from a tree without a commit"):
        apply_plan(server, Plan(nowhere, side("first"), "fail"))

    assert server.sent == []


@pytest.mark.parametrize(
    "option",
    [{"foreign": "drop"}, {"transaction_rows": 0}, {"timeout": 0}, {"timeout": 1e300}],
)
def test_an_option_without_a_meaning_is_refused(option):
    with pytest.raises(ValueError, match=next(iter(option))):
        apply_plan(ScriptedServer(), first_plan(), **option)


def test_an_apply_is_asked_before_each_statement_and_before_the_commit():
    server = ScriptedServer(ledger_at("first"))
    asked_after = []
    apply_plan(server, second_plan(), stopped=lambda: bool(asked_after.append(server.sent[-1])))
    statements = [
        statement
        for statement in server.sent
        if statement.startswith("UNWIND $rows")
    ]

    assert len(statements) == 8
    assert len(asked_after) == len(statements) + 1
    assert asked_after[-1] == statements[-1]
    assert server.sent[-1] == "COMMIT"


# --- a refusal ----------------------------------------------------------------

LATER = [
    (one_node(), "MATCH (m:_StagingMeta) RETURN", "the read of the ledger"),
    (one_node(), "BEGIN", "the start of a transaction"),
    (one_node(), ledger.LOCK, "the lock on the ledger"),
    (one_node(), ledger.CHANGE, "the move of the ledger"),
    (second_plan(), "UNWIND $keys AS key", "the look for relationships of other programs"),
    (one_node(), CREATE_NODES, "`+ (track-00001 :Track)`"),
    (one_node(), "COMMIT", "the commit"),
]
FIRST_LOAD = [
    (first_plan(tracks(1)), "CREATE CONSTRAINT", "the constraint graphstage_staged_key"),
    (first_plan(tracks(1)), "CREATE (m:_StagingMeta", "the creation of the ledger"),
    (first_plan(tracks(1)), "MATCH (n:_Staged) RETURN count(n)", "the count of the staged nodes"),
    (first_plan(tracks(1)), CREATE_NODES, "`+ (track-00001 :Track)`"),
    (first_plan(tracks(1)), "COMMIT", "the commit"),
]


@pytest.mark.parametrize(
    "code, retryable",
    [(DEADLOCK, True), (FORBIDDEN, False)],
    ids=["retryable", "final"],
)
@pytest.mark.parametrize("plan, statement, step", [*LATER, *FIRST_LOAD])
def test_a_refusal_names_the_statement_and_carries_the_answer_of_the_database(
    monkeypatch,
    plan,
    statement,
    step,
    code,
    retryable,
):
    """The refused transaction is left to the driver, which reads from a
    connection that it has given back when somebody closes the transaction."""
    monkeypatch.setattr(transactions, "RETRY_SECONDS", 0)
    error = server_error(code)
    server = ScriptedServer(
        None if plan.source is None else ledger_at("first"),
        errors={statement: [error] * 6},  # a constraint is tried six times
    )

    with pytest.raises(ApplyError) as refused:
        apply_plan(server, plan)

    assert str(refused.value) == f"the database refused {step}: the server's reason{UNCHANGED}"
    assert (refused.value.code, refused.value.retryable) == (code, retryable)
    assert refused.value.__cause__ is error
    assert rollbacks(server) == 0


def test_a_reason_that_ends_in_a_full_stop_reads_on():
    server = ScriptedServer(ledger_at("first"), errors={"COMMIT": [server_error(FORBIDDEN, "Not allowed. ")]})

    with pytest.raises(ApplyError, match="refused the commit: Not allowed; the graph and the ledger"):
        apply_plan(server, one_node())


def test_a_refused_read_of_the_graph_is_reported_in_the_same_way():
    server = ScriptedServer(ledger_at("first"), errors={"MATCH (n:_Staged)": [server_error(FORBIDDEN)]})

    with pytest.raises(ApplyError, match="the database refused the read of the graph: the server's reason$"):
        read_graph(server)


@pytest.mark.parametrize("statement", ["BEGIN", CREATE_NODES])
def test_a_transaction_that_meets_a_temporary_error_is_run_again(
    waits,
    statement,
):
    server = ScriptedServer(
        ledger_at("first"),
        errors={statement: [server_error(DEADLOCK)] * 8},
    )
    apply_plan(server, one_node())

    assert waits == [0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 2.0, 2.0]
    assert server.sent.count("BEGIN") == 9
    assert server.sent.count("COMMIT") == 1


def test_a_deadlock_that_comes_back_for_too_long_is_reported(waits, takes):
    """The first try ends after ten seconds, and the fourth one 30 seconds
    later."""
    server = ScriptedServer(
        ledger_at("first"),
        errors={ledger.LOCK: [server_error(DEADLOCK)] * 9},
    )
    takes(server, ledger.LOCK, 10)

    with pytest.raises(ApplyError) as refused:
        apply_plan(server, one_node())

    assert refused.value.retryable
    assert len(waits) == 3


def test_an_apply_can_be_stopped_between_two_tries():
    answers = iter([False, True])
    server = ScriptedServer(ledger_at("first"), errors={CREATE_NODES: [server_error(DEADLOCK)]})

    with pytest.raises(ApplyInterrupted):
        apply_plan(server, one_node(), stopped=lambda: next(answers))

    assert server.sent.count(ledger.LOCK) == 1


@pytest.mark.parametrize("statement", [CREATE_NODES, "COMMIT"])
@pytest.mark.parametrize(
    "code",
    [
        "Neo.TransientError.General.MemoryPoolOutOfMemoryError",
        "Neo.TransientError.General.TransactionOutOfMemoryError",
        "Neo.ClientError.Transaction.TransactionMemoryLimit",
        "Neo.DatabaseError.General.OutOfMemoryError",
    ],
)
def test_a_lack_of_memory_is_reported_at_once_with_the_option_that_helps(
    waits,
    code,
    statement,
):
    """The driver calls some of these codes temporary, and the same transaction
    would need the same memory again."""
    server = ScriptedServer(ledger_at("first"), errors={statement: [server_error(code)]})

    with pytest.raises(ApplyError, match="fewer rows with `--transaction-rows`") as refused:
        apply_plan(server, one_node())

    assert (refused.value.code, refused.value.retryable) == (code, False)
    assert waits == []


def creations(server: ScriptedServer) -> int:
    """How many statements that create nodes were sent."""
    return "\n".join(server.sent).count(CREATE_NODES)


def test_a_refused_batch_is_sent_again_row_by_row_to_name_the_op():
    refused_rows = [
        server_error(CONSTRAINT_FAILED),  # the batch
        server_error(CONSTRAINT_FAILED),  # its first row
    ]
    server = ScriptedServer(ledger_at("first"), errors={CREATE_NODES: refused_rows})

    with pytest.raises(ApplyError) as refused:
        apply_plan(server, plan_between(("first", Snapshot()), ("second", tracks(1, 2, 3))))

    assert str(refused.value).startswith("the database refused `+ (track-00001 :Track)`: ")


def test_a_refused_batch_whose_rows_pass_one_by_one_is_stored():
    """As when another program has removed in between what was in the way."""
    server = ScriptedServer(ledger_at("first"), errors={CREATE_NODES: [server_error(CONSTRAINT_FAILED)]})
    apply_plan(server, plan_between(("first", Snapshot()), ("second", tracks(1, 2, 3))))

    assert creations(server) == 4
    assert server.sent[-1] == "COMMIT"


def test_a_batch_refused_for_another_reason_than_its_rows_is_not_sent_again():
    server = ScriptedServer(ledger_at("first"), errors={CREATE_NODES: [server_error(FORBIDDEN)]})

    with pytest.raises(ApplyError, match="refused a batch of 3 CreateNode ops: "):
        apply_plan(server, plan_between(("first", Snapshot()), ("second", tracks(1, 2, 3))))

    assert creations(server) == 1


# --- a time limit -------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        LOCK_CLIENT_STOPPED,
        "Neo.ClientError.Transaction.TransactionTimedOut",
        "Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration",
    ],
)
@pytest.mark.parametrize(
    "plan, statement, step",
    [
        (one_node(), ledger.LOCK, "the lock on the ledger"),
        (one_node(), CREATE_NODES, "`+ (track-00001 :Track)`"),
        (one_node(), "COMMIT", "the commit"),
        (first_plan(tracks(1)), ledger.CREATE, "the creation of the ledger"),
    ],
)
def test_a_transaction_that_ran_out_of_time_is_reported_with_its_limit(
    waits,
    takes,
    plan,
    statement,
    step,
    code,
):
    """It is not run again, since the caller has set how long to wait."""
    error = server_error(code)
    server = ScriptedServer(
        None if plan.source is None else ledger_at("first"),
        errors={statement: [error]},
    )
    takes(server, statement, 2.5)

    with pytest.raises(ApplyError) as refused:
        apply_plan(server, plan, timeout=2.5)

    assert str(refused.value) == (
        f"the database refused {step}: the transaction ran longer than the 2.5 s of `--timeout`; "
        f"another program may hold a lock that it waits for{UNCHANGED}"
    )
    assert (refused.value.code, refused.value.retryable) == (code, True)
    assert refused.value.__cause__ is error
    assert waits == []


@pytest.mark.parametrize("timeout", [None, 2.5])
def test_a_transaction_that_an_operator_ended_keeps_the_reason_of_the_database(
    takes,
    timeout,
):
    server = ScriptedServer(ledger_at("first"), errors={ledger.LOCK: [server_error(LOCK_CLIENT_STOPPED)]})
    takes(server, ledger.LOCK, 2)

    with pytest.raises(ApplyError) as refused:
        apply_plan(server, one_node(), timeout=timeout)

    assert str(refused.value) == f"the database refused the lock on the ledger: the server's reason{UNCHANGED}"
    assert not refused.value.retryable


# --- a commit without a sure answer -------------------------------------------

LOST = "the connection was lost during the commit"


def unsettled_at(plan: Plan) -> str:
    """How the message of an open outcome ends."""
    return (
        ", so the transaction may or may not have been stored; apply the same plan again, or run `gse load`; "
        f"if the plan is refused with the ledger at {plan.target.commit[:7]}, it was applied"
    )


@pytest.mark.parametrize(
    "code",
    [
        "Neo.TransientError.General.DatabaseUnavailable",
        "Neo.DatabaseError.Transaction.TransactionCommitFailed",
    ],
)
@pytest.mark.parametrize("plan", [one_node(), first_plan()], ids=["later", "first"])
def test_an_error_at_commit_that_is_no_refusal_leaves_the_outcome_open(
    plan,
    code,
):
    """A server that is shutting down when COMMIT arrives stores the
    transaction and answers DatabaseUnavailable."""
    from neo4j.exceptions import IncompleteCommit

    error = server_error(code)
    server = ScriptedServer(
        None if plan.source is None else ledger_at("first"),
        errors={"COMMIT": [error]},
    )

    with pytest.raises(IncompleteCommit) as unsettled:
        apply_plan(server, plan)

    assert str(unsettled.value) == (
        f"the database answered the commit with {code}: the server's reason{unsettled_at(plan)}"
    )
    assert unsettled.value.__cause__ is error
    assert server.sent.count("COMMIT") == 1


@pytest.mark.parametrize(
    "plan",
    [one_node(), first_plan(), plan_between(("first", FIRST), ("first", FIRST))],
    ids=["later", "first", "to the same commit"],
)
def test_a_commit_without_a_bookmark_leaves_the_outcome_open(plan):
    """The driver returns from such a commit without an error."""
    from neo4j.exceptions import IncompleteCommit

    server = ScriptedServer(None if plan.source is None else ledger_at("first"), bookmarks=False)

    with pytest.raises(IncompleteCommit) as unsettled:
        apply_plan(server, plan)

    assert str(unsettled.value) == LOST + unsettled_at(plan)


def test_a_connection_that_is_lost_during_the_commit_leaves_the_outcome_open():
    """The driver's own message says nothing about the transaction."""
    from neo4j.exceptions import IncompleteCommit

    lost = IncompleteCommit("Failed to read from defunct connection")
    server = ScriptedServer(ledger_at("first"), errors={"COMMIT": [lost]})

    with pytest.raises(IncompleteCommit) as unsettled:
        apply_plan(server, one_node())

    assert str(unsettled.value) == LOST + unsettled_at(one_node())
    assert unsettled.value.__cause__ is lost


@pytest.mark.parametrize("statement", ["MATCH (m:_StagingMeta) RETURN", ledger.LOCK, CREATE_NODES])
def test_a_connection_that_is_lost_before_the_commit_has_changed_nothing(
    statement,
):
    from neo4j.exceptions import ServiceUnavailable

    server = ScriptedServer(ledger_at("first"), errors={statement: [ServiceUnavailable("gone")]})

    with pytest.raises(ServiceUnavailable) as lost:
        apply_plan(server, one_node())

    assert str(lost.value) == f"gone{UNCHANGED}"


# --- errors that the database did not raise -----------------------------------


def error_inside(server: ScriptedServer, raises) -> BaseException:
    """The error that comes out of a transaction whose work raises."""
    with pytest.raises(BaseException) as raised:
        write_transaction(server, None, raises)

    return raised.value


@pytest.mark.parametrize("own", [StalePlanError("stale"), KeyboardInterrupt()], ids=["stale", "interrupt"])
def test_an_error_of_our_own_is_rolled_back_at_once(own):
    """The open transaction holds the lock on the ledger. The rollback happens
    also in the caller's handler of an earlier error of the driver."""
    from neo4j.exceptions import ServiceUnavailable

    def raises(tx) -> None:
        raise own

    server = ScriptedServer()

    assert error_inside(server, raises) is own

    try:
        raise ServiceUnavailable("the first try lost its connection")
    except ServiceUnavailable:
        assert error_inside(server, raises) is own

    assert rollbacks(server) == 2


@pytest.mark.parametrize("failure", ["ServiceUnavailable", "ConstraintError"])
def test_the_error_of_a_failed_rollback_does_not_replace_the_first_error(
    failure,
):
    """The connection can be gone by the time of the rollback. After an
    interruption between a statement and its answer, the rollback reads the
    answer, which can be a refusal."""
    import neo4j.exceptions

    server = ScriptedServer()

    def raises(tx) -> None:
        tx.rollback.side_effect = getattr(neo4j.exceptions, failure)("no rollback")

        raise StalePlanError("stale")

    assert type(error_inside(server, raises)) is StalePlanError
    assert rollbacks(server) == 1


def test_an_error_of_the_driver_leaves_the_transaction_to_the_driver():
    """An error can come from the driver itself, be raised from such an error,
    or be raised while one is handled, as a KeyboardInterrupt is."""
    from neo4j.exceptions import ClientError, ServiceUnavailable

    def lost(tx) -> None:
        raise ServiceUnavailable("the connection is gone")

    def worded(tx) -> None:
        try:
            raise ClientError("a constraint refuses the statement")
        except ClientError as exc:
            raise StalePlanError("refused") from exc

    def interrupted(tx) -> None:
        try:
            raise ClientError("a constraint refuses the statement")
        except ClientError:
            raise KeyboardInterrupt

    server = ScriptedServer()

    assert type(error_inside(server, lost)) is ServiceUnavailable
    assert type(error_inside(server, worded)) is StalePlanError
    assert type(error_inside(server, interrupted)) is KeyboardInterrupt

    try:
        raise ServiceUnavailable("the first try lost its connection")
    except ServiceUnavailable:
        assert type(error_inside(server, worded)) is StalePlanError

    assert rollbacks(server) == 0


def test_errors_that_are_the_cause_of_each_other_end_a_transaction():
    """`raise first from second` in a handler of `second`, which was raised from
    `first`, gives each error the other as its cause."""
    first, second = ValueError("first"), ValueError("second")
    first.__cause__, second.__cause__ = second, first
    server = ScriptedServer()

    def raises(tx) -> None:
        raise first

    call = threading.Thread(target=error_inside, args=(server, raises), daemon=True)
    call.start()
    call.join(5)

    assert not call.is_alive()
    assert rollbacks(server) == 1


def test_an_apply_error_keeps_its_answer_through_a_copy():
    """A process that applies plans for another one sends its errors on."""
    plain, refused = ApplyError("refused"), ApplyError("refused", code=DEADLOCK, retryable=True)

    assert (plain.code, plain.retryable) == (None, False)

    copied = pickle.loads(pickle.dumps(refused))

    assert (str(copied), copied.code, copied.retryable) == ("refused", DEADLOCK, True)

    found = pickle.loads(pickle.dumps(ForeignRelationships("in the way", ("a", "b"), more=True)))

    assert (str(found), found.relationships, found.more) == ("in the way", ("a", "b"), True)
