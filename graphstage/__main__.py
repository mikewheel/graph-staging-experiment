"""The `gse` command::

    gse plan <from> <to>       compile the change between two commits
    gse plan --init <ref>      plan a first load
    gse plan --from-graph <ref>
                               plan from what the database holds
    gse apply plan.json        apply a plan to the database
    gse load [<ref>]           bring the database to a commit in one call
    gse check [<ref>]          compare the database with the commit it is at
    gse show <key or path>     print what became of one record
    gse show <key or path> <from>..<to>
                               print what changed in it between two commits
    gse ledger                 print the commit that the database is at
    gse clear                  remove the graph

`python -m graphstage` runs the same command. The exit status is 0 for success
and 2 for a failure, with one `error:` message on standard error. `gse check`
gives 1 for a difference, a guard of `gse load` gives 3, and so does
`gse ledger` when a load has not ended. Ctrl-C gives 130.
"""

from __future__ import annotations

import argparse
import gc
import math
import os
import signal
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from . import __version__
from .cache import Cache
from .compiler import Compiler
from .errors import (
    ApplyError,
    ApplyInterrupted,
    GraphStageError,
    LoadRefused,
    PlanUnappliable,
    RulesError,
)
from .gitio import TreeView, resolve_commit
from .ledger import NO_LEDGER
from .ops import CompileError, CompileWarning
from .plan import FOREIGN_RELATIONSHIPS, Plan, describe_entry, read_plan, render_plan, write_plan
from .show import absence, compare, describe, find
from .text import visible, visible_block
from .transactions import LONGEST_TIMEOUT, check_timeout

DIFFERENT = 1
FAILED = 2
REFUSED = LOADING = 3
INTERRUPTED = 130  # the exit status that a shell gives a command that Ctrl-C ended
MANY_OPS = 1000  # `gse plan` prints the short form of a plan with more

LOST = 50  # lines about what a plan from the graph removes or replaces


class _Failure(Exception):
    """A failure whose message is all that the user needs."""


