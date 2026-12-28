"""Applying a plan to a real database: the graph and the ledger that it
leaves, the plans that it refuses, and what other programs added to the staged
nodes. Loads in several transactions, refusals by the database and the
relationships of other programs have files of their own.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

import pytest

from graphstage.db import apply_plan, read_graph, read_ledger
from graphstage.errors import (
    ApplyError,
    ApplyInterrupted,
    LedgerError,
    RulesDiffer,
    StalePlanError,
)
from graphstage.model import NodeRecord, Snapshot
from graphstage.ops import diff
from graphstage.plan import Plan, read_plan, write_plan
from tests.support.database import (
    FERNHOLLOW,
    FIRST,
    OTTER_LOOP,
    QUILLBROOK,
    SECOND,
    TAMBERLY,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_props,
    plan_between,
    run,
    second_plan,
    side,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]

# --- what a plan leaves -------------------------------------------------------


def test_a_first_load_writes_the_graph_and_the_ledger(new_db):
    applied = apply_plan(new_db, first_plan())

    assert contents(new_db) == contents_of(FIRST)
    assert ledger_props(new_db) == {
        "singleton": True,
        "applied_ref": commit_id("first"),
        "rules": "rules-1",
        "compile_version": 1,
        "release": read_ledger(new_db).release,
        "loads": 1,
        "move": read_ledger(new_db).props["move"],
    }
    assert (applied.from_ref, applied.to_ref) == (None, commit_id("first"))
    assert (applied.transactions, applied.loads, applied.resumed) == (1, 1, False)


def test_a_plan_with_an_op_of_every_kind_gives_the_graph_of_its_commit(db):
    plan = second_plan()

    assert len(Counter(map(type, plan.ops))) == 8

    apply_plan(db, first_plan())
    applied = apply_plan(db, plan)

    assert contents(db) == contents_of(SECOND)
    assert read_ledger(db).applied_ref == commit_id("second")
    assert (applied.from_ref, applied.loads) == (commit_id("first"), 2)


@pytest.mark.parametrize("transaction_rows", [3, 5000])
def test_loads_one_after_the_other_give_the_graph_of_a_first_load(
    db,
    transaction_rows,
):
    """A walk over random graphs that share keys, so that each step creates,
    changes and deletes."""
    chance = random.Random(7)
    graphs = [
        _random_graph(chance)
        for _ in range(12)
    ]
    apply_plan(db, first_plan(graphs[0]), transaction_rows=transaction_rows)

    for number, (old, new) in enumerate(zip(graphs, graphs[1:])):
        names = ("first" if number == 0 else str(number), str(number + 1))
        plan = plan_between((names[0], old), (names[1], new))
        apply_plan(db, plan, transaction_rows=transaction_rows)

        assert contents(db) == contents_of(new), number


def _random_graph(chance: random.Random) -> Snapshot:
    keys = chance.sample([
        f"refuge-{number}"
        for number in range(12)
    ], 7)
    values = [1, 1.0, True, "1", date(2026, 1, 1), ["a", "b"]]
    nodes = {
        key: NodeRecord(
            chance.sample(["Refuge", "Track", "Open"], chance.randint(0, 2)),
            {
                name: chance.choice(values)
                for name in chance.sample("abcd", 2)
            },
        )
        for key in keys
    }
    edges = {
        (chance.choice(keys), chance.choice(["NEAR", "HAS_TRACK"]), chance.choice(keys)): (
            {"miles": chance.choice(values)} if chance.random() < 0.5 else {}
        )
        for _ in range(9)
    }

    return Snapshot(nodes, edges)


def test_a_plan_from_a_file_is_applied_like_the_plan_that_was_written(db):
    for plan in (first_plan(), second_plan()):
        apply_plan(db, read_plan(write_plan(plan)))

    assert contents(db) == contents_of(SECOND)


VALUES = {
    "text": "Otter\x00 \u00e9 \U0001f9a6",
    "nothing": "",
    "yes": True,
    "whole": -(2**63),
    "fraction": 0.5,
    "day": date(1, 1, 1),
    "local": datetime(2026, 11, 2, 9, 0, 0, 123456),
    "utc": datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc),
    "offset": datetime(2026, 11, 2, 9, 0, tzinfo=timezone(-timedelta(hours=9, minutes=30))),
    "clock": time(9, 30, 0, 1),
    "texts": ["a", ""],
    "wholes": [1, 2],
    "fractions": [1.0, 2.5],
    "days": [date(2026, 1, 1), date(2026, 1, 2)],
    "moments": [datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)],
}


def test_every_kind_of_value_is_stored_and_read_back_as_it_is(db):
    """On a node and on a relationship, created and then changed."""
    empty = Snapshot(
        {"a": NodeRecord({"Refuge"}, {}), "b": NodeRecord({"Refuge"}, VALUES)},
        {("a", "NEAR", "b"): {}, ("b", "NEAR", "a"): VALUES},
    )
    full = Snapshot(
        {"a": NodeRecord({"Refuge"}, VALUES), "b": NodeRecord({"Refuge"}, VALUES)},
        {("a", "NEAR", "b"): VALUES, ("b", "NEAR", "a"): VALUES},
    )
    apply_plan(db, first_plan(empty))
    apply_plan(db, plan_between(("first", empty), ("second", full)))

    assert read_graph(db).graph == full
    assert contents(db) == contents_of(full)


@pytest.mark.parametrize("old, new", [(True, 1), (1, 1.0), (1.0, "1.0"), ("2026-01-01", date(2026, 1, 1))])
def test_a_change_of_type_alone_reaches_the_database(db, old, new):
    before, after = (
        Snapshot({QUILLBROOK: NodeRecord({"Refuge"}, {"value": value})})
        for value in (old, new)
    )
    apply_plan(db, first_plan(before))
    apply_plan(db, plan_between(("first", before), ("second", after)))

    assert contents(db) == contents_of(after)


@pytest.mark.parametrize(
    "name",
    ["full name", "caf\\u00e9", "c:\\users", "a`b", "zz\\u0060 WITH n MATCH (m) SET m.pwned = true //"],
)
def test_a_property_of_any_name_is_removed_and_nothing_else(db, name):
    """Neo4j replaces `\\uXXXX` in the text of a statement before it parses the
    text, so a name in the text could end its own quoting."""
    before, after = (
        Snapshot({QUILLBROOK: NodeRecord({"Refuge"}, props), FERNHOLLOW: NodeRecord({"Refuge"}, {"size": 1})})
        for props in ({name: "x", "size": 1}, {"size": 1})
    )
    apply_plan(db, first_plan(before))
    apply_plan(db, plan_between(("first", before), ("second", after)))

    assert contents(db) == contents_of(after)


def test_a_plan_without_an_op_moves_the_ledger_and_counts_as_a_load(db):
    apply_plan(db, first_plan())
    apply_plan(db, plan_between(("first", FIRST), ("second", FIRST)))

    assert (read_ledger(db).applied_ref, read_ledger(db).loads) == (commit_id("second"), 2)

    apply_plan(db, plan_between(("second", FIRST), ("second", FIRST)))

    assert (read_ledger(db).applied_ref, read_ledger(db).loads) == (commit_id("second"), 3)
    assert contents(db) == contents_of(FIRST)


def test_the_ledger_takes_the_rules_of_the_target(db):
    """The empty graph of a commit without manifests has no rules."""
    apply_plan(db, first_plan())
    apply_plan(db, Plan(side("first"), side("second", rules=None), "fail", diff(FIRST, Snapshot())))

    assert contents(db) == ([], [])
    assert (read_ledger(db).rules, "rules" in ledger_props(db)) == (None, False)

    apply_plan(db, Plan(side("second", rules=None), side("third"), "fail", diff(Snapshot(), FIRST)))

    assert read_ledger(db).rules == "rules-1"


# --- what other programs added to the staged nodes ----------------------------


def test_properties_and_labels_of_other_programs_outlive_a_change_of_their_node(
    db,
):
    apply_plan(db, first_plan())
    run(db, "MATCH (n:_Staged) SET n.grid_cell = 'C4', n:Surveyed")
    run(db, "MATCH (:_Staged)-[r:MANAGED_BY]->() SET r.seen = true")
    apply_plan(db, second_plan())
    staged = read_graph(db).graph

    assert staged.nodes[QUILLBROOK] == NodeRecord(
        {"Refuge", "Surveyed"},
        {**SECOND.nodes[QUILLBROOK].props, "grid_cell": "C4"},
    )
    assert staged.nodes[OTTER_LOOP].labels == {"Track", "Seasonal", "Surveyed"}
    assert staged.edges[QUILLBROOK, "MANAGED_BY", TAMBERLY] == {"role": "partner", "seen": True}


def test_nodes_of_other_programs_are_neither_read_nor_changed(db):
    """One of them has the labels and the `_key` of a staged node."""
    run(db, "CREATE (:Refuge {_key: $key, name: 'theirs'})", key=QUILLBROOK)
    apply_plan(db, first_plan())
    apply_plan(db, second_plan())

    assert run(db, "MATCH (n) WHERE NOT n:_Staged AND NOT n:_StagingMeta RETURN n")[0]["n"]["name"] == "theirs"
    assert read_graph(db).graph == SECOND


# --- plans that do not fit the database ---------------------------------------


def refused(driver, plan: Plan, error: type[Exception]) -> str:
    """The message of the refusal, once nothing has changed."""
    before = (contents(driver), ledger_props(driver))

    with pytest.raises(error) as raised:
        apply_plan(driver, plan)

    assert type(raised.value) is error
    assert (contents(driver), ledger_props(driver)) == before

    return str(raised.value)


def test_a_plan_from_another_commit_is_refused(db):
    apply_plan(db, first_plan())
    other = plan_between(("zeroth", FIRST), ("second", SECOND))
    message = refused(db, other, StalePlanError)

    assert f"the ledger is at {commit_id('first')[:7]}" in message
    assert message.endswith(f"plan again from {commit_id('first')}")


def test_a_plan_that_was_applied_is_refused_and_said_to_be_applied(db):
    apply_plan(db, first_plan())
    apply_plan(db, second_plan())

    assert refused(db, second_plan(), StalePlanError).endswith("; the plan was applied")


@pytest.mark.parametrize(
    "start, reason",
    [
        (side("first", rules="rules-2"), "loaded under other rules"),
        (side("first", compile_version=2), "gives another graph for that commit"),
    ],
)
def test_a_plan_under_other_rules_is_refused(db, start, reason):
    apply_plan(db, first_plan())
    message = refused(db, Plan(start, side("second"), "fail", diff(FIRST, SECOND)), RulesDiffer)

    assert reason in message
    assert "`gse load` plans from the graph as it is" in message


def test_a_plan_from_a_commit_needs_a_ledger(new_db):
    assert "no ledger; load a commit with `gse load` first" in refused(new_db, second_plan(), LedgerError)


def test_a_plan_from_nothing_needs_a_database_without_a_graph(db):
    apply_plan(db, first_plan())
    message = refused(db, first_plan(), LedgerError)

    assert f"holds the graph of {commit_id('first')[:7]} already" in message
    assert "`gse clear`" in message


def test_a_first_load_refuses_staged_nodes_that_an_earlier_graph_left(db):
    """It creates and deletes nothing, so what the commit lacks would stay."""
    apply_plan(db, first_plan())
    run(db, "MATCH (m:_StagingMeta) DELETE m")
    message = refused(db, first_plan(), LedgerError)

    assert "no ledger and 4 node(s) with the label _Staged from an earlier graph" in message


@pytest.mark.parametrize(
    "edit, state",
    [
        ("REMOVE m.applied_ref", "has no applied_ref"),
        ("SET m.applied_ref = ''", "has no applied_ref"),
        ("SET m.applied_ref = 'main'", "is at 'main', which is not a full commit id"),
        ("SET m.applied_ref = 1234567", "has 1234567 in the property applied_ref"),
        ("SET m.loads = 'many'", "has 'many' in the property loads"),
        ("SET m.loads = 9223372036854775807", "has 9223372036854775807 in the property loads"),
        ("SET m.rules = 0.5", "has 0.5 in the property rules"),
        ("SET m.loading_id = 'x'", "has a load mark that names no full commit id"),
        ("REMOVE m.compile_version", "was written by an earlier release of graphstage"),
        ("CREATE (:_StagingMeta {applied_ref: 'main'})", "has 2 (:_StagingMeta) ledger nodes"),
    ],
)
def test_a_ledger_that_no_load_can_start_from_is_reported_with_the_way_out(
    db,
    edit,
    state,
):
    apply_plan(db, first_plan())
    run(db, f"MATCH (m:_StagingMeta) {edit}")

    for plan in (first_plan(), second_plan()):
        message = refused(db, plan, LedgerError)

        assert state in message
        assert "`gse clear`" in message and "`gse load`" in message

    with pytest.raises(LedgerError):
        read_ledger(db)


def test_the_database_argument_names_the_database_that_is_written(db):
    """The server has no database of this name. Writing its default database
    instead would be the wrong graph changed."""
    apply_plan(db, first_plan())

    for plan in (first_plan(), second_plan()):
        with pytest.raises(ApplyError, match="refused the read of the ledger: .*nosuchdatabase"):
            apply_plan(db, plan, "nosuchdatabase")

    assert contents(db) == contents_of(FIRST)


# --- stopping an apply --------------------------------------------------------


@pytest.mark.parametrize("answers", [0, 1, 4])
def test_an_apply_that_is_asked_to_stop_changes_nothing(new_db, answers):
    said = iter([*[False] * answers, True])

    with pytest.raises(ApplyInterrupted, match="interrupted; the graph and the ledger are unchanged"):
        apply_plan(new_db, first_plan(), stopped=lambda: next(said))

    assert contents(new_db) == ([], [])
    assert ledger_props(new_db) is None


def test_a_plan_without_an_op_can_be_stopped_as_well(db):
    apply_plan(db, first_plan())

    with pytest.raises(ApplyInterrupted):
        apply_plan(db, plan_between(("first", FIRST), ("second", FIRST)), stopped=lambda: True)

    assert read_ledger(db).applied_ref == commit_id("first")
