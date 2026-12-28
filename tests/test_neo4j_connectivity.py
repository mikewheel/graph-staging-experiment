"""One round trip to the database, and the rule on which database that is.

The round trip skips, with an explanation, when no database is named or none
answers, so the rest of the suite stays useful offline.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.support import database


@pytest.mark.neo4j
def test_round_trip(neo4j_driver):
    with neo4j_driver.session() as session:
        assert session.run("RETURN 1 AS ok").single()["ok"] == 1


def test_no_database_is_wiped_unless_one_is_named(monkeypatch, tmp_path):
    """The settings default to the local port 7687, so a server that happens
    to listen there would lose its data to `just test`."""
    connect = MagicMock()
    monkeypatch.chdir(tmp_path)  # away from a `.env` that names one
    monkeypatch.setattr(database, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(database.settings, "connect", connect)
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.delenv("NEO4J_DATABASE", raising=False)
    monkeypatch.delenv("GRAPHSTAGE_NEEDS_NEO4J", raising=False)

    with pytest.raises(pytest.skip.Exception, match="NEO4J_URI names no database"):
        next(database.driver_to_wipe())

    connect.assert_not_called()
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:1")
    next(database.driver_to_wipe())

    connect.assert_called_once()


def test_no_database_is_wiped_when_the_settings_name_another_than_the_default_one(
    monkeypatch,
    tmp_path,
):
    """The tests use the default database of the server, so they would wipe one
    that the settings do not name."""
    connect = MagicMock()
    monkeypatch.setattr(database, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(database.settings, "connect", connect)
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:1")
    monkeypatch.setenv("NEO4J_DATABASE", "refuges")
    monkeypatch.delenv("GRAPHSTAGE_NEEDS_NEO4J", raising=False)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(pytest.skip.Exception, match="NEO4J_DATABASE is set"):
        next(database.driver_to_wipe())

    connect.assert_not_called()


@pytest.mark.parametrize(
    "needed, outcome",
    [("", pytest.skip.Exception), ("1", pytest.fail.Exception)],
)
def test_a_database_that_does_not_answer_is_a_failure_where_one_is_needed(
    monkeypatch,
    needed,
    outcome,
):
    """Otherwise a workflow whose database did not start would pass."""
    pytest.importorskip("neo4j")
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:1")
    monkeypatch.setenv("NEO4J_DATABASE", "")
    monkeypatch.setenv("GRAPHSTAGE_NEEDS_NEO4J", needed)

    with pytest.raises(outcome, match="Neo4j is not reachable at bolt://127.0.0.1:1"):
        next(database.driver_to_wipe())
