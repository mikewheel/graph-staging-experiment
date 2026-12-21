"""The ops a changeset is made of (SPEC §4).

Seven state ops, each one elementary change: create or delete a node, add or
remove a label, set and unset properties, create or delete an edge. Three
annotations, which change nothing and have no Cypher: an open obligation, a
warning and an error.

Per key a changeset holds a CreateNode, a DeleteNode, or any of SetProps,
AddLabel and RemoveLabel. Labels have ops of their own because Cypher sets
and removes them with a syntax of their own.

The compiler applies the delete policies: `cascade` becomes explicit
DeleteEdge and DeleteNode ops, and `block` becomes a BLOCKED_DELETE error
that lists the edges holding the node.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from .manifest import RESERVED_LABELS, RESERVED_PROP
from .model import Key, Scalar

# --- state ops ----------------------------------------------------------------


@dataclass(frozen=True)
class CreateNode:
    key: Key
    labels: frozenset[str]
    props: dict[str, Scalar]

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", frozenset(self.labels))
        object.__setattr__(self, "props", dict(self.props))


@dataclass(frozen=True)
class DeleteNode:
    """Deletes exactly one node. Policy expansion happened in compile: the
    incident-edge DeleteEdges travel alongside, or a BLOCKED_DELETE error
    replaced the lot."""

    key: Key


@dataclass(frozen=True)
class SetProps:
    """A change to a node's properties: `set` holds the values to write and
    `unset` the names to remove."""

    key: Key
    set: dict[str, Scalar]
    unset: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "set", dict(self.set))
        object.__setattr__(self, "unset", tuple(self.unset))


@dataclass(frozen=True)
class AddLabel:
    key: Key
    label: str


@dataclass(frozen=True)
class RemoveLabel:
    key: Key
    label: str


@dataclass(frozen=True)
class CreateEdge:
    src_key: Key
    type: str
    dst_key: Key


@dataclass(frozen=True)
class DeleteEdge:
    src_key: Key
    type: str
    dst_key: Key


# --- annotation ops -----------------------------------------------------------


@dataclass(frozen=True)
class PendingEdge:
    """An open obligation: a declared reference under on_missing="defer"
    whose target does not exist. Every plan lists it until the target
    arrives, and it is computed from the properties each time (SPEC §1.2)."""

    src_key: Key
    type: str
    dst_key_ref: str


@dataclass(frozen=True)
class CompileWarning:
    """Loud but non-blocking (fixture B2). Codes: REIDENTIFICATION,
    NO_MANIFESTS, PENDING_BACKLOG."""

    code: str
    subject: str
    detail: str


@dataclass(frozen=True)
class CompileError:
    """Any present -> the plan is unappliable. Codes: DANGLING_REF,
    DUPLICATE_KEY, IDENTITY_CONFLICT, MISSING_IDENTITY_FIELD, BLOCKED_DELETE,
    REIDENTIFICATION_UNSUPPORTED, PARSE_ERROR, MANIFEST_LOAD_ERROR."""

    code: str
    subject: str
    detail: str


StateOp = Union[CreateNode, DeleteNode, SetProps, AddLabel, RemoveLabel, CreateEdge, DeleteEdge]
AnnotationOp = Union[PendingEdge, CompileWarning, CompileError]
Op = Union[StateOp, AnnotationOp]

Changeset = list[Op]  # unordered facts + annotations, straight from compile

STATE_OP_TYPES = (CreateNode, DeleteNode, SetProps, AddLabel, RemoveLabel, CreateEdge, DeleteEdge)


# --- views over a changeset ---------------------------------------------------


def state_ops(cs: Changeset) -> list[StateOp]:
    return [
        op
        for op in cs
        if isinstance(op, STATE_OP_TYPES)
    ]


def pending_edges(cs: Changeset) -> list[PendingEdge]:
    return [
        op
        for op in cs
        if isinstance(op, PendingEdge)
    ]


def compile_warnings(cs: Changeset) -> list[CompileWarning]:
    return [
        op
        for op in cs
        if isinstance(op, CompileWarning)
    ]


def compile_errors(cs: Changeset) -> list[CompileError]:
    return [
        op
        for op in cs
        if isinstance(op, CompileError)
    ]


# --- serialization ------------------------------------------------------------

"""
The wire shape of plan.json. Collections are sorted here, once, so that a
plan always serializes to the same bytes (SPEC §8).
"""


def op_to_dict(op: Op) -> dict:
    match op:
        case CreateNode(key=key, labels=labels, props=props):
            return {"op": "CreateNode", "key": key, "labels": sorted(labels),
                    "props": {k: props[k] for k in sorted(props)}}
        case DeleteNode(key=key):
            return {"op": "DeleteNode", "key": key}
        case SetProps(key=key, set=set_, unset=unset):
            return {"op": "SetProps", "key": key,
                    "set": {k: set_[k] for k in sorted(set_)}, "unset": sorted(unset)}
        case AddLabel(key=key, label=label):
            return {"op": "AddLabel", "key": key, "label": label}
        case RemoveLabel(key=key, label=label):
            return {"op": "RemoveLabel", "key": key, "label": label}
        case CreateEdge(src_key=src, type=type_, dst_key=dst):
            return {"op": "CreateEdge", "src": src, "type": type_, "dst": dst}
        case DeleteEdge(src_key=src, type=type_, dst_key=dst):
            return {"op": "DeleteEdge", "src": src, "type": type_, "dst": dst}
        case PendingEdge(src_key=src, type=type_, dst_key_ref=ref):
            return {"op": "PendingEdge", "src": src, "type": type_, "dst_ref": ref}
        case CompileWarning(code=code, subject=subject, detail=detail):
            return {"op": "CompileWarning", "code": code, "subject": subject, "detail": detail}
        case CompileError(code=code, subject=subject, detail=detail):
            return {"op": "CompileError", "code": code, "subject": subject, "detail": detail}
        case _:
            raise TypeError(f"not an op: {op!r}")


def _is_text(value) -> bool:
    return isinstance(value, str)


def _is_names(value) -> bool:
    return isinstance(value, (list, tuple, set, frozenset)) and all(
        isinstance(name, str)
        for name in value
    )


def _is_props(value) -> bool:
    return isinstance(value, dict) and all(
        isinstance(name, str) and isinstance(scalar, (str, int, float, bool))
        for name, scalar in value.items()
    )


"""
The fields of each op's wire form, each with the check its value must pass
and the words for a value that fails it.
"""
_TEXT = (_is_text, "a string")
_NAMES = (_is_names, "a list of strings")
_PROPS = (_is_props, "an object of strings, numbers and booleans")
_EDGE = {"src": _TEXT, "type": _TEXT, "dst": _TEXT}
_ANNOTATION = {"code": _TEXT, "subject": _TEXT, "detail": _TEXT}

_WIRE_FIELDS = {
    "CreateNode": {"key": _TEXT, "labels": _NAMES, "props": _PROPS},
    "DeleteNode": {"key": _TEXT},
    "SetProps": {"key": _TEXT, "set": _PROPS, "unset": _NAMES},
    "AddLabel": {"key": _TEXT, "label": _TEXT},
    "RemoveLabel": {"key": _TEXT, "label": _TEXT},
    "CreateEdge": _EDGE,
    "DeleteEdge": _EDGE,
    "PendingEdge": {"src": _TEXT, "type": _TEXT, "dst_ref": _TEXT},
    "CompileWarning": _ANNOTATION,
    "CompileError": _ANNOTATION,
}


def check_reserved_names(op: Op) -> None:
    """Protect the compiler's node key and labels (SPEC §1.3)."""
    match op:
        case CreateNode(labels=labels, props=props):
            if RESERVED_PROP in props:
                raise ValueError(f"property {RESERVED_PROP!r} is reserved")
        case SetProps(set=set_, unset=unset):
            if RESERVED_PROP in set_ or RESERVED_PROP in unset:
                raise ValueError(f"property {RESERVED_PROP!r} is reserved")

            return
        case AddLabel(label=label) | RemoveLabel(label=label):
            labels = (label,)
        case _:
            return

    for label in RESERVED_LABELS:
        if label in labels:
            raise ValueError(f"label {label!r} is reserved")


