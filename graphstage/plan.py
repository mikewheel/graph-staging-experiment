"""Plans: a changeset with the two commits it leads from and to.

`gse plan <from> <to>` writes one as plan.json, and `gse apply` applies it
if the ledger is still at its starting commit (SPEC §7). The JSON form is the
same bytes on every run (SPEC §8): ops in phase order, annotations sorted,
every collection sorted, with the Cypher text of each op included. A golden
plan file therefore pins the ops and the emitted statements together.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .errors import CompileFailed, PlanFormatError
from .ops import (
    Changeset,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    PendingEdge,
    changeset_problem,
    compile_errors,
    compile_warnings,
    op_from_dict,
    op_problem,
    op_to_dict,
    pending_edges,
)
from .order import order_state_ops, phase_of
from .text import shown, visible, visible_block

PLAN_FORMAT = 1

PHASE_TITLES = {
    1: "Phase 1 — create nodes",
    2: "Phase 2 — set props / flip labels",
    3: "Phase 3 — create edges",
    4: "Phase 4 — delete edges",
    5: "Phase 5 — delete nodes",
}


@dataclass(frozen=True)
class Plan:
    """from_ref is None only for a cold start (`apply --init`), where the
    changeset creates the whole graph from nothing."""

    from_ref: str | None
    to_ref: str
    changeset: Changeset

    def __post_init__(self) -> None:
        # Writing and applying a plan each read the ops more than once.
        if not isinstance(self.changeset, list):
            object.__setattr__(self, "changeset", list(self.changeset))


def build_plan(repo, from_ref, to_ref) -> Plan:
    """Compile the range from `from_ref` to `to_ref` into a Plan. The
    starting graph is `materialize(from_ref)`, which equals the graph a
    database at that commit holds (SPEC §8). A range can span any number of
    commits."""
    from .compile import compile_delta, materialize
    from .gitio import git_delta, resolve_commit

    from_commit = resolve_commit(repo, from_ref)
    to_commit = resolve_commit(repo, to_ref)
    prev = materialize(repo, from_commit)
    delta = git_delta(repo, from_commit, to_commit)
    changeset = compile_delta(prev, repo, from_commit, to_commit, delta)

    return Plan(str(from_commit.id), str(to_commit.id), changeset)


def build_init_plan(repo, ref) -> Plan:
    """The cold-start plan: the whole tree at `ref` compiled from nothing,
    from_ref None. What `gse apply --init` replays onto an empty database.
    Raises CompileFailed for a tree that does not compile."""
    from .compile import compile_delta
    from .gitio import git_delta, resolve_commit
    from .model import Snapshot

    commit = resolve_commit(repo, ref)
    changeset = compile_delta(Snapshot.empty(), repo, None, commit, git_delta(repo, None, commit))
    errors = compile_errors(changeset)

    if errors:
        raise CompileFailed(tuple(errors))

    return Plan(None, str(commit.id), changeset)


def _sorted_dicts(ops) -> list[dict]:
    return sorted((op_to_dict(op) for op in ops), key=lambda d: json.dumps(d, sort_keys=True))


def plan_to_json(plan: Plan) -> str:
    """The canonical wire form. Byte-deterministic: same repo, same refs ->
    the same file, always. It holds the ops in execution order, so two plans
    are compared by this text. Raises PlanFormatError for a plan that
    `plan_from_json` would refuse."""
    from .emit import statements_of

    problem = (
        _ref_problem(plan.from_ref, plan.to_ref)
        or next(filter(None, map(op_problem, plan.changeset)), None)
        or changeset_problem(plan.changeset)
    )

    if problem is not None:
        raise PlanFormatError(f"cannot write this plan: {problem}")

    ordered = order_state_ops(plan.changeset)
    payload = {
        "graphstage_plan": PLAN_FORMAT,
        "from_ref": plan.from_ref,
        "to_ref": plan.to_ref,
        "ops": [op_to_dict(op) for op in ordered],
        "pending": _sorted_dicts(pending_edges(plan.changeset)),
        "warnings": _sorted_dicts(compile_warnings(plan.changeset)),
        "errors": _sorted_dicts(compile_errors(plan.changeset)),
        "statements": [
            {"cypher": statement.cypher, "params": statement.params}
            for op in ordered
            for statement in statements_of(op)
        ],
    }

    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def plan_from_json(text: str) -> Plan:
    """Rebuild a Plan from its wire form. The statements are not read back:
    an apply makes them again from the ops, and the ones in the file are for
    review. Raises PlanFormatError for text that is not a plan, including a
    plan with a field of the wrong type or with two ops that do not go
    together (SPEC §4)."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanFormatError(f"not JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise PlanFormatError(f"not UTF-8 text: {exc}") from exc
    except ValueError as exc:
        # Python refuses to read an integer of more than 4,300 digits.
        raise PlanFormatError("not a graphstage plan: it holds a number too long to read") from exc
    except RecursionError as exc:
        raise PlanFormatError("not a graphstage plan: its JSON is nested too deeply to read") from exc

    if not isinstance(payload, dict) or payload.get("graphstage_plan") != PLAN_FORMAT:
        raise PlanFormatError(f"not a graphstage plan of format {PLAN_FORMAT}: {text[:80]!r}")

    changeset: Changeset = []

    try:
        for section in ("ops", "warnings", "errors", "pending"):
            if not isinstance(payload[section], list):
                raise ValueError(f"{section!r} must be a list")

            changeset.extend(
                op_from_dict(d)
                for d in payload[section]
            )

        from_ref, to_ref = payload["from_ref"], payload["to_ref"]
    except KeyError as exc:
        raise PlanFormatError(f"malformed plan: it has no {exc.args[0]!r}") from exc
    except ValueError as exc:
        raise PlanFormatError(f"malformed plan: {exc}") from exc

    problem = _ref_problem(from_ref, to_ref) or changeset_problem(changeset)

    if problem is not None:
        raise PlanFormatError(f"malformed plan: {problem}")

    return Plan(from_ref, to_ref, changeset)


