"""Relationships of other programs on staged nodes: a plan creates, changes and
deletes its own beside them, and `foreign_relationships` says what happens when
the plan deletes the node.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import threading
from contextlib import suppress

import pytest

from graphstage.db import ForeignRelationship, apply_plan, read_graph, read_ledger
from graphstage.errors import ApplyInterrupted, ForeignRelationships
from graphstage.model import NodeRecord, Snapshot
from tests.support.database import (
    FERNHOLLOW,
    FIRST,
    OTTER_LOOP,
    QUILLBROOK,
    SECOND,
    TAMBERLY,
    ScriptedServer,
    call_before,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_at,
    plan_between,
    run,
    second_plan,
    tracks,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]

REMOVED = f"MATCH (gone:_Staged {{_key: '{FERNHOLLOW}'}}) "  # the node that the second plan deletes
SURVEY = REMOVED + "CREATE (gone)<-[:SURVEYED {year: 2025}]-(:Survey {name: 'spring count'})"


def others(driver) -> list[tuple[str, str, str]]:
    """The relationships without graphstage's mark."""
    return sorted(
        (row["a"], row["type"], row["b"])
        for row in run(
            driver,
            "MATCH (a)-[r]->(b) WHERE r._staged IS NULL RETURN coalesce(a._key, a.name) AS a, "
            "type(r) AS type, coalesce(b._key, b.name) AS b",
        )
    )


def refused(driver, plan, **options: object) -> ForeignRelationships:
    """The refusal of a plan, once nothing has changed."""
    before = (contents(driver), read_ledger(driver))

    with pytest.raises(ForeignRelationships) as raised:
        apply_plan(driver, plan, **options)

    assert (contents(driver), read_ledger(driver)) == before

    return raised.value


# --- on nodes that stay -------------------------------------------------------


def test_relationships_of_other_programs_outlive_a_plan_that_changes_their_twins(
    db,
):
    """Each stands between the same two nodes as one of the plan's own and has
    its type. The plan creates one, changes one and deletes one."""
    old = Snapshot(
        FIRST.nodes,
        {(QUILLBROOK, "NEAR", FERNHOLLOW): {"miles": 3}, (QUILLBROOK, "FUNDS", TAMBERLY): {}},
    )
    new = Snapshot(
        FIRST.nodes,
        {(QUILLBROOK, "NEAR", FERNHOLLOW): {"miles": 4}, (FERNHOLLOW, "HAS_TRACK", OTTER_LOOP): {}},
    )
    twins = [
        (FERNHOLLOW, "HAS_TRACK", OTTER_LOOP),
        (QUILLBROOK, "FUNDS", TAMBERLY),
        (QUILLBROOK, "NEAR", FERNHOLLOW),
    ]
    apply_plan(db, first_plan(old))

    for src, rel, dst in twins:
        run(
            db,
            f"MATCH (a:_Staged {{_key: $src}}), (b:_Staged {{_key: $dst}}) CREATE (a)-[:{rel} {{by: 'x'}}]->(b)",
            src=src,
            dst=dst,
        )

    apply_plan(db, plan_between(("first", old), ("second", new)))

    assert read_graph(db).graph == new
    assert others(db) == twins
    assert run(db, "MATCH ()-[r {by: 'x'}]->() RETURN properties(r) AS props")[0]["props"] == {"by": "x"}


def test_a_relationship_on_a_node_that_stays_does_not_stop_a_plan(db):
    apply_plan(db, first_plan())
    run(db, "MATCH (n:_Staged {_key: $key}) CREATE (n)-[:SEEN_BY]->(:Person {name: 'Ada'})", key=QUILLBROOK)
    apply_plan(db, second_plan())

    assert others(db) == [(QUILLBROOK, "SEEN_BY", "Ada")]


# --- on nodes that the plan deletes: "fail" -----------------------------------


