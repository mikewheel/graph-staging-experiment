"""The `gse` command line (SPEC §10). ::

    gse plan <from_ref> <to_ref>    compile a range, write plan.json and
                                    print the plan; exit 2 if it holds an error
    gse apply plan.json             apply a plan in one transaction (SPEC §7)
    gse apply --init <ref>          load the whole graph of a commit into an
                                    empty database
    gse --version                   print the version of the package

`python -m graphstage ...` runs the same command. It needs no install inside
the dev container, whose PYTHONPATH holds the repo.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .errors import ApplyError, ApplyInterrupted, CompileFailed, GraphStageError
from .ops import compile_errors
from .plan import (
    Plan,
    build_init_plan,
    build_plan,
    describe_annotation,
    plan_from_json,
    plan_to_json,
    render_cold_start,
    render_plan,
)
from .text import visible, visible_block


class _Failure(Exception):
    """A failure whose message is all the user needs. `main` prints it and
    exits 2."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gse",
        description="Compile the git history of data files into plans for a graph database.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"graphstage {__version__}",
        help="print the version of the package",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan_cmd = sub.add_parser("plan", help="compile a from->to range into plan.json")
    plan_cmd.add_argument("from_ref", help="the commit the database is at")
    plan_cmd.add_argument("to_ref", help="the commit to move it to")
    plan_cmd.add_argument("--repo", default=".", help="path to the data repository (default: .)")
    plan_cmd.add_argument("--out", "-o", default="plan.json", help="where to write the plan")

    apply_cmd = sub.add_parser("apply", help="apply a plan to the database in one transaction")
    apply_cmd.add_argument("plan_file", nargs="?", help="a plan.json written by `gse plan`")
    apply_cmd.add_argument("--init", metavar="REF", help="load the whole graph of REF into an empty database")
    apply_cmd.add_argument("--repo", default=".", help="path to the data repository (default: .)")

    return parser


def _say(text: str, *, error: bool = False) -> None:
    """Print to stdout, or to stderr for an error.

    When the reader has gone away, as in `gse plan a b | head`, the rest of
    that stream's output is dropped and the command carries on to its exit
    status. Any other failure to write to stdout ends the command with an
    error."""
    stream = sys.stderr if error else sys.stdout

    if stream is None:
        return

    try:
        print(text, file=stream, flush=True)
    except OSError as exc:
        """
        Python flushes the stream once more as it exits. Pointing the
        descriptor at the null device lets that flush succeed.
        """
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())

        if error or isinstance(exc, BrokenPipeError):
            return

        raise _Failure(f"cannot write to standard output: {exc.strerror or exc}") from exc


