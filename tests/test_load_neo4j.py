"""Keeping a database at a commit: `load`, `check_graph` and `plan_from_graph`.

These tests wipe the configured database, and skip when there is none.
`GRAPHSTAGE_LOAD_ROUNDS` sets the number of random histories, and
`GRAPHSTAGE_LOAD_SEED` the seed of the first one.
"""

from __future__ import annotations

import os
import random
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

import graphstage.load as loading
from graphstage import transactions
from graphstage.compiler import Compiler
from graphstage.db import StagedGraph, apply_plan, clear_graph, read_graph, read_ledger
from graphstage.errors import (
    ApplyError,
    ApplyInterrupted,
    ForeignRelationships,
    LedgerError,
    LoadRefused,
    PlanUnappliable,
    StalePlanError,
    UnknownRefError,
)
from graphstage.load import Loaded, check_graph, load, plan_from_graph
from graphstage.model import NodeRecord, Snapshot
from graphstage.plan import Plan, read_plan, write_plan
from tests.support.commits import Files, Moment, commit_all, history_of, with_imports, without
from tests.support.database import call_before, contents, contents_of, ledger_props, run
from tests.support.repos import with_graph_rules

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]

ROUNDS = int(os.environ.get("GRAPHSTAGE_LOAD_ROUNDS", "12"))
FIRST_SEED = int(os.environ.get("GRAPHSTAGE_LOAD_SEED", "1"))

# --- a small repository -------------------------------------------------------

RESERVES = '''
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    on_delete = "cascade"
    edges = [
        EdgeRule("near", "NEAR", on_missing="defer"),
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role",)),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
'''

ONE = {
    "manifests/reserves.py": RESERVES,
    "agencies/tamberly.yaml": "id: agency-tamberly-lands\n",
    "refuges/fernhollow.yaml": "id: refuge-fernhollow\nnear: refuge-quillbrook\n",
    "refuges/quillbrook.yaml": (
        "id: refuge-quillbrook\nname: Quillbrook\nfounded: 1987-05-02\n"
        "managers: [{agency: agency-tamberly-lands, role: owner}]\n"
    ),
}
TWO = ONE | {"refuges/otterbank.yaml": "id: refuge-otterbank\nname: Otterbank\nnear: refuge-quillbrook\n"}
THREE = TWO | {"refuges/otterbank.yaml": "id: refuge-otterbank\nname: Otterbank Marsh\nnear: refuge-quillbrook\n"}
OTHER_RULES = {"manifests/reserves.py": RESERVES.replace('label = "Agency"', 'labels = ("Agency", "Office")')}


def repository(tmp_path: Path, *commits: Files) -> tuple[Compiler, list[str]]:
    """A compiler of a repository with these commits, each the parent of the
    next one, and the ids of the commits."""
    repo, ids = commit_all(
        tmp_path / f"data-{len(list(tmp_path.iterdir()))}",
        [
            Moment(with_graph_rules(with_imports(files)), (), frozenset())
            for files in commits
        ],
    )

    return Compiler(repo), ids


def refuges(*numbers: int) -> Files:
    """Commits of nothing but refuges, for the counts of the guards."""
    return {"manifests/reserves.py": RESERVES} | {
        f"refuges/{number:03}.yaml": f"id: refuge-{number:03}\n"
        for number in numbers
    }


def assert_at(db, compiler: Compiler, commit: str) -> None:
    """The database holds the graph that a new compiler gives for the commit,
    and says so."""
    graph = Compiler(compiler.repo).compile(commit).graph
    ledger = read_ledger(db)

    assert ledger.applied_ref == commit
    assert read_graph(db) == StagedGraph(ledger, graph, ())


def start_of(plan: Plan) -> str | None:
    """Where a plan starts from: a commit, None for a plan from nothing, and
    "graph" for one from the graph."""
    return "graph" if plan.ledger is not None else plan.source and plan.source.commit


class Heard(list):
    """Keeps what `load` says before it applies a plan: the plan, the reason,
    and what the plan takes from the database."""

    def __call__(self, plan: Plan, why: str, lost: Sequence[str]) -> None:
        self.append((plan, why, lost))

    def reasons(self) -> list[str]:
        return [
            why
            for _, why, _ in self
        ]


class Stop:
    """Interrupts a load once it has stored a number of transactions."""

    def __init__(self, after: int):
        self.left = after

    def __call__(self) -> bool:
        return self.left <= 0

    def count(self, progress) -> None:
        self.left -= 1


class Killed(BaseException):
    """Ends a load where the end of its process would."""


def kill(
    db,
    compiler: Compiler,
    commit: str,
    **options,
) -> None:
    """Begin a load in small transactions and end it after the first one."""

    def end(progress) -> None:
        raise Killed

    with pytest.raises(Killed):
        load(db, compiler, commit, transaction_rows=1, progress=end, **options)

    assert read_ledger(db).loading.target == commit


# --- where a load starts from -------------------------------------------------


def test_a_first_load_is_a_plan_from_nothing_and_the_next_one_the_step(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, ONE, TWO)

    first = load(db, compiler, one)
    assert_at(db, compiler, one)
    second = load(db, compiler, two[:12])
    assert_at(db, compiler, two)

    assert (first.commit, start_of(first.plan)) == (one, None)
    assert (second.commit, start_of(second.plan)) == (two, one)
    assert second.plan.created == ("refuge-otterbank",)
    assert second.applied.loads == 2


def test_a_load_to_the_commit_that_the_graph_is_at_writes_nothing(
    db,
    tmp_path,
):
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    before = ledger_props(db)

    assert load(db, compiler, one) == Loaded(one)
    assert ledger_props(db) == before


def test_a_commit_that_changes_no_node_moves_the_ledger(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, ONE | {"README.md": "Refuges."})
    load(db, compiler, one)

    assert start_of(load(db, compiler, two).plan) == one
    assert_at(db, compiler, two)


def test_a_change_of_the_rules_between_two_commits_is_a_step(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, ONE | OTHER_RULES)
    load(db, compiler, one)

    assert start_of(load(db, compiler, two).plan) == one
    assert_at(db, compiler, two)