@pytest.mark.parametrize(
    "write, shown",
    [
        (REMOVED + "CREATE (gone)<-[:SURVEYED]-(:Survey)", "]->(refuge-fernhollow)"),
        (REMOVED + "CREATE (gone)-[:FUNDS]->(:Office)", "(refuge-fernhollow)-[FUNDS]->("),
        (
            REMOVED + "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) CREATE (n)-[:NEAR]->(gone)",
            "(refuge-quillbrook)-[NEAR]->(refuge-fernhollow)",
        ),
        (
            REMOVED + "MATCH (n:_Staged:Agency) CREATE (gone)-[:MANAGED_BY]->(n)",
            "(refuge-fernhollow)-[MANAGED_BY]->(agency-tamberly-lands)",
        ),
        (REMOVED + "CREATE (gone)-[:NEAR]->(gone)", "(refuge-fernhollow)-[NEAR]->(refuge-fernhollow)"),
    ],
    ids=["in", "out", "from a staged node", "like a planned one", "to itself"],
)
def test_a_plan_that_deletes_a_node_with_a_foreign_relationship_is_refused(
    db,
    write,
    shown,
):
    apply_plan(db, first_plan())
    run(db, write)
    refusal = refused(db, second_plan())

    assert shown in str(refusal)
    assert "let them go with the nodes with `--foreign detach`; the graph and the ledger are" in str(refusal)
    assert (len(refusal.relationships), refusal.more) == (1, False)


def test_a_refusal_describes_the_node_at_the_other_end(db):
    apply_plan(db, first_plan())
    run(db, SURVEY)
    (found,) = refused(db, second_plan()).relationships
    (survey,) = run(db, "MATCH (s:Survey) RETURN elementId(s) AS id")

    assert found == ForeignRelationship(
        key=FERNHOLLOW,
        type="SURVEYED",
        outgoing=False,
        other=survey["id"],
        other_labels=("Survey",),
    )
    assert str(found) == f"(:Survey {survey['id']})-[SURVEYED]->({FERNHOLLOW})"


def test_a_refusal_comes_before_anything_of_a_load_in_parts_is_written(db):
    """The node is deleted in the last transaction."""
    apply_plan(db, first_plan())
    run(db, SURVEY)
    refused(db, second_plan(), transaction_rows=1)

    assert read_ledger(db).loading is None


def test_a_refusal_names_five_and_counts_the_rest(db):
    apply_plan(db, first_plan(tracks(*range(1, 8))))
    run(db, "MATCH (n:_Staged) CREATE (:Survey)-[:SURVEYED]->(n)")
    plan = plan_between(("first", tracks(*range(1, 8))), ("second", Snapshot()))
    refusal = refused(db, plan)

    assert "->(track-00005) and 2 more; delete those first" in str(refusal)
    assert "track-00006" not in str(refusal)
    assert (len(refusal.relationships), refusal.more) == (7, False)

    run(db, "MATCH (n:_Staged {_key: 'track-00001'}) UNWIND range(1, 200) AS i CREATE (:Survey)-[:SURVEYED]->(n)")
    refusal = refused(db, plan)

    assert "->(track-00001) and more than 95 more; delete" in str(refusal)
    assert (len(refusal.relationships), refusal.more) == (100, True)


@pytest.mark.parametrize("number", [50, 100, 101])
def test_a_relationship_between_two_deleted_nodes_counts_once_in_a_refusal(
    db,
    number,
):
    apply_plan(db, first_plan(tracks(1, 2)))
    run(
        db,
        "MATCH (a:_Staged {_key: 'track-00001'}), (b:_Staged {_key: 'track-00002'}) "
        "UNWIND range(1, $number) AS i CREATE (a)-[:NEAR]->(b)",
        number=number,
    )
    refusal = refused(db, plan_between(("first", tracks(1, 2)), ("second", Snapshot())))

    assert (len(refusal.relationships), refusal.more) == (min(number, 100), number > 100)


def test_a_marked_relationship_that_the_plan_does_not_know_is_in_the_way_as_well(
    db,
):
    """Somebody copied one of graphstage's own to another type."""
    apply_plan(db, first_plan())
    run(db, REMOVED + "CREATE (gone)-[:NEAR {_staged: true}]->(gone)")

    assert "(refuge-fernhollow)-[NEAR]->(refuge-fernhollow)" in str(refused(db, second_plan()))


