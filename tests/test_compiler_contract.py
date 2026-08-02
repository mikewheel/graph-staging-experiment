"""The contract for the compiler that does not exist yet. (All red.)

Every test in this file FAILS today, by design: the first line of each test
imports `graphstage`, and there is no `graphstage`. This file is the to-do
list, written before the design, so the design has something to answer to.

Run it:           pytest -m compiler
Expected today:   every test fails with ModuleNotFoundError: No module named 'graphstage'

The docstrings are the contract; they say *what* must hold, in plain language.
Where a sketch of *how* appears, it is one possible shape, not a decision.
When implementation starts, replace each body's NotImplementedError with a
real test; keep the docstring.

The interfaces these tests assume (fixture v2)
----------------------------------------------
YAML files are DATA (one file = one node). Python files under manifests/ are
RULES: NodeManifest subclasses, each carrying up to three strategies —
a label predicate `matches(ctx)`, an optional `identity` proposal, and
declared `edges` rules — all pure functions of one git tree, seen through a
FileContext. Manifest code is loaded from the tree of the commit being
compiled, never from the working directory (F1/F2 depend on this).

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
    graph after applying compiled diffs A0..`label`, measured by
    graph_snapshot.snapshot(). Sixteen commits, one promise.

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


@pytest.mark.parametrize("label", ["B1", "B2"])
def test_oracle_also_holds_in_the_path_identity_regime(label, path_identity_repo):
    """The Phase B parametrization, second regime: in the variant repo,
    people.py makes no identity proposal, so people key by PathIdentity.
    Expected outcomes differ from the FieldIdentity regime by design — but
    the oracle promise is regime-independent: materialize == increments,
    whatever the identity strategy resolves to."""
    the_library_under_design()
    raise NotImplementedError


# --- Phase A: adds, stitching, deferral (the POC floor) ----------------------


def test_a0_manifest_code_runs_from_the_tree_to_an_empty_graph(fixture_repo):
    """Compiling A0 discovers three NodeManifest subclasses in manifests/*.py
    — loaded from the git tree, not the working directory — and produces an
    empty graph and an empty migration. The base case, plus proof that rules
    live in the commit they govern."""
    the_library_under_design()
    raise NotImplementedError


def test_a1_declared_edge_is_stitched_with_no_edge_file(fixture_repo):
    """After A1: a (:Person) for alice keyed 'alice', a (:Team) for analytics,
    and one MEMBER_OF edge between them — conjured from `team: analytics`
    inside alice's file by the EdgeRule in people.py. No edge file exists
    anywhere in the repo."""
    the_library_under_design()
    raise NotImplementedError


def test_a2_missing_target_defers_and_reports_a_pending_edge(fixture_repo):
    """bob's team 'mna' does not exist at A2. The rule says on_missing: defer,
    so bob's node lands, no edge is created, and the compile output reports
    exactly one pending obligation. Pending edges are visible, never
    silent — out-of-order arrival is a stated feature, not an accident."""
    the_library_under_design()
    raise NotImplementedError


def test_a3_pending_edge_lands_although_bob_is_not_in_the_diff(fixture_repo):
    """A3's diff names only teams/mna.yaml — yet applying it must create
    bob's MEMBER_OF edge and retire the pending obligation. Something has to
    consult the pending index on every add. The first commutation-forcer; a
    naive delta-only compiler fails here."""
    the_library_under_design()
    raise NotImplementedError


def test_a4_property_update_compiles_to_a_minimal_changeset(fixture_repo):
    """Changing alice's name is one SetProps on one node: no edge ops, no
    node churn, no label ops. Guards against 'rebuild the node and its
    edges' laziness."""
    the_library_under_design()
    raise NotImplementedError


# --- Phase B: identity is a declared policy with known tradeoffs -------------


def test_b1_rename_compiles_to_nothing_under_field_identity(fixture_repo):
    """bob.yaml -> robert.yaml with the same `id: bob` inside. Under
    FieldIdentity("id") the graph is UNCHANGED: the migration is empty. A
    rename is a filesystem event, not a data event — the demo moment."""
    the_library_under_design()
    raise NotImplementedError


def test_b1_rename_is_delete_plus_create_under_path_identity(path_identity_repo):
    """Same commit, other regime: with people keyed by path, the node
    'people/bob.yaml' dies and 'people/robert.yaml' is born; declared edges
    re-stitch (re-deferred per policy where targets allow). This is
    PathIdentity's documented sharp edge, asserted, not hidden."""
    the_library_under_design()
    raise NotImplementedError


def test_b2_id_edit_rekeys_the_node_under_field_identity(fixture_repo):
    """alice's id becomes 'alicia' in place; the path never moves. Under
    FieldIdentity the node keyed 'alice' is deleted and 'alicia' created —
    the 'typo fix destroys history' sharp edge. The compile output must
    carry a loud warning naming the rekeyed node."""
    the_library_under_design()
    raise NotImplementedError


def test_b2_id_edit_is_a_plain_update_under_path_identity(path_identity_repo):
    """Same commit, other regime: the path is stable, so this is a plain
    property update; nothing else moves. The B1/B2 pair is the regime
    tradeoff table, executable."""
    the_library_under_design()
    raise NotImplementedError


def test_b3_conflicting_identity_proposals_fail_compile(fixture_repo):
    """On b3-conflict, grace matches People (proposes FieldIdentity("id"))
    and IdentityProbe (proposes FieldIdentity("email")), and the two keys
    differ. Unanimity rule: the compile FAILS, and the error names
    people/grace.yaml and both strategies. Ambiguity is loud, never a coin
    flip — there is no precedence ordering anywhere."""
    the_library_under_design()
    raise NotImplementedError


def test_b3_agreeing_identity_proposals_compile_clean(fixture_repo):
    """On b3-agree the probe proposes FieldIdentity("id"), same as People:
    both proposals yield 'grace', unanimity holds, the compile is silent.
    Concord is the common case and must cost nothing."""
    the_library_under_design()
    raise NotImplementedError


# --- Phase C: auto-hydrated edges (convention layer) -------------------------


def test_c1_resolving_path_becomes_an_auto_edge(fixture_repo):
    """carol's `mentor: people/alice.yaml` has no declared rule, but the
    string resolves to a data file in the same tree — so an auto-edge
    (:carol)-[:MENTOR]->(alice's node) is emitted. Existence-gated, with the
    type name from fixed canonicalization of the field name."""
    the_library_under_design()
    raise NotImplementedError


def test_c2_unresolved_path_is_inert_with_no_pending_obligation(fixture_repo):
    """dave's `buddy: people/erin.yaml` resolves to nothing at C2. No edge,
    and — unlike the declared layer's defer — NO pending obligation. The
    string stays as an inert property. The compiler doesn't gamble on
    guesses it cannot verify against the tree."""
    the_library_under_design()
    raise NotImplementedError


def test_c3_auto_edge_materializes_when_the_target_arrives(fixture_repo):
    """C3 adds erin; dave's file is not in the diff — yet the BUDDY auto-edge
    must now appear. The compiler keeps a reverse index of unresolved
    path-like candidates and re-checks it on every add. The second
    commutation-forcer; this test is what makes existence-gating honest."""
    the_library_under_design()
    raise NotImplementedError


def test_c4_reference_update_compiles_to_an_edge_swap(fixture_repo):
    """carol's mentor moves from people/alice.yaml to people/robert.yaml:
    exactly one auto-edge deleted and one created; carol's node is not
    rebuilt. Reference update as edge churn, on the convention layer."""
    the_library_under_design()
    raise NotImplementedError


def test_auto_edge_type_names_are_canonical():
    """The convention layer's edge names come from one fixed, deterministic
    canonicalization — snake/kebab/camel to UPPER_SNAKE — frozen forever:

        canon("mentor")     == "MENTOR"
        canon("reportsTo")  == "REPORTS_TO"
        canon("works-with") == "WORKS_WITH"
    """
    the_library_under_design()
    raise NotImplementedError


# --- Phase D: labels are derived, not sticky ---------------------------------


def test_d1_labels_stack_on_one_node(fixture_repo):
    """frank matches People (email) and Employees (employee_no): ONE node,
    labels :Person:Employee stacked. Both manifests propose
    FieldIdentity("id"), the proposals agree, and unanimity passes in
    silence. Predicates stack; no pre-sorted directories required."""
    the_library_under_design()
    raise NotImplementedError


def test_d2_label_comes_off_when_the_predicate_stops_matching(fixture_repo):
    """frank loses employee_no; the :Employee label is removed from the
    existing node while identity, properties, and edges stay untouched.
    Predicates are re-evaluated per commit — labels flip with content; they
    are adjectives, not tattoos."""
    the_library_under_design()
    raise NotImplementedError


# --- Phase E: deletes and policy ---------------------------------------------


def test_e1_cascade_removes_team_and_incident_edges(fixture_repo):
    """With on_delete: cascade, deleting teams/analytics.yaml removes the
    Team node and every edge pointing into it — and nothing else. Member
    nodes remain."""
    the_library_under_design()
    raise NotImplementedError


def test_e2_block_policy_refuses_to_compile(fixture_repo):
    """On e2-block the teams manifest says on_delete: block. Compiling the
    deletion commit (E2-BLOCK-2) must FAIL, listing the dependent edges,
    before anything touches the database. The same delta compiles fine on
    main — policy is enforced at plan time from the rules at the target
    commit, not discovered at apply time."""
    the_library_under_design()
    raise NotImplementedError


# --- Phase F: manifest evolution (full-refresh path) -------------------------


def test_f1_manifest_addition_refreshes_to_a_minimal_delta(fixture_repo):
    """F1 adds manifests/contractors.py; zero data files change. The compiler
    detects a manifest-touching diff and switches to full-refresh mode:
    recompute affected datasets wholesale from the tree, diff against ledger
    state, and emit only the delta — here, exactly two AddLabel(:Contractor)
    ops, for dave and erin, whose `agency` fields predate the rule. Schema
    evolution and data evolution are one commit log."""
    the_library_under_design()
    raise NotImplementedError


def test_f2_identity_switch_mass_rekeys_a_dataset(fixture_repo):
    """F2 edits one line of people.py: FieldIdentity("id") becomes
    FieldIdentity("email"). Every Person node re-keys; edges follow. The
    oracle defines the answer and incremental full-refresh must match.
    (Stretch by declaration: marking this xfail at implementation deadline
    is acceptable — naming the trap is worth nearly as much as passing it.)"""
    the_library_under_design()
    raise NotImplementedError