def _print_any_character() -> None:
    """Have stdout write a character its encoding lacks as a backslash
    escape, as stderr does. The rendering holds an em dash and whatever
    text the data files hold."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)

    if reconfigure:
        reconfigure(errors="backslashreplace")


def _open_repo(path: str):
    """Open the repository at `path`. Git also finds one that encloses the
    path, and a commit's rules and data are read from that repository's root,
    so the command says when it has done that."""
    import pygit2

    try:
        repo = pygit2.Repository(path)
    except (pygit2.GitError, OSError) as exc:
        raise _Failure(
            f"cannot open a git repository at {path!r} (pass --repo <path> for another): {exc}"
        ) from exc

    root = Path(repo.workdir or repo.path).resolve()

    if Path(path).resolve() not in (root, Path(repo.path).resolve()):
        _say(
            f"note: {path!r} is inside the repository at {root}; "
            "manifests/ and data paths are read from that root",
            error=True,
        )

    return repo


def _cmd_plan(args: argparse.Namespace) -> int:
    repo = _open_repo(args.repo)

    try:
        plan = build_plan(repo, args.from_ref, args.to_ref)
    except CompileFailed as exc:
        raise _Failure(
            f"{args.from_ref} does not compile, so there is no state to plan from:\n"
            + _error_lines(exc)
        ) from exc

    """
    The plan file is UTF-8 whatever the locale. Its bytes are complete
    before the file is opened, and it is written before anything is printed,
    so a closed terminal leaves no partial plan behind. A disk that fills up
    can, and `gse apply` refuses a file that is cut off.
    """
    data = plan_to_json(plan).encode("utf-8", "backslashreplace")

    try:
        Path(args.out).write_bytes(data)
        unwritten = None
    except OSError as exc:
        unwritten = f"cannot write {args.out}: {exc.strerror or exc}"

    _say(render_plan(plan))

    if unwritten:
        raise _Failure(unwritten)

    _say(f"\nwrote {args.out}")

    if compile_errors(plan.changeset):
        _say("plan is UNAPPLIABLE: fix the errors above and re-plan", error=True)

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
        text = Path(args.plan_file).read_text(encoding="utf-8")
    except OSError as exc:
        raise _Failure(f"cannot read {args.plan_file}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise _Failure(f"{args.plan_file} is not UTF-8 text, so it is not a plan file") from exc

    return plan_from_json(text)


INTERRUPTED = 130  # the exit status a shell gives a command that Ctrl-C ended

QUIT_WITHOUT_WAITING = (
    b"error: interrupted twice: quit without waiting for the database, which rolls "
    b"back the transaction unless its commit had already begun\n"
)


@contextmanager
def _held_interrupt():
    """Hold Ctrl-C while a transaction is open. Yields the function that says
    whether one has arrived, which the apply asks between statements.

    A KeyboardInterrupt raised inside the driver's socket read leaves the
    connection in a state the driver's own clean-up can wait on without end,
    with the transaction and the ledger lock still held. Stopping between
    statements gives an ordinary rollback.

    An apply that is waiting on the server, behind another apply's ledger
    lock or in its commit, reaches no statement boundary. A second Ctrl-C
    ends the process there. The server then rolls the transaction back,
    unless its commit has begun."""
    asked = []

    def on_interrupt(signum, frame):
        if asked:
            try:
                os.write(2, QUIT_WITHOUT_WAITING)
            finally:
                os._exit(INTERRUPTED)

        asked.append(signum)

    try:
        previous = signal.signal(signal.SIGINT, on_interrupt)
    except ValueError:
        # Signals reach the main thread only, so another thread has none to hold.
        yield None

        return

    try:
        yield lambda: bool(asked)
    finally:
        signal.signal(signal.SIGINT, signal.SIG_DFL if previous is None else previous)


def _cmd_apply(args: argparse.Namespace) -> int:
    try:
        import neo4j
    except ImportError as exc:
        raise _Failure(
            'gse apply needs the Neo4j driver: pip install "graphstage[apply]"'
        ) from exc

    from .db import apply_plan, cold_start, resolve_settings

    plan = _apply_target(args)
    repo = _open_repo(args.repo) if plan is None else None
    database_errors = (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError)

    try:
        settings = resolve_settings()
    except (OSError, ValueError) as exc:
        raise _Failure(
            "cannot read the database settings from the environment and ./.env "
            f"(LOCAL_NEO4J_URI, LOCAL_NEO4J_USER, LOCAL_NEO4J_PASSWORD): {exc}"
        ) from exc

    if plan is None:
        try:
            whole_graph = build_init_plan(repo, args.init)
        except CompileFailed as exc:
            raise _Failure(f"{args.init} does not compile:\n" + _error_lines(exc)) from exc

    try:
        driver = neo4j.GraphDatabase.driver(
            settings.uri, auth=(settings.user, settings.password), connection_timeout=10
        )
    except Exception as exc:
        raise _Failure(
            f"cannot use LOCAL_NEO4J_URI {settings.uri!r} (expected neo4j:// or bolt://): {exc}"
        ) from exc

    """
    The driver logs a lost connection as well as raising it. With no handler
    on its logger, Python would print that record to stderr ahead of the error.
    """
    logging.getLogger("neo4j").addHandler(logging.NullHandler())

    try:
        if plan is None:
            with _held_interrupt() as interrupted:
                cold_start(driver, whole_graph, stopped=interrupted)

            _say(render_cold_start(whole_graph))
        else:
            with _held_interrupt() as interrupted:
                apply_plan(driver, plan, stopped=interrupted)

            _say(f"applied: ledger moved {plan.from_ref[:7]} -> {plan.to_ref[:7]}")

        return 0
    except neo4j.exceptions.IncompleteCommit as exc:
        target = (whole_graph if plan is None else plan).to_ref
        answer = exc.__cause__

        if isinstance(answer, neo4j.exceptions.Neo4jError):
            reason = " ".join(str(answer.message or answer).split())
            what = f"the database answered the commit with {answer.code}: {reason}"
        else:
            what = "the connection was lost during the commit"

        raise _Failure(
            f"database at {settings.uri} (user {settings.user!r}): {what}, so the plan may or may "
            "not have been applied; run the same command again, and if it is refused with the "
            f"ledger at {target[:7]}, the plan was applied"
        ) from exc
    except (*database_errors, ValueError) as exc:
        # ValueError: an address the driver cannot resolve. Version 6 has an error of its own for most.
        reason = " ".join(str(exc).split())

        raise _Failure(
            f"database at {settings.uri} (user {settings.user!r}): {type(exc).__name__}: {reason}"
        ) from exc
    finally:
        driver.close()


"""
What the command adds to a refusal that the driver calls retryable, such as a
deadlock or a wait for a lock that ran out.
"""
RUN_AGAIN = "; the database reports the cause as temporary, so run the same command again"


def _error_text(exc: Exception) -> str:
    """What the command prints for a failure. A message can quote a file
    name or a database's answer, so control characters are spelled out and a
    library error is one line. An ApplyError keeps the line breaks of the
    database's answer, each starting an indented line, which cannot pass for
    a line of the command's own, and one that is retryable ends with the
    advice to run the command again."""
    text = str(exc)

    if isinstance(exc, _Failure):
        return f"error: {visible_block(text, '')}"

    if isinstance(exc, ApplyError):
        again = RUN_AGAIN if exc.retryable else ""

        return f"error: {visible_block(text + again, '  ')}"

    return f"error: {visible(text)}"


def main(argv: list[str] | None = None) -> int:
    _print_any_character()
    args = _parser().parse_args(argv)
    command = _cmd_plan if args.command == "plan" else _cmd_apply

    try:
        return command(args)
    except ApplyInterrupted as exc:
        _say(_error_text(exc), error=True)

        return INTERRUPTED
    except (GraphStageError, _Failure, OSError) as exc:
        # OSError: pygit2 raises it for a file of the repository that cannot be read.
        _say(_error_text(exc), error=True)

        return 2
    except KeyboardInterrupt:
        _say("error: interrupted", error=True)

        return INTERRUPTED


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