def test_a_planned_relationship_that_is_there_twice_is_deleted_with_its_copy(
    db,
):
    apply_plan(db, first_plan())
    run(db, "MATCH (a:_Staged)-[:MANAGED_BY]->(b) CREATE (a)-[:MANAGED_BY {_staged: true}]->(b)")
    apply_plan(
        db,
        plan_between(("first", FIRST), ("second", Snapshot(FIRST.nodes, {}))),
    )

    assert contents(db)[1] == []


def test_a_relationship_that_is_written_after_the_first_look_is_named_too(
    db,
    monkeypatch,
):
    apply_plan(db, first_plan())
    call_before(monkeypatch, "SET m += $changes", lambda: run(db, SURVEY))

    with pytest.raises(ForeignRelationships) as raised:
        apply_plan(db, second_plan())

    assert f"-[SURVEYED]->({FERNHOLLOW})" in str(raised.value)
    assert read_ledger(db).applied_ref == commit_id("first")
    assert read_graph(db).graph == FIRST


HUB = Snapshot(
    {**tracks(*range(1, 101)).nodes, FERNHOLLOW: NodeRecord({"Refuge"}, {})},
    {
        (FERNHOLLOW, "HAS_TRACK", f"track-{number:05}"): {}
        for number in range(1, 101)
    },
)
WITHOUT_THE_HUB = tracks(*range(1, 101))


@pytest.mark.parametrize("foreign", ["fail", "detach"])
def test_a_relationship_that_is_written_right_before_the_delete_is_found_too(
    db,
    monkeypatch,
    foreign,
):
    """A node with many relationships takes another one of the same type while
    the apply holds a lock on it. The database then refuses the commit and names
    the node by an internal id."""
    apply_plan(db, first_plan(HUB))
    late = REMOVED + "CREATE (gone)-[:HAS_TRACK]->(:Draft)"
    call_before(monkeypatch, "DELETE n", lambda: run(db, late))
    plan = plan_between(("first", HUB), ("second", WITHOUT_THE_HUB), foreign)

    if foreign == "fail":
        with pytest.raises(ForeignRelationships, match=r": \(refuge-fernhollow\)-\[HAS_TRACK\]->"):
            apply_plan(db, plan)

        assert read_graph(db).graph == HUB
    else:
        (found,) = apply_plan(db, plan).detached

        assert (found.key, found.type, found.other_labels) == (FERNHOLLOW, "HAS_TRACK", ("Draft",))
        assert read_graph(db).graph == WITHOUT_THE_HUB


def test_a_program_that_writes_to_a_node_during_its_delete_waits_for_it(
    db,
    monkeypatch,
):
    """The database then refuses its relationship, so none goes with the node
    without being reported."""
    from neo4j.exceptions import ClientError

    apply_plan(db, first_plan())

    def write() -> None:
        with suppress(ClientError):
            run(db, SURVEY)

    program = threading.Thread(target=write)

    def start_the_program() -> None:
        program.start()
        program.join(timeout=0.5)

        assert program.is_alive()

    call_before(monkeypatch, "DELETE n", start_the_program)
    applied = apply_plan(db, second_plan("detach"))
    program.join(timeout=30)

    assert applied.detached == ()
    assert run(db, "MATCH (s:Survey) RETURN s") == []


@pytest.mark.parametrize("key", [None, 7, ["a", "b"]])
def test_a_staged_node_whose_key_is_no_text_is_named_by_its_element_id(
    db,
    key,
):
    apply_plan(db, first_plan())
    run(
        db,
        REMOVED + f"MATCH (n:_Staged {{_key: '{QUILLBROOK}'}}) CREATE (gone)-[:SURVEYED]->(n) SET n._key = $key",
        key=key,
    )
    (quillbrook,) = run(db, "MATCH ()-[:SURVEYED]->(n) RETURN elementId(n) AS id")

    with pytest.raises(ForeignRelationships) as raised:
        apply_plan(db, second_plan())

    assert f"({FERNHOLLOW})-[SURVEYED]->({quillbrook['id']})" in str(raised.value)


