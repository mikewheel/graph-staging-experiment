"""The contract for the compiler that does not exist yet. (All red.)

Every test in this file FAILS today, by design: the first line of each test
imports `graphstage`, and there is no `graphstage`. This file is the to-do
list, written before the design, so the design has something to answer to.

Run it:           pytest -m compiler
Expected today:   every test fails with ModuleNotFoundError: No module named 'graphstage'

The docstrings are the contract; they say *what* must hold, in plain language.
Where a sketch of *how* appears, it is one possible shape, not a decision —
the whole point of this phase is to whiteboard the design with the DiffDeltas
in front of us. When implementation starts, replace each body's
NotImplementedError with a real test; keep the docstring.

The oracle, in one paragraph
----------------------------
For any commit there are two ways to get a graph. (1) Wipe the database and
load the commit's full file tree from scratch. (2) Take the graph as of the
parent commit and apply only the compiled diff. The library's core promise is
that (1) and (2) always agree. So these tests never hand-write an expected
graph: they hand-write *files* (see tests/support/fixture_repo.py), and
tests/support/graph_snapshot.py measures both sides. Once these run for real,
they will wipe and rewrite the configured database — which is why this project
wants a dedicated, blank-slate Neo4j.
"""

from __future__ import annotations

import pytest

from tests.support.fixture_repo import MAIN_LABELS

pytestmark = pytest.mark.compiler


def the_library_under_design():
    """Every red test calls this first, so every red test fails at the same
    honest place: there is no implementation yet."""
    import graphstage  # noqa: F401  <- ModuleNotFoundError is today's expected outcome

    return graphstage


# --- the heart of the suite: oracle equivalence, one test per commit ---------


@pytest.mark.parametrize("label", MAIN_LABELS)
def test_incremental_apply_matches_wipe_and_rebuild(label, fixture_repo):
    """Materialize-from-scratch(tree at `label`) == incrementally-maintained
    graph after applying compiled diffs C0..`label`, measured by
    graph_snapshot.snapshot(). Nine commits, one promise.

    A sketch of the eventual body (not normative):

        gs = the_library_under_design()
        driver = ...connect, skip if Neo4j is down...
        # side 1: the oracle
        wipe(driver); gs.materialize(fixture_repo.path, at=label, driver=driver)
        expected = snapshot(driver)
        # side 2: the increments
        wipe(driver)
        for step in MAIN_LABELS[: MAIN_LABELS.index(label) + 1]:
            gs.compile(fixture_repo.path, commit=step).apply(driver)
        assert snapshot(driver) == expected
    """
    the_library_under_design()
    raise NotImplementedError("write the oracle-equivalence body once the design lands")


# --- named behaviors the oracle alone doesn't pin ----------------------------


def test_c3_pending_edge_materializes_from_the_team_side(fixture_repo):
    """C2 left bob's MEMBER_OF edge pending (on_missing: defer). C3's diff
    names only teams/mna.yaml — yet applying it must create bob's edge.
    Something has to remember (or recompute) deferred edges; bob's file is
    not in the delta list. This is the out-of-order-arrival story that makes
    the streaming extension credible later."""
    the_library_under_design()
    raise NotImplementedError


def test_c4_property_update_compiles_to_node_ops_only(fixture_repo):
    """Changing alice's name must not touch relationships: the compiled
    migration for C4 contains no edge create or delete. Guards against
    'rebuild the node and its edges' laziness."""
    the_library_under_design()
    raise NotImplementedError


def test_c5_pure_rename_compiles_to_nothing(fixture_repo):
    """bob.yaml -> robert.yaml with the same id inside is a filesystem event,
    not a data event. The compiled migration for C5 must be empty. Identity
    belongs to the key field, not the filename — the demo moment."""
    the_library_under_design()
    raise NotImplementedError


def test_c6_reference_change_compiles_to_edge_swap(fixture_repo):
    """alice: analytics -> mna is exactly one edge deleted and one created;
    her node's properties are not rewritten."""
    the_library_under_design()
    raise NotImplementedError


def test_c7_cascade_removes_node_and_incoming_edges(fixture_repo):
    """With on_delete: cascade, deleting teams/analytics.yaml removes the Team
    node and every edge pointing into it — and nothing else."""
    the_library_under_design()
    raise NotImplementedError


def test_c7_block_variant_refuses_to_compile(fixture_repo):
    """On branch c7-block the manifest says on_delete: block. Compiling the
    deletion commit (B-BLOCK-2) must fail loudly, before anything touches the
    database. A failing compile is a feature: the same delta compiles fine on
    main, so policy must come from the manifest at the target commit."""
    the_library_under_design()
    raise NotImplementedError


def test_c8_id_change_in_place_is_delete_plus_create(fixture_repo):
    """THE TRAP. Git says 'modified'; semantically the person 'bob' is gone
    and 'robert' now exists. After C8: no node keyed bob, a node keyed robert,
    edges rewired accordingly. A path-keyed implementation silently corrupts
    here — it would update bob in place and nothing would look wrong. Keying
    nodes by (dataset, key value) is the only correct reading, which means
    parsing *both* sides of every modified file."""
    the_library_under_design()
    raise NotImplementedError


def test_mixed_commit_composes_all_behaviors(fixture_repo):
    """extras/mixed-commit adds carol, edits alice, and renames the mna team
    *file* (id unchanged) — all in one commit. Real repos change many files at
    a time; oracle equivalence must hold when behaviors interleave."""
    the_library_under_design()
    raise NotImplementedError


def test_duplicate_key_across_files_fails_compile(fixture_repo):
    """extras/key-collision: two files both claim id 'alice'. Compile must
    fail and name both paths. Last-write-wins would corrupt silently."""
    the_library_under_design()
    raise NotImplementedError


def test_invalid_yaml_fails_compile_before_touching_the_graph(fixture_repo):
    """extras/invalid-yaml: a file that will not parse fails the whole
    compile. No partial migration is emitted, nothing is applied."""
    the_library_under_design()
    raise NotImplementedError


def test_unmatched_file_compiles_to_nothing(fixture_repo):
    """extras/unmatched-file: docs/notes.md matches no dataset glob, so the
    compiled migration for that commit is empty. The manifest scopes the
    world; git does not."""
    the_library_under_design()
    raise NotImplementedError
