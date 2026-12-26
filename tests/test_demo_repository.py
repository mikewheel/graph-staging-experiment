"""The plan of each commit of the demo repository, from the commit before it.

`plan_is` compiles that plan and compares its ops, its pending references, its
warnings and its errors with what a test gives. What a test leaves out has to
be absent from the plan.

The files under `golden/` pin a few plans to the byte. After a deliberate
change of a plan or of the plan format, `python tools/regen_goldens.py` writes
them again.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from operator import attrgetter
from pathlib import Path

import pytest

from graphstage import (
    AddLabel,
    Compiler,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    Plan,
    RemoveLabel,
    SetProps,
    Side,
    Snapshot,
    apply_ops,
    write_plan,
)
from tests.support.fixture_repo import MAIN_LABELS, PARENT, FixtureRepo

pytestmark = pytest.mark.compiler

GOLDEN = Path(__file__).resolve().parent / "golden"


@pytest.fixture(scope="module")
def compiler(fixture_repo) -> Compiler:
    return Compiler(fixture_repo.repo)


@pytest.fixture(scope="module")
def plan_is(compiler, fixture_repo):
    def check(
        label: str,
        *ops,
        pending=(),
        warnings=(),
        errors=(),
    ) -> None:
        plan = plan_of(compiler, fixture_repo, label)

        assert plan.ops == ops
        assert [*map(attrgetter("src", "type", "dst"), plan.pending)] == list(pending)
        assert [*map(attrgetter("code", "file"), plan.warnings)] == list(warnings)
        assert [*map(attrgetter("code", "file"), plan.errors)] == list(errors)

    return check


def plan_of(
    compiler: Compiler,
    demo: FixtureRepo,
    label: str,
) -> Plan:
    """The plan that leads from the commit before this one to this one."""
    parent = PARENT[label]

    return compiler.plan(parent and demo.commits[parent], demo.commits[label])


# --- the history as a whole ---------------------------------------------------


def test_every_build_gives_the_same_commit_ids(fixture_repo):
    """Documents quote these ids. The id of the last commit of a branch depends
    on all that lies before it."""
    heads = {
        branch: str(fixture_repo.repo.branches[branch].target)
        for branch in fixture_repo.repo.branches.local
    }

    assert heads == {
        "main": "1dde8ce31b91bf875c7770d89150fc94b65113c0",
        "b3-agree": "2549b0791aac68ca5c6699bfdfde09819c0d8692",
        "b3-conflict": "d6437da56e0e450712d1125ae440a887835bd9a1",
        "b4-duplicate-key": "140f3dbec9d8c0ecc8c47120408df1719cb26871",
        "e1-block": "67deb47ce23ca1f84ebfdc705c5ff0a5e3036e8b",
    }


def test_the_plans_in_order_lead_to_the_graph_of_the_last_commit(
    compiler,
    fixture_repo,
):
    """The plan of G2 is refused, so G1 is as far as plans lead."""
    graph = Snapshot()

    for label in MAIN_LABELS[:MAIN_LABELS.index("G1") + 1]:
        graph = apply_ops(graph, plan_of(compiler, fixture_repo, label).ops)

    assert graph == Compiler(fixture_repo.repo).compile(fixture_repo.commits["G1"]).graph
    assert graph.nodes.keys() == {
        "alicia", "bob", "carol", "dave", "erin", "frank", "heidi",
        "mna",
        "atlas", "atlas-beta", "atlas-launch", "borealis",
    }
    assert graph.edges.keys() == {
        ("alicia", "MEMBER_OF", "mna"),
        ("bob", "MEMBER_OF", "mna"),
        ("carol", "MENTOR", "bob"),
        ("dave", "BUDDY", "erin"),
        ("atlas", "HAS_MEMBER", "bob"),
        ("atlas", "HAS_MEMBER", "carol"),
        ("atlas", "HAS_MILESTONE", "atlas-beta"),
        ("atlas", "HAS_MILESTONE", "atlas-launch"),
        ("atlas", "SPONSORED_BY", "mna"),
        ("atlas", "REVIEWED_BY", "heidi"),
    }


# --- A: nodes, properties, a reference to a record that comes later -----------


def test_a_commit_with_rules_and_no_data_gives_an_empty_graph(plan_is):
    plan_is("A0")


def test_a_field_with_an_edge_rule_gives_a_relationship(plan_is):
    plan_is(
        "A1",
        CreateNode("alice", {"Person"}, {"id": "alice", "name": "Alice Nguyen", "team": "analytics"}),
        CreateNode("analytics", {"Team"}, {"id": "analytics", "name": "Analytics"}),
        CreateEdge("alice", "MEMBER_OF", "analytics"),
    )


def test_a_deferred_reference_waits_for_its_record(plan_is):
    plan_is(
        "A2",
        CreateNode("bob", {"Person"}, {"id": "bob", "name": "Bob Okafor", "team": "mna"}),
        pending=[("bob", "MEMBER_OF", "mna")],
    )


def test_the_commit_that_brings_the_record_gives_the_relationship(plan_is):
    """The file of bob, which holds the reference, is not in this commit."""
    plan_is(
        "A3",
        CreateNode("mna", {"Team"}, {"id": "mna", "name": "Mergers & Acquisitions"}),
        CreateEdge("bob", "MEMBER_OF", "mna"),
    )


def test_a_changed_value_is_one_changed_property(plan_is):
    plan_is("A4", SetProps("alice", {"name": "Alicia Nguyen"}))


# --- B: another file name, another key ----------------------------------------


def test_a_renamed_file_changes_nothing(plan_is):
    plan_is("B1")


def test_a_record_with_another_key_is_another_node(plan_is):
    plan_is(
        "B2",
        CreateNode("alicia", {"Person"}, {"id": "alicia", "name": "Alicia Nguyen", "team": "analytics"}),
        CreateEdge("alicia", "MEMBER_OF", "analytics"),
        DeleteEdge("alice", "MEMBER_OF", "analytics"),
        DeleteNode("alice", {"Person"}),
        warnings=[("REIDENTIFICATION", "people/alice.yaml")],
    )


def test_two_manifests_that_give_different_keys_are_an_error(plan_is):
    plan_is("B3-CONFLICT", errors=[("IDENTITY_CONFLICT", "people/grace.yaml")])


def test_two_manifests_that_give_one_key_make_one_node(plan_is):
    plan_is(
        "B3-AGREE",
        CreateNode("grace", {"Person", "Speaker"}, {"badge": "S-114", "id": "grace", "name": "Grace Unruh"}),
        warnings=[("SEVERAL_KINDS", "people/grace.yaml")],
    )


def test_two_records_with_one_key_are_an_error(plan_is):
    plan_is("B4-DUP", errors=[("DUPLICATE_KEY", "people/ivan.yaml")])


# --- C: references by path ----------------------------------------------------


def test_the_path_of_a_record_gives_a_relationship_without_a_rule(plan_is):
    plan_is(
        "C1",
        CreateNode("carol", {"Person"}, {"id": "carol", "mentor": "people/alice.yaml", "name": "Carol Ibarra"}),
        CreateEdge("carol", "MENTOR", "alicia"),
    )


def test_a_path_without_a_file_is_plain_text(plan_is):
    plan_is(
        "C2",
        CreateNode(
            "dave",
            {"Person"},
            {"agency": "Initech Staffing", "buddy": "people/erin.yaml", "id": "dave", "name": "Dave Patel"},
        ),
    )


def test_the_file_at_the_path_brings_the_relationship(plan_is):
    plan_is(
        "C3",
        CreateNode("erin", {"Person"}, {"agency": "Vandelay Staffing", "id": "erin", "name": "Erin Kowalski"}),
        CreateEdge("dave", "BUDDY", "erin"),
    )


def test_a_changed_path_replaces_the_relationship(plan_is):
    plan_is(
        "C4",
        SetProps("carol", {"mentor": "people/robert.yaml"}),
        CreateEdge("carol", "MENTOR", "bob"),
        DeleteEdge("carol", "MENTOR", "alicia"),
    )


# --- D: labels ----------------------------------------------------------------


def test_a_record_has_the_labels_of_all_manifests_that_take_it(plan_is):
    plan_is(
        "D1",
        CreateNode("frank", {"Person", "Employee"}, {"employee_no": 7401, "id": "frank", "name": "Frank Morrow"}),
        CreateNode("heidi", {"Person", "Employee"}, {"employee_no": 7402, "id": "heidi", "name": "Heidi Lindqvist"}),
    )


def test_a_label_goes_when_its_manifest_no_longer_takes_the_record(plan_is):
    plan_is(
        "D2",
        SetProps("frank", unset=("employee_no",)),
        RemoveLabel("frank", "Employee"),
    )


# --- E: deletes ---------------------------------------------------------------


def test_a_cascading_delete_takes_the_relationships_along(plan_is):
    plan_is(
        "E1",
        DeleteEdge("alicia", "MEMBER_OF", "analytics"),
        DeleteNode("analytics", {"Team"}),
        pending=[("alicia", "MEMBER_OF", "analytics")],
    )


def test_a_changed_reference_ends_the_waiting(plan_is):
    plan_is(
        "E2",
        SetProps("alicia", {"team": "mna"}),
        CreateEdge("alicia", "MEMBER_OF", "mna"),
    )


def test_the_policy_for_deletes_changes_no_graph(plan_is):
    plan_is("E1-BLOCK-1")


def test_a_blocked_delete_is_an_error_at_the_reference(plan_is):
    plan_is(
        "E1-BLOCK-2",
        pending=[("alicia", "MEMBER_OF", "analytics")],
        errors=[("BLOCKED_DELETE", "people/alice.yaml")],
    )


# --- F: records that are folders ----------------------------------------------


def test_a_folder_is_one_node_with_the_fields_of_its_files(plan_is):
    """A date without quotes is a date."""
    plan_is(
        "F1",
        CreateNode(
            "atlas",
            {"Project"},
            {
                "approved": date(2026, 2, 10),
                "budget_eur": 120000,
                "id": "atlas",
                "name": "Atlas",
                "starts": date(2026, 3, 2),
            },
        ),
    )


def test_the_entries_of_a_list_give_relationships_with_properties(plan_is):
    plan_is(
        "F2",
        CreateEdge("atlas", "HAS_MEMBER", "bob", {"role": "lead", "since": date(2026, 3, 2)}),
        CreateEdge("atlas", "HAS_MEMBER", "carol", {"role": "engineer", "since": date(2026, 4, 13)}),
    )


def test_a_record_in_the_folder_of_another_is_its_child(plan_is):
    plan_is(
        "F3",
        CreateNode(
            "atlas-beta",
            {"Milestone"},
            {"due": date(2026, 6, 30), "id": "atlas-beta", "name": "Public beta"},
        ),
        CreateNode(
            "atlas-launch",
            {"Milestone"},
            {"due": date(2026, 10, 1), "id": "atlas-launch", "name": "Launch"},
        ),
        CreateEdge("atlas", "PARENT_OF", "atlas-beta"),
        CreateEdge("atlas", "PARENT_OF", "atlas-launch"),
    )


def test_a_parent_edge_names_the_relationship_with_the_parent(plan_is):
    plan_is(
        "F4",
        CreateEdge("atlas", "HAS_MILESTONE", "atlas-beta"),
        CreateEdge("atlas", "HAS_MILESTONE", "atlas-launch"),
        DeleteEdge("atlas", "PARENT_OF", "atlas-beta"),
        DeleteEdge("atlas", "PARENT_OF", "atlas-launch"),
    )


def test_an_entry_can_name_the_type_of_its_relationship(plan_is):
    plan_is(
        "F5",
        CreateEdge("atlas", "REVIEWED_BY", "heidi"),
        CreateEdge("atlas", "SPONSORED_BY", "mna", {"share": 0.5}),
    )


def test_a_moved_folder_changes_nothing(plan_is):
    plan_is("F6")


def test_a_data_file_that_no_manifest_takes_is_a_warning(plan_is):
    plan_is("F7", warnings=[("UNCLAIMED_FILE", "projects/2026/borealis")])


def test_the_file_is_loaded_under_its_right_name(plan_is):
    plan_is(
        "F8",
        CreateNode("borealis", {"Project"}, {"id": "borealis", "name": "Borealis", "starts": date(2026, 9, 1)}),
    )


# --- G: changes of the rules --------------------------------------------------


def test_a_new_manifest_labels_records_that_are_there_already(plan_is):
    plan_is(
        "G1",
        AddLabel("dave", "Contractor"),
        AddLabel("erin", "Contractor"),
    )


def test_rules_that_give_other_keys_are_refused_and_can_be_loaded_anew(
    plan_is,
    compiler,
    fixture_repo,
):
    """One error speaks for both milestones."""
    plan_is(
        "G2",
        errors=[("REIDENTIFICATION_UNSUPPORTED", "projects/2026/atlas/milestones/beta.yaml")],
    )

    assert {"Public beta", "Launch"} <= set(compiler.plan(None, fixture_repo.commits["G2"]).created)


# --- golden plans -------------------------------------------------------------


def golden_plans(demo: FixtureRepo) -> dict[str, str]:
    """The text of each golden file by its name: six plans from the commit
    before, and one from nothing.

    The id of the rules covers the versions of Python and of PyYAML too, so
    the files have a fixed text in its place."""
    compiler = Compiler(demo.repo)
    plans = {
        label: plan_of(compiler, demo, label)
        for label in ("B2", "D2", "E1", "F2", "F4", "G2")
    }
    plans["init-F7"] = compiler.plan(None, demo.commits["F7"])

    return {
        f"plan-{name}.json": write_plan(
            replace(plan, source=_with_fixed_rules(plan.source), target=_with_fixed_rules(plan.target))
        )
        for name, plan in plans.items()
    }


def _with_fixed_rules(side: Side | None) -> Side | None:
    return side and replace(side, rules="the id of the rules")


def test_the_golden_plans_are_what_the_compiler_writes(fixture_repo):
    written = {
        path.name: path.read_text(encoding="utf-8")
        for path in GOLDEN.iterdir()
    }
    plans = golden_plans(fixture_repo)

    assert written.keys() == plans.keys()

    for name, text in plans.items():
        assert written[name] == text, f"{name} differs; `python tools/regen_goldens.py` writes it again"
