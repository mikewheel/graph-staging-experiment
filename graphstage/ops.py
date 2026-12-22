"""The ops a changeset is made of (SPEC §4).

Seven state ops, each one elementary change: create or delete a node, add or
remove a label, set and unset properties, create or delete an edge. Three
annotations, which change nothing and have no Cypher: an open obligation, a
warning and an error.

Per key the compiler gives a CreateNode, a DeleteNode, or one SetProps and
any number of AddLabel and RemoveLabel, and per edge a CreateEdge or a
DeleteEdge. `changeset_problem` finds the ops of a caller's changeset that
the five phases of SPEC §5 would run in an order of their own. Labels have ops
of their own because Cypher sets and removes them with a syntax of their own.

The compiler applies the delete policies: a delete they allow becomes
DeleteEdge and DeleteNode ops, and one that `block` refuses becomes a
BLOCKED_DELETE error that lists the edges holding the node.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from .errors import PlanFormatError
from .manifest import RESERVED_LABELS, RESERVED_PROP, scalar_problem
from .model import Edge, Key, Value, own_props, several_names
from .text import is_name, is_quotable, is_unicode, shown, visible

# --- state ops ----------------------------------------------------------------


@dataclass(frozen=True)
class CreateNode:
    key: Key
    labels: frozenset[str]
    props: dict[str, Value]

    def __post_init__(self) -> None:
        labels = several_names(self.labels, "CreateNode.labels")
        object.__setattr__(self, "labels", frozenset(labels))
        object.__setattr__(self, "props", own_props(self.props))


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
    set: dict[str, Value]
    unset: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "set", own_props(self.set))
        object.__setattr__(self, "unset", tuple(several_names(self.unset, "SetProps.unset")))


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
ANNOTATION_OP_TYPES = (PendingEdge, CompileWarning, CompileError)


# --- views over a changeset ---------------------------------------------------


def state_ops(cs: Changeset) -> list[StateOp]:
    """The changeset's state ops. Raises TypeError for an item that is no op,
    such as the dict that plan.json holds for one: an apply that passed over
    it would move the ledger without the change."""
    found = []

    for op in cs:
        if isinstance(op, STATE_OP_TYPES):
            found.append(op)
        elif not isinstance(op, ANNOTATION_OP_TYPES):
            raise TypeError(f"not an op: {shown(op)}")

    return found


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


def _fields(op: Op) -> dict:
    """An op's name and its fields, under the names they have on the wire."""
    match op:
        case CreateNode(key=key, labels=labels, props=props):
            return {"op": "CreateNode", "key": key, "labels": labels, "props": props}
        case DeleteNode(key=key):
            return {"op": "DeleteNode", "key": key}
        case SetProps(key=key, set=set_, unset=unset):
            return {"op": "SetProps", "key": key, "set": set_, "unset": unset}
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
            raise TypeError(f"not an op: {shown(op)}")


def op_to_dict(op: Op) -> dict:
    """An op as plan.json holds it, with its names sorted, so they have to be
    strings. The rest of SPEC §4 is checked by `op_problem`."""
    return {
        name: _in_order(value)
        for name, value in _fields(op).items()
    }


def _in_order(value):
    if isinstance(value, dict):
        return {
            name: value[name]
            for name in sorted(value)
        }

    return sorted(value) if isinstance(value, (tuple, frozenset)) else value


# --- what an op may hold (SPEC §4) --------------------------------------------

"""
One check per kind of field. Each returns None, or what is wrong with a value
as the rest of a sentence that starts with the field's name. A collection can
be the one an op holds or the list JSON gives for it.
"""


def _text(value) -> str | None:
    return None if isinstance(value, str) else f" must be a string, not {shown(value)}"


def _key(value) -> str | None:
    if isinstance(value, str) and not is_unicode(value):
        return f" {value!r} holds an unpaired surrogate, which is not valid Unicode"

    return _text(value)


def _cypher_name(value) -> str | None:
    """A label or a relationship type, which `emit_op` writes into the query
    text."""
    if isinstance(value, str) and not is_quotable(value):
        return f" {value!r} cannot be written into Cypher text"

    return _text(value)


def _label(value) -> str | None:
    if isinstance(value, str) and value in RESERVED_LABELS:
        return f" {value!r} is reserved for graphstage"

    return _cypher_name(value)


