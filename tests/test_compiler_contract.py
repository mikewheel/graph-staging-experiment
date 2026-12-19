"""The contract for the compiler. (Red until each milestone lands.)

This file began life all-red on purpose: every test imported `graphstage`
before it existed, and the docstrings were the design contract. The library
now exists; each body is the real test its docstring promised, and the suite
turns green milestone by milestone (SPEC §11) — Phase A at M2 (the POC
floor), B at M3, C+D at M4, E+F at M5.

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
For any commit there are two ways to get a graph. (1) Rebuild from scratch:
`materialize` the commit's full file tree. (2) Take the graph as of the
parent commit and apply only the compiled diff. The library's core promise is
that (1) and (2) always agree — SPEC §8 states it on in-memory Snapshots:

    apply_changeset(state_{n-1}, compile_delta(...)) == materialize(repo, ref_n)

So these tests never hand-write an expected graph: they hand-write *files*
(tests/support/fixture_repo.py) and compare Snapshot values. Hand-written
goldens appear ONLY where the spec allows them — error/warning content,
Cypher text, and the A1/C1/D1 spot-pins that keep the oracle from agreeing
with itself into a corner. The database-level restatement of the same
invariant (wipe Neo4j and rebuild vs. incremental apply) lives in
tests/test_apply_neo4j.py, milestone M7.
"""

from __future__ import annotations

import pytest

from graphstage import (
    AddLabel,
    CompileFailed,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    NodeRecord,
    RemoveLabel,
    SetProps,
    Snapshot,
    apply_changeset,
    canon,
    compile_errors,
    compile_warnings,
    load_manifests,
    materialize,
    pending_edges,
    state_ops,
)
from tests.support.compiler_harness import (
    as_bag,
    changeset_at,
    compile_step,
    oracle_at,
    state_at,
)
from tests.support.fixture_repo import MAIN_LABELS

pytestmark = pytest.mark.compiler

"""
The file contents as prop dicts. They restate fixture_repo's YAML constants
for the few tests that pin a value directly, which SPEC §8 allows.
"""
ALICE_V1_PROPS = {"id": "alice", "name": "Alice Nguyen", "email": "alice@acme.example", "team": "analytics"}
ALICE_V3_PROPS = {"id": "alicia", "name": "Alicia Nguyen", "email": "alice@acme.example", "team": "analytics"}
BOB_PROPS = {"id": "bob", "name": "Bob Okafor", "email": "bob@acme.example", "team": "mna"}
CAROL_V1_PROPS = {"id": "carol", "name": "Carol Ibarra", "email": "carol@acme.example", "mentor": "people/alice.yaml"}
DAVE_PROPS = {"id": "dave", "name": "Dave Patel", "email": "dave@acme.example", "agency": "Initech Staffing", "buddy": "people/erin.yaml"}
ERIN_PROPS = {"id": "erin", "name": "Erin Kowalski", "email": "erin@acme.example", "agency": "Vandelay Staffing"}
FRANK_V1_PROPS = {"id": "frank", "name": "Frank Morrow", "email": "frank@acme.example", "employee_no": 7401}
GRACE_PROPS = {"id": "grace", "name": "Grace Unruh", "email": "grace@acme.example", "probe": "unanimity"}
IVAN_PROPS = {"id": "bob", "name": "Ivan Petrov", "email": "ivan@acme.example"}
ANALYTICS_PROPS = {"id": "analytics", "name": "Analytics"}
MNA_PROPS = {"id": "mna", "name": "Mergers & Acquisitions"}


# --- the heart of the suite: oracle equivalence, one test per commit ---------

ORACLE_LABELS = [
    pytest.param(label) if label != "F2"
    else pytest.param(
        label,
        marks=pytest.mark.xfail(
            reason="v0 refuses F2 with REIDENTIFICATION_UNSUPPORTED (SPEC §0.1/§3.3); "
            "this row documents the oracle-defined target semantics",
            strict=True,
        ),
    )
    for label in MAIN_LABELS
]


