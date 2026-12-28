"""The ledger: one node, `(:_StagingMeta)`, that says which commit the graph
is at, under which rules it was loaded and how many loads there were.

A load in several transactions leaves a mark on the ledger until its last one.
While the mark is there the graph lies between two commits, and the ledger
has no `applied_ref`.

| Property | Holds |
|---|---|
| `singleton` | `true`, which a constraint holds to one node |
| `applied_ref` | The full id of the commit that the graph is at |
| `rules`, `compile_version` | What gave the graph of that commit, as in `plan.Side` |
| `release` | The version of graphstage that loaded it |
| `loads` | How many loads there were |
| `move` | A random id of the transaction that moved the ledger last |
| `loading_from`, `loading_to` | The commits that a load leads from and to |
| `loading_plan` | The digest of its plan, as in the plan file |
| `loading_step` | How many of its transactions were stored |
| `loading_id` | The call that runs the load, until it stops part of the way |
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .errors import LedgerError
from .model import frozen_props
from .plan import is_commit_id
from .text import shown
from .transactions import Stopped, refusals, stop_if_asked
from .values import Unreadable, value_from_driver

READ = "MATCH (m:_StagingMeta) RETURN properties(m) AS ledger"

"""
A transaction sends this before `READ`. Neo4j reads committed data without
taking a lock, so one that read the ledger first and then waited for the lock
would act on the ledger from before its wait.
"""
LOCK = "MATCH (m:_StagingMeta) SET m._lock = true"
CHANGE = "MATCH (m:_StagingMeta) SET m += $changes"  # a null removes a property
RELEASE = """\
MATCH (m:_StagingMeta)
SET m._lock = null, m.loading_id = CASE WHEN m.loading_id <> $id THEN m.loading_id END"""
CREATE = "CREATE (m:_StagingMeta {singleton: true})"
DELETE = "MATCH (m:_StagingMeta) DETACH DELETE m"


@dataclass(frozen=True)
class LoadMark:
    """A load in several transactions that has not ended. `source` is None
    for a first load, and `id` once the call that ran the load has stopped."""

    source: str | None
    target: str
    plan: str
    id: str | None
    step: int

    def __str__(self) -> str:
        if self.source is None:
            return f"a first load of {self.target[:7]}"

        return f"a load from {self.source[:7]} to {self.target[:7]}"

    @property
    def status(self) -> str:
        """Whether somebody is at work on the load, and how to end it."""
        if self.id is None:
            return f"{self} stopped part of the way; finish it with `gse load`"

        return f"{self} is under way; if its process is gone, finish it with `gse load`"


_MARK = {
    "source": "loading_from",
    "target": "loading_to",
    "plan": "loading_plan",
    "id": "loading_id",
    "step": "loading_step",
}
_TYPES = {
    "applied_ref": str,
    "rules": str,
    "compile_version": int,
    "release": str,
    "loads": int,
    "move": str,
    "loading_from": str,
    "loading_to": str,
    "loading_plan": str,
    "loading_id": str,
    "loading_step": int,
}
_MOST_LOADS = 2**62  # which leaves room to count on


@dataclass(frozen=True)
class Ledger:
    """The ledger as it was read. `applied_ref` is None while a load in several
    transactions is under way, which `loading` then describes. `props` holds
    the properties of the node for `Plan.ledger`, without those that another
    program added."""

    applied_ref: str | None
    rules: str | None
    compile_version: int | None
    release: str | None
    loads: int
    loading: LoadMark | None
    props: Mapping[str, object] = field(repr=False)


def ledger_from(rows: Iterable[Mapping[str, object]]) -> Ledger | None:
    """The ledger of the rows that `READ` returns, or None for a database that
    was never loaded. Raises LedgerError for a ledger that no load can start
    from."""
    found = [_props(row["ledger"]) for row in rows]

    if not found:
        return None

    if len(found) > 1:
        commits = sorted(
            shown(props.get("applied_ref"))
            for props in found
        )

        raise LedgerError(
            f"this database has {len(found)} (:_StagingMeta) ledger nodes, at "
            f"{', '.join(commits)}; {_AGAIN}"
        )

    (props,) = found
    mark = None

    if props.keys() & set(_MARK.values()):
        mark = LoadMark(**{
            name: props.get(stored)
            for name, stored in _MARK.items()
        })

    problem = _problem(props, mark)

    if problem is not None:
        raise LedgerError(f"the (:_StagingMeta) ledger {problem}; {_AGAIN}")

    return Ledger(
        applied_ref=None if mark else props["applied_ref"],
        rules=props.get("rules"),
        compile_version=props.get("compile_version"),
        release=props.get("release"),
        loads=props.get("loads", 0),
        loading=mark,
        props=frozen_props(props),
    )


def _props(stored: Mapping[str, object]) -> dict[str, object]:
    """The properties of a ledger node that are graphstage's own. One that
    somebody gave a point or a duration counts as missing, since no plan file
    can hold it."""
    read = {
        name: value_from_driver(stored[name])
        for name in _TYPES
        if name in stored
    }

    return {
        name: value
        for name, value in read.items()
        if not isinstance(value, Unreadable)
    }


NO_LEDGER = "this database has no ledger; load a commit with `gse load` first"
_AGAIN = "remove the graph with `gse clear` and load it again with `gse load`"


def _problem(
    props: Mapping[str, object],
    mark: LoadMark | None,
) -> str | None:
    """What is wrong with a ledger that somebody edited, or that an earlier
    release wrote, as the rest of a sentence about it."""
    for name, value in props.items():
        if type(value) is not _TYPES[name] or name == "loads" and not 0 <= value <= _MOST_LOADS:
            return f"has {shown(value)} in the property {name}"

    if mark is not None:
        commits = [mark.target] if mark.source is None else [mark.source, mark.target]

        return None if all(map(is_commit_id, commits)) else "has a load mark that names no full commit id"

    if not props.get("applied_ref"):
        return "has no applied_ref"

    if not is_commit_id(props["applied_ref"]):
        return f"is at {shown(props['applied_ref'])}, which is not a full commit id"

    if props.get("compile_version") is None:
        return "was written by an earlier release of graphstage, whose graph this one cannot change"

    return None


def marked(mark: LoadMark) -> dict[str, object]:
    """The changes to the ledger that put a load mark on it."""
    return {
        "applied_ref": None,
        "_lock": None,
        **{
            stored: getattr(mark, name)
            for name, stored in _MARK.items()
        },
    }


def unmarked(**changes: object) -> dict[str, object]:
    """The changes to the ledger that end a load."""
    return {**dict.fromkeys(_MARK.values()), "_lock": None, **changes}


def read_ledger(driver, database: str | None = None) -> Ledger | None:
    """The ledger, or None for a database that was never loaded. Raises
    LedgerError for a ledger that no load can start from."""
    with refusals("the read of the ledger"), driver.session(database=database) as session:
        return ledger_from(session.run(READ))


def wait_for_load(
    driver,
    database: str | None = None,
    *,
    takeover_wait: float = 60,
    stopped: Stopped = None,
) -> Ledger | None:
    """The ledger, once no call is at work on a load, or the one at work has
    stored nothing for `takeover_wait` seconds, as after its process has
    ended."""
    seen, since = None, time.monotonic()

    while True:
        ledger = read_ledger(driver, database)
        mark = ledger.loading if ledger else None

        if mark != seen:
            seen, since = mark, time.monotonic()

        left = since + takeover_wait - time.monotonic()

        if mark is None or mark.id is None or left <= 0:
            return ledger

        stop_if_asked(stopped)
        time.sleep(min(left, 1))
