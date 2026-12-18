"""Regression suite from the adversarial audit (2026-08-02).

Every test here began life as a confirmed oracle-invariant break (or a crash
on legal input) found by auditing the incremental compiler's derived-view
pass — the code that decides what happens to nodes whose files are NOT in the
delta when the world around them changes. The shared root cause: deriving
"which rules govern this node" from state alone (by label) and only ever
ADDING edges. The fix re-evaluates each untouched file against the new tree
and diffs its full desired edge set, exactly like an arriving node.

Kept as a separate file so the story of how these were found stays legible;
each test is a plain SPEC §8 oracle check on a synthetic two-commit repo.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CompileFailed,
    CreateEdge,
    DeleteEdge,
    PendingEdge,
    Snapshot,
    apply_changeset,
    build_plan,
    compile_delta,
    compile_errors,
    compile_warnings,
    git_delta,
    materialize,
    pending_edges,
    plan_to_json,
    render_plan,
    state_ops,
)
from tests.support.compiler_harness import compile_and_check, mini_repo

pytestmark = pytest.mark.compiler

PEOPLE_AUTO = '''\
from graphstage import FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

PEOPLE_TEAM_RULE = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    on_delete = "cascade"
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="{on_missing}")]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

TEAMS_PLAIN = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''

# The gate label is CONTENT-derived: a team is a :Team only while it has a budget.
TEAMS_CONTENT_GATED = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("teams/") and "budget" in ctx.data()
'''

# Keeps the team file a node (same key, agreeing identity) when :Team drops off.
ORGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Orgs(NodeManifest):
    label = "Org"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''


def test_auto_edge_repoints_when_its_target_rekeys_in_place(tmp_path):
    """Audit finding A (critical): carol's `mentor: people/alice.yaml` was
    resolved; alice's id is edited in place (the B2 move) under cascade. The
    old edge dies with the old node — and the replacement edge to the NEW key
    must be created for carol, whose file is not in the delta. The broken
    version trusted `prev.edges` that this very changeset was deleting."""
    parent = {
        "manifests/people.py": PEOPLE_AUTO,
        "people/alice.yaml": "id: alice\nname: Alice\n",
        "people/carol.yaml": "id: carol\nmentor: people/alice.yaml\n",
    }
    child = parent | {"people/alice.yaml": "id: alicia\nname: Alice\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)
    assert CreateEdge("carol", "MENTOR", "alicia") in cs
    assert [w.code for w in compile_warnings(cs)] == ["REIDENTIFICATION"]
    assert materialize(repo, new).edges == frozenset({("carol", "MENTOR", "alicia")})


def test_declared_edge_drops_when_target_loses_the_gate_label(tmp_path):
    """Audit finding B (critical): analytics keeps its key but loses the
    content-derived :Team label; alice's file is untouched. Her MEMBER_OF
    edge no longer passes the §1.1 label gate — the incremental compiler must
    delete it (and reopen the obligation), exactly as the oracle derives."""
    parent = {
        "manifests/people.py": PEOPLE_TEAM_RULE.replace("{on_missing}", "defer"),
        "manifests/teams.py": TEAMS_CONTENT_GATED,
        "manifests/orgs.py": ORGS,
        "people/alice.yaml": "id: alice\nteam: analytics\n",
        "teams/analytics.yaml": "id: analytics\nbudget: 100\n",
    }
    child = parent | {"teams/analytics.yaml": "id: analytics\nname: Analytics\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)
    assert DeleteEdge("alice", "MEMBER_OF", "analytics") in cs
    assert [
        (p.src_key, p.type, p.dst_key_ref)
        for p in pending_edges(cs)
    ] == [
        ("alice", "MEMBER_OF", "analytics")
    ]
    assert materialize(repo, new).edges == frozenset()


def test_an_open_obligation_is_listed_by_every_plan_until_it_resolves(
    tmp_path,
):
    """alice's team does not exist. Each later plan lists the obligation,
    whether or not it touches alice, until the team arrives."""
    rules = {
        "manifests/people.py": PEOPLE_TEAM_RULE.replace("{on_missing}", "defer"),
        "manifests/teams.py": TEAMS_PLAIN,
    }
    first = rules | {"people/alice.yaml": "id: alice\nteam: analytics\n"}
    unrelated = first | {"people/bob.yaml": "id: bob\n"}
    resolved = unrelated | {"teams/analytics.yaml": "id: analytics\n"}
    open_obligation = [PendingEdge("alice", "MEMBER_OF", "analytics")]

    repo, old, new = mini_repo(tmp_path / "unrelated", unrelated, parent_files=first)
    assert pending_edges(compile_and_check(repo, old, new)) == open_obligation
    assert "? (alice)-[MEMBER_OF]->(analytics)  [unresolved]" in render_plan(build_plan(repo, old, new))

    repo, old, new = mini_repo(tmp_path / "resolved", resolved, parent_files=unrelated)
    cs = compile_and_check(repo, old, new)
    assert CreateEdge("alice", "MEMBER_OF", "analytics") in cs
    assert pending_edges(cs) == []


def test_a_range_that_changes_no_file_lists_the_open_obligations(tmp_path):
    """Two commits with one tree, as an empty commit leaves, or a commit and
    its revert. The plan between them has no ops and lists the obligation
    that a plan over an unrelated edit lists."""
    files = {
        "manifests/people.py": PEOPLE_TEAM_RULE.replace("{on_missing}", "defer"),
        "manifests/teams.py": TEAMS_PLAIN,
        "people/alice.yaml": "id: alice\nteam: analytics\n",
    }
    repo, old, new = mini_repo(tmp_path, files, parent_files=files)

    assert git_delta(repo, old, new) == []
    assert compile_and_check(repo, old, new) == [PendingEdge("alice", "MEMBER_OF", "analytics")]
    assert "? (alice)-[MEMBER_OF]->(analytics)  [unresolved]" in render_plan(build_plan(repo, new, new))


def test_untouched_fail_reference_errors_when_its_target_vacates(tmp_path):
    """Audit finding C (critical): the target of alice's fail-policy
    reference is deleted; alice's file is not in the delta. The oracle
    refuses the new tree (DANGLING_REF) — the incremental compile must refuse
    too, not emit a clean plan that silently drops the edge."""
    parent = {
        "manifests/people.py": PEOPLE_TEAM_RULE.replace("{on_missing}", "fail"),
        "manifests/teams.py": TEAMS_PLAIN,
        "people/alice.yaml": "id: alice\nteam: analytics\n",
        "teams/analytics.yaml": "id: analytics\n",
    }
    child = {
        k: v
        for k, v in parent.items()
        if k != "teams/analytics.yaml"
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    prev = materialize(repo, old)
    cs = compile_delta(prev, repo, old, new, git_delta(repo, old, new))
    assert [e.code for e in compile_errors(cs)] == ["DANGLING_REF"]
    assert state_ops(cs) == []

    with pytest.raises(CompileFailed) as exc_info:
        materialize(repo, new)

    assert [e.code for e in exc_info.value.errors] == ["DANGLING_REF"]


# One edge, two producers: the same field is a key under two fail-policy rules.
PEOPLE_TWO_RULES = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    on_delete = "cascade"
    edges = [
        EdgeRule(field="group", type="MEMBER_OF", target="teams"),
        EdgeRule(field="group", type="MEMBER_OF", target="orgs"),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''


def test_a_failing_reference_is_reported_when_another_rule_keeps_the_edge(
    tmp_path,
):
    """alice's `group` satisfies two rules that yield the same edge. The team
    loses :Team and stays an :Org, so one rule fails while the edge stays.
    The rebuild refuses the tree, and so must the incremental compile."""
    parent = {
        "manifests/people.py": PEOPLE_TWO_RULES,
        "manifests/teams.py": TEAMS_CONTENT_GATED,
        "manifests/orgs.py": ORGS,
        "people/alice.yaml": "id: alice\ngroup: analytics\n",
        "teams/analytics.yaml": "id: analytics\nbudget: 10\n",
    }
    child = parent | {"teams/analytics.yaml": "id: analytics\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    with pytest.raises(CompileFailed) as rebuild:
        materialize(repo, new)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert compile_errors(cs) == list(rebuild.value.errors)
    assert [
        error.code
        for error in compile_errors(cs)
    ] == ["DANGLING_REF"]
    assert state_ops(cs) == []


def test_shared_label_rules_do_not_leak_to_unmatched_nodes(tmp_path):
    """Audit finding D (critical): two manifests may declare the SAME label
    with different predicates and different edge rules. alice matches only
    the rule-less one; when a team file arrives, the other manifest's
    MEMBER_OF rule must NOT be applied to her by label association — the
    oracle derives no edge, and neither may the incremental compile."""
    staff = PEOPLE_AUTO  # label Person, matches people/, no edge rules
    crew = (
        PEOPLE_TEAM_RULE.replace("{on_missing}", "defer")
        .replace("class People", "class Crew")
        .replace('ctx.path.startswith("people/")', 'ctx.path.startswith("crew/")')
    )
    parent = {
        "manifests/staff.py": staff,
        "manifests/crew.py": crew,
        "manifests/teams.py": TEAMS_PLAIN,
        "people/alice.yaml": "id: alice\nteam: analytics\n",
    }
    child = parent | {"teams/analytics.yaml": "id: analytics\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)
    assert not any(
        isinstance(op, CreateEdge)
        for op in cs
    ), cs
    assert materialize(repo, new).edges == frozenset()


def test_key_swap_within_one_commit_holds(tmp_path):
    """Regression guard (audit probe that PASSED): one commit re-keys file
    P1 away from 'k' while a new file P2 arrives claiming 'k'. Keyed
    reconciliation treats 'k' as a survivor backed by a different file — and
    the oracle agrees."""
    parent = {
        "manifests/people.py": PEOPLE_AUTO,
        "people/p1.yaml": "id: k\nname: One\n",
    }
    child = parent | {
        "people/p1.yaml": "id: k2\nname: One\n",
        "people/p2.yaml": "id: k\nname: Two\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)
    cs = compile_and_check(repo, old, new)
    after = apply_changeset(materialize(repo, old), cs)
    assert after.nodes["k"].props["name"] == "Two"
    assert after.nodes["k2"].props["name"] == "One"


def test_uncanonicalizable_field_stays_inert_in_both_modes(tmp_path):
    """Audit follow-on: a field name canon() reduces to nothing (e.g. fully
    non-ASCII) cannot name an edge type. The prop stays inert in BOTH compile
    modes — no empty-type edge in the oracle, no crash at plan emission."""
    parent = {
        "manifests/people.py": PEOPLE_AUTO,
        "people/target.yaml": "id: target\n",
    }
    child = parent | {
        "people/src.yaml": "id: src\n日本語: people/target.yaml\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)
    cs = compile_and_check(repo, old, new)
    snap = materialize(repo, new)
    assert snap.edges == frozenset()
    assert snap.nodes["src"].props["日本語"] == "people/target.yaml"
    from graphstage import Plan

    plan_to_json(Plan(str(old), str(new), cs))  # must not raise


def test_unset_of_a_non_identifier_field_emits_and_applies(tmp_path):
    """Audit follow-on: a legal YAML field named 'full name' is removed in a
    later commit; SetProps.unset must survive plan emission instead of
    crashing plan_to_json. The name travels as a parameter."""
    parent = {
        "manifests/people.py": PEOPLE_AUTO,
        "people/ada.yaml": "id: ada\nfull name: Ada Lovelace\n",
    }
    child = parent | {"people/ada.yaml": "id: ada\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)
    cs = compile_and_check(repo, old, new)
    from graphstage import Plan, SetProps

    assert SetProps("ada", {}, ("full name",)) in cs
    text = plan_to_json(Plan(str(old), str(new), cs))
    assert '"full name": null' in text
