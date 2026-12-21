"""Property values are compared with their types.

Python holds `True == 1` and `1 == 1.0`. Neo4j stores a boolean, an integer
and a float as three different values, so a change between them is a property
update, and two snapshots that differ only in a value's type are different.
Lists, which a caller's own snapshots can hold, compare by their elements.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CreateNode,
    NodeRecord,
    SetProps,
    Snapshot,
    diff_snapshots,
    op_to_dict,
)
from tests.support.compiler_harness import compile_and_check, mini_repo

pytestmark = pytest.mark.compiler

THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

TYPE_CHANGES = [
    ("x: true", "x: 1", 1),
    ("x: 1", "x: true", True),
    ("x: 1", "x: 1.0", 1.0),
    ("x: 0", "x: false", False),
    ("x: 2.0", "x: 2", 2),
]


def test_records_that_differ_only_in_a_value_type_are_different():
    as_bool = NodeRecord(frozenset({"Thing"}), {"x": True})
    as_int = NodeRecord(frozenset({"Thing"}), {"x": 1})
    as_float = NodeRecord(frozenset({"Thing"}), {"x": 1.0})

    assert as_bool != as_int and as_int != as_float and as_bool != as_float
    assert as_int == NodeRecord(frozenset({"Thing"}), {"x": 1})
    assert Snapshot({"a": as_bool}) != Snapshot({"a": as_int})


@pytest.mark.parametrize(
    "before, after",
    [([1], [1.0]), ([1], [True]), (["x", "y"], ["y", "x"]), (["x"], "x"), ([], ["x"])],
    ids=repr,
)
def test_lists_compare_by_their_elements_and_order(before, after):
    old, same, new = (
        Snapshot({"a": NodeRecord(frozenset({"Thing"}), {"x": value})})
        for value in (before, list(before), after)
    )

    assert old == same and diff_snapshots(old, same) == []
    assert old != new

    (op,) = diff_snapshots(old, new)

    assert repr(op) == repr(SetProps("a", {"x": after}, ()))


def test_records_and_ops_hold_lists_of_their_own():
    """A tuple is held as the list that a plan file gives back for it."""
    names = ["x"]
    held = [
        NodeRecord(frozenset(), {"names": names}).props,
        CreateNode("a", frozenset(), {"names": names}).props,
        SetProps("a", {"names": names}, ()).set,
    ]
    names.append("y")

    assert held == [{"names": ["x"]}] * 3
    assert NodeRecord(frozenset(), {"names": ("x",)}).props == {"names": ["x"]}


def test_a_change_of_sign_on_a_zero_is_a_property_update(tmp_path):
    """Python holds `0.0 == -0.0`, and a float keeps its sign in the database."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": "id: a\nx: 0.0\n",
    }
    child = parent | {"things/a.yaml": "id: a\nx: -0.0\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (op,) = compile_and_check(repo, old, new)

    assert repr(op.set["x"]) == "-0.0"
    assert NodeRecord(frozenset(), {"x": 0.0}) != NodeRecord(frozenset(), {"x": -0.0})


@pytest.mark.parametrize("before, after, value", TYPE_CHANGES)
def test_a_type_change_is_a_property_update(tmp_path, before, after, value):
    """Incremental mode: only the data file changes."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": f"id: a\n{before}\n",
    }
    child = parent | {"things/a.yaml": f"id: a\n{after}\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (op,) = compile_and_check(repo, old, new)

    assert op_to_dict(op) == op_to_dict(SetProps("a", {"x": value}, ()))
    assert type(op.set["x"]) is type(value)


@pytest.mark.parametrize("before, after, value", TYPE_CHANGES)
def test_a_type_change_is_a_property_update_in_full_refresh_mode(
    tmp_path,
    before,
    after,
    value,
):
    """The same change, in a commit that also edits a manifest."""
    parent = {
        "manifests/things.py": THINGS,
        "things/a.yaml": f"id: a\n{before}\n",
    }
    child = {
        "manifests/things.py": THINGS + "\n# an unrelated edit\n",
        "things/a.yaml": f"id: a\n{after}\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (op,) = compile_and_check(repo, old, new)

    assert op_to_dict(op) == op_to_dict(SetProps("a", {"x": value}, ()))
    assert type(op.set["x"]) is type(value)
