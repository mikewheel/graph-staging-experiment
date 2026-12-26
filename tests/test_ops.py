"""What an op may hold, which ops a plan may hold together, the order in which
they run, and what they do to a graph."""

from __future__ import annotations

import itertools
import json
import random
from datetime import date, datetime, time, timedelta, timezone

import pytest

from graphstage.errors import OpError, PlanFormatError
from graphstage.model import NodeRecord, Snapshot
from graphstage.ops import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    PendingEdge,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    apply_ops,
    diff,
    op_from_dict,
    op_problem,
    op_to_dict,
    ops_problem,
)
from graphstage.order import in_order, phase_of

pytestmark = pytest.mark.compiler

REFUGE = frozenset({"Refuge"})
TRACK = "track-otter-loop"
QUILLBROOK = "refuge-quillbrook"
FERNHOLLOW = "refuge-fernhollow"


def refuge(**props) -> NodeRecord:
    return NodeRecord(REFUGE, props)


# --- what an op may hold ------------------------------------------------------

"""
Property maps that no op may hold, each with what the message says after the
name of the op's field.
"""
UNFIT_PROPS = [
    ({"a": None}, "['a'] has no value; leave the field out"),
    ({"a": []}, "['a'] is an empty list"),
    ({"a": b"x"}, "['a'] is a value of the type bytes that no property holds"),
    ({"a": ["x", None]}, "['a'] is a list that holds an empty value"),
    ({"a": [1, 2.0]}, "['a'] is a list of several types (fraction, whole number)"),
    ({"a": [True, 1]}, "['a'] is a list of several types (truth value, whole number)"),
    ({"a": [["x"]]}, "['a'] is a list that holds a list"),
    ({"a": float("nan")}, "['a'] is nan, which is no finite number"),
    ({"a": 2**63}, "['a'] is 9223372036854775808, a whole number outside 64 bits"),
    ({"a": "\ud800"}, "['a'] holds half of a surrogate pair"),
    ({"fine": "x" * 100, "missing": None}, "['missing'] has no value"),
    ({"": 1}, ": the name '' cannot be the name of a property"),
    ({"a\x00b": 1}, ": the name 'a\\x00b' cannot be the name of a property"),
]
UNFIT_OPS = [
    *(
        (op, field + problem)
        for props, problem in UNFIT_PROPS
        for op, field in (
            (CreateNode("k", REFUGE, props), "CreateNode.props"),
            (SetProps("k", props), "SetProps.set"),
            (CreateEdge("a", "NEAR", "b", props), "CreateEdge.props"),
            (SetEdgeProps("a", "NEAR", "b", props), "SetEdgeProps.set"),
        )
    ),
    (CreateNode("k", REFUGE, {"_key": "x"}), "CreateNode.props: the name '_key' is reserved for graphstage (key 'k')"),
    (SetProps("k", {}, ("_key",)), "SetProps.unset '_key' is reserved for graphstage (key 'k')"),
    (SetProps("k", {}, ("",)), "SetProps.unset '' cannot be the name of a property"),
    (
        SetEdgeProps("a", "NEAR", "b", {}, ("_staged",)),
        "SetEdgeProps.unset '_staged' is reserved for graphstage (relationship ('a')-[NEAR]->('b'))",
    ),
    (CreateEdge("a", "NEAR", "b", {"_staged": True}), "CreateEdge.props: the name '_staged' is reserved"),
    (SetProps("k", {"a": 1}, ("a",)), "SetProps both sets and unsets 'a' (key 'k')"),
    (SetEdgeProps("a", "NEAR", "b", {"a": 1}, ("a",)), "SetEdgeProps both sets and unsets 'a'"),
    (CreateNode("k", frozenset({"_Staged"}), {}), "CreateNode.labels '_Staged' is reserved for graphstage"),
    (AddLabel("k", "_StagingMeta"), "AddLabel.label '_StagingMeta' is reserved"),
    (RemoveLabel("k", "_Staged"), "RemoveLabel.label '_Staged' is reserved"),
    (AddLabel("k", "a\x00b"), "AddLabel.label 'a\\x00b' is no name that the database takes"),
    (CreateEdge("a", "", "b"), "CreateEdge.type '' is no name that the database takes"),
    (DeleteEdge("a", "NEAR", None), "DeleteEdge.dst must be text, not None"),
    (DeleteNode("\ud800"), "DeleteNode.key '\\ud800' holds half of a surrogate pair"),
    (DeleteNode(5), "DeleteNode.key must be text, not 5"),
    (PendingEdge("a", "NEAR", "b", "end", "gate"), "PendingEdge.missing must be 'src' or 'dst', not 'end'"),
    (PendingEdge("a", "NEAR", "b", "dst", "late"), "PendingEdge.reason must be 'no_source' or 'gate', not 'late'"),
    (PendingEdge("a", "NEAR", "b", "dst", "gate"), "PendingEdge.gate names the labels that a node lacks"),
    (
        PendingEdge("a", "NEAR", "b", "dst", "no_source", gate="Refuge"),
        "PendingEdge.gate names the labels that a node lacks, so it goes with the reason 'gate' and with no "
        "other (relationship ('a')-[NEAR]->('b'))",
    ),
    (PendingEdge("a", "NEAR", "b", "dst", "gate", gate=5), "PendingEdge.gate must be text, not 5"),
    (CompileWarning("CODE", "s", "d", rule=7), "CompileWarning.rule must be text, not 7"),
    (CompileError("CODE", "s", "d", count=0), "CompileError.count must be a whole number above 0, not 0"),
    (CompileError("CODE", "s", "d", count=True), "CompileError.count must be a whole number above 0, not True"),
]


