from __future__ import annotations

import pytest

from tests.support.fixture_repo import FixtureRepo, build_fixture_repo
from tests.support.neo4j_env import resolve_settings


@pytest.fixture(scope="session")
def fixture_repo(tmp_path_factory) -> FixtureRepo:
    """The fixture repo in the default identity regime — People proposes
    FieldIdentity("id") — built fresh in a temp dir for this test session.

    Identical to what `just fixture` builds (same SHAs — commits are
    reproducible), just kept out of the working tree.
    """
    return build_fixture_repo(tmp_path_factory.mktemp("fixture") / "people-and-teams")


@pytest.fixture(scope="session")
def path_identity_repo(tmp_path_factory) -> FixtureRepo:
    """The Phase B parametrization variant: manifests/people.py makes no
    identity proposal, so people fall to the repo default, PathIdentity.

    Same commit plan, same messages, same timestamps as `fixture_repo`; the
    only blob that differs anywhere is manifests/people.py. Expected graph
    outcomes for Phase B differ between the two regimes *by design*.
    """
    return build_fixture_repo(
        tmp_path_factory.mktemp("fixture-path-identity") / "people-and-teams",
        people_identity=None,
    )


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
