#!/usr/bin/env python
"""Hello, DiffDelta.

Builds the fixture repo, then walks every commit and prints the DiffDelta
objects git produces for it — first the raw diff, then (when it differs)
the diff after rename detection.

Run it:                  make hello            (or: python scripts/hello_diffdelta.py)
Debug it, route 1:       Reopen in Container, pick "Hello DiffDelta", F5
Debug it, route 2:       make debug FILE=scripts/hello_diffdelta.py, then attach
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pygit2  # noqa: E402

from tests.support.fixture_repo import DEFAULT_DEST, SPECS, build_fixture_repo  # noqa: E402


def describe(delta: pygit2.DiffDelta) -> str:
    """One DiffDelta, one line. The fields worth knowing about."""
    old, new = delta.old_file, delta.new_file
    status = pygit2.enums.DeltaStatus(delta.status).name

    return (
        f"    {delta.status_char()}  {status:<10}"
        f" similarity={delta.similarity:<4}"
        f" old={old.path} ({str(old.id)[:7]})"
        f"  new={new.path} ({str(new.id)[:7]})"
    )


def shape(deltas: list[pygit2.DiffDelta]) -> list[tuple[str, str, str]]:
    return [
        (d.status_char(), d.old_file.path, d.new_file.path)
        for d in deltas
    ]


def main() -> None:
    print(f"pygit2 {pygit2.__version__} (libgit2 {pygit2.LIBGIT2_VERSION})")
    fx = build_fixture_repo(DEFAULT_DEST)
    print(f"fixture repo: {fx.path}\n")

    for spec in SPECS:
        print(f"{str(fx.commits[spec.label])[:7]}  {spec.message}")
        raw = fx.deltas(spec.label)

        for delta in raw:
            print(describe(delta))  # <- a good place for your first breakpoint

        with_renames = fx.deltas(spec.label, find_renames=True)

        if shape(with_renames) != shape(raw):
            print("    ...but after diff.find_similar() — rename detection:")

            for delta in with_renames:
                print(describe(delta))

        print()

    print("Things to notice:")
    print("  - A3 only mentions the team file; bob's pending edge is nowhere in the diff.")
    print("  - B1 is delete+add until find_similar() pairs it into a rename.")
    print("  - A4, B2, C4 and D2 are all just 'M people/<file>' — a property update,")
    print("    an identity change, edge churn and a label change look identical to git.")
    print("  - F1 and F2 touch only manifests/*.py: the biggest semantic events")
    print("    in the whole story are the smallest diffs.")
    print("\nNext: notebooks/explore_diffdeltas.ipynb digs into each of these.")


if __name__ == "__main__":
    main()