def _prop_name(value) -> str | None:
    if not isinstance(value, str):
        return _text(value)

    if value == RESERVED_PROP:
        return f" {value!r} is reserved for graphstage"

    return None if is_name(value) else f" {value!r} cannot be stored as a property name"


def _list_of(check):
    """The check of a field that holds names, each of which passes `check`."""

    def names(value) -> str | None:
        if not isinstance(value, (list, tuple, set, frozenset)) or not all(
            isinstance(name, str)
            for name in value
        ):
            return f" must be a list of strings, not {shown(value)}"

        return next(filter(None, map(check, sorted(value))), None)

    return names


def _props(value) -> str | None:
    if not isinstance(value, dict):
        return f" must be an object of property values, not {shown(value)}"

    for name, content in value.items():
        problem = _prop_name(name)

        if problem is not None:
            return f": the name{problem}"

        problem = _prop_value(content)

        if problem is not None:
            return f"[{name!r}]{problem}"

    return None


# A boolean is an int to Python, so it is looked for first.
_SCALAR_TYPES = (bool, int, float, str)


def _scalar_type(value) -> type | None:
    return next(
        (
            scalar
            for scalar in _SCALAR_TYPES
            if isinstance(value, scalar)
        ),
        None,
    )


def _type_name(value) -> str:
    """`int`, or `numpy.bool` for a type that is not built in."""
    kind = type(value)

    return kind.__name__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__name__}"


def _prop_value(value) -> str | None:
    """Neo4j stores a list whose elements share one type. It refuses other
    lists, except that it turns the integer of `[1, 2.0]` into a float."""
    elements = value if isinstance(value, (list, tuple)) else [value]
    types = {
        _scalar_type(element)
        for element in elements
    }

    if elements is not value and None in types:
        return (
            f" is of type {_type_name(value)}; a value must be a string, a number, "
            "a boolean or a list of one of these"
        )

    if None in types or len(types) > 1:
        held = sorted(
            {
                _type_name(element)
                for element in elements
            }
        )

        return (
            f" is a list of {' and '.join(held)} values; a list must hold str, int, float "
            "or bool values, all of one type"
        )

    problem = next(filter(None, map(scalar_problem, elements)), None)

    return None if problem is None else f": {problem}"


_EDGE = {"src": _key, "type": _cypher_name, "dst": _key}
_ANNOTATION = {"code": _text, "subject": _text, "detail": _text}

_WIRE_FIELDS = {
    "CreateNode": {"key": _key, "labels": _list_of(_label), "props": _props},
    "DeleteNode": {"key": _key},
    "SetProps": {"key": _key, "set": _props, "unset": _list_of(_prop_name)},
    "AddLabel": {"key": _key, "label": _label},
    "RemoveLabel": {"key": _key, "label": _label},
    "CreateEdge": _EDGE,
    "DeleteEdge": _EDGE,
    "PendingEdge": {"src": _text, "type": _text, "dst_ref": _text},
    "CompileWarning": _ANNOTATION,
    "CompileError": _ANNOTATION,
}


def op_problem(op: Op) -> str | None:
    """Why an op has no place in a plan, or None: a field of the wrong type, a
    reserved name, or a property value that SPEC §4 rules out. The compiler
    produces no op with such a problem."""
    return _problem(_fields(op))


def _problem(d: dict) -> str | None:
    name = d["op"]

    for field, check in _WIRE_FIELDS[name].items():
        problem = check(d[field])

        if problem is not None:
            key = d.get("key")
            whose = f" (key {shown(key)})" if field != "key" and isinstance(key, str) else ""

            return f"{name}.{field}{problem}{whose}"

    return None


# --- what the ops of a changeset may be together (SPEC §4) --------------------

"""
The ops of a changeset run in the five phases of SPEC §5, whatever order the
list has. `changeset_problem` refuses two ops that the phases would run in
another order than a list can mean, and the compiler gives no such pair.
"""

_NODE_OPS = (CreateNode, DeleteNode, SetProps, AddLabel, RemoveLabel)
_EDGE_OPS = (CreateEdge, DeleteEdge)

# The node op that rules out an edge op on the same node.
_NODE_AGAINST = {"CreateEdge": "DeleteNode", "DeleteEdge": "CreateNode"}


