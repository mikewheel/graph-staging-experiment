"""What the ops of a changeset may be together (SPEC §4). The ops run in the
five phases of SPEC §5, whatever order a caller listed them in. `plan_to_json`,
`plan_from_json`, `apply_plan` and `cold_start` refuse a changeset with two
ops that the phases would run wrongly.

The compiler gives none. A caller that joins the changesets of two ranges
can, and so can a plan file edited by hand.
"""

from __future__ import annotations

import itertools
import json

import pytest

from graphstage import (
    AddLabel,
    CompileFailed,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    EmitError,
    PendingEdge,
    Plan,
    PlanFormatError,
    RemoveLabel,
    SetProps,
    Snapshot,
    apply_changeset,
    build_init_plan,
    op_to_dict,
    order_state_ops,
    plan_from_json,
    plan_to_json,
    state_ops,
)
from graphstage.db import apply_plan, cold_start
from graphstage.ops import changeset_problem
from tests.support.compiler_harness import changeset_at, compile_pair

pytestmark = pytest.mark.compiler

THING = frozenset({"Thing"})
EDGE = "the edge ('a')-[R]->('b')"

# Two ops that do not go together, and what the error says they are held for.
CLASHES = [
    (CreateNode("k", THING, {}), DeleteNode("k"), "CreateNode and DeleteNode for the key 'k'"),
    (CreateNode("k", THING, {}), CreateNode("k", THING, {"a": 1}), "two CreateNode ops for the key 'k'"),
    (DeleteNode("k"), DeleteNode("k"), "two DeleteNode ops for the key 'k'"),
    (
        SetProps("k", {"a": 1}, ()),
        SetProps("k", {"a": 2, "b": 1}, ()),
        "two SetProps ops for the property 'a' of the key 'k'",
    ),
    (
        SetProps("k", {"a": 1}, ("c",)),
        SetProps("k", {"b": 1}, ("a",)),
        "two SetProps ops for the property 'a' of the key 'k'",
    ),
    (
        SetProps("k", {}, ("b", "a")),
        SetProps("k", {"c": 1}, ("a", "b")),
        "two SetProps ops for the property 'a' of the key 'k'",
    ),
    (
        AddLabel("k", "Thing"),
        RemoveLabel("k", "Thing"),
        "AddLabel and RemoveLabel for the label 'Thing' of the key 'k'",
    ),
    (AddLabel("k", "Thing"), AddLabel("k", "Thing"), "two AddLabel ops for the label 'Thing' of the key 'k'"),
    (
        RemoveLabel("k", "Thing"),
        RemoveLabel("k", "Thing"),
        "two RemoveLabel ops for the label 'Thing' of the key 'k'",
    ),
    (CreateEdge("a", "R", "b"), DeleteEdge("a", "R", "b"), f"CreateEdge and DeleteEdge for {EDGE}"),
    (CreateEdge("a", "R", "b"), CreateEdge("a", "R", "b"), f"two CreateEdge ops for {EDGE}"),
    (DeleteEdge("a", "R", "b"), DeleteEdge("a", "R", "b"), f"two DeleteEdge ops for {EDGE}"),
    (CreateEdge("a", "R", "b"), DeleteNode("a"), f"CreateEdge for {EDGE} and DeleteNode for its node 'a'"),
    (CreateEdge("a", "R", "b"), DeleteNode("b"), f"CreateEdge for {EDGE} and DeleteNode for its node 'b'"),
    (
        DeleteEdge("a", "R", "b"),
        CreateNode("a", THING, {}),
        f"DeleteEdge for {EDGE} and CreateNode for its node 'a'",
    ),
    (
        DeleteEdge("a", "R", "b"),
        CreateNode("b", THING, {}),
        f"DeleteEdge for {EDGE} and CreateNode for its node 'b'",
    ),
]
CLASH_IDS = [
    problem
    for _, _, problem in CLASHES
]

