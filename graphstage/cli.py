"""The gse CLI. (SPEC §10.) ::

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

import argparse
import sys
from pathlib import Path

from .errors import CompileFailed, GraphStageError
from .ops import compile_errors
from .plan import (
    Plan,
    build_plan,
    describe_annotation,
    plan_from_json,
    plan_to_json,
    render_plan,
)


class _Failure(Exception):
    """A failure whose message is all the user needs. `main` prints it and
    exits 2."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gse",
        description="Compile git history of data files into openCypher migration plans.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan_cmd = sub.add_parser("plan", help="compile a from->to range into plan.json")
    plan_cmd.add_argument("from_ref", help="the ref the ledger is at (git rev)")
    plan_cmd.add_argument("to_ref", help="the ref to migrate to (git rev)")
    plan_cmd.add_argument("--repo", default=".", help="path to the data repository (default: .)")
    plan_cmd.add_argument("--out", "-o", default="plan.json", help="where to write the plan")

    apply_cmd = sub.add_parser("apply", help="apply a plan under the CAS ledger check")
    apply_cmd.add_argument("plan_file", nargs="?", help="a plan.json written by `gse plan`")
    apply_cmd.add_argument("--init", metavar="REF", help="bootstrap the ledger / cold start at REF")
    apply_cmd.add_argument("--repo", default=".", help="path to the data repository (default: .)")

    return parser


def _open_repo(path: str):
    import pygit2

    try:
        return pygit2.Repository(path)
    except pygit2.GitError as exc:
        raise _Failure(f"no git repository at {path!r} (pass --repo <path>)") from exc


def _cmd_plan(args: argparse.Namespace) -> int:
    repo = _open_repo(args.repo)

    try:
        plan = build_plan(repo, args.from_ref, args.to_ref)
    except CompileFailed as exc:
        raise _Failure(
            f"{args.from_ref} does not compile, so there is no state to plan from:\n"
            + _error_lines(exc)
        ) from exc

    print(render_plan(plan))

    try:
        Path(args.out).write_text(plan_to_json(plan))
    except OSError as exc:
        raise _Failure(f"cannot write {args.out}: {exc.strerror or exc}") from exc

    print(f"\nwrote {args.out}")

    if compile_errors(plan.changeset):
        print("plan is UNAPPLIABLE: fix the errors above and re-plan", file=sys.stderr)
        return 2

    return 0


def _error_lines(failed: CompileFailed) -> str:
    return "\n".join(
        f"  {describe_annotation('x', error)}"
        for error in failed.errors
    )


def _apply_target(args: argparse.Namespace) -> Plan | None:
    """The plan to apply, or None for --init (which builds its own)."""
    if args.init and args.plan_file:
        raise _Failure("gse apply: give either a plan file or --init, not both")

    if not args.init and not args.plan_file:
        raise _Failure("gse apply: nothing to do — give a plan file or --init <ref>")

    if not args.plan_file:
        return None

    try:
        text = Path(args.plan_file).read_text()
    except OSError as exc:
        raise _Failure(f"cannot read {args.plan_file}: {exc.strerror or exc}") from exc

    return plan_from_json(text)


def _cmd_apply(args: argparse.Namespace) -> int:
    try:
        import neo4j
    except ImportError as exc:
        raise _Failure(
            'gse apply needs the Neo4j driver: pip install "graphstage[apply]"'
        ) from exc

    from .db import apply_plan, init_ledger, resolve_settings

    plan = _apply_target(args)
    repo = _open_repo(args.repo) if plan is None else None
    settings = resolve_settings()
    database_errors = (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError)

    try:
        driver = neo4j.GraphDatabase.driver(
            settings.uri, auth=(settings.user, settings.password), connection_timeout=10
        )
    except Exception as exc:
        raise _Failure(
            f"cannot use LOCAL_NEO4J_URI {settings.uri!r} (expected neo4j:// or bolt://): {exc}"
        ) from exc

    try:
        if plan is None:
            applied = init_ledger(driver, repo, args.init)
            print(f"ledger initialized at {applied.to_ref[:7]}; cold start applied")
        else:
            apply_plan(driver, plan)
            print(f"applied: ledger moved {plan.from_ref[:7]} -> {plan.to_ref[:7]}")

        return 0
    except CompileFailed as exc:
        raise _Failure(f"{args.init} does not compile:\n" + _error_lines(exc)) from exc
    except database_errors as exc:
        raise _Failure(
            f"database at {settings.uri} (user {settings.user!r}): {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        driver.close()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    command = _cmd_plan if args.command == "plan" else _cmd_apply

    try:
        return command(args)
    except (GraphStageError, _Failure) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