@pytest.mark.parametrize("op, problem", UNFIT_OPS)
def test_an_unfit_op_is_refused_by_name_and_so_is_its_json_form(op, problem):
    assert op_problem(op).startswith(problem)

    with pytest.raises(OpError) as refused:
        op_from_dict(op_to_dict(op))

    assert str(refused.value) == op_problem(op)


def test_a_mapping_is_no_value():
    """In a plan file an object is how a date or a time is written."""
    op = CreateNode("k", REFUGE, {"address": {"city": "Quillbrook"}})

    assert op_problem(op).startswith("CreateNode.props['address'] is a mapping")

    with pytest.raises(OpError, match="^CreateNode.props\\['address'\\]: {'city': 'Quillbrook'} is no property value$"):
        op_from_dict(op_to_dict(op))


def test_a_reserved_name_is_reserved_on_its_own_side_alone():
    """`_key` belongs to nodes and `_staged` to relationships."""
    assert op_problem(CreateNode("k", REFUGE, {"_staged": True})) is None
    assert op_problem(CreateEdge("a", "NEAR", "b", {"_key": "x"})) is None


VALUES = [
    "x",
    "a\x00b",
    True,
    1,
    1.0,
    2**63 - 1,
    -(2**63),
    date(1987, 5, 2),
    datetime(2026, 11, 2, 9),
    datetime(2026, 11, 2, 9, 0, 0, 250, tzinfo=timezone.utc),
    datetime(2026, 11, 2, 9, tzinfo=timezone(timedelta(hours=-3, minutes=-30))),
    time(9, 30),
    ["x", "y"],
    [True, False],
    [date(1987, 5, 2), date(1988, 5, 2)],
]
FIT_OPS = [
    *(
        CreateNode("k", frozenset({"Refuge", "Spot"}), {"value": value})
        for value in VALUES
    ),
    DeleteNode("k", {"Refuge", "a `label` of another program"}),
    SetProps("k", {"opened": date(1987, 5, 2)}, ("b", "a")),
    AddLabel("k", "Refuge"),
    RemoveLabel("k", "Refuge"),
    CreateEdge("a", "MANAGED_BY", "b"),
    CreateEdge("a", "MANAGED_BY", "b", {"role": "owner", "since": date(1987, 5, 2)}),
    SetEdgeProps("a", "MANAGED_BY", "b", {"role": "owner"}, ("since",)),
    DeleteEdge("a", "MANAGED_BY", "b"),
    PendingEdge("a", "MANAGED_BY", "b", "dst", "no_source", {"since": time(9)}, (("refuge.yaml", "managers[0]"),)),
    PendingEdge("a", "MANAGED_BY", "b", "src", "gate", gate="Refuge or Campground"),
    CompileWarning("UNCLAIMED_FILE", "drafts/", "1 file", count=2, places=(("drafts/a.yaml", ""),)),
    CompileError("DANGLING_REF", "refuges/q", "no source", file="f", place="p", key="k", side="to", rule="r"),
]