# --- printing -----------------------------------------------------------------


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
    """Have stdout write a character that its encoding lacks as a backslash
    escape, as stderr does. A plan holds an em dash and whatever text the data
    files hold."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)

    if reconfigure:
        reconfigure(errors="backslashreplace")


def _entries(found: Iterable[CompileError | CompileWarning]) -> str:
    return "\n".join(
        f"  {describe_entry(entry)}"
        for entry in found
    )


# --- the repository and the plan file -----------------------------------------


def _open_repo(path: str):
    """The repository at `path`. Git also finds one that encloses the path, and
    the rules and the data are read from the root of that one, so the command
    says when it has done that."""
    import pygit2

    try:
        repo = pygit2.Repository(path)
    except (pygit2.GitError, OSError) as exc:
        raise _Failure(
            f"cannot open a git repository at {path!r} (pass --repo <path> for another): {exc}"
        ) from exc

    root = Path(repo.workdir or repo.path).resolve()

    if not (os.path.samefile(path, root) or os.path.samefile(path, repo.path)):
        _say(
            f"note: {path!r} is inside the repository at {root}; "
            "manifests/ and data paths are read from that root",
            error=True,
        )

    return repo


def _compiler_of(args: argparse.Namespace) -> Compiler:
    repo = _open_repo(args.repo)

    return Compiler(repo, cache=None if args.no_cache else Cache.of(repo))


def _read_plan_file(path: str) -> Plan:
    """The plan in a file. Python reads the line ends of Windows, which git can
    write on a checkout, as those that `gse plan` wrote."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise _Failure(f"cannot read {path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise _Failure(f"{path} is not UTF-8 text, so it is not a plan file") from exc

    try:
        return read_plan(text)
    except GraphStageError as exc:
        raise _Failure(f"cannot use {path}: {exc}; make the plan again with `gse plan`") from exc


# --- the database -------------------------------------------------------------

QUIT_WITHOUT_WAITING = (
    b"error: interrupted twice: quit without waiting for the database, which rolls "
    b"back the transaction unless its commit had already begun\n"
)


@contextmanager
def _held_interrupt() -> Iterator[Callable[[], bool] | None]:
    """Hold Ctrl-C while the command writes. Yields the function that says
    whether one has arrived, which is asked between statements.

    A KeyboardInterrupt raised inside the driver's socket read leaves the
    connection in a state that the driver's own clean-up can wait on without
    end, with the transaction and the lock on the ledger still held. Stopping
    between statements gives an ordinary rollback.

    A command that is waiting on the server, behind the lock of another load
    or in its commit, reaches no statement boundary. A second Ctrl-C ends the
    process there. The server then rolls the transaction back, unless its
    commit has begun."""
    asked = []

    def on_interrupt(signum, frame):
        if asked:
            _quit(QUIT_WITHOUT_WAITING)

        asked.append(signum)

    with _on_interrupt(on_interrupt) as is_installed:
        yield (lambda: bool(asked)) if is_installed else None


@contextmanager
def _quitting_interrupt() -> Iterator[None]:
    """End the process at the first Ctrl-C while the command reads. There is
    nothing to roll back, and no wait for the driver's clean-up."""
    with _on_interrupt(lambda signum, frame: _quit(b"error: interrupted\n")):
        yield None


def _quit(message: bytes) -> None:
    try:
        os.write(2, message)
    finally:
        os._exit(INTERRUPTED)


@contextmanager
def _on_interrupt(handler: Callable) -> Iterator[bool]:
    """Install a handler for Ctrl-C. Yields False in another thread than the
    main one, which signals do not reach."""
    try:
        previous = signal.signal(signal.SIGINT, handler)
    except ValueError:
        yield False

        return

    try:
        yield True
    finally:
        signal.signal(signal.SIGINT, signal.SIG_DFL if previous is None else previous)


@contextmanager
def _database(args: argparse.Namespace, *, writes: bool) -> Iterator[tuple]:
    """The driver, the name of the database or None for the default one of the
    server, and the function that says whether Ctrl-C has arrived. A command
    that writes says first where to. What goes wrong with the connection is
    raised as a _Failure that names the server."""
    try:
        import neo4j
    except ImportError as exc:
        raise _Failure(
            f'gse {args.command} needs the Neo4j driver: pip install "graphstage[apply]"'
        ) from exc

    from .settings import connect, resolve_settings

    try:
        settings = resolve_settings()
    except (OSError, ValueError) as exc:
        raise _Failure(
            "cannot read the database settings from the environment and ./.env "
            f"(NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD, NEO4J_DATABASE): {exc}"
        ) from exc

    if args.database is not None:
        settings = replace(settings, database=args.database or None)

    if writes:
        name = f"database {settings.database}" if settings.database else "the default database"
        _say(visible(f"target: {settings.uri}, {name}, user {settings.user}"), error=True)

    where = f"database at {settings.uri} (user {settings.user!r})"

    with connect(settings) as driver:
        try:
            with _held_interrupt() if writes else _quitting_interrupt() as stopped:
                yield driver, settings.database, stopped
        except neo4j.exceptions.AuthError as exc:
            raise _Failure(
                f"{where}: the server refused the user or the password; correct NEO4J_USERNAME and "
                f"NEO4J_PASSWORD: {_one_line(exc.message or exc)}"
            ) from exc
        except neo4j.exceptions.IncompleteCommit as exc:
            raise _Failure(f"{where}: {_one_line(exc)}") from exc
        except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, ValueError) as exc:
            # Release 5 of the driver has a ValueError for a host name that nobody knows.
            is_unresolved = str(exc).startswith("Cannot resolve address")

            if isinstance(exc, ValueError) and not is_unresolved:
                raise

            is_away = is_unresolved or isinstance(exc, neo4j.exceptions.ServiceUnavailable)
            advice = "; start the database, or correct NEO4J_URI" if is_away else ""

            raise _Failure(f"{where}: {type(exc).__name__}: {_one_line(exc)}{advice}") from exc


