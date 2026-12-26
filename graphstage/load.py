"""Keeping a database at a commit.

`load` brings the graph to a commit from wherever it is. `check_graph`
compares the graph with the commit that it is at, `plan_from_graph` plans from
what the database holds, and `clear_graph` removes the graph.

`load` and `check_graph` compile in the process that connects. A process that
is to run no manifest applies a plan file with `apply_plan` of
`graphstage.db`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from .compiler import Compiled, Compiler
from .db import Applied, Progress, apply_plan
from .errors import (
    ApplyError,
    ForeignRelationships,
    LedgerError,
    LoadRefused,
    MissingObjectError,
    PlanUnappliable,
    RulesError,
    StalePlanError,
    UnknownRefError,
)
from .gitio import descends, resolve_commit
from .ledger import NO_LEDGER, Ledger, read_ledger, wait_for_load
from .model import Snapshot
from .ops import (
    AddLabel,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    diff,
)
from .plan import Plan
from .show import written, written_apart
from .staged import Cleared, clear_graph, read_graph
from .step import plan_between
from .text import arrow, visible
from .transactions import Stopped, stop_if_asked

__all__ = [
    "Checked",
    "Cleared",
    "Loaded",
    "check_graph",
    "clear_graph",
    "load",
    "plan_from_graph",
]

MANY_DELETES = 100  # nodes; a load may delete so many without permission, or half of the graph


# --- a plan from the graph ----------------------------------------------------


def plan_from_graph(
    driver,
    compiled: Compiled,
    database: str | None = None,
    *,
    stray: Callable[[str], None] | None = None,
) -> Plan:
    """The plan from the graph as the database holds it to that of a commit.

    It sets right whatever differs: what somebody changed on a staged node or
    on a relationship of graphstage, what a load that did not end left behind,
    and what other rules gave. Nodes and relationships of other programs are no
    part of it. `stray` is called with a line for each of
    `StagedGraph.strays`, which no op can name. Raises LedgerError for a
    database without a graph."""
    staged = read_graph(driver, database)

    if staged.ledger is None:
        raise LedgerError(NO_LEDGER)

    if stray is not None:
        for line in staged.strays:
            stray(line)

    as_read = replace(compiled, graph=staged.graph, sources={}, errors=())

    return replace(plan_between(as_read, compiled), source=None, ledger=staged.ledger.props)


# --- a load -------------------------------------------------------------------


@dataclass(frozen=True)
class Loaded:
    """What `load` did: the commit that the graph is at, and each plan that
    was applied with what came of it. There is no plan when the graph was at
    the commit before."""

    commit: str
    plans: tuple[tuple[Plan, Applied], ...]


def load(
    driver,
    compiler: Compiler,
    target,
    database: str | None = None,
    *,
    allow_empty: bool = False,
    max_deletes: int | None = None,
    allow_rewind: bool = False,
    foreign: str | None = None,
    transaction_rows: int = 5000,
    takeover_wait: float = 60,
    stopped: Stopped = None,
    planned: Callable[[Plan, str], None] | None = None,
    progress: Callable[[Progress], None] | None = None,
) -> Loaded:
    """Bring the graph to a commit.

    A database without a graph gets a plan from nothing, and one with the graph
    of another commit the plan from that commit. When the graph can be
    something else than that commit gives now, a plan from the graph as the
    database holds it comes first, or takes its place:

    - After a change of the rules or of the compiler, and after a load that did
      not end, a plan from the graph leads to the commit that it is at or was
      to be at. The plan from there follows.
    - When the repository lacks that commit, or cannot compile it, a plan from
      the graph leads straight to the target.
    - When a plan does not find what it changes, as after somebody deleted a
      node, a plan from the graph takes its place.

    Three guards raise LoadRefused before anything is written. A load that did
    not end is finished without asking them.

    | Guard | Refuses |
    |---|---|
    | `allow_empty` | A commit without nodes, when the graph has some |
    | `max_deletes` | More deletes of nodes than this, or without a number more than 100 and half of the nodes |
    | `allow_rewind` | A commit that does not come after the one that the graph is at |

    `planned` is called with each plan before it is applied, and with the
    reason for a plan from the graph. The other arguments and errors are those
    of `apply_plan`. A target with errors raises PlanUnappliable before the
    database is read."""
    goal = _compiled(compiler, str(resolve_commit(compiler.repo, target).id))
    stop_if_asked(stopped)

    return _Load(
        driver,
        compiler,
        goal,
        database,
        allow_empty=allow_empty,
        max_deletes=max_deletes,
        allow_rewind=allow_rewind,
        takeover_wait=takeover_wait,
        stopped=stopped,
        planned=planned,
        options={
            "foreign": foreign,
            "transaction_rows": transaction_rows,
            "stopped": stopped,
            "progress": progress,
        },
    ).run()


def _compiled(compiler: Compiler, commit: str) -> Compiled:
    try:
        compiled = compiler.compile(commit)
    except RulesError as exc:
        raise PlanUnappliable(exc.errors) from exc

    if compiled.errors:
        raise PlanUnappliable(compiled.errors, compiled.warnings)

    return compiled


@dataclass(frozen=True)
class _Step:
    """One plan of a load. `why` is given for a plan from the graph, and
    `finishes` says that it carries a load that did not end to its commit."""

    plan: Plan
    to: Compiled
    why: str = ""
    finishes: bool = False


@dataclass
class _Load:
    """One call of `load`. `done` holds the plans that it has applied, and
    `options` what `apply_plan` is given with each."""

    driver: object
    compiler: Compiler
    goal: Compiled
    database: str | None
    allow_empty: bool
    max_deletes: int | None
    allow_rewind: bool
    takeover_wait: float
    stopped: Stopped
    planned: Callable[[Plan, str], None] | None
    options: Mapping[str, object]
    done: list[tuple[Plan, Applied]] = field(default_factory=list)

    def run(self) -> Loaded:
        """Every plan is made, and every guard asked, before the first plan is
        applied. The guard against a rewind comes before the plans, because a
        step back can have errors that no commit corrects. When another load
        moves the graph in the meantime, or the answer to a commit is lost, the
        next round starts from where the graph is then."""
        from neo4j.exceptions import IncompleteCommit

        while True:
            ledger = wait_for_load(
                self.driver,
                self.database,
                takeover_wait=self.takeover_wait,
                stopped=self.stopped,
            )

            try:
                if ledger is not None and not self.allow_rewind:
                    self.guard_against_a_rewind(ledger)

                steps = self.steps_from(ledger)

                if ledger is not None:
                    self.guard_against_deletes(steps)

                for step in steps:
                    self.apply(step)

                return Loaded(self.goal.commit, tuple(self.done))
            except (StalePlanError, LedgerError, IncompleteCommit):
                if read_ledger(self.driver, self.database) == ledger:
                    raise

    # --- the plans ---

    def steps_from(self, ledger: Ledger | None) -> list[_Step]:
        """The plans that lead to the goal, in order."""
        if ledger is None:
            return [self.step_from(None)]

        at = _place_of(ledger)
        start = self.start(at)

        if start is None:
            return [self.repair(self.goal, f"its commit {at[:7]} is not in this repository or has errors")]

        steps = []

        if ledger.loading is not None:
            steps.append(self.repair(start, f"{ledger.loading} did not end", finishes=True))
        elif not _same_rules(start, ledger):
            steps.append(self.repair(start, f"the rules or the compiler changed since {at[:7]} was loaded"))

        if start.commit != self.goal.commit:
            steps.append(self.step_from(start))

        return steps

    def start(self, commit: str) -> Compiled | None:
        """The graph that the database is meant to hold, or None when that
        commit is not in the repository or does not compile."""
        if commit == self.goal.commit:
            return self.goal

        try:
            return _compiled(self.compiler, commit)
        except (UnknownRefError, MissingObjectError, PlanUnappliable):
            return None

    def step_from(self, start: Compiled | None) -> _Step:
        plan = self.compiler.plan(start, self.goal)

        if plan.errors:
            raise PlanUnappliable(plan.errors, plan.warnings)

        return _Step(plan, self.goal)

    def repair(
        self,
        to: Compiled,
        why: str,
        finishes: bool = False,
    ) -> _Step:
        return _Step(plan_from_graph(self.driver, to, self.database), to, why, finishes)

    # --- the guards, which raise LoadRefused ---

    def guard_against_a_rewind(self, ledger: Ledger) -> None:
        repo = self.compiler.repo
        at, to = _place_of(ledger), self.goal.commit
        place = f"{at[:7]}, {'where a load that did not end leads' if ledger.loading else 'which the graph is at'}"

        if at not in repo:
            problem = (
                f"this clone lacks {place}; get the history with {_fetch(repo)}, or, when the graph may be "
                "replaced,"
            )
        elif descends(repo, to, at):
            return
        elif repo.is_shallow:
            problem = (
                f"{to[:7]} does not come after {place}, in the part of the history that this shallow clone "
                "has; get the rest with `git fetch --unshallow`, or"
            )
        else:
            problem = f"{to[:7]} does not come after {place};"

        raise LoadRefused(
            f"{problem} pass `--allow-rewind` to load {to[:7]} all the same",
            guard="allow_rewind",
            compared={"from": at, "to": to},
        )

    def guard_against_deletes(self, steps: list[_Step]) -> None:
        steps = [
            step
            for step in steps
            if not step.finishes
        ]

        if not steps:
            return

        first = steps[0]
        there = len(first.to.graph.nodes) - len(first.plan.created) + len(first.plan.deleted)
        deleted = {
            key
            for step in steps
            for key in step.plan.deleted
        }
        deletes = len(deleted.difference(first.plan.created))
        to = self.goal.commit[:7]
        limit = self.max_deletes

        if there and not self.goal.graph.nodes:
            if not self.allow_empty:
                raise LoadRefused(
                    f"{to} has no nodes, and the graph has {there}; pass `--allow-empty` to delete them all",
                    guard="allow_empty",
                    compared={"nodes": there},
                )
        elif limit is None:
            limit = max(MANY_DELETES, there // 2)

        if limit is not None and deletes > limit:
            raise LoadRefused(
                f"the load of {to} deletes {deletes} of {there} nodes; pass `--max-deletes {deletes}` to "
                "allow it",
                guard="max_deletes",
                compared={"deletes": deletes, "nodes": there},
            )

    # --- the writes ---

    def apply(self, step: _Step) -> None:
        try:
            self.send(step)
        except ApplyError as exc:
            """
            An error without a code comes from the counts of `apply_plan`: a
            statement did not find what the plan says is there.
            """
            if exc.code is not None or isinstance(exc, ForeignRelationships):
                raise

            ledger = read_ledger(self.driver, self.database)
            is_begun = ledger is not None and ledger.loading is not None
            repair = self.repair(step.to, "it lacks what the plan changes", finishes=is_begun)
            self.guard_against_deletes([repair])
            self.send(repair)

    def send(self, step: _Step) -> None:
        if self.planned is not None:
            self.planned(step.plan, step.why)

        # A plan from the graph is made after the wait for the process of another load.
        wait = self.takeover_wait if step.plan.ledger is None else 0
        applied = apply_plan(self.driver, step.plan, self.database, takeover_wait=wait, **self.options)
        self.done.append((step.plan, applied))


def _place_of(ledger: Ledger) -> str:
    """The commit that the graph is at, or that a load which did not end leads
    to."""
    return ledger.loading.target if ledger.loading else ledger.applied_ref


def _fetch(repo) -> str:
    """The command that gets the commits that a clone lacks."""
    return "`git fetch --unshallow`" if repo.is_shallow else "`git fetch`"


def _same_rules(compiled: Compiled, ledger: Ledger) -> bool:
    return (compiled.rules, compiled.compile_version) == (ledger.rules, ledger.compile_version)


# --- a check ------------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    """How the graph compares with the commit that it is at. `count` says how
    many differences there are, and `differences` has a line for each of the
    first ones. `same_rules` is false when the rules or the compiler changed
    since the load, which can be the reason for them.

    `nodes`, `relationships` and `pending`, the references that wait for a
    node, are counts of the commit."""

    commit: str
    count: int
    differences: tuple[str, ...]
    same_rules: bool
    nodes: int
    relationships: int
    pending: int

    @property
    def is_equal(self) -> bool:
        return self.count == 0


def check_graph(
    driver,
    compiler: Compiler,
    database: str | None = None,
    *,
    limit: int = 50,
) -> Checked:
    """Compare the graph with the commit that the ledger says it is at. Nodes
    and relationships of other programs are left out.

    Raises LedgerError for a database without a graph, during a load, and for a
    commit that the repository lacks, and PlanUnappliable for a commit that
    does not compile."""
    staged = read_graph(driver, database)
    ledger = staged.ledger

    if ledger is None:
        raise LedgerError(NO_LEDGER)

    if ledger.loading is not None:
        raise LedgerError(f"the graph lies between two commits: {ledger.loading.status}")

    try:
        commit = _compiled(compiler, ledger.applied_ref)
    except UnknownRefError as exc:
        raise LedgerError(
            f"the graph is at {ledger.applied_ref[:7]}, which this clone lacks; get it with {_fetch(compiler.repo)}"
        ) from exc

    lines = [*_differences(staged.graph, commit.graph), *staged.strays]

    return Checked(
        commit=commit.commit,
        count=len(lines),
        differences=tuple(lines[:limit]),
        same_rules=_same_rules(commit, ledger),
        nodes=len(commit.graph.nodes),
        relationships=len(commit.graph.edges),
        pending=len(commit.pending),
    )


_HERE, _THERE = "in the database alone", "in the commit alone"


def _differences(found: Snapshot, wanted: Snapshot) -> Iterator[str]:
    """A line for each node, relationship, label and property that differs."""
    for op in diff(found, wanted):
        match op:
            case CreateNode():
                yield f"({visible(op.key)}): {_THERE}"
            case DeleteNode():
                yield f"({visible(op.key)}): {_HERE}"
            case AddLabel():
                yield f"({visible(op.key)}) label {visible(op.label)}: {_THERE}"
            case RemoveLabel():
                yield f"({visible(op.key)}) label {visible(op.label)}: {_HERE}"
            case SetProps():
                name = f"({visible(op.key)})"
                yield from _changed(name, found.nodes[op.key].props, op)
            case CreateEdge():
                yield f"{arrow(op.src, op.type, op.dst)}: {_THERE}"
            case DeleteEdge():
                yield f"{arrow(op.src, op.type, op.dst)}: {_HERE}"
            case SetEdgeProps():
                edge = (op.src, op.type, op.dst)
                yield from _changed(arrow(*edge), found.edges[edge], op)


def _changed(
    name: str,
    props: Mapping[str, object],
    op: SetProps | SetEdgeProps,
) -> Iterator[str]:
    for prop, value in op.set.items():
        here, there = written_apart(props[prop], value) if prop in props else ("nothing", written(value))

        yield f"{name} {visible(prop)}: {here} in the database, {there} in the commit"

    for prop in op.unset:
        yield f"{name} {visible(prop)}: {written(props[prop])} in the database, nothing in the commit"
