"""The exceptions of the package. Each derives from `GraphStageError`.

A problem with a commit is data: `Compiled.errors` and `Plan.errors` list every
one of them. An exception is for a call that cannot return such a list, or that
was refused.

A failure of the connection to the database is raised as the driver gives it,
and so is a commit whose outcome is unknown (the driver's `IncompleteCommit`).
A call that breaks a function's own contract raises ValueError or TypeError.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .ops import CompileError, CompileWarning


class GraphStageError(Exception):
    """Base class of the package's exceptions."""

    def __reduce__(self):
        """How `pickle` copies an exception to another process: by its state,
        since the arguments of `__init__` are not those that `args` holds."""
        return _copied, (type(self), self.args, vars(self))


def _copied(
    kind: type[GraphStageError],
    args: tuple,
    state: dict[str, object],
) -> GraphStageError:
    exc = kind.__new__(kind, *args)
    vars(exc).update(state)

    return exc


# --- reading a repository -----------------------------------------------------


class UnknownRefError(GraphStageError):
    """A git ref names no commit or tree of the repository."""


class MissingObjectError(GraphStageError):
    """A git object that a compile needs is not in the repository's object
    store, as in a partial clone. graphstage reads what is on disk and fetches
    nothing."""


class DocumentError(GraphStageError):
    """A data file breaks the rules for data files. `problems` lists each
    refused value as `(line, message)`, with None for a problem of the whole
    file."""

    def __init__(self, problems: tuple[tuple[int | None, str], ...]):
        self.problems = tuple(problems)
        super().__init__(
            "; ".join(
                message if line is None else f"line {line}: {message}"
                for line, message in self.problems
            )
        )


def _listed(errors: tuple[CompileError, ...]) -> str:
    return "; ".join(
        f"{error.code} {error.subject}: {error.detail}"
        for error in errors
    )


class RulesError(GraphStageError):
    """The manifests of a commit do not load. `errors` holds a CompileError for
    each problem of each module."""

    def __init__(self, errors: tuple[CompileError, ...]):
        self.errors = tuple(errors)
        super().__init__(_listed(self.errors))


# --- plans --------------------------------------------------------------------


class PlanUnappliable(GraphStageError):
    """A plan that holds an error was offered for application, or a load was
    asked for a commit that does not compile. `errors` holds the errors, and
    `warnings` what may explain them: a data file that no manifest takes can
    be the node that a reference does not find."""

    def __init__(
        self,
        errors: tuple[CompileError, ...],
        warnings: tuple[CompileWarning, ...] = (),
    ):
        self.errors = tuple(errors)
        self.warnings = tuple(warnings)
        super().__init__(f"the plan holds errors: {_listed(self.errors)}")


class PlanFormatError(GraphStageError, ValueError):
    """A plan file is not JSON, or is no plan that this version can read."""


class OpError(GraphStageError, ValueError):
    """An op holds what the graph cannot, such as an empty label, or two ops of
    a plan do not go together. The compiler makes no such op."""


# --- the database -------------------------------------------------------------


class LedgerError(GraphStageError):
    """The ledger node is missing, doubled or damaged, was written by an
    earlier release, or does not suit the call."""


class StalePlanError(GraphStageError):
    """The database is at another commit than the plan starts from."""


class RulesDiffer(StalePlanError):
    """The database is at the plan's commit, and was loaded under other rules,
    or by a release that gives another graph for them."""


class LoadRefused(GraphStageError):
    """`load` was given a commit that does not come after the one that the
    graph is at, and wrote nothing. `guard` is the name of the argument that
    allows the load, and `compared` holds the two commits."""

    def __init__(
        self,
        message: str,
        guard: str,
        compared: Mapping[str, object],
    ):
        super().__init__(message)
        self.guard = guard
        self.compared = dict(compared)


class ApplyError(GraphStageError):
    """The database refused a statement of an apply or its commit, or a
    statement did not find what the plan says is there. The transaction rolled
    back.

    For a refusal by the database, `code` is its status code, `retryable` says
    whether the same apply can succeed when it is run again, and `__cause__` is
    the driver's exception. Running an apply again is safe: the ledger refuses
    a plan that was applied."""

    def __init__(
        self,
        *args: object,
        code: str | None = None,
        retryable: bool = False,
    ):
        super().__init__(*args)
        self.code = code
        self.retryable = retryable


class ForeignRelationships(ApplyError):
    """A node that the plan deletes has relationships of other programs, and
    the repository says `foreign_relationships = "fail"`. `relationships` holds
    the first of them, and `more` says whether there are others."""

    def __init__(
        self,
        message: str,
        relationships: tuple = (),
        more: bool = False,
    ):
        super().__init__(message)
        self.relationships = tuple(relationships)
        self.more = more


class ApplyInterrupted(GraphStageError):
    """An apply was asked to stop. The open transaction rolled back."""