@pytest.mark.parametrize("change", [{"rules": "those of another Python"}, {"compile_version": 0}])
def test_a_graph_of_other_rules_is_planned_from_as_it_is(
    db,
    tmp_path,
    change,
):
    """Another version of Python, or of a package that a manifest imports,
    can give another graph for the same commit."""
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    run(db, "MATCH (m:_StagingMeta) SET m += $change", change=change)
    run(db, "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) SET n.name = 'As other rules gave it'")
    heard = Heard()

    loaded = load(db, compiler, two, planned=heard)

    assert (start_of(loaded.plan), loaded.plan.target.commit) == ("graph", two)
    assert heard == [(
        loaded.plan,
        f"the rules or the compiler changed since {one[:7]} was loaded",
        ('(refuge-quillbrook) name: "As other rules gave it" in the database, "Quillbrook" in the commit',),
    )]
    assert_at(db, compiler, two)


def test_a_commit_that_does_not_compile_any_more_is_left_by_a_plan_from_the_graph(
    db,
    tmp_path,
):
    broken = ONE | {"refuges/quillbrook.yaml": "id: ["}
    compiler, (one, two, three) = repository(tmp_path, ONE, broken, TWO)
    load(db, compiler, one)
    run(db, "MATCH (m:_StagingMeta) SET m.applied_ref = $at", at=two)
    heard = Heard()

    loaded = load(db, compiler, three, planned=heard)

    assert start_of(loaded.plan) == "graph"
    assert heard.reasons() == [f"its commit {two[:7]} is not in this repository or has errors"]
    assert_at(db, compiler, three)


def test_a_ref_that_names_no_commit_is_refused(db, tmp_path):
    compiler, (one,) = repository(tmp_path, ONE)

    for ref in ("no-such-branch", f"{one}^{{tree}}"):
        with pytest.raises(UnknownRefError, match="does not name a commit"):
            load(db, compiler, ref)

    assert contents(db) == ([], [])


# --- a target that cannot be loaded -------------------------------------------


@pytest.mark.parametrize(
    "files, code",
    [
        (ONE | {"refuges/quillbrook.yaml": "id: ["}, "PARSE_ERROR"),
        (ONE | {"manifests/reserves.py": "class Refuges(NodeManifest):\n    pass\n"}, "MANIFEST_LOAD_ERROR"),
        (without(ONE, "agencies/"), "DANGLING_REF"),
        (without(ONE, "agencies/") | {
            "manifests/reserves.py": RESERVES.replace('props_from=("role",)', 'on_missing="defer", props_from=("role",)'),
        }, "BLOCKED_DELETE"),
    ],
    ids=["a file", "a manifest", "a reference", "a step"],
)
def test_a_target_with_errors_is_refused_and_nothing_is_written(
    db,
    tmp_path,
    files,
    code,
):
    compiler, (one, two) = repository(tmp_path, ONE, files)
    load(db, compiler, one)
    before = contents(db), ledger_props(db)

    with pytest.raises(PlanUnappliable) as refused:
        load(db, compiler, two)

    assert {
        error.code
        for error in refused.value.errors
    } == {code}
    assert (contents(db), ledger_props(db)) == before


# --- the guards ---------------------------------------------------------------


def refusal(db, compiler: Compiler, commit: str, **options) -> LoadRefused:
    """The refusal of a load, which has written nothing."""
    before = contents(db), ledger_props(db)

    with pytest.raises(LoadRefused) as refused:
        load(db, compiler, commit, **options)

    assert (contents(db), ledger_props(db)) == before

    return refused.value


def test_a_commit_without_nodes_needs_permission_over_a_graph(db, tmp_path):
    compiler, (one, empty) = repository(tmp_path, refuges(*range(150)), refuges())
    load(db, compiler, one)
    refused = refusal(db, compiler, empty)

    assert str(refused) == (
        f"{empty[:7]} has no nodes, and the graph has 150; pass `--allow-empty` to delete them all"
    )
    assert (refused.guard, refused.compared) == ("allow_empty", {"nodes": 150})
    assert refusal(db, compiler, empty, allow_empty=True, max_deletes=149).guard == "max_deletes"

    load(db, compiler, empty, allow_empty=True)

    assert_at(db, compiler, empty)


@pytest.mark.parametrize(
    "there, deletes, is_refused",
    [
        (150, 100, False),
        (150, 101, True),
        (300, 150, False),
        (300, 151, True),
    ],
)
def test_a_load_that_deletes_more_than_100_nodes_and_half_of_the_graph_needs_permission(
    db,
    tmp_path,
    there,
    deletes,
    is_refused,
):
    compiler, (one, two) = repository(tmp_path, refuges(*range(there)), refuges(*range(deletes, there)))
    load(db, compiler, one)

    if is_refused:
        refused = refusal(db, compiler, two)

        assert str(refused) == (
            f"the load of {two[:7]} deletes {deletes} of {there} nodes; pass `--max-deletes {deletes}` to "
            "allow it"
        )
        assert (refused.guard, refused.compared) == ("max_deletes", {"deletes": deletes, "nodes": there})

    load(db, compiler, two, max_deletes=deletes if is_refused else None)

    assert_at(db, compiler, two)


def test_a_given_number_of_deletes_is_the_limit_for_a_small_graph_too(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, refuges(1, 2, 3), refuges(1))
    load(db, compiler, one)

    assert refusal(db, compiler, two, max_deletes=1).compared == {"deletes": 2, "nodes": 3}

    load(db, compiler, two, max_deletes=2)


def test_the_nodes_that_the_graph_loses_are_counted_in_the_graph(
    db,
    tmp_path,
):
    """The graph holds a node that other rules gave, and the target drops two.
    Somebody deleted one of these before."""
    compiler, (one, two) = repository(tmp_path, refuges(1, 2, 3, 4), refuges(1, 2))
    load(db, compiler, one)
    run(db, "MATCH (m:_StagingMeta) SET m.rules = 'other rules'")
    run(db, "CREATE (:_Staged:Refuge {_key: 'refuge-of-other-rules'})")
    run(db, "MATCH (n:_Staged {_key: 'refuge-003'}) DELETE n")

    assert refusal(db, compiler, two, max_deletes=1).compared == {"deletes": 2, "nodes": 4}

    load(db, compiler, two, max_deletes=2)

    assert_at(db, compiler, two)


