"""Plans, determinism, squash≡fold, and the gse CLI — SPEC §8, §10. (Red until M6.)

Golden plan files live in tests/golden/ and are regenerated only by
`python tools/regen_goldens.py` — regenerating them is a reviewed act, like
editing a fixture. They pin the full wire form at once: ops in phase order,
annotations, and the emitted Cypher text (the §6 harness contract)."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from graphstage import (
    PlanFormatError,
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
from tests.support.compiler_harness import PARENT, as_bag, mini_repo, state_at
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
            "CreateNode.props must be an object of strings, numbers and booleans",
        ),
        (
            {"ops": [{"op": "SetProps", "key": "k", "set": {"a": [1]}, "unset": []}]},
            "SetProps.set must be an object of strings, numbers and booleans",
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

    assert_plain_failure(result, "no git repository at", "--repo")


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

    assert_plain_failure(run_gse("apply", str(missing), env=NO_DATABASE), f"cannot read {missing}")
    assert_plain_failure(run_gse("apply", str(not_json), env=NO_DATABASE), "not JSON")
    assert_plain_failure(run_gse("apply", str(not_a_plan), env=NO_DATABASE), "not a graphstage plan")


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


@pytest.fixture()
def vanishing_database():
    """The address of a server that agrees on a Bolt version and then drops
    the connection, as a database does when it goes away mid-session."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)

    def serve():
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return

            with connection:
                connection.recv(64)
                connection.sendall(b"\x00\x00\x04\x05")
                connection.settimeout(0.2)

                try:
                    connection.recv(4096)
                except OSError:
                    pass

    threading.Thread(target=serve, daemon=True).start()

    yield {**NO_DATABASE, "LOCAL_NEO4J_URI": f"bolt://127.0.0.1:{server.getsockname()[1]}"}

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


@pytest.mark.parametrize("database", ["unreachable", "vanishing"])
def test_cli_apply_reports_a_database_failure_on_one_line(
    fixture_repo,
    tmp_path,
    vanishing_database,
    database,
):
    pytest.importorskip("neo4j")
    env = NO_DATABASE if database == "unreachable" else vanishing_database

    result = run_gse("apply", str(planned(fixture_repo, tmp_path)), env=env)

    assert_plain_failure(result, "database at ")
    assert len(result.stderr.splitlines()) == 1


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
    from graphstage import cli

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
    from graphstage.cli import _held_interrupt

    handler = signal.getsignal(signal.SIGINT)

    with _held_interrupt() as interrupted:
        assert interrupted() is False

        signal.raise_signal(signal.SIGINT)

        assert interrupted() is True

    assert signal.getsignal(signal.SIGINT) is handler


def test_a_second_ctrl_c_ends_the_command_without_waiting():
    waits_forever = (
        "import signal\n"
        "from graphstage.cli import _held_interrupt\n"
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
    from graphstage.cli import _held_interrupt

    yielded = []

    def open_a_transaction():
        with _held_interrupt() as interrupted:
            yielded.append(interrupted)

    thread = threading.Thread(target=open_a_transaction)
    thread.start()
    thread.join()

    assert yielded == [None]
