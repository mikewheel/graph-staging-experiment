"""Plans, determinism, squash≡fold, and the gse CLI — SPEC §8, §10. (Red until M6.)

Golden plan files live in tests/golden/ and are regenerated only by
`python tools/regen_goldens.py` — regenerating them is a reviewed act, like
editing a fixture. They pin the full wire form at once: ops in phase order,
annotations, and the emitted Cypher text (the §6 harness contract)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from graphstage import (
    apply_changeset,
    build_init_plan,
    build_plan,
    compile_delta,
    diff_snapshots,
    git_delta,
    materialize,
    plan_from_json,
    plan_to_json,
)
from tests.support.compiler_harness import PARENT, as_bag, state_at
from tests.support.fixture_repo import build_fixture_repo

pytestmark = pytest.mark.compiler

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_DIR = Path(__file__).parent / "golden"

GOLDEN_LABELS = ["A1", "A3", "B2", "C4", "D2", "E1", "F1"]


def sha(fx, label: str) -> str:
    return str(fx.commits[label])


def parent_sha(fx, label: str) -> str:
    return str(fx.commits[PARENT[label]])


# --- goldens: the serialized plan is the reviewable artifact ------------------


@pytest.mark.parametrize("label", GOLDEN_LABELS)
def test_plan_json_matches_golden(label, fixture_repo):
    golden = GOLDEN_DIR / f"plan-{label}.json"
    assert golden.exists(), f"missing {golden.name}; run: python tools/regen_goldens.py"
    plan = build_plan(fixture_repo.repo, parent_sha(fixture_repo, label), sha(fixture_repo, label))
    assert plan_to_json(plan) == golden.read_text()


def test_init_plan_matches_golden(fixture_repo):
    golden = GOLDEN_DIR / "plan-init-A3.json"
    assert golden.exists(), f"missing {golden.name}; run: python tools/regen_goldens.py"
    plan = build_init_plan(fixture_repo.repo, sha(fixture_repo, "A3"))
    assert plan.from_ref is None
    assert plan_to_json(plan) == golden.read_text()


def test_plan_json_round_trips(fixture_repo):
    plan = build_plan(fixture_repo.repo, parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"))
    reread = plan_from_json(plan_to_json(plan))
    assert (reread.from_ref, reread.to_ref) == (plan.from_ref, plan.to_ref)
    assert as_bag(reread.changeset) == as_bag(plan.changeset)
    assert plan_to_json(reread) == plan_to_json(plan)


# --- determinism (SPEC §8): byte-identical plans, always ----------------------


def test_plans_are_byte_identical_across_independent_rebuilds(tmp_path):
    """Two fresh fixture builds in different directories -> the same SHAs
    (pinned elsewhere) -> byte-identical serialized plans. No dict/set
    iteration-order leakage anywhere in compile, order, emit, or serialize."""
    fx1 = build_fixture_repo(tmp_path / "one" / "people-and-teams")
    fx2 = build_fixture_repo(tmp_path / "two" / "people-and-teams")
    for label in GOLDEN_LABELS:
        one = plan_to_json(build_plan(fx1.repo, parent_sha(fx1, label), sha(fx1, label)))
        two = plan_to_json(build_plan(fx2.repo, parent_sha(fx2, label), sha(fx2, label)))
        assert one == two, label


def test_compiling_the_same_range_twice_is_stable(fixture_repo):
    args = (fixture_repo.repo, parent_sha(fixture_repo, "B2"), sha(fixture_repo, "B2"))
    assert plan_to_json(build_plan(*args)) == plan_to_json(build_plan(*args))


# --- idempotence and squash ≡ fold (SPEC §8) ----------------------------------


def test_diffing_a_snapshot_against_itself_is_empty(fixture_repo):
    snap = materialize(fixture_repo.repo, fixture_repo.commits["D2"])
    assert diff_snapshots(snap, snap) == []


def test_squash_equals_fold_over_an_incremental_range(fixture_repo):
    """`gse plan` over a multi-commit range is the production usage pattern.
    A0 -> D2 touches no manifests, so it compiles incrementally in one bite —
    and must land exactly where the per-commit fold and the oracle land."""
    repo = fixture_repo.repo
    a0, d2 = fixture_repo.commits["A0"], fixture_repo.commits["D2"]
    prev = materialize(repo, a0)
    squash = compile_delta(prev, repo, a0, d2, git_delta(repo, a0, d2))
    assert apply_changeset(prev, squash) == materialize(repo, d2)
    assert apply_changeset(prev, squash) == state_at(fixture_repo, "D2")


def test_squash_equals_fold_over_a_manifest_touching_range(fixture_repo):
    """A0 -> F1 includes manifest changes (contractors.py arrives, teams
    policy is unchanged in identity), so the squash routes through
    full-refresh mode — and must still land on the oracle."""
    repo = fixture_repo.repo
    a0, f1 = fixture_repo.commits["A0"], fixture_repo.commits["F1"]
    prev = materialize(repo, a0)
    squash = compile_delta(prev, repo, a0, f1, git_delta(repo, a0, f1))
    assert apply_changeset(prev, squash) == materialize(repo, f1)
    assert apply_changeset(prev, squash) == state_at(fixture_repo, "F1")


# --- the CLI (SPEC §10) -------------------------------------------------------


def run_gse(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "graphstage", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )


def test_cli_plan_writes_plan_json_and_exits_zero(fixture_repo, tmp_path):
    out = tmp_path / "plan.json"
    result = run_gse(
        "plan",
        parent_sha(fixture_repo, "C4"),
        sha(fixture_repo, "C4"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )
    assert result.returncode == 0, result.stderr
    expected = plan_to_json(
        build_plan(fixture_repo.repo, parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"))
    )
    assert out.read_text() == expected
    assert "MENTOR" in result.stdout  # the edge swap is visible in the human output


def test_cli_plan_is_nonzero_when_unappliable(fixture_repo, tmp_path):
    result = run_gse(
        "plan",
        sha(fixture_repo, "E2-BLOCK-1"),
        sha(fixture_repo, "E2-BLOCK-2"),
        "--repo", str(fixture_repo.path),
        "--out", str(tmp_path / "plan.json"),
    )
    assert result.returncode != 0
    assert "BLOCKED_DELETE" in result.stdout + result.stderr


def test_cli_plan_json_is_loadable(fixture_repo, tmp_path):
    out = tmp_path / "plan.json"
    result = run_gse(
        "plan",
        parent_sha(fixture_repo, "A1"),
        sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text())
    assert payload["to_ref"] == sha(fixture_repo, "A1")
    assert [op["op"] for op in payload["ops"]] == ["CreateNode", "CreateNode", "CreateEdge"]