def test_a_commit_that_does_not_come_after_the_graph_needs_permission(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    other_line = str(compiler.repo.create_commit(
        None, *[compiler.repo[one].author] * 2, "another line", compiler.repo[two].tree_id, [],
    ))
    load(db, compiler, two)

    for target in (one, other_line):
        refused = refusal(db, compiler, target)

        assert str(refused) == (
            f"{target[:7]} does not come after {two[:7]}, which the graph is at; pass `--allow-rewind` "
            f"to load {target[:7]} all the same"
        )
        assert (refused.guard, refused.compared) == ("allow_rewind", {"from": two, "to": target})

    load(db, compiler, one, allow_rewind=True)

    assert_at(db, compiler, one)


def test_the_guard_against_a_rewind_speaks_before_the_errors_of_the_step_back(
    db,
    tmp_path,
):
    """Fernhollow waited for Quillbrook in the first commit, and nobody can
    correct that commit. A plan from the graph asks no such question."""
    waiting = {
        "manifests/reserves.py": RESERVES.replace('    on_delete = "cascade"\n', ""),
        "refuges/fernhollow.yaml": ONE["refuges/fernhollow.yaml"],
    }
    compiler, (one, two) = repository(tmp_path, waiting, waiting | {
        "refuges/quillbrook.yaml": "id: refuge-quillbrook\n",
    })
    load(db, compiler, two)

    assert refusal(db, compiler, one).guard == "allow_rewind"

    with pytest.raises(PlanUnappliable, match="BLOCKED_DELETE"):
        load(db, compiler, one, allow_rewind=True)

    apply_plan(db, plan_from_graph(db, compiler.compile(one)))

    assert_at(db, compiler, one)


def test_a_graph_at_a_commit_that_the_clone_lacks_is_replaced_with_permission(
    db,
    tmp_path,
):
    """An old clone cannot tell its own last commit from a newer one."""
    compiler, (one, _) = repository(tmp_path, ONE, TWO)
    other, (elsewhere,) = repository(tmp_path, THREE)
    load(db, other, elsewhere)
    refused = refusal(db, compiler, one)

    assert str(refused) == (
        f"this clone lacks {elsewhere[:7]}, which the graph is at; get the history with `git fetch`, or, when "
        f"the graph may be replaced, pass `--allow-rewind` to load {one[:7]} all the same"
    )
    assert refused.guard == "allow_rewind"
    assert start_of(load(db, compiler, one, allow_rewind=True).plan) == "graph"
    assert_at(db, compiler, one)


def test_a_shallow_clone_is_told_how_to_get_the_rest_of_the_history(
    db,
    tmp_path,
):
    """`git clone --depth 1` has the last commit and no parent of it, so an
    earlier commit is missing or seems unrelated."""
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    other, (elsewhere,) = repository(tmp_path, THREE)
    (Path(compiler.repo.path) / "shallow").write_text(f"{two}\n")
    load(db, compiler, two)
    unrelated = refusal(db, compiler, one)
    clear_graph(db)
    load(db, other, elsewhere)
    missing = refusal(db, compiler, two)

    for refused in (unrelated, missing):
        assert refused.guard == "allow_rewind"
        assert "with `git fetch --unshallow`, or" in str(refused)
        assert "pass `--allow-rewind`" in str(refused)

    with pytest.raises(LedgerError, match="get it with `git fetch --unshallow`"):
        check_graph(db, compiler)


def test_a_refused_load_of_a_graph_of_other_rules_has_changed_nothing(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, TWO, ONE)
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) SET n.name = 'Otter' CREATE (:Person)-[:VISITED]->(n)")
    run(db, "MATCH (m:_StagingMeta) SET m.rules = 'other'")
    before = contents(db), ledger_props(db)

    with pytest.raises(ForeignRelationships, match="the graph and the ledger are unchanged"):
        load(db, compiler, two)

    assert (contents(db), ledger_props(db)) == before


# --- a load that did not end --------------------------------------------------


def test_a_load_that_did_not_end_is_finished_by_the_next_one(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, ONE | OTHER_RULES | THREE)
    heard = Heard()

    for commit in (one, two):
        kill(db, compiler, commit)
        loaded = load(db, compiler, commit, takeover_wait=0, planned=heard)

        assert start_of(loaded.plan) == "graph"
        assert_at(db, compiler, commit)

    assert heard.reasons() == [
        f"a first load of {one[:7]} did not end",
        f"a load from {one[:7]} to {two[:7]} did not end",
    ]


def test_a_load_past_one_that_did_not_end_goes_straight_to_its_own_commit(
    db,
    tmp_path,
):
    """The second commit has a name that another program's constraint refuses,
    and the third one corrects it."""
    taken = TWO | {"refuges/fernhollow.yaml": "id: refuge-fernhollow\nname: Quillbrook\n"}
    compiler, (one, two, three) = repository(tmp_path, ONE, taken, THREE)
    load(db, compiler, one)
    run(db, "CREATE CONSTRAINT refuge_name IF NOT EXISTS FOR (n:Refuge) REQUIRE n.name IS UNIQUE")

    try:
        with pytest.raises(ApplyError, match="already exists"):
            load(db, compiler, two, transaction_rows=1)

        assert read_ledger(db).loading.target == two

        loaded = load(db, compiler, three)
    finally:
        run(db, "DROP CONSTRAINT refuge_name IF EXISTS")

    assert (start_of(loaded.plan), loaded.plan.target.commit) == ("graph", three)
    assert_at(db, compiler, three)


def test_a_node_that_only_the_load_that_did_not_end_deletes_stays(
    db,
    tmp_path,
):
    """With it stay the relationships of other programs."""
    compiler, (one, two, three) = repository(tmp_path, TWO, ONE | OTHER_RULES, TWO | OTHER_RULES)
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) CREATE (:Person)-[:VISITED]->(n)")
    kill(db, compiler, two, foreign="detach")

    loaded = load(db, compiler, three, takeover_wait=0)

    assert loaded.plan.deleted == ()
    assert len(run(db, "MATCH (:Person)-[r:VISITED]->(:_Staged) RETURN r")) == 1
    assert_at(db, compiler, three)


