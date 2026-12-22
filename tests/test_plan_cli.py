"""Plans, their invariants and the `gse` command line (SPEC §8, §10).

Golden plan files live in tests/golden/ and are written by
`python tools/regen_goldens.py`. Review the diff of a regenerated golden as
closely as a change to the demo repository. A golden pins the whole file:
ops in phase order, annotations, and the Cypher text of each op (SPEC §6)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pygit2
import pytest

from graphstage import (
    ApplyError,
    CompileError,
    CompileFailed,
    CompileWarning,
    DeleteNode,
    FileContext,
    PendingEdge,
    Plan,
    PlanFormatError,
    apply_changeset,
    build_init_plan,
    build_plan,
    compile_delta,
    compile_errors,
    compile_warnings,
    diff_snapshots,
    git_delta,
    materialize,
    pending_edges,
    plan_from_json,
    plan_to_json,
)
from graphstage import __main__ as cli
from graphstage import __version__
from graphstage.db import apply_plan, cold_start, in_container
from tests.support.compiler_harness import PARENT, as_bag, mini_repo, state_at
from tests.support.fixture_repo import _tree_from_snapshot, build_fixture_repo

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


@pytest.mark.parametrize(
    "text, problem",
    [
        ("[]", "not a graphstage plan"),
        ('"plan"', "not a graphstage plan"),
        ('{"graphstage_plan": 2}', "not a graphstage plan"),
        ('{"graphstage_plan": 1}', "malformed plan"),
        ('{"graphstage_plan": 1, "ops": [{"op": "DeleteNode"}]}', "malformed plan"),
        ('{"graphstage_plan": 1, "ops": [{"op": "Frobnicate"}]}', "malformed plan"),
        ('{"graphstage_plan": 1, "ops": "none"}', "malformed plan"),
        pytest.param("[" * 200_000 + "]" * 200_000, "nested too deeply", id="deeply-nested"),
        pytest.param('{"graphstage_plan": ' + "1" * 5000 + "}", "number too long to read", id="long-integer"),
        pytest.param('{"key": "é"}'.encode("latin-1"), "not UTF-8 text", id="latin-1"),
    ],
)
def test_text_that_is_not_a_plan_is_refused_as_such(text, problem):
    with pytest.raises(PlanFormatError, match=problem):
        plan_from_json(text)


def plan_text(**changes) -> str:
    """A well-formed plan file with the given top-level fields replaced."""
    payload = {
        "graphstage_plan": 1,
        "from_ref": "1" * 40,
        "to_ref": "2" * 40,
        "ops": [],
        "pending": [],
        "warnings": [],
        "errors": [],
        "statements": [],
    }

    return json.dumps({**payload, **changes})


@pytest.mark.parametrize(
    "changes, problem",
    [
        ({"to_ref": None}, "'to_ref' must be a full commit id"),
        ({"to_ref": 7}, "'to_ref' must be a full commit id"),
        ({"to_ref": ["2" * 40]}, "'to_ref' must be a full commit id"),
        ({"to_ref": "main"}, "'to_ref' must be a full commit id"),
        ({"to_ref": "2" * 40 + "\n"}, "'to_ref' must be a full commit id"),
        ({"from_ref": 5}, "'from_ref' must be a full commit id or null"),
        ({"from_ref": ""}, "'from_ref' must be a full commit id or null"),
        ({"errors": {}}, "'errors' must be a list"),
        ({"ops": ["DeleteNode"]}, "unknown op: 'DeleteNode'"),
        ({"ops": [{"op": ["DeleteNode"], "key": "k"}]}, "unknown op"),
        (
            {"ops": [{"op": "CreateNode", "key": "k", "labels": "Thing", "props": {}}]},
            "CreateNode.labels must be a list of strings, not 'Thing'",
        ),
        (
            {"ops": [{"op": "CreateNode", "key": ["k"], "labels": [], "props": {}}]},
            "CreateNode.key must be a string",
        ),
        ({"ops": [{"op": "DeleteNode", "key": 5}]}, "DeleteNode.key must be a string, not 5"),
        (
            {"ops": [{"op": "CreateNode", "key": "k", "labels": [], "props": {"a": None}}]},
            "CreateNode.props['a'] is of type NoneType; a value must be a string, a number, "
            "a boolean or a list of one of these (key 'k')",
        ),
        (
            {"ops": [{"op": "SetProps", "key": "k", "set": {"a": [1, "b"]}, "unset": []}]},
            "SetProps.set['a'] is a list of int and str values",
        ),
        (
            {"ops": [{"op": "SetProps", "key": "k", "set": {"a": float("nan")}, "unset": []}]},
            "SetProps.set['a']: a float must be finite (no nan or inf) (key 'k')",
        ),
        (
            {"ops": [{"op": "SetProps", "key": "k", "set": {}, "unset": "a"}]},
            "SetProps.unset must be a list of strings",
        ),
        (
            {"ops": [{"op": "CreateEdge", "src": "a", "type": 1, "dst": "b"}]},
            "CreateEdge.type must be a string",
        ),
        (
            {"errors": [{"op": "CompileError", "code": "X", "subject": None, "detail": ""}]},
            "CompileError.subject must be a string",
        ),
    ],
)
def test_a_plan_with_a_field_of_the_wrong_type_is_refused(changes, problem):
    with pytest.raises(PlanFormatError) as refused:
        plan_from_json(plan_text(**changes))

    assert str(refused.value).startswith("malformed plan: ")
    assert problem in str(refused.value)


@pytest.mark.parametrize(
    "refs",
    [("main", "2" * 40), ("1" * 40, "2" * 7), ("1" * 40, None), ("1" * 40, 10**5000)],
    ids=["a branch", "an abbreviation", "None", "a number too long to print"],
)
def test_the_writer_refuses_the_refs_that_the_reader_refuses(refs):
    with pytest.raises(PlanFormatError, match="must be a full commit id"):
        plan_to_json(Plan(*refs, []))


@pytest.mark.parametrize("field", ["from_ref", "to_ref"])
def test_the_writer_names_the_type_of_a_ref_that_is_no_string(field):
    """An Oid prints as the commit id that the message asks for."""
    refs = {"from_ref": "1" * 40, "to_ref": "2" * 40, field: pygit2.Oid(hex="3" * 40)}

    with pytest.raises(PlanFormatError, match=f"'{field}' must be .*, not {'3' * 40} of type Oid$"):
        plan_to_json(Plan(**refs, changeset=[]))


def test_a_plan_keeps_the_ops_of_an_iterator():
    """Read once, a generator would leave the writer and the apply an empty
    plan."""
    ops = [DeleteNode("a"), CompileError("BLOCKED_DELETE", "a", "held")]
    plan = Plan("1" * 40, "2" * 40, iter(ops))

    assert plan_from_json(plan_to_json(plan)).changeset == ops == plan.changeset


def test_a_plan_has_the_ops_added_to_its_list_later():
    ops = []
    plan = Plan("1" * 40, "2" * 40, ops)
    ops.append(DeleteNode("a"))

    assert plan_from_json(plan_to_json(plan)).changeset == [DeleteNode("a")]


def test_a_top_level_key_of_another_tool_is_ignored():
    plan = plan_from_json(plan_text(reviewed_by={"name": "Ada"}))

    assert plan == Plan("1" * 40, "2" * 40, [])


def test_a_well_formed_plan_text_is_read(tmp_path):
    cold_start = plan_from_json(plan_text(from_ref=None))
    sha256_repo = plan_from_json(plan_text(from_ref="a" * 64, to_ref="b" * 64))

    assert (cold_start.from_ref, cold_start.to_ref) == (None, "2" * 40)
    assert (sha256_repo.from_ref, sha256_repo.to_ref) == ("a" * 64, "b" * 64)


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


def run_gse(
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "graphstage", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=None if env is None else {**os.environ, **env},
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


# --- CLI failures: one `error:` line, exit status 2 ---------------------------

"""
A database address nothing listens on. It carries credentials of its own, so
none are read from the developer's .env.
"""
NO_DATABASE = {
    "LOCAL_NEO4J_URI": "bolt://127.0.0.1:1",
    "LOCAL_NEO4J_USER": "neo4j",
    "LOCAL_NEO4J_PASSWORD": "unused",
}


THINGS_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def assert_plain_failure(
    result: subprocess.CompletedProcess,
    *fragments: str,
) -> None:
    assert result.returncode == 2, result.stderr
    assert result.stderr.startswith("error: "), result.stderr
    assert "Traceback" not in result.stderr

    for fragment in fragments:
        assert fragment in result.stderr


def test_cli_plan_names_a_ref_that_is_not_a_commit(fixture_repo, tmp_path):
    result = run_gse(
        "plan", "no-such-ref", sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(tmp_path / "plan.json"),
    )

    assert_plain_failure(result, "'no-such-ref' does not name a commit")
    assert not (tmp_path / "plan.json").exists()


def test_cli_plan_names_a_path_that_is_not_a_repository(tmp_path):
    result = run_gse("plan", "a", "b", "--repo", str(tmp_path), "--out", str(tmp_path / "plan.json"))

    assert_plain_failure(result, "cannot open a git repository at", "--repo", "not found")


def test_cli_plan_reports_a_repository_path_it_cannot_follow(tmp_path):
    loop = tmp_path / "loop"
    loop.symlink_to(loop)

    result = run_gse("plan", "a", "b", "--repo", str(loop), "--out", str(tmp_path / "plan.json"))

    assert_plain_failure(result, "cannot open a git repository at", "symbolic links")
    assert len(result.stderr.splitlines()) == 1


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file")
def test_cli_plan_reports_a_git_file_it_may_not_read(tmp_path):
    """As after a commit by root, whose objects nobody else may read."""
    files = {"manifests/things.py": THINGS_PY}
    repo, old, new = mini_repo(tmp_path / "data", files | {"things/a.yaml": "id: a\n"}, parent_files=files)
    blob = str(repo[new].tree["things"]["a.yaml"].id)
    stored = Path(repo.path) / "objects" / blob[:2] / blob[2:]
    stored.chmod(0)

    result = run_gse(
        "plan", str(old), str(new),
        "--repo", str(tmp_path / "data"),
        "--out", str(tmp_path / "plan.json"),
    )

    assert_plain_failure(result, "Permission denied")
    assert len(result.stderr.splitlines()) == 1


def test_cli_plan_says_when_the_repository_encloses_the_given_path(tmp_path):
    """Git opens the repository above a folder, whose root may hold no rules."""
    data = tmp_path / "data"
    _, old, new = mini_repo(
        data,
        {"graph/manifests/things.py": THINGS_PY, "graph/things/a.yaml": "id: a\n"},
        parent_files={"graph/manifests/things.py": THINGS_PY},
    )
    (data / "graph").mkdir()
    plan = ("plan", str(old), str(new), "--out", str(tmp_path / "plan.json"))

    inside = run_gse(*plan, "--repo", str(data / "graph"))
    at_the_root = run_gse(*plan, "--repo", str(data))

    assert inside.returncode == 0, inside.stderr
    assert inside.stderr.startswith(f"note: {str(data / 'graph')!r} is inside the repository at ")
    assert "NO_MANIFESTS" in inside.stdout
    assert at_the_root.returncode == 0, at_the_root.stderr
    assert at_the_root.stderr == ""


def test_cli_plan_reports_an_unwritable_out_path(fixture_repo, tmp_path):
    out = tmp_path / "no-such-directory" / "plan.json"
    result = run_gse(
        "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )

    assert_plain_failure(result, f"cannot write {out}")


def test_cli_plan_explains_a_starting_ref_that_does_not_compile(
    fixture_repo,
    tmp_path,
):
    """B4-DUP holds two files with one key, so there is no state to plan from."""
    result = run_gse(
        "plan", sha(fixture_repo, "B4-DUP"), sha(fixture_repo, "B2"),
        "--repo", str(fixture_repo.path),
        "--out", str(tmp_path / "plan.json"),
    )

    assert_plain_failure(result, "does not compile, so there is no state to plan from", "DUPLICATE_KEY")


def test_cli_prints_the_version_of_the_package():
    result = run_gse("--version")

    assert (result.returncode, result.stdout, result.stderr) == (0, f"graphstage {__version__}\n", "")


def test_cli_apply_needs_exactly_one_of_a_plan_file_and_init(tmp_path):
    pytest.importorskip("neo4j")

    assert_plain_failure(run_gse("apply", env=NO_DATABASE), "give a plan file or --init")
    assert_plain_failure(
        run_gse("apply", str(tmp_path / "plan.json"), "--init", "HEAD", env=NO_DATABASE),
        "either a plan file or --init",
    )


def test_cli_apply_reports_a_plan_file_it_cannot_use(tmp_path):
    pytest.importorskip("neo4j")
    missing = tmp_path / "missing.json"
    not_json = tmp_path / "not-json.json"
    not_json.write_text("ops: []\n")
    not_a_plan = tmp_path / "not-a-plan.json"
    not_a_plan.write_text('{"format": "something-else"}\n')
    long_number = tmp_path / "long-number.json"
    long_number.write_text(plan_text().replace('"ops": []', '"ops": [' + "9" * 5000 + "]"))

    assert_plain_failure(run_gse("apply", str(missing), env=NO_DATABASE), f"cannot read {missing}")
    assert_plain_failure(run_gse("apply", str(not_json), env=NO_DATABASE), "not JSON")
    assert_plain_failure(run_gse("apply", str(not_a_plan), env=NO_DATABASE), "not a graphstage plan")
    assert_plain_failure(run_gse("apply", str(long_number), env=NO_DATABASE), "a number too long to read")


def test_cli_apply_refuses_a_plan_that_would_blank_the_ledger(tmp_path):
    """Refused while the file is read, before any connection is made."""
    pytest.importorskip("neo4j")
    no_target = tmp_path / "plan.json"
    no_target.write_text(plan_text(to_ref=None))

    assert_plain_failure(
        run_gse("apply", str(no_target), env=NO_DATABASE),
        "malformed plan: 'to_ref' must be a full commit id, not None",
    )


def test_cli_apply_reports_an_unreachable_database(fixture_repo, tmp_path):
    pytest.importorskip("neo4j")
    out = tmp_path / "plan.json"
    planned = run_gse(
        "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )
    assert planned.returncode == 0, planned.stderr

    result = run_gse("apply", str(out), env=NO_DATABASE)

    assert_plain_failure(result, "database at ", "ServiceUnavailable")


@pytest.mark.parametrize("run, from_ref", [(cold_start, None), (apply_plan, "1" * 40)])
def test_a_library_caller_gets_the_drivers_error_for_an_unreachable_database(
    run,
    from_ref,
):
    neo4j = pytest.importorskip("neo4j")
    address = NO_DATABASE["LOCAL_NEO4J_URI"]

    with (
        neo4j.GraphDatabase.driver(address, auth=("neo4j", "none")) as driver,
        pytest.raises(neo4j.exceptions.DriverError),
    ):
        run(driver, Plan(from_ref, "2" * 40, []))


@pytest.fixture()
def vanishing_database():
    """The settings of a server that agrees on a Bolt version and then drops
    the connection, as a database does when it goes away mid-session, and a
    list that grows with each connection.

    In a container `gse` takes 127.0.0.1 for the host machine, and leaves
    the other loopback addresses of Linux alone."""
    address = "127.0.0.2" if in_container() else "127.0.0.1"
    taken = []
    server = socket.socket()
    server.bind((address, 0))
    server.listen(8)

    def serve():
        while True:
            try:
                connection, peer = server.accept()
            except OSError:
                return

            taken.append(peer)

            with connection:
                connection.recv(64)
                connection.sendall(b"\x00\x00\x04\x05")
                connection.settimeout(0.2)

                try:
                    connection.recv(4096)
                except OSError:
                    pass

    threading.Thread(target=serve, daemon=True).start()

    yield {**NO_DATABASE, "LOCAL_NEO4J_URI": f"bolt://{address}:{server.getsockname()[1]}"}, taken

    server.close()


def planned(fixture_repo, tmp_path) -> Path:
    out = tmp_path / "plan.json"
    result = run_gse(
        "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )
    assert result.returncode == 0, result.stderr

    return out


@pytest.mark.parametrize("init", [False, True])
@pytest.mark.parametrize("database", ["unreachable", "vanishing"])
def test_cli_apply_reports_a_database_failure_on_one_line(
    fixture_repo,
    tmp_path,
    vanishing_database,
    database,
    init,
):
    """It does so at once. The driver can spend 30 seconds on new attempts."""
    pytest.importorskip("neo4j")
    vanishing, taken = vanishing_database
    env = NO_DATABASE if database == "unreachable" else vanishing

    if init:
        target = ["--init", sha(fixture_repo, "A1"), "--repo", str(fixture_repo.path)]
    else:
        target = [str(planned(fixture_repo, tmp_path))]

    started = time.monotonic()
    result = run_gse("apply", *target, env=env)

    assert_plain_failure(result, "database at ")
    assert len(result.stderr.splitlines()) == 1
    assert time.monotonic() - started < 15
    assert bool(taken) is (database == "vanishing")


@pytest.mark.parametrize(
    "settings",
    [
        {"LOCAL_NEO4J_URI": "bolt://[::1"},
        {"LOCAL_NEO4J_URI": "bolt://127.0.0.1:notaport", "IN_CONTAINER": "1"},
        {"LOCAL_NEO4J_URI": "127.0.0.1:7687"},
        {"LOCAL_NEO4J_URI": "http://127.0.0.1:7474"},
        {"LOCAL_NEO4J_URI": "bolt://:7687"},
    ],
)
def test_cli_apply_reports_settings_it_cannot_use(
    fixture_repo,
    tmp_path,
    settings,
):
    """The driver reads an address with no host as the local machine, and
    answers an http:// one with a warning about a preview feature."""
    pytest.importorskip("neo4j")

    result = run_gse("apply", str(planned(fixture_repo, tmp_path)), env={**NO_DATABASE, **settings})

    assert_plain_failure(result, "LOCAL_NEO4J_URI")
    assert len(result.stderr.splitlines()) == 1


