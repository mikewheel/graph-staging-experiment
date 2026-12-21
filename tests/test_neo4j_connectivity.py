"""One round trip to the database, and the rule on which database that is.

The round trip skips, with an explanation, when no database is named or none
answers, so the rest of the suite stays useful offline.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.support import neo4j_env


@pytest.mark.neo4j
def test_round_trip(neo4j_driver):
    with neo4j_driver.session() as session:
        assert session.run("RETURN 1 AS ok").single()["ok"] == 1


def test_no_database_is_wiped_unless_one_is_named(monkeypatch, tmp_path):
    """The settings default to the local port 7687, so a server that happens
    to listen there would lose its data to `just test`."""
    neo4j = MagicMock()
    monkeypatch.setattr(neo4j_env, "REPO_ROOT", tmp_path)
    monkeypatch.delenv("LOCAL_NEO4J_URI", raising=False)

    with pytest.raises(pytest.skip.Exception, match="LOCAL_NEO4J_URI names no database"):
        next(neo4j_env.driver_to_wipe(neo4j))

    neo4j.GraphDatabase.driver.assert_not_called()
    monkeypatch.setenv("LOCAL_NEO4J_URI", "bolt://127.0.0.1:1")
    next(neo4j_env.driver_to_wipe(neo4j))

    neo4j.GraphDatabase.driver.assert_called_once()
