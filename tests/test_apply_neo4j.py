"""Apply: transaction + compare-and-swap, against a real Neo4j — SPEC §7.
(Milestone M7; red until then; skips politely when Neo4j is down.)

This file restates the oracle invariant at the database level — the original
red-suite framing: wiping the database and rebuilding from a tree must equal
incrementally applying compiled plans, measured by
tests/support/graph_snapshot.snapshot(). It also pins the ledger discipline:
a stale plan physically cannot fire, an unappliable plan is refused before
anything is written, and the foreign-data contract holds (foreign props
preserved and ignored; foreign edges block managed deletes loudly).

WARNING: these tests WIPE the configured database. Point .env at a
dedicated, blank-slate instance (the compose file provides one).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from graphstage import (
    ApplyError,
    CompileFailed,
    LedgerError,
    PlanUnappliable,
    Snapshot,
    StalePlanError,
    build_plan,
    materialize,
)
from graphstage.db import CONSTRAINTS, apply_plan, init_ledger
from tests.support.compiler_harness import PARENT, mini_repo
from tests.support.fixture_repo import MAIN_LABELS
from tests.support.graph_snapshot import GraphSnapshot, _canon, _node_key, snapshot

pytestmark = [pytest.mark.compiler, pytest.mark.neo4j]


@pytest.fixture()
def db(neo4j_driver):
    """The driver, with the database wiped before and after each test."""

    def wipe():
        with neo4j_driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")

    wipe()
    yield neo4j_driver
    wipe()


def expected_db(snap: Snapshot, applied_ref: str) -> GraphSnapshot:
    """What the database must look like after applying `snap`: every managed
    node carries :_Staged and _key on top of its derived labels and file
    props, plus the (:_StagingMeta) ledger singleton."""

    def db_node(key: str):
        record = snap.nodes[key]
        return _node_key(
            [*record.labels, "_Staged"], {**record.props, "_key": key}
        )

    nodes = [db_node(key) for key in snap.nodes]
    nodes.append(_node_key(["_StagingMeta"], {"applied_ref": applied_ref, "singleton": True}))
    relationships = [
        (db_node(src), rel_type, _canon({}), db_node(dst))
        for (src, rel_type, dst) in snap.edges
    ]
    return GraphSnapshot(
        nodes=tuple(sorted(nodes, key=repr)),
        relationships=tuple(sorted(relationships, key=repr)),
    )


def sha(fx, label: str) -> str:
    return str(fx.commits[label])


# --- cold start ---------------------------------------------------------------


def test_cold_start_materializes_the_whole_tree(db, fixture_repo):
    """`gse apply --init <ref>`: materialize + emit-all onto a blank
    database, ledger stamped with the ref."""
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "D2"))
    expected = expected_db(
        materialize(fixture_repo.repo, fixture_repo.commits["D2"]), sha(fixture_repo, "D2")
    )
    assert snapshot(db) == expected


def test_cli_init_reports_what_it_wrote(db, fixture_repo):
    """A2 leaves bob's team unresolved. The driver fixture has loaded the
    database settings into the environment, so the command inherits them."""
    result = subprocess.run(
        [
            sys.executable, "-m", "graphstage",
            "apply", "--init", sha(fixture_repo, "A2"),
            "--repo", str(fixture_repo.path),
        ],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "Pending obligations (visible, not applied):",
        "  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]",
        f"ledger initialized at {sha(fixture_repo, 'A2')[:7]}; cold start applied: "
        "3 node(s), 1 edge(s)",
    ]
    assert snapshot(db) == expected_db(
        materialize(fixture_repo.repo, sha(fixture_repo, "A2")), sha(fixture_repo, "A2")
    )


def test_init_refuses_a_second_ledger(db, fixture_repo):
    init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A1"))
    with pytest.raises(LedgerError):
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "A1"))


def test_init_refuses_a_tree_that_does_not_compile(db, fixture_repo):
    """B4-DUP holds two files with one key. The tree is compiled before the
    database is touched, so nothing is written."""
    with pytest.raises(CompileFailed):
        init_ledger(db, fixture_repo.repo, sha(fixture_repo, "B4-DUP"))

    assert snapshot(db).is_empty


# --- the database-level oracle ------------------------------------------------


def test_incremental_applies_match_wipe_and_rebuild_in_the_database(db, fixture_repo):
    """The heart of the original red suite, now at M7: cold-start at A0, then
    apply every per-commit plan through D2; after every commit the live graph
    equals the wipe-and-rebuild of that commit's tree."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    for label in MAIN_LABELS[: MAIN_LABELS.index("D2") + 1]:
        if PARENT[label] is None:
            continue
        plan = build_plan(repo, sha(fixture_repo, PARENT[label]), sha(fixture_repo, label))
        apply_plan(db, plan)
        expected = expected_db(materialize(repo, fixture_repo.commits[label]), sha(fixture_repo, label))
        assert snapshot(db) == expected, label


