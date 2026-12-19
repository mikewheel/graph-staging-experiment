"""Build both variants of the demo repository (SPEC §9).

The commits are declared in tests/support/fixture_repo.py, which the tests
import. This tool builds both variants side by side for browsing and for
running `gse` against them.

    python tools/make_fixture.py [dest_root]

builds, under dest_root (default: fixtures/):

    people-and-teams                People declares FieldIdentity("id")
    people-and-teams-path-identity  People declares no identity, so people
                                    are keyed by PathIdentity

Both variants stage the same commits with the same timestamps and differ in
one file, manifests/people.py. A build gives the same commit ids on any
machine, which a test pins. To change the repositories, edit
tests/support/fixture_repo.py and run the tool again.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tests.support.fixture_repo import SPECS, build_fixture_repo  # noqa: E402

VARIANTS: list[tuple[str, str | None]] = [
    ("people-and-teams", "id"),
    ("people-and-teams-path-identity", None),
]


def main(argv: list[str]) -> None:
    dest_root = Path(argv[1]) if len(argv) > 1 else REPO_ROOT / "fixtures"

    for name, people_identity in VARIANTS:
        fx = build_fixture_repo(dest_root / name, people_identity=people_identity)
        regime = f'FieldIdentity("{people_identity}")' if people_identity else "PathIdentity (repo default)"
        print(f"{fx.path}  — People keyed by {regime}")

        for spec in SPECS:
            short = str(fx.commits[spec.label])[:7]
            print(f"  {short}  {spec.branch:<17} {spec.message}")

        print()

    print("Browse either variant:")
    print(f"  cd {dest_root / VARIANTS[0][0]}")
    print("  git log --oneline --graph --all")


if __name__ == "__main__":
    main(sys.argv)