@pytest.mark.parametrize("op", FIT_OPS, ids=lambda op: type(op).__name__)
def test_an_op_survives_its_json_form(op):
    assert op_problem(op) is None
    assert op_from_dict(op_to_dict(op)) == op


def test_the_json_form_starts_with_the_op_and_has_its_names_in_order():
    op = SetEdgeProps("a", "MANAGED_BY", "b", {"since": date(1987, 5, 2), "role": "owner"}, ("until", "note"))

    assert list(op_to_dict(op).items()) == [
        ("op", "SetEdgeProps"),
        ("dst", "b"),
        ("set", {"role": "owner", "since": {"$date": "1987-05-02"}}),
        ("src", "a"),
        ("type", "MANAGED_BY"),
        ("unset", ["note", "until"]),
    ]


@pytest.mark.parametrize(
    "d, problem",
    [
        ({"op": "DropNode", "key": "k"}, "unknown op: 'DropNode'"),
        ({"key": "k"}, "unknown op: {'key': 'k'}"),
        ({"op": ["DeleteNode"]}, "unknown op: ['DeleteNode']"),
        ("DeleteNode", "unknown op: 'DeleteNode'"),
        ({"op": "DeleteNode"}, "DeleteNode has no 'key'"),
        ({"op": "DeleteNode", "key": "k", "labels": [], "detach": True}, "DeleteNode has the unknown name 'detach'"),
    ],
)
def test_json_that_is_no_op_is_refused(d, problem):
    with pytest.raises(PlanFormatError) as refused:
        op_from_dict(d)

    assert str(refused.value) == problem


@pytest.mark.parametrize(
    "change, problem",
    [
        ({"labels": "Refuge"}, "CreateNode.labels must be a list of names, not 'Refuge' (key 'k')"),
        ({"labels": ["Refuge", 1]}, "CreateNode.labels must be a list of names, not ['Refuge', 1]"),
        ({"props": ["name"]}, "CreateNode.props must be an object of property values, not ['name']"),
        ({"props": {"a": {"$date": 5}}}, "CreateNode.props['a']: {'$date': 5} is no property value"),
        ({"props": {"a": {"$date": "1987-13-02"}}}, "CreateNode.props['a']: "),
        ({"key": ["k"]}, "CreateNode.key must be text, not ['k']"),
    ],
)
def test_a_field_of_the_wrong_form_is_refused(change, problem):
    """A text where a list belongs would otherwise be read letter by letter."""
    with pytest.raises(OpError) as refused:
        op_from_dict({"op": "CreateNode", "key": "k", "labels": ["Refuge"], "props": {}, **change})

    assert str(refused.value).startswith(problem)


@pytest.mark.parametrize(
    "build, problem",
    [
        (lambda: CreateNode("k", "Refuge", {}), "CreateNode.labels must be a list of names, not 'Refuge'"),
        (lambda: SetProps("k", {}, "name"), "SetProps.unset must be a list of names, not 'name'"),
        (lambda: SetEdgeProps("a", "NEAR", "b", {}, "name"), "SetEdgeProps.unset must be a list of names"),
    ],
    ids=["CreateNode", "SetProps", "SetEdgeProps"],
)
def test_one_text_is_not_taken_for_a_list_of_names(build, problem):
    with pytest.raises(TypeError) as refused:
        build()

    assert str(refused.value).startswith(problem)


