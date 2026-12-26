"""The guides quote what the commands print.

Each `$` line of a code block is run, and the lines under it are compared with
what it prints: those of the tutorial in the demo repository, and those of the
README and the reference in a repository of the files that the page gives.
Every `gse` command and every `just` recipe that a guide names has to exist.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest

from graphstage import Compiler
from graphstage.__main__ import _parser
from tests.support.database import run
from tests.support.fixture_repo import COMMITS
from tests.support.guides import GSE, REPO_ROOT, Block, blocks_of, files_of, masked, written_graph
from tests.support.repos import mini_repo

pytestmark = pytest.mark.compiler

README, TUTORIAL, REFERENCE = "README.md", "docs/tutorial.md", "SPEC.md"
GUIDES = [README, "AGENTS.md", TUTORIAL, "docs/glossary.md"]


def text_of(page: str) -> str:
    return (REPO_ROOT / page).read_text(encoding="utf-8")


def replay(block: Block, repository: Path, folder: Path) -> str:
    """The block with what its commands really print, to one stream as in a
    terminal. Plan files are written to `folder`."""
    status = 0
    printed = []

    for command in re.findall(r"^\$ (.*)$", block.text, flags=re.M):
        program, *arguments = shlex.split(command)

        if command == "echo $?":
            printed.append(f"$ {command}\n{status}\n")
            continue

        if program == "gse":
            line = [*GSE, *arguments, *(["--repo", str(repository)] if arguments[0] != "apply" else [])]
        else:
            line = ["git", "-C", str(repository), *arguments]

        ran = subprocess.run(
            line,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            cwd=folder,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PYTHONIOENCODING": "utf-8"},
        )
        status = ran.returncode
        printed.append(f"$ {command}\n{ran.stdout}")

    return "".join(printed)


# --- the tutorial -------------------------------------------------------------

DATABASE = "10. The database"
SESSIONS = [
    block
    for block in blocks_of(TUTORIAL)
    if block.text.startswith("$ ") and block.section != DATABASE
]


@pytest.mark.parametrize(
    "block",
    SESSIONS,
    ids=[
        block.text.partition("\n")[0]
        for block in SESSIONS
    ],
)
def test_the_tutorial_quotes_what_a_command_prints(
    block,
    fixture_repo,
    tmp_path,
):
    assert replay(block, fixture_repo.path, tmp_path) == block.text


@pytest.mark.neo4j
def test_the_tutorial_quotes_what_the_commands_of_the_database_print(
    db,
    fixture_repo,
    tmp_path,
):
    """The blocks are one session: each starts where the one before it left
    the database. The statements between them are run as in the browser."""
    blocks = [
        block
        for block in blocks_of(TUTORIAL)
        if block.section == DATABASE
    ]
    returned = []

    for block in blocks:
        if block.language == "cypher":
            returned += [
                row.values()
                for row in run(db, block.text)
            ]
        else:
            assert masked(replay(block, fixture_repo.path, tmp_path)) == masked(block.text)

    assert returned == [["Bob Okafor", "lead"]]
    assert "returns Bob Okafor with the role lead" in text_of(TUTORIAL)


# --- the README ---------------------------------------------------------------

EDIT = ("role: owner", "role: partner")


def test_the_example_of_the_readme_gives_the_graph_and_the_plan_that_it_shows(
    tmp_path,
):
    blocks = blocks_of(README)
    files = files_of(blocks)
    (graph,) = [
        block.text
        for block in blocks
        if block.text.startswith("(")
    ]
    (plan,) = [
        block
        for block in blocks
        if block.text.startswith("$ ")
    ]
    edited = {
        path: text.replace(*EDIT)
        for path, text in files.items()
    }
    repo, first, _ = mini_repo(tmp_path / "graph", edited, parent_files=files)

    assert "changes `{}` to `{}`".format(*EDIT) in text_of(README)
    assert edited != files
    assert written_graph(Compiler(repo).compile(first)) == graph.splitlines()
    assert masked(replay(plan, tmp_path / "graph", tmp_path)) == masked(plan.text)


# --- the reference ------------------------------------------------------------

REGIONS = {
    "manifests/regions.py": """\
from graphstage import FieldIdentity, GraphRules, NodeManifest


class Graph(GraphRules):
    pass


class Regions(NodeManifest):
    label = "Region"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("regions/")
""",
    "regions/harbor.yaml": "id: region-harbor\n",
    "regions/lakes.yaml": "id: region-lakes\n",
}


def test_the_reference_quotes_what_show_prints_for_two_commits(tmp_path):
    blocks = blocks_of(REFERENCE)
    files = files_of(
        block
        for block in blocks
        if block.section == "1. The graph"
    )
    change, session = (
        block
        for block in blocks
        if block.section == "A record in two commits"
    )
    old, new = (
        "".join(re.findall(f"^[ {mark}](.*\n)", change.text, flags=re.M))
        for mark in "-+"
    )
    path = "agencies/tamberly.yaml"
    mini_repo(tmp_path / "graph", REGIONS | files | {path: new}, parent_files=REGIONS | files)

    assert old == files[path]
    assert masked(replay(session, tmp_path / "graph", tmp_path)) == masked(session.text)


def test_the_glossary_counts_the_commits_of_the_demo_repository():
    assert f"Each of its {len(COMMITS)} commits" in text_of("docs/glossary.md")


# --- every guide --------------------------------------------------------------


@pytest.mark.parametrize("page", GUIDES)
def test_every_gse_command_that_a_guide_names_parses(page):
    """Those in the text too, with a word for each `<placeholder>`."""
    text = re.sub(r'"\$\([^)]*\)"|<[^<>\n]*>', "WORD", text_of(page))
    commands = re.findall(r"(?:`|^\$ |^\.venv/bin/)gse ([^`\n;>]*)", text, flags=re.M)

    assert commands

    for command in commands:
        _parser().parse_args(shlex.split(command))


@pytest.mark.parametrize("page", GUIDES)
def test_every_just_recipe_that_a_guide_names_exists(page):
    recipes = re.findall(r"^([a-z][a-z0-9-]*)[^\n:]*:(?!=)", text_of("justfile"), flags=re.M)
    named = re.findall(r"(?:`|^)just ([a-z][a-z0-9-]*)", text_of(page), flags=re.M)

    assert set(named) <= set(recipes)
    assert named or page != README


@pytest.mark.parametrize("page", GUIDES)
def test_every_command_at_a_prompt_is_run_by_a_test(page):
    """A `$` line in another place than at the start of a block, or in another
    page, would be compared with nothing."""
    quoted = [
        command
        for block in blocks_of(page)
        if block.text.startswith("$ ")
        for command in re.findall(r"^\$ (.*)$", block.text, flags=re.M)
    ]

    assert quoted == re.findall(r"^\s*\$ (.*)$", text_of(page), flags=re.M)
    assert page in (README, TUTORIAL) or not quoted
