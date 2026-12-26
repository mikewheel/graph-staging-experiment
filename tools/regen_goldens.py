"""Write the golden plan files under tests/golden/ again.

    python tools/regen_goldens.py

The compiler writes the same bytes as before unless the plans or the plan
format changed. `tests/test_demo_repository.py` names the plans.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tests.support.fixture_repo import build_fixture_repo  # noqa: E402
from tests.test_demo_repository import GOLDEN, golden_plans  # noqa: E402


def main() -> None:
    GOLDEN.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory() as scratch:
        plans = golden_plans(build_fixture_repo(Path(scratch) / "people-and-teams"))

    for path in GOLDEN.iterdir():
        if path.name not in plans:
            path.unlink()
            print(f"removed {path.relative_to(REPO_ROOT)}")

    for name, text in plans.items():
        (GOLDEN / name).write_text(text, encoding="utf-8")
        print(f"wrote {(GOLDEN / name).relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
