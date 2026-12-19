"""AGENTS.md: its commands, its example and its check script work as written.

The guide is followed by agents with nobody watching, so the tests take the
code out of the file itself: the example repository is compiled, each `gse`
command is parsed, and the check script is run against a database.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pygit2
import pytest

from graphstage import build_plan, render_plan
from graphstage.__main__ import _parser
from graphstage.db import init_ledger
from tests.support.compiler_harness import mini_repo

pytestmark = pytest.mark.compiler

REPO_ROOT = Path(__file__).resolve().parents[1]
GUIDE = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
BLOCKS = re.findall(r"^```(\w*)\n(.*?)^```$", GUIDE, flags=re.S | re.M)
FILE_HEADER = re.compile(r"# ([\w./-]+\.(?:py|ya?ml|json))")
COMMIT_ID = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{7}\b")
SETUP_FILES = {".gitignore": ".env\n.venv/\nplan.json\nplan.txt\n"}


def block_starting(text: str) -> str:
    """The one code block of the guide that starts with `text`."""
    (found,) = [
        body
        for _, body in BLOCKS
        if body.startswith(text)
    ]

    return found


def example_files() -> dict[str, str]:
    """The manifests and data files the guide gives, by the path each block
    names in its first line."""
    files = {}

    for _, body in BLOCKS:
        named = FILE_HEADER.fullmatch(body.splitlines()[0])

        if named:
            files[named.group(1)] = body

    return files


def gse_commands() -> list[str]:
    """Every `gse` command in a shell block, without its redirection."""
    lines = [
        line
        for language, body in BLOCKS
        if language == "bash"
        for line in body.splitlines()
    ]

    return [
        re.split(r" > |;", line.split(".venv/bin/gse ", 1)[1])[0]
        for line in lines
        if ".venv/bin/gse " in line
    ]


CHECK_SCRIPT = block_starting('"""Compare the Neo4j database')