def op_from_dict(d: dict) -> Op:
    """The op that `op_to_dict` wrote as `d`. Raises ValueError for anything
    else, including an unknown op, a missing or mistyped field, or a reserved name.

    A string where a list belongs would otherwise be read letter by letter,
    and a number or a list would reach the database as a key."""
    name = d.get("op") if isinstance(d, dict) else None
    fields = _WIRE_FIELDS.get(name) if isinstance(name, str) else None

    if fields is None:
        raise ValueError(f"unknown op: {_brief(d if name is None else name)}")

    for field, (holds, wanted) in fields.items():
        if field not in d:
            raise ValueError(f"{name} has no {field!r}")

        if not holds(d[field]):
            raise ValueError(f"{name}.{field} must be {wanted}, not {_brief(d[field])}")

    op = _decode_op(name, d)
    check_reserved_names(op)

    return op


def _decode_op(name: str, d: dict) -> Op:
    match name:
        case "CreateNode":
            return CreateNode(d["key"], frozenset(d["labels"]), dict(d["props"]))
        case "DeleteNode":
            return DeleteNode(d["key"])
        case "SetProps":
            return SetProps(d["key"], dict(d["set"]), tuple(d["unset"]))
        case "AddLabel":
            return AddLabel(d["key"], d["label"])
        case "RemoveLabel":
            return RemoveLabel(d["key"], d["label"])
        case "CreateEdge":
            return CreateEdge(d["src"], d["type"], d["dst"])
        case "DeleteEdge":
            return DeleteEdge(d["src"], d["type"], d["dst"])
        case "PendingEdge":
            return PendingEdge(d["src"], d["type"], d["dst_ref"])
        case "CompileWarning":
            return CompileWarning(d["code"], d["subject"], d["detail"])
        case _:
            return CompileError(d["code"], d["subject"], d["detail"])


def _brief(value) -> str:
    """A value as an error message shows it, cut to a readable length."""
    text = repr(value)

    return text if len(text) <= 60 else text[:57] + "..."
