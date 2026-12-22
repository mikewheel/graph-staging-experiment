"""The exceptions the package defines. Each derives from `GraphStageError`.

`compile_delta` reports a problem with the repository as a `CompileError` op
inside the changeset (SPEC §4). The callers that cannot return a changeset
raise instead:

- `materialize` returns a Snapshot, so a commit that does not compile raises
  `CompileFailed`, which carries the CompileError ops. `compile_delta` gives
  the same ones for the commit, and two more kinds that depend on the graph
  before it: `BLOCKED_DELETE` and `REIDENTIFICATION_UNSUPPORTED`.
- `apply_changeset` and the database apply raise `PlanUnappliable` for a
  plan that holds an error.

A failure of the connection to the database is raised as the driver gives it.
The database apply raises the driver's `IncompleteCommit` itself for a commit
that brought no new bookmark and for an error at commit that is no refusal
(SPEC §7).

`DataFileError`, `ManifestLoadError` and `MissingIdentityFieldError` pass a
problem from the code that finds it to the code that can name the file and
build the CompileError op.

A call that breaks a function's own contract raises ValueError or TypeError:
`apply_changeset` for an op that does not fit the snapshot, `EdgeRule`,
`FieldIdentity`, `NodeRecord`, `CreateNode` and `SetProps` for an argument they
cannot use, `resolve_settings` for an address that is no Bolt URI, `phase_of`
and `emit_op` for a value that is no state op, and the functions that order,
write or apply a changeset for an item that is no op.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .ops import CompileError


class GraphStageError(Exception):
    """Base class of the package's exceptions."""


class DataFileError(GraphStageError):
    """A data file that a manifest matches breaks the input rules
    (SPEC §1.3). Reported as a PARSE_ERROR."""

    def __init__(self, path: str, detail: str):
        super().__init__(f"{path}: {detail}")
        self.path = path
        self.detail = detail


class MissingIdentityFieldError(GraphStageError):
    """The field of a FieldIdentity is absent from the file, or blank.
    Reported as a MISSING_IDENTITY_FIELD naming the file and the manifest."""

    def __init__(self, field: str, state: str = "absent"):
        super().__init__(f"identity field {field!r} is {state}")
        self.field = field
        self.state = state


class ManifestLoadError(GraphStageError):
    """A manifest module failed to load, declared something invalid, or
    raised while evaluating a file. Reported as a MANIFEST_LOAD_ERROR."""

    def __init__(self, path: str, detail: str):
        super().__init__(f"{path}: {detail}")
        self.path = path
        self.detail = detail


class CompileFailed(GraphStageError):
    """Raised by `materialize` for a commit that does not compile. `errors`
    holds the CompileError ops."""

    def __init__(self, errors: tuple["CompileError", ...]):
        detail = "; ".join(
            f"{e.code}({e.subject})"
            for e in errors
        ) or "unknown"
        super().__init__(f"compile failed: {detail}")
        self.errors = tuple(errors)


class StateMismatchError(GraphStageError, ValueError):
    """The previous state or the delta given to `compile_delta` does not fit
    the commits it was given for (SPEC §3.2). `gse plan` builds both itself, so
    there it means that a manifest gave two answers for one file (SPEC §2.4)."""


class PlanUnappliable(GraphStageError):
    """A changeset that holds a CompileError op was offered for application
    (SPEC §3.6, §7)."""

    def __init__(self, errors: tuple["CompileError", ...]):
        detail = "; ".join(
            f"{e.code}({e.subject})"
            for e in errors
        ) or "unknown"
        super().__init__(f"plan is unappliable: {detail}")
        self.errors = tuple(errors)


class EmitError(GraphStageError):
    """An op breaks the rules of SPEC §4, as with a label that cannot be
    written safely into Cypher text or a dict as a property value, or two ops
    of a changeset do not go together, as a CreateNode and a DeleteNode of one
    key. The compiler produces no such op, so this is raised for ops built by
    hand."""


class StalePlanError(GraphStageError):
    """The ledger is not at the plan's from_ref: the graph moved since this
    plan was compiled (SPEC §7)."""


class LedgerError(GraphStageError):
    """The ledger node is missing or duplicated or at no full commit id, a cold
    start found a ledger or managed nodes in the database, or another
    constraint under one of the names that it gives to its own, or a plan has
    refs that do not suit the call: one for `cold_start` given to `apply_plan`,
    the other way round, or a ref that is no full commit id."""


class UnknownRefError(GraphStageError):
    """A git ref given to the compiler names no commit in the repository."""


class MissingObjectError(GraphStageError):
    """A git object the compile needs is not in the repository's object
    store, as in a partial clone. The compiler reads what is on disk and
    does not fetch."""


class PlanFormatError(GraphStageError, ValueError):
    """A plan file is not JSON, or is not a plan this version can read. Also
    raised for a plan that could not be read back once written."""


class ApplyError(GraphStageError):
    """The database refused a statement inside the transaction of an apply,
    or its commit, or a node that the plan deletes has a relationship that the
    plan does not manage. The transaction rolled back, so the graph and the
    ledger are unchanged.

    For a refusal by the database, `code` is the status code that the
    database gave, such as `Neo.TransientError.Transaction.DeadlockDetected`,
    `retryable` is the driver's `is_retryable()` for it, which says whether
    the same apply can succeed when it is run again, and `__cause__` is the
    driver's exception. Running an apply again is safe, because the ledger
    refuses a plan that was applied. Without a driver error behind it, `code`
    is None and `retryable` is False."""

    code: str | None = None
    retryable: bool = False

    def __init__(
        self,
        *args: object,
        code: str | None = None,
        retryable: bool = False,
    ):
        super().__init__(*args)

        if code is not None:
            self.code = code

        if retryable:
            self.retryable = True


class ApplyInterrupted(GraphStageError):
    """An apply was asked to stop before its commit. The transaction rolled
    back, so the graph and the ledger are unchanged."""
