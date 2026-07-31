"""Reads your Neo4j settings from .env — and repoints them when inside Docker.

Inside a container, "localhost" means the container itself, not your machine.
Docker provides the alias host.docker.internal for "the machine running
Docker", so when we detect we're in a container and the URI points at a local
host, we swap the hostname and leave everything else alone.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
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


def resolve_settings() -> Neo4jSettings:
    load_dotenv(REPO_ROOT / ".env")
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