# --- ledger discipline (SPEC §7) ----------------------------------------------


def test_stale_plan_physically_cannot_fire(db, fixture_repo):
    """The CAS: a plan whose from_ref no longer matches the ledger aborts the
    whole transaction — graph and ledger both unmoved."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    plan = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    apply_plan(db, plan)
    after_first = snapshot(db)

    with pytest.raises(StalePlanError) as stale:
        apply_plan(db, plan)  # the ledger has moved to A1; this plan is stale

    assert snapshot(db) == after_first
    assert f"re-plan from {sha(fixture_repo, 'A1')}" in str(stale.value)


def test_init_refuses_managed_nodes_left_without_a_ledger(db, fixture_repo):
    """A cold start deletes nothing. Run over the remains of an earlier
    graph, it would leave every node the commit does not produce."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A3"))

    with db.session() as session:
        session.run("MATCH (m:_StagingMeta) DELETE m").consume()

    before = snapshot(db)

    with pytest.raises(LedgerError) as refused:
        init_ledger(db, repo, sha(fixture_repo, "A1"))

    left = len(materialize(repo, sha(fixture_repo, "A3")).nodes)

    assert f"no ledger and {left} managed (:_Staged) node(s)" in str(refused.value)
    assert snapshot(db) == before


def test_two_cold_starts_at_once_leave_one_ledger(db, fixture_repo):
    """The first cold start has created its ledger and not yet committed.
    The second cannot see that node, so only the database can stop it."""
    repo = fixture_repo.repo
    outcome: list[BaseException | None] = []

    def second_init() -> None:
        try:
            init_ledger(db, repo, sha(fixture_repo, "A1"))
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    waiting = threading.Thread(target=second_init)

    with db.session() as session:
        for constraint in CONSTRAINTS:
            session.run(constraint).consume()

        with session.begin_transaction() as first:
            first.run(
                "CREATE (m:_StagingMeta {singleton: true, applied_ref: $ref})",
                ref=sha(fixture_repo, "A0"),
            ).consume()
            waiting.start()
            time.sleep(1.5)  # long enough for the second init to reach its CREATE
            first.commit()

    waiting.join(timeout=30)

    assert [type(result) for result in outcome] == [LedgerError]
    assert snapshot(db) == expected_db(Snapshot.empty(), sha(fixture_repo, "A0"))


def test_a_plan_for_a_database_with_no_ledger_says_to_init(db, fixture_repo):
    plan = build_plan(fixture_repo.repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))

    with pytest.raises(LedgerError) as refused:
        apply_plan(db, plan)

    assert "no ledger; run `gse apply --init <ref>` first" in str(refused.value)
    assert snapshot(db) == GraphSnapshot(nodes=(), relationships=())


