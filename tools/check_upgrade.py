"""Check that repositories and graphs of an earlier release work with the code
of this checkout.

    python tools/check_upgrade.py [tag]

The earlier release, by default the last one, is installed in a temporary
folder. It loads each commit of its own demo repository and of its own
`tests/every_declaration`, and this checkout compares the graph with the
commit. Then this checkout brings a graph of that release to a later commit.

The database is the one that the tests may wipe. It has to hold no graph of
graphstage, and holds none afterwards.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from graphstage.settings import Neo4jSettings, connect  # noqa: E402
from tests.support.database import run as answer_to  # noqa: E402
from tests.support.database import settings_to_wipe  # noqa: E402
from tests.support.repos import files_in, mini_repo  # noqa: E402

OF_ANY_RELEASE = "MATCH (n:_Staged|_StagingMeta) RETURN count(n) AS nodes"
ADDRESS = "from graphstage.settings import resolve_settings; print(resolve_settings().uri)"


class Failed(Exception):
    """A command that ended with another status than 0, or a release that would
    write to another database."""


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


def environment(chosen: Neo4jSettings) -> dict[str, str]:
    """The settings for both programs, also under the names that 0.3.0 reads,
    and nothing that leads one of them to other code or to another database."""
    settings = {
        "NEO4J_URI": chosen.uri,
        "NEO4J_USERNAME": chosen.user,
        "NEO4J_PASSWORD": chosen.password,
        "LOCAL_NEO4J_URI": chosen.uri,
        "LOCAL_NEO4J_USER": chosen.user,
        "LOCAL_NEO4J_PASSWORD": chosen.password,
    }
    others = {
        name: value
        for name, value in os.environ.items()
        if name not in ("PYTHONPATH", "NEO4J_DATABASE")
    }

    return others | settings


def installed(
    tag: str,
    folder: Path,
    env: dict[str, str],
) -> tuple[Path, list[Path]]:
    """The programs of a release and its repositories, all in `folder`. A
    release before 0.4.0 has the demo repository alone."""
    source, programs, demo = folder / "source", folder / "env" / "bin", folder / "demo"
    run("git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--branch", tag, REPO_ROOT, source)
    run(sys.executable, "-m", "venv", folder / "env", env=env)
    run(programs / "pip", "install", "--quiet", f"{source}[apply]", env=env)
    run(programs / "python", source / "tools" / "make_fixture.py", demo, env=env)
    declared = files_in(source / "tests" / "every_declaration")

    if not declared:
        return programs, [demo]

    mini_repo(folder / "declared", declared)

    return programs, [demo, folder / "declared"]


def check(
    programs: Path,
    repositories: list[Path],
    env: dict[str, str],
) -> None:
    address = run(programs / "python", "-P", "-c", ADDRESS, cwd=programs, env=env)

    if address != env["NEO4J_URI"]:
        raise Failed(f"the release would write to {address}, and not to {env['NEO4J_URI']}")

    before = partial(run, programs / "gse", env=env)
    now = partial(run, sys.executable, "-P", "-m", "graphstage", env=env | {"PYTHONPATH": str(REPO_ROOT)})

    for repository in repositories:
        print(f"\n{repository.name}")

        try:
            go_on(partial(before, cwd=repository), partial(now, cwd=repository), repository)
        finally:
            now("clear", cwd=repository)


def go_on(
    before: Callable[..., str],
    now: Callable[..., str],
    repository: Path,
) -> None:
    """Compare every commit, and load a later one on a graph of the release.
    Of a repository with one commit that is the same one again."""
    commits = run("git", "rev-list", "--reverse", "main", cwd=repository).split()
    third = len(commits) // 3

    for commit in commits:
        try:
            before("load", commit)
        except Failed as failed:
            if "REIDENTIFICATION_UNSUPPORTED" not in str(failed):
                raise

            before("clear")
            before("load", commit)

        print(now("check").splitlines()[0])

    before("clear")
    before("load", commits[third])
    print(now("load", commits[-1 - third]))
    print(now("check", "--fresh"))


def main(argv: list[str]) -> None:
    last = ("git", "describe", "--tags", "--abbrev=0", "--match", "v*")
    tag = argv[1] if len(argv) > 1 else run(*last, cwd=REPO_ROOT)

    try:
        chosen = settings_to_wipe()
    except (LookupError, ValueError) as exc:
        raise SystemExit(str(exc)) from None

    with connect(chosen) as driver:
        [found] = answer_to(driver, OF_ANY_RELEASE)

    if found["nodes"]:
        raise SystemExit(f"the database at {chosen.uri} holds a graph of graphstage, which this check would delete")

    print(f"from {tag} to this checkout")
    env = environment(chosen)

    with tempfile.TemporaryDirectory() as folder:
        try:
            check(*installed(tag, Path(folder), env), env)
        except Failed as failed:
            raise SystemExit(str(failed)) from None


if __name__ == "__main__":
    main(sys.argv)