def test_an_op_does_not_change_after_it_is_made():
    given = {"name": "Quillbrook"}
    created, linked = CreateNode("k", REFUGE, given), CreateEdge("a", "NEAR", "b", given)
    given["name"] = "Fernhollow"

    assert created.props == linked.props == {"name": "Quillbrook"}

    with pytest.raises(TypeError):
        created.props["name"] = "Fernhollow"

    with pytest.raises(AttributeError):
        created.props = {}


def test_ops_are_compared_with_the_types_of_their_values():
    assert SetProps("k", {"a": 1}) != SetProps("k", {"a": True})
    assert CreateEdge("a", "NEAR", "b", {"a": 1}) != CreateEdge("a", "NEAR", "b", {"a": 1.0})
    assert SetProps("k", {"a": 1}, ("c", "b")) == SetProps("k", {"a": 1}, ("b", "c"))
    assert SetProps("k", {"a": 1}) != CreateNode("k", REFUGE, {"a": 1})


def test_a_node_is_compared_with_its_labels_and_the_types_of_its_values():
    """Whether two graphs are equal rests on this."""
    node = refuge(name="Quillbrook", dogs=1)

    assert node == NodeRecord(["Refuge"], {"dogs": 1, "name": "Quillbrook"})
    assert Snapshot({"k": node}) == Snapshot({"k": refuge(name="Quillbrook", dogs=1)})

    for other in (
        NodeRecord({"Refuge", "Spot"}, node.props),
        NodeRecord((), node.props),
        refuge(name="Quillbrook", dogs=True),
        refuge(name="Quillbrook", dogs=1.0),
        refuge(name="Quillbrook"),
        refuge(name="Quillbrook", dogs=1, area=2),
    ):
        assert node != other and other != node
        assert Snapshot({"k": node}) != Snapshot({"k": other})


def test_a_graph_does_not_change_after_it_is_made():
    tags = ["reeds"]
    props, near = {"tags": tags}, {"by": tags}
    nodes, edges = {"k": NodeRecord(REFUGE, props)}, {("k", "NEAR", "k"): near}
    graph = Snapshot(nodes, edges)
    tags.append("otters")
    props["name"] = near["miles"] = 1
    nodes.clear()
    edges.clear()

    assert graph == Snapshot({"k": refuge(tags=["reeds"])}, {("k", "NEAR", "k"): {"by": ["reeds"]}})


@pytest.mark.parametrize(
    "change",
    [
        lambda props: props.update(name="Otterbank"),
        lambda props: props.setdefault("miles", 3),
        lambda props: props.pop("name"),
        lambda props: props.clear(),
        lambda props: props.__setitem__("name", "Otterbank"),
        lambda props: props.__delitem__("name"),
        lambda props: props.__ior__({"miles": 3}),
    ],
)
def test_the_properties_in_a_graph_cannot_be_changed(change):
    """Graphs and plans of one process share them."""
    props = refuge(name="Quillbrook").props

    with pytest.raises(TypeError, match="make a dict of it first"):
        change(props)

    assert props == {"name": "Quillbrook"}


def test_a_problem_at_a_file_name_that_is_no_unicode_can_still_be_written():
    """The name of a data file or of a manifest reaches every text of an entry,
    and half of a surrogate pair in one of them would stop the plan file."""
    name = "drafts/\udcff.yaml"
    texts = dict.fromkeys(("file", "place", "key", "side", "rule"), name)

    for entry in (CompileError(name, name, name, places=((name, name),), **texts), CompileWarning(name, name, name)):
        json.dumps(op_to_dict(entry), ensure_ascii=False).encode("utf-8")

        assert entry.code == entry.subject == entry.detail == "drafts/\\udcff.yaml"
        assert op_problem(entry) is None


# --- which ops go together ----------------------------------------------------

