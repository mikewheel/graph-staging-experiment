"""Reserved graph metadata must survive hand-built and serialized operations."""

import pytest

from graphstage.emit import emit_op
from graphstage.errors import EmitError
from graphstage.ops import (
    AddLabel,
    CreateNode,
    RemoveLabel,
    SetProps,
    op_from_dict,
    op_to_dict,
)


@pytest.mark.parametrize(
    "op",
    [
        SetProps("a", {}, ("_key",)),
        SetProps("a", {"_key": "other"}, ()),
        CreateNode("a", frozenset(), {"_key": "other"}),
        AddLabel("a", "_Staged"),
        RemoveLabel("a", "_StagingMeta"),
        CreateNode("a", frozenset({"_Staged"}), {}),
    ],
)
def test_reserved_metadata_is_rejected_on_both_paths(op):
    try:
        emit_op(op)
    except EmitError:
        pass
    else:
        raise AssertionError(f"Emitter accepted reserved metadata in {op!r}")

    try:
        op_from_dict(op_to_dict(op))
    except ValueError:
        pass
    else:
        raise AssertionError(f"Reader accepted reserved metadata in {op!r}")


def test_reserved_names_are_allowed_as_property_values():
    op = SetProps("a", {"name": "_Staged", "value": "_key"}, ())
    assert op_from_dict(op_to_dict(op)) == op
