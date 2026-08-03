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

from .errors import GraphStageError
from .ops import compile_errors
from .plan import Plan, build_plan, plan_from_json, plan_to_json, render_plan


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


def _cmd_plan(args: argparse.Namespace) -> int:
    import pygit2

    repo = pygit2.Repository(args.repo)
    try:
        plan = build_plan(repo, args.from_ref, args.to_ref)
    except GraphStageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(render_plan(plan))
    Path(args.out).write_text(plan_to_json(plan))
    print(f"\nwrote {args.out}")
    if compile_errors(plan.changeset):
        print("plan is UNAPPLIABLE: fix the errors above and re-plan", file=sys.stderr)
        return 2
    return 0


def _apply_target(args: argparse.Namespace) -> Plan | None:
    """The plan to apply, or None for --init (which builds its own)."""
    if args.init and args.plan_file:
        raise SystemExit("gse apply: give either a plan file or --init, not both")
    if not args.init and not args.plan_file:
        raise SystemExit("gse apply: nothing to do — give a plan file or --init <ref>")
    if args.plan_file:
        return plan_from_json(Path(args.plan_file).read_text())
    return None


def _cmd_apply(args: argparse.Namespace) -> int:
    import neo4j
    import pygit2

    from .db import apply_plan, init_ledger, resolve_settings

    plan = _apply_target(args)
    settings = resolve_settings()
    driver = neo4j.GraphDatabase.driver(
        settings.uri, auth=(settings.user, settings.password), connection_timeout=10
    )
    try:
        if plan is None:
            repo = pygit2.Repository(args.repo)
            applied = init_ledger(driver, repo, args.init)
            print(f"ledger initialized at {applied.to_ref[:7]}; cold start applied")
        else:
            apply_plan(driver, plan)
            print(f"applied: ledger moved {plan.from_ref[:7]} -> {plan.to_ref[:7]}")
        return 0
    except GraphStageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        driver.close()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "plan":
        return _cmd_plan(args)
    return _cmd_apply(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
