"""One transaction at a time, with a sure answer to whether it was stored.

Every transaction has a driver session of its own. Neo4j answers a commit with
a bookmark, so a session that holds none after its commit has lost it.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import TypeVar

from .errors import ApplyError, ApplyInterrupted

T = TypeVar("T")
Stopped = Callable[[], bool] | None

RETRY_SECONDS = 30  # after the first failure
FIRST_WAIT, LONGEST_WAIT = 0.05, 2.0  # seconds before another try

CONSTRAINT_FAILED = "Neo.ClientError.Schema.ConstraintValidationFailed"
_NODE_IS_GONE = "Neo.ClientError.Statement.EntityNotFound"
_OUT_OF_MEMORY = {
    "MemoryPoolOutOfMemoryError",
    "OutOfMemoryError",
    "TransactionMemoryLimit",
    "TransactionOutOfMemoryError",
}
LONGEST_TIMEOUT = 10**9  # seconds; the driver sends milliseconds, in 64 bits
_ENDED = {
    "LockClientStopped",  # during a wait for a lock, for whatever reason
    "TransactionTimedOut",
    "TransactionTimedOutClientConfiguration",
}


def stop_if_asked(stopped: Stopped) -> None:
    """Raise ApplyInterrupted if the caller's `stopped` says to. It is asked
    between statements, where the connection is idle and can roll back."""
    if stopped is not None and stopped():
        raise ApplyInterrupted("interrupted")


def add_to_message(exc: Exception, text: str) -> None:
    exc.args = (f"{exc}; {text}",)


# --- refusals -----------------------------------------------------------------


@contextmanager
def refusals(what: str | Callable[[], str]) -> Iterator[None]:
    """A refusal by the database inside the block is raised as an ApplyError
    that names `what`, or what it returns. A refused password stays the
    driver's AuthError, since no statement has reached the database."""
    from neo4j.exceptions import AuthError, Neo4jError

    try:
        yield
    except AuthError:
        raise
    except Neo4jError as exc:
        raise _refusal(what() if callable(what) else what, exc) from exc


def _refusal(what: str, exc) -> ApplyError:
    """`exc` is the driver's Neo4jError. The driver calls a lack of memory
    retryable, and the same transaction would meet it again."""
    reason = f"the database refused {what}: {_reason(exc)}"

    if is_out_of_memory(exc.code):
        return ApplyError(
            f"{reason}; the transaction is larger than the server has memory for, so give each "
            "transaction fewer rows with `--transaction-rows`",
            code=exc.code,
        )

    return ApplyError(
        reason,
        code=exc.code,
        retryable=exc.is_retryable() or exc.code == _NODE_IS_GONE,
    )


def _reason(exc) -> str:
    """What the database says, for the middle of a message."""
    return (exc.message or str(exc)).rstrip(". ")


def check_timeout(timeout: float | None) -> None:
    if timeout is not None and not 0 < timeout <= LONGEST_TIMEOUT:
        raise ValueError(f"'timeout' must be above 0 and at most {LONGEST_TIMEOUT} seconds, not {timeout!r}")


def is_out_of_memory(code: str | None) -> bool:
    """Whether the status code of a refusal says that a transaction was larger
    than the server has memory for."""
    return (code or "").rpartition(".")[2] in _OUT_OF_MEMORY


def _ran_out_of_time(
    exc: ApplyError,
    began: float,
    timeout: float | None,
) -> bool:
    """Whether the database ended a transaction for its time limit. Its answer
    is the same when an operator ends a wait for a lock, so the clock decides."""
    if timeout is None or (exc.code or "").rpartition(".")[2] not in _ENDED:
        return False

    return time.monotonic() - began >= timeout


def _out_of_time(exc: ApplyError, timeout: float) -> ApplyError:
    """The refusal with the limit as its reason, in place of the list of
    possible ones that the database gives."""
    refused = str(exc).removesuffix(_reason(exc.__cause__))

    return ApplyError(
        f"{refused}the transaction ran longer than the {timeout:g} s of `--timeout`; another program "
        "may hold a lock that it waits for",
        code=exc.code,
        retryable=True,
    )


# --- transactions -------------------------------------------------------------


def write_transaction(
    driver,
    database: str | None,
    work: Callable[[object], T],
    *,
    stopped: Stopped = None,
    timeout: float | None = None,
) -> T:
    """What `work(tx)` returns, once its transaction is stored.

    A refusal that is retryable, such as a deadlock, runs the work again in a
    new transaction, for up to 30 seconds. Raises ApplyError for a refusal, and
    the driver's IncompleteCommit when nobody can tell whether the transaction
    was stored.

    The database ends a transaction that runs for longer than `timeout`
    seconds, also while it waits for a lock, and that one is not run again. A
    commit that has begun is carried out."""
    check_timeout(timeout)
    wait, last_try = FIRST_WAIT, None

    while True:
        began = time.monotonic()

        try:
            return _stored(driver, database, work, timeout)
        except ApplyError as exc:
            if _ran_out_of_time(exc, began, timeout):
                raise _out_of_time(exc, timeout) from exc.__cause__

            last_try = last_try or time.monotonic() + RETRY_SECONDS

            if not exc.retryable or time.monotonic() + wait > last_try:
                raise

        stop_if_asked(stopped)
        time.sleep(wait)
        wait = min(2 * wait, LONGEST_WAIT)


