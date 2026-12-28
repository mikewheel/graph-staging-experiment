"""Which database graphstage writes to, and the connection to it.

The settings are the environment variables NEO4J_URI, NEO4J_USERNAME,
NEO4J_PASSWORD and NEO4J_DATABASE, which `cypher-shell` reads too, or the lines
of a `.env` file under these names.
"""

from __future__ import annotations

import errno
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BOLT_SCHEMES = ("neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc")
DEFAULT_PORT = 7687
LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
DOCKER_HOST_ALIAS = "host.docker.internal"
CONNECTION_TIMEOUT = 10  # seconds

"""
The driver logs a lost connection as well as raising it, and it logs the
server's note about a label that the database does not have yet. In a program
without logging, Python would print these records to stderr.
"""
_SILENT = logging.NullHandler()


@dataclass(frozen=True)
class Neo4jSettings:
    """`uri` holds a scheme, a host and a port and nothing else, so a message
    can show it."""

    uri: str
    user: str
    password: str = field(repr=False)
    rewritten: bool  # True when the host was swapped for Docker's alias
    database: str | None = None  # None for the default database of the server


def in_container() -> bool:
    return os.environ.get("IN_CONTAINER") == "1" or Path("/.dockerenv").exists()


def resolve_settings(
    env_file: str | os.PathLike | None = None,
) -> Neo4jSettings:
    """The settings from the environment, and from `env_file` (or ./.env) for a
    variable that the environment lacks. Settings read from a file are put into
    the environment, so they win over the file of a later call.

    Inside a container a local host is the container itself, so it is replaced
    with Docker's alias for the host machine. Raises ValueError for an address
    that cannot be used, and FileNotFoundError for an `env_file` that is not
    there."""
    if env_file is not None and not Path(env_file).is_file():
        raise FileNotFoundError(errno.ENOENT, "there is no such file with settings", str(env_file))

    load_dotenv(env_file or Path.cwd() / ".env")
    scheme, host, port = _read_address(os.environ.get("NEO4J_URI", "neo4j://127.0.0.1:7687"))
    rewritten = in_container() and host in LOCAL_HOSTS

    if rewritten:
        host = DOCKER_HOST_ALIAS

    return Neo4jSettings(
        uri=f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}",
        user=os.environ.get("NEO4J_USERNAME", "neo4j"),
        password=os.environ.get("NEO4J_PASSWORD", ""),
        rewritten=rewritten,
        database=os.environ.get("NEO4J_DATABASE") or None,
    )


def _read_address(uri: str) -> tuple[str, str, int]:
    """The scheme, the host and the port of an address.

    An address with anything else in it can hold a password, so the refusal
    does not quote it. An empty host would reach the local machine, and an
    empty port or a 0 the port 7687."""
    try:
        parts = urlsplit(uri)
        host, port = parts.hostname, parts.port
        (host or "").encode("idna")  # as the look-up of the name does
    except ValueError:
        host = port = None

    if (
        not host
        or parts.scheme not in BOLT_SCHEMES
        or port == 0
        or parts.netloc.endswith(":")
        or parts.path not in ("", "/")
        or any(mark in uri for mark in "@?#")
    ):
        raise ValueError(
            "NEO4J_URI must hold a scheme, a host and a port, such as "
            f"bolt://localhost:{DEFAULT_PORT}, and nothing else. The scheme is one of "
            f"{', '.join(BOLT_SCHEMES)}, and the port can be left out when it is {DEFAULT_PORT}. "
            "The user and the password go into NEO4J_USERNAME and NEO4J_PASSWORD"
        )

    return parts.scheme, host, port or DEFAULT_PORT


def connect(settings: Neo4jSettings):
    """A driver for the server, which the caller closes. The connection is made
    by the first statement. A driver has no database of its own, so what is
    called with it takes `settings.database` as well."""
    import neo4j

    logging.getLogger("neo4j").addHandler(_SILENT)

    return neo4j.GraphDatabase.driver(
        settings.uri,
        auth=(settings.user, settings.password),
        connection_timeout=CONNECTION_TIMEOUT,
    )
