from __future__ import annotations

import pytest

from tests.support.fixture_repo import FixtureRepo, build_fixture_repo
from tests.support.neo4j_env import resolve_settings


@pytest.fixture(scope="session")
def fixture_repo(tmp_path_factory) -> FixtureRepo:
    """The fixture repo, built fresh in a temp dir for this test session.

    Identical to what `make fixture` builds (same SHAs — commits are
    reproducible), just kept out of the working tree.
    """
    return build_fixture_repo(tmp_path_factory.mktemp("fixture") / "people-and-teams")


@pytest.fixture(scope="session")
def neo4j_driver():
    """A live Neo4j driver, or a skip that explains itself."""
    neo4j = pytest.importorskip("neo4j")
    settings = resolve_settings()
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
