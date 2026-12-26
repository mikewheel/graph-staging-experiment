from __future__ import annotations

import pytest

from tests.support import database


@pytest.fixture(scope="session")
def fixture_repo(tmp_path_factory):
    """The demo repository, built in a temporary folder. The commits have the
    same ids on every build."""
    from tests.support.fixture_repo import build_fixture_repo

    return build_fixture_repo(tmp_path_factory.mktemp("fixture") / "people-and-teams")


@pytest.fixture
def evaluated(monkeypatch):
    """The paths of the candidates that compilers evaluate from here on, in
    order. The second evaluation of one is not counted."""
    from graphstage.twice import Evaluator

    paths = []
    facts_of = Evaluator.facts_of

    def noted(self, signature, candidate, parent):
        paths.append(candidate.path)

        return facts_of(self, signature, candidate, parent)

    monkeypatch.setattr(Evaluator, "facts_of", noted)

    return paths


@pytest.fixture(scope="session")
def neo4j_driver():
    """A driver for the database that the tests may wipe, or a skip."""
    pytest.importorskip("neo4j")

    yield from database.driver_to_wipe()


@pytest.fixture()
def db(neo4j_driver):
    """The driver, with an empty database before and after the test. The
    constraints of an earlier load stay."""
    database.run(neo4j_driver, "MATCH (n) DETACH DELETE n")
    yield neo4j_driver
    database.run(neo4j_driver, "MATCH (n) DETACH DELETE n")


@pytest.fixture()
def new_db(db):
    """The database as a new one is, without the constraints of graphstage."""
    from graphstage.constraints import UNIQUE

    for name in UNIQUE:
        database.run(db, f"DROP CONSTRAINT {name} IF EXISTS")
        database.run(db, f"DROP INDEX {name} IF EXISTS")

    return db
