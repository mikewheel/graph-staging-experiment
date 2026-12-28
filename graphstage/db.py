"""Applying a plan to the database.

graphstage writes the nodes with the label `_Staged`, the relationships with
the property `_staged` and the ledger. Properties and labels that another
program adds to a staged node, and relationships of its own, stay as they are.
A node that a plan deletes is the one place where the two meet, and
`foreign_relationships` says what happens to its other relationships.

A plan runs in one transaction, or in several when it is large. Each of them
first locks the ledger, checks it and moves it, so the graph and the ledger
change together, and of two loads that run at once one waits for the other and
then finds the ledger moved.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate

from . import ledger as ledgers
from .constraints import create_constraints, require_key_constraint
from .errors import (
    ApplyError,
    ApplyInterrupted,
    ForeignRelationships,
    LedgerError,
    PlanUnappliable,
    RulesDiffer,
    StalePlanError,
)
from .foreign import ForeignRelationship, clear_the_way, refuse_foreign_relationships
from .ledger import Ledger, LoadMark, read_ledger, wait_for_load
from .model import STAGED_LABEL
from .ops import DeleteNode
from .plan import FOREIGN_RELATIONSHIPS, Plan, describe_op
from .settings import Neo4jSettings, connect, resolve_settings
from .staged import Cleared, StagedGraph, clear_graph, read_graph, remove_strays
from .statements import Batch, batches
from .transactions import (
    CONSTRAINT_FAILED,
    Stopped,
    add_to_message,
    check_timeout,
    read_transaction,
    refusals,
    stop_if_asked,
    write_transaction,
)
from .values import same_props

__all__ = [
    "Applied",
    "Cleared",
    "ForeignRelationship",
    "Ledger",
    "LoadMark",
    "Neo4jSettings",
    "Progress",
    "StagedGraph",
    "apply_plan",
    "clear_graph",
    "connect",
    "read_graph",
    "read_ledger",
    "resolve_settings",
    "wait_for_load",
]

BATCH_ROWS = 1000  # of one statement


@dataclass(frozen=True)
class Progress:
    """How far a load has come, after each of its transactions."""

    transaction: int
    transactions: int
    rows: int
    rows_total: int
    detached: tuple[ForeignRelationship, ...] = ()  # that went with the nodes that it deleted


@dataclass(frozen=True)
class Applied:
    """What `apply_plan` did. `from_ref` is the commit that the graph was at,
    or None for a first load. `resumed` says that the call finished a load
    that another one had begun, and `detached` holds the relationships of other
    programs that this call deleted together with their nodes."""

    from_ref: str | None
    to_ref: str
    transactions: int
    loads: int
    resumed: bool
    detached: tuple[ForeignRelationship, ...]


def apply_plan(
    driver,
    plan: Plan,
    database: str | None = None,
    *,
    foreign: str | None = None,
    transaction_rows: int = 5000,
    takeover_wait: float = 60,
    timeout: float | None = None,
    stopped: Stopped = None,
    progress: Callable[[Progress], None] | None = None,
) -> Applied:
    """Move the graph and the ledger to the plan's target commit.

    A plan of up to `transaction_rows` rows is one transaction. A larger one is
    several, and a load that was stopped between two of them is finished by
    the same plan. After a refusal or an interruption the next call goes on at
    once. When the process or the connection of a load ended, the next call
    waits until the load has stored nothing for `takeover_wait` seconds.

    The database ends a transaction that runs for longer than `timeout`
    seconds, such as one that waits for a lock of another program. Without a
    number the server's own limit holds. Neo4j lets a change of the schema run
    on, so the constraints of a first load have no limit.

    `foreign` is "fail" or "detach", in place of the plan's own
    `foreign_relationships`. `stopped` is asked between statements, and a true
    answer ends the call with ApplyInterrupted. `progress` is called after
    each transaction.

    | Raised | When |
    |---|---|
    | `PlanUnappliable` | The plan holds an error |
    | `StalePlanError` | The graph is at another commit, or another load is under way |
    | `RulesDiffer` | The graph was loaded under other rules |
    | `LedgerError` | The ledger is missing or damaged, or the graph is loaded already |
    | `ForeignRelationships` | A node to delete has relationships of other programs, under "fail" |
    | `ApplyError` | The database refused a statement or a commit |
    | The driver's `IncompleteCommit` | Nobody can tell whether a transaction was stored |

    A lost connection and a refused password raise the driver's own errors.
    Applying a plan again is safe after any error, because the ledger refuses a
    plan that was applied."""
    from neo4j.exceptions import DriverError, IncompleteCommit

    if foreign not in (None, *FOREIGN_RELATIONSHIPS):
        raise ValueError(f"'foreign' must be 'fail' or 'detach', not {foreign!r}")

    if transaction_rows < 1:
        raise ValueError(f"'transaction_rows' must be above 0, not {transaction_rows}")

    check_timeout(timeout)
    _refuse_unfit(plan)
    detach = (foreign or plan.foreign_relationships) == "detach"
    load = _Load(
        driver,
        plan,
        database,
        detach=detach,
        parts=_cut(
            batches(plan.ops, min(BATCH_ROWS, transaction_rows)),
            transaction_rows,
        ),
        takeover_wait=takeover_wait,
        timeout=timeout,
        stopped=stopped,
        progress=progress,
    )

    try:
        return load.run()
    except IncompleteCommit as exc:
        deletes = detach and (plan.deleted or plan.strays)
        gone = ", and relationships of other programs may have gone with the nodes" if deletes else ""
        add_to_message(
            exc,
            "apply the same plan again, or run `gse load`; if the plan is refused with the ledger at "
            f"{plan.target.commit[:7]}, it was applied{gone}",
        )

        raise
    except (ApplyError, ApplyInterrupted, DriverError) as exc:
        add_to_message(exc, load.standing(exc))

        raise


def _refuse_unfit(plan: Plan) -> None:
    """Raise for a plan that no database can take. A plan can start from or
    lead to a tree that no commit names, and the ledger holds a commit."""
    if plan.errors:
        raise PlanUnappliable(plan.errors, plan.warnings)

    for verb, side in (("starts from", plan.source), ("leads to", plan.target)):
        if side is not None and (side.commit is None or side.compile_version is None):
            raise LedgerError(f"the plan {verb} a tree without a commit, which no ledger can hold")


def _cut(statements: Iterable[Batch], limit: int) -> list[list[Batch]]:
    """The batches by transaction, each of at most `limit` rows. There is always
    one, since a plan without an op moves the ledger."""
    parts: list[list[Batch]] = [[]]
    rows = 0

    for batch in statements:
        if rows + len(batch.rows) > limit:
            parts.append([])
            rows = 0

        parts[-1].append(batch)
        rows += len(batch.rows)

    return parts


class _LedgerMoved(Exception):
    """Another load began, went on or ended between the look at the ledger and
    its lock."""


class _Load:
    """One call of `apply_plan`. `parts` holds the batches of each transaction,
    `rows` how many rows there are up to the end of each, `stored` counts the
    transactions that went through, and `mark` is the load mark on the ledger,
    as far as this call knows."""

    def __init__(
        self,
        driver,
        plan: Plan,
        database: str | None,
        *,
        detach: bool,
        parts: list[list[Batch]],
        takeover_wait: float,
        timeout: float | None,
        stopped: Stopped,
        progress: Callable[[Progress], None] | None,
    ):
        self.driver = driver
        self.plan = plan
        self.database = database
        self.detach = detach
        self.parts = parts
        self.rows = list(accumulate(
            sum(len(batch.rows) for batch in part)
            for part in parts
        ))
        self.takeover_wait = takeover_wait
        self.timeout = timeout
        self.stopped = stopped
        self.progress = progress
        self.id = uuid.uuid4().hex
        self.stored = 0
        self.mark: LoadMark | None = None
        self.loads = 0
        self.refused_batch: int | None = None  # of several rows, in the last try

    @cached_property
    def from_ref(self) -> str | None:
        if self.plan.source is not None:
            return self.plan.source.commit

        as_read = self.plan.ledger or {}

        return as_read.get("applied_ref") or as_read.get("loading_from")

    def standing(self, exc: Exception) -> str:
        """Where an error leaves the database, and what to do. An ApplyError
        without a code is that of `send`: the database lacks what the plan
        changes, so the same plan does not get past it."""
        is_lacking = isinstance(exc, ApplyError) and exc.code is None and not isinstance(exc, ForeignRelationships)

        if self.mark is None:
            check = (
                "`gse check` lists the differences, and `gse plan --from-graph` plans from the graph as it is; "
                if is_lacking
                else ""
            )

            return f"{check}the graph and the ledger are unchanged"

        way_on = (
            "finish it with `gse load`, or with a plan of `gse plan --from-graph`, which start from the graph as it is"
            if is_lacking
            else "apply the same plan again, or run `gse load`, to finish it"
        )

        return (
            f"this run of the plan stored {self.stored} of {len(self.parts)} transactions, and {self.mark} has "
            f"not ended; {way_on}"
        )

    def run(self) -> Applied:
        """After an IncompleteCommit the mark of this call can be on the ledger,
        whether an earlier transaction went through or not."""
        from neo4j.exceptions import IncompleteCommit

        detached: list[ForeignRelationship] = []

        try:
            while True:
                found = self.prepare()

                try:
                    detached += self.store(1)

                    break
                except _LedgerMoved:
                    continue

            for step in range(2, len(self.parts) + 1):
                detached += self.store(step)
        except (ApplyError, ApplyInterrupted, IncompleteCommit) as exc:
            if self.stored or (isinstance(exc, IncompleteCommit) and len(self.parts) > 1):
                self.give_back()

            raise

        return Applied(
            from_ref=self.from_ref,
            to_ref=self.plan.target.commit,
            transactions=len(self.parts),
            loads=self.loads,
            resumed=found is not None and found.plan == self.plan.digest,
            detached=tuple(detached),
        )

    def prepare(self) -> LoadMark | None:
        """Everything that comes before the first write. Returns the load mark
        that was on the ledger, once no process is at work on that load."""
        ledger = read_ledger(self.driver, self.database)
        self.mark = self.check_start(ledger)

        if self.mark is not None:
            ledger = wait_for_load(
                self.driver,
                self.database,
                takeover_wait=self.takeover_wait,
                stopped=self.stopped,
            )
            self.mark = self.check_start(ledger)

        if ledger is None:
            create_constraints(self.driver, self.database)
        else:
            require_key_constraint(self.driver, self.database)

        self.look_ahead()

        return self.mark

    def store(self, step: int) -> list[ForeignRelationship]:
        """Store one transaction. Returns the relationships that went with the
        nodes that it deleted."""
        try:
            detached = self.try_to_store(step)
        except ForeignRelationships:
            raise
        except ApplyError as refusal:
            detached = self.look_closer(step, refusal)

        self.stored = step
        self.mark = self.own_mark(step) if step < len(self.parts) else None

        if self.progress is not None:
            rows, rows_total = self.rows[step - 1], self.rows[-1]
            self.progress(Progress(step, len(self.parts), rows, rows_total, tuple(detached)))

        return detached

    def try_to_store(self, step: int) -> list[ForeignRelationship]:
        return write_transaction(
            self.driver,
            self.database,
            lambda tx: self.work(tx, step),
            stopped=self.stopped,
            timeout=self.timeout,
        )

    def look_closer(
        self,
        step: int,
        refusal: ApplyError,
    ) -> list[ForeignRelationship]:
        """Store the transaction in another try that finds what a refusal is
        about.

        The database refuses the commit when a node to delete has a
        relationship that another program added after `clear_the_way`, and
        names the node by an internal id. The next try finds the relationship.
        In the same way it finds the ledger of another first load.

        A refused batch of several rows is sent again row by row."""
        if self.refused_batch is None and refusal.code == CONSTRAINT_FAILED:
            return self.try_to_store(step)

        about_a_row = refusal.code is None or refusal.code.startswith(
            ("Neo.ClientError.Schema.", "Neo.ClientError.Statement.")
        )

        if self.refused_batch is None or not about_a_row:
            raise refusal

        at = self.refused_batch
        part = self.parts[step - 1]
        rows = [
            replace(part[at], rows=[row])
            for row in part[at].rows
        ]
        self.parts[step - 1] = [*part[:at], *rows, *part[at + 1 :]]

        return self.try_to_store(step)

    def look_ahead(self) -> None:
        """Raise ForeignRelationships if they are to stop the load and a node
        that the plan deletes has one."""
        if self.plan.deleted and not self.detach:
            read_transaction(
                self.driver,
                self.database,
                lambda tx: refuse_foreign_relationships(tx, list(self.plan.deleted)),
            )

    # --- the ledger ---

    def check_start(self, ledger: Ledger | None) -> LoadMark | None:
        """Raise unless this plan can start from the ledger. Returns the load
        mark that is on it, of a load that this plan carries on."""
        plan = self.plan

        if ledger is None:
            if plan.source is None and plan.ledger is None:
                return None

            raise LedgerError(ledgers.NO_LEDGER)

        if plan.ledger is not None and same_props(plan.ledger, ledger.props):
            return ledger.loading

        if ledger.loading is not None:
            if ledger.loading.plan == self.plan.digest:
                return ledger.loading

            raise StalePlanError(
                f"{ledger.loading.status} or with the plan that it applied; until then no other plan can start"
            )

        at = ledger.applied_ref

        if plan.ledger is not None:
            raise StalePlanError(
                f"a load has moved the graph to {at[:7]} since it was read for this plan; make the "
                "plan again with `gse plan --from-graph`"
            )

        if plan.source is None:
            raise LedgerError(
                f"this database holds the graph of {at[:7]} already, and a plan from nothing is for "
                "one without a graph; move the graph with `gse load`, or remove it with `gse clear`"
            )

        if at != plan.source.commit:
            what_now = "the plan was applied" if at == plan.target.commit else f"plan again from {at}"

            raise StalePlanError(
                f"the ledger is at {at[:7]} and this plan starts from {plan.source.commit[:7]}; "
                f"{what_now}"
            )

        if ledger.compile_version != plan.source.compile_version:
            raise RulesDiffer(
                f"the graph of {at[:7]} was loaded by release {ledger.release} of graphstage, which "
                "gives another graph for that commit; `gse load` plans from the graph as it is"
            )

        if ledger.rules != plan.source.rules:
            raise RulesDiffer(
                f"the graph of {at[:7]} was loaded under other rules than this plan starts from, as "
                "after a change of Python, of PyYAML or of a package that a manifest imports; "
                "`gse load` plans from the graph as it is"
            )

        return None

    def check_own(self, ledger: Ledger | None) -> None:
        """Raise unless the ledger holds this call's own mark."""
        so_far = f"this one stopped after {self.stored} of its {len(self.parts)} transactions"

        if ledger is None:
            raise LedgerError(f"the ledger is gone, as after `gse clear`; {so_far}")

        if ledger.loading is None:
            raise StalePlanError(
                f"another process has finished this load, and the ledger is at "
                f"{ledger.applied_ref[:7]}; {so_far}"
            )

        if ledger.loading.id != self.id:
            raise StalePlanError(
                f"another process has taken over this load, and {ledger.loading} has not ended; {so_far}"
            )

    def create_ledger(self, tx) -> None:
        """The ledger comes before the count of the nodes. Its creation waits for
        a first load that has created one and not committed, and is refused
        once that load has. The next try then finds the ledger of that load."""
        with refusals("the creation of the ledger"):
            tx.run(ledgers.CREATE).consume()

        with refusals("the count of the staged nodes"):
            staged = tx.run("MATCH (n:_Staged) RETURN count(n) AS n").single()["n"]

        if staged:
            raise LedgerError(
                f"this database has no ledger and {staged} node(s) with the label {STAGED_LABEL} "
                "from an earlier graph; remove them first with `gse clear`"
            )

    def own_mark(self, step: int) -> LoadMark:
        return LoadMark(
            source=self.from_ref,
            target=self.plan.target.commit,
            plan=self.plan.digest,
            id=self.id,
            step=step,
        )

    def move_ledger(
        self,
        tx,
        ledger: Ledger | None,
        step: int,
    ) -> None:
        """The last transaction moves the ledger to the target, and every other
        one puts the load mark on it."""
        from . import __version__

        if step < len(self.parts):
            changes = ledgers.marked(self.own_mark(step))
        else:
            target = self.plan.target
            self.loads = (ledger.loads if ledger else 0) + 1
            changes = ledgers.unmarked(
                applied_ref=target.commit,
                rules=target.rules,
                compile_version=target.compile_version,
                release=__version__,
                loads=self.loads,
            )

        with refusals("the move of the ledger"):
            tx.run(ledgers.CHANGE, {"changes": {**changes, "move": uuid.uuid4().hex}}).consume()

    def give_back(self) -> None:
        """Take the id of this call off the load mark, so that the next call
        has nobody to wait for. The lock comes after a commit that is still
        under way. When this fails, the next call waits."""
        from neo4j.exceptions import DriverError

        def release(tx) -> None:
            with refusals("the release of the load mark"):
                tx.run(ledgers.LOCK).consume()
                tx.run(ledgers.RELEASE, {"id": self.id}).consume()

        with suppress(ApplyError, DriverError):
            write_transaction(self.driver, self.database, release, timeout=self.timeout)

    # --- inside a transaction ---

    def work(self, tx, step: int) -> list[ForeignRelationship]:
        with refusals("the lock on the ledger"):
            tx.run(ledgers.LOCK).consume()
            ledger = ledgers.ledger_from(tx.run(ledgers.READ))

        if step > 1:
            self.check_own(ledger)
        elif self.check_start(ledger) != self.mark:
            raise _LedgerMoved

        if ledger is None:
            self.create_ledger(tx)

        self.move_ledger(tx, ledger, step)
        detached = []

        if step == 1 and self.plan.strays:
            ids = [
                stray
                for stray, _ in self.plan.strays
            ]
            detached = remove_strays(tx, ids, detach=self.detach)

        return detached + self.send(tx, self.parts[step - 1])

    def send(self, tx, part: list[Batch]) -> list[ForeignRelationship]:
        """Send the batches of one transaction, and compare how many rows each
        of them matched."""
        to_delete = [
            row["key"]
            for batch in part
            if batch.op is DeleteNode
            for row in batch.rows
        ]
        detached: list[ForeignRelationship] = []

        for at, batch in enumerate(part):
            stop_if_asked(self.stopped)

            if to_delete and batch.op is DeleteNode:
                detached = clear_the_way(tx, to_delete, detach=self.detach)
                to_delete = []

            self.refused_batch = at if len(batch.rows) > 1 else None

            with refusals(lambda batch=batch: self.name(batch)):
                matched = tx.run(batch.text, {"rows": batch.rows}).single()["rows"]

            if batch.exact and matched != len(batch.rows):
                raise ApplyError(
                    f"{self.name(batch)} matched {matched} in place of {len(batch.rows)} in the "
                    "database, so the graph is not the one that the plan starts from"
                )

            self.refused_batch = None

        stop_if_asked(self.stopped)

        return detached

    def name(self, batch: Batch) -> str:
        """What an error calls a batch. One of a single row has the line of its
        op in the printed plan."""
        if len(batch.rows) > 1:
            return f"a batch of {len(batch.rows)} {batch.op.__name__} ops"

        op = next(
            op
            for op in self.plan.ops
            if type(op) is batch.op and next(batches([op])) == batch
        )

        return f"`{describe_op(op)}`"