def test_a_load_past_one_that_did_not_end_has_the_checks_of_the_step(
    db,
    tmp_path,
):
    """A plan from the graph has no sources to compare, so it cannot tell that
    an agency goes while a refuge refers to it."""
    late = RESERVES.replace('props_from=("role",)', 'on_missing="defer", props_from=("role",)')
    waiting = ONE | {"manifests/reserves.py": late}
    compiler, (one, two, three, four) = repository(
        tmp_path,
        waiting,
        waiting | THREE | {"manifests/reserves.py": late},
        without(waiting, "agencies/"),
        waiting | {"agencies/tamberly.yaml": "id: agency-tamberly\n", "refuges/quillbrook.yaml": "id: refuge-q\n"},
    )
    load(db, compiler, one)
    kill(db, compiler, two)

    with pytest.raises(PlanUnappliable, match="BLOCKED_DELETE"):
        load(db, compiler, three, takeover_wait=0)

    loaded = load(db, compiler, four, takeover_wait=0)

    assert {
        warning.code
        for warning in loaded.plan.warnings
    } == {"REIDENTIFICATION"}


def test_the_deletes_of_a_load_that_did_not_end_are_agreed_to_and_others_are_not(
    db,
    tmp_path,
):
    compiler, (one, two, three) = repository(tmp_path, refuges(*range(6)), refuges(4, 5, 6), refuges(5, 6))
    load(db, compiler, one)
    kill(db, compiler, two)

    assert refusal(db, compiler, three, takeover_wait=0, max_deletes=0).compared == {"deletes": 1, "nodes": 3}

    load(db, compiler, three, takeover_wait=0, max_deletes=1)

    assert_at(db, compiler, three)


def test_the_rest_of_a_load_that_did_not_end_needs_no_permission(db, tmp_path):
    """Otherwise the graph would stay between two commits after the first
    call, which was given permission."""
    compiler, (one, two) = repository(tmp_path, refuges(*range(6)), refuges())
    load(db, compiler, one)
    kill(db, compiler, two, allow_empty=True)

    load(db, compiler, two, takeover_wait=0, max_deletes=0)

    assert_at(db, compiler, two)


def test_a_load_that_was_stopped_is_finished_without_a_wait(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, ONE | THREE)
    load(db, compiler, one)
    stop = Stop(1)

    with pytest.raises(ApplyInterrupted):
        load(db, compiler, two, transaction_rows=1, stopped=stop, progress=stop.count)

    loaded = load(db, compiler, two, takeover_wait=3600)

    assert start_of(loaded.plan) == "graph"
    assert_at(db, compiler, two)


def test_the_wait_for_another_load_is_no_longer_than_it_was_asked_to_be(
    db,
    tmp_path,
):
    """The plan that takes over is not made to wait a second time."""
    compiler, (one,) = repository(tmp_path, ONE)
    kill(db, compiler, one)
    started = time.monotonic()

    load(db, compiler, one, takeover_wait=2)

    assert 2 <= time.monotonic() - started < 4


def test_a_load_past_one_that_did_not_end_is_guarded_and_the_rest_waits(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    kill(db, compiler, two)

    refused = refusal(db, compiler, one, takeover_wait=0)

    assert f"does not come after {two[:7]}, where a load that did not end leads" in str(refused)
    assert read_ledger(db).loading.target == two


def test_a_load_that_is_interrupted_while_it_compiles_writes_nothing(
    db,
    tmp_path,
):
    compiler, (one,) = repository(tmp_path, ONE)
    heard = Heard()

    with pytest.raises(ApplyInterrupted):
        load(db, compiler, one, stopped=lambda: True, planned=heard)

    assert heard == [], "it ends before the next step"
    assert ledger_props(db) is None


# --- another load at the same time --------------------------------------------


def test_a_load_starts_over_when_another_one_was_faster(
    db,
    tmp_path,
    monkeypatch,
):
    """The other load ends between the look at the ledger and the first write.
    One of them went to the same commit and one past it."""
    compiler, (one, two, three) = repository(tmp_path, ONE, TWO, THREE)
    load(db, compiler, one)
    call_before(monkeypatch, "SET m._lock", lambda: load(db, Compiler(compiler.repo), two))

    loaded = load(db, compiler, three)

    assert start_of(loaded.plan) == two
    assert_at(db, compiler, three)


def test_a_first_load_starts_over_when_another_one_was_faster(
    db,
    tmp_path,
    monkeypatch,
):
    compiler, (one,) = repository(tmp_path, ONE)
    call_before(monkeypatch, "SET m._lock", lambda: load(db, Compiler(compiler.repo), one))

    assert load(db, compiler, one) == Loaded(one)
    assert_at(db, compiler, one)


@pytest.mark.parametrize("is_stored", [True, False])
def test_a_load_finds_out_what_became_of_a_commit_without_an_answer(
    db,
    tmp_path,
    monkeypatch,
    is_stored,
):
    from neo4j.exceptions import IncompleteCommit

    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    apply = loading.apply_plan

    def lose_the_answer(*args, **options):
        if is_stored:
            apply(*args, **options)

        raise IncompleteCommit("the connection was lost during the commit")

    monkeypatch.setattr(loading, "apply_plan", lose_the_answer)

    if is_stored:
        told = []
        loaded = load(db, compiler, two, unanswered=told.append)

        assert (start_of(loaded.plan), loaded.applied) == (one, None)
        assert told == [loaded.plan]
        assert_at(db, compiler, two)
    else:
        with pytest.raises(IncompleteCommit):
            load(db, compiler, two)

        assert_at(db, compiler, one)


@pytest.mark.parametrize("failure", ["ApplyError", "AuthError", "ServiceUnavailable"])
def test_a_lost_answer_is_told_also_when_the_ledger_cannot_be_read_after_it(
    db,
    tmp_path,
    monkeypatch,
    failure,
):
    """The server stops: it refuses the read, or nothing answers any more."""
    from neo4j import exceptions

    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)

    def stop_the_server(*args, **options):
        monkeypatch.setattr(loading, "read_ledger", read_nothing)

        raise exceptions.IncompleteCommit("the connection was lost during the commit")

    def read_nothing(*args):
        raise getattr(exceptions, failure, ApplyError)("the database is stopping")

    monkeypatch.setattr(loading, "apply_plan", stop_the_server)

    with pytest.raises(exceptions.IncompleteCommit, match="lost during the commit"):
        load(db, compiler, two)


