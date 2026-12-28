"""The plan from one commit to another turns the graph of the first into the
graph of the second.

Random histories check it for each pair of their commits, in both directions.
A share of the plans is made once more by compilers that use one cache after
another, and has the same text.
`GRAPHSTAGE_INVARIANT_ROUNDS` sets the number of histories, and
`GRAPHSTAGE_INVARIANT_SEED` the seed of the first one. Several processes check
them at once.
"""

from __future__ import annotations

import multiprocessing
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import permutations
from pathlib import Path
from typing import TypeVar

import pytest

from graphstage.cache import Cache, CacheFile
from graphstage.compiler import Compiler
from graphstage.gitio import TreeView
from graphstage.model import Snapshot
from graphstage.ops import CreateEdge, DeleteEdge, SetEdgeProps, StateOp, apply_ops
from graphstage.plan import read_plan, render_plan, write_plan
from graphstage.show import compare
from graphstage.step import plan_between
from tests.support.commits import EDITS, Moment, commit_all, history_of

pytestmark = pytest.mark.compiler

ROUNDS = int(os.environ.get("GRAPHSTAGE_INVARIANT_ROUNDS", "30"))
FIRST = int(os.environ.get("GRAPHSTAGE_INVARIANT_SEED", "1"))
COMMITS = 7
PROCESSES = min(8, os.cpu_count() or 1)

T = TypeVar("T")


def of_each(seeds: Iterable[int], checked: Callable[[int], T]) -> list[T]:
    """What `checked` returns for each seed. An assertion that fails in one of
    the processes is raised here."""
    with ProcessPoolExecutor(PROCESSES, multiprocessing.get_context("spawn")) as pool:
        return list(pool.map(checked, seeds))


def test_a_plan_turns_the_graph_of_one_commit_into_that_of_another(tmp_path):
    """Every seed is a history of its own. What the histories were made of is
    counted, because a history of commits that do not compile shows nothing."""
    seen = sum(of_each(range(FIRST, FIRST + ROUNDS), partial(check_the_history, tmp_path)), Counter())

    if ROUNDS < 30:
        return  # a few histories leave some of this out

    assert seen["commits that compile"] >= 0.75 * seen["commits"]
    assert seen["plans without errors"] >= 0.6 * seen["pairs"]
    assert {edit.__name__ for edit in EDITS} <= seen.keys()
    assert {op.__name__ for op in StateOp.__args__} <= seen.keys()
    assert {
        "pending: no_source",
        "pending: gate",
        "REIDENTIFICATION",
        "PARENT_CHANGED",
        "MIXED_TYPES",
        "UNCLAIMED_FILE",
        "BROKEN_PATH",
        "BLOCKED_DELETE",
        "REIDENTIFICATION_UNSUPPORTED",
        "DANGLING_REF",
        "PARSE_ERROR",
    } <= seen.keys()


def check_the_history(folder: Path, seed: int) -> Counter:
    seen = Counter()

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(CacheFile, "_give_up", refuse_to_give_up)
        check(folder / f"history-{seed}", history_of(seed, COMMITS), seen, f"seed {seed}")

    return seen


def refuse_to_give_up(self: CacheFile, exc: Exception) -> None:
    raise AssertionError(f"the cache gave up: {exc!r}")


