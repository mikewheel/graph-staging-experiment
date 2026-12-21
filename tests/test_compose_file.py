"""docker-compose.yml publishes its ports on the loopback address only.

debugpy runs code for whoever connects, and the password of the bundled Neo4j
and the token of Jupyter Lab are written in this repository.
"""

from __future__ import annotations

from pathlib import Path

import yaml

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "docker-compose.yml"


def test_every_published_port_is_bound_to_loopback():
    services = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]
    published = [
        f"{name}: {port}"
        for name, service in services.items()
        for port in service.get("ports", ())
    ]
    exposed = [
        entry
        for entry in published
        if ": 127.0.0.1:" not in entry
    ]

    assert published
    assert exposed == []
