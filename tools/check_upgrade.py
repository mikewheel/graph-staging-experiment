"""Check that the repository and the graph of an earlier release work with the
code of this checkout.

    python tools/check_upgrade.py [tag]

The earlier release, by default the last one, is installed beside this
checkout. It loads each commit of its own demo repository, and this checkout
compares the graph with the commit each time. Then this checkout loads a later
commit on a graph that the earlier release left.

The database is the one that the settings name. It has to hold no graph of
graphstage, and holds none afterwards.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WITH_THIS_CODE = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}


class Failed(Exception):
    """A command that ended with another status than 0."""


def run(*command: str | Path, **options: object) -> str:
    """What a command prints."""
    done = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **options,
    )

    if done.returncode != 0:
        words = " ".join(map(str, command))

        raise Failed(f"{done.stdout}\n`{words}` ended with status {done.returncode}")

    return done.stdout.strip()


def installed(tag: str, folder: Path) -> tuple[Path, Path]:
    """The programs of a release and its demo repository, both in `folder`."""
    source, programs, demo = folder / "source", folder / "env" / "bin", folder / "demo"
    run("git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--branch", tag, REPO_ROOT, source)
    run(sys.executable, "-m", "venv", folder / "env")
    run(programs / "pip", "install", "--quiet", f"{source}[apply]")
    run(programs / "python", source / "tools" / "make_fixture.py", demo)

    return programs, demo


def check(programs: Path, demo: Path) -> None:
    before = partial(run, programs / "gse", cwd=demo)
    now = partial(run, sys.executable, "-m", "graphstage", cwd=demo, env=WITH_THIS_CODE)
    commits = run("git", "rev-list", "--reverse", "main", cwd=demo).split()
    third = len(commits) // 3

    try:
        for commit in commits:
            try:
                before("load", commit)
            except Failed:  # The commit gives a record another key, so it is loaded from nothing.
                before("clear")
                before("load", commit)

            print(now("check").splitlines()[0])

        before("clear")
        before("load", commits[third])
        print(now("load", commits[-third]))
        print(now("check", "--fresh"))
    finally:
        now("clear")


def main(argv: list[str]) -> None:
    last = ("git", "describe", "--tags", "--abbrev=0", "--match", "v*")
    tag = argv[1] if len(argv) > 1 else run(*last, cwd=REPO_ROOT)
    ledger = subprocess.run(
        [sys.executable, "-m", "graphstage", "ledger"],
        env=WITH_THIS_CODE,
        capture_output=True,
        text=True,
    )

    if ledger.returncode != 2:  # The status 2 is that of a database without a graph.
        raise SystemExit(f"the database holds a graph, at {ledger.stdout or ledger.stderr}")

    print(f"from {tag} to this checkout")

    with tempfile.TemporaryDirectory() as folder:
        try:
            check(*installed(tag, Path(folder)))
        except Failed as failed:
            raise SystemExit(str(failed)) from None


if __name__ == "__main__":
    main(sys.argv)
