"""The output that the tutorial and the README quote is what the commands print.

Each ``$ gse ...`` line of a code block is run in the demo repository, and the
lines under it are compared with what it prints.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.compiler

REPO_ROOT = Path(__file__).resolve().parents[1]


def sessions(page: str) -> list[list[tuple[str, str]]]:
    """The code blocks of a page that start with a `$` prompt, each as its
    commands with the output quoted under them."""
    text = (REPO_ROOT / page).read_text(encoding="utf-8")
    found = []

    for block in re.findall(r"^```\w*\n(\$ .*?)^```$", text, flags=re.S | re.M):
        commands = re.split(r"^\$ ", block, flags=re.M)[1:]
        found.append(
            [
                tuple(command.split("\n", 1))
                for command in commands
            ]
        )

    return found


def replay(
    session: list[tuple[str, str]],
    repository: Path,
    folder: Path,
) -> list[tuple[str, str]]:
    """The session with what each command really prints, to one stream as in a
    terminal. Plan files are written to `folder`."""
    status = 0
    printed = []

    for command, _ in session:
        if command == "echo $?":
            printed.append((command, f"{status}\n"))
            continue

        program, *arguments = shlex.split(command)
        assert program == "gse"

        ran = subprocess.run(
            [sys.executable, "-m", "graphstage", *arguments, "--repo", str(repository)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            cwd=folder,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PYTHONIOENCODING": "utf-8"},
        )
        status = ran.returncode
        printed.append((command, ran.stdout))

    return printed


def named(session: list[tuple[str, str]], word: str) -> bool:
    return any(
        command.startswith(f"gse {word}")
        for command, _ in session
    )


PAGES = ["docs/tutorial.md", "README.md"]
PLANS = [
    (page, session)
    for page in PAGES
    for session in sessions(page)
    if named(session, "plan") and not named(session, "apply")
]


@pytest.mark.parametrize(
    "page, session",
    PLANS,
    ids=[
        f"{page}: {session[0][0]}"
        for page, session in PLANS
    ],
)
def test_a_quoted_plan_is_what_gse_prints(
    page,
    session,
    fixture_repo,
    tmp_path,
):
    assert replay(session, fixture_repo.path, tmp_path) == session


@pytest.mark.parametrize("page", PAGES)
def test_every_command_at_a_prompt_is_in_a_session(page):
    """One that `sessions` passes over would be compared with nothing."""
    text = (REPO_ROOT / page).read_text(encoding="utf-8")
    commands = [
        command
        for session in sessions(page)
        for command, _ in session
    ]

    assert commands == re.findall(r"^\s*\$ (.*)$", text, flags=re.M)


def test_the_quoted_history_is_that_of_the_demo_repository(fixture_repo):
    (log,) = [
        session
        for session in sessions("docs/tutorial.md")
        if session[0][0].startswith("git log")
    ]
    repo = fixture_repo.repo
    history = [
        f"{str(commit.id)[:7]} {commit.message.splitlines()[0]}"
        for commit in repo.walk(repo.branches["main"].target)
    ]

    assert log == [("git log --oneline main", "\n".join(history) + "\n")]


@pytest.mark.neo4j
def test_the_quoted_applies_are_what_gse_prints(
    neo4j_driver,
    fixture_repo,
    tmp_path,
):
    """The apply blocks of the tutorial are one session: each starts where
    the one before it left the database."""
    applies = [
        session
        for session in sessions("docs/tutorial.md")
        if named(session, "apply")
    ]
    neo4j_driver.execute_query("MATCH (n) DETACH DELETE n")

    try:
        printed = [
            replay(session, fixture_repo.path, tmp_path)
            for session in applies
        ]
    finally:
        neo4j_driver.execute_query("MATCH (n) DETACH DELETE n")

    assert len(applies) == 3
    assert printed == applies