EDGE = "the relationship ('a')-[NEAR]->('b')"

# Two ops that one plan cannot hold, and how the message names them.
CLASHES = [
    (CreateNode("k", REFUGE, {}), DeleteNode("k"), "CreateNode and DeleteNode for the key 'k'"),
    (CreateNode("k", REFUGE, {}), CreateNode("k", REFUGE, {"a": 1}), "two CreateNode ops for the key 'k'"),
    (DeleteNode("k"), DeleteNode("k"), "two DeleteNode ops for the key 'k'"),
    (CreateNode("k", REFUGE, {}), SetProps("k", {"a": 1}), "CreateNode and SetProps for the key 'k'"),
    (CreateNode("k", REFUGE, {}), AddLabel("k", "Spot"), "AddLabel and CreateNode for the key 'k'"),
    (DeleteNode("k"), RemoveLabel("k", "Spot"), "DeleteNode and RemoveLabel for the key 'k'"),
    (SetProps("k", {"a": 1}), SetProps("k", {"b": 1}), "two SetProps ops for the key 'k'"),
    (AddLabel("k", "Spot"), RemoveLabel("k", "Spot"), "AddLabel and RemoveLabel for the label 'Spot' of the key 'k'"),
    (AddLabel("k", "Spot"), AddLabel("k", "Spot"), "two AddLabel ops for the label 'Spot' of the key 'k'"),
    (CreateEdge("a", "NEAR", "b"), DeleteEdge("a", "NEAR", "b"), f"CreateEdge and DeleteEdge for {EDGE}"),
    (CreateEdge("a", "NEAR", "b"), CreateEdge("a", "NEAR", "b"), f"two CreateEdge ops for {EDGE}"),
    (
        SetEdgeProps("a", "NEAR", "b", {"miles": 2}),
        DeleteEdge("a", "NEAR", "b"),
        f"DeleteEdge and SetEdgeProps for {EDGE}",
    ),
    *(
        (op, whole(node), f"{type(op).__name__} for {EDGE} and {whole.__name__} for its node {node!r}")
        for op, whole in [
            (CreateEdge("a", "NEAR", "b"), DeleteNode),
            (SetEdgeProps("a", "NEAR", "b", {"miles": 2}), DeleteNode),
        ]
        for node in ("a", "b")
    ),
    *(
        (op, CreateNode(node, REFUGE, {}), f"{type(op).__name__} for {EDGE} and CreateNode for its node {node!r}")
        for op in (DeleteEdge("a", "NEAR", "b"), SetEdgeProps("a", "NEAR", "b", {"miles": 2}))
        for node in ("a", "b")
    ),
]


@pytest.mark.parametrize(
    "first, second, pair",
    CLASHES,
    ids=[
        pair
        for _, _, pair in CLASHES
    ],
)
def test_two_ops_that_do_not_go_together_are_named(first, second, pair):
    """The message is the same for either order of the two."""
    for ops in ([first, second], [second, first]):
        assert ops_problem([DeleteNode("other"), *ops]) == f"one plan cannot hold {pair}"

        with pytest.raises(OpError):
            apply_ops(Snapshot(), ops)


FITTING = {
    "an update of the properties and of two labels": [
        SetProps("k", {"a": 1}, ("b",)),
        AddLabel("k", "Spot"),
        RemoveLabel("k", "Old"),
    ],
    "nodes created with their relationships": [
        CreateNode("a", REFUGE, {}),
        CreateNode("b", REFUGE, {}),
        CreateEdge("a", "NEAR", "b"),
        CreateEdge("b", "NEAR", "a"),
        CreateEdge("a", "NEAR", "a"),
        CreateEdge("a", "MANAGED_BY", "b"),
    ],
    "a node deleted with its relationships": [
        DeleteEdge("a", "NEAR", "b"),
        DeleteEdge("c", "NEAR", "a"),
        DeleteNode("a"),
        SetProps("b", {"a": 1}),
    ],
    "a relationship moved from a deleted node to a created one": [
        CreateNode("new", REFUGE, {}),
        CreateEdge("a", "NEAR", "new"),
        DeleteEdge("a", "NEAR", "old"),
        DeleteNode("old"),
    ],
    "a relationship turned round": [CreateEdge("a", "NEAR", "b"), DeleteEdge("b", "NEAR", "a")],
}