def load_layout_tool():
    spec = importlib.util.spec_from_file_location(
        "check_layout",
        REPO_ROOT / "tools" / "check_layout.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    return module


# --- without a database -------------------------------------------------------


def test_the_example_compiles_to_the_plan_the_guide_quotes(tmp_path):
    files = example_files()
    repo, empty, head = mini_repo(tmp_path / "graph", {**SETUP_FILES, **files}, parent_files=SETUP_FILES)

    plan = build_plan(repo, empty, head)

    assert sorted(files) == [
        "manifests/people.py",
        "manifests/teams.py",
        "people/alice.yaml",
        "teams/analytics.yaml",
    ]
    assert render_plan(plan).splitlines()[1:] == block_starting("Phase 1").splitlines()


def test_every_gse_command_in_the_guide_parses():
    commands = gse_commands()
    parsed = []

    for command in commands:
        if command.strip() == "--help":
            continue

        arguments = shlex.split(re.sub(r'"\$\([^)]*\)"', "LEDGER", command))
        parsed.append(vars(_parser().parse_args(arguments)))

    assert len(commands) >= 5
    assert {"command": "plan", "from_ref": "empty", "to_ref": "HEAD", "repo": ".", "out": "plan.json"} in parsed
    assert {"command": "plan", "from_ref": "LEDGER", "to_ref": "HEAD", "repo": ".", "out": "plan.json"} in parsed
    assert {"command": "apply", "plan_file": None, "init": "HEAD", "repo": "."} in parsed
    assert {"command": "apply", "plan_file": "plan.json", "init": None, "repo": "."} in parsed


def test_the_guide_lists_the_error_codes_of_the_reference():
    """The codes of the guide's error table are those of SPEC §4, and each
    is one the compiler can report."""

    def codes(text: str) -> set[str]:
        return set(re.findall(r"^\| `([A-Z][A-Z_]+)` \|", text, flags=re.M))

    reference = (REPO_ROOT / "SPEC.md").read_text(encoding="utf-8")
    compiler = (REPO_ROOT / "graphstage" / "compile.py").read_text(encoding="utf-8")
    errors = codes(GUIDE.split("## Errors")[1].split("## Limits")[0])
    warnings = {"REIDENTIFICATION", "NO_MANIFESTS"}

    assert len(errors) == 8
    assert errors == codes(reference.split("## 4. Ops")[1].split("## 5. Ordering")[0]) - warnings

    for code in errors:
        assert f'"{code}"' in compiler


def test_the_check_script_follows_the_layout_rules():
    compile(CHECK_SCRIPT, "check_graph.py", "exec")

    assert load_layout_tool().check("check_graph.py", CHECK_SCRIPT) == []


def test_the_check_script_has_every_mode_the_guide_names():
    modes = set(re.findall(r"check_graph\.py (--[a-z]+)", GUIDE))

    assert modes == {"--ledger", "--reset"}

    for mode in modes:
        assert f'"{mode}" in sys.argv' in CHECK_SCRIPT


# --- against a database -------------------------------------------------------


@pytest.fixture()
def db(neo4j_driver):
    """The driver, with the database wiped before and after each test."""

    def wipe():
        with neo4j_driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")

    wipe()
    yield neo4j_driver
    wipe()


@pytest.fixture()
def loaded(db, tmp_path):
    """The guide's example repository with its check script, loaded into the
    database. Gives the folder and the id of the loaded commit."""
    folder = tmp_path / "graph"
    repo, _, head = mini_repo(folder, {**SETUP_FILES, **example_files()}, parent_files=SETUP_FILES)
    (folder / "check_graph.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    init_ledger(db, repo, head)

    return folder, str(head)


def run_check(folder: Path, *arguments: str) -> subprocess.CompletedProcess:
    """Run the check script from the repository root, as the guide says to.
    The driver fixture has put the database settings into the environment."""
    return subprocess.run(
        [sys.executable, "check_graph.py", *arguments],
        capture_output=True,
        text=True,
        cwd=folder,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )


@pytest.mark.neo4j
def test_the_check_passes_on_a_loaded_database_as_the_guide_quotes(loaded):
    folder, head = loaded

    result = run_check(folder)
    quoted = block_starting("ledger initialized at").splitlines()[1:-1]

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[0] == f"ledger  {head}"
    assert COMMIT_ID.sub("COMMIT", result.stdout).splitlines() == [
        COMMIT_ID.sub("COMMIT", line)
        for line in quoted
    ]


@pytest.mark.neo4j
def test_the_check_prints_the_commit_the_database_is_at(loaded):
    folder, head = loaded

    result = run_check(folder, "--ledger")

    assert (result.returncode, result.stdout) == (0, f"{head}\n")


@pytest.mark.neo4j
def test_the_check_reports_what_was_changed_by_hand(loaded, db):
    folder, _ = loaded
    db.execute_query("MATCH (n:_Staged {_key: 'person-alice'}) SET n.name = 'Changed', n.age = 1")
    db.execute_query("MATCH (:_Staged {_key: 'person-alice'})-[r:MEMBER_OF]->() DELETE r")
    db.execute_query("CREATE (:_Staged:Person {_key: 'person-stray', id: 'person-stray'})")

    result = run_check(folder)

    assert result.returncode == 1
    failures = [
        line
        for line in result.stdout.splitlines()
        if line.startswith("FAIL")
    ]

    assert failures == [
        "FAIL: node 'person-stray' is in the database and not in the commit",
        "FAIL: node 'person-alice': age is 1, the commit gives absent; "
        "name is 'Changed', the commit gives 'Alice Nguyen'",
        "FAIL: edge ('person-alice', 'MEMBER_OF', 'team-analytics') is missing from the database",
    ]


@pytest.mark.neo4j
def test_the_check_tells_an_integer_from_a_float(db, tmp_path):
    folder = tmp_path / "graph"
    files = {
        **SETUP_FILES,
        **example_files(),
        "teams/analytics.yaml": "id: team-analytics\nname: Analytics\nfloor: 3\n",
    }
    repo, _, head = mini_repo(folder, files, parent_files=SETUP_FILES)
    (folder / "check_graph.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    init_ledger(db, repo, head)
    db.execute_query("MATCH (n:_Staged {_key: 'team-analytics'}) SET n.floor = 3.0")

    result = run_check(folder)

    assert result.returncode == 1
    assert "FAIL: node 'team-analytics': floor is 3.0, the commit gives 3" in result.stdout


@pytest.mark.neo4j
def test_the_check_says_when_the_database_is_behind_head(loaded):
    folder, head = loaded
    subprocess.run(
        [
            "git", "-c", "user.name=guide", "-c", "user.email=guide@graph-staging.local",
            "commit", "--quiet", "--allow-empty", "-m", "later",
        ],
        cwd=folder,
        check=True,
    )

    result = run_check(folder)

    assert result.returncode == 1
    assert f"FAIL: the database is at {head[:7]} and HEAD is " in result.stdout


@pytest.mark.neo4j
def test_the_check_lists_a_file_no_manifest_matches(db, tmp_path):
    folder = tmp_path / "graph"
    files = {**SETUP_FILES, **example_files(), "places/oslo.yaml": "id: place-oslo\n"}
    repo, _, head = mini_repo(folder, files, parent_files=SETUP_FILES)
    (folder / "check_graph.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    init_ledger(db, repo, head)

    result = run_check(folder)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[3:] == [
        "files   3 data files, 1 matched by no manifest",
        "  not in the graph: places/oslo.yaml",
    ]


@pytest.mark.neo4j
def test_a_reset_removes_the_graph_and_leaves_other_data(loaded, db):
    folder, head = loaded
    db.execute_query("CREATE (:Note {text: 'kept'})")

    result = run_check(folder, "--reset")
    left = db.execute_query("MATCH (n) RETURN labels(n) AS labels").records

    assert (result.returncode, result.stdout) == (0, "deleted the graph and its ledger\n")
    assert [record["labels"] for record in left] == [["Note"]]

    unloaded = run_check(folder, "--ledger")

    assert unloaded.returncode == 1
    assert unloaded.stdout == ""
    assert "FAIL: the database has 0 ledger nodes" in unloaded.stderr

    init_ledger(db, pygit2.Repository(str(folder)), head)

    assert run_check(folder).returncode == 0