def _one_line(text: object) -> str:
    return " ".join(str(text).split())


# --- the commands -------------------------------------------------------------


def _plan(args: argparse.Namespace) -> int:
    given = [
        args.from_ref is not None,
        args.init is not None,
        args.from_graph is not None,
    ]

    if sum(given) != 1:
        raise _Failure("gse plan: give two commits, or --init <ref>, or --from-graph <ref>")

    compiler = _compiler_of(args)

    if args.from_graph is not None:
        compiled = compiler.compile(args.from_graph)

        with _database(args, writes=False) as (driver, database, _):
            from .load import plan_from_graph

            plan = plan_from_graph(driver, compiled, database)
    else:
        plan = compiler.plan(args.from_ref, args.to_ref if args.init is None else args.init)

    """
    The plan file is UTF-8 whatever the locale. Its bytes are complete
    before the file is opened, and it is written before anything is printed,
    so a closed terminal leaves no partial plan behind. A disk that fills up
    can, and `gse apply` refuses a file that is cut off.
    """
    data = write_plan(plan).encode("utf-8")

    try:
        Path(args.out).write_bytes(data)
        unwritten = None
    except OSError as exc:
        unwritten = f"cannot write {args.out}: {exc.strerror or exc}"

    is_short = len(plan.ops) > MANY_OPS and not args.print_plan
    _say(render_plan(plan, short=is_short))

    if unwritten:
        raise _Failure(unwritten)

    pointer = f", which has a line for each of the {len(plan.ops)} ops; `--print-plan` prints them all"
    _say(f"\nwrote {args.out}{pointer if is_short else ''}")

    if plan.errors:
        only_the_start = all(
            error.side == "from"
            for error in plan.errors
        )
        what = WITH_ERRORS["start" if only_the_start else "apply"]
        _say(what.format(plan_file=args.out, **vars(args)), error=True)

        return FAILED

    return 0


def _apply(args: argparse.Namespace) -> int:
    plan = _read_plan_file(args.plan_file)

    if plan.errors:
        raise PlanUnappliable(plan.errors, plan.warnings)

    with _database(args, writes=True) as (driver, database, stopped), _telling_progress() as tell:
        from .db import apply_plan

        _say_wait(driver, database, args.takeover_wait)
        applied = apply_plan(
            driver,
            plan,
            database,
            foreign=args.foreign,
            transaction_rows=args.transaction_rows,
            takeover_wait=args.takeover_wait,
            timeout=args.timeout,
            stopped=stopped,
            progress=tell,
        )

    _say(f"applied: the graph is at {applied.to_ref[:7]}")

    return 0


def _say_wait(
    driver,
    database: str | None,
    takeover_wait: float,
) -> None:
    """Say how long the process of a load that has not ended is waited for."""
    from .db import read_ledger

    ledger = read_ledger(driver, database)
    mark = ledger and ledger.loading

    if mark and mark.id:
        _say(
            f"{mark} has not ended; it is taken over once it has stored nothing for "
            f"{takeover_wait:g} s (`--takeover-wait 0` waits for no other process)",
            error=True,
        )


