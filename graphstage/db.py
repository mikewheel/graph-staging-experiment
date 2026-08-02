"""The database side: settings, the ledger, and transactional apply. (SPEC §7.)

The ledger is a singleton `(:_StagingMeta {applied_ref})`. Apply is one
transaction:

1. Compare-and-swap: `MATCH (m:_StagingMeta) WHERE m.applied_ref = $from
   SET m.applied_ref = $to` — update count != 1 -> abort. A stale plan
   physically cannot fire.
2. Execute the plan's statements in phase order.
3. Commit — graph and ledger move together, or neither moves.

Foreign-data contract: properties the compiler never wrote are preserved and
ignored (SetProps is `SET n += $set`); foreign EDGES block managed deletes
loudly (DeleteNode is plain DELETE, never DETACH). The asymmetry is
intentional and documented.

Settings come from .env / the environment (LOCAL_NEO4J_URI / _USER /
_PASSWORD). Inside a container, "localhost" means the container itself, so a
local-host URI is rewritten to Docker's host alias.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

from .plan import Plan

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0"}
DOCKER_HOST_ALIAS = "host.docker.internal"


@dataclass(frozen=True)
class Neo4jSettings:
    uri: str
    user: str
    password: str
    rewritten: bool  # True when the host was swapped for Docker's alias


def in_container() -> bool:
    return os.environ.get("IN_CONTAINER") == "1" or Path("/.dockerenv").exists()


def resolve_settings(env_file: str | os.PathLike | None = None) -> Neo4jSettings:
    """Read Neo4j settings from the environment, falling back to `env_file`
    (or ./.env). Real environment variables win over the file."""
    load_dotenv(env_file or Path.cwd() / ".env")
    uri = os.environ.get("LOCAL_NEO4J_URI", "neo4j://127.0.0.1:7687")
    user = os.environ.get("LOCAL_NEO4J_USER", "neo4j")
    password = os.environ.get("LOCAL_NEO4J_PASSWORD", "")

    rewritten = False
    parts = urlsplit(uri)
    if in_container() and parts.hostname in LOCAL_HOSTS:
        netloc = f"{DOCKER_HOST_ALIAS}:{parts.port or 7687}"
        uri = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        rewritten = True

    return Neo4jSettings(uri=uri, user=user, password=password, rewritten=rewritten)


def init_ledger(driver, repo, ref, database: str | None = None) -> Plan:
    """`gse apply --init <ref>`: bootstrap the ledger / cold start.

    Creates the `_key`-uniqueness constraint on :_Staged, materializes `ref`,
    emits the whole graph as creates, applies it, and stamps the
    (:_StagingMeta) singleton with applied_ref = <sha of ref>. Refuses if a
    ledger already exists."""
    raise NotImplementedError("milestone M7")


def apply_plan(driver, plan: Plan, database: str | None = None) -> None:
    """CAS + transaction (SPEC §7). Refuses any plan containing a
    CompileError (PlanUnappliable), and any plan whose from_ref does not
    match the ledger (StalePlanError). On refusal nothing is written."""
    raise NotImplementedError("milestone M7")