@pytest.mark.parametrize("ops", FITTING.values(), ids=FITTING.keys())
def test_ops_that_go_together_pass(ops):
    assert ops_problem(ops) is None
    assert ops_problem(iter(ops)) is None


def test_the_ops_of_two_plans_joined_are_refused():
    """A first plan creates a node and a second gives its source another key."""
    first = diff(Snapshot(), Snapshot({"refuge-quilbrook": refuge()}))
    second = diff(Snapshot({"refuge-quilbrook": refuge()}), Snapshot({QUILLBROOK: refuge()}))

    assert ops_problem([*first, *second]) == (
        "one plan cannot hold CreateNode and DeleteNode for the key 'refuge-quilbrook'"
    )


def test_long_and_unprintable_names_stay_readable_in_a_message():
    key = "k" * 200

    assert ops_problem([DeleteNode(key), DeleteNode(key)]) == (
        f"one plan cannot hold two DeleteNode ops for the key {repr(key)[:77]}..."
    )
    assert ops_problem([CreateEdge("a", "R\nS", "b"), DeleteEdge("a", "R\nS", "b")]) == (
        "one plan cannot hold CreateEdge and DeleteEdge for the relationship ('a')-[R\\nS]->('b')"
    )


@pytest.mark.parametrize(
    "op",
    [
        CreateNode("k", REFUGE, {"p" * 10_000: None}),
        CreateNode("k", REFUGE, {"p" * 10_000: {"a": 1}}),
        SetProps("k", {"p" * 10_000: 1}, ("p" * 10_000,)),
        SetProps("k", {}, ("\x00" * 10_000,)),
        AddLabel("k", "\x00" * 10_000),
        DeleteNode("\ud800" * 10_000),
    ],
)
def test_a_message_about_a_long_name_is_short(op):
    with pytest.raises(OpError) as refused:
        op_from_dict(op_to_dict(op))

    assert len(op_problem(op)) < 250
    assert len(str(refused.value)) < 250


def test_an_item_that_is_no_state_op_is_refused():
    """Passed over in silence, a change would be missing from the graph."""
    written = op_to_dict(DeleteNode("a"))
    waiting = PendingEdge("a", "NEAR", "b", "dst", "no_source")

    for use in (ops_problem, in_order, lambda ops: apply_ops(Snapshot(), ops)):
        with pytest.raises(TypeError, match="^not an? (state )?op: "):
            use([written])

        with pytest.raises(TypeError, match="^not a state op: PendingEdge"):
            use([waiting])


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
    """How often the check hashes or compares a key in a plan of six ops for
    each of so many nodes."""
    ops = []

    for n in range(nodes):
        new, kept, old = Counted(f"new-{n}"), Counted(f"kept-{n}"), Counted(f"old-{n}")
        ops += [
            CreateNode(new, REFUGE, {"n": n}),
            CreateEdge(new, "NEAR", kept),
            SetProps(kept, {"n": n}),
            AddLabel(kept, "Spot"),
            DeleteEdge(old, "NEAR", kept),
            DeleteNode(old),
        ]

    Counted.calls = 0

    assert ops_problem(ops) is None

    return Counted.calls


def test_the_time_of_the_check_grows_in_step_with_the_number_of_ops():
    assert lookups(1000) == 10 * lookups(100)


# --- the order ----------------------------------------------------------------

