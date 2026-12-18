"""The measuring rig for the compiler contract.

The oracle invariant (SPEC §8) compares two producers of the same Snapshot:
`materialize` (wipe-and-rebuild) and the fold of `apply_changeset` over
per-commit `compile_delta` outputs (the local train). This module drives the
fold along the fixture's commit graph — main line and side branches — caching
per (repo, label) so the session doesn't recompile the same prefix for every
test.

It also provides `mini_repo`, a one-commit synthetic repo builder for the
input-discipline tests that need trees the fixture story has no room for.
"""

from __future__ import annotations

import json

import pygit2

from graphstage import (
    Changeset,
    Snapshot,
    apply_changeset,
    compile_delta,
    git_delta,
    materialize,
    op_to_dict,
)
from tests.support.fixture_repo import SPECS, FixtureRepo, _tree_from_snapshot

PARENT: dict[str, str | None] = {spec.label: spec.parent for spec in SPECS}

_changeset_cache: dict[tuple[int, str], Changeset] = {}
_state_cache: dict[tuple[int, str], Snapshot] = {}


def compile_step(fx: FixtureRepo, label: str, prev: Snapshot) -> Changeset:
    """compile_delta for the commit that created `label`, from an explicit
    previous state (raw statuses, rename detection off, per SPEC §3)."""
    parent = PARENT[label]
    old_ref = fx.commits[parent] if parent else None
    new_ref = fx.commits[label]
    return compile_delta(prev, fx.repo, old_ref, new_ref, git_delta(fx.repo, old_ref, new_ref))


def changeset_at(fx: FixtureRepo, label: str) -> Changeset:
    """The changeset the incremental fold compiles AT `label` — i.e. against
    the folded state of its parent."""
    cache_key = (id(fx), label)
    if cache_key not in _changeset_cache:
        parent = PARENT[label]
        prev = state_at(fx, parent) if parent else Snapshot.empty()
        _changeset_cache[cache_key] = compile_step(fx, label, prev)
    return _changeset_cache[cache_key]


def state_at(fx: FixtureRepo, label: str) -> Snapshot:
    """The incrementally-maintained state after folding every changeset from
    the root commit to `label` (the left-hand side of the oracle invariant).
    Raises PlanUnappliable if any changeset on the way contains errors."""
    cache_key = (id(fx), label)
    if cache_key not in _state_cache:
        parent = PARENT[label]
        prev = state_at(fx, parent) if parent else Snapshot.empty()
        _state_cache[cache_key] = apply_changeset(prev, changeset_at(fx, label))
    return _state_cache[cache_key]


def oracle_at(fx: FixtureRepo, label: str) -> Snapshot:
    """The wipe-and-rebuild side: materialize the commit's full tree."""
    return materialize(fx.repo, fx.commits[label])


def as_bag(ops) -> list[str]:
    """Ops as an order-independent, content-canonical multiset — dict
    iteration order and changeset order never leak into assertions."""
    return sorted(json.dumps(op_to_dict(op), sort_keys=True) for op in ops)


def compile_pair(repo, old, new) -> Changeset:
    """Compile old -> new from the rebuilt state of `old`."""
    prev = materialize(repo, old)

    return compile_delta(prev, repo, old, new, git_delta(repo, old, new))


def compile_and_check(repo, old, new) -> Changeset:
    """Compile old -> new and assert the oracle invariant (SPEC §8)."""
    prev = materialize(repo, old)
    cs = compile_delta(prev, repo, old, new, git_delta(repo, old, new))
    assert apply_changeset(prev, cs) == materialize(repo, new)

    return cs


# --- synthetic one-commit repos for input-discipline tests --------------------

_SIG_TIME = 1_767_225_600  # the fixture's fixed epoch; determinism everywhere


def mini_repo(dest, files: dict[str, str], *, parent_files: dict[str, str] | None = None):
    """A tiny repo: one commit holding `files` (or two commits when
    `parent_files` is given, for delta-shaped tests). Returns
    (repo, old_oid_or_None, new_oid)."""
    repo = pygit2.init_repository(str(dest), initial_head="main")
    sig = pygit2.Signature("mini", "mini@graph-staging.local", _SIG_TIME, 0)

    old_oid = None
    parents: list[pygit2.Oid] = []
    if parent_files is not None:
        old_tree = _tree_from_snapshot(repo, parent_files)
        old_oid = repo.create_commit(None, sig, sig, "parent", old_tree, [])
        parents = [old_oid]

    new_tree = _tree_from_snapshot(repo, files)
    new_sig = pygit2.Signature("mini", "mini@graph-staging.local", _SIG_TIME + 60, 0)
    new_oid = repo.create_commit("refs/heads/main", new_sig, new_sig, "head", new_tree, parents)
    return repo, old_oid, new_oid