def _stored(
    driver,
    database: str | None,
    work: Callable[[object], T],
    timeout: float | None,
) -> T:
    with driver.session(database=database) as session:
        with _transaction(session, timeout) as tx:
            result = work(tx)
            _commit(tx)

        """
        A server that closes the connection just before COMMIT arrives, as
        `CALL dbms.killConnection` and a shutdown make it do, rolls back and
        still sends an answer that the driver takes for one to COMMIT.
        """
        if not session.last_bookmarks().raw_values:
            raise _unsettled("the connection was lost during the commit")

    return result


def read_transaction(
    driver,
    database: str | None,
    work: Callable[[object], T],
) -> T:
    """What `work(tx)` returns, which has to be read to its end by then. A
    result of several pages ends early and without an error when the connection
    closes between two of them, and the bookmark tells."""
    from neo4j.exceptions import ServiceUnavailable

    with driver.session(database=database) as session:
        with _transaction(session) as tx:
            result = work(tx)
            tx.commit()

        if not session.last_bookmarks().raw_values:
            raise ServiceUnavailable("the connection was lost during a read")

    return result


def _commit(tx) -> None:
    """Commit. An error that is no refusal, such as DatabaseUnavailable from a
    server that is shutting down, can follow a commit that was carried out."""
    from neo4j.exceptions import IncompleteCommit, Neo4jError

    try:
        tx.commit()
    except IncompleteCommit as exc:
        raise _unsettled("the connection was lost during the commit") from exc
    except Neo4jError as exc:
        if _is_refusal_of_commit(exc):
            raise _refusal("the commit", exc) from exc

        raise _unsettled(f"the database answered the commit with {exc.code}: {_reason(exc)}") from exc


def _unsettled(what_happened: str) -> Exception:
    from neo4j.exceptions import IncompleteCommit

    return IncompleteCommit(f"{what_happened}, so the transaction may or may not have been stored")


def _is_refusal_of_commit(exc) -> bool:
    """Whether the database has rolled back after this error at the commit: an
    error of the client, such as a time limit that ran out, a temporary one of
    the transaction, such as a deadlock, or a lack of memory. A cluster's
    NotALeader is another temporary error, and the new leader can still store
    that commit."""
    from neo4j.exceptions import ClientError

    return (
        isinstance(exc, ClientError)
        or (exc.code or "").startswith("Neo.TransientError.Transaction.")
        or is_out_of_memory(exc.code)
    )


@contextmanager
def _transaction(
    session,
    timeout: float | None = None,
) -> Iterator[object]:
    """A transaction of the session, rolled back when the block is left with an
    error that the database and the driver did not raise. The rollback gives
    up the lock on the ledger.

    An error of the database or the driver leaves the transaction to the
    driver. When the database refuses a statement, the driver resets the
    connection, which rolls the transaction back, and its session gives the
    connection back to the pool. Releases 6.4.0, 6.4.1, 5.28.7 and 5.28.8 of
    the driver read from that connection as they close the transaction
    (https://github.com/neo4j/neo4j-python-driver/issues/1388). Another
    thread of the caller may hold the connection by then, and either thread
    can wait for good. After an error that leaves the session its connection,
    the session rolls the transaction back as it closes.

    Python closes the generator, where it would resume it, when an
    interruption keeps the `with` statement from handling the error of its
    block. The transaction is left to the driver then as well."""
    from neo4j.exceptions import DriverError, Neo4jError

    with refusals("the start of a transaction"):
        tx = session.begin_transaction(timeout=timeout)

    handled = sys.exception()

    try:
        yield tx
    except GeneratorExit:
        raise
    except BaseException as exc:
        refused = _follows_an_error_of(exc, (Neo4jError, DriverError), handled)

        if not refused and not tx.closed():
            with suppress(Neo4jError, DriverError):
                tx.rollback()

        raise


def _follows_an_error_of(
    exc: BaseException,
    kinds: tuple,
    handled: BaseException | None = None,
) -> bool:
    """Whether an exception, or one that it was raised from or while handling,
    is of one of the kinds. The walk ends at `handled`: the error that the
    caller was handling when it called."""
    seen = {id(handled)}
    chain = [exc]

    while chain:
        error = chain.pop()

        if error is None or id(error) in seen:
            continue

        if isinstance(error, kinds):
            return True

        seen.add(id(error))
        chain += [error.__cause__, error.__context__]

    return False