def test_two_ledger_nodes_are_reported_as_such(db, fixture_repo):
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))

    with db.session() as session:
        session.run("CREATE (:_StagingMeta {applied_ref: $ref})", ref=sha(fixture_repo, "A0")).consume()

    before = snapshot(db)

    with pytest.raises(LedgerError) as refused:
        apply_plan(db, build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1")))

    assert "has 2 (:_StagingMeta) ledger nodes" in str(refused.value)
    assert snapshot(db) == before


def test_an_apply_that_waited_for_the_ledger_sees_where_it_went(db, fixture_repo):
    """Two applies start from A0. While the first holds the ledger, the
    second waits. Once the first commits, the second must find the ledger
    moved, and leave the graph alone."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A0"))
    second = build_plan(repo, sha(fixture_repo, "A0"), sha(fixture_repo, "A1"))
    outcome: list[BaseException | None] = []

    def apply_second() -> None:
        try:
            apply_plan(db, second)
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    waiting = threading.Thread(target=apply_second)

    with db.session() as session, session.begin_transaction() as first:
        first.run("MATCH (m:_StagingMeta) SET m._lock = true").consume()
        waiting.start()
        time.sleep(1.5)  # long enough for the second apply to reach the ledger
        first.run(
            "MATCH (m:_StagingMeta) SET m.applied_ref = $ref REMOVE m._lock",
            ref=sha(fixture_repo, "A3"),
        ).consume()
        first.commit()

    waiting.join(timeout=30)

    assert [type(result) for result in outcome] == [StalePlanError]
    assert snapshot(db) == expected_db(Snapshot.empty(), sha(fixture_repo, "A3"))


def test_unappliable_plan_is_refused_before_touching_the_database(db, fixture_repo):
    """`apply` refuses any plan containing a CompileError — the e2-block
    deletion never reaches the database."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "E2-BLOCK-1"))
    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"))
    with pytest.raises(PlanUnappliable):
        apply_plan(db, plan)
    assert snapshot(db) == before


# --- the foreign-data contract (SPEC §7) --------------------------------------


def test_foreign_props_are_preserved_and_ignored(db, fixture_repo):
    """Enrichment cohabitation: SetProps is `SET n += $set`, so properties
    the compiler never wrote survive updates untouched."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A3"))
    with db.session() as session:
        session.run("MATCH (n:_Staged {_key: 'alice'}) SET n.enriched_by = 'ml-pipeline'")
    apply_plan(db, build_plan(repo, sha(fixture_repo, "A3"), sha(fixture_repo, "A4")))
    with db.session() as session:
        row = session.run(
            "MATCH (n:_Staged {_key: 'alice'}) RETURN n.enriched_by AS foreign, n.name AS name"
        ).single()
    assert row["foreign"] == "ml-pipeline"
    assert row["name"] == "Alicia Nguyen"


def test_foreign_edges_block_managed_deletes_loudly(db, fixture_repo):
    """DeleteNode is plain DELETE, never DETACH: an edge the compiler doesn't
    know about makes the delete fail, the transaction roll back, and the
    ledger stay put — a free drift alarm, by design."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "D2"))
    with db.session() as session:
        session.run(
            "CREATE (f:Foreign {name: 'annotator'}) "
            "WITH f MATCH (t:_Staged {_key: 'analytics'}) CREATE (f)-[:ANNOTATES]->(t)"
        )
    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "D2"), sha(fixture_repo, "E1"))

    with pytest.raises(ApplyError) as refused:
        apply_plan(db, plan)

    assert "`- (analytics)` still has ANNOTATES" in str(refused.value)
    assert "rolled back" in str(refused.value)
    assert snapshot(db) == before  # rollback: graph AND ledger unmoved


def test_a_statement_the_database_refuses_is_named_by_its_op(db, fixture_repo):
    """A constraint someone else put on the graph refuses one create. The
    error names the plan line, and nothing of the plan stays."""
    repo = fixture_repo.repo
    init_ledger(db, repo, sha(fixture_repo, "A1"))

    with db.session() as session:
        session.run("CREATE (:Person {name: 'Bob Okafor'})").consume()
        session.run(
            "CREATE CONSTRAINT foreign_person_name IF NOT EXISTS "
            "FOR (p:Person) REQUIRE p.name IS UNIQUE"
        ).consume()

    before = snapshot(db)
    plan = build_plan(repo, sha(fixture_repo, "A1"), sha(fixture_repo, "A2"))

    try:
        with pytest.raises(ApplyError) as refused:
            apply_plan(db, plan)
    finally:
        with db.session() as session:
            session.run("DROP CONSTRAINT foreign_person_name IF EXISTS").consume()

    assert "the database refused `+ (bob :Person) props: " in str(refused.value)
    assert "rolled back" in str(refused.value)
    assert snapshot(db) == before


# --- property types reach the database ----------------------------------------

THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_a_type_change_reaches_the_database(db, tmp_path):
    """`flag: true` becomes `flag: 1` and `count: 2` becomes `count: 2.0`.
    Python compares each pair equal; Neo4j stores a boolean, an integer and a
    float as different values, and the plan must move the stored ones."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": "id: a\nflag: true\ncount: 2\n",
    }
    child = parent | {"things/a.yaml": "id: a\nflag: 1\ncount: 2.0\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    init_ledger(db, repo, str(old))
    apply_plan(db, build_plan(repo, str(old), str(new)))

    assert snapshot(db) == expected_db(materialize(repo, new), str(new))

    with db.session() as session:
        row = session.run("MATCH (n:_Staged {_key: 'a'}) RETURN n.flag AS flag, n.count AS count").single()

    assert type(row["flag"]) is int and type(row["count"]) is float


@pytest.mark.parametrize(
    "field",
    [
        "full name",
        "caf\\u00e9",
        "c:\\users",
        "zz\\u0060 WITH n MATCH (m) SET m.pwned = true //",
    ],
)
def test_removing_a_field_removes_that_property_and_nothing_else(db, tmp_path, field):
    """Neo4j replaces `\\uXXXX` escapes in the query text before parsing it.
    Written into the text, the second name removed nothing, the third made
    the statement fail, and the fourth ran its tail as Cypher against every
    node."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": json.dumps({"id": "a", field: "x"}),
        "things/bystander.yaml": "id: bystander\n",
    }
    child = parent | {"things/a.yaml": "id: a\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    init_ledger(db, repo, str(old))
    apply_plan(db, build_plan(repo, str(old), str(new)))

    assert snapshot(db) == expected_db(materialize(repo, new), str(new))