@pytest.mark.parametrize("label", ORACLE_LABELS)
def test_incremental_apply_matches_wipe_and_rebuild(label, fixture_repo):
    """Materialize-from-scratch(tree at `label`) == incrementally-maintained
    graph after applying compiled diffs A0..`label`. Sixteen commits, one
    promise — measured on Snapshot values per SPEC §8, and never on a
    hand-written expected graph."""
    assert state_at(fixture_repo, label) == oracle_at(fixture_repo, label)


@pytest.mark.parametrize("label", ["B1", "B2"])
def test_oracle_also_holds_in_the_path_identity_regime(
    label,
    path_identity_repo,
):
    """The Phase B parametrization, second regime: in the variant repo,
    people.py makes no identity proposal, so people key by PathIdentity.
    Expected outcomes differ from the FieldIdentity regime by design — but
    the oracle promise is regime-independent: materialize == increments,
    whatever the identity strategy resolves to."""
    assert state_at(path_identity_repo, label) == oracle_at(path_identity_repo, label)


# --- Phase A: adds, stitching, deferral (the POC floor) ----------------------


def test_a0_manifest_code_runs_from_the_tree_to_an_empty_graph(fixture_repo):
    """Compiling A0 discovers three NodeManifest subclasses in manifests/*.py
    — loaded from the git tree, not the working directory — and produces an
    empty graph and an empty migration. The base case, plus proof that rules
    live in the commit they govern."""
    manifests = load_manifests(fixture_repo.repo, fixture_repo.commits["A0"])
    assert [m.qualname for m in manifests] == ["employees.Employees", "people.People", "teams.Teams"]
    assert oracle_at(fixture_repo, "A0") == Snapshot.empty()
    assert changeset_at(fixture_repo, "A0") == []


def test_a1_declared_edge_is_stitched_with_no_edge_file(fixture_repo):
    """After A1: a (:Person) for alice keyed 'alice', a (:Team) for analytics,
    and one MEMBER_OF edge between them — conjured from `team: analytics`
    inside alice's file by the EdgeRule in people.py. No edge file exists
    anywhere in the repo. (A direct oracle spot-pin, licensed by SPEC §8.)"""
    expected = Snapshot(
        nodes={
            "alice": NodeRecord(frozenset({"Person"}), ALICE_V1_PROPS),
            "analytics": NodeRecord(frozenset({"Team"}), ANALYTICS_PROPS),
        },
        edges=frozenset({("alice", "MEMBER_OF", "analytics")}),
    )
    assert oracle_at(fixture_repo, "A1") == expected
    assert as_bag(state_ops(changeset_at(fixture_repo, "A1"))) == as_bag(
        [
            CreateNode("alice", frozenset({"Person"}), ALICE_V1_PROPS),
            CreateNode("analytics", frozenset({"Team"}), ANALYTICS_PROPS),
            CreateEdge("alice", "MEMBER_OF", "analytics"),
        ]
    )


def test_a2_missing_target_defers_and_reports_a_pending_edge(fixture_repo):
    """bob's team 'mna' does not exist at A2. The rule says on_missing: defer,
    so bob's node lands, no edge is created, and the compile output reports
    exactly one pending obligation. Pending edges are visible, never
    silent — out-of-order arrival is a stated feature, not an accident."""
    cs = changeset_at(fixture_repo, "A2")
    assert as_bag(state_ops(cs)) == as_bag([CreateNode("bob", frozenset({"Person"}), BOB_PROPS)])
    pending = pending_edges(cs)
    assert len(pending) == 1
    assert (pending[0].src_key, pending[0].type, pending[0].dst_key_ref) == ("bob", "MEMBER_OF", "mna")
    assert compile_errors(cs) == [] and compile_warnings(cs) == []
    assert ("bob", "MEMBER_OF", "mna") not in state_at(fixture_repo, "A2").edges


