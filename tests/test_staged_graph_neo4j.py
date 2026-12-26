"""Reading the graph that graphstage wrote, and removing it.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import pytest

from graphstage import staged
from graphstage.constraints import UNIQUE
from graphstage.db import (
    Cleared,
    apply_plan,
    clear_graph,
    read_graph,
    read_ledger,
)
from graphstage.errors import ApplyError, ApplyInterrupted, LedgerError, StalePlanError
from graphstage.model import NodeRecord, Snapshot
from tests.support.database import (
    FIRST,
    HERON_WALK,
    OTTER_LOOP,
    QUILLBROOK,
    TAMBERLY,
    ScriptedServer,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_at,
    ledger_props,
    run,
    second_plan,
    server_error,
    tracks,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]


# --- reading ------------------------------------------------------------------


def test_the_graph_is_read_as_it_was_loaded(db):
    assert read_graph(db) == staged.StagedGraph(None, Snapshot(), ())

    apply_plan(db, first_plan())
    found = read_graph(db)

    assert found.graph == FIRST
    assert found.ledger == read_ledger(db)
    assert found.strays == ()


def test_what_other_programs_wrote_on_a_staged_node_is_read_and_the_rest_is_not(
    db,
):
    apply_plan(db, first_plan())
    run(db, "MATCH (n:_Staged {_key: $key}) SET n:Surveyed, n.grid_cell = 'C4'", key=QUILLBROOK)
    run(db, "MATCH (n:_Staged {_key: $key}) CREATE (n)-[:NEAR]->(:Village {_key: 'village'})", key=QUILLBROOK)
    run(db, "MATCH (n:_Staged {_key: $key}) CREATE (n)-[:NEAR]->(n)", key=QUILLBROOK)
    found = read_graph(db).graph

    assert found.nodes[QUILLBROOK] == NodeRecord(
        {"Refuge", "Surveyed"},
        {**FIRST.nodes[QUILLBROOK].props, "grid_cell": "C4"},
    )
    assert found.nodes.keys() == FIRST.nodes.keys()
    assert found.edges == FIRST.edges


def test_a_value_that_no_commit_can_hold_is_read_as_unequal_to_all_of_them(db):
    apply_plan(db, first_plan(tracks(1, start="x")))
    run(db, "MATCH (n:_Staged) SET n.start = point({x: 1, y: 2}), n.at = datetime('2026-01-01T00:00[Europe/Oslo]')")
    props = read_graph(db).graph.nodes["track-00001"].props

    assert "POINT" in repr(props["start"]).upper()
    assert repr(props["at"]) == "2026-01-01T00:00:00.000000000[Europe/Oslo]"


def test_what_a_snapshot_cannot_hold_is_described(db):
    apply_plan(db, first_plan())
    run(db, "MATCH (a:_Staged)-[:HAS_TRACK]->(b) CREATE (a)-[:HAS_TRACK {_staged: true}]->(b)")
    run(db, "MATCH (a:_Staged:Agency) CREATE (a)-[:FUNDS {_staged: true}]->(:Office {_key: 'office'})")
    run(db, "CREATE (:_Staged {name: 'nobody'})")
    (keyless,) = run(db, "MATCH (n:_Staged) WHERE n._key IS NULL RETURN elementId(n) AS id")
    (funds,) = run(db, "MATCH ()-[r:FUNDS]->() RETURN elementId(r) AS id")
    tracks = run(db, "MATCH ()-[r:HAS_TRACK]->() RETURN elementId(r) AS id")
    found = read_graph(db)
    again = f"({QUILLBROOK})-[HAS_TRACK]->({OTTER_LOOP}) is there again, as the relationship"
    (copy,) = {stray for stray, _ in found.strays} & {row["id"] for row in tracks}

    assert set(found.strays) == {
        (keyless["id"], f"the node {keyless['id']} has the label _Staged and no key in _key"),
        (funds["id"], f"({TAMBERLY})-[FUNDS]->(office) has graphstage's mark and an end that is no node of the graph"),
        (copy, f"{again} {copy}"),
    }
    assert found.graph == FIRST


@pytest.mark.parametrize("edit", ["REMOVE n._key", "SET n._key = 7", "SET n._key = ['refuge']"])
def test_a_node_whose_key_was_taken_away_is_described_with_its_relationships(
    db,
    edit,
):
    """The statement names the node before the edit, which is what the
    relationships of the first graph lead to and from."""
    apply_plan(db, first_plan())
    (row,) = run(db, f"MATCH (n:_Staged {{_key: $key}}) {edit} RETURN elementId(n) AS id", key=QUILLBROOK)
    found = read_graph(db)

    assert found.graph == Snapshot(
        {
            key: node
            for key, node in FIRST.nodes.items()
            if key != QUILLBROOK
        },
        {
            edge: props
            for edge, props in FIRST.edges.items()
            if edge[0] != QUILLBROOK
        },
    )
    assert {
        line
        for _, line in found.strays
    } == {
        f"the node {row['id']} has the label _Staged and no key in _key",
        f"({row['id']})-[HAS_TRACK]->({OTTER_LOOP}) has graphstage's mark and an end that is no node of the graph",
        f"({row['id']})-[MANAGED_BY]->({TAMBERLY}) has graphstage's mark and an end that is no node of the graph",
    }


def test_a_key_that_two_nodes_have_is_described(new_db):
    """Somebody dropped the constraint that holds the keys unique."""
    apply_plan(new_db, first_plan())
    run(new_db, "DROP CONSTRAINT graphstage_staged_key")
    run(new_db, "CREATE (:_Staged:Refuge {_key: $key, name: 'Quillbrook'})", key=QUILLBROOK)
    ((_, stray),) = read_graph(new_db).strays

    assert stray.endswith(f" has the key {QUILLBROOK} of another node")


def test_a_load_that_ran_during_the_read_is_noticed(db, monkeypatch):
    """The nodes would be of one commit and the relationships of the next."""
    apply_plan(db, first_plan())
    read_edges = staged._read_edges

    def read_after_the_load(tx):
        apply_plan(db, second_plan())

        return read_edges(tx)

    with monkeypatch.context() as patch:
        patch.setattr(staged, "_read_edges", read_after_the_load)

        with pytest.raises(StalePlanError, match="read it again"):
            read_graph(db)

    assert HERON_WALK in read_graph(db).graph.nodes


def test_what_somebody_deletes_during_the_read_is_left_out():
    """The server finds a node or a relationship, and by the time it reads what
    is on it, another session has deleted it."""
    server = ScriptedServer(ledger_at("first"))
    ends = {"id": "5:x:1", "src": QUILLBROOK, "dst": TAMBERLY, "src_id": "4:x:1", "dst_id": "4:x:2"}
    server.answers = {
        "MATCH (n:_Staged) RETURN elementId(n)": [
            {"id": "4:x:1", "labels": ["_Staged", "Refuge"], "props": {"_key": QUILLBROOK}},
            {"id": "4:x:2", "labels": [], "props": {}},
        ],
        "MATCH (a)-[r]->(b)": [
            {"staged": True, "type": "MANAGED_BY", "props": {}, **ends},
            {"staged": False, "type": None, "props": {}, **ends},
        ],
    }
    found = read_graph(server)

    assert found.graph == Snapshot({QUILLBROOK: NodeRecord({"Refuge"}, {})})
    assert found.strays == ()


# --- removing -----------------------------------------------------------------


def test_clearing_removes_the_graph_and_the_ledger_and_nothing_else(db):
    apply_plan(db, first_plan())
    run(db, "MATCH (n:_Staged:Agency) CREATE (n)-[:FUNDS]->(:Office {name: 'x'})-[:NEAR]->(:Village {name: 'y'})")

    assert clear_graph(db) == Cleared(nodes=4, foreign_relationships=1)
    assert contents(db) == (
        [(["Office"], [("name", "'x'")]), (["Village"], [("name", "'y'")])],
        [("x", "NEAR", "y", [])],
    )
    assert ledger_props(db) is None
    assert {
        row["name"]
        for row in run(db, "SHOW CONSTRAINTS YIELD name")
    } >= UNIQUE.keys()

    assert clear_graph(db) == Cleared(nodes=0, foreign_relationships=0)

    apply_plan(db, first_plan())

    assert read_graph(db).graph == FIRST


def test_a_large_graph_is_removed_in_parts_and_a_stop_leaves_the_rest(
    db,
    monkeypatch,
):
    monkeypatch.setattr(staged, "CLEAR_ROWS", 4)
    apply_plan(db, first_plan(tracks(*range(10))))
    run(db, "MATCH (n:_Staged) CREATE (:Survey)-[:SURVEYED]->(n)")
    run(db, "MATCH (a:_Staged), (b:_Staged) WHERE a._key < b._key CREATE (a)-[:NEAR]->(b)")
    answers = iter([False, False, True])

    with pytest.raises(ApplyInterrupted, match="interrupted; run `gse clear` again"):
        clear_graph(db, stopped=lambda: next(answers))

    assert ledger_props(db) is None
    assert len(read_graph(db).graph.nodes) == 2

    with pytest.raises(LedgerError, match="2 node.s. with the label _Staged .* `gse clear`"):
        apply_plan(db, first_plan())

    assert clear_graph(db) == Cleared(nodes=2, foreign_relationships=3)


def test_a_removal_that_the_server_lacks_the_memory_for_goes_on_in_smaller_parts(
    db,
    monkeypatch,
):
    """Here the memory is enough for two nodes at a time."""
    import neo4j

    apply_plan(db, first_plan(tracks(*range(10))))
    send = neo4j.Transaction.run
    tried = []

    def run_with_little_memory(tx, query, parameters=None):
        rows = (parameters or {}).get("rows")

        if rows is not None:
            tried.append(rows)

            if rows > 2:
                raise server_error("Neo.TransientError.General.MemoryPoolOutOfMemoryError")

        return send(tx, query, parameters)

    monkeypatch.setattr(staged, "CLEAR_ROWS", 9)
    monkeypatch.setattr(neo4j.Transaction, "run", run_with_little_memory)

    assert clear_graph(db) == Cleared(nodes=10, foreign_relationships=0)
    assert tried[:3] == [9, 4, 2]


def test_a_removal_that_fails_says_how_to_go_on():
    server = ScriptedServer(
        ledger_at("first"),
        errors={"MATCH (n:_Staged)": [server_error("Neo.TransientError.General.OutOfMemoryError")] * 20},
    )

    with pytest.raises(ApplyError, match="run `gse clear` again to remove what is left of the graph$"):
        clear_graph(server)


def test_the_relationships_of_all_parts_are_counted_once(db, monkeypatch):
    monkeypatch.setattr(staged, "CLEAR_ROWS", 4)
    apply_plan(db, first_plan(tracks(*range(10))))
    run(db, "MATCH (a:_Staged), (b:_Staged) WHERE a._key < b._key CREATE (a)-[:NEAR]->(b)")

    assert clear_graph(db) == Cleared(nodes=10, foreign_relationships=45)


@pytest.mark.parametrize(
    "edit",
    ["SET m.applied_ref = 'main'", "REMOVE m.compile_version", "CREATE (:_StagingMeta {applied_ref: 'main'})"],
)
def test_clearing_takes_a_ledger_that_no_load_can_start_from(db, edit):
    apply_plan(db, first_plan())
    run(db, f"MATCH (m:_StagingMeta) {edit}")
    clear_graph(db)
    apply_plan(db, first_plan())

    assert contents(db) == contents_of(FIRST)
    assert read_ledger(db).applied_ref == commit_id("first")


def test_clearing_stops_when_a_first_load_begins_in_between(db):
    """The ledger went with the first part, and the staged nodes with the
    others."""
    clear_graph(db)
    begun = []

    def load() -> bool:
        if not begun:
            begun.append(apply_plan(db, first_plan()))

        return False

    with pytest.raises(LedgerError, match="a first load began while the graph was removed"):
        clear_graph(db, stopped=load)

    assert contents(db) == contents_of(FIRST)
