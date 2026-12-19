"""Internal exceptions, and the two public failure carriers.

The IR carries compile problems in-band as `CompileError` annotation ops
(SPEC §4) — a changeset with one present is a valid value, just unappliable.
Exceptions exist for the callers that cannot return a changeset:

- `materialize` returns a Snapshot or nothing, so a tree that cannot compile
  raises `CompileFailed`, carrying the same CompileError ops the incremental
  path would have put in-band.
- `apply_changeset` and the database apply path refuse unappliable plans by
  raising `PlanUnappliable`.

Everything else here is plumbing between compile stages: raised where the
problem is discovered, caught where there is enough context to build the
CompileError op the spec requires.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .ops import CompileError


class GraphStageError(Exception):
    """Base class for everything this library raises on purpose."""


class DataFileError(GraphStageError):
    """A candidate data file violates the input discipline (SPEC §1.3):
    unparseable, non-mapping top level, non-scalar values, non-string field
    names, or the reserved `_key` field. Becomes CompileError PARSE_ERROR."""

    def __init__(self, path: str, detail: str):
        super().__init__(f"{path}: {detail}")
        self.path = path
        self.detail = detail


class MissingIdentityFieldError(GraphStageError):
    """FieldIdentity's field is absent from the file, or blank. Becomes
    CompileError MISSING_IDENTITY_FIELD once the compile loop adds
    file/manifest context."""

    def __init__(self, field: str, state: str = "absent"):
        super().__init__(f"identity field {field!r} is {state}")
        self.field = field
        self.state = state


class ManifestLoadError(GraphStageError):
    """A manifest module failed to load, declared something invalid, or
    raised while evaluating a file. Becomes CompileError MANIFEST_LOAD_ERROR."""

    def __init__(self, path: str, detail: str):
        super().__init__(f"{path}: {detail}")
        self.path = path
        self.detail = detail


class CompileFailed(GraphStageError):
    """Raised by `materialize` when the tree cannot compile. Carries the same
    CompileError ops the incremental path reports in-band."""

    def __init__(self, errors: tuple["CompileError", ...]):
        detail = "; ".join(
            f"{e.code}({e.subject})"
            for e in errors
        ) or "unknown"
        super().__init__(f"compile failed: {detail}")
        self.errors = tuple(errors)


class PlanUnappliable(GraphStageError):
    """A changeset containing CompileError ops was offered for application.
    Any present -> the plan physically must not fire (SPEC §4/§7)."""

    def __init__(self, errors: tuple["CompileError", ...]):
        detail = "; ".join(
            f"{e.code}({e.subject})"
            for e in errors
        ) or "unknown"
        super().__init__(f"plan is unappliable: {detail}")
        self.errors = tuple(errors)


class EmitError(GraphStageError):
    """Emit refused to interpolate an unsafe identifier into Cypher text.
    Emit is the dumbest code in the repo — if this fires, the bug is upstream."""


class StalePlanError(GraphStageError):
    """The ledger is not at the plan's from_ref: the graph moved since this
    plan was compiled (SPEC §7)."""


class LedgerError(GraphStageError):
    """The (:_StagingMeta) singleton is missing, duplicated, or already
    present when `apply --init` expected a cold start."""


class UnknownRefError(GraphStageError):
    """A git ref given to the compiler names no commit in the repository."""


class MissingObjectError(GraphStageError):
    """A git object the compile needs is not in the repository's object
    store, as in a partial clone. The compiler reads what is on disk and
    does not fetch."""


class PlanFormatError(GraphStageError, ValueError):
    """A plan file is not JSON, or is not a plan this version can read."""


class ApplyError(GraphStageError):
    """The database refused a statement while a plan was being applied. The
    transaction rolled back, so the graph and the ledger are unchanged."""


class ApplyInterrupted(GraphStageError):
    """An apply was asked to stop before its commit. The transaction rolled
    back, so the graph and the ledger are unchanged."""