def test_cli_apply_reports_a_host_name_the_resolver_cannot_encode(
    fixture_repo,
    tmp_path,
):
    pytest.importorskip("neo4j")
    settings = {"LOCAL_NEO4J_URI": f"bolt://{'a' * 300}:7687"}

    result = run_gse("apply", str(planned(fixture_repo, tmp_path)), env={**NO_DATABASE, **settings})

    assert_plain_failure(result, "database at bolt://aaa")
    assert len(result.stderr.splitlines()) == 1


def test_cli_apply_reports_a_host_that_the_driver_cannot_resolve(
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
):
    """Version 5 of the driver raises a bare ValueError for one, and version 6
    an error of its own."""
    neo4j = pytest.importorskip("neo4j")
    plan = planned(fixture_repo, tmp_path)

    def session(driver, **config):
        raise ValueError("Cannot resolve address nosuchhost.invalid:7687")

    monkeypatch.setattr(neo4j.Driver, "session", session)
    monkeypatch.setenv("LOCAL_NEO4J_URI", "bolt://nosuchhost.invalid:7687")

    status = cli.main(["apply", str(plan)])
    (line,) = capsys.readouterr().err.splitlines()

    assert status == 2
    assert line.startswith("error: database at bolt://nosuchhost.invalid:7687 (user ")
    assert line.endswith(": ValueError: Cannot resolve address nosuchhost.invalid:7687")