@pytest.mark.parametrize("lost", [1, 2])
def test_a_load_waits_for_no_process_when_the_answer_that_was_lost_was_its_own(
    db,
    tmp_path,
    monkeypatch,
    lost,
):
    """The load mark on the ledger is that of this call, and it ended."""
    from neo4j.exceptions import IncompleteCommit

    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    commit, commits = transactions._commit, []

    def lose_an_answer(tx) -> None:
        commit(tx)
        commits.append(tx)

        if len(commits) == lost:
            raise IncompleteCommit("the connection was lost during the commit")

    monkeypatch.setattr(transactions, "_commit", lose_an_answer)
    deadline, told = time.monotonic() + 20, []

    load(
        db,
        compiler,
        two,
        transaction_rows=1,
        takeover_wait=3600,
        stopped=lambda: time.monotonic() > deadline,
        unanswered=told.append,
    )

    assert [start_of(plan) for plan in told] == [one]
    assert_at(db, compiler, two)


# --- what other programs and people do to the graph ---------------------------


def test_a_load_leaves_what_others_wrote_on_staged_nodes(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, TWO | {
        "refuges/quillbrook.yaml": ONE["refuges/quillbrook.yaml"].replace("Quillbrook", "Quillbrook Marsh"),
    })
    load(db, compiler, one)
    run(
        db,
        "MATCH (n:_Staged {_key: 'refuge-quillbrook'})-[r:MANAGED_BY]->() "
        "SET n:Popular, n.visits = 3, r.seen = true",
    )

    load(db, compiler, two)
    found = read_graph(db).graph
    node = Compiler(compiler.repo).compile(two).graph.nodes["refuge-quillbrook"]

    assert found.nodes["refuge-quillbrook"] == NodeRecord(node.labels | {"Popular"}, {**node.props, "visits": 3})
    assert found.edges["refuge-quillbrook", "MANAGED_BY", "agency-tamberly-lands"] == {
        "role": "owner",
        "seen": True,
    }


def test_a_load_that_misses_what_it_changes_plans_from_the_graph(db, tmp_path):
    compiler, (one, two, three) = repository(tmp_path, ONE, TWO, THREE)
    load(db, compiler, two)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")
    heard = Heard()

    loaded = load(db, compiler, three, planned=heard)

    assert start_of(loaded.plan) == "graph"
    assert heard.reasons() == ["", "it lacks what the plan changes"]
    assert_at(db, compiler, three)


def test_a_plan_from_the_graph_comes_with_what_it_takes_from_the_database(
    db,
    tmp_path,
):
    """The values may be kept nowhere else."""
    compiler, (one, two) = repository(tmp_path, TWO, THREE)
    load(db, compiler, one)
    damage_everything(db)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")
    heard = Heard()

    load(db, compiler, two, planned=heard)
    (_, _, before), (plan, _, (*lost, stray)) = heard

    assert before == ()
    assert lost == [
        '(refuge-fernhollow) id: 7 in the database, "refuge-fernhollow" in the commit',
        '(refuge-quillbrook) name: "Quill" in the database, "Quillbrook" in the commit',
        "(refuge-quillbrook) visits: 3 in the database, nothing in the commit",
        "(refuge-quillbrook) label Popular: in the database alone",
        "(refuge-fernhollow)-[NEAR]->(refuge-quillbrook) miles: 2.0 in the database, nothing in the commit",
        "(refuge-quillbrook)-[NEAR]->(refuge-fernhollow): in the database alone",
        "(refuge-planted): in the database alone",
    ]
    assert stray == plan.strays[0][1]


def test_the_plan_that_takes_the_place_of_a_step_has_its_deletes_counted(
    db,
    tmp_path,
):
    """The step itself deletes nothing. The graph turns out to be another one,
    as after somebody restored a wrong backup."""
    compiler, (one, two, three) = repository(tmp_path, ONE, TWO, THREE)
    load(db, compiler, two)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")
    run(db, "UNWIND [1, 2, 3] AS number CREATE (:_Staged:Refuge {_key: 'refuge-planted-' + number})")

    assert refusal(db, compiler, three, max_deletes=2).compared == {"deletes": 3, "nodes": 6}

    load(db, compiler, three, max_deletes=3)

    assert_at(db, compiler, three)


def test_a_load_that_misses_what_it_changes_after_its_first_transaction(
    db,
    tmp_path,
):
    """It is finished whatever it deletes, because the graph lies between two
    commits."""
    compiler, (one, two) = repository(tmp_path, ONE, THREE | {
        "refuges/quillbrook.yaml": ONE["refuges/quillbrook.yaml"].replace("owner", "partner"),
    })
    load(db, compiler, one)
    run(db, "MATCH (:_Staged)-[r:MANAGED_BY]->() DELETE r")
    run(db, "CREATE (:_Staged:Refuge {_key: 'refuge-planted'})")

    loaded = load(db, compiler, two, transaction_rows=1, max_deletes=0)

    assert start_of(loaded.plan) == "graph"
    assert_at(db, compiler, two)


def test_a_load_that_misses_what_it_changes_because_the_graph_was_cleared(
    db,
    tmp_path,
    monkeypatch,
):
    """The graph goes between the refusal and the look at what it holds."""
    compiler, (one, two, three) = repository(tmp_path, ONE, TWO, THREE)
    load(db, compiler, two)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")
    apply = loading.apply_plan

    def apply_and_clear(*args, **options):
        try:
            return apply(*args, **options)
        except ApplyError:
            clear_graph(db)

            raise

    monkeypatch.setattr(loading, "apply_plan", apply_and_clear)

    assert start_of(load(db, compiler, three).plan) is None
    assert_at(db, compiler, three)