# Ops on one node or one edge that the phases run as their list says.
FITTING = {
    "a node created and then updated": [
        CreateNode("k", frozenset({"Thing", "Old"}), {"a": 1}),
        SetProps("k", {"a": 2}, ()),
        AddLabel("k", "New"),
        RemoveLabel("k", "Old"),
    ],
    "a node updated and then deleted": [
        SetProps("k", {}, ("a",)),
        AddLabel("k", "New"),
        RemoveLabel("k", "Thing"),
        DeleteNode("k"),
    ],
    "an update of the properties and of two labels": [
        SetProps("k", {"a": 1}, ("b",)),
        AddLabel("k", "New"),
        RemoveLabel("k", "Old"),
    ],
    "two updates of one node that share no property": [
        SetProps("k", {"a": 1}, ("b",)),
        SetProps("k", {"c": 1}, ("d",)),
        SetProps("other", {"a": 2}, ("c",)),
    ],
    "a node created with its edges": [
        CreateNode("a", THING, {}),
        CreateNode("b", THING, {}),
        CreateEdge("a", "R", "b"),
        CreateEdge("b", "R", "a"),
        CreateEdge("a", "R", "a"),
        CreateEdge("a", "S", "b"),
    ],
    "a node deleted with its edges": [
        DeleteEdge("a", "R", "b"),
        DeleteEdge("c", "R", "a"),
        DeleteNode("a"),
        SetProps("b", {"a": 1}, ()),
    ],
    "an edge moved to a created node, away from a deleted one": [
        CreateNode("new", THING, {}),
        CreateEdge("a", "R", "new"),
        DeleteEdge("a", "R", "old"),
        DeleteNode("old"),
    ],
    "an edge turned round": [CreateEdge("a", "R", "b"), DeleteEdge("b", "R", "a")],
    "a pending reference to a deleted node, and a warning about it": [
        DeleteNode("k"),
        PendingEdge("a", "R", "k"),
        CompileWarning("REIDENTIFICATION", "k", "people/k.yaml"),
    ],
}


def plan_of(*ops) -> Plan:
    return Plan("1" * 40, "2" * 40, list(ops))


def refusal(problem: str) -> str:
    return f"the changeset holds {problem}, which SPEC §4 rules out"


def plan_file_of(*ops) -> str:
    """A plan file with ops that `plan_to_json` would not write together."""
    payload = json.loads(plan_to_json(plan_of()))
    payload["ops"] = [
        op_to_dict(op)
        for op in ops
    ]

    return json.dumps(payload)


@pytest.mark.parametrize("first, second, problem", CLASHES, ids=CLASH_IDS)
def test_two_ops_that_do_not_go_together_are_not_written(
    first,
    second,
    problem,
):
    """The message is the same for either order of the two."""
    for ops in ([first, second], [second, first]):
        with pytest.raises(PlanFormatError) as unwritten:
            plan_to_json(plan_of(DeleteNode("other"), *ops))

        assert str(unwritten.value) == f"cannot write this plan: {refusal(problem)}"


@pytest.mark.parametrize("first, second, problem", CLASHES, ids=CLASH_IDS)
def test_two_ops_that_do_not_go_together_are_not_read(first, second, problem):
    with pytest.raises(PlanFormatError) as unread:
        plan_from_json(plan_file_of(first, second))

    assert str(unread.value) == f"malformed plan: {refusal(problem)}"


@pytest.mark.parametrize("first, second, problem", CLASHES, ids=CLASH_IDS)
@pytest.mark.parametrize("run, from_ref", [(cold_start, None), (apply_plan, "1" * 40)])
def test_an_apply_refuses_two_ops_that_do_not_go_together_before_it_connects(
    run,
    from_ref,
    first,
    second,
    problem,
):
    """There is no driver here to connect with."""
    pytest.importorskip("neo4j")

    with pytest.raises(EmitError) as refused:
        run(None, Plan(from_ref, "2" * 40, [first, second]))

    assert str(refused.value) == refusal(problem)


@pytest.mark.parametrize("ops", FITTING.values(), ids=FITTING.keys())
def test_ops_that_the_phases_run_as_listed_pass(ops):
    reread = plan_from_json(plan_to_json(plan_of(*ops))).changeset

    assert changeset_problem(ops) is None
    assert state_ops(reread) == order_state_ops(ops)
    assert len(reread) == len(ops)


def test_the_phases_update_a_node_after_its_create_and_before_its_delete():
    created, deleted = FITTING["a node created and then updated"], FITTING["a node updated and then deleted"]
    before = apply_changeset(Snapshot.empty(), [CreateNode("k", THING, {"a": 1})])

    for ops in (created, created[::-1]):
        node = apply_changeset(Snapshot.empty(), ops).nodes["k"]

        assert (node.labels, node.props) == ({"Thing", "New"}, {"a": 2})

    for ops in (deleted, deleted[::-1]):
        assert apply_changeset(before, ops).nodes == {}


def test_two_updates_of_one_node_that_share_no_property_both_land():
    ops = FITTING["two updates of one node that share no property"][:2]
    before = apply_changeset(Snapshot.empty(), [CreateNode("k", THING, {"b": 1, "d": 1, "e": 1})])

    for listed in (ops, ops[::-1]):
        assert apply_changeset(before, listed).nodes["k"].props == {"a": 1, "c": 1, "e": 1}


def test_a_property_named_in_two_of_three_updates_of_one_node_is_refused():
    """In some orders an update of another property stands between the two."""
    ops = [SetProps("k", {"a": 1}, ()), SetProps("k", {"b": 1}, ()), SetProps("k", {"c": 1}, ("a",))]
    problem = refusal("two SetProps ops for the property 'a' of the key 'k'")

    for listed in itertools.permutations(ops):
        assert changeset_problem(listed) == problem


