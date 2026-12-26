"""A plan: the ops that lead from one graph to another, with everything that a
reader of the change has to know. A plan can be written to a file and applied
later, by a process that runs no manifest.

The file is one JSON document with a line for each op, reference, warning and
error. The same plan gives the same bytes on every run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property

from .errors import GraphStageError, OpError, PlanFormatError
from .model import Key, frozen_props
from .ops import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    Op,
    PendingEdge,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    StateOp,
    op_from_dict,
    op_problem,
    op_to_dict,
    ops_problem,
)
from .order import in_order, phase_of
from .text import arrow, printable, shown, visible, visible_block
from .values import value_from_json, value_problem, value_to_json

PLAN_FORMAT = 2
FOREIGN_RELATIONSHIPS = ("fail", "detach")

# The kinds of name that a plan can bring into a graph, and what carries each.
NAME_KINDS = {
    "label": "node(s)",
    "relationship type": "relationship(s)",
    "property": "node(s)",
    "relationship property": "relationship(s)",
}


def is_commit_id(value: object) -> bool:
    """Whether a value is the full id of a commit or of a tree."""
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) is not None


@dataclass(frozen=True)
class Side:
    """One end of a plan: the commit, its tree, and the rules and the version
    of the compiler that gave its graph. `commit` is None for a tree that no
    commit names."""

    commit: str | None
    tree: str | None
    rules: str | None
    compile_version: int | None

    def __post_init__(self) -> None:
        for name in ("commit", "tree"):
            value = getattr(self, name)

            if value is not None and not is_commit_id(value):
                kind = "" if isinstance(value, str) else f" of the type {type(value).__name__}"

                raise ValueError(f"{name!r} must be a full object id of git, not {shown(value)}{kind}")

        if self.rules is not None and not isinstance(self.rules, str):
            raise ValueError(f"'rules' must be text, not {shown(self.rules)}")

        version = self.compile_version

        if version is not None and (type(version) is not int or value_problem(version)):
            raise ValueError(f"'compile_version' must be a whole number of at most 64 bits, not {shown(version)}")


@dataclass(frozen=True)
class Plan:
    """The change to the graph of the commit `target`.

    `source` is the side that the plan starts from. It is None for a plan from
    nothing, and for one from the graph as it was read from the database, which
    has in `ledger` the ledger as it was read.

    `names` holds what the target has and the source lacks, as
    `(kind, name, count)` with a kind of `NAME_KINDS`, and `unused` the
    declared rules that gave nothing.

    `strays` holds what a plan from the graph removes first, because no op can
    name it, as pairs of the element id and a line about it.

    A plan sorts its ops into the order in which they run, and its other lists
    too. It raises OpError for ops that cannot be one plan."""

    source: Side | None
    target: Side
    foreign_relationships: str
    ops: tuple[StateOp, ...] = ()
    pending: tuple[PendingEdge, ...] = ()
    warnings: tuple[CompileWarning, ...] = ()
    errors: tuple[CompileError, ...] = ()
    names: tuple[tuple[str, str, int], ...] = ()
    unused: tuple[str, ...] = ()
    ledger: Mapping[str, object] | None = None
    strays: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.foreign_relationships not in FOREIGN_RELATIONSHIPS:
            raise ValueError(
                "'foreign_relationships' must be 'fail' or 'detach', not "
                f"{shown(self.foreign_relationships)}"
            )

        ops = tuple(self.ops)
        lists = {
            "pending": sorted(self.pending, key=_pending_position),
            "warnings": sorted(self.warnings, key=_entry_position),
            "errors": sorted(self.errors, key=_entry_position),
            "names": sorted(map(tuple, self.names), key=_name_position),
            "unused": sorted(map(printable, self.unused)),
            "strays": sorted(map(tuple, self.strays)),
        }
        annotations = (*lists["pending"], *lists["warnings"], *lists["errors"])
        problem = ops_problem(ops) or next(filter(None, map(op_problem, annotations)), None)

        if problem is not None:
            raise OpError(problem)

        if ops and lists["errors"]:
            raise ValueError("a plan with errors holds no ops")

        for name, items in {"ops": in_order(ops), **lists}.items():
            object.__setattr__(self, name, tuple(items))

        if self.ledger is not None:
            object.__setattr__(self, "ledger", frozen_props(self.ledger))

    @cached_property
    def created(self) -> tuple[Key, ...]:
        """The keys of the nodes that the plan creates."""
        return tuple(
            op.key
            for op in self.ops
            if isinstance(op, CreateNode)
        )

    @cached_property
    def deleted(self) -> tuple[Key, ...]:
        """The keys of the nodes that the plan deletes. Strays have none."""
        return tuple(
            op.key
            for op in self.ops
            if isinstance(op, DeleteNode)
        )

    @cached_property
    def changed(self) -> tuple[Key, ...]:
        """The keys of the other nodes whose properties or labels change."""
        return tuple(sorted({
            op.key
            for op in self.ops
            if isinstance(op, (SetProps, AddLabel, RemoveLabel))
        }))

    @property
    def is_empty(self) -> bool:
        """Whether there is nothing to apply and no error. Pending references,
        warnings and names do not count."""
        return not (self.ops or self.strays or self.errors)

    def summary(self) -> dict[str, int]:
        """How many ops, nodes, references and entries the plan holds."""
        return {
            "ops": len(self.ops),
            "created": len(self.created),
            "changed": len(self.changed),
            "deleted": len(self.deleted),
            "pending": len(self.pending),
            "names": len(self.names),
            "warnings": len(self.warnings),
            "errors": len(self.errors),
        }


def _pending_position(edge: PendingEdge) -> tuple:
    return (edge.src, edge.type, edge.dst, repr(edge))


def _entry_position(entry: CompileWarning | CompileError) -> tuple:
    return (
        entry.code,
        entry.subject,
        entry.file,
        entry.place,
        entry.detail,
        repr(entry),
    )


def _name_position(name: tuple[str, str, int]) -> tuple:
    kind, text, count = name

    if kind not in NAME_KINDS:
        raise ValueError(f"the name {shown(text)} is of the unknown kind {shown(kind)}")

    return (list(NAME_KINDS).index(kind), text, count)


# --- the plan file ------------------------------------------------------------

_LISTS: dict[str, tuple[type, ...]] = {
    "errors": (CompileError,),
    "warnings": (CompileWarning,),
    "ops": StateOp.__args__,
    "pending": (PendingEdge,),
}
_TOP = (
    "graphstage_plan",
    "from",
    "to",
    "foreign_relationships",
    "ledger",
    *_LISTS,
    "names",
    "unused",
    "strays",
)


def write_plan(plan: Plan) -> str:
    """The text of a plan file."""
    ledger = plan.ledger

    if ledger is not None:
        ledger = {
            name: value_to_json(value)
            for name, value in ledger.items()
        }

    document = {
        "graphstage_plan": PLAN_FORMAT,
        "from": _side_to_json(plan.source),
        "to": _side_to_json(plan.target),
        "foreign_relationships": plan.foreign_relationships,
        "ledger": ledger,
        **{
            name: map(op_to_dict, getattr(plan, name))
            for name in _LISTS
        },
        "names": plan.names,
        "unused": plan.unused,
        "strays": plan.strays,
    }
    lists = (*_LISTS, "names", "unused", "strays")
    lines = [
        f"  {json.dumps(name)}: {_listed(value) if name in lists else _json(value)}"
        for name, value in document.items()
    ]

    return "{\n" + ",\n".join(lines) + "\n}\n"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _listed(items: Iterable[object]) -> str:
    """A list with a line for each element."""
    lines = ",\n".join(
        f"    {_json(item)}"
        for item in items
    )

    return f"[\n{lines}\n  ]" if lines else "[]"


def _side_to_json(side: Side | None) -> dict | None:
    if side is None:
        return None

    return {
        name: getattr(side, name)
        for name in sorted(Side.__dataclass_fields__)
    }


def read_plan(text: str) -> Plan:
    """The plan that `write_plan` wrote as `text`. Raises PlanFormatError for a
    text that is no plan of this format, and OpError for one whose ops cannot
    be applied."""
    try:
        document = _document(text)
        _check_names(document, _TOP, "the plan")

        return Plan(
            source=None if document["from"] is None else _side_from_json(document["from"], "from"),
            target=_side_from_json(document["to"], "to"),
            foreign_relationships=document["foreign_relationships"],
            names=tuple(map(_name_from_json, _elements(document, "names"))),
            unused=tuple(map(_text_from_json, _elements(document, "unused"))),
            strays=tuple(map(_stray_from_json, _elements(document, "strays"))),
            ledger=_ledger_from_json(document["ledger"]),
            **{
                name: _ops_from_json(document, name)
                for name in _LISTS
            },
        )
    except GraphStageError:
        raise
    except ValueError as exc:
        raise PlanFormatError(f"malformed plan: {exc}") from exc
    except RecursionError as exc:
        raise PlanFormatError("not a graphstage plan: its JSON is nested too deeply to read") from exc


def _document(text: str) -> dict[str, object]:
    try:
        document = json.loads(text, parse_constant=_refuse_constant)
    except PlanFormatError:
        raise
    except json.JSONDecodeError as exc:
        raise PlanFormatError(f"not JSON, or cut off: {exc}") from exc
    except ValueError as exc:
        # Python refuses to read an integer of more than 4,300 digits.
        raise PlanFormatError("not a graphstage plan: it holds a number too long to read") from exc

    if not isinstance(document, dict) or document.get("graphstage_plan") != PLAN_FORMAT:
        raise PlanFormatError(f"not a graphstage plan of format {PLAN_FORMAT}: {shown(text[:80])}")

    return document


def _refuse_constant(name: str) -> None:
    """Python reads `NaN` and `Infinity`, which are no JSON."""
    raise PlanFormatError(f"not JSON: it holds {name}")


def _check_names(
    value: Mapping[str, object],
    known: Iterable[str],
    where: str,
) -> None:
    for name in known:
        if name not in value:
            raise PlanFormatError(f"malformed plan: {where} has no {name!r}")

    unknown = sorted(value.keys() - set(known))

    if unknown:
        raise PlanFormatError(f"malformed plan: {where} has the unknown name {shown(unknown[0])}")


def _side_from_json(value: object, name: str) -> Side:
    if not isinstance(value, dict):
        raise PlanFormatError(f"malformed plan: {name!r} must be an object, not {shown(value)}")

    _check_names(value, Side.__dataclass_fields__, repr(name))

    try:
        return Side(**value)
    except ValueError as exc:
        raise PlanFormatError(f"malformed plan: {name!r}: {exc}") from exc


def _elements(document: Mapping[str, object], name: str) -> list:
    value = document[name]

    if not isinstance(value, list):
        raise PlanFormatError(f"malformed plan: {name!r} must be a list, not {shown(value)}")

    return value


def _ops_from_json(document: Mapping[str, object], name: str) -> list[Op]:
    found = []

    for index, item in enumerate(_elements(document, name)):
        try:
            op = op_from_dict(item)
        except (PlanFormatError, OpError) as exc:
            raise type(exc)(f"malformed plan: {name}[{index}]: {exc}") from exc

        if not isinstance(op, _LISTS[name]):
            raise PlanFormatError(f"malformed plan: {name}[{index}]: {type(op).__name__} has no place here")

        found.append(op)

    return found


def _name_from_json(value: object) -> tuple[str, str, int]:
    match value:
        case [str(), str(), int() as count] if count > 0 and count is not True:
            return tuple(value)
        case _:
            raise ValueError(f"'names' holds {shown(value)}, which is no kind, name and count")


def _text_from_json(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"'unused' holds {shown(value)}, which is no text")

    return value


def _stray_from_json(value: object) -> tuple[str, str]:
    match value:
        case [str(), str()]:
            return tuple(value)
        case _:
            raise ValueError(f"'strays' holds {shown(value)}, which is no element id and text")


def _ledger_from_json(value: object) -> dict[str, object] | None:
    if value is None:
        return None

    if not isinstance(value, dict):
        raise ValueError(f"'ledger' must be an object or null, not {shown(value)}")

    return {
        name: value_from_json(content)
        for name, content in value.items()
    }


# --- the printed plan ---------------------------------------------------------

_PHASE_TITLES = {
    1: "Phase 1 — create nodes",
    2: "Phase 2 — set props / flip labels",
    3: "Phase 3 — create edges / set edge props",
    4: "Phase 4 — delete edges",
    5: "Phase 5 — delete nodes",
}
_FIRST_PLACES = 3  # of an entry that was found several times


def render_plan(plan: Plan) -> str:
    """The text that `gse plan` prints: the strays, the ops by phase, the new
    names, the unused rules, the pending references, the warnings, the errors,
    and a line of counts at the end."""
    counts = plan.summary()
    of_the_source = [
        error
        for error in plan.errors
        if error.side == "from"
    ]
    of_the_target = [
        error
        for error in plan.errors
        if error.side != "from"
    ]

    strays = [
        visible(line)
        for _, line in plan.strays
    ]

    return "\n".join(
        [
            f"Plan: {_shown_source(plan)} -> {_shown_side(plan.target)}",
            *_section("Strays (removed first)", strays),
            *_op_lines(plan),
            *_section("New names", map(_describe_name, plan.names)),
            *_section("Unused", map(visible, plan.unused)),
            *_section("Pending references (each waits for a record)", map(_describe_pending, plan.pending)),
            *_section("Warnings", map(describe_entry, plan.warnings)),
            *_section("Errors of the from side (plan is UNAPPLIABLE)", map(describe_entry, of_the_source)),
            *_section("Errors (plan is UNAPPLIABLE)", map(describe_entry, of_the_target)),
            f"Summary: {counts['ops']} op(s), {counts['pending']} pending, {counts['names']} new name(s), "
            f"{counts['warnings']} warning(s), {counts['errors']} error(s)",
        ]
    )


def _shown_source(plan: Plan) -> str:
    if plan.source is not None:
        return _shown_side(plan.source)

    return "∅" if plan.ledger is None else "the graph as read"


def _shown_side(side: Side) -> str:
    if side.commit is not None:
        return side.commit[:7]

    return f"tree {side.tree[:7]}" if side.tree is not None else "?"


def _section(title: str, lines: Iterable[str]) -> list[str]:
    indented = [
        f"  {line}"
        for line in lines
    ]

    return [f"{title}:", *indented] if indented else []


def _op_lines(plan: Plan) -> list[str]:
    if plan.is_empty:
        return ["  (no state changes)"]

    lines = []
    current = None

    for op in plan.ops:
        if phase_of(op) != current:
            current = phase_of(op)
            lines.append(f"{_PHASE_TITLES[current]}:")

        lines.append(f"  {describe_op(op)}")

    return lines


def describe_op(op: StateOp) -> str:
    """One op as the line that a printed plan has for it."""
    match op:
        case CreateNode(key=key, labels=labels, props=props):
            names = "".join(
                f":{visible(label)}"
                for label in sorted(labels)
            )

            return f"+ ({' '.join(filter(None, (visible(key), names)))}){_fields(props=props)}"
        case DeleteNode(key=key):
            return f"- ({visible(key)})"
        case SetProps(key=key, set=changed, unset=unset):
            return f"~ ({visible(key)}){_fields(set=changed, unset=unset)}"
        case AddLabel(key=key, label=label):
            return f"+ ({visible(key)}):{visible(label)}"
        case RemoveLabel(key=key, label=label):
            return f"- ({visible(key)}):{visible(label)}"
        case CreateEdge(props=props):
            return f"+ {arrow(op.src, op.type, op.dst)}{_fields(props=props)}"
        case SetEdgeProps(set=changed, unset=unset):
            return f"~ {arrow(op.src, op.type, op.dst)}{_fields(set=changed, unset=unset)}"
        case DeleteEdge():
            return f"- {arrow(op.src, op.type, op.dst)}"
        case _:
            raise TypeError(f"not a state op: {shown(op)}")


def _fields(**groups: Iterable[str]) -> str:
    """The names of each group that holds some, such as ` set: a, b; unset: c`."""
    parts = [
        f"{title}: {', '.join(map(visible, sorted(names)))}"
        for title, names in groups.items()
        if names
    ]

    return f" {'; '.join(parts)}" if parts else ""


def _describe_name(name: tuple[str, str, int]) -> str:
    kind, text, count = name

    return f"{kind} {visible(text)}: {count} {NAME_KINDS[kind]}"


def _describe_pending(edge: PendingEdge) -> str:
    end = visible(edge.src if edge.missing == "src" else edge.dst)
    why = f"{end} is no {visible(edge.gate)}" if edge.gate else f"no source has the key {end}"

    return f"? {arrow(edge.src, edge.type, edge.dst)}  [{why}]"


def describe_entry(entry: CompileWarning | CompileError) -> str:
    """A warning or an error as a printed plan shows it. A detail of several
    lines keeps them, indented under the first. The rule that found it and,
    for a mistake that was found several times, the first places follow on
    lines of their own."""
    mark = "x" if isinstance(entry, CompileError) else "!"
    lines = [f"{mark} {visible(entry.code)} {visible(entry.subject)}: {visible_block(entry.detail, '      ')}"]

    if entry.rule is not None:
        lines.append(f"rule: {visible(entry.rule)}")

    if entry.count > 1:
        lines.append(_describe_places(entry))

    return "\n      ".join(lines)


def _describe_places(entry: CompileWarning | CompileError) -> str:
    first = [
        f"{visible(path)} ({visible(place)})" if place else visible(path)
        for path, place in entry.places[:_FIRST_PLACES]
    ]
    more = entry.count - len(first)

    if not first:
        return f"{entry.count} places"

    return f"{entry.count} places: {', '.join(first)}{f' and {more} more' if more > 0 else ''}"