def test_a_refusal_of_the_database_is_no_reason_to_plan_from_the_graph(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    run(db, "CREATE CONSTRAINT refuge_name IF NOT EXISTS FOR (n:Refuge) REQUIRE n.name IS UNIQUE")
    run(db, "CREATE (:Refuge {name: 'Otterbank'})")

    heard = Heard()

    try:
        with pytest.raises(ApplyError, match="already exists") as refused:
            load(db, compiler, two, planned=heard)
    finally:
        run(db, "DROP CONSTRAINT refuge_name IF EXISTS")

    assert refused.value.code is not None
    assert heard.reasons() == [""]
    assert read_ledger(db).applied_ref == one


def test_relationships_of_other_programs_stop_a_delete_or_go_with_the_node(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, TWO, ONE)
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) CREATE (:Person {name: 'Ada'})-[:VISITED]->(n)")

    with pytest.raises(ForeignRelationships, match="VISITED"):
        load(db, compiler, two)

    assert_at(db, compiler, one)

    loaded = load(db, compiler, two, foreign="detach")

    assert [
        each.type
        for each in loaded.applied.detached
    ] == ["VISITED"]
    assert_at(db, compiler, two)


# --- a plan from the graph ----------------------------------------------------


def test_a_plan_from_the_graph_removes_every_difference(db, tmp_path):
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    damage_everything(db)
    before = read_graph(db)

    plan = plan_from_graph(db, compiler.compile(one))

    assert read_graph(db) == before
    assert (plan.source, plan.target.commit, plan.errors) == (None, one, ())
    assert plan.deleted == ("refuge-planted",)
    assert plan.created == ("agency-tamberly-lands",)

    apply_plan(db, plan)

    assert_at(db, compiler, one)
    assert run(db, "MATCH (n:Person)-[r]-() RETURN type(r) AS type") == [], "a stray with the mark"
    assert [
        row["name"]
        for row in run(db, "MATCH (n:Person) RETURN n.name AS name")
    ] == ["Ada"]


def test_a_plan_from_the_graph_replaces_a_node_whose_key_is_gone(db, tmp_path):
    """Relationships of other programs on that node stop the plan or go with
    it, as on any node that a plan deletes."""
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) CREATE (:Person)-[:VISITED]->(n) REMOVE n._key")
    run(db, "MATCH (n:_Staged {_key: 'agency-tamberly-lands'}) SET n._key = 7")
    plan = read_plan(write_plan(plan_from_graph(db, compiler.compile(one))))
    before = contents(db), ledger_props(db)

    with pytest.raises(ForeignRelationships, match=r"\(:Person .*\)-\[VISITED\]->\(.*the ledger are unchanged"):
        apply_plan(db, plan, transaction_rows=1)

    assert (contents(db), ledger_props(db)) == before

    (visit,) = apply_plan(db, plan, foreign="detach", transaction_rows=1).detached

    assert visit.type == "VISITED"
    assert_at(db, compiler, one)


def test_a_plan_from_the_graph_removes_what_it_found_and_no_more(db, tmp_path):
    """A relationship that somebody doubles after the plan was made stays, and
    so does a node that got its key back."""
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-fernhollow'}) REMOVE n._key")
    plan = plan_from_graph(db, compiler.compile(one))
    run(db, "MATCH (n:_Staged {id: 'refuge-fernhollow'}) SET n._key = n.id, n.visits = 3")
    run(db, "MATCH (a:_Staged)-[:MANAGED_BY]->(b) CREATE (a)-[:MANAGED_BY {_staged: true}]->(b)")

    apply_plan(db, plan)
    visits, copy = check_graph(db, compiler).differences

    assert visits == "(refuge-fernhollow) visits: 3 in the database, nothing in the commit"
    assert copy.startswith("(refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) is there again, as the ")


def test_a_plan_from_the_graph_removes_labels_and_types_of_any_name(
    db,
    tmp_path,
):
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)

    for name in ("odd``label", "back\\u005Cslash", "\\u005Cu0060 DETACH DELETE n //"):
        run(db, f"MATCH (a:_Staged {{_key: 'refuge-quillbrook'}}) SET a:`{name}`")
        run(db, f"MATCH (a:_Staged), (b:_Staged) CREATE (a)-[:`{name}` {{_staged: true}}]->(b)")

    apply_plan(db, read_plan(write_plan(plan_from_graph(db, compiler.compile(one)))))

    assert_at(db, compiler, one)


def test_a_plan_from_the_graph_starts_from_a_ledger_that_holds_a_point(
    db,
    tmp_path,
):
    """No plan file can hold one."""
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    run(db, "MATCH (m:_StagingMeta) SET m.rules = point({x: 1, y: 2}), m.release = duration('P1D')")

    apply_plan(db, read_plan(write_plan(plan_from_graph(db, compiler.compile(one)))))

    assert_at(db, compiler, one)
    assert check_graph(db, compiler).same_rules


def test_a_plan_from_the_graph_names_what_is_new_and_what_waits(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, TWO | {
        "refuges/fernhollow.yaml": "id: refuge-fernhollow\nnear: refuge-nowhere\nsize: 4\n",
        "notes/reading.yaml": "a: 1\n",
    })
    load(db, compiler, one)
    step = compiler.plan(one, two)

    plan = plan_from_graph(db, compiler.compile(two))

    assert plan == replace(step, source=None, ledger=read_ledger(db).props)
    assert plan.names == (("property", "size", 1),)
    assert [edge.dst for edge in plan.pending] == ["refuge-nowhere"]
    assert [
        warning.code
        for warning in plan.warnings
    ] == ["UNCLAIMED_FILE"]


def test_a_plan_from_the_graph_to_a_commit_with_errors_holds_the_errors(
    db,
    tmp_path,
):
    compiler, (one, two) = repository(tmp_path, ONE, without(ONE, "agencies/"))
    load(db, compiler, one)

    plan = plan_from_graph(db, compiler.compile(two))

    assert [error.code for error in plan.errors] == ["DANGLING_REF"]
    assert plan.ops == ()


def test_a_plan_from_the_graph_needs_one(db, tmp_path):
    compiler, (one,) = repository(tmp_path, ONE)

    with pytest.raises(LedgerError, match="no ledger; load a commit with `gse load` first"):
        plan_from_graph(db, compiler.compile(one))


def test_a_plan_from_the_graph_is_refused_after_another_load(db, tmp_path):
    compiler, (one, two) = repository(tmp_path, ONE, TWO)
    load(db, compiler, one)
    plan = plan_from_graph(db, compiler.compile(one))
    load(db, compiler, two)

    with pytest.raises(StalePlanError, match="since it was read for this plan"):
        apply_plan(db, plan)


