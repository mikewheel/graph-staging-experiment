"""The scripts that need no database."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("neo4j")

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_driver_loop_ends_and_says_whether_the_installed_driver_loops():
    """Either answer is right, since it depends on the release of the driver."""
    done = subprocess.run(
        [sys.executable, "scripts/driver_loop.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    answer = {0: "\nno loop: the statement ended ", 3: "\nloop: the statement has run for 5 s "}

    assert done.returncode in answer, done.stdout + done.stderr
    assert answer[done.returncode] in done.stdout
