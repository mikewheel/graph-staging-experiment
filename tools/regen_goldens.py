"""Regenerate the golden plan files under tests/golden/.

Regenerating goldens is a REVIEWED act, like editing a fixture: run this,
read the diff, and say in your commit message why the wire format or the
compiled plans changed. The fixture builds are byte-reproducible, so on an
unchanged compiler this script is a no-op.

    python tools/regen_goldens.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from graphstage import build_init_plan, build_plan, plan_to_json  # noqa: E402
from tests.support.compiler_harness import PARENT  # noqa: E402
from tests.support.fixture_repo import build_fixture_repo  # noqa: E402
from tests.test_plan_cli import GOLDEN_LABELS  # noqa: E402

GOLDEN_DIR = REPO_ROOT / "tests" / "golden"


def main() -> None:
    GOLDEN_DIR.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory() as scratch:
        fx = build_fixture_repo(Path(scratch) / "people-and-teams")

        for label in GOLDEN_LABELS:
            plan = build_plan(
                fx.repo, str(fx.commits[PARENT[label]]), str(fx.commits[label])
            )
            path = GOLDEN_DIR / f"plan-{label}.json"
            path.write_text(plan_to_json(plan))
            print(f"wrote {path.relative_to(REPO_ROOT)}")

        init_plan = build_init_plan(fx.repo, str(fx.commits["A3"]))
        path = GOLDEN_DIR / "plan-init-A3.json"
        path.write_text(plan_to_json(init_plan))
        print(f"wrote {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