@pytest.mark.parametrize("init", [False, True], ids=["a plan file", "a first load"])
@pytest.mark.parametrize("retryable", [True, False], ids=["retryable", "final"])
def test_cli_apply_says_to_run_again_after_a_refusal_that_the_driver_calls_retryable(
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
    retryable,
    init,
):
    """A wait for a lock that ran out is retryable, and the line then ends
    with what to do. The exit status is 2 for every refusal."""
    pytest.importorskip("neo4j")
    refusal = (
        "the database refused the lock on the ledger: no lock within 2000 millis; the "
        "transaction was rolled back, so the graph and the ledger are unchanged"
    )
    again = "; the database reports the cause as temporary, so run the same command again"

    def refuse(driver, plan, **options):
        raise ApplyError(
            refusal,
            code="Neo.TransientError.Transaction.LockAcquisitionTimeout",
            retryable=retryable,
        )

    monkeypatch.setattr("graphstage.db.apply_plan", refuse)
    monkeypatch.setattr("graphstage.db.cold_start", refuse)

    for name, value in NO_DATABASE.items():
        monkeypatch.setenv(name, value)

    if init:
        command = ["apply", "--init", sha(fixture_repo, "A1"), "--repo", str(fixture_repo.path)]
    else:
        command = ["apply", str(planned(fixture_repo, tmp_path))]

    status = cli.main(command)
    printed = capsys.readouterr()

    assert status == 2
    assert printed.out == ""
    assert printed.err == f"error: {refusal}{again if retryable else ''}\n"


