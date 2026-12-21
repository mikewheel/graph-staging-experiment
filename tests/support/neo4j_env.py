"""Test-suite shim over graphstage.db — one source of truth for Neo4j settings.

Reads the repo's .env explicitly (tests may run from any cwd) and applies the
same inside-Docker host rewrite the library uses: within a container,
"localhost" means the container itself, so a local-host URI is repointed at
Docker's host.docker.internal alias.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from graphstage.db import DOCKER_HOST_ALIAS, LOCAL_HOSTS, Neo4jSettings, in_container

REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_settings() -> Neo4jSettings:
    from graphstage.db import resolve_settings as _resolve

    return _resolve(env_file=REPO_ROOT / ".env")


def driver_to_wipe(neo4j) -> Iterator:
    """A live driver for the database tests, closed after use, or a skip that
    explains itself. `neo4j` is the driver's module.

    The tests delete everything in the database they reach. With no address
    given, `resolve_settings` falls back to the local default port, where
    somebody's own database may listen."""
    import pytest

    settings = resolve_settings()

    if not os.environ.get("LOCAL_NEO4J_URI"):
        pytest.skip("LOCAL_NEO4J_URI names no database that these tests may wipe")

    driver = neo4j.GraphDatabase.driver(
        settings.uri,
        auth=(settings.user, settings.password),
        connection_timeout=5,
    )

    try:
        driver.verify_connectivity()
    except Exception as exc:
        driver.close()
        pytest.skip(f"Neo4j is not reachable at {settings.uri}: {exc}")

    yield driver
    driver.close()


__all__ = [
    "DOCKER_HOST_ALIAS",
    "LOCAL_HOSTS",
    "Neo4jSettings",
    "REPO_ROOT",
    "driver_to_wipe",
    "in_container",
    "resolve_settings",
]