def test_a_relationship_that_is_deleted_during_the_look_is_left_out():
    """Neo4j returns its row with a null type."""
    gone = {"id": "5:1", "key": FERNHOLLOW, "type": None, "outgoing": None, "other": None, "other_labels": None}
    server = ScriptedServer(ledger_at("first"))
    server.answers["UNWIND $keys"] = [gone]
    apply_plan(server, second_plan())

    server.answers["UNWIND $keys"] = [
        gone,
        {**gone, "id": "5:2", "type": "SURVEYED", "outgoing": True, "other": "4:1", "other_labels": []},
    ]

    with pytest.raises(ForeignRelationships) as raised:
        apply_plan(server, second_plan())

    assert len(raised.value.relationships) == 1


# --- on nodes that the plan deletes: "detach" ---------------------------------


def test_a_load_in_parts_tells_what_went_with_each_transaction(db):
    """So one that stops has named the relationships that are gone."""
    apply_plan(db, first_plan(tracks(1, 2, 3)))
    run(db, "MATCH (n:_Staged) CREATE (:Survey)-[:SURVEYED]->(n)")
    told = []

    with pytest.raises(ApplyInterrupted):
        apply_plan(
            db,
            plan_between(("first", tracks(1, 2, 3)), ("second", Snapshot()), "detach"),
            transaction_rows=1,
            progress=told.append,
            stopped=lambda: len(told) == 2,
        )

    assert [
        [found.key for found in each.detached]
        for each in told
    ] == [["track-00001"], ["track-00002"]]
    assert len(others(db)) == 1


def test_detached_relationships_go_with_their_node_and_are_reported(db):
    apply_plan(db, first_plan())
    run(db, SURVEY)
    run(db, REMOVED + "MATCH (n:_Staged:Agency) CREATE (n)-[:VISITS]->(gone)")
    applied = apply_plan(db, second_plan("detach"))

    assert sorted(
        (found.type, found.outgoing)
        for found in applied.detached
    ) == [
        ("SURVEYED", False),
        ("VISITS", False),
    ]
    assert read_graph(db).graph == SECOND
    assert others(db) == []
    assert len(run(db, "MATCH (s:Survey) RETURN s")) == 1


def test_a_relationship_between_two_deleted_nodes_is_reported_once(db):
    apply_plan(db, first_plan(tracks(1, 2)))
    run(db, "MATCH (a:_Staged {_key: 'track-00001'}), (b:_Staged {_key: 'track-00002'}) CREATE (a)-[:NEAR]->(b)")
    applied = apply_plan(db, plan_between(("first", tracks(1, 2)), ("second", Snapshot()), "detach"))

    assert len(applied.detached) == 1


def test_every_detached_relationship_of_a_load_in_parts_is_reported(db):
    apply_plan(db, first_plan(tracks(*range(1, 151))))
    run(db, "MATCH (n:_Staged) CREATE (:Survey)-[:SURVEYED]->(n)")
    applied = apply_plan(
        db,
        plan_between(("first", tracks(*range(1, 151))), ("second", Snapshot()), "detach"),
        transaction_rows=40,
    )

    assert applied.transactions == 4
    assert len({
        found.key
        for found in applied.detached
    }) == 150


def test_the_argument_wins_over_the_plan(db):
    apply_plan(db, first_plan())
    run(db, SURVEY)
    refused(db, second_plan("detach"), foreign="fail")

    assert len(apply_plan(db, second_plan("fail"), foreign="detach").detached) == 1
    assert contents_of(SECOND)[1] == contents(db)[1]


def test_a_node_with_nothing_but_graphstages_own_relationships_reports_none(
    db,
):
    apply_plan(db, first_plan())

    assert apply_plan(db, second_plan("detach")).detached == ()
    assert read_graph(db).graph.nodes[QUILLBROOK] == NodeRecord(
        {"Refuge"},
        SECOND.nodes[QUILLBROOK].props,
    )
