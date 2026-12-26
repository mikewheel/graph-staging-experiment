#!/usr/bin/env python
"""Does the installed neo4j driver loop without end after a killed connection?

The driver sends a statement as two messages: RUN starts it, and PULL asks for
its records. A Neo4j that is closing the connection can answer PULL with
IGNORED, with no failure before it. Releases 5.21.0 to 6.4.1 of the driver do
nothing about that answer. The result still waits for its records,
`Bolt.fetch_message` returns at once because no answer is outstanding, and
`Result.__iter__` calls it again, without end.

A real server gives this answer to a small share of the connections that it
closes. Here a thread stands in for the server and gives it every time, so the
script needs no database.

Exits 0 when the statement ended, 3 after printing where the driver loops, and 1
when the driver did not get as far as PULL.

Run it:                  just driver-loop      (or: python scripts/driver_loop.py)
"""

from __future__ import annotations

import platform
import socket
import sys
import threading
import time
import traceback
from contextlib import suppress

import neo4j

LIMIT = 5  # seconds, for a statement that takes a few milliseconds

"""
What the server sends, in Bolt, the protocol of Neo4j. A message stands between
its length and a length of 0. B1 70 begins a SUCCESS, which holds a map.
"""
ANSWERS = (
    b"\x00\x00\x00\x05"  # to the greeting: Bolt 5.0
    b"\x00\x12\xb1\x70\xa1\x86server\x87Neo4j/5\x00\x00"  # to HELLO: SUCCESS {"server": "Neo4j/5"}
    b"\x00\x03\xb1\x70\xa0\x00\x00"  # to RUN: SUCCESS {}
    b"\x00\x02\xb0\x7e\x00\x00"  # to PULL: IGNORED
)
PULL = b"\xb1\x3f"  # the first bytes of the driver's message


def serve(listener: socket.socket, received: bytearray) -> None:
    """Send the answers to one connection and end the stream after them. The
    driver reads each answer once it has sent the message."""
    connection, _ = listener.accept()

    # A driver that refuses Bolt 5.0 resets the connection.
    with connection, suppress(ConnectionResetError):
        connection.sendall(ANSWERS)
        connection.shutdown(socket.SHUT_WR)

        while data := connection.recv(4096):
            received += data


def run_statement(port: int, outcome: list[str]) -> None:
    try:
        with neo4j.GraphDatabase.driver(f"bolt://127.0.0.1:{port}") as driver, driver.session() as session:
            session.run("RETURN 1").consume()
    except Exception as exc:  # noqa: BLE001 — every error is an end
        outcome.append(f"with {type(exc).__name__}: {exc}")
    else:
        outcome.append("without an error")


def main() -> int:
    print(f"neo4j {neo4j.__version__} on Python {platform.python_version()}")
    listener = socket.create_server(("127.0.0.1", 0))
    received = bytearray()
    outcome: list[str] = []
    server = threading.Thread(target=serve, args=(listener, received), daemon=True)
    statement = threading.Thread(
        target=run_statement,
        args=(listener.getsockname()[1], outcome),
        daemon=True,
    )
    before = time.process_time()
    server.start()
    statement.start()
    statement.join(LIMIT)
    used = time.process_time() - before

    if outcome:
        server.join(1)  # It has read everything once the driver has closed the connection.

    if PULL not in received:
        print(f"no result: the driver sent no PULL, and ended {outcome[0] if outcome else 'not at all'}")

        return 1

    if outcome:
        print(f"no loop: the statement ended {outcome[0]}")

        return 0

    print(f"loop: the statement has run for {LIMIT} s and used {used:.1f} s of processor time, now in")
    traceback.print_stack(sys._current_frames()[statement.ident], limit=8, file=sys.stdout)

    return 3


if __name__ == "__main__":
    raise SystemExit(main())
