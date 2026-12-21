"""What an op may hold (SPEC §4). `plan_to_json`, `plan_from_json` and
`emit_op` apply one rule, so a plan that is written can be read and applied.

The compiler gives no op that breaks it. A caller that builds snapshots or ops
of its own can, and so can a plan file edited by hand.
"""

from __future__ import annotations

import datetime

import pygit2
import pytest

from graphstage import (
    AddLabel,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    EmitError,
    LedgerError,
    NodeRecord,
    PendingEdge,
    Plan,
    PlanFormatError,
    RemoveLabel,
    SetProps,
    Snapshot,
    apply_changeset,
    diff_snapshots,
    emit_op,
    op_from_dict,
    op_to_dict,
    order_state_ops,
    plan_from_json,
    plan_to_json,
)
from graphstage.db import apply_plan, cold_start

pytestmark = pytest.mark.compiler

"""
Property maps that break a rule. Each comes with what the error says after the
name of the op's field.
"""
UNFIT_PROPS = [
    ({"a": None}, "['a'] is of type NoneType; a value must be a string, a number, a boolean or a"),
    ({"a": {"b": 1}}, "['a'] is of type dict"),
    ({"a": ["x", None]}, "['a'] is a list of NoneType and str values; a list must hold"),
    ({"a": [1, 2.0]}, "['a'] is a list of float and int values"),
    ({"a": [True, 1]}, "['a'] is a list of bool and int values"),
    ({"a": [["x"]]}, "['a'] is a list of list values"),
    ({"a": float("nan")}, "['a']: a float must be finite"),
    ({"a": [1.0, float("inf")]}, "['a']: a float must be finite"),
    ({"a": 2**63}, "['a']: integer 9223372036854775808 does not fit in 64 bits"),
    ({"a": [0, -(2**63) - 1]}, "['a']: integer -9223372036854775809 does not fit in 64 bits"),
    ({"a": "\ud800"}, "['a']: '\\ud800' holds an unpaired surrogate"),
    ({"fine": "x" * 100, "bad": None}, "['bad'] is of type NoneType"),
    ({"": 1}, ": the name '' cannot be stored as a property name"),
    ({"a\x00b": 1}, ": the name 'a\\x00b' cannot be stored as a property name"),
    ({"_key": "other"}, ": the name '_key' is reserved for graphstage"),
]
UNFIT_STATE_OPS = [
    *(
        (op, field + problem)
        for props, problem in UNFIT_PROPS
        for op, field in (
            (CreateNode("k", frozenset({"Thing"}), props), "CreateNode.props"),
            (SetProps("k", props, ()), "SetProps.set"),
        )
    ),
    (SetProps("k", {}, ("_key",)), "SetProps.unset '_key' is reserved for graphstage (key 'k')"),
    (SetProps("k", {}, ("",)), "SetProps.unset '' cannot be stored as a property name"),
    (CreateNode("k", frozenset({"_Staged"}), {}), "CreateNode.labels '_Staged' is reserved"),
    (AddLabel("k", "_StagingMeta"), "AddLabel.label '_StagingMeta' is reserved"),
    (RemoveLabel("k", "_Staged"), "RemoveLabel.label '_Staged' is reserved"),
    (AddLabel("k", "back`tick"), "AddLabel.label 'back`tick' cannot be written into Cypher text"),
    (CreateEdge("a", "", "b"), "CreateEdge.type '' cannot be written into Cypher text"),
    (DeleteEdge("a", "R", None), "DeleteEdge.dst must be a string, not None"),
    (DeleteNode("\ud800"), "DeleteNode.key '\\ud800' holds an unpaired surrogate"),
    (DeleteNode(5), "DeleteNode.key must be a string, not 5"),
]
UNFIT_ANNOTATIONS = [
    (PendingEdge("a", "R", None), "PendingEdge.dst_ref must be a string, not None"),
    (CompileWarning("C", "s", None), "CompileWarning.detail must be a string, not None"),
]


def plan_of(*ops) -> Plan:
    return Plan("1" * 40, "2" * 40, list(ops))


@pytest.mark.parametrize("op, problem", UNFIT_STATE_OPS + UNFIT_ANNOTATIONS)
def test_an_op_that_cannot_be_read_back_is_not_written(op, problem):
    with pytest.raises(PlanFormatError) as unread:
        op_from_dict(op_to_dict(op))

    with pytest.raises(PlanFormatError) as unwritten:
        plan_to_json(plan_of(op))

    assert str(unread.value).startswith(problem)
    assert str(unwritten.value) == f"cannot write this plan: {unread.value}"


@pytest.mark.parametrize("op, problem", UNFIT_STATE_OPS)
def test_an_op_that_cannot_be_written_gives_no_statement(op, problem):
    """`emit_op` is what an apply of a plan in memory goes through."""
    with pytest.raises(EmitError) as refused:
        emit_op(op)

    assert str(refused.value).startswith(problem)


@pytest.mark.parametrize(
    "value, name",
    [(datetime.date(2024, 1, 15), "datetime.date"), (b"x", "bytes"), ({"x"}, "set")],
)
def test_a_value_that_json_has_no_form_for_is_refused_by_name(value, name):
    op = CreateNode("k", frozenset({"Thing"}), {"a": value})
    problem = rf"^{{}}CreateNode\.props\['a'\] is of type {name}; "

    with pytest.raises(PlanFormatError, match=problem.format("cannot write this plan: ")):
        plan_to_json(plan_of(op))

    with pytest.raises(EmitError, match=problem.format("")):
        emit_op(op)

    assert order_state_ops([op]) == [op]