MIXED = [
    DeleteNode("zeta"),
    SetEdgeProps("mid", "NEAR", "other", {"miles": 2}),
    CreateEdge("alpha", "NEAR", "beta"),
    SetProps("mid", {"x": 1}, ("y",)),
    CreateNode("beta", REFUGE, {}),
    DeleteEdge("quux", "NEAR", "zeta"),
    AddLabel("mid", "Spot"),
    RemoveLabel("mid", "Old"),
    AddLabel("early", "Spot"),
    CreateEdge("other", "NEAR", "alpha"),
    CreateNode("alpha", REFUGE, {}),
]
IN_ORDER = (
    CreateNode("alpha", REFUGE, {}),
    CreateNode("beta", REFUGE, {}),
    AddLabel("early", "Spot"),
    SetProps("mid", {"x": 1}, ("y",)),
    AddLabel("mid", "Spot"),
    RemoveLabel("mid", "Old"),
    CreateEdge("alpha", "NEAR", "beta"),
    SetEdgeProps("mid", "NEAR", "other", {"miles": 2}),
    CreateEdge("other", "NEAR", "alpha"),
    DeleteEdge("quux", "NEAR", "zeta"),
    DeleteNode("zeta"),
)


def test_ops_run_by_phase_and_by_key_within_a_phase():
    assert in_order(MIXED) == IN_ORDER
    assert [phase_of(op) for op in IN_ORDER] == [1, 1, 2, 2, 2, 2, 3, 3, 3, 4, 5]


def test_the_order_does_not_depend_on_the_order_given():
    rng = random.Random(0)

    for _ in range(20):
        shuffled = rng.sample(MIXED, len(MIXED))

        assert in_order(shuffled) == IN_ORDER


# --- between two graphs -------------------------------------------------------

BEFORE = Snapshot(
    {
        QUILLBROOK: refuge(name="Quillbrook", opened=1987, dogs=True),
        FERNHOLLOW: refuge(name="Fernhollow"),
        "agency-tamberly-lands": NodeRecord({"Agency"}, {}),
    },
    {
        (QUILLBROOK, "MANAGED_BY", "agency-tamberly-lands"): {"role": "owner", "since": 1990},
        (QUILLBROOK, "NEAR", FERNHOLLOW): {},
    },
)
AFTER = Snapshot(
    {
        QUILLBROOK: NodeRecord({"Refuge", "Spot"}, {"name": "Quillbrook", "opened": date(1987, 5, 2), "dogs": 1}),
        "agency-tamberly-lands": NodeRecord({"Agency"}, {}),
        TRACK: NodeRecord({"Track"}, {"miles": 2.5}),
    },
    {
        (QUILLBROOK, "MANAGED_BY", "agency-tamberly-lands"): {"role": "partner"},
        (QUILLBROOK, "HAS_TRACK", TRACK): {"order": 1},
    },
)


def test_the_ops_between_two_graphs():
    """`true` and `1` are two values, so the change from one to the other is
    written."""
    assert diff(BEFORE, AFTER) == (
        CreateNode(TRACK, {"Track"}, {"miles": 2.5}),
        SetProps(QUILLBROOK, {"dogs": 1, "opened": date(1987, 5, 2)}),
        AddLabel(QUILLBROOK, "Spot"),
        CreateEdge(QUILLBROOK, "HAS_TRACK", TRACK, {"order": 1}),
        SetEdgeProps(QUILLBROOK, "MANAGED_BY", "agency-tamberly-lands", {"role": "partner"}, ("since",)),
        DeleteEdge(QUILLBROOK, "NEAR", FERNHOLLOW),
        DeleteNode(FERNHOLLOW, {"Refuge"}),
    )
    assert diff(AFTER, AFTER) == ()


