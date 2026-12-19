"""Build every fixture-repo variant the test plan needs. (SPEC §9, milestone M0.)

The commit plan itself — every tree snapshot, both Phase-B parametrizations —
lives in tests/support/fixture_repo.py, where the test suites import it. This
tool is the human-facing entry point: it builds BOTH identity-regime variants
side by side so you can browse them, diff them, and point ad-hoc experiments
at them.

    python tools/make_fixture.py [dest_root]

builds, under dest_root (default: fixtures/):

    people-and-teams                the default regime — People proposes
                                    FieldIdentity("id")
    people-and-teams-path-identity  the variant — People proposes nothing, so
                                    people fall to the repo default, PathIdentity

Both variants stage the same commit plan with the same fixed timestamps; the
only blob that ever differs is manifests/people.py. Builds are byte-reproducible
(same SHAs on any machine, any day) — a green test pins this. Never edit the
generated repos by hand; edit tests/support/fixture_repo.py and rerun.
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