# --- the check ----------------------------------------------------------------


def damage_everything(db) -> None:
    """One change by hand of each kind that a check can find."""
    for statement in (
        "MATCH (n:_Staged {_key: 'agency-tamberly-lands'}) DETACH DELETE n",
        "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) SET n.name = 'Quill', n.visits = 3, n:Popular "
        "REMOVE n.founded",
        "MATCH (n:_Staged {_key: 'refuge-fernhollow'}) SET n.id = 7 REMOVE n:Refuge",
        "MATCH (:_Staged)-[r:NEAR]->(:_Staged) SET r.miles = 2.0",
        "MATCH (n:_Staged {_key: 'refuge-quillbrook'}), (m:_Staged {_key: 'refuge-fernhollow'}) "
        "CREATE (n)-[:NEAR {_staged: true}]->(m)",
        "CREATE (:_Staged:Refuge {_key: 'refuge-planted'})",
        "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) "
        "CREATE (n)-[:VISITED {_staged: true}]->(:Person {name: 'Ada'})",
    ):
        run(db, statement)


def test_a_check_has_a_line_for_each_difference(db, tmp_path):
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)
    damage_everything(db)

    checked = check_graph(db, compiler)
    *lines, stray = checked.differences

    assert lines == [
        "(agency-tamberly-lands): in the commit alone",
        '(refuge-fernhollow) id: 7 in the database, "refuge-fernhollow" in the commit',
        "(refuge-fernhollow) label Refuge: in the commit alone",
        "(refuge-quillbrook) founded: nothing in the database, 1987-05-02 in the commit",
        '(refuge-quillbrook) name: "Quill" in the database, "Quillbrook" in the commit',
        "(refuge-quillbrook) visits: 3 in the database, nothing in the commit",
        "(refuge-quillbrook) label Popular: in the database alone",
        "(refuge-fernhollow)-[NEAR]->(refuge-quillbrook) miles: 2.0 in the database, nothing in the commit",
        "(refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands): in the commit alone",
        "(refuge-quillbrook)-[NEAR]->(refuge-fernhollow): in the database alone",
        "(refuge-planted): in the database alone",
    ]
    assert stray.startswith("(refuge-quillbrook)-[VISITED]->(")
    assert "graphstage's mark and an end that is no node of the graph" in stray
    assert (checked.is_equal, checked.count, checked.commit) == (False, 12, one)


def test_a_check_shows_where_two_long_texts_differ(db, tmp_path):
    heron = "A heron stood in the reeds. " * 5
    compiler, (one,) = repository(tmp_path, ONE | {
        "refuges/quillbrook.yaml": f"id: refuge-quillbrook\nnotes: {heron}It flew off at noon.\n",
    })
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) SET n.notes = replace(n.notes, 'noon', 'dusk')")

    assert check_graph(db, compiler).differences == (
        '(refuge-quillbrook) notes: ...eds. It flew off at dusk." in the database, '
        '...eds. It flew off at noon." in the commit',
    )


def test_a_check_gives_the_first_differences_and_counts_them_all(db, tmp_path):
    compiler, (one,) = repository(tmp_path, refuges(*range(9)))
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged) SET n.visits = 1")

    checked = check_graph(db, compiler, limit=2)

    assert checked.differences == (
        "(refuge-000) visits: 1 in the database, nothing in the commit",
        "(refuge-001) visits: 1 in the database, nothing in the commit",
    )
    assert checked.count == 9


def test_a_check_leaves_out_what_other_programs_wrote_beside_the_graph(
    db,
    tmp_path,
):
    compiler, (one,) = repository(tmp_path, ONE | {
        "refuges/fernhollow.yaml": "id: refuge-fernhollow\nnear: [refuge-quillbrook, refuge-nowhere]\n",
    })
    load(db, compiler, one)
    run(db, "MATCH (n:_Staged), (m:_Staged) CREATE (n)-[:NEAR {miles: 1}]->(m)")
    run(db, "MATCH (n:_Staged) CREATE (n)-[:SEEN_BY]->(:Person {_key: 'refuge-fernhollow'})")

    checked = check_graph(db, compiler)

    assert checked.is_equal and checked.differences == ()
    assert (checked.nodes, checked.relationships, checked.pending) == (3, 2, 1)


def test_a_check_compares_a_graph_of_other_rules_and_says_so(db, tmp_path):
    compiler, (one,) = repository(tmp_path, ONE)
    load(db, compiler, one)

    assert check_graph(db, compiler).same_rules is True

    run(db, "MATCH (m:_StagingMeta) SET m.rules = 'those of another Python'")
    checked = check_graph(db, compiler)

    assert (checked.is_equal, checked.same_rules) == (True, False)


def test_a_graph_that_cannot_be_checked_raises(db, tmp_path):
    compiler, (one, two, broken) = repository(tmp_path, ONE, TWO, without(ONE, "agencies/"))
    other, (elsewhere,) = repository(tmp_path, THREE)

    with pytest.raises(LedgerError, match="no ledger; load a commit with `gse load` first"):
        check_graph(db, compiler)

    load(db, other, elsewhere)

    with pytest.raises(LedgerError, match=f"at {elsewhere[:7]}, which this clone lacks; get it with `git fetch`"):
        check_graph(db, compiler)

    run(db, "MATCH (m:_StagingMeta) SET m.applied_ref = $at", at=broken)

    with pytest.raises(PlanUnappliable, match="DANGLING_REF"):
        check_graph(db, compiler)

    clear_graph(db)
    kill(db, compiler, one)

    with pytest.raises(LedgerError, match=f"a first load of {one[:7]} is under way.*finish it with `gse load`"):
        check_graph(db, compiler)


# --- random histories ---------------------------------------------------------


def test_a_database_follows_random_histories(db, tmp_path):
    """Load the commits of random histories one after the other, with
    interruptions, changes by hand and another program's nodes and
    relationships in between. After each load the database holds the graph
    that a new compiler gives for the commit, and what the other program
    wrote."""
    seen = Counter()

    for seed in range(FIRST_SEED, FIRST_SEED + ROUNDS):
        run(db, "MATCH (n) DETACH DELETE n")
        Follower(db, tmp_path / f"history-{seed}", seed, seen).follow()

    if ROUNDS < 12:
        return  # a few histories leave some of this out

    assert seen["loads"] > 3 * ROUNDS
    assert {
        "refused",
        "interrupted",
        "from the graph",
        "damaged",
        "repaired by the load",
        "detached",
        "drift that stayed",
    } <= seen.keys()


