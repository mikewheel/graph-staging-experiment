"""A load in several transactions: what the ledger says while it is under way,
what happens when its process ends between two of them, and what other loads
do in the meantime.

These tests wipe the configured database, and skip when there is none.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Callable

import pytest

from graphstage.db import Progress, apply_plan, clear_graph, read_graph, read_ledger, wait_for_load
from graphstage.errors import ApplyError, ApplyInterrupted, LedgerError, StalePlanError
from graphstage.model import NodeRecord, Snapshot
from graphstage.ops import diff
from graphstage.plan import Plan, read_plan, write_plan
from tests.support.database import (
    FIRST,
    HERON_WALK,
    QUILLBROOK,
    SECOND,
    commit_id,
    contents,
    contents_of,
    first_plan,
    ledger_props,
    plan_between,
    run,
    second_plan,
    side,
    tracks,
)

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]

STEPS = len(second_plan().ops)  # with one row in a transaction
NEVER = 3600  # seconds before a call takes over a load that another process may be at work on


class Killed(BaseException):
    """Ends an apply where the end of its process would."""


def after(step: int, call: Callable[[], object]) -> Callable[[Progress], None]:
    """A `progress` function that makes a call once a transaction is stored."""

    def progress(done: Progress) -> None:
        if done.transaction == step:
            call()

    return progress


def killed_after(step: int) -> Callable[[Progress], None]:
    def end() -> None:
        raise Killed

    return after(step, end)


def leave_unfinished(driver, plan: Plan, step: int = 2) -> None:
    with pytest.raises(Killed):
        apply_plan(driver, plan, transaction_rows=1, progress=killed_after(step))


# --- one load -----------------------------------------------------------------


def test_a_load_in_several_transactions_tells_how_far_it_is(db):
    seen = []
    applied = apply_plan(db, first_plan(), transaction_rows=3, progress=seen.append)

    assert contents(db) == contents_of(FIRST)
    assert seen == [Progress(1, 3, 2, 7), Progress(2, 3, 5, 7), Progress(3, 3, 7, 7)]
    assert (applied.transactions, applied.loads, applied.resumed) == (3, 1, False)


def test_the_ledger_describes_a_load_that_is_under_way(db):
    apply_plan(db, first_plan())
    seen = []
    apply_plan(
        db,
        second_plan(),
        transaction_rows=1,
        progress=after(3, lambda: seen.append(read_ledger(db))),
    )
    (ledger,) = seen

    assert (ledger.applied_ref, ledger.rules, ledger.loads) == (None, "rules-1", 1)
    assert (ledger.loading.source, ledger.loading.target, ledger.loading.step) == (
        commit_id("first"),
        commit_id("second"),
        3,
    )
    assert str(ledger.loading) == f"a load from {commit_id('first')[:7]} to {commit_id('second')[:7]}"
    assert read_ledger(db).loading is None
    assert not [
        name
        for name in ledger_props(db)
        if name.startswith("loading")
    ]


# --- a load whose process ends ------------------------------------------------


@pytest.mark.parametrize("step", range(1, STEPS))
def test_a_load_that_ends_after_any_transaction_is_finished_by_its_plan(
    db,
    step,
):
    """The plan comes from its file the second time, and is cut into other
    transactions."""
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan(), step)

    assert contents(db) != contents_of(SECOND)

    applied = apply_plan(
        db,
        read_plan(write_plan(second_plan())),
        transaction_rows=2,
        takeover_wait=0,
    )

    assert contents(db) == contents_of(SECOND)
    assert (read_ledger(db).applied_ref, read_ledger(db).loading) == (commit_id("second"), None)
    assert (applied.resumed, applied.loads) == (True, 2)


def test_what_other_programs_wrote_on_the_new_nodes_outlives_the_second_run(
    db,
):
    """The second run creates the nodes and the relationships again, and finds
    those of the first."""
    leave_unfinished(db, first_plan(), len(first_plan().ops) - 1)
    run(db, "MATCH (n:_Staged) SET n:Surveyed, n.grid_cell = 'C4'")
    run(db, "MATCH (:_Staged)-[r]->(:_Staged) SET r.seen = true")
    apply_plan(db, first_plan(), takeover_wait=0)
    staged = read_graph(db).graph

    for key, node in FIRST.nodes.items():
        assert staged.nodes[key] == NodeRecord({*node.labels, "Surveyed"}, {**node.props, "grid_cell": "C4"})

    assert [
        props.get("seen")
        for props in staged.edges.values()
    ].count(True) == len(FIRST.edges) - 1


def test_a_first_load_that_ends_after_any_transaction_is_finished_by_its_plan(
    db,
):
    for step in range(1, len(first_plan().ops)):
        leave_unfinished(db, first_plan(), step)

        assert str(read_ledger(db).loading) == f"a first load of {commit_id('first')[:7]}"

        applied = apply_plan(db, first_plan(), takeover_wait=0)

        assert contents(db) == contents_of(FIRST)
        assert (applied.from_ref, applied.resumed, applied.loads) == (None, True, 1)

        clear_graph(db)


def test_a_load_that_ends_again_and_again_comes_to_its_end(db):
    apply_plan(db, first_plan())

    for step in range(1, STEPS):
        with pytest.raises(Killed):
            apply_plan(
                db,
                second_plan(),
                transaction_rows=1,
                takeover_wait=0,
                progress=killed_after(step),
            )

    apply_plan(db, second_plan(), takeover_wait=0)

    assert contents(db) == contents_of(SECOND)
    assert read_ledger(db).loads == 2


"""
Applies the plan in the file of argument 1, one row in a transaction, and ends
its own process after the transaction of argument 2.
"""
APPLY_AND_END = """
import os
import sys
from pathlib import Path