def _load(args: argparse.Namespace) -> int:
    compiler = _compiler_of(args)

    def say_plan(plan: Plan, why: str, lost: Sequence[str]) -> None:
        """Print a plan before it is applied."""
        if why:
            _say(f"planning from the graph as the database holds it, because {why}", error=True)

        if lost:
            _say(f"the plan removes or replaces {len(lost)} thing(s) that the database holds:", error=True)
            _say(_first(lost, LOST), error=True)

        _say(render_plan(plan, short=not args.print_plan))

    def say_unanswered(plan: Plan) -> None:
        if (plan.deleted or plan.strays) and (args.foreign or plan.foreign_relationships) == "detach":
            _say(
                "the connection was lost during a commit; relationships of other programs that went with "
                "the nodes of that transaction, if there were any, are not listed",
                error=True,
            )

    with _database(args, writes=True) as (driver, database, stopped), _telling_progress() as tell:
        from .load import load

        _say_wait(driver, database, args.takeover_wait)
        loaded = load(
            driver,
            compiler,
            args.ref,
            database,
            allow_empty=args.allow_empty,
            max_deletes=args.max_deletes,
            allow_rewind=args.allow_rewind,
            foreign=args.foreign,
            transaction_rows=args.transaction_rows,
            takeover_wait=args.takeover_wait,
            timeout=args.timeout,
            stopped=stopped,
            planned=say_plan,
            progress=tell,
            unanswered=say_unanswered,
        )

    if loaded.plan:
        _say(f"loaded: the graph is at {loaded.commit[:7]}")
    else:
        _say(f"nothing to load: the graph is at {loaded.commit[:7]} already (an edit is loaded once it is committed)")

    return 0


def _first(lines: Sequence[str], limit: int) -> str:
    """The first of these lines, and how many more there are."""
    more = len(lines) - limit

    return "\n".join([
        *(
            f"  {line}"
            for line in lines[:limit]
        ),
        *([f"  and {more} more"] if more > 0 else []),
    ])


@contextmanager
def _telling_progress() -> Iterator[Callable]:
    """The function that tells how far a load has come. When standard output
    fails, the load goes on, and the failure is raised once it has ended."""
    failures = []

    def tell(progress) -> None:
        try:
            _say_progress(progress)
        except _Failure as exc:
            failures.append(exc)

    yield tell

    if failures:
        raise failures[0]


def _say_progress(progress) -> None:
    if progress.transactions > 1:
        _say(
            f"stored {progress.rows} of {progress.rows_total} row(s), in transaction "
            f"{progress.transaction} of {progress.transactions}",
            error=True,
        )

    _say_detached(progress.detached)


def _say_detached(relationships: Sequence) -> None:
    """The relationships of other programs that went with the nodes that a
    plan deleted."""
    if relationships:
        _say(f"{len(relationships)} relationship(s) of other programs went with the deleted nodes:")

        for relationship in relationships:
            _say(f"  {relationship}")


def _check(args: argparse.Namespace) -> int:
    compiler = _compiler_of(args)
    wanted = None if args.ref is None else str(resolve_commit(compiler.repo, args.ref).id)

    with _database(args, writes=False) as (driver, database, _):
        from .db import read_ledger
        from .load import check_graph

        ledger = read_ledger(driver, database)

        if wanted and ledger and ledger.applied_ref and ledger.applied_ref != wanted:
            raise _Failure(
                f"the graph is at {ledger.applied_ref[:7]} and not at {wanted[:7]}; load that with "
                f"`gse load {args.ref}`"
            )

        checked = check_graph(driver, compiler, database, limit=args.limit)

    at = checked.commit[:7]

    if checked.is_equal:
        _say(f"the graph equals {at}: {checked.nodes} node(s), {checked.relationships} relationship(s)")
    else:
        _say(f"the graph differs from {at} in {checked.count} place(s):")
        more = checked.count - len(checked.differences)

        for difference in checked.differences:
            _say(f"  {difference}")

        if more:
            _say(f"  and {more} more")

    if checked.pending:
        _say(f"{checked.pending} reference(s) of the commit wait for a node")

    if not checked.same_rules:
        _say(f"the rules or the compiler changed since {at} was loaded; the next `gse load` plans from the graph")

    if not checked.is_equal:
        _say(f"`gse plan --from-graph {at}` and `gse apply plan.json` bring the graph back to {at}")

    answers = _say_other_answers(compiler, checked.commit, args.limit) if args.fresh else 0

    return 0 if checked.is_equal and not answers else DIFFERENT