def test_the_ops_of_an_iterator_are_checked_like_those_of_a_list():
    ops = [CreateNode("a", THING, {}), CreateEdge("a", "R", "b"), DeleteEdge("a", "R", "b")]

    assert changeset_problem(iter(ops)) == refusal(f"CreateEdge and DeleteEdge for {EDGE}")


def test_a_key_too_long_to_read_is_cut_in_the_message():
    key = "k" * 200

    with pytest.raises(PlanFormatError) as unwritten:
        plan_to_json(plan_of(DeleteNode(key), DeleteNode(key)))

    problem = f"two DeleteNode ops for the key {repr(key)[:77]}..."

    assert str(unwritten.value) == f"cannot write this plan: {refusal(problem)}"


def test_a_property_name_too_long_to_read_is_cut_in_the_message():
    key, name = "k" * 200, "n" * 200
    ops = [SetProps(key, {name: 1}, ()), SetProps(key, {}, (name,))]

    assert changeset_problem(ops) == refusal(
        f"two SetProps ops for the property {repr(name)[:77]}... of the key {repr(key)[:77]}..."
    )


def test_a_relationship_type_with_a_line_break_stays_on_one_line_of_the_message():
    ops = [CreateEdge("a", "R\nS", "b"), DeleteEdge("a", "R\nS", "b")]

    assert changeset_problem(ops) == refusal(
        "CreateEdge and DeleteEdge for the edge ('a')-[R\\nS]->('b')"
    )


# --- what the compiler gives --------------------------------------------------


@pytest.mark.parametrize("regime", ["fixture_repo", "path_identity_repo"])
def test_every_range_of_the_demo_repository_passes(regime, request):
    """Every ordered pair of its commits, on the main line and the side
    branches, from each commit that compiles."""
    fx = request.getfixturevalue(regime)
    with_ops = 0

    for old, new in itertools.permutations(fx.commits, 2):
        try:
            changeset = compile_pair(fx.repo, fx.commits[old], fx.commits[new])
        except CompileFailed:
            continue

        assert changeset_problem(changeset) is None, f"{old} -> {new}"

        plan = Plan(str(fx.commits[old]), str(fx.commits[new]), changeset)
        reread = plan_from_json(plan_to_json(plan)).changeset

        assert state_ops(reread) == order_state_ops(changeset)

        with_ops += bool(state_ops(changeset))

    assert with_ops >= 280


@pytest.mark.parametrize("regime", ["fixture_repo", "path_identity_repo"])
def test_every_cold_start_plan_of_the_demo_repository_passes(regime, request):
    fx = request.getfixturevalue(regime)
    compiled = 0

    for label, commit in fx.commits.items():
        try:
            plan = build_init_plan(fx.repo, commit)
        except CompileFailed:
            continue

        assert changeset_problem(plan.changeset) is None, label
        assert plan_from_json(plan_to_json(plan)).to_ref == str(commit)

        compiled += 1

    assert compiled >= 19


def test_the_joined_changesets_of_two_ranges_are_refused(fixture_repo):
    """A1 creates alice and B2 gives her another key. The phases create the
    old node and delete it again, which `apply_changeset` takes without an
    error."""
    joined = [*changeset_at(fixture_repo, "A1"), *changeset_at(fixture_repo, "B2")]
    problem = "CreateNode and DeleteNode for the key 'alice'"

    assert apply_changeset(Snapshot.empty(), joined).nodes.keys() == {"alicia", "analytics"}

    with pytest.raises(PlanFormatError) as unwritten:
        plan_to_json(plan_of(*joined))

    assert str(unwritten.value) == f"cannot write this plan: {refusal(problem)}"


class Counted(str):
    """A key that counts how often it is hashed or compared."""

    calls = 0

    def __hash__(self) -> int:
        Counted.calls += 1

        return str.__hash__(self)

    def __eq__(self, other) -> bool:
        Counted.calls += 1

        return str.__eq__(self, other)


def lookups(nodes: int) -> int:
    """How often the check hashes or compares a key of a changeset that
    creates `nodes` nodes with an edge each, updates as many and deletes as
    many with an edge each: six ops per node."""
    changeset = []

    for n in range(nodes):
        new, kept, old = Counted(f"new-{n}"), Counted(f"kept-{n}"), Counted(f"old-{n}")
        changeset += [
            CreateNode(new, THING, {"n": n}),
            CreateEdge(new, "R", kept),
            SetProps(kept, {"n": n}, ()),
            AddLabel(kept, "Thing"),
            DeleteEdge(old, "R", kept),
            DeleteNode(old),
        ]

    Counted.calls = 0

    assert changeset_problem(changeset) is None

    return Counted.calls


def test_the_check_looks_a_key_up_a_fixed_number_of_times_per_op():
    """A plan can hold 30,000 ops."""
    of_30_000_ops = lookups(5000)

    assert of_30_000_ops == 5 * lookups(1000)
    assert of_30_000_ops <= 10 * 30_000
