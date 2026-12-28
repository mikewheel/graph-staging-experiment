"""docker-compose.yml publishes its ports on the loopback address only, takes
the release of its Neo4j from the `neo4j` recipe, and keeps the settings of
graphstage away from its server.

debugpy runs code for whoever connects, and the password of the bundled Neo4j
and the token of Jupyter Lab are written in this repository.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.yml"
JUSTFILE = ROOT / "justfile"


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


def test_the_neo4j_recipe_sets_the_variable_that_names_the_release_of_the_bundled_neo4j():
    """`just neo4j 5.1.0` starts that release. Under another name for the
    variable it would start `neo4j:5`, and the database tests would pass
    against a release that nobody meant."""
    services = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]
    recipe = JUSTFILE.read_text(encoding="utf-8").partition("\nneo4j tag=")[2].partition("\n\n")[0]

    assert services["neo4j"]["image"] == "neo4j:${NEO4J_TAG:-5}"
    assert recipe.startswith('"5":\n    NEO4J_TAG={{ tag }} {{ compose }} ')
    assert recipe.endswith(" neo4j")


def test_the_bundled_neo4j_gets_no_variable_that_its_image_cannot_read():
    """The image takes each `NEO4J_*` variable for a setting of the server. It
    does not start with the `NEO4J_URI` of a `.env`."""
    service = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]["neo4j"]
    names = [
        name
        for name in service["environment"]
        if name.startswith("NEO4J_")
    ]

    assert names == ["NEO4J_AUTH"]
    assert "env_file" not in service