class Follower:
    """A database that follows a history, and what it has to hold: `visits`
    has the relationships of another program by a number, as `(start, type,
    end)`, where Ada is a node of that program, and `marked` the keys of the
    staged nodes that it wrote on."""

    def __init__(self, db, folder: Path, seed: int, seen: Counter):
        self.db = db
        self.where = f"seed {seed}"
        self.rng = random.Random(seed)
        self.seen = seen
        self.repo, self.commits = commit_all(folder, history_of(seed, 8))
        self.compiler = Compiler(self.repo)
        self.at: str | None = None
        self.visits: dict[int, tuple[str, str, str]] = {}
        self.marked: set[str] = set()
        self.is_damaged = False
        run(db, "CREATE (:Person {name: 'Ada'})")

    def follow(self) -> None:
        for commit in self.commits:
            if self.at is not None:
                self.write_as_another_program()

            if self.at is not None and self.rng.random() < 0.3:
                self.damage()

            self.load(commit)

    def load(self, commit: str) -> None:
        """Load a commit, in some rounds with an interruption before."""
        if self.rng.random() < 0.4:
            self.call(commit, stop=Stop(self.rng.randrange(1, 4)))

        loaded = self.call(commit)

        if loaded is None:
            self.seen["refused"] += 1

            return

        self.seen["loads"] += 1
        self.at = commit

        if self.is_damaged:
            self.repair()

        self.compare()

    def call(self, commit: str, stop: Stop | None = None):
        """One call of `load`. Returns None for one that was refused or
        interrupted."""
        heard = Heard()
        loaded = None

        try:
            loaded = load(
                self.db,
                self.compiler,
                commit,
                foreign="detach",
                transaction_rows=self.rng.choice([3, 10, 5000]),
                takeover_wait=0,
                stopped=stop,
                planned=heard,
                progress=stop and stop.count,
            )
        except PlanUnappliable:
            assert not heard, self.where
        except ApplyInterrupted:
            self.seen["interrupted"] += 1

        self.note(heard, is_done=loaded is not None)

        return loaded

    def note(self, heard: list, is_done: bool) -> None:
        """Take over what the plans did to the other program. The last one of a
        call that was interrupted has deleted a part of its nodes."""
        there = {
            row["key"]
            for row in run(self.db, "MATCH (n:_Staged) RETURN n._key AS key")
        }

        for number, (plan, why, _) in enumerate(heard, start=1):
            is_whole = is_done or number < len(heard)
            gone = {
                key
                for key in plan.deleted
                if is_whole or key not in there
            }
            before = len(self.visits)
            self.forget(gone)
            self.seen["detached"] += len(self.visits) < before
            self.seen["repaired by the load"] += why == "it lacks what the plan changes"

            if plan.ledger is not None:
                self.seen["from the graph"] += 1
                self.marked.clear()

    def forget(self, gone: set[str]) -> None:
        self.marked -= gone
        self.visits = {
            number: visit
            for number, visit in self.visits.items()
            if not gone.intersection((visit[0], visit[2]))
        }

    # --- what others do -------------------------------------------------------

    def keys(self) -> list[str]:
        return sorted(
            row["key"]
            for row in run(self.db, "MATCH (n:_Staged) RETURN n._key AS key")
        )

    def write_as_another_program(self) -> None:
        keys = self.keys()

        for _ in range(3):
            start, end = self.rng.choice(["Ada", *keys]), self.rng.choice(keys)
            rel = self.rng.choice(["VISITED", "NEAR", "PARENT_OF"])
            number = max(self.visits, default=0) + 1
            self.visits[number] = (start, rel, end)
            run(
                self.db,
                "MATCH (a) WHERE a._key = $start OR a.name = $start AND a:Person "
                "MATCH (b:_Staged {_key: $end}) "
                f"CREATE (a)-[:{rel} {{number: $number}}]->(b)",
                start=start,
                end=end,
                number=number,
            )

        if self.rng.random() < 0.5:
            key = self.rng.choice(keys)
            self.marked.add(key)
            run(self.db, "MATCH (n:_Staged {_key: $key}) SET n:Popular, n.visits = 3", key=key)

    def damage(self) -> None:
        """A change by hand to what graphstage wrote."""
        self.seen["damaged"] += 1
        self.is_damaged = True
        key = self.rng.choice(self.keys())
        statement = self.rng.choice([
            "MATCH (n:_Staged {_key: $key}) DETACH DELETE n",
            "MATCH (n:_Staged {_key: $key})-[r {_staged: true}]-() DELETE r",
            "MATCH (n:_Staged {_key: $key})-[r {_staged: true}]-() SET r.role = 'nobody'",
            "MATCH (n:_Staged {_key: $key}) SET n.name = 'by hand' REMOVE n:Refuge:Track",
        ])
        run(self.db, statement, key=key)

        if "DETACH" in statement:
            self.forget({key})

    def repair(self) -> None:
        plan = plan_from_graph(self.db, self.compiler.compile(self.at))
        apply_plan(self.db, plan, foreign="detach")
        self.note([(plan, "", ())], is_done=True)
        self.is_damaged = False

    # --- what the database has to hold ----------------------------------------

    def compare(self) -> None:
        graph = Compiler(self.repo).compile(self.at).graph
        self.seen["drift that stayed"] += bool(self.marked)
        nodes, relationships = contents_of(Snapshot(
            {
                key: NodeRecord(node.labels | {"Popular"}, {**node.props, "visits": 3})
                if key in self.marked else node
                for key, node in graph.nodes.items()
            },
            graph.edges,
        ))
        relationships += [
            (*visit, [("number", repr(number))])
            for number, visit in self.visits.items()
        ]
        nodes.append((["Person"], [("name", "'Ada'")]))

        assert contents(self.db) == (sorted(nodes), sorted(relationships)), f"{self.where}: {self.at}"
        assert read_ledger(self.db).applied_ref == self.at
        assert check_graph(self.db, self.compiler).count == 2 * len(self.marked), self.where