@pytest.mark.parametrize(
    "name",
    ["\x1b[2J\x1b[1;1Hpwned.yaml", "a\nerror: all is well.yaml"],
    ids=["an escape sequence", "a line break"],
)
def test_cli_spells_out_control_characters_in_an_error_line(tmp_path, name):
    """A file name is bytes chosen by whoever wrote the commit. The error for
    a file whose content is missing names the file."""
    files = {"manifests/things.py": THINGS_PY, f"things/{name}": "id: a\n"}
    repo, old, new = mini_repo(tmp_path / "data", files | {"things/b.yaml": "id: b\n"}, parent_files=files)
    blob = str(repo[new].tree["things"][name].id)
    (Path(repo.path) / "objects" / blob[:2] / blob[2:]).unlink()

    result = run_gse(
        "plan", str(old), str(new),
        "--repo", str(tmp_path / "data"),
        "--out", str(tmp_path / "plan.json"),
    )

    assert_plain_failure(result, "pwned.yaml" if "pwned" in name else "all is well.yaml")
    assert "\x1b" not in result.stderr
    assert len(result.stderr.splitlines()) == 1


def test_cli_apply_reports_an_env_file_it_cannot_read(fixture_repo, tmp_path):
    """The settings file is ./.env, read from the folder the command runs in."""
    pytest.importorskip("neo4j")
    plan = planned(fixture_repo, tmp_path)
    (tmp_path / ".env").write_bytes(b"LOCAL_NEO4J_USER=caf\xe9\n")

    result = subprocess.run(
        [sys.executable, "-m", "graphstage", "apply", str(plan)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, **NO_DATABASE, "PYTHONPATH": str(REPO_ROOT)},
    )

    assert_plain_failure(result, "cannot read the database settings", "./.env")


def test_cli_init_explains_a_ref_that_does_not_compile(fixture_repo):
    """The tree is compiled before the database is contacted."""
    pytest.importorskip("neo4j")
    result = run_gse(
        "apply", "--init", sha(fixture_repo, "B4-DUP"),
        "--repo", str(fixture_repo.path),
        env=NO_DATABASE,
    )

    assert_plain_failure(result, "does not compile", "DUPLICATE_KEY")


def test_cli_init_does_not_blame_the_database_for_a_compiler_error(
    fixture_repo,
    monkeypatch,
):
    pytest.importorskip("neo4j")

    def compile_with_a_bug(repo, ref):
        raise ValueError("a bug in the compiler")

    monkeypatch.setattr(cli, "build_init_plan", compile_with_a_bug)

    with pytest.raises(ValueError, match="a bug in the compiler"):
        cli.main(["apply", "--init", sha(fixture_repo, "A1"), "--repo", str(fixture_repo.path)])


# --- CLI output: the same plan whatever the terminal ---------------------------

"""A process whose locale encoding is ASCII: the C locale, with Python's
UTF-8 mode and its coercion of the C locale both switched off."""
ASCII_LOCALE = {
    "LC_ALL": "C",
    "PYTHONUTF8": "0",
    "PYTHONCOERCECLOCALE": "0",
    "PYTHONIOENCODING": "",
}