def _say_other_answers(compiler: Compiler, commit: str, limit: int) -> int:
    """Print what a new process makes of a commit where it differs from this
    one. Returns the number of differences."""
    from .load import compare_with_a_new_process

    lines = compare_with_a_new_process(compiler, commit)

    if not lines:
        _say(f"a new process gives the same graph for {commit[:7]}")

        return 0

    _say(
        f"the rules give two answers for {commit[:7]}, with {len(lines)} difference(s) between this process and "
        "a new one:"
    )

    for line in lines[:limit]:
        _say(f"  {line}")

    if len(lines) > limit:
        _say(f"  and {len(lines) - limit} more")

    _say(
        "a rule takes its answer from the commit alone: `sorted(...)` gives a set one order, and a clock, the "
        "environment and other files have no place in it"
    )

    return len(lines)


def _show(args: argparse.Namespace) -> int:
    compiler = _compiler_of(args)
    sides = []

    for ref in _commits_of(args.ref):
        args.ref = ref  # The message about manifests that do not load names it.
        sides.append((compiler.compile(ref), TreeView(compiler.repo, ref)))

    if len(sides) == 2:
        found = compare(*sides, args.what)
    else:
        compiled = sides[0][0]
        found = [
            describe(compiled, source)
            for source in find(compiled, args.what)
        ]

    if not found:
        raise _Failure("\n".join(dict.fromkeys(
            absence(*side, args.what)
            for side in sides
        )))

    _say("\n\n".join(found))

    return 0


def _commits_of(ref: str) -> list[str]:
    """The commit that `gse show` is given, or the two of `main~1..main`. A
    side that is left out is HEAD, as in git."""
    if "..." in ref:
        raise _Failure(f"gse show takes two commits with two dots between them: {ref.replace('...', '..')}")

    start, dots, end = ref.partition("..")

    return [start or "HEAD", end or "HEAD"] if dots else [ref]


def _ledger(args: argparse.Namespace) -> int:
    with _database(args, writes=False) as (driver, database, _):
        from .db import read_ledger

        ledger = read_ledger(driver, database)

    if ledger is None:
        raise _Failure(NO_LEDGER)

    if ledger.loading is not None:
        _say(ledger.loading.status, error=True)

        return LOADING

    _say(ledger.applied_ref)

    return 0


def _clear(args: argparse.Namespace) -> int:
    with _database(args, writes=True) as (driver, database, stopped):
        from .db import clear_graph

        cleared = clear_graph(driver, database, timeout=args.timeout, stopped=stopped)

    _say(
        f"cleared: {cleared.nodes} node(s), and with them {cleared.foreign_relationships} relationship(s) "
        "of other programs"
    )

    return 0


# --- the command line ---------------------------------------------------------


def _number_from(least: int) -> Callable[[str], int]:
    def number(text: str) -> int:
        value = int(text)

        if value < least:
            raise argparse.ArgumentTypeError(f"{value} is below {least}")

        return value

    return number


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan

    if not value >= 0:
        raise argparse.ArgumentTypeError(f"{text} is no number of seconds")

    return value