def check(
    folder: Path,
    history: list[Moment],
    seen: Counter,
    where: str,
) -> None:
    """Every pair of the commits. The compiler that makes the plans has seen
    all commits before, and the graphs that they are applied to come from one
    that has seen nothing. The compilers with the cache find there what those
    before them have left."""
    repo, commits = commit_all(folder, history)
    compiler = Compiler(repo)
    cache = Cache(folder / "cache")
    fresh = {
        commit: Compiler(repo).compile(commit)
        for commit in commits
    }

    for commit, moment in zip(commits, history):
        seen["commits"] += 1
        seen.update(moment.edits)
        compiled = compiler.compile(commit)
        assert compiled == fresh[commit], f"{where}: another graph for {commit}"
        assert Compiler(repo, cache=cache).compile(commit) == fresh[commit], f"{where}: {commit} through the cache"

        if not compiled.errors:
            seen["commits that compile"] += 1
            assert compiled.graph.nodes.keys() == moment.keys, f"{where}: the nodes of {commit}"
            plan = compiler.plan(None, compiled)
            assert not plan.errors, where
            assert apply_ops(Snapshot(), plan.ops) == compiled.graph, f"{where}: from nothing to {commit}"

    for a, b in permutations(commits, 2):
        plan = compiler.plan(a, b)
        seen["pairs"] += 1
        seen.update(type(op).__name__ for op in plan.ops)
        seen.update(
            f"pending: {edge.reason}"
            for edge in plan.pending
        )
        seen.update({
            entry.code
            for entry in (*plan.warnings, *plan.errors)
        })
        assert read_plan(write_plan(plan)) == plan, f"{where}: the file of {a} -> {b}"

        if seen["pairs"] % 7 == 0:
            through_the_cache = Compiler(repo, cache=cache).plan(a, b)
            assert write_plan(through_the_cache) == write_plan(plan), f"{where}: {a} -> {b} through the cache"
            assert render_plan(through_the_cache) == render_plan(plan), f"{where}: {a} -> {b} through the cache"

        if plan.errors:
            assert not plan.ops
        else:
            seen["plans without errors"] += 1
            assert apply_ops(fresh[a].graph, plan.ops) == fresh[b].graph, f"{where}: {a} -> {b}"


def test_show_prints_a_change_for_each_node_that_the_plan_changes(tmp_path):
    """And for both ends of each relationship that it changes. A key can be the
    path of another record too, and `compare` then describes both."""
    of_each(range(FIRST, FIRST + min(ROUNDS, 6)), partial(check_what_show_prints, tmp_path))


def check_what_show_prints(folder: Path, seed: int) -> None:
    repo, commits = commit_all(folder / f"history-{seed}", history_of(seed, COMMITS))
    sides = [
        (Compiler(repo).compile(commit), TreeView(repo, commit))
        for commit in commits
    ]

    for old, new in permutations(sides, 2):
        plan = plan_between(old[0], new[0])
        keys = {
            source.facts.key
            for compiled, _ in (old, new)
            for source in compiled.sources.values()
            if source.facts.key is not None
        }
        changed = {
            key
            for key in keys
            for text in compare(old, new, key)
            if re.match(rf"{re.escape(key)}, .*^  (labels|properties|relationships):$", text, flags=re.M | re.S)
        }
        ends = {
            end
            for op in plan.ops
            if isinstance(op, (CreateEdge, SetEdgeProps, DeleteEdge))
            for end in (op.src, op.dst)
        }

        if not plan.errors:
            assert changed == {*plan.created, *plan.changed, *plan.deleted, *ends}, f"seed {seed}"


PRINTS_THE_PLANS = """
import sys

from graphstage import Compiler, render_plan, write_plan

compiler = Compiler(sys.argv[1])

for before, after in zip([None, *sys.argv[2:]], sys.argv[2:]):
    plan = compiler.plan(before, after)
    files = [source.files for source in compiler.compile(after).sources.values()]
    sys.stdout.buffer.write(f"{write_plan(plan)}{render_plan(plan)}{files}".encode())
"""


def test_plans_and_records_have_one_order_in_every_process(tmp_path):
    """Python gives the elements of a set another order in each process."""
    of_each((5, 6, 7), partial(check_the_order, tmp_path))  # histories with nodes of two labels


def check_the_order(folder: Path, seed: int) -> None:
    repo, commits = commit_all(folder / f"history-{seed}", history_of(seed, COMMITS))
    texts = {
        subprocess.run(
            [sys.executable, "-c", PRINTS_THE_PLANS, repo.path, *commits],
            env={**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            check=True,
        ).stdout
        for hash_seed in ("0", "1", "2")
    }

    assert len(texts) == 1, f"seed {seed}"