def random_graph(rng: random.Random) -> Snapshot:
    keys = rng.sample([f"refuge-{n}" for n in range(8)], rng.randint(0, 8))
    noon = datetime(1987, 5, 2, 12, tzinfo=timezone.utc)
    numbers = [True, 1, 1.0, "1", False, 0, 0.0, -0.0, ""]
    times = [date(1987, 5, 2), datetime(1987, 5, 2), noon, noon.astimezone(timezone(timedelta(hours=2)))]
    values = [*numbers, *times, ["x"], ["x", "y"], [1], [True]]

    def props() -> dict:
        return {
            name: rng.choice(values)
            for name in ("a", "b", "c")
            if rng.random() < 0.6
        }

    nodes = {
        key: NodeRecord(rng.sample(["Refuge", "Spot", "Old"], rng.randint(0, 3)), props())
        for key in keys
    }
    edges = {
        (src, rel, dst): props()
        for src, rel, dst in itertools.product(keys, ("NEAR", "MANAGED_BY"), keys)
        if rng.random() < 0.2
    }

    return Snapshot(nodes, edges)


def test_the_ops_between_two_graphs_turn_one_into_the_other():
    rng = random.Random(1)

    for _ in range(300):
        old, new = random_graph(rng), random_graph(rng)
        ops = diff(old, new)

        assert ops_problem(ops) is None
        assert in_order(ops) == ops
        assert apply_ops(old, iter(ops)) == new
        assert apply_ops(old, rng.sample(ops, len(ops))) == new


@pytest.mark.parametrize(
    "op, problem",
    [
        (
            CreateNode(QUILLBROOK, REFUGE, {}),
            "CreateNode for the key 'refuge-quillbrook' does not fit the graph: the graph has the node already",
        ),
        (
            DeleteNode("ghost"),
            "DeleteNode for the key 'ghost' does not fit the graph: the graph has no such node",
        ),
        (SetProps("ghost", {"a": 1}), "SetProps for the key 'ghost' does not fit the graph: the graph has no such node"),
        (
            SetProps(QUILLBROOK, {}, ("closed",)),
            "SetProps for the key 'refuge-quillbrook' does not fit the graph: there is no property 'closed' to unset",
        ),
        (
            AddLabel(QUILLBROOK, "Refuge"),
            "AddLabel for the label 'Refuge' of the key 'refuge-quillbrook' does not fit the graph: "
            "the node has the label already",
        ),
        (
            RemoveLabel(QUILLBROOK, "Spot"),
            "RemoveLabel for the label 'Spot' of the key 'refuge-quillbrook' does not fit the graph: "
            "the node lacks the label",
        ),
        (
            CreateEdge(QUILLBROOK, "NEAR", FERNHOLLOW),
            "CreateEdge for the relationship ('refuge-quillbrook')-[NEAR]->('refuge-fernhollow') "
            "does not fit the graph: the graph has the relationship already",
        ),
        (
            SetEdgeProps(FERNHOLLOW, "NEAR", QUILLBROOK, {"miles": 2}),
            "SetEdgeProps for the relationship ('refuge-fernhollow')-[NEAR]->('refuge-quillbrook') "
            "does not fit the graph: the graph has no such relationship",
        ),
        (
            SetEdgeProps(QUILLBROOK, "NEAR", FERNHOLLOW, {}, ("miles",)),
            "SetEdgeProps for the relationship ('refuge-quillbrook')-[NEAR]->('refuge-fernhollow') "
            "does not fit the graph: there is no property 'miles' to unset",
        ),
        (
            DeleteEdge(FERNHOLLOW, "NEAR", QUILLBROOK),
            "DeleteEdge for the relationship ('refuge-fernhollow')-[NEAR]->('refuge-quillbrook') "
            "does not fit the graph: the graph has no such relationship",
        ),
        (
            CreateEdge(QUILLBROOK, "NEAR", "ghost"),
            "the ops do not fit the graph: the edge ('refuge-quillbrook')-[NEAR]->('ghost') names no node 'ghost'",
        ),
        (
            DeleteNode(FERNHOLLOW),
            "the ops do not fit the graph: the edge ('refuge-quillbrook')-[NEAR]->('refuge-fernhollow') "
            "names no node 'refuge-fernhollow'",
        ),
    ],
)
def test_an_op_that_does_not_fit_the_graph_is_refused(op, problem):
    with pytest.raises(OpError) as refused:
        apply_ops(BEFORE, [op])

    assert str(refused.value) == problem