from graphstage.db import apply_plan, connect, resolve_settings
from graphstage.plan import read_plan


def end(done):
    if done.transaction == int(sys.argv[2]):
        os._exit(9)


apply_plan(
    connect(resolve_settings()),
    read_plan(Path(sys.argv[1]).read_text(encoding="utf-8")),
    transaction_rows=1,
    progress=end,
)
"""


def test_a_load_whose_process_is_gone_is_finished_by_another_process(
    db,
    tmp_path,
):
    apply_plan(db, first_plan())
    file = tmp_path / "plan.json"
    file.write_text(write_plan(second_plan()), encoding="utf-8")
    ended = subprocess.run(
        [sys.executable, "-c", APPLY_AND_END, str(file), "4"],
        timeout=60,
    )

    assert ended.returncode == 9
    assert read_ledger(db).loading.step == 4

    apply_plan(db, second_plan(), takeover_wait=0.2)

    assert contents(db) == contents_of(SECOND)


def test_each_transaction_gives_the_ledger_another_move(db):
    moves = []

    apply_plan(
        db,
        first_plan(),
        transaction_rows=1,
        progress=lambda _: moves.append(read_ledger(db).props["move"]),
    )

    assert len(moves) == len(set(moves)) > 2


def test_a_load_waits_before_it_takes_over_and_can_be_stopped_there(db):
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan())
    asked = []

    with pytest.raises(ApplyInterrupted, match="interrupted; this run of the plan stored 0 of 1 transactions"):
        apply_plan(
            db,
            second_plan(),
            takeover_wait=3600,
            stopped=lambda: asked.append(None) or len(asked) == 2,
        )

    assert read_ledger(db).loading.step == 2


def test_a_mark_that_moves_is_waited_for_and_one_that_stands_still_is_returned(
    db,
):
    """The other load stores a transaction while the wait goes on, so the time
    starts again."""
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan())
    marks = []

    def go_on() -> bool:
        if not marks:
            marks.append(read_ledger(db).loading)

            with pytest.raises(Killed):
                apply_plan(
                    db,
                    second_plan(),
                    transaction_rows=1,
                    takeover_wait=0,
                    progress=killed_after(5),
                )

        return False

    ledger = wait_for_load(db, takeover_wait=1.5, stopped=go_on)

    assert (marks[0].step, ledger.loading.step) == (2, 5)

    apply_plan(db, second_plan(), takeover_wait=0)

    assert wait_for_load(db, takeover_wait=3600).applied_ref == commit_id("second")


# --- other loads in the meantime ----------------------------------------------


def test_no_other_plan_starts_while_a_load_is_under_way(db):
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan())
    half_way = contents(db)
    others = [
        plan_between(("first", FIRST), ("third", Snapshot())),
        plan_between(("second", SECOND), ("third", FIRST)),
        first_plan(),
        Plan(side("first"), side("second"), "detach", second_plan().ops),
    ]

    for plan in others:
        with pytest.raises(StalePlanError) as refused:
            apply_plan(db, plan, takeover_wait=0)

        assert str(refused.value).startswith(
            f"a load from {commit_id('first')[:7]} to {commit_id('second')[:7]} is under way"
        )

    assert contents(db) == half_way


def test_a_load_that_was_taken_over_stops_at_its_next_transaction(db):
    apply_plan(db, first_plan())

    def take_over() -> None:
        with pytest.raises(Killed):
            apply_plan(
                db,
                second_plan(),
                transaction_rows=1,
                takeover_wait=0,
                progress=killed_after(1),
            )

    with pytest.raises(StalePlanError) as refused:
        apply_plan(db, second_plan(), transaction_rows=1, progress=after(3, take_over))

    assert str(refused.value) == (
        f"another process has taken over this load, and a load from {commit_id('first')[:7]} to "
        f"{commit_id('second')[:7]} has not ended; this one stopped after 3 of its {STEPS} transactions"
    )
    assert read_ledger(db).loading.id is not None, "the other process is waited for"

    apply_plan(db, second_plan(), takeover_wait=0)

    assert contents(db) == contents_of(SECOND)


def test_a_load_that_another_process_finished_says_so(db):
    apply_plan(db, first_plan())

    def finish() -> None:
        apply_plan(db, second_plan(), takeover_wait=0)

    with pytest.raises(StalePlanError) as refused:
        apply_plan(db, second_plan(), transaction_rows=1, progress=after(3, finish))

    assert f"another process has finished this load, and the ledger is at {commit_id('second')[:7]}" in str(
        refused.value
    )
    assert contents(db) == contents_of(SECOND)


def test_a_load_whose_graph_was_removed_stops(db):
    with pytest.raises(LedgerError, match="the ledger is gone, as after `gse clear`"):
        apply_plan(db, first_plan(), transaction_rows=1, progress=after(3, lambda: clear_graph(db)))

    assert contents(db) == ([], [])
    assert ledger_props(db) is None


def at_once(*calls: Callable[[], object]) -> list[str]:
    """The outcomes of calls that start at the same moment, sorted: the name of
    the error, or "done"."""
    start = threading.Barrier(len(calls))
    outcomes = []

    def make(call: Callable[[], object]) -> None:
        start.wait()

        try:
            call()
            outcomes.append("done")
        except BaseException as exc:
            outcomes.append(type(exc).__name__)

    threads = [
        threading.Thread(target=make, args=(call,))
        for call in calls
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=60)

    return sorted(outcomes)


@pytest.mark.parametrize("transaction_rows", [1, 5000])
def test_the_same_plan_applied_twice_at_once_is_applied_once(
    db,
    transaction_rows,
):
    """The second call waits for the first, and then finds the plan applied."""
    apply_plan(db, first_plan())

    def apply_second() -> None:
        apply_plan(db, second_plan(), transaction_rows=transaction_rows)

    assert at_once(apply_second, apply_second) == ["StalePlanError", "done"]
    assert contents(db) == contents_of(SECOND)
    assert read_ledger(db).loads == 2


@pytest.mark.parametrize("transaction_rows", [1, 5000])
def test_of_two_plans_at_once_one_is_applied(db, transaction_rows):
    apply_plan(db, first_plan())
    other = tracks(1, 2, 3)
    plans = [second_plan(), plan_between(("first", FIRST), ("third", other))]
    outcomes = at_once(*[
        lambda plan=plan: apply_plan(db, plan, transaction_rows=transaction_rows)
        for plan in plans
    ])

    assert outcomes == ["StalePlanError", "done"]
    assert contents(db) == contents_of(
        SECOND if read_ledger(db).applied_ref == commit_id("second") else other
    )


@pytest.mark.parametrize("transaction_rows", [1, 5000])
def test_of_two_first_loads_at_once_one_is_told_of_the_other(
    new_db,
    transaction_rows,
):
    """Two sessions that create the same constraint can deadlock in Neo4j."""

    def load() -> None:
        apply_plan(new_db, first_plan(), transaction_rows=transaction_rows)

    assert at_once(load, load) == ["LedgerError", "done"]
    assert contents(new_db) == contents_of(FIRST)


# --- errors after some transactions -------------------------------------------


def test_an_error_part_of_the_way_says_where_the_database_stands(db):
    """Another program has removed the node that the third transaction changes."""
    first, second = tracks(1, 2, 3), tracks(1, 2, 3, miles=4)
    apply_plan(db, first_plan(first))
    run(db, "MATCH (n:_Staged {_key: 'track-00003'}) DELETE n")
    plan = plan_between(("first", first), ("second", second))

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan, transaction_rows=1)

    assert "`~ (track-00003) set: miles` matched 0 in place of 1" in str(refused.value)
    assert str(refused.value).endswith(
        f"; this run of the plan stored 2 of 3 transactions, and a load from {commit_id('first')[:7]} to "
        f"{commit_id('second')[:7]} has not ended; finish it with `gse load`, or with a plan of "
        "`gse plan --from-graph`, which start from the graph as it is"
    )

    run(db, "CREATE (:_Staged:Track {_key: 'track-00003'})")
    apply_plan(db, plan, takeover_wait=NEVER)

    assert contents(db) == contents_of(second)


def test_a_load_that_runs_out_of_time_at_the_ledger_is_taken_over_by_the_next_one(
    db,
):
    """The mark keeps the id of the call that stopped, since the removal of the
    id needs the same lock. The database takes the lock back after 20 seconds."""
    apply_plan(db, first_plan())

    with db.session() as session, session.begin_transaction(timeout=20) as other:

        def hold_the_ledger() -> None:
            other.run("MATCH (m:_StagingMeta) SET m.held = true").consume()

        with pytest.raises(ApplyError, match=f"the lock on the ledger.* this run of the plan stored 2 of {STEPS} "):
            apply_plan(
                db,
                second_plan(),
                transaction_rows=1,
                timeout=0.5,
                progress=after(2, hold_the_ledger),
            )

        assert read_ledger(db).loading.id is not None

        other.rollback()

    assert apply_plan(db, second_plan(), takeover_wait=0).resumed
    assert contents(db) == contents_of(SECOND)


def interrupt(driver, plan: Plan, step: int) -> ApplyInterrupted:
    """Stop an apply once it has stored `step` transactions of one row."""
    stored = []

    with pytest.raises(ApplyInterrupted) as interrupted:
        apply_plan(
            driver,
            plan,
            transaction_rows=1,
            stopped=lambda: len(stored) == step,
            progress=stored.append,
        )

    return interrupted.value


def test_an_interruption_part_of_the_way_says_where_the_database_stands(db):
    apply_plan(db, first_plan())

    assert str(interrupt(db, second_plan(), 3)).startswith(
        f"interrupted; this run of the plan stored 3 of {STEPS} transactions, and a load from "
    )


def test_a_load_that_was_interrupted_is_finished_without_a_wait(db):
    apply_plan(db, first_plan())
    interrupt(db, second_plan(), 3)
    mark = wait_for_load(db, takeover_wait=NEVER).loading

    assert (mark.target, mark.step) == (commit_id("second"), 3)

    with pytest.raises(StalePlanError, match="stopped part of the way; finish it with `gse load`"):
        apply_plan(db, plan_between(("first", FIRST), ("third", Snapshot())), takeover_wait=NEVER)

    applied = apply_plan(db, second_plan(), takeover_wait=NEVER)

    assert applied.resumed
    assert contents(db) == contents_of(SECOND)


# --- a plan from the graph as it is -------------------------------------------


def plan_from_graph(driver, name: str, graph: Snapshot) -> Plan:
    """A plan from what the database holds, whatever the ledger says, as
    `gse load` makes it."""
    staged = read_graph(driver)

    return Plan(
        source=None,
        target=side(name),
        foreign_relationships="fail",
        ops=diff(staged.graph, graph),
        ledger=staged.ledger.props,
        strays=staged.strays,
    )


def test_a_plan_from_the_graph_restores_what_was_changed_by_hand(db):
    """A relationship that is there twice, one with an end that is not staged,
    a changed property, a node and a label that are gone."""
    apply_plan(db, first_plan())
    run(db, "MATCH (a:_Staged)-[:HAS_TRACK]->(b) CREATE (a)-[:HAS_TRACK {_staged: true}]->(b)")
    run(db, "MATCH (a:_Staged:Agency) CREATE (a)-[:FUNDS {_staged: true}]->(:Office {name: 'x'})")
    run(db, "MATCH (n:_Staged {_key: $key}) SET n.size = 13 REMOVE n:Refuge", key=QUILLBROOK)
    run(db, "MATCH (n:_Staged {name: 'Fernhollow'}) DETACH DELETE n")
    applied = apply_plan(db, plan_from_graph(db, "second", FIRST), transaction_rows=1)
    run(db, "MATCH (o:Office) DELETE o")

    assert contents(db) == contents_of(FIRST)
    assert (applied.from_ref, applied.to_ref) == (commit_id("first"), commit_id("second"))


def test_a_property_of_another_program_on_the_ledger_is_left_out_of_the_plan(
    db,
):
    """Here it is one that no plan file can hold, and it changes in the
    meantime."""
    apply_plan(db, first_plan())
    run(db, "MATCH (m:_StagingMeta) SET m.place = point({x: 1, y: 2})")
    plan = read_plan(write_plan(plan_from_graph(db, "second", SECOND)))
    run(db, "MATCH (m:_StagingMeta) SET m.place = point({x: 1, y: 3})")
    apply_plan(db, plan)

    assert contents(db) == contents_of(SECOND)
    assert "place" in ledger_props(db)


def test_a_plan_from_the_graph_is_refused_once_a_load_has_moved_it(db):
    apply_plan(db, first_plan())
    plan = plan_from_graph(db, "third", tracks(1))
    apply_plan(db, second_plan())

    with pytest.raises(StalePlanError, match="a load has moved the graph to .* since it was read"):
        apply_plan(db, plan)

    clear_graph(db)

    with pytest.raises(LedgerError, match="no ledger"):
        apply_plan(db, plan)


def test_a_plan_from_the_graph_takes_the_place_of_a_load_that_ended(db):
    """It starts from the mark of that load, may end part of the way itself,
    and is then finished by the same plan."""
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan())
    third = plan_from_graph(db, "third", tracks(1, 2, 3))

    with pytest.raises(Killed):
        apply_plan(db, third, transaction_rows=1, takeover_wait=0, progress=killed_after(3))

    assert str(read_ledger(db).loading) == f"a load from {commit_id('first')[:7]} to {commit_id('third')[:7]}"

    with pytest.raises(StalePlanError, match="under way"):
        apply_plan(db, second_plan(), takeover_wait=0)

    applied = apply_plan(db, third, takeover_wait=0)

    assert contents(db) == contents_of(tracks(1, 2, 3))
    assert (applied.from_ref, applied.resumed) == (commit_id("first"), True)


def test_a_plan_from_the_graph_gives_way_to_a_load_that_goes_on(db):
    """The load that it took for ended stores another transaction in the
    meantime."""
    apply_plan(db, first_plan())
    leave_unfinished(db, second_plan())
    third = plan_from_graph(db, "third", tracks(1))

    with pytest.raises(Killed):
        apply_plan(db, second_plan(), transaction_rows=1, takeover_wait=0, progress=killed_after(3))

    half_way = contents(db)

    with pytest.raises(StalePlanError, match="under way"):
        apply_plan(db, third, takeover_wait=0)

    assert contents(db) == half_way
    assert HERON_WALK in read_graph(db).graph.nodes
