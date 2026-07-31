"""One green test: this environment can talk to your local Neo4j.

Skips (with an explanation) instead of failing when the database is down,
so the diff-layer suite stays useful offline.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.neo4j


def test_round_trip(neo4j_driver):
    with neo4j_driver.session() as session:
        assert session.run("RETURN 1 AS ok").single()["ok"] == 1