def _time_limit(text: str) -> float:
    try:
        value = float(text)
        check_timeout(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text} is no number of seconds above 0 and at most {LONGEST_TIMEOUT}"
        ) from None

    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gse",
        description="Keep a graph database in step with a git repository of data files.",
        epilog="A <ref> that is left out is HEAD. `gse <command> --help` has the options of a command.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"graphstage {__version__}",
        help="print the version of the package",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    def command(
        name: str,
        run: Callable[[argparse.Namespace], int],
        summary: str,
        more: str = "",
    ) -> argparse.ArgumentParser:
        added = commands.add_parser(name, help=summary, description=f"{summary[0].upper()}{summary[1:]}. {more}")
        added.set_defaults(run=run)

        return added

    plan = command(
        "plan", _plan, "compile the change between two commits into a plan file",
        f"A plan of more than {MANY_OPS} ops is printed in short: how many nodes and relationships it changes, and "
        "what is deleted. The exit status is 2 when the plan holds errors.",
    )
    plan.add_argument("from_ref", metavar="from", nargs="?", help="the commit that the database is at")
    plan.add_argument("to_ref", metavar="to", nargs="?", default="HEAD", help="the commit to move it to (HEAD)")
    plan.add_argument(
        "--init", metavar="ref", nargs="?", const="HEAD", help="plan the first load of a commit"
    )
    plan.add_argument(
        "--from-graph", metavar="ref", nargs="?", const="HEAD",
        help="plan from the graph as the database holds it, which also sets right what was changed by hand",
    )
    plan.add_argument("--out", "-o", metavar="file", default="plan.json", help="where to write the plan (plan.json)")

    apply = command("apply", _apply, "apply a plan file to the database", "It runs no manifest.")
    apply.add_argument("plan_file", metavar="plan.json", help="a file that `gse plan` wrote")

    load = command(
        "load", _load, "bring the database to a commit",
        "It plans from wherever the graph is, and finishes a load that did not end. The exit status is 3 when "
        "one of the guards --allow-empty, --max-deletes and --allow-rewind refuses the load.",
    )
    load.add_argument("ref", nargs="?", default="HEAD", help="the commit to load (HEAD)")
    load.add_argument("--allow-empty", action="store_true", help="load a commit without nodes over a graph")
    load.add_argument(
        "--max-deletes", metavar="N", type=_number_from(0),
        help="delete up to N nodes (100, or half of the nodes if that is more)",
    )
    load.add_argument(
        "--allow-rewind", action="store_true",
        help="load a commit that does not come after the one that the graph is at",
    )

    for planner in (plan, load):
        planner.add_argument("--print-plan", action="store_true", help="print every op, in place of the short form")

    for writer in (apply, load):
        writer.add_argument(
            "--foreign", choices=FOREIGN_RELATIONSHIPS,
            help="when a node to delete has relationships of other programs, refuse the plan (fail) or "
            "delete them too (detach); without it, GraphRules.foreign_relationships decides",
        )
        writer.add_argument(
            "--transaction-rows", metavar="N", type=_number_from(1), default=5000,
            help="split a larger load into transactions of N rows (5000)",
        )
        writer.add_argument(
            "--takeover-wait", metavar="seconds", type=_seconds, default=60,
            help="how long another load has to stand still before it is taken over (60)",
        )

    check = command(
        "check", _check, "compare the database with the commit it is at",
        "The exit status is 0 when they are equal, 1 when they differ and 2 when they cannot be compared.",
    )
    check.add_argument("ref", nargs="?", help="the commit that the database has to be at")
    check.add_argument(
        "--limit", metavar="N", type=_number_from(0), default=50, help="print the first N differences (50)"
    )
    check.add_argument(
        "--fresh", action="store_true",
        help="compile the commit in a new process as well, and find rules that give another answer there",
    )

    show = command("show", _show, "print what became of one record, or what changed in it between two commits")
    show.add_argument("what", metavar="key-or-path", help="the key of a node, or the path of a file or a folder")
    show.add_argument(
        "ref", nargs="?", default="HEAD", help="the commit to look at (HEAD), or two to compare, as main~1..main"
    )

    ledger = command(
        "ledger", _ledger, "print the commit the database is at",
        "The exit status is 3 when a load has not ended.",
    )
    clear = command(
        "clear", _clear, "remove the graph from the database",
        "Relationships of other programs go with the nodes that they are on. Other nodes stay.",
    )

    for writer in (apply, load, clear):
        writer.add_argument(
            "--timeout", metavar="seconds", type=_time_limit,
            help="end a transaction that runs for longer, such as one that waits for a lock of another program "
            "(the server's own limit)",
        )

    for reader in (plan, load, check, show):
        reader.add_argument("--repo", metavar="path", default=".", help="the data repository (.)")
        reader.add_argument(
            "--no-cache", action="store_true",
            help="evaluate every record, and leave the results of earlier commands in the git directory alone",
        )

    for connecting in (plan, apply, load, check, ledger, clear):
        connecting.add_argument(
            "--database", metavar="name",
            help="a database of the server (that of NEO4J_DATABASE, or else its default one)",
        )

    return parser


