"""The ops a plan is made of.

Eight state ops, each one change to the graph: create or delete a node, set and
unset its properties, add or remove a label, and create, change or delete a
relationship. Three annotations change nothing: a reference that waits for a
node, a warning and an error.

`diff` gives the ops between two graphs and `apply_ops` applies them, so
`apply_ops(old, diff(old, new)) == new`. The ops of a plan run in the five
phases of `order.py`, whatever order they are listed in, and `ops_problem`
finds the ones that do not go together.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from .errors import OpError, PlanFormatError
from .model import (
    KEY_PROP,
    RESERVED_LABELS,
    STAGED_MARK,
    Edge,
    Key,
    NodeRecord,
    Snapshot,
    frozen_props,
    several_names,
)
from .text import is_name, is_unicode, printable, shown, visible
from .values import (
    Value,
    same_props,
    same_value,
    value_from_json,
    value_problem,
    value_to_json,
)

# --- state ops ----------------------------------------------------------------


class _WithProps:
    """Equality for an op that holds properties. Values are compared with
    their types, so an op that sets `1` differs from one that sets `true`."""

    __hash__ = None

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented

        theirs = vars(other)

        return all(
            same_props(value, theirs[name]) if isinstance(value, Mapping) else value == theirs[name]
            for name, value in vars(self).items()
        )


@dataclass(frozen=True, eq=False)
class CreateNode(_WithProps):
    key: Key
    labels: frozenset[str]
    props: Mapping[str, Value]

    def __post_init__(self) -> None:
        labels = several_names(self.labels, "CreateNode.labels")
        object.__setattr__(self, "labels", frozenset(labels))
        object.__setattr__(self, "props", frozen_props(self.props))


@dataclass(frozen=True)
class DeleteNode:
    """Deletes one node. The plan has a DeleteEdge for each relationship that
    the graph holds at it. `labels` are those of the node, and tell a reader of
    the plan what goes."""

    key: Key
    labels: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        labels = several_names(self.labels, "DeleteNode.labels")
        object.__setattr__(self, "labels", frozenset(labels))


@dataclass(frozen=True, eq=False)
class SetProps(_WithProps):
    """Changes the properties of a node: `set` holds the values to write, and
    `unset` the names to remove."""

    key: Key
    set: Mapping[str, Value] = field(default_factory=dict)
    unset: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _freeze_changes(self)


@dataclass(frozen=True)
class AddLabel:
    key: Key
    label: str


@dataclass(frozen=True)
class RemoveLabel:
    key: Key
    label: str


@dataclass(frozen=True, eq=False)
class CreateEdge(_WithProps):
    src: Key
    type: str
    dst: Key
    props: Mapping[str, Value] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "props", frozen_props(self.props))


@dataclass(frozen=True, eq=False)
class SetEdgeProps(_WithProps):
    """Changes the properties of a relationship, as SetProps does those of a
    node."""

    src: Key
    type: str
    dst: Key
    set: Mapping[str, Value] = field(default_factory=dict)
    unset: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _freeze_changes(self)


@dataclass(frozen=True)
class DeleteEdge:
    src: Key
    type: str
    dst: Key


def _freeze_changes(op: SetProps | SetEdgeProps) -> None:
    unset = several_names(op.unset, f"{type(op).__name__}.unset")
    object.__setattr__(op, "set", frozen_props(op.set))
    object.__setattr__(op, "unset", tuple(sorted(unset)))


StateOp = (
    CreateNode
    | DeleteNode
    | SetProps
    | AddLabel
    | RemoveLabel
    | CreateEdge
    | SetEdgeProps
    | DeleteEdge
)

# --- annotations --------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class PendingEdge(_WithProps):
    """A relationship that a source states and that waits, under
    `on_missing="defer"`, for the record at one of its ends. Every plan lists
    it until a commit brings the record.

    `missing` says which end waits, "src" or "dst". That end is what the
    reference holds, a key or a path, and the other end is the key of the
    source. `reason` is "no_source" when no record has that key or path, and
    "gate" when the node of the record lacks the labels that the rule asks
    for, which `gate` then names, such as "Refuge or Reserve". `places` holds the path and the place of each statement that
    gives the relationship."""

    src: str
    type: str
    dst: str
    missing: str
    reason: str
    props: Mapping[str, Value] = field(default_factory=dict)
    places: tuple[tuple[str, str], ...] = ()
    gate: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "props", frozen_props(self.props))
        object.__setattr__(self, "places", _own_places(self.places))


@dataclass(frozen=True)
class _Entry:
    """What a warning and an error hold.

    `subject` and `detail` are the two halves of the printed line. `file`,
    `place`, `key` and `rule` say as data where the problem is and which rule
    found it, and `side` which commit of a plan it belongs to. A mistake that
    was found `count` times is one entry, whose `places` are the first of them
    as pairs of a path and a place."""

    code: str
    subject: str
    detail: str
    file: str = field(default="", kw_only=True)
    place: str = field(default="", kw_only=True)
    key: Key | None = field(default=None, kw_only=True)
    side: str | None = field(default=None, kw_only=True)
    rule: str | None = field(default=None, kw_only=True)
    count: int = field(default=1, kw_only=True)
    places: tuple[tuple[str, str], ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        """A file name that is no Unicode reaches these texts, and a plan file
        cannot hold it."""
        for name in ("code", "subject", "detail", "file", "place", "key", "side", "rule"):
            value = getattr(self, name)

            if isinstance(value, str):
                object.__setattr__(self, name, printable(value))

        object.__setattr__(self, "places", _own_places(self.places))


@dataclass(frozen=True)
class CompileWarning(_Entry):
    """Something to look at in a commit that compiles."""


@dataclass(frozen=True)
class CompileError(_Entry):
    """A mistake in a commit. A plan with an error has no ops."""


def _own_places(
    places: Iterable[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    return tuple(
        (printable(path), printable(place))
        for path, place in places
    )


Op = StateOp | PendingEdge | CompileWarning | CompileError

# --- what an op may hold ------------------------------------------------------

"""
One check for each kind of field. Each returns None, or what is wrong with a
value as the rest of a sentence that starts with the field's name. A collection
can be the one an op holds or the list that JSON gives for it.
"""

Check = Callable[[object], str | None]


def _text(value: object) -> str | None:
    return None if isinstance(value, str) else f" must be text, not {shown(value)}"


def _text_or_nothing(value: object) -> str | None:
    return None if value is None else _text(value)


def _key(value: object) -> str | None:
    if isinstance(value, str) and not is_unicode(value):
        return f" {shown(value)} holds half of a surrogate pair, which is no valid text"

    return _text(value)


def _type(value: object) -> str | None:
    """A relationship type. A plan from the graph can name one that another
    program gave, which holds any character that Neo4j takes."""
    if isinstance(value, str) and not is_name(value):
        return f" {shown(value)} is no name that the database takes"

    return _text(value)


def _label(value: object) -> str | None:
    if isinstance(value, str) and value in RESERVED_LABELS:
        return f" {value!r} is reserved for graphstage"

    return _type(value)


def _prop_name(reserved: str) -> Check:
    def check(value: object) -> str | None:
        if not isinstance(value, str):
            return _text(value)

        if value == reserved:
            return f" {value!r} is reserved for graphstage"

        return None if is_name(value) else f" {shown(value)} cannot be the name of a property"

    return check


def _several(check: Check) -> Check:
    """The check of a field that holds names, each of which passes `check`."""

    def names(value: object) -> str | None:
        if not isinstance(value, (list, tuple, frozenset)) or not all(
            isinstance(name, str)
            for name in value
        ):
            return f" must be a list of names, not {shown(value)}"

        return next(filter(None, map(check, sorted(value))), None)

    return names


def _props(reserved: str) -> Check:
    check_name = _prop_name(reserved)

    def props(value: object) -> str | None:
        if not isinstance(value, Mapping):
            return f" must be an object of property values, not {shown(value)}"

        for name, content in value.items():
            problem = check_name(name)

            if problem is not None:
                return f": the name{problem}"

            problem = value_problem(content)

            if problem is not None:
                return f"[{shown(name)}] {problem}"

        return None

    return props


def _one_of(*allowed: str) -> Check:
    def check(value: object) -> str | None:
        return None if value in allowed else f" must be {' or '.join(map(repr, allowed))}, not {shown(value)}"

    return check


def _count(value: object) -> str | None:
    if type(value) is int and value > 0:
        return None

    return f" must be a whole number above 0, not {shown(value)}"


def _places(value: object) -> str | None:
    pairs = isinstance(value, (list, tuple)) and all(
        isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(part, str) for part in pair)
        for pair in value
    )

    return None if pairs else f" must be a list of pairs of a path and a place, not {shown(value)}"


_ENDS: dict[str, Check] = {"src": _key, "type": _type, "dst": _key}
_ENTRY: dict[str, Check] = {
    "code": _text,
    "subject": _text,
    "detail": _text,
    "file": _text,
    "place": _text,
    "key": _text_or_nothing,
    "side": _text_or_nothing,
    "rule": _text_or_nothing,
    "count": _count,
    "places": _places,
}
_FIELDS: dict[type, dict[str, Check]] = {
    CreateNode: {"key": _key, "labels": _several(_label), "props": _props(KEY_PROP)},
    DeleteNode: {"key": _key, "labels": _several(_text)},  # other programs can have added some of the labels
    SetProps: {"key": _key, "set": _props(KEY_PROP), "unset": _several(_prop_name(KEY_PROP))},
    AddLabel: {"key": _key, "label": _label},
    RemoveLabel: {"key": _key, "label": _label},
    CreateEdge: {**_ENDS, "props": _props(STAGED_MARK)},
    SetEdgeProps: {
        **_ENDS,
        "set": _props(STAGED_MARK),
        "unset": _several(_prop_name(STAGED_MARK)),
    },
    DeleteEdge: _ENDS,
    PendingEdge: {
        **_ENDS,
        "missing": _one_of("src", "dst"),
        "reason": _one_of("no_source", "gate"),
        "props": _props(STAGED_MARK),
        "places": _places,
        "gate": _text,
    },
    CompileWarning: _ENTRY,
    CompileError: _ENTRY,
}
_KINDS = {
    kind.__name__: kind
    for kind in _FIELDS
}
_ANNOTATIONS = (PendingEdge, CompileWarning, CompileError)


def op_problem(op: Op) -> str | None:
    """Why an op has no place in a plan, or None: a field of the wrong type, a
    name that is reserved or that the database cannot take, or a value that no
    property can hold. The compiler makes no such op. Raises TypeError for an
    object that is no op."""
    if type(op) not in _FIELDS:
        raise TypeError(f"not an op: {shown(op)}")

    return _problem(type(op), vars(op))


def _problem(kind: type, fields: Mapping[str, object]) -> str | None:
    for name, check in _FIELDS[kind].items():
        problem = check(fields[name])

        if problem is not None:
            return f"{kind.__name__}.{name}{problem}{_whose(name, fields)}"

    both = sorted(set(fields.get("set", ())) & set(fields.get("unset", ())))

    if both:
        return f"{kind.__name__} both sets and unsets {shown(both[0])}{_whose('set', fields)}"

    if kind is PendingEdge and (fields["reason"] == "gate") != (fields["gate"] != ""):
        return (
            "PendingEdge.gate names the labels that a node lacks, so it goes with the reason 'gate' "
            f"and with no other{_whose('gate', fields)}"
        )

    return None


def _whose(name: str, fields: Mapping[str, object]) -> str:
    """The node or the relationship that a field belongs to, for a message
    about another field than the one that names it."""
    if name in ("key", *_ENDS):
        return ""

    if isinstance(fields.get("key"), str):
        return f" (key {shown(fields['key'])})"

    return f" (relationship {_shown_edge(*map(fields.get, _ENDS))})" if "src" in fields else ""


def _shown_edge(src: Key, rel: str, dst: Key) -> str:
    return f"({shown(src)})-[{visible(rel)}]->({shown(dst)})"


# --- which ops go together ----------------------------------------------------

_WHOLE = (CreateNode, DeleteNode)
_EDGE_OPS = (CreateEdge, SetEdgeProps, DeleteEdge)

# The edge ops that the CreateNode or the DeleteNode of one of their ends rules out.
_RULED_OUT = {CreateNode: (SetEdgeProps, DeleteEdge), DeleteNode: (CreateEdge, SetEdgeProps)}


def ops_problem(ops: Iterable[StateOp]) -> str | None:
    """Why the ops cannot be one plan, or None. The first op with an
    `op_problem` is named, and then the first two ops that do not go together:

    - a CreateNode or a DeleteNode, and any other node op on its key;
    - two SetProps of one key, and two ops on one label of a key;
    - two ops on one relationship;
    - an edge op at a node that a CreateNode creates or a DeleteNode deletes,
      apart from the CreateEdge of a created node and the DeleteEdge of a
      deleted one.

    Raises TypeError for an item that is no state op."""
    ops = list(ops)
    seen: dict[tuple, StateOp] = {}

    for op in ops:
        if isinstance(op, _ANNOTATIONS):
            raise TypeError(f"not a state op: {shown(op)}")

        problem = op_problem(op)

        if problem is not None:
            return problem

        slot = _slot(op)

        if slot in seen:
            return _clash(seen[slot], op, _subject(op))

        seen[slot] = op

    for op in ops:
        for other in _whole_ops_beside(op, seen):
            if not isinstance(op, _EDGE_OPS):
                return _clash(other, op, f"the key {shown(op.key)}")

            if isinstance(op, _RULED_OUT[type(other)]):
                return (
                    f"one plan cannot hold {_name(op)} for {_subject(op)} and {_name(other)} "
                    f"for its node {shown(other.key)}"
                )

    return None


def _slot(op: StateOp) -> tuple:
    """What a plan has one op for."""
    if isinstance(op, _EDGE_OPS):
        return ("edge", op.src, op.type, op.dst)

    if isinstance(op, (AddLabel, RemoveLabel)):
        return ("label", op.key, op.label)

    return ("node" if isinstance(op, _WHOLE) else "props", op.key)


def _whole_ops_beside(
    op: StateOp,
    seen: Mapping[tuple, StateOp],
) -> list[CreateNode | DeleteNode]:
    if isinstance(op, _WHOLE):
        return []

    keys = (op.src, op.dst) if isinstance(op, _EDGE_OPS) else (op.key,)

    return [
        seen["node", key]
        for key in keys
        if ("node", key) in seen
    ]


def _subject(op: StateOp) -> str:
    if isinstance(op, _EDGE_OPS):
        return f"the relationship {_shown_edge(op.src, op.type, op.dst)}"

    if isinstance(op, (AddLabel, RemoveLabel)):
        return f"the label {shown(op.label)} of the key {shown(op.key)}"

    return f"the key {shown(op.key)}"


def _name(op: Op) -> str:
    return type(op).__name__


def _clash(first: StateOp, second: StateOp, subject: str) -> str:
    """The message for two ops on one subject, the same for either order of
    the two."""
    names = sorted((_name(first), _name(second)))
    pair = f"two {names[0]} ops" if names[0] == names[1] else " and ".join(names)

    return f"one plan cannot hold {pair} for {subject}"


# --- the JSON form ------------------------------------------------------------


def op_to_dict(op: Op) -> dict:
    """An op as a plan file holds it: the name of its type under `op`, then its
    fields in name order."""
    if type(op) not in _FIELDS:
        raise TypeError(f"not an op: {shown(op)}")

    return {
        "op": _name(op),
        **{
            name: _to_json(getattr(op, name))
            for name in sorted(_FIELDS[type(op)])
        },
    }


def _to_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            name: value_to_json(content)
            for name, content in value.items()
        }

    if isinstance(value, frozenset):
        return sorted(value)

    if isinstance(value, tuple):
        return [
            list(item) if isinstance(item, tuple) else item
            for item in value
        ]

    return value


def op_from_dict(d: object) -> Op:
    """The op that `op_to_dict` wrote as `d`. Raises PlanFormatError for an op
    that is unknown, lacks a field or has one too many, and OpError for a field
    that `op_problem` finds fault with."""
    name = d.get("op") if isinstance(d, dict) else None
    kind = _KINDS.get(name) if isinstance(name, str) else None

    if kind is None:
        raise PlanFormatError(f"unknown op: {shown(d if name is None else name)}")

    checks = _FIELDS[kind]

    for field_name in checks:
        if field_name not in d:
            raise PlanFormatError(f"{name} has no {field_name!r}")

    unknown = sorted(d.keys() - checks.keys() - {"op"})

    if unknown:
        raise PlanFormatError(f"{name} has the unknown name {shown(unknown[0])}")

    fields = {
        field_name: _from_json(d[field_name], f"{name}.{field_name}")
        for field_name in checks
    }
    problem = _problem(kind, fields)

    if problem is not None:
        raise OpError(problem)

    return kind(**fields)


def _from_json(value: object, where: str) -> object:
    """A field as JSON holds it, with the values of a property map read. The
    field itself is for `_problem` to check."""
    if not isinstance(value, dict):
        return value

    props = {}

    for name, content in value.items():
        try:
            props[name] = value_from_json(content)
        except ValueError as exc:
            raise OpError(f"{where}[{shown(name)}]: {exc}") from exc

    return props


# --- ops and graphs -----------------------------------------------------------


def diff(old: Snapshot, new: Snapshot) -> tuple[StateOp, ...]:
    """The ops that turn the graph `old` into `new`, in the order in which a
    plan runs them. Values are compared with their types, so a change from
    `true` to `1` is a write."""
    old_nodes, new_nodes = old.nodes, new.nodes
    old_edges, new_edges = old.edges, new.edges
    ops: list[StateOp] = [
        CreateNode(key, new_nodes[key].labels, new_nodes[key].props)
        for key in sorted(new_nodes.keys() - old_nodes.keys())
    ]

    # Most of two commits is shared, and what they share is one object.
    other_nodes = [
        key
        for key in new_nodes.keys() & old_nodes.keys()
        if new_nodes[key] is not old_nodes[key]
    ]
    other_edges = [
        edge
        for edge, props in new_edges.items()
        if props is not old_edges.get(edge)
    ]

    for key in sorted(other_nodes):
        ops.extend(_node_changes(key, old_nodes[key], new_nodes[key]))

    for edge in sorted(other_edges):
        if edge not in old_edges:
            ops.append(CreateEdge(*edge, new_edges[edge]))
        elif not same_props(old_edges[edge], new_edges[edge]):
            ops.append(SetEdgeProps(*edge, *_changes(old_edges[edge], new_edges[edge])))

    ops.extend(
        DeleteEdge(*edge)
        for edge in sorted(old_edges.keys() - new_edges.keys())
    )
    ops.extend(
        DeleteNode(key, old_nodes[key].labels)
        for key in sorted(old_nodes.keys() - new_nodes.keys())
    )

    return tuple(ops)


def _node_changes(key: Key, old: NodeRecord, new: NodeRecord) -> list[StateOp]:
    ops: list[StateOp] = []

    if not same_props(old.props, new.props):
        ops.append(SetProps(key, *_changes(old.props, new.props)))

    ops.extend(
        AddLabel(key, label)
        for label in sorted(new.labels - old.labels)
    )
    ops.extend(
        RemoveLabel(key, label)
        for label in sorted(old.labels - new.labels)
    )

    return ops


def _changes(
    old: Mapping[str, Value],
    new: Mapping[str, Value],
) -> tuple[dict[str, Value], tuple[str, ...]]:
    """The values to set and the names to unset."""
    changed = {
        name: value
        for name, value in new.items()
        if name not in old or not same_value(old[name], value)
    }

    return changed, tuple(old.keys() - new.keys())


def apply_ops(snapshot: Snapshot, ops: Iterable[StateOp]) -> Snapshot:
    """The graph after the ops of one plan, in any order. Raises OpError for
    ops that cannot be one plan, and for an op that does not fit the graph: one
    that creates what is there, changes or deletes what is not, or leaves a
    relationship without one of its nodes."""
    ops = list(ops)
    problem = ops_problem(ops)

    if problem is not None:
        raise OpError(problem)

    nodes = dict(snapshot.nodes)
    edges: dict[Edge, Mapping[str, Value]] = dict(snapshot.edges)

    for op in ops:
        if isinstance(op, _EDGE_OPS):
            _apply_edge_op(edges, op)
        else:
            _apply_node_op(nodes, op)

    try:
        return Snapshot(nodes, edges)
    except ValueError as exc:
        raise OpError(f"the ops do not fit the graph: {exc}") from exc


def _apply_node_op(nodes: dict[Key, NodeRecord], op: StateOp) -> None:
    record = nodes.get(op.key)

    if isinstance(op, CreateNode):
        _require(record is None, op, "the graph has the node already")
        nodes[op.key] = NodeRecord(op.labels, op.props)

        return

    _require(record is not None, op, "the graph has no such node")

    match op:
        case DeleteNode():
            del nodes[op.key]
        case SetProps():
            nodes[op.key] = NodeRecord(record.labels, _changed(record.props, op))
        case AddLabel(label=label):
            _require(label not in record.labels, op, "the node has the label already")
            nodes[op.key] = NodeRecord(record.labels | {label}, record.props)
        case RemoveLabel(label=label):
            _require(label in record.labels, op, "the node lacks the label")
            nodes[op.key] = NodeRecord(record.labels - {label}, record.props)


def _apply_edge_op(
    edges: dict[Edge, Mapping[str, Value]],
    op: StateOp,
) -> None:
    edge = (op.src, op.type, op.dst)

    if isinstance(op, CreateEdge):
        _require(edge not in edges, op, "the graph has the relationship already")
        edges[edge] = op.props

        return

    _require(edge in edges, op, "the graph has no such relationship")

    if isinstance(op, SetEdgeProps):
        edges[edge] = _changed(edges[edge], op)
    else:
        del edges[edge]


def _changed(
    props: Mapping[str, Value],
    op: SetProps | SetEdgeProps,
) -> dict[str, Value]:
    absent = [
        name
        for name in op.unset
        if name not in props
    ]
    _require(not absent, op, f"there is no property {', '.join(map(shown, absent))} to unset")

    return {
        name: value
        for name, value in {**props, **op.set}.items()
        if name not in op.unset
    }


def _require(holds: bool, op: StateOp, otherwise: str) -> None:
    if not holds:
        raise OpError(f"{_name(op)} for {_subject(op)} does not fit the graph: {otherwise}")
