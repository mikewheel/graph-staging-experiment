"""Test-suite shim over graphstage.db — one source of truth for Neo4j settings.

Reads the repo's .env explicitly (tests may run from any cwd) and applies the
same inside-Docker host rewrite the library uses: within a container,
"localhost" means the container itself, so a local-host URI is repointed at
Docker's host.docker.internal alias.
"""

from __future__ import annotations

from pathlib import Path

from graphstage.db import DOCKER_HOST_ALIAS, LOCAL_HOSTS, Neo4jSettings, in_container

REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_settings() -> Neo4jSettings:
    from graphstage.db import resolve_settings as _resolve

    return _resolve(env_file=REPO_ROOT / ".env")


__all__ = [
    "DOCKER_HOST_ALIAS",
    "LOCAL_HOSTS",
    "Neo4jSettings",
    "REPO_ROOT",
    "in_container",
    "resolve_settings",
]