@pytest.mark.parametrize(
    "op, problem",
    [
        (SetProps("k", {"a": None}, ()), "SetProps.set['a'] is of type NoneType"),
        (CreateNode("k", frozenset({"Thing", 1}), {}), "CreateNode.labels must be a list of strings"),
        (SetProps("k", {"a": 1, 2: "b"}, ()), "SetProps.set: the name must be a string, not 2"),
    ],
)
@pytest.mark.parametrize("run, from_ref", [(cold_start, None), (apply_plan, "1" * 40)])
def test_an_apply_refuses_an_unfit_op_before_it_connects(
    run,
    from_ref,
    op,
    problem,
):
    """There is no driver here to connect with."""
    pytest.importorskip("neo4j")

    with pytest.raises(EmitError) as refused:
        run(None, Plan(from_ref, "2" * 40, [DeleteNode("a"), op]))

    assert str(refused.value).startswith(problem)


@pytest.mark.parametrize(
    "run, from_ref, to_ref, problem",
    [
        (cold_start, None, pygit2.Oid(hex="2" * 40), f"to_ref is {'2' * 40} of type Oid"),
        (apply_plan, "1" * 40, pygit2.Oid(hex="2" * 40), f"to_ref is {'2' * 40} of type Oid"),
        (apply_plan, pygit2.Oid(hex="1" * 40), "2" * 40, f"from_ref is {'1' * 40} of type Oid"),
        (apply_plan, "main", "2" * 40, "from_ref is 'main'"),
    ],
)
def test_an_apply_refuses_a_ref_that_is_no_commit_id_before_it_connects(
    run,
    from_ref,
    to_ref,
    problem,
):
    """An Oid prints as the commit id that the message asks for, and compares
    equal to it."""
    pytest.importorskip("neo4j")

    with pytest.raises(LedgerError, match=f"{problem}$"):
        run(None, Plan(from_ref, to_ref, []))


@pytest.mark.parametrize(
    "build",
    [
        lambda props: CreateNode("k", frozenset({"Thing"}), props).props,
        lambda props: SetProps("k", props, ()).set,
        lambda props: NodeRecord(frozenset({"Thing"}), props).props,
    ],
    ids=["CreateNode", "SetProps", "NodeRecord"],
)
def test_properties_can_be_given_as_pairs(build):
    assert build(zip(["a", "b"], [1, ("x", "y")])) == {"a": 1, "b": ["x", "y"]}


@pytest.mark.parametrize(
    "build, problem",
    [
        (lambda: CreateNode("k", "Thing", {}), "CreateNode.labels must be a list of strings, not 'Thing'"),
        (lambda: NodeRecord("Thing", {}), "NodeRecord.labels must be a list of strings, not 'Thing'"),
        (lambda: SetProps("k", {}, "name"), "SetProps.unset must be a list of strings, not 'name'"),
    ],
    ids=["CreateNode", "NodeRecord", "SetProps"],
)
def test_one_string_is_not_taken_for_a_list_of_names(build, problem):
    """Each of its letters would become a label or a property name."""
    with pytest.raises(TypeError) as refused:
        build()

    assert str(refused.value) == problem


def test_an_item_that_is_no_op_is_refused():
    """Passed over in silence, it would be missing from the graph under a
    ledger that had moved."""
    changeset = [op_to_dict(DeleteNode("a"))]

    for use in (
        order_state_ops,
        lambda items: apply_changeset(Snapshot.empty(), items),
        lambda items: plan_to_json(plan_of(*items)),
    ):
        with pytest.raises(TypeError, match="^not an op: {'op': 'DeleteNode', 'key': 'a'}$"):
            use(changeset)


def test_a_changeset_that_can_be_read_only_once_is_applied():
    after = apply_changeset(Snapshot.empty(), iter([CreateNode("a", frozenset({"Thing"}), {})]))

    assert after.nodes.keys() == {"a"}


@pytest.mark.parametrize(
    "value",
    [["x", "y"], [], [1, 2], [1.0, -0.0], [True, False], ("x", "y"), 2**63 - 1, -(2**63), "a\x00b"],
    ids=repr,
)
def test_lists_and_extreme_values_survive_the_plan_file(value):
    """A data file holds no list (SPEC §1.3). A caller's own snapshot can."""
    before = Snapshot({"old": NodeRecord(frozenset({"Thing"}), {"a": 0})})
    record = NodeRecord(frozenset({"Thing"}), {"a": value})
    after = Snapshot({"old": record, "new": record})
    changeset = diff_snapshots(before, after)

    reread = plan_from_json(plan_to_json(plan_of(*changeset))).changeset

    assert apply_changeset(before, reread) == after
    assert list(map(repr, order_state_ops(reread))) == list(map(repr, order_state_ops(changeset)))

    sent = [
        statement.params
        for op in order_state_ops(reread)
        for statement in emit_op(op)
    ]
    stored = list(value) if isinstance(value, tuple) else value

    assert sent == [
        {"key": "new", "props": {"a": stored}},
        {"key": "old", "set": {"a": stored}},
    ]
