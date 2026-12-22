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

from graphstage import build_plan, materialize, render_plan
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


def test_the_two_models_compile_as_written(tmp_path):
    """The numbered authors of a paper, and the label that two types share."""
    files = {
        **SETUP_FILES,
        **example_files(),
        "manifests/papers.py": block_starting("# manifests/papers.py"),
        "manifests/entities.py": block_starting("# manifests/entities.py"),
        "papers/first.yaml": "id: paper-first\nauthor_1: person-alice\n",
    }
    repo, _, head = mini_repo(tmp_path / "graph", files, parent_files=SETUP_FILES)

    graph = materialize(repo, head)

    assert ("paper-first", "WRITTEN_BY", "person-alice") in graph.edges
    assert graph.nodes["person-alice"].labels == {"Entity", "Person"}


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
def test_the_check_counts_a_relationship_that_is_there_twice(loaded, db):
    folder, _ = loaded
    db.execute_query(
        "MATCH (a:_Staged {_key: 'person-alice'}), (b:_Staged {_key: 'team-analytics'}) "
        "CREATE (a)-[:MEMBER_OF]->(b)"
    )

    result = run_check(folder)

    assert result.returncode == 1
    assert "edges   2 in the database, 1 in the commit" in result.stdout
    assert (
        "FAIL: edge ('person-alice', 'MEMBER_OF', 'team-analytics') is in the database 2 times"
        in result.stdout
    )


@pytest.mark.neo4j
def test_the_check_counts_a_node_key_that_is_there_twice(loaded, db):
    """The constraint of a first load rules it out, until someone drops it."""
    folder, _ = loaded
    db.execute_query("DROP CONSTRAINT graphstage_staged_key")
    db.execute_query(
        "MATCH (n:_Staged {_key: 'person-alice'}) CREATE (twin:_Staged:Person) SET twin = properties(n)"
    )

    result = run_check(folder)

    assert result.returncode == 1
    assert "nodes   3 in the database, 2 in the commit" in result.stdout
    assert "FAIL: node 'person-alice' is in the database 2 times" in result.stdout


@pytest.mark.neo4j
def test_the_check_reports_what_no_file_gives(loaded, db):
    """One node has no key, and a label was added to a node of the graph."""
    folder, _ = loaded
    db.execute_query(
        "CREATE (:_Staged {id: 'x'})-[:KNOWS]->(:_Staged {_key: 'b'})-[:KNOWS]->(:_Staged {_key: 'c'})"
    )
    db.execute_query("MATCH (n:_Staged {_key: 'person-alice'}) SET n:Boss")
    db.execute_query("MATCH (n:_Staged {_key: 'team-analytics'}) DETACH DELETE n")

    result = run_check(folder)

    assert result.returncode == 1, result.stderr
    assert result.stdout.splitlines()[4:] == [
        "FAIL: node 'team-analytics' is missing from the database",
        "FAIL: node None is in the database and not in the commit",
        "FAIL: node 'b' is in the database and not in the commit",
        "FAIL: node 'c' is in the database and not in the commit",
        "FAIL: node 'person-alice': labels are ['Boss', 'Person'], the commit gives ['Person']",
        "FAIL: edge ('person-alice', 'MEMBER_OF', 'team-analytics') is missing from the database",
        "FAIL: edge ('b', 'KNOWS', 'c') is in the database and not in the commit",
        "FAIL: edge (None, 'KNOWS', 'b') is in the database and not in the commit",
    ]


@pytest.mark.neo4j
@pytest.mark.parametrize("arguments", [[], ["--ledger"]])
@pytest.mark.parametrize(
    "by_hand, found",
    [
        ("MATCH (m:_StagingMeta) REMOVE m.applied_ref", "1: [None]"),
        ("MATCH (m:_StagingMeta) SET m.applied_ref = ''", "1: ['']"),
        ("CREATE (:_StagingMeta)", "2: ["),
    ],
    ids=["no commit", "an empty commit", "a second node"],
)
def test_the_check_refuses_a_ledger_that_no_plan_can_start_from(
    loaded,
    db,
    by_hand,
    found,
    arguments,
):
    folder, _ = loaded
    db.execute_query(by_hand)

    result = run_check(folder, *arguments)

    assert (result.returncode, result.stdout) == (1, "")
    assert f"one ledger node with a commit, and this database has {found}" in result.stderr


@pytest.mark.neo4j
@pytest.mark.parametrize(
    "in_the_clone, problem",
    [
        (False, "does not name a commit in this repository"),
        (True, "compile failed: PARSE_ERROR(people/bob.yaml)"),
    ],
)
def test_the_check_says_why_it_cannot_build_the_graph(
    db,
    tmp_path,
    in_the_clone,
    problem,
):
    """The clone lacks the commit, or an earlier release loaded one that this
    release refuses."""
    folder = tmp_path / "graph"
    files = {**SETUP_FILES, **example_files()}
    broken = {**files, "people/bob.yaml": "id: person-bob\nid: person-bob\n"}
    repo, old, new = mini_repo(folder, broken, parent_files=files)
    (folder / "check_graph.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    init_ledger(db, repo, old)
    db.execute_query(
        "MATCH (m:_StagingMeta) SET m.applied_ref = $ref",
        ref=str(new) if in_the_clone else "1" * 40,
    )

    result = run_check(folder)
    (line,) = result.stderr.splitlines()

    assert (result.returncode, result.stdout) == (1, "")
    assert line.startswith("FAIL: cannot build the graph of the commit the database is at: ")
    assert line.endswith(problem)


@pytest.mark.neo4j
@pytest.mark.parametrize("compiles", [True, False])
def test_a_rebuild_deletes_nothing_unless_head_compiles(
    db,
    tmp_path,
    compiles,
):
    """Step 11, run as it stands in the guide."""
    folder = tmp_path / "graph"
    files = {**SETUP_FILES, **example_files()}
    bob = "id: person-bob\n" if compiles else "id: person-bob\nid: person-bob\n"
    repo, old, new = mini_repo(folder, {**files, "people/bob.yaml": bob}, parent_files=files)
    (folder / "check_graph.py").write_text(CHECK_SCRIPT, encoding="utf-8")
    init_ledger(db, repo, old)
    python = shlex.quote(sys.executable)
    commands = block_starting(".venv/bin/gse plan HEAD HEAD")
    commands = commands.replace(".venv/bin/gse", f"{python} -m graphstage")
    commands = commands.replace(".venv/bin/python", python)

    result = subprocess.run(
        ["sh", "-c", commands],
        capture_output=True,
        text=True,
        cwd=folder,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )
    left = db.execute_query("MATCH (n:_Staged) RETURN count(n) AS nodes").records[0]["nodes"]

    assert run_check(folder, "--ledger").stdout == f"{new if compiles else old}\n"
    assert left == (3 if compiles else 2)
    assert ("deleted the graph" in result.stdout) is compiles
    assert ("exit status 0" in result.stdout) is compiles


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
    assert "and this database has 0: []" in unloaded.stderr

    init_ledger(db, pygit2.Repository(str(folder)), head)

    assert run_check(folder).returncode == 0

