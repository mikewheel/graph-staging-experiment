"""The compilers and the state fold. (SPEC §3 — signatures are normative.)

    materialize(repo, ref) -> Snapshot
        THE ORACLE and the full-refresh/cold-start compiler. Full walk of the
        tree: load manifests at ref; for each data file, evaluate predicates
        (labels), resolve identity (unanimity), collect props; then resolve
        all edges (SPEC §1.1). Pure: (repo, ref) fully determine the output.
        Raises CompileFailed for a tree that cannot compile.

    compile_delta(prev, repo, old_ref, new_ref, delta) -> Changeset
        THE SYSTEM UNDER TEST. Touches only delta files plus the derived
        views (SPEC §1.2). Any manifests/ path in the delta routes to
        full-refresh mode (SPEC §3.3). Errors are reported in-band as
        CompileError ops — a changeset containing one is unappliable.

    apply_changeset(prev, cs) -> Snapshot
        Pure fold of state ops in phase order; annotations are no-ops. The
        local train's engine, and the left-hand side of the headline
        invariant:

            apply_changeset(state_{n-1}, compile_delta(...)) == materialize(repo, ref_n)

    diff_snapshots(prev, new) -> list[Op]
        The keyed differ (v1's two-snapshot diff, alive and well): the
        constructive proof that any Snapshot -> Snapshot transition is
        expressible in the IR, and the engine of full-refresh mode.
"""

from __future__ import annotations

import pygit2

from .gitio import GitDelta
from .model import Snapshot
from .ops import Changeset, Op


def materialize(repo: pygit2.Repository, ref) -> Snapshot:
    raise NotImplementedError("milestone M1")


def compile_delta(
    prev: Snapshot, repo: pygit2.Repository, old_ref, new_ref, delta: GitDelta
) -> Changeset:
    raise NotImplementedError("milestone M2")


def apply_changeset(prev: Snapshot, cs: Changeset) -> Snapshot:
    raise NotImplementedError("milestone M2")


def diff_snapshots(prev: Snapshot, new: Snapshot) -> list[Op]:
    raise NotImplementedError("milestone M3")