def test_a3_pending_edge_lands_although_bob_is_not_in_the_diff(fixture_repo):
    """A3's diff names only teams/mna.yaml — yet applying it must create
    bob's MEMBER_OF edge and retire the pending obligation. Something has to
    consult the pending index on every add. The first commutation-forcer; a
    naive delta-only compiler fails here."""
    cs = changeset_at(fixture_repo, "A3")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            CreateNode("mna", frozenset({"Team"}), MNA_PROPS),
            CreateEdge("bob", "MEMBER_OF", "mna"),
        ]
    )
    assert pending_edges(cs) == []
    assert ("bob", "MEMBER_OF", "mna") in state_at(fixture_repo, "A3").edges


def test_a4_property_update_compiles_to_a_minimal_changeset(fixture_repo):
    """Changing alice's name is one SetProps on one node: no edge ops, no
    node churn, no label ops. Guards against 'rebuild the node and its
    edges' laziness."""
    cs = changeset_at(fixture_repo, "A4")
    assert state_ops(cs) == [SetProps("alice", {"name": "Alicia Nguyen"}, ())]
    assert pending_edges(cs) == [] and compile_warnings(cs) == [] and compile_errors(cs) == []


# --- Phase B: identity is a declared policy with known tradeoffs -------------


def test_b1_rename_compiles_to_nothing_under_field_identity(fixture_repo):
    """bob.yaml -> robert.yaml with the same `id: bob` inside. Under
    FieldIdentity("id") the graph is UNCHANGED: the migration is empty. A
    rename is a filesystem event, not a data event — the demo moment."""
    assert changeset_at(fixture_repo, "B1") == []


def test_b1_rename_is_delete_plus_create_under_path_identity(
    path_identity_repo,
):
    """Same commit, other regime: with people keyed by path, the node
    'people/bob.yaml' dies and 'people/robert.yaml' is born; declared edges
    re-stitch (re-deferred per policy where targets allow). This is
    PathIdentity's documented sharp edge, asserted, not hidden."""
    cs = changeset_at(path_identity_repo, "B1")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            DeleteNode("people/bob.yaml"),
            DeleteEdge("people/bob.yaml", "MEMBER_OF", "mna"),
            CreateNode("people/robert.yaml", frozenset({"Person"}), BOB_PROPS),
            CreateEdge("people/robert.yaml", "MEMBER_OF", "mna"),
        ]
    )
    assert compile_warnings(cs) == []  # a rename is not a re-identification


def test_b2_id_edit_rekeys_the_node_under_field_identity(fixture_repo):
    """alice's id becomes 'alicia' in place; the path never moves. Under
    FieldIdentity the node keyed 'alice' is deleted and 'alicia' created —
    the 'typo fix destroys history' sharp edge. The compile output must
    carry a loud warning naming the rekeyed node."""
    cs = changeset_at(fixture_repo, "B2")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            DeleteNode("alice"),
            DeleteEdge("alice", "MEMBER_OF", "analytics"),
            CreateNode("alicia", frozenset({"Person"}), ALICE_V3_PROPS),
            CreateEdge("alicia", "MEMBER_OF", "analytics"),
        ]
    )
    warnings = compile_warnings(cs)
    assert len(warnings) == 1
    (warning,) = warnings
    assert warning.code == "REIDENTIFICATION"
    assert warning.subject == "people/alice.yaml"
    assert "'alice'" in warning.detail and "'alicia'" in warning.detail


def test_b2_id_edit_is_a_plain_update_under_path_identity(path_identity_repo):
    """Same commit, other regime: the path is stable, so this is a plain
    property update; nothing else moves. The B1/B2 pair is the regime
    tradeoff table, executable."""
    cs = changeset_at(path_identity_repo, "B2")
    assert state_ops(cs) == [SetProps("people/alice.yaml", {"id": "alicia"}, ())]
    assert compile_warnings(cs) == []


