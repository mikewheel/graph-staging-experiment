#!/usr/bin/env python
"""Does the installed neo4j driver leave a thread waiting after a refused statement?

Threads that share one driver each open a transaction, run a statement that
the database refuses, and close the transaction. Releases 6.4.0, 6.4.1, 5.28.7
and 5.28.8 of the driver then read from a connection that the session has
given back to the pool. A thread that holds the same connection by then can
wait for good (https://github.com/neo4j/neo4j-python-driver/issues/1388).

The one statement is `RETURN 1 / 0`, so the script reads and writes no data.
Exits 0 when every thread returned in every round, 3 after printing where the
stuck threads wait, and 1, after the driver's traceback, when the database
cannot be reached.

Run it:                  just driver-wait      (or: python scripts/driver_wait.py)
"""

from __future__ import annotations

import argparse
import os
import platform
import sys
import threading
import time
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import neo4j  # noqa: E402

from tests.support.neo4j_env import resolve_settings  # noqa: E402

THREADS, POOL, LIMIT = 32, 8, 30
REFUSED = "RETURN 1 / 0"


def with_block(session) -> None:
    """The transaction is a context manager, which closes it."""
    with session.begin_transaction() as tx:
        tx.run(REFUSED).consume()


def rolled_back(session) -> None:
    """The caller rolls the transaction back in its handler of the refusal."""
    tx = session.begin_transaction()

    try:
        tx.run(REFUSED).consume()
    except neo4j.exceptions.Neo4jError:
        tx.rollback()

        raise


def in_function(session) -> None:
    """A transaction function, which the driver closes."""
    session.execute_write(lambda tx: tx.run(REFUSED).consume())


def left_to_session(session) -> None:
    """Only the session closes the transaction, as in `gse apply`."""
    tx = session.begin_transaction()
    tx.run(REFUSED).consume()


FORMS = {
    "with": with_block,
    "rollback": rolled_back,
    "function": in_function,
    "session": left_to_session,
}


def work(
    driver,
    form,
    start: threading.Barrier,
    outcomes: list[str],
) -> None:
    start.wait()

    try:
        with driver.session() as session:
            form(session)
    except Exception as exc:  # noqa: BLE001 — every outcome is counted by its class
        outcomes.append(type(exc).__name__)


def report_stuck(
    number: int,
    stuck: list[threading.Thread],
    outcomes: list[str],
) -> None:
    """Print the innermost frames of each stuck thread, and what the others
    ended with."""
    print(f"round {number}: {len(stuck)} of {THREADS} threads stuck")
    frames = sys._current_frames()

    for thread in stuck:
        frame = frames.get(thread.ident)

        if frame is None:
            continue  # It returned after the wait for it ended.

        print(f"--- {thread.name}")
        traceback.print_stack(frame, limit=6, file=sys.stdout)

    print(f"outcomes: {dict(Counter(outcomes))}")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Show whether the installed neo4j driver leaves a thread waiting "
        "after a statement that the database refuses.",
    )
    parser.add_argument(
        "--form",
        choices=sorted(FORMS),
        default="with",
        help="how the transaction is closed after the refusal (default: with)",
    )
    parser.add_argument("--rounds", type=int, default=400, help="rounds of 32 threads (default: 400)")
    args = parser.parse_args()
    settings = resolve_settings()
    outcomes: list[str] = []

    print(
        f"neo4j {neo4j.__version__} on Python {platform.python_version()}, form {args.form!r}: "
        f"{THREADS} threads on {POOL} connections to {settings.uri}"
    )

    with neo4j.GraphDatabase.driver(
        settings.uri,
        auth=(settings.user, settings.password),
        max_connection_pool_size=POOL,
    ) as driver:
        driver.verify_connectivity()

        for number in range(1, args.rounds + 1):
            start = threading.Barrier(THREADS)
            threads = [
                threading.Thread(
                    target=work,
                    args=(driver, FORMS[args.form], start, outcomes),
                    daemon=True,
                )
                for _ in range(THREADS)
            ]

            for thread in threads:
                thread.start()

            deadline = time.monotonic() + LIMIT

            for thread in threads:
                thread.join(max(0, deadline - time.monotonic()))

            stuck = [
                thread
                for thread in threads
                if thread.is_alive()
            ]

            if stuck:
                report_stuck(number, stuck, outcomes)

                # Closing the driver would wait for the connections that the stuck threads hold.
                os._exit(3)

    print(f"{args.rounds} rounds, no thread stuck")
    print(f"outcomes: {dict(Counter(outcomes))}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