def non_ascii_plan(tmp_path, env: dict[str, str]):
    """Plan a commit that adds one node whose key and value are not ASCII.
    Returns (result, plan_path, expected_plan_text)."""
    data = tmp_path / "data"
    repo, old, new = mini_repo(
        data,
        {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: José\nname: 名前\n"},
        parent_files={"manifests/things.py": THINGS_PY},
    )
    out = tmp_path / "plan.json"
    result = run_gse("plan", str(old), str(new), "--repo", str(data), "--out", str(out), env=env)

    return result, out, plan_to_json(build_plan(repo, str(old), str(new)))


def test_cli_plan_file_is_utf8_whatever_the_locale(tmp_path):
    result, out, expected = non_ascii_plan(tmp_path, ASCII_LOCALE)

    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == expected.encode("utf-8")
    assert "José" in expected


def test_cli_plan_prints_what_the_terminal_cannot_show_as_escapes(tmp_path):
    result, _, _ = non_ascii_plan(tmp_path, ASCII_LOCALE)

    assert result.returncode == 0, result.stderr
    assert "Phase 1 \\u2014 create nodes:" in result.stdout
    assert "+ (Jos\\xe9 :Thing) props: id, name" in result.stdout


HALF_A_PAIR_PY = '''\
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        raise ValueError("no rule for \\udc80")
'''


def test_cli_plan_writes_an_error_whose_text_utf8_cannot_encode(tmp_path):
    """A rule's own message can quote a file name that is not UTF-8, which
    reaches it as half of a surrogate pair. The plan file spells that half
    as an escape, and it reads back as the same text."""
    data = tmp_path / "data"
    _, old, new = mini_repo(
        data,
        {"manifests/things.py": HALF_A_PAIR_PY, "things/a.yaml": "id: a\n"},
        parent_files={"manifests/things.py": HALF_A_PAIR_PY},
    )
    out = tmp_path / "plan.json"

    result = run_gse("plan", str(old), str(new), "--repo", str(data), "--out", str(out))

    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "no rule for \\udc80" in result.stdout

    (error,) = compile_errors(plan_from_json(out.read_text(encoding="utf-8")).changeset)

    assert "no rule for \udc80" in error.detail


def test_cli_apply_reads_the_plan_file_as_utf8_whatever_the_locale(tmp_path):
    """The plan is read, and the command gets as far as the database."""
    pytest.importorskip("neo4j")
    planned, out, _ = non_ascii_plan(tmp_path, {})
    assert planned.returncode == 0, planned.stderr

    result = run_gse("apply", str(out), env={**ASCII_LOCALE, **NO_DATABASE})

    assert_plain_failure(result, "database at ", "ServiceUnavailable")


def test_cli_apply_refuses_a_plan_file_that_is_not_utf8(tmp_path):
    pytest.importorskip("neo4j")
    latin_1 = tmp_path / "latin-1.json"
    latin_1.write_bytes('{"key": "José"}'.encode("latin-1"))

    assert_plain_failure(run_gse("apply", str(latin_1), env=NO_DATABASE), "is not UTF-8 text")


def run_gse_unread(
    *args: str,
    stderr_too: bool = False,
) -> subprocess.CompletedProcess:
    """Run gse with stdout on a pipe whose reader has already gone, as when
    `gse plan a b | head` has printed its ten lines."""
    reader, writer = os.pipe()
    os.close(reader)

    try:
        return subprocess.run(
            [sys.executable, "-m", "graphstage", *args],
            stdout=writer,
            stderr=writer if stderr_too else subprocess.PIPE,
            text=True,
            cwd=REPO_ROOT,
        )
    finally:
        os.close(writer)


def test_cli_plan_outlives_its_reader(fixture_repo, tmp_path):
    out = tmp_path / "plan.json"
    result = run_gse_unread(
        "plan", parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )

    assert result.returncode == 0
    assert result.stderr == ""
    assert out.read_text() == plan_to_json(
        build_plan(fixture_repo.repo, parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"))
    )


def test_cli_plan_keeps_its_exit_status_when_nobody_reads_either_stream(
    fixture_repo,
    tmp_path,
):
    out = tmp_path / "plan.json"
    result = run_gse_unread(
        "plan", sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
        stderr_too=True,
    )

    assert result.returncode == 2
    assert "BLOCKED_DELETE" in out.read_text()


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full, which Linux has")
def test_cli_plan_writes_the_plan_before_it_prints(fixture_repo, tmp_path):
    """A full disk under stdout fails the command and leaves the plan whole."""
    out = tmp_path / "plan.json"

    with open("/dev/full", "w") as full:
        result = subprocess.run(
            [
                sys.executable, "-m", "graphstage",
                "plan", parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"),
                "--repo", str(fixture_repo.path),
                "--out", str(out),
            ],
            stdout=full,
            stderr=subprocess.PIPE,
            text=True,
            cwd=REPO_ROOT,
        )

    assert_plain_failure(result, "cannot write to standard output")
    assert out.read_text() == plan_to_json(
        build_plan(fixture_repo.repo, parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"))
    )


# --- Ctrl-C --------------------------------------------------------------------


def test_cli_reports_an_interrupt_in_one_line(
    fixture_repo,
    tmp_path,
    monkeypatch,
    capsys,
):
    """Ctrl-C while compiling."""

    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "build_plan", interrupted)
    out = tmp_path / "plan.json"

    status = cli.main(
        ["plan", sha(fixture_repo, "A0"), sha(fixture_repo, "A1"),
         "--repo", str(fixture_repo.path), "--out", str(out)]
    )

    assert status == 130
    assert capsys.readouterr().err == "error: interrupted\n"
    assert not out.exists()


def test_ctrl_c_is_held_while_a_transaction_is_open():
    from graphstage.__main__ import _held_interrupt

    handler = signal.getsignal(signal.SIGINT)

    with _held_interrupt() as interrupted:
        assert interrupted() is False

        signal.raise_signal(signal.SIGINT)

        assert interrupted() is True

    assert signal.getsignal(signal.SIGINT) is handler


def test_ctrl_c_goes_back_to_the_default_after_a_handler_python_cannot_name(
    monkeypatch,
):
    """`signal.signal` returns None for a handler that was installed outside
    Python, and does not take None back."""
    installed = []

    def records(signum, handler):
        installed.append(handler)

    monkeypatch.setattr(cli.signal, "signal", records)

    with cli._held_interrupt():
        pass

    assert installed[-1] is signal.SIG_DFL


def test_a_second_ctrl_c_ends_the_command_without_waiting():
    waits_forever = (
        "import signal\n"
        "from graphstage.__main__ import _held_interrupt\n"
        "\n"
        "with _held_interrupt():\n"
        "    signal.raise_signal(signal.SIGINT)\n"
        "    signal.raise_signal(signal.SIGINT)\n"
        "    print('still waiting')\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", waits_forever],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 130
    assert result.stdout == ""
    assert result.stderr.startswith("error: interrupted twice: quit without waiting for the database")
    assert len(result.stderr.splitlines()) == 1


def test_ctrl_c_is_not_held_off_the_main_thread():
    """Python delivers signals to the main thread, so another thread has
    nothing to hold and gets no function to ask."""
    from graphstage.__main__ import _held_interrupt

    yielded = []

    def open_a_transaction():
        with _held_interrupt() as interrupted:
            yielded.append(interrupted)

    thread = threading.Thread(target=open_a_transaction)
    thread.start()
    thread.join()

    assert yielded == [None]


# --- CLI: what the one-line errors say, which repositories open, failed writes ---

# --- a ref that does not compile: every error with its subject and detail -------


def errors_of(fixture_repo, label: str):
    with pytest.raises(CompileFailed) as failure:
        materialize(fixture_repo.repo, sha(fixture_repo, label))

    return failure.value.errors


def test_cli_plan_lists_the_errors_of_a_starting_ref_in_full(
    fixture_repo,
    tmp_path,
):
    """B4-DUP has two files with one key. The line names the key and both
    files, which is what the author has to go and fix."""
    (error,) = errors_of(fixture_repo, "B4-DUP")

    result = run_gse(
        "plan", sha(fixture_repo, "B4-DUP"), sha(fixture_repo, "B2"),
        "--repo", str(fixture_repo.path),
        "--out", str(tmp_path / "plan.json"),
    )

    assert_plain_failure(result)
    assert result.stderr.splitlines()[1:] == [f"  x DUPLICATE_KEY {error.subject}: {error.detail}"]
    assert ".yaml" in error.detail


def test_cli_init_lists_the_errors_of_its_ref_in_full(fixture_repo):
    pytest.importorskip("neo4j")
    (error,) = errors_of(fixture_repo, "B4-DUP")

    result = run_gse(
        "apply", "--init", sha(fixture_repo, "B4-DUP"),
        "--repo", str(fixture_repo.path),
        env=NO_DATABASE,
    )

    assert_plain_failure(result)
    assert result.stderr.splitlines()[1:] == [f"  x DUPLICATE_KEY {error.subject}: {error.detail}"]


# --- refs git cannot resolve to a commit ----------------------------------------


@pytest.mark.parametrize(
    "ref",
    [
        "main..topic",      # a range, which `git log` takes and `gse plan` does not
        "HEAD^{tree}",      # names a tree
        "HEAD:things/a.yaml",  # names a file
        "",
    ],
)
def test_cli_plan_names_a_ref_git_cannot_resolve_to_a_commit(tmp_path, ref):
    data = tmp_path / "data"
    _, _, new = mini_repo(data, {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: a\n"})

    result = run_gse("plan", ref, str(new), "--repo", str(data), "--out", str(tmp_path / "plan.json"))

    assert_plain_failure(result, f"{ref!r} does not name a commit")
    assert len(result.stderr.splitlines()) == 1


# --- repositories ---------------------------------------------------------------


def bare_repo(dest: Path):
    """A bare repository with a rules-only commit and one that adds a node."""
    repo = pygit2.init_repository(str(dest), bare=True, initial_head="main")
    sig = pygit2.Signature("mini", "mini@graph-staging.local", 1_767_225_600, 0)
    rules = {"manifests/things.py": THINGS_PY}
    old = repo.create_commit(None, sig, sig, "parent", _tree_from_snapshot(repo, rules), [])
    new = repo.create_commit(
        "refs/heads/main", sig, sig, "head",
        _tree_from_snapshot(repo, rules | {"things/a.yaml": "id: a\n"}),
        [old],
    )

    return repo, old, new


def test_a_bare_repository_compiles(tmp_path):
    """A mirror on a build server has no working directory."""
    repo, old, new = bare_repo(tmp_path / "data.git")

    assert repo.workdir is None
    assert set(materialize(repo, new).nodes) == {"a"}
    assert [
        type(op).__name__
        for op in build_plan(repo, str(old), str(new)).changeset
    ] == ["CreateNode"]


def test_cli_plan_opens_a_bare_repository(tmp_path):
    repo, old, new = bare_repo(tmp_path / "data.git")
    out = tmp_path / "plan.json"

    result = run_gse("plan", str(old), str(new), "--repo", str(tmp_path / "data.git"), "--out", str(out))

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert out.read_text(encoding="utf-8") == plan_to_json(build_plan(repo, str(old), str(new)))


def test_cli_plan_says_nothing_when_given_the_git_folder_itself(tmp_path):
    """`--repo data/.git` names the repository, not a folder inside it."""
    data = tmp_path / "data"
    _, old, new = mini_repo(
        data,
        {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: a\n"},
        parent_files={"manifests/things.py": THINGS_PY},
    )

    result = run_gse(
        "plan", str(old), str(new), "--repo", str(data / ".git"), "--out", str(tmp_path / "plan.json")
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


# --- writes that fail -----------------------------------------------------------


def test_cli_plan_writes_the_plan_before_it_prints_on_any_system(
    fixture_repo,
    tmp_path,
):
    """Standard output opened for reading refuses every write, on any
    system, the way a full disk does on Linux. The command fails and the
    plan file is whole."""
    out = tmp_path / "plan.json"

    with open(os.devnull, "r") as unwritable:
        result = subprocess.run(
            [
                sys.executable, "-m", "graphstage",
                "plan", parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"),
                "--repo", str(fixture_repo.path),
                "--out", str(out),
            ],
            stdout=unwritable,
            stderr=subprocess.PIPE,
            text=True,
            cwd=REPO_ROOT,
        )

    assert_plain_failure(result, "cannot write to standard output")
    assert out.read_text() == plan_to_json(
        build_plan(fixture_repo.repo, parent_sha(fixture_repo, "C4"), sha(fixture_repo, "C4"))
    )


def test_cli_plan_still_prints_the_plan_it_could_not_write(
    fixture_repo,
    tmp_path,
):
    out = tmp_path / "no-such-directory" / "plan.json"

    result = run_gse(
        "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path),
        "--out", str(out),
    )

    assert_plain_failure(result, f"cannot write {out}")
    assert result.stdout.splitlines()[0].startswith("Plan: ")
    assert result.stdout.splitlines()[-1].startswith("Summary: 3 op(s)")
    assert "wrote" not in result.stdout


def test_cli_plan_says_where_it_wrote_the_plan_and_that_errors_block_it(
    fixture_repo,
    tmp_path,
):
    out = tmp_path / "plan.json"

    written = run_gse(
        "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
        "--repo", str(fixture_repo.path), "--out", str(out),
    )
    blocked = run_gse(
        "plan", sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"),
        "--repo", str(fixture_repo.path), "--out", str(out),
    )

    assert written.stdout.endswith(f"\n\nwrote {out}\n")
    assert written.stderr == ""
    assert blocked.returncode == 2
    assert blocked.stderr == "plan is UNAPPLIABLE: fix the errors above and re-plan\n"


# --- `gse apply` before it reaches the database ---------------------------------


def test_cli_apply_says_how_to_install_the_driver_it_lacks(tmp_path):
    """`pip install graphstage` leaves the Neo4j driver out. Python finds no
    module named neo4j here because the entry in sys.modules is None."""
    without_the_driver = (
        "import sys\n"
        "sys.modules['neo4j'] = None\n"
        "from graphstage.__main__ import main\n"
        f"sys.exit(main(['apply', {str(tmp_path / 'plan.json')!r}]))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", without_the_driver],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )

    assert_plain_failure(result, "gse apply needs the Neo4j driver", 'pip install "graphstage[apply]"')
    assert len(result.stderr.splitlines()) == 1


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file")
def test_cli_apply_reports_an_env_file_it_may_not_read(fixture_repo, tmp_path):
    pytest.importorskip("neo4j")
    plan = planned(fixture_repo, tmp_path)
    (tmp_path / ".env").write_text("LOCAL_NEO4J_USER=someone\n")
    (tmp_path / ".env").chmod(0)

    try:
        result = subprocess.run(
            [sys.executable, "-m", "graphstage", "apply", str(plan)],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={**os.environ, **NO_DATABASE, "PYTHONPATH": str(REPO_ROOT)},
        )
    finally:
        (tmp_path / ".env").chmod(0o600)

    assert_plain_failure(result, "cannot read the database settings", "Permission denied")
    assert len(result.stderr.splitlines()) == 1


def test_cli_apply_refuses_an_unappliable_plan_file(fixture_repo, tmp_path):
    """The plan `gse plan` wrote with exit status 2 carries its errors, and
    `gse apply` refuses it before it contacts the database."""
    pytest.importorskip("neo4j")
    out = tmp_path / "plan.json"
    blocked = run_gse(
        "plan", sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"),
        "--repo", str(fixture_repo.path), "--out", str(out),
    )
    assert blocked.returncode == 2

    result = run_gse("apply", str(out), env=NO_DATABASE)

    assert_plain_failure(result, "plan is unappliable: BLOCKED_DELETE")
    assert len(result.stderr.splitlines()) == 1


# --- CLI: a stdout that is no terminal stream, an object the repository lacks ---

def test_main_prints_to_a_stdout_that_cannot_be_reconfigured(
    fixture_repo,
    tmp_path,
):
    """A caller that captures the plan with `redirect_stdout(io.StringIO())`,
    or a notebook, gives `main` a stdout with no `reconfigure`."""
    out = tmp_path / "plan.json"
    captured = io.StringIO()

    with contextlib.redirect_stdout(captured):
        status = cli.main(
            [
                "plan", parent_sha(fixture_repo, "A1"), sha(fixture_repo, "A1"),
                "--repo", str(fixture_repo.path),
                "--out", str(out),
            ]
        )

    assert status == 0
    assert captured.getvalue().startswith("Plan: ")
    assert captured.getvalue().endswith(f"\nwrote {out}\n")


def test_cli_plan_reports_a_missing_object_on_one_line(tmp_path):
    """A blobless clone lacks the old commit's files. The command says which
    one and why, and writes no plan."""
    data = tmp_path / "data"
    parent = {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: a\n"}
    repo, old, new = mini_repo(data, parent | {"things/a.yaml": "id: a\nsize: 3\n"}, parent_files=parent)
    blob = repo[old].tree["things/a.yaml"].id
    (Path(repo.path) / "objects" / str(blob)[:2] / str(blob)[2:]).unlink()
    out = tmp_path / "plan.json"

    result = run_gse("plan", str(old), str(new), "--repo", str(data), "--out", str(out))

    assert_plain_failure(result, "things/a.yaml: git object", "partial clone")
    assert len(result.stderr.splitlines()) == 1
    assert not out.exists()


REFUSES_THE_FIRST_FILE_PY = '''\
import sys

from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        asked = sys.modules.setdefault("_things_asked", [])
        asked.append(ctx.path)

        return len(asked) > 1 and ctx.path.startswith("things/")
'''

ACCEPTS_AN_ID_ONCE_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")
    seen = set()

    def matches(self, ctx):
        key = ctx.data()["id"]
        is_new = key not in self.seen
        self.seen.add(key)

        return is_new
'''


@pytest.mark.parametrize(
    "manifest, change",
    [
        (REFUSES_THE_FIRST_FILE_PY, {"things/b.yaml": "id: b\n"}),
        (ACCEPTS_AN_ID_ONCE_PY, {"things/a.yaml": "id: a\nsize: 2\n"}),
    ],
    ids=["refuses the first file", "accepts an id once"],
)
def test_cli_plan_names_a_file_whose_manifest_gives_two_answers(
    tmp_path,
    manifest,
    change,
):
    """`gse plan` evaluates the starting commit, then the range, and these
    predicates answer differently the second time."""
    data = tmp_path / "data"
    parent = {"manifests/things.py": manifest, "things/a.yaml": "id: a\n"}
    _, old, new = mini_repo(data, parent | change, parent_files=parent)
    out = tmp_path / "plan.json"

    result = run_gse("plan", str(old), str(new), "--repo", str(data), "--out", str(out))

    assert_plain_failure(
        result,
        "'things/a.yaml'",
        "under things.Things",
        "a manifest gave two answers for one file, which SPEC ",
        " rules out, or that graph is of another commit",
    )
    assert len(result.stderr.splitlines()) == 1
    assert not out.exists()


def test_a_context_with_no_tree_answers_tree_queries():
    """A rule author's own test builds a FileContext from a path and a text,
    and calls a predicate that asks about the tree."""
    ctx = FileContext("things/a.yaml", "id: a\n")

    assert ctx.exists("flags/on.yaml") is False
    assert ctx.children("things") == []


# --- CLI: a stderr the command cannot use -------------------------------------

needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="closes and reopens file descriptors")


def blocked_plan(fixture_repo, tmp_path) -> list[str]:
    """A plan that is written, and then reported as unappliable on stderr
    with exit status 2."""
    return [
        sys.executable, "-m", "graphstage",
        "plan", sha(fixture_repo, "E2-BLOCK-1"), sha(fixture_repo, "E2-BLOCK-2"),
        "--repo", str(fixture_repo.path),
        "--out", str(tmp_path / "plan.json"),
    ]


@needs_posix
def test_cli_plan_carries_on_when_stderr_refuses_the_write(tmp_path):
    """Standard error opened for reading refuses every write, as a full disk
    under `2> log` does. `--repo` names a folder inside the repository, so
    the command has a note for stderr. The note is lost, and the plan is
    written and printed with exit status 0 all the same."""
    data = tmp_path / "data"
    rules = {"manifests/things.py": THINGS_PY}
    repo, old, new = mini_repo(data, rules | {"things/a.yaml": "id: a\n"}, parent_files=rules)
    (data / "things").mkdir()
    out = tmp_path / "plan.json"

    with open(os.devnull, "r") as unwritable:
        result = subprocess.run(
            [
                sys.executable, "-m", "graphstage",
                "plan", str(old), str(new),
                "--repo", str(data / "things"),
                "--out", str(out),
            ],
            stdout=subprocess.PIPE,
            stderr=unwritable,
            text=True,
            cwd=REPO_ROOT,
        )

    assert result.returncode == 0
    assert result.stdout.splitlines()[0].startswith("Plan: ")
    assert result.stdout.splitlines()[-1] == f"wrote {out}"
    assert out.read_text(encoding="utf-8") == plan_to_json(build_plan(repo, str(old), str(new)))


@needs_posix
def test_cli_plan_keeps_errors_out_of_stdout_when_stderr_is_closed(
    fixture_repo,
    tmp_path,
):
    """`gse plan a b 2>&- > plan.txt`: Python starts with no stderr at all.
    What belongs there is dropped. It does not turn up in stdout."""
    result = subprocess.run(
        blocked_plan(fixture_repo, tmp_path),
        stdout=subprocess.PIPE,
        text=True,
        cwd=REPO_ROOT,
        preexec_fn=lambda: os.close(2),
    )

    assert result.returncode == 2
    assert result.stdout.splitlines()[-1] == f"wrote {tmp_path / 'plan.json'}"
    assert "UNAPPLIABLE: fix the errors above" not in result.stdout


# --- the plan file: what plan_from_json gives back and refuses ----------------

FROM, TO = "1" * 40, "2" * 40


def test_a_plan_file_keeps_its_errors_warnings_and_open_obligations():
    """A plan that carries an error is unappliable. Read back from its file
    it has to carry the same error, or `gse apply` would run it."""
    error = CompileError("BLOCKED_DELETE", "platform", "1 dependent edge(s)")
    warning = CompileWarning("REIDENTIFICATION", "people/bob.yaml", "identity key edited in place")
    pending = PendingEdge("bob", "MEMBER_OF", "mna")
    plan = Plan(FROM, TO, [DeleteNode("zed"), error, warning, pending])

    reread = plan_from_json(plan_to_json(plan))

    assert compile_errors(reread.changeset) == [error]
    assert compile_warnings(reread.changeset) == [warning]
    assert pending_edges(reread.changeset) == [pending]


@pytest.mark.parametrize("section", ["ops", "pending", "warnings", "errors"])
def test_a_plan_file_without_one_of_its_sections_is_refused(section):
    payload = json.loads(plan_text())
    del payload[section]

    with pytest.raises(PlanFormatError, match=f"malformed plan: it has no '{section}'"):
        plan_from_json(json.dumps(payload))


"""
One wrong value for every field of every op. `gse apply` sends keys and
property maps to the database as they are and writes labels and types into
the query text, so a number, a null or a list in any of them has to be
refused while the file is read.
"""
WRONG_FIELDS = [
    ("ops", {"op": "CreateNode", "key": "k", "labels": [5], "props": {}}, "CreateNode.labels"),
    ("ops", {"op": "CreateNode", "key": "k", "labels": [], "props": []}, "CreateNode.props"),
    ("ops", {"op": "CreateNode", "key": "k", "labels": [], "props": "none"}, "CreateNode.props"),
    ("ops", {"op": "CreateNode", "key": "k", "labels": [], "props": 7}, "CreateNode.props"),
    ("ops", {"op": "SetProps", "key": 5, "set": {}, "unset": []}, "SetProps.key"),
    ("ops", {"op": "SetProps", "key": "k", "set": ["a"], "unset": []}, "SetProps.set"),
    ("ops", {"op": "SetProps", "key": "k", "set": {}, "unset": [None]}, "SetProps.unset"),
    ("ops", {"op": "AddLabel", "key": None, "label": "Thing"}, "AddLabel.key"),
    ("ops", {"op": "AddLabel", "key": "k", "label": 5}, "AddLabel.label"),
    ("ops", {"op": "RemoveLabel", "key": 5, "label": "Thing"}, "RemoveLabel.key"),
    ("ops", {"op": "RemoveLabel", "key": "k", "label": ["Thing"]}, "RemoveLabel.label"),
    ("ops", {"op": "CreateEdge", "src": 1, "type": "R", "dst": "b"}, "CreateEdge.src"),
    ("ops", {"op": "CreateEdge", "src": "a", "type": "R", "dst": 2}, "CreateEdge.dst"),
    ("ops", {"op": "DeleteEdge", "src": None, "type": "R", "dst": "b"}, "DeleteEdge.src"),
    ("ops", {"op": "DeleteEdge", "src": "a", "type": ["R"], "dst": "b"}, "DeleteEdge.type"),
    ("ops", {"op": "DeleteEdge", "src": "a", "type": "R", "dst": {"key": "b"}}, "DeleteEdge.dst"),
    ("pending", {"op": "PendingEdge", "src": 1, "type": "R", "dst_ref": "b"}, "PendingEdge.src"),
    ("pending", {"op": "PendingEdge", "src": "a", "type": None, "dst_ref": "b"}, "PendingEdge.type"),
    ("pending", {"op": "PendingEdge", "src": "a", "type": "R", "dst_ref": 2}, "PendingEdge.dst_ref"),
    ("warnings", {"op": "CompileWarning", "code": 1, "subject": "s", "detail": "d"}, "CompileWarning.code"),
    ("warnings", {"op": "CompileWarning", "code": "C", "subject": "s", "detail": None}, "CompileWarning.detail"),
    ("errors", {"op": "CompileError", "code": None, "subject": "s", "detail": "d"}, "CompileError.code"),
    ("errors", {"op": "CompileError", "code": "C", "subject": "s", "detail": ["d"]}, "CompileError.detail"),
]


@pytest.mark.parametrize(
    "section, op, named",
    WRONG_FIELDS,
    ids=[
        f"{named}={op[named.split('.')[1]]!r}"
        for _, op, named in WRONG_FIELDS
    ],
)
def test_every_field_of_every_op_is_type_checked(section, op, named):
    with pytest.raises(PlanFormatError) as refused:
        plan_from_json(plan_text(**{section: [op]}))

    assert f"malformed plan: {named} must be " in str(refused.value)


@pytest.mark.parametrize(
    "op, named",
    [
        ({"op": "CreateNode", "labels": [], "props": {}}, "CreateNode has no 'key'"),
        ({"op": "SetProps", "key": "k", "set": {}}, "SetProps has no 'unset'"),
        ({"op": "CreateEdge", "src": "a", "type": "R"}, "CreateEdge has no 'dst'"),
    ],
)
def test_a_missing_field_is_reported_with_the_op_it_belongs_to(op, named):
    with pytest.raises(PlanFormatError) as refused:
        plan_from_json(plan_text(ops=[op]))

    assert str(refused.value) == f"malformed plan: {named}"


@pytest.mark.parametrize(
    "field, value",
    [
        ("to_ref", "2222222"),
        ("to_ref", "2" * 39),
        ("to_ref", "2" * 41),
        ("to_ref", "A" * 40),
        ("from_ref", "1111111"),
        ("from_ref", "1" * 63),
    ],
)
def test_a_ref_that_is_not_a_full_commit_id_is_refused(field, value):
    """`gse plan` writes full ids and the ledger is compared with them as
    text, so an abbreviated id written to the ledger matches no later plan."""
    with pytest.raises(PlanFormatError, match=f"'{field}' must be a full commit id"):
        plan_from_json(plan_text(**{field: value}))


def test_a_refused_value_is_quoted_briefly():
    with pytest.raises(PlanFormatError) as refused:
        plan_from_json(plan_text(ops=[{"op": "DeleteNode", "key": ["k" * 5000]}]))

    assert len(str(refused.value)) < 200


def test_every_error_the_package_raises_is_a_graphstage_error():
    """A caller that catches GraphStageError catches all of them, as the
    command does to print one line."""
    from graphstage import errors

    raised = [
        value
        for value in vars(errors).values()
        if isinstance(value, type) and value.__module__ == errors.__name__
    ]

    assert len(raised) >= 14
    assert all(
        issubclass(error, errors.GraphStageError)
        for error in raised
    )


def test_a_plan_format_error_is_still_a_value_error():
    """`plan_from_json` raised ValueError before it had an error of its own,
    and callers that catch ValueError keep working."""
    with pytest.raises(ValueError):
        plan_from_json("{}")

    with pytest.raises(ValueError):
        plan_from_json("not json")
