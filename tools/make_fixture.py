"""Build the demo repository, to browse it and to run `gse` in it.

    python tools/make_fixture.py [folder]

The default folder is fixtures/people-and-teams. What is there is deleted
first. The commits are declared in tests/support/fixture_repo.py, and have the
same ids on every machine.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tests.support.fixture_repo import COMMITS, DEFAULT_DEST, build_fixture_repo  # noqa: E402


def main(argv: list[str]) -> None:
    demo = build_fixture_repo(argv[1] if len(argv) > 1 else DEFAULT_DEST)
    print(f"built {demo.path}\n")

    for commit in COMMITS:
        print(f"  {str(demo.commits[commit.label])[:7]}  {commit.branch:<16}  {commit.label}: {commit.message}")

    print(f"\n  cd {demo.path}\n  git log --oneline --graph --all")


if __name__ == "__main__":
    main(sys.argv)
