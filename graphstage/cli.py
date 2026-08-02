"""The gse CLI. (SPEC §10.)

    gse plan <from_ref> <to_ref>    human-readable changeset (phases,
                                    annotations, errors), then plan.json;
                                    nonzero exit if unappliable
    gse apply plan.json             CAS + transaction (SPEC §7)
    gse apply --init <ref>          bootstrap ledger / cold start

Run it as `python -m graphstage ...` inside the dev container (the bind
mount makes the repo importable), or install the package for a real `gse`
entry point.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    raise NotImplementedError("milestone M6 (plan) / M7 (apply)")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