def test_b3_conflicting_identity_proposals_fail_compile(fixture_repo):
    """On b3-conflict, grace matches People (proposes FieldIdentity("id"))
    and IdentityProbe (proposes FieldIdentity("email")), and the two keys
    differ. Unanimity rule: the compile FAILS, and the error names
    people/grace.yaml and both strategies. Ambiguity is loud, never a coin
    flip — there is no precedence ordering anywhere."""
    cs = compile_step(fixture_repo, "B3-CONFLICT", state_at(fixture_repo, "B2"))
    errors = compile_errors(cs)
    assert len(errors) == 1
    (error,) = errors
    assert error.code == "IDENTITY_CONFLICT"
    assert error.subject == "people/grace.yaml"
    assert 'FieldIdentity("id")' in error.detail and 'FieldIdentity("email")' in error.detail
    assert "people.People" in error.detail and "identity_probe.IdentityProbe" in error.detail
    assert state_ops(cs) == []

    with pytest.raises(CompileFailed) as exc_info:
        materialize(fixture_repo.repo, fixture_repo.commits["B3-CONFLICT"])

    assert [e.code for e in exc_info.value.errors] == ["IDENTITY_CONFLICT"]


def test_b3_agreeing_identity_proposals_compile_clean(fixture_repo):
    """On b3-agree the probe proposes FieldIdentity("id"), same as People:
    both proposals yield 'grace', unanimity holds, the compile is silent.
    Concord is the common case and must cost nothing."""
    prev = state_at(fixture_repo, "B2")
    cs = compile_step(fixture_repo, "B3-AGREE", prev)
    assert compile_errors(cs) == [] and compile_warnings(cs) == []
    assert as_bag(state_ops(cs)) == as_bag(
        [CreateNode("grace", frozenset({"Person", "Probe"}), GRACE_PROPS)]
    )
    assert apply_changeset(prev, cs) == oracle_at(fixture_repo, "B3-AGREE")


def test_b4_two_files_one_key_fail_compile_under_field_identity(fixture_repo):
    """SPEC §0.1 (ratified 2026-08-02): people/ivan.yaml claims robert.yaml's
    `id: bob`. Two DIFFERENT files whose strategies yield the SAME key would
    silently merge in the oracle's keyed dict — data loss — so the compile
    must fail DUPLICATE_KEY, naming both files and both strategies."""
    cs = compile_step(fixture_repo, "B4-DUP", state_at(fixture_repo, "B2"))
    errors = compile_errors(cs)
    assert len(errors) == 1
    (error,) = errors
    assert error.code == "DUPLICATE_KEY"
    assert error.subject == "bob"
    assert "people/ivan.yaml" in error.detail and "people/robert.yaml" in error.detail
    assert 'FieldIdentity("id")' in error.detail
    assert state_ops(cs) == []

    with pytest.raises(CompileFailed) as exc_info:
        materialize(fixture_repo.repo, fixture_repo.commits["B4-DUP"])

    assert [e.code for e in exc_info.value.errors] == ["DUPLICATE_KEY"]


def test_b4_same_tree_compiles_clean_under_path_identity(path_identity_repo):
    """The other row of the §0.1 table: under PathIdentity, paths are
    tree-unique by construction, so the same tree compiles clean — ivan is
    simply another Person node keyed by his path."""
    prev = state_at(path_identity_repo, "B2")
    cs = compile_step(path_identity_repo, "B4-DUP", prev)
    assert compile_errors(cs) == []
    assert as_bag(state_ops(cs)) == as_bag(
        [CreateNode("people/ivan.yaml", frozenset({"Person"}), IVAN_PROPS)]
    )
    assert apply_changeset(prev, cs) == oracle_at(path_identity_repo, "B4-DUP")


# --- Phase C: auto-hydrated edges (convention layer) -------------------------


def test_c1_resolving_path_becomes_an_auto_edge(fixture_repo):
    """carol's `mentor: people/alice.yaml` has no declared rule, but the
    string resolves to a data file in the same tree — so an auto-edge
    (:carol)-[:MENTOR]->(alice's node) is emitted. Existence-gated, with the
    type name from fixed canonicalization of the field name. (Spot-pin: the
    target is keyed 'alicia' — the file's CURRENT identity, post-B2.)"""
    cs = changeset_at(fixture_repo, "C1")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            CreateNode("carol", frozenset({"Person"}), CAROL_V1_PROPS),
            CreateEdge("carol", "MENTOR", "alicia"),
        ]
    )
    assert ("carol", "MENTOR", "alicia") in oracle_at(fixture_repo, "C1").edges


