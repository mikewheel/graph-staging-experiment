"""The plan from one commit to another turns the graph of the first into the
graph of the second.

Random histories check it for each pair of their commits, in both directions.
`GRAPHSTAGE_INVARIANT_ROUNDS` sets the number of histories, and
`GRAPHSTAGE_INVARIANT_SEED` the seed of the first one.
"""

from __future__ import annotations

import os
from collections import Counter
from itertools import permutations
from pathlib import Path

import pytest

from graphstage.compiler import Compiler
from graphstage.model import Snapshot
from graphstage.ops import StateOp, apply_ops
from graphstage.plan import read_plan, write_plan
from tests.support.commits import EDITS, Moment, commit_all, history_of

pytestmark = pytest.mark.compiler

ROUNDS = int(os.environ.get("GRAPHSTAGE_INVARIANT_ROUNDS", "30"))
FIRST = int(os.environ.get("GRAPHSTAGE_INVARIANT_SEED", "1"))
COMMITS = 7


def test_a_plan_turns_the_graph_of_one_commit_into_that_of_another(tmp_path):
    """Every seed is a history of its own. What the histories were made of is
    counted, because a history of commits that do not compile shows nothing."""
    seen = Counter()

    for seed in range(FIRST, FIRST + ROUNDS):
        check(tmp_path / f"history-{seed}", history_of(seed, COMMITS), seen, f"seed {seed}")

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
        "BLOCKED_DELETE",
        "REIDENTIFICATION_UNSUPPORTED",
        "DANGLING_REF",
        "PARSE_ERROR",
    } <= seen.keys()


def check(
    folder: Path,
    history: list[Moment],
    seen: Counter,
    where: str,
) -> None:
    """Every pair of the commits. The compiler that makes the plans has seen
    all commits before, and the graphs that they are applied to come from one
    that has seen nothing."""
    repo, commits = commit_all(folder, history)
    compiler = Compiler(repo)
    fresh = {
        commit: Compiler(repo).compile(commit)
        for commit in commits
    }

    for commit, moment in zip(commits, history):
        seen["commits"] += 1
        seen.update(moment.edits)
        compiled = compiler.compile(commit)
        assert compiled == fresh[commit], f"{where}: another graph for {commit}"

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

        if plan.errors:
            assert not plan.ops
        else:
            seen["plans without errors"] += 1
            assert apply_ops(fresh[a].graph, plan.ops) == fresh[b].graph, f"{where}: {a} -> {b}"