# --- failures -----------------------------------------------------------------

"""
What the command adds to a refusal that can pass by itself, such as a deadlock
or a wait for a lock that ran out of time.
"""
RUN_AGAIN = "; this can pass by itself, so run the same command again"

DATABASE_NOT_FOUND = "Neo.ClientError.Database.DatabaseNotFound"

# What the errors of a commit or of a plan mean for each command that cannot carry on.
WITH_ERRORS = {
    "plan": "the manifests of {from_graph} do not load; correct them and commit",
    "apply": "{plan_file} holds errors, so it cannot be applied; correct them, commit and plan again",
    "start": (
        "{plan_file} holds errors of {from_ref}, where the plan starts, so it cannot be applied; "
        "`gse load {to_ref}` and `gse plan --from-graph {to_ref}` start from the graph that the database holds"
    ),
    "load": "{ref} cannot be loaded; correct these errors and commit",
    "rewind": (
        "{ref} deletes nodes that it still refers to; change the references and commit, or load it as it is "
        "with `gse plan --from-graph {ref}` and `gse apply plan.json`"
    ),
    "check": "the commit that the graph is at does not compile, so there is nothing to compare it with",
    "show": "the manifests of {ref} do not load; correct them and commit",
}


def _error_text(exc: Exception, args: argparse.Namespace) -> str:
    """What the command prints for a failure. A message can quote a file name
    or an answer of the database, so control characters are spelled out. An
    ApplyError keeps the line breaks of the database's answer, each starting
    an indented line, which cannot pass for a line of the command's own."""
    if isinstance(exc, (PlanUnappliable, RulesError)):
        codes = {
            error.code
            for error in exc.errors
        }
        is_a_step_back = args.command == "load" and args.allow_rewind and codes == {"BLOCKED_DELETE"}
        what = WITH_ERRORS["rewind" if is_a_step_back else args.command].format_map(vars(args))

        found = exc.errors if isinstance(exc, RulesError) else (*exc.errors, *exc.warnings)

        return f"error: {visible(what)}:\n{_entries(found)}"

    text = str(exc)

    if isinstance(exc, _Failure):
        return f"error: {visible_block(text, '')}"

    if isinstance(exc, ApplyError):
        advice = RUN_AGAIN if exc.retryable else ""

        if exc.code == DATABASE_NOT_FOUND:
            advice = "; correct NEO4J_DATABASE or `--database`"

        return f"error: {visible_block(text + advice, '  ')}"

    return f"error: {visible(text)}"


def main(argv: list[str] | None = None) -> int:
    _print_any_character()
    args = _parser().parse_args(argv)
    collects = gc.isenabled()

    try:
        gc.disable()  # A search for cycles goes through the whole graph each time, and finds none.

        return args.run(args)
    except KeyboardInterrupt:
        _say("error: interrupted", error=True)

        return INTERRUPTED
    except (GraphStageError, _Failure, OSError) as exc:
        # OSError: pygit2 raises it for a file of the repository that cannot be read.
        _say(_error_text(exc, args), error=True)

        if isinstance(exc, ApplyInterrupted):
            return INTERRUPTED

        return REFUSED if isinstance(exc, LoadRefused) else FAILED
    finally:
        if collects:
            gc.enable()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