def changeset_problem(cs: Changeset) -> str | None:
    """Why the state ops of a changeset do not go together, or None. The
    message names the key, the property, the label or the edge, and the two
    ops. It takes ops that have passed `op_problem`, and the compiler
    produces no changeset with such a problem. Refused are:

    - a CreateNode and a DeleteNode of one key, which create the node and
      then delete it;
    - an AddLabel and a RemoveLabel of one label on one key, and a CreateEdge
      and a DeleteEdge of one edge, which add and then remove it;
    - the same kind of op twice for one of these. Of two CreateNode, the
      later in the phase would give the properties;
    - two SetProps of one key that name the same property, which the later
      in the phase would decide;
    - a CreateEdge on a node that a DeleteNode deletes, and a DeleteEdge on a
      node that a CreateNode creates.

    A CreateNode or a DeleteNode passes beside a SetProps, an AddLabel or a
    RemoveLabel of its key: the phases update a node after they create it and
    before they delete it. Two SetProps of one key pass when no property is
    named in both.

    Each op and each property name is looked up in a dict or a set, so the
    time grows in step with their number."""
    cs = list(cs)  # it is read twice
    whole: dict[Key, str] = {}  # the CreateNode or DeleteNode of a key
    props: dict[Key, set[str]] = {}  # the property names in the SetProps of a key
    labels: dict[tuple[Key, str], str] = {}

    for op in cs:
        name = _kind(op, _NODE_OPS)

        if name is None:
            continue

        if name == "SetProps":
            named = props.setdefault(op.key, set())
            both = [
                prop
                for prop in (*op.set, *op.unset)
                if prop in named
            ]

            if both:
                where = f"the property {shown(min(both))} of the key {shown(op.key)}"

                return _clash(name, name, where)

            named.update(op.set, op.unset)

            continue

        if name in ("CreateNode", "DeleteNode"):
            seen, subject, where = whole, op.key, f"the key {shown(op.key)}"
        else:
            seen, subject = labels, (op.key, op.label)
            where = f"the label {shown(op.label)} of the key {shown(op.key)}"

        if subject in seen:
            return _clash(seen[subject], name, where)

        seen[subject] = name

    edges: dict[Edge, str] = {}

    for op in cs:
        name = _kind(op, _EDGE_OPS)

        if name is None:
            continue

        edge = (op.src_key, op.type, op.dst_key)

        if edge in edges:
            return _clash(edges[edge], name, f"the edge {_shown_edge(edge)}")

        edges[edge] = name

        for key in (op.src_key, op.dst_key):
            if whole.get(key) == _NODE_AGAINST[name]:
                return (
                    f"the changeset holds {name} for the edge {_shown_edge(edge)} and "
                    f"{whole[key]} for its node {shown(key)}, which SPEC §4 rules out"
                )

    return None


def _kind(op, kinds: tuple[type, ...]) -> str | None:
    """The name of the op type among `kinds` that `op` is of, or None."""
    for kind in kinds:
        if isinstance(op, kind):
            return kind.__name__

    return None


def _shown_edge(edge: Edge) -> str:
    src, rel, dst = edge

    return f"({shown(src)})-[{visible(rel)}]->({shown(dst)})"


def _clash(first: str, second: str, subject: str) -> str:
    """The message for two ops on one subject. It is the same for either
    order of the two in the list."""
    pair = f"two {first} ops" if first == second else " and ".join(sorted((first, second)))

    return f"the changeset holds {pair} for {subject}, which SPEC §4 rules out"


def op_from_dict(d: dict) -> Op:
    """The op that `op_to_dict` wrote as `d`. Raises PlanFormatError, which is
    a ValueError, for anything else: an unknown op name, a missing field, or a
    field that `op_problem` finds fault with. A field the op does not have is
    ignored.

    A string where a list belongs would otherwise be read letter by letter,
    and a number or a list would reach the database as a key."""
    name = d.get("op") if isinstance(d, dict) else None
    fields = _WIRE_FIELDS.get(name) if isinstance(name, str) else None

    if fields is None:
        raise PlanFormatError(f"unknown op: {shown(d if name is None else name)}")

    for field in fields:
        if field not in d:
            raise PlanFormatError(f"{name} has no {field!r}")

    problem = _problem(d)

    if problem is not None:
        raise PlanFormatError(problem)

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
