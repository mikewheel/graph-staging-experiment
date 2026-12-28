#!/usr/bin/env python
"""Can this environment reach your local Neo4j?

Reads .env, rewrites the host if we're inside Docker, connects, and runs a
couple of read-only queries. Exits 0 on success, 1 with a checklist on failure.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from neo4j import GraphDatabase  # noqa: E402

from tests.support.database import resolve_settings  # noqa: E402


def main() -> int:
    settings = resolve_settings()
    note = "  (host rewritten for Docker)" if settings.rewritten else ""
    name = f"database {settings.database}" if settings.database else "the default database"
    print(f"Connecting to {settings.uri}, {name}, as {settings.user}{note}")

    try:
        with GraphDatabase.driver(
            settings.uri,
            auth=(settings.user, settings.password),
            connection_timeout=5,
        ) as driver:
            driver.verify_connectivity()

            with driver.session(database=settings.database) as session:
                ok = session.run("RETURN 1 AS ok").single()["ok"]
                count = session.run("MATCH (n) RETURN count(n) AS c").single()["c"]
    except Exception as exc:  # noqa: BLE001 — we want the checklist on any failure
        print(f"FAILED: {type(exc).__name__}: {exc}\n")
        print("Checklist:")
        print("  - Is Neo4j actually running on your machine?")
        print("  - Do the values in .env match it? (see .env.example)")
        print("  - From inside Docker, 'localhost' can't work; this script rewrites")
        print("    it to host.docker.internal automatically, if IN_CONTAINER=1 is set")
        print("    (docker-compose.yml sets it) or /.dockerenv exists.")

        return 1

    print(f"Connected. RETURN 1 -> {ok}. The graph currently holds {count} node(s).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