def test_c2_unresolved_path_is_inert_with_no_pending_obligation(fixture_repo):
    """dave's `buddy: people/erin.yaml` resolves to nothing at C2. No edge,
    and — unlike the declared layer's defer — NO pending obligation. The
    string stays as an inert property. The compiler doesn't gamble on
    guesses it cannot verify against the tree."""
    cs = changeset_at(fixture_repo, "C2")
    assert as_bag(state_ops(cs)) == as_bag([CreateNode("dave", frozenset({"Person"}), DAVE_PROPS)])
    assert pending_edges(cs) == []
    assert state_at(fixture_repo, "C2").nodes["dave"].props["buddy"] == "people/erin.yaml"


def test_c3_auto_edge_materializes_when_the_target_arrives(fixture_repo):
    """C3 adds erin; dave's file is not in the diff — yet the BUDDY auto-edge
    must now appear. The compiler keeps a reverse index of unresolved
    path-like candidates and re-checks it on every add. The second
    commutation-forcer; this test is what makes existence-gating honest."""
    cs = changeset_at(fixture_repo, "C3")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            CreateNode("erin", frozenset({"Person"}), ERIN_PROPS),
            CreateEdge("dave", "BUDDY", "erin"),
        ]
    )


def test_c4_reference_update_compiles_to_an_edge_swap(fixture_repo):
    """carol's mentor moves from people/alice.yaml to people/robert.yaml:
    exactly one auto-edge deleted and one created; carol's node is not
    rebuilt. Reference update as edge churn, on the convention layer."""
    cs = changeset_at(fixture_repo, "C4")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            SetProps("carol", {"mentor": "people/robert.yaml"}, ()),
            DeleteEdge("carol", "MENTOR", "alicia"),
            CreateEdge("carol", "MENTOR", "bob"),
        ]
    )


def test_auto_edge_type_names_are_canonical():
    """The convention layer's edge names come from one fixed, deterministic
    canonicalization — snake/kebab/camel to UPPER_SNAKE — frozen forever:

        canon("mentor")     == "MENTOR"
        canon("reportsTo")  == "REPORTS_TO"
        canon("works-with") == "WORKS_WITH"
    """
    assert canon("mentor") == "MENTOR"
    assert canon("reportsTo") == "REPORTS_TO"
    assert canon("works-with") == "WORKS_WITH"


# --- Phase D: labels are derived, not sticky ---------------------------------


def test_d1_labels_stack_on_one_node(fixture_repo):
    """frank matches People (email) and Employees (employee_no): ONE node,
    labels :Person:Employee stacked. Both manifests propose
    FieldIdentity("id"), the proposals agree, and unanimity passes in
    silence. Predicates stack; no pre-sorted directories required.
    (A direct oracle spot-pin, licensed by SPEC §8.)"""
    frank = oracle_at(fixture_repo, "D1").nodes["frank"]
    assert frank.labels == frozenset({"Person", "Employee"})
    assert frank.props == FRANK_V1_PROPS
    cs = changeset_at(fixture_repo, "D1")
    assert as_bag(state_ops(cs)) == as_bag(
        [CreateNode("frank", frozenset({"Employee", "Person"}), FRANK_V1_PROPS)]
    )
    assert compile_errors(cs) == [] and compile_warnings(cs) == []


def test_d2_label_comes_off_when_the_predicate_stops_matching(fixture_repo):
    """frank loses employee_no; the :Employee label is removed from the
    existing node while identity, its other properties, and edges stay
    untouched. Predicates are re-evaluated per commit — labels flip with
    content; they are adjectives, not tattoos. (This is also the test that
    forces SetProps.unset — props-only cannot express the field removal.)"""
    cs = changeset_at(fixture_repo, "D2")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            SetProps("frank", {}, ("employee_no",)),
            RemoveLabel("frank", "Employee"),
        ]
    )
    after = state_at(fixture_repo, "D2")
    assert after.nodes["frank"].labels == frozenset({"Person"})
    assert "employee_no" not in after.nodes["frank"].props
    assert after.edges == state_at(fixture_repo, "D1").edges