def _ref_problem(from_ref, to_ref) -> str | None:
    """What is wrong with a plan's two refs, or None."""
    if not is_commit_id(to_ref):
        return f"'to_ref' must be a full commit id, not {shown_ref(to_ref)}"

    if from_ref is not None and not is_commit_id(from_ref):
        return f"'from_ref' must be a full commit id or null, not {shown_ref(from_ref)}"

    return None


def shown_ref(value) -> str:
    """A ref for an error message, with the type of one that is no string. A
    pygit2.Oid would otherwise look like the commit id that is asked for."""
    if value is None or isinstance(value, str):
        return shown(value)

    return f"{shown(value)} of type {type(value).__name__}"


def is_commit_id(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) is not None


def describe_op(op) -> str:
    """One op as the line `gse plan` prints for it."""
    from .ops import (
        AddLabel,
        CreateEdge,
        CreateNode,
        DeleteEdge,
        DeleteNode,
        RemoveLabel,
        SetProps,
    )

    def names(collection) -> str:
        return ", ".join(
            visible(name)
            for name in sorted(collection)
        )

    match op:
        case CreateNode(key=key, labels=labels, props=props):
            label_text = "".join(
                f":{visible(label)}"
                for label in sorted(labels)
            )

            return f"+ ({visible(key)} {label_text}) props: {names(props)}"
        case SetProps(key=key, set=set_, unset=unset):
            parts = []

            if set_:
                parts.append(f"set: {names(set_)}")

            if unset:
                parts.append(f"unset: {names(unset)}")

            return f"~ ({visible(key)}) {'; '.join(parts)}"
        case AddLabel(key=key, label=label):
            return f"+ ({visible(key)}):{visible(label)}"
        case RemoveLabel(key=key, label=label):
            return f"- ({visible(key)}):{visible(label)}"
        case CreateEdge(src_key=src, type=rel, dst_key=dst):
            return f"+ ({visible(src)})-[{visible(rel)}]->({visible(dst)})"
        case DeleteEdge(src_key=src, type=rel, dst_key=dst):
            return f"- ({visible(src)})-[{visible(rel)}]->({visible(dst)})"
        case DeleteNode(key=key):
            return f"- ({visible(key)})"
        case _:
            return repr(op)


def describe_annotation(
    mark: str,
    annotation: CompileWarning | CompileError,
) -> str:
    """A warning or an error as the line `gse plan` prints for it. A detail
    of several lines keeps them, indented under the first."""
    detail = visible_block(annotation.detail, "      ")

    return f"{mark} {annotation.code} {visible(annotation.subject)}: {detail}"


def render_plan(plan: Plan) -> str:
    """The text `gse plan` prints: the ops by phase, then the open
    obligations, the warnings, the errors and a summary line."""
    short_from = (plan.from_ref or "∅")[:7]
    lines = [f"Plan: {short_from} -> {plan.to_ref[:7]}"]
    ordered = order_state_ops(plan.changeset)

    if not ordered:
        lines.append("  (no state changes)")

    current_phase = None

    for op in ordered:
        if phase_of(op) != current_phase:
            current_phase = phase_of(op)
            lines.append(f"{PHASE_TITLES[current_phase]}:")

        lines.append(f"  {describe_op(op)}")

    lines.extend(_annotation_lines(plan.changeset))
    lines.append(
        f"Summary: {len(ordered)} op(s), {len(pending_edges(plan.changeset))} pending, "
        f"{len(compile_warnings(plan.changeset))} warning(s), "
        f"{len(compile_errors(plan.changeset))} error(s)"
    )

    return "\n".join(lines)


def render_cold_start(plan: Plan) -> str:
    """What `gse apply --init` prints once the graph is written: the open
    obligations and the warnings, then how much was created."""
    nodes = sum(
        isinstance(op, CreateNode)
        for op in plan.changeset
    )
    edges = sum(
        isinstance(op, CreateEdge)
        for op in plan.changeset
    )

    return "\n".join(
        [
            *_annotation_lines(plan.changeset),
            f"ledger initialized at {plan.to_ref[:7]}; cold start applied: "
            f"{nodes} node(s), {edges} edge(s)",
        ]
    )


def _annotation_lines(changeset: Changeset) -> list[str]:
    """A changeset's open obligations, warnings and errors, each group under
    its heading."""
    lines: list[str] = []
    pending = pending_edges(changeset)
    warnings = compile_warnings(changeset)
    errors = compile_errors(changeset)

    if pending:
        lines.append("Pending obligations (visible, not applied):")
        lines.extend(
            f"  ? ({visible(p.src_key)})-[{visible(p.type)}]->({visible(p.dst_key_ref)})"
            "  [unresolved]"
            for p in pending
        )

    if warnings:
        lines.append("Warnings:")
        lines.extend(
            f"  {describe_annotation('!', warning)}"
            for warning in warnings
        )

    if errors:
        lines.append("Errors (plan is UNAPPLIABLE):")
        lines.extend(
            f"  {describe_annotation('x', error)}"
            for error in errors
        )

    return lines