# --- Phase E: deletes and policy ---------------------------------------------


def test_e1_cascade_removes_team_and_incident_edges(fixture_repo):
    """With on_delete: cascade, deleting teams/analytics.yaml removes the
    Team node and every edge pointing into it — and nothing else. Member
    nodes remain."""
    cs = changeset_at(fixture_repo, "E1")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            DeleteEdge("alicia", "MEMBER_OF", "analytics"),
            DeleteNode("analytics"),
        ]
    )
    after = state_at(fixture_repo, "E1")
    assert "analytics" not in after.nodes and "alicia" in after.nodes


def test_e2_block_policy_refuses_to_compile(fixture_repo):
    """On e2-block the teams manifest says on_delete: block. Compiling the
    deletion commit (E2-BLOCK-2) must FAIL, listing the dependent edges,
    before anything touches the database. The same delta compiles fine on
    main — policy is enforced at plan time from the rules at the target
    commit, not discovered at apply time."""
    prev = state_at(fixture_repo, "D2")
    policy_flip = compile_step(fixture_repo, "E2-BLOCK-1", prev)
    assert policy_flip == []  # flipping the rule alone changes no graph truth

    cs = compile_step(fixture_repo, "E2-BLOCK-2", prev)
    errors = compile_errors(cs)
    assert len(errors) == 1
    (error,) = errors
    assert error.code == "BLOCKED_DELETE"
    assert error.subject == "analytics"
    assert "alicia" in error.detail and "MEMBER_OF" in error.detail
    assert state_ops(cs) == []


# --- Phase F: manifest evolution (full-refresh path) -------------------------


def test_f1_manifest_addition_refreshes_to_a_minimal_delta(fixture_repo):
    """F1 adds manifests/contractors.py; zero data files change. The compiler
    detects a manifest-touching diff and switches to full-refresh mode:
    recompute from the tree, diff against ledger state, and emit only the
    delta — here, exactly two AddLabel(:Contractor) ops, for dave and erin,
    whose `agency` fields predate the rule. Schema evolution and data
    evolution are one commit log."""
    cs = changeset_at(fixture_repo, "F1")
    assert as_bag(state_ops(cs)) == as_bag(
        [
            AddLabel("dave", "Contractor"),
            AddLabel("erin", "Contractor"),
        ]
    )
    assert compile_errors(cs) == []


def test_f2_v0_refuses_identity_switch_loudly(fixture_repo):
    """F2 edits one line of people.py: FieldIdentity("id") becomes
    FieldIdentity("email") — mass re-identification of a whole dataset from
    a one-line schema diff. v0's ratified behavior (SPEC §0.1): refuse with
    CompileError REIDENTIFICATION_UNSUPPORTED, naming the manifest and both
    strategies, so nobody silently destroys a graph's history."""
    cs = changeset_at(fixture_repo, "F2")
    errors = compile_errors(cs)
    assert len(errors) == 1
    (error,) = errors
    assert error.code == "REIDENTIFICATION_UNSUPPORTED"
    assert error.subject == "manifests/people.py"
    assert 'FieldIdentity("id")' in error.detail and 'FieldIdentity("email")' in error.detail
    assert state_ops(cs) == []


@pytest.mark.xfail(
    reason="v0 refuses F2 (REIDENTIFICATION_UNSUPPORTED); the oracle defines the "
    "target semantics for the future implementation (SPEC §3.3 roadmap)",
    strict=True,
)
def test_f2_identity_switch_mass_rekeys_a_dataset(fixture_repo):
    """F2 edits one line of people.py: FieldIdentity("id") becomes
    FieldIdentity("email"). Every Person node re-keys; edges follow. The
    oracle defines the answer and incremental full-refresh must match.
    (Stretch by declaration: marking this xfail at implementation deadline
    is acceptable — naming the trap is worth nearly as much as passing it.)"""
    assert state_at(fixture_repo, "F2") == oracle_at(fixture_repo, "F2")
    assert "alice@acme.example" in state_at(fixture_repo, "F2").nodes
