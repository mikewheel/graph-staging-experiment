"""The `gse` command: what each subcommand prints, and its exit status.

Most tests call `main` in this process. Those about the standard streams, the
locale and Ctrl-C start one of their own. The tests of the last sections wipe
the configured database, and skip when there is none."""

from __future__ import annotations

import contextlib
import io
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest

import graphstage
from graphstage import __main__ as cli
from graphstage import db as writing
from graphstage import mistakes, settings, sources, transactions
from graphstage.compiler import Compiler
from graphstage.errors import ApplyError
from graphstage.plan import read_plan, render_plan, write_plan
from tests.support.commits import Moment, commit_all, without
from tests.support.database import contents, ledger_props, run
from tests.support.repos import mini_repo, raw_repo

pytestmark = pytest.mark.compiler

REPO_ROOT = Path(__file__).resolve().parents[1]
CONNECTING = {
    "apply": ["apply", "plan.json"],
    "load": ["load"],
    "check": ["check"],
    "ledger": ["ledger"],
    "clear": ["clear"],
    "plan": ["plan", "--from-graph"],
}
needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="closes and reopens file descriptors")
needs_a_user = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="root reads any file",
)

"""
A database address where nothing listens. It has every other setting too, so
none is read from the developer's .env.
"""
NO_DATABASE = {
    "NEO4J_URI": "bolt://127.0.0.1:1",
    "NEO4J_USERNAME": "neo4j",
    "NEO4J_PASSWORD": "unused",
    "NEO4J_DATABASE": "",
}

# --- the repository -----------------------------------------------------------

RULES = '''\
from graphstage import EdgeRule, FieldIdentity, Folder, GraphRules, Ignored, NodeManifest, ParentEdge, Part


class Graph(GraphRules):
    ignore_paths = ("lookups/**",)


class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))
    edges = [
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role",)),
        EdgeRule("near", "NEAR", on_missing="defer"),
    ]


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    layout = Folder("track.yaml")
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]


class Agencies(NodeManifest):
    labels = ("Agency", "Office")
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
'''

FIRST = {
    "manifests/reserves.py": RULES,
    "agencies/tamberly.yaml": "id: agency-tamberly-lands\nname: Tamberly Lands\n",
    "refuges/quillbrook/contact.yaml": "phone: 555-0101\n",
    "refuges/quillbrook/history.yaml": "events: none\n",
    "refuges/quillbrook/refuge.yaml": (
        "id: refuge-quillbrook\nname: Quillbrook\nfounded: 1987-05-02\n"
        "near: [refuge-fernhollow, refuge-otterbank]\n"
        "managers: [{agency: agency-tamberly-lands, role: owner}]\n"
    ),
    "refuges/quillbrook/tracks/otter-loop/track.yaml": "id: track-otter-loop\nmiles: 2.5\n",
}
SECOND = FIRST | {
    "refuges/otterbank/refuge.yaml": "id: refuge-otterbank\nname: Otterbank\n",
    "refuges/quillbrook/tracks/otter-loop/track.yaml": "id: track-otter-loop\nmiles: 4\n",
    "lookups/species.yaml": "heron: Ardea\n",
    "notes/a.yaml": "x: 1\n",
    "notes/b.yaml": "x: 1\n",
}
THIRD = SECOND | {"refuges/otterbank/refuge.yaml": "id: refuge-otterbank\nname: Otterbank Marsh\n"}
BROKEN = without(SECOND, "agencies/")
NO_RULES = SECOND | {"manifests/reserves.py": "raise ValueError('half written')\n"}


@dataclass(frozen=True)
class Data:
    """A repository whose HEAD is the second of its six commits."""

    path: Path
    first: str
    second: str
    third: str
    broken: str
    no_rules: str
    empty: str


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Data:
    path = tmp_path_factory.mktemp("commands") / "data"
    repo, commits = commit_all(path, [
        Moment(files, (), frozenset())
        for files in (FIRST, SECOND, THIRD, BROKEN, NO_RULES, {"manifests/reserves.py": RULES})
    ])
    repo.references.create("refs/heads/main", commits[1])

    return Data(path, *commits)


# --- running the command ------------------------------------------------------


@dataclass(frozen=True)
class Printed:
    status: int
    out: str
    err: str

    def error(self, status: int = 2) -> str:
        """The message of a failure: all that is on standard error, apart from
        the line that names the database."""
        lines = [
            line
            for line in self.err.splitlines()
            if not line.startswith("target: ")
        ]

        assert self.status == status, self
        assert "Traceback" not in self.err
        assert lines[0].startswith("error: "), self

        return "\n".join(lines).removeprefix("error: ")


@pytest.fixture()
def gse(tmp_path, monkeypatch, capsys):
    """Call the command in this process, in an empty folder of its own."""
    monkeypatch.chdir(tmp_path)

    def call(*args: object) -> Printed:
        capsys.readouterr()

        try:
            status = cli.main([
                str(arg)
                for arg in args
            ])
        except SystemExit as exc:
            status = exc.code

        return Printed(status, *capsys.readouterr())

    return call


@pytest.fixture()
def no_database(monkeypatch):
    pytest.importorskip("neo4j")

    for name, value in NO_DATABASE.items():
        monkeypatch.setenv(name, value)


def process(
    folder: Path,
    *args: object,
    code: str = "",
    env: dict[str, str] | None = None,
    **streams: object,
) -> subprocess.CompletedProcess:
    """Run the command in a process of its own, or some code."""
    return subprocess.run(
        [sys.executable, *(["-c", code] if code else ["-m", "graphstage"]), *map(str, args)],
        text=True,
        cwd=folder,
        env=environment(env),
        **{"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **streams},
    )


def environment(more: dict[str, str] | None = None) -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(REPO_ROOT), **(more or {})}


def plan_text(
    path: Path,
    start: object,
    end: object,
) -> str:
    return write_plan(Compiler(pygit2.Repository(str(path))).plan(start and str(start), str(end)))


# --- the command line ---------------------------------------------------------


def test_the_version_is_that_of_the_package(gse):
    assert gse("--version") == Printed(0, f"graphstage {graphstage.__version__}\n", "")


def test_every_command_explains_itself(gse):
    listed = gse("--help").out

    for name in (*CONNECTING, "show"):
        printed = gse(name, "--help")

        assert f"\n    {name} " in listed
        assert printed.status == 0
        assert printed.out.startswith(f"usage: gse {name} ")


def test_the_options_of_load(gse):
    listed = re.findall(r"^  (?:-\w, )?(--[a-z-]+)", gse("load", "--help").out, flags=re.M)

    assert listed == [
        "--help",
        "--allow-rewind",
        "--print-plan",
        "--foreign",
        "--transaction-rows",
        "--takeover-wait",
        "--timeout",
        "--repo",
        "--no-cache",
        "--database",
    ]


@pytest.mark.parametrize(
    "args, problem",
    [
        ([], "<command>"),
        (["check", "--limit", "-1"], "-1 is below 0"),
        (["load", "--allow-rewinds"], "unrecognized arguments: --allow-rewinds"),
        (["load", "--transaction-rows", "0"], "0 is below 1"),
        (["load", "--takeover-wait", "soon"], "soon is no number of seconds"),
        (["load", "--takeover-wait", "nan"], "nan is no number of seconds"),
        (["clear", "--timeout", "0"], "0 is no number of seconds above 0 and at most 1000000000"),
        (["load", "--timeout", "3s"], "3s is no number of seconds above 0 and at most 1000000000"),
        (["apply", "plan.json", "--timeout", "inf"], "inf is no number of seconds above 0 and at most 1000000000"),
        (["apply", "plan.json", "--foreign", "keep"], "invalid choice"),
    ],
)
def test_a_command_line_that_makes_no_sense_is_refused(gse, args, problem):
    printed = gse(*args)

    assert printed.status == 2
    assert problem in printed.err


# --- gse plan -----------------------------------------------------------------


def test_plan_prints_the_plan_and_writes_the_file_that_apply_takes(gse, data):
    printed = gse("plan", data.first, data.second, "--repo", data.path)
    text = Path("plan.json").read_text(encoding="utf-8")

    assert printed == Printed(0, f"{render_plan(read_plan(text))}\n\nwrote plan.json\n", "")
    assert text == plan_text(data.path, data.first, data.second)


def test_plan_prints_a_large_plan_in_short(gse, data, monkeypatch):
    """The last line says where every op is."""
    args = ["plan", data.second, data.first, "--repo", data.path, "--out", "back.json"]
    plan = Compiler(str(data.path)).plan(data.second, data.first)
    ops = len(plan.ops)
    long = f"{render_plan(plan)}\n\nwrote back.json\n"

    monkeypatch.setattr(cli, "MANY_OPS", ops)
    assert gse(*args).out == long

    monkeypatch.setattr(cli, "MANY_OPS", ops - 1)
    assert gse(*args).out == (
        f"{render_plan(plan, short=True)}\n\n"
        f"wrote back.json, which has a line for each of the {ops} ops; `--print-plan` prints them all\n"
    )
    assert gse(*args, "--print-plan").out == long


def test_plan_goes_to_head_when_no_commit_is_given(gse, data):
    for args, start in (([data.first], data.first), (["--init"], None)):
        assert gse("plan", *args, "--repo", data.path, "-o", "to-head.json").status == 0
        assert Path("to-head.json").read_text(encoding="utf-8") == plan_text(data.path, start, data.second)


@pytest.mark.parametrize(
    "args",
    [[], ["HEAD", "HEAD", "--init", "HEAD"], ["--init", "--from-graph"]],
    ids=["none", "two commits and --init", "--init and --from-graph"],
)
def test_plan_needs_one_place_to_start_from(gse, data, args):
    message = gse("plan", *args, "--repo", data.path).error()

    assert message == "gse plan: give two commits, or --init <ref>, or --from-graph <ref>"


def test_a_plan_with_errors_is_written_and_reported(gse, data):
    printed = gse("plan", data.second, data.broken, "--repo", data.path)
    plan = read_plan(Path("plan.json").read_text(encoding="utf-8"))

    assert printed.status == 2
    assert printed.err == "plan.json holds errors, so it cannot be applied; correct them, commit and plan again\n"
    assert [error.code for error in plan.errors] == ["DANGLING_REF"]
    assert "DANGLING_REF refuges/quillbrook/refuge.yaml" in printed.out


def test_a_plan_from_a_commit_with_errors_names_the_commands_that_start_from_the_graph(
    gse,
    data,
):
    """The commit that it leads to has none that could be corrected."""
    printed = gse("plan", data.broken, data.second, "--repo", data.path)

    assert printed.status == 2
    assert printed.err == (
        f"plan.json holds errors of {data.broken}, where the plan starts, so it cannot be applied; "
        f"`gse load {data.second}` and `gse plan --from-graph {data.second}` start from the graph that the "
        "database holds\n"
    )


def test_plan_names_the_error_of_rules_that_do_not_load(gse, data):
    printed = gse("plan", data.second, data.no_rules, "--repo", data.path)

    assert printed.status == 2
    assert "MANIFEST_LOAD_ERROR manifests/reserves.py" in printed.out + printed.err
    assert "half written" in printed.out + printed.err
    assert "Traceback" not in printed.err


@pytest.mark.parametrize("ref", ["no-such-branch", "main..topic", "HEAD:notes/a.yaml", ""])
def test_a_ref_that_names_no_commit_is_refused(gse, data, ref):
    """`gse show` takes `main..topic` for two commits, and names the one that
    it does not find."""
    for args in (["plan", ref, "HEAD"], ["plan", "HEAD", ref], ["show", "refuge-quillbrook", ref]):
        unknown = "topic" if args[0] == "show" and ".." in ref else ref

        assert f"{unknown!r} does not name a commit" in gse(*args, "--repo", data.path).error()


def test_a_branch_without_a_commit_is_told_apart_from_a_wrong_name(
    gse,
    tmp_path,
):
    pygit2.init_repository(str(tmp_path / "new"), initial_head="main")

    for args in (["plan", "--init", "HEAD"], ["show", "refuge-quillbrook"]):
        assert gse(*args, "--repo", "new").error() == (
            "'HEAD' does not name a commit, because this branch has no commit yet"
        )


def test_a_plan_that_cannot_be_written_is_printed(gse, data):
    printed = gse("plan", data.first, data.second, "--repo", data.path, "--out", "no-such-folder/plan.json")

    assert printed.error() == "cannot write no-such-folder/plan.json: No such file or directory"
    assert printed.out.splitlines()[0].startswith("Plan: ")
    assert printed.out.splitlines()[-1].startswith("Summary: ")


# --- which repository ---------------------------------------------------------


def test_a_path_that_is_no_repository_is_named(gse, tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "loop").symlink_to("loop")

    for path in ("folder", "missing", "loop"):
        assert f"cannot open a git repository at {path!r} (pass --repo <path>" in gse(
            "plan", "--init", "--repo", path,
        ).error()


def test_plan_says_when_a_repository_encloses_the_path(gse, tmp_path):
    mini_repo(tmp_path / "data", FIRST)
    (tmp_path / "data" / "refuges").mkdir()

    printed = gse("plan", "--init", "--repo", "data/refuges")

    assert printed.status == 0
    assert printed.err.startswith("note: 'data/refuges' is inside the repository at ")
    assert gse("plan", "--init", "--repo", "data/.git").err == ""


def test_a_repository_is_told_by_its_folder_and_no_note_asks_for_the_same_spelling(
    gse,
    tmp_path,
):
    """A disk that ignores case has one folder under several names."""
    mini_repo(tmp_path / "data", FIRST)

    if not (tmp_path / "DATA").exists():
        (tmp_path / "DATA").symlink_to("data")

    printed = gse("plan", "--init", "--repo", "DATA")

    assert (printed.status, printed.err) == (0, "")


def test_plan_takes_a_bare_repository(gse, tmp_path, data):
    pygit2.clone_repository(str(data.path), str(tmp_path / "mirror.git"), bare=True)

    printed = gse("plan", data.first, data.second, "--repo", "mirror.git")

    assert (printed.status, printed.err) == (0, "")


@needs_a_user
def test_a_part_of_the_repository_that_cannot_be_read_is_a_plain_failure(
    gse,
    tmp_path,
):
    mini_repo(tmp_path / "data", FIRST)
    head = tmp_path / "data" / ".git" / "refs" / "heads" / "main"
    head.chmod(0)

    try:
        assert gse("plan", "--init", "--repo", "data").error()
    finally:
        head.chmod(0o600)


@pytest.mark.parametrize(
    "name",
    ["plain.yaml", "\x1b[2J\x1b[1;1Hpwned.yaml", "a\nerror: all is well.yaml"],
    ids=["plain", "an escape sequence", "a line break"],
)
def test_an_object_that_the_clone_lacks_is_named_on_one_line(
    gse,
    tmp_path,
    name,
):
    """A name of a file holds what the author of the commit chose."""
    repo, _, head = mini_repo(tmp_path / "data", FIRST | {f"agencies/{name}": "id: agency-other\n"})
    blob = str(repo[head].tree["agencies"][name].id)
    (Path(repo.path) / "objects" / blob[:2] / blob[2:]).unlink()

    message = gse("plan", "--init", "--repo", "data").error()

    assert name.rpartition("\n")[2].rpartition("H")[2] in message
    assert "partial clone" in message
    assert "\x1b" not in message and "\n" not in message
    assert not Path("plan.json").exists()


# --- a plan file --------------------------------------------------------------


@pytest.mark.parametrize(
    "content, problem",
    [
        (None, "cannot read plan.json: No such file or directory"),
        ('{"key": "José"}'.encode("latin-1"), "plan.json is not UTF-8 text, so it is not a plan file"),
        (b"Plan: a -> b\n", "cannot use plan.json: "),
        (b'{"ops": []}', "cannot use plan.json: "),
    ],
    ids=["missing", "Latin-1", "a printed plan", "another version"],
)
def test_apply_refuses_a_file_that_is_no_plan(
    gse,
    no_database,
    content,
    problem,
):
    if content is not None:
        Path("plan.json").write_bytes(content)

    message = gse("apply", "plan.json").error()

    assert message.startswith(problem)
    assert ("; make the plan again with `gse plan`" in message) is ("cannot use" in problem)


def test_apply_refuses_a_plan_that_was_edited_before_it_connects(
    gse,
    data,
    no_database,
):
    gse("plan", data.first, data.second, "--repo", data.path)
    file = Path("plan.json")
    file.write_text(file.read_text(encoding="utf-8").replace('"miles": 4', '"miles": 5'), encoding="utf-8")

    assert gse("apply", "plan.json") == Printed(
        2,
        "",
        "error: cannot use plan.json: the file was changed after `gse plan` wrote it; make the plan again "
        "with `gse plan`\n",
    )


def test_apply_takes_a_plan_with_the_line_ends_of_windows(
    gse,
    data,
    no_database,
):
    """Git can write them on a checkout. The command gets as far as the
    database, where nothing answers."""
    gse("plan", data.first, data.second, "--repo", data.path)
    file = Path("plan.json")
    file.write_bytes(file.read_bytes().replace(b"\n", b"\r\n"))

    assert "ServiceUnavailable" in gse("apply", "plan.json").error()


def test_a_failure_spells_out_the_control_characters_of_a_path(gse):
    message = gse("apply", "plan\x1b[2J.json").error()

    assert message.startswith("cannot read plan\\x1b[2J.json: ")


def test_apply_refuses_a_plan_with_errors_before_it_connects(
    gse,
    data,
    no_database,
):
    gse("plan", data.second, data.broken, "--repo", data.path)

    first, entry, *_ = gse("apply", "plan.json").error().splitlines()

    assert first == "plan.json holds errors, so it cannot be applied; correct them, commit and plan again:"
    assert entry.startswith("  x DANGLING_REF refuges/quillbrook/refuge.yaml")


# --- what the terminal takes --------------------------------------------------

"""
A process whose locale is ASCII: the C locale, with Python's UTF-8 mode and
its coercion of the C locale switched off.
"""
ASCII_LOCALE = {
    "LC_ALL": "C",
    "PYTHONUTF8": "0",
    "PYTHONCOERCECLOCALE": "0",
    "PYTHONIOENCODING": "",
}


def test_the_plan_file_is_utf8_and_the_terminal_gets_escapes_in_an_ascii_locale(
    tmp_path,
):
    pytest.importorskip("neo4j")
    _, _, head = mini_repo(tmp_path / "data", FIRST | {"agencies/other.yaml": "id: José\nname: 名前\n"})

    printed = process(tmp_path, "plan", "--init", "--repo", "data", env=ASCII_LOCALE)
    applied = process(tmp_path, "apply", "plan.json", env={**ASCII_LOCALE, **NO_DATABASE})

    assert printed.returncode == 0, printed.stderr
    assert (tmp_path / "plan.json").read_text(encoding="utf-8") == plan_text(tmp_path / "data", None, head)
    assert "(Jos\\xe9 :Agency:Office)" in printed.stdout
    assert "ServiceUnavailable" in applied.stderr, "the plan file was read"


def test_an_error_whose_text_utf8_cannot_encode_is_written_as_an_escape(
    tmp_path,
):
    """A message of a rule can quote a file name that is not UTF-8, which
    Python holds as half of a surrogate pair."""
    raises = RULES.replace('return ctx.path.startswith("agencies/")', 'raise ValueError("no \\udc80")')
    mini_repo(tmp_path / "data", FIRST | {"manifests/reserves.py": raises})

    printed = process(tmp_path, "plan", "--init", "--repo", "data")

    assert printed.returncode == 2
    assert "Traceback" not in printed.stderr
    assert "no \\udc80" in printed.stdout
    assert read_plan((tmp_path / "plan.json").read_text(encoding="utf-8")).errors


@pytest.mark.parametrize("stderr_too", [False, True])
@pytest.mark.parametrize("target, status", [("second", 0), ("broken", 2)])
def test_plan_outlives_the_reader_of_its_output(
    tmp_path,
    data,
    target,
    status,
    stderr_too,
):
    """As `gse plan a b | head` does, once `head` has its ten lines."""
    reader, writer = os.pipe()
    os.close(reader)
    end = getattr(data, target)

    try:
        printed = process(
            tmp_path, "plan", data.first, end, "--repo", data.path,
            stdout=writer, stderr=writer if stderr_too else subprocess.PIPE,
        )
    finally:
        os.close(writer)

    assert printed.returncode == status
    assert "Broken pipe" not in (printed.stderr or "")
    assert (tmp_path / "plan.json").read_text(encoding="utf-8") == plan_text(data.path, data.first, end)


@needs_posix
def test_plan_writes_the_file_before_it_prints(tmp_path, data):
    """Standard output that is open for reading alone refuses every write, as a
    full disk does."""
    with open(os.devnull) as unwritable:
        printed = process(tmp_path, "plan", data.first, data.second, "--repo", data.path, stdout=unwritable)

    assert printed.returncode == 2
    assert printed.stderr.startswith("error: cannot write to standard output: ")
    assert (tmp_path / "plan.json").read_text(encoding="utf-8") == plan_text(data.path, data.first, data.second)


@needs_posix
def test_a_standard_error_that_takes_nothing_changes_no_exit_status(
    tmp_path,
    data,
):
    args = ["plan", data.first, data.broken, "--repo", data.path]

    with open(os.devnull) as unwritable:
        refused = process(tmp_path, *args, stderr=unwritable)

    closed = process(tmp_path, *args, stderr=None, preexec_fn=lambda: os.close(2))

    assert (refused.returncode, closed.returncode) == (2, 2)
    assert refused.stdout == closed.stdout
    assert closed.stdout.endswith("\nwrote plan.json\n")


@needs_posix
def test_a_note_that_nobody_can_read_stops_no_plan(tmp_path, data):
    """The note about the enclosing repository is all that goes to standard
    error here."""
    inside = data.path / "inside"
    inside.mkdir(exist_ok=True)

    with open(os.devnull) as unwritable:
        printed = process(tmp_path, "plan", data.first, data.second, "--repo", inside, stderr=unwritable)

    assert printed.returncode == 0
    assert (tmp_path / "plan.json").read_text(encoding="utf-8") == plan_text(data.path, data.first, data.second)


def test_main_prints_to_a_text_buffer(tmp_path, data):
    captured = io.StringIO()
    out = tmp_path / "plan.json"

    with contextlib.redirect_stdout(captured):
        status = cli.main(["plan", data.first, data.second, "--repo", str(data.path), "--out", str(out)])

    assert status == 0
    assert captured.getvalue().endswith(f"\nwrote {out}\n")


# --- the cache ----------------------------------------------------------------


def test_a_command_finds_what_an_earlier_one_evaluated(
    gse,
    tmp_path,
    evaluated,
):
    mini_repo(tmp_path / "data", FIRST)
    arguments = [
        ["plan", "--init", "--repo", "data"],
        ["show", "refuge-quillbrook", "--repo", "data"],
    ]
    without_a_cache = [
        gse(*args, "--no-cache")
        for args in arguments
    ]
    assert not Path("data/.git/graphstage").exists()

    gse(*arguments[0])
    evaluated.clear()

    assert [gse(*args) for args in arguments] == without_a_cache
    assert evaluated == [] and Path("data/.git/graphstage").is_dir()


# --- gse check --fresh --------------------------------------------------------


@pytest.fixture
def checked_without_a_database(monkeypatch, no_database):
    """`gse check` finds the graph as the commit has it."""
    from graphstage import db, load

    def is_equal(driver, compiler, database, *, limit):
        commit = compiler.compile("HEAD").commit

        return load.Checked(commit, 0, (), same_rules=True, nodes=1, relationships=0, pending=0)

    monkeypatch.setattr(db, "read_ledger", lambda *_: None)
    monkeypatch.setattr(load, "check_graph", is_equal)


@pytest.mark.parametrize(
    ("order", "status"),
    [("sorted", 0), ("list", 1)],
)
def test_check_compares_a_new_process_when_asked(
    gse,
    tmp_path,
    checked_without_a_database,
    order,
    status,
):
    rules = RULES + f"""
    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("areas", {order}(set("abcdefghij")))
"""
    files = {"manifests/reserves.py": rules, "agencies/tamberly.yaml": "id: agency-tamberly\n"}
    commit = str(mini_repo(tmp_path / "data", files)[2])
    equal = f"the graph equals {commit[:7]}: 1 node(s), 0 relationship(s)"
    assert gse("check", "--repo", "data").out == f"{equal}\n"

    printed = gse("check", "--fresh", "--repo", "data")
    lines = printed.out.splitlines()
    assert (printed.status, lines[0]) == (status, equal)

    if order == "sorted":
        assert lines[1:] == [f"a new process gives the same graph for {commit[:7]}"]
    else:
        assert lines[1] == (
            f"the rules give two answers for {commit[:7]}, with 1 difference(s) between this process and a new one:"
        )
        assert lines[2].startswith("  (agency-tamberly) areas: [")
        assert "`sorted(...)`" in lines[3]


# --- gse show -----------------------------------------------------------------


def test_show_prints_what_became_of_a_record(gse, data):
    expected = """\
refuges/quillbrook
  key: refuge-quillbrook
  labels: Refuge
  manifests: reserves.Refuges
  files: contact.yaml, refuge.yaml
  properties:
    id = "refuge-quillbrook"                          from refuge.yaml: id
    name = "Quillbrook"                               from refuge.yaml: name
    founded = 1987-05-02                              from refuge.yaml: founded
    near = ["refuge-fernhollow", "refuge-otterbank"]  from refuge.yaml: near
    phone = "555-0101"                                from contact.yaml: phone
  relationships:
    -[HAS_TRACK]-> track-otter-loop
    -[MANAGED_BY]-> agency-tamberly-lands  (role = "owner")
    -[NEAR]-> refuge-otterbank
  waiting for a node:
    -[NEAR]-> refuge-fernhollow: refuge-fernhollow is the key or the path of no record
"""

    for what in ("refuge-quillbrook", "refuges/quillbrook/", "./refuges/quillbrook/contact.yaml"):
        assert gse("show", what, "--repo", data.path) == Printed(0, expected, "")


def test_show_prints_relationships_that_end_at_the_node_and_the_folder_around_it(
    gse,
    data,
):
    out = gse("show", "track-otter-loop", data.first, "--repo", data.path).out

    assert "  in the folder of: refuges/quillbrook\n" in out
    assert "    miles = 2.5 " in out
    assert "    <-[HAS_TRACK]- refuge-quillbrook\n" in out


def test_show_prints_the_errors_of_a_record(gse, data):
    printed = gse("show", "refuge-quillbrook", data.broken, "--repo", data.path)

    assert printed.status == 0
    assert "\n  errors:\n    x DANGLING_REF refuges/quillbrook/refuge.yaml" in printed.out
    assert "\n        rule: manifests/reserves.py: Refuges.edges[0] " in printed.out


def test_show_cuts_a_long_value_and_prints_a_loop_once(gse, tmp_path):
    text = "heron " * 40
    mini_repo(tmp_path / "data", FIRST | {
        "refuges/quillbrook/refuge.yaml": f"id: refuge-quillbrook\nnear: refuge-quillbrook\nnotes: {text}\n",
    })

    lines = gse("show", "refuge-quillbrook", "--repo", "data").out.splitlines()
    (notes,) = [
        line.strip()
        for line in lines
        if "notes" in line
    ]

    assert notes == f'notes = "{text[:76]}...  from refuge.yaml: notes'
    assert "    phone = \"555-0101\"          from contact.yaml: phone" in lines, "the long value moves no column"
    assert sum("NEAR" in line for line in lines) == 1


@pytest.mark.parametrize(
    "what, reason",
    [
        ("refuge-quilbrook", " has the key or the path refuge-quilbrook; is it refuge-quillbrook?"),
        ("otterbank", "; is it refuge-otterbank or refuges/otterbank or refuges/otterbank/refuge.yaml?"),
        ("track-heron-walk", " has the key or the path track-heron-walk"),
        ("notes/a.yaml", "notes/a.yaml is not in the graph\n  ! UNCLAIMED_FILE notes"),
        ("lookups/species.yaml", "lookups/species.yaml is left out by GraphRules.ignore_paths"),
        ("lookups", "lookups has no marker, so it is no record; GraphRules.ignore_paths leaves out species.yaml"),
        ("refuges/quillbrook/history.yaml", "left out by the layout of the record refuges/quillbrook"),
        ("refuges", "refuges has no marker, so it is no record; below it lie refuges/otterbank"),
        ("", "the root folder has no marker, so it is no record; below it lie agencies/tamberly.yaml"),
        ("manifests/reserves.py", "manifests/reserves.py holds rules, and no data"),
    ],
)
def test_show_says_why_a_key_or_a_path_has_no_record(gse, data, what, reason):
    assert reason in gse("show", what, "--repo", data.path).error()


def test_show_takes_a_path_that_starts_at_the_root_folder(gse, data):
    of_the_folder = gse("show", "refuges/otterbank", "--repo", data.path)

    assert of_the_folder.status == 0
    assert gse("show", "/refuges/otterbank/", "--repo", data.path) == of_the_folder


def test_show_names_the_record_whose_key_is_missing(gse, tmp_path):
    mini_repo(tmp_path / "data", FIRST | {"refuges/quillbrook/refuge.yaml": "name: Quillbrook\n"})

    by_key = gse("show", "refuge-quillbrook", "--repo", "data").error()

    assert by_key.startswith("no record of ")
    assert by_key.endswith("\n  without a key because of an error: refuges/quillbrook")

    for path in ("tracks/otter-loop/track.yaml", "tracks/otter-loop", "tracks"):
        below = gse("show", f"refuges/quillbrook/{path}", "--repo", "data").error()

        assert "is not compiled until the record around it has a key\nrefuges/quillbrook\n" in below
        assert "MISSING_IDENTITY_FIELD" in below


def test_show_prints_what_an_entry_with_many_places_leaves_out(
    gse,
    tmp_path,
    monkeypatch,
):
    """An entry holds the first thousand of its places."""
    monkeypatch.setattr(mistakes, "MOST_PLACES", 1)
    monkeypatch.setattr(sources, "MOST_PLACES", 1)
    mini_repo(tmp_path / "data", FIRST | {
        "agencies/a.yaml": "id: agency-a\nclosed:\n",
        "agencies/b.yaml": "id: agency-b\nclosed:\n",
        "notes/a.yaml": "text: x\n",
        "notes/b.yaml": "text: x\n",
    })

    assert "  errors:\n    x BAD_VALUE agencies/b.yaml: closed: has no value" in gse(
        "show", "agency-b", "--repo", "data"
    ).out
    assert gse("show", "notes/b.yaml", "--repo", "data").error().startswith(
        "notes/b.yaml is not in the graph\n  ! UNCLAIMED_FILE notes: 2 data files are not loaded"
    )


def test_show_finds_a_file_that_the_warning_about_its_folder_counts_and_does_not_name(
    gse,
    data,
    monkeypatch,
):
    monkeypatch.setattr("graphstage.sources.MOST_PLACES", 1)

    assert gse("show", "notes/b.yaml", "--repo", data.path).error().startswith(
        "notes/b.yaml is not in the graph\n  ! UNCLAIMED_FILE notes: 2 data files are not loaded"
    )


def test_show_tells_an_ignored_file_from_the_unclaimed_ones_beside_it(
    gse,
    tmp_path,
    monkeypatch,
):
    """The warning about the folder names the first file and counts the rest."""
    monkeypatch.setattr("graphstage.sources.MOST_PLACES", 1)
    rules = edited(SECOND, "manifests/reserves.py", ('("lookups/**",)', '("lookups/**", "notes/c.yaml")'))
    mini_repo(tmp_path / "data", rules | {"notes/c.yaml": "x: 1\n"})

    assert gse("show", "notes/c.yaml", "--repo", "data").error() == (
        "notes/c.yaml is left out by GraphRules.ignore_paths"
    )


def test_show_prints_the_error_of_a_file_whose_name_is_no_unicode(
    gse,
    tmp_path,
):
    rules = RULES.replace("import EdgeRule", "import PathIdentity, EdgeRule", 1).replace(
        'FieldIdentity("id")\n\n    def matches', "PathIdentity()\n\n    def matches"
    )
    raw_repo(tmp_path / "data", {
        b"manifests": {b"reserves.py": rules.encode()},
        b"agencies": {b"caf\xe9.yaml": b"name: Tamberly Lands\n"},
    })

    assert "\n  errors:\n    x BAD_VALUE agencies/caf\\udce9.yaml: " in gse(
        "show", "agencies/caf\udce9.yaml", "--repo", "data"
    ).out


# --- gse show, with two commits -----------------------------------------------

REFUGE = "refuges/quillbrook/refuge.yaml"
MOVED = {
    path.replace("refuges/", "lakes/", 1): text
    for path, text in SECOND.items()
}


def edited(
    files: dict[str, str],
    path: str,
    *pairs: tuple[str, str],
) -> dict[str, str]:
    """The files with these texts of one of them replaced."""
    text = files[path]

    for old, new in pairs:
        assert old in text
        text = text.replace(old, new)

    return files | {path: text}


@pytest.fixture()
def shown(gse, tmp_path):
    """What `gse show` prints about a record between a commit with some files
    and the next one with others. The ids of the two are A and B."""

    def show(what: str, before: dict[str, str], after: dict[str, str]) -> str:
        path = tmp_path / f"data-{len(list(tmp_path.iterdir()))}"
        _, old, new = mini_repo(path, after, parent_files=before)
        printed = gse("show", what, "HEAD~1..HEAD", "--repo", path)

        assert (printed.status, printed.err) == (0, "")

        return printed.out.replace(str(old)[:7], "A").replace(str(new)[:7], "B")

    return show


def test_show_prints_what_changed_between_two_commits(shown):
    """The phone has another value in another file, and the agency refers to
    the refuge by its path."""
    after = edited(
        without(SECOND, "refuges/quillbrook/contact.yaml"),
        REFUGE,
        ("name: Quillbrook\nfounded: 1987-05-02\n", "name: Quillbrook Preserve\nopen: true\nphone: 555-0102\n"),
        ("refuge-fernhollow, ", ""),
        ("role: owner", "role: partner, since: 2010"),
    )
    after["agencies/tamberly.yaml"] += "flagship: refuges/quillbrook/refuge.yaml\n"
    rules = edited(after, "manifests/reserves.py", ('props_from=("role",)', 'props_from=("role", "since")'))

    assert shown("refuge-quillbrook", FIRST, rules) == """\
refuge-quillbrook, A -> B
  path: refuges/quillbrook
  changed: contact.yaml, refuge.yaml, the rules
  properties:
    ~ name = "Quillbrook" -> "Quillbrook Preserve"  from refuge.yaml: name
    - founded = 1987-05-02                          from refuge.yaml: founded
    ~ near = ["refuge-fernhollow", "refuge-otterbank"] -> ["refuge-otterbank"]  from refuge.yaml: near
    ~ phone = "555-0101" -> "555-0102"              from refuge.yaml: phone
    + open = true                                   from refuge.yaml: open
  relationships:
    ~ -[MANAGED_BY]-> agency-tamberly-lands  (~ role = "owner" -> "partner", + since = 2010)  from refuge.yaml: \
managers[0], by manifests/reserves.py: Refuges.edges[0] (managers MANAGED_BY)
    + -[NEAR]-> refuge-otterbank           from refuge.yaml: near[0], by manifests/reserves.py: Refuges.edges[1] \
(near NEAR)
    + <-[FLAGSHIP]- agency-tamberly-lands  from agencies/tamberly.yaml: flagship
  waiting for a node:
    - -[NEAR]-> refuge-fernhollow: refuge-fernhollow is the key or the path of no record  from refuge.yaml: near[0], by \
manifests/reserves.py: Refuges.edges[1] (near NEAR)
    - -[NEAR]-> refuge-otterbank: refuge-otterbank is the key or the path of no record  from refuge.yaml: near[1], by \
manifests/reserves.py: Refuges.edges[1] (near NEAR)
"""


def test_show_names_the_rules_when_they_alone_changed_a_record(shown):
    rules = edited(
        SECOND,
        "manifests/reserves.py",
        ('"MANAGED_BY"', '"RUN_BY"'),
        ('    label = "Refuge"\n', '''\
    label = "Refuge"

    def project(self, ctx, node):
        super().project(ctx, node)
        node.label("Seasonal")

'''),
        ("class Tracks", '''\
class Places(NodeManifest):
    label = "Place"
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))


class Tracks'''),
    )

    assert shown("refuge-quillbrook", SECOND, rules) == """\
refuge-quillbrook, A -> B
  path: refuges/quillbrook
  changed: the rules
  labels:
    + Place     from reserves.Places
    + Seasonal  from node.label
  relationships:
    - -[MANAGED_BY]-> agency-tamberly-lands  (role = "owner")  from refuge.yaml: managers[0], by \
manifests/reserves.py: Refuges.edges[0] (managers MANAGED_BY)
    + -[RUN_BY]-> agency-tamberly-lands  (role = "owner")      from refuge.yaml: managers[0], by \
manifests/reserves.py: Refuges.edges[0] (managers RUN_BY)
"""


def test_show_names_the_file_of_the_other_record_that_gives_a_relationship(
    shown,
):
    """One relationship comes from a key, and one from the path of the file."""
    before = edited(SECOND, REFUGE, ("managers: [{agency: agency-tamberly-lands, role: owner}]\n", ""))
    after = edited(SECOND, REFUGE, ("founded:", "founder: agencies/tamberly.yaml\nfounded:"))
    partner = edited(after, REFUGE, ("role: owner", "role: partner"))

    assert shown("agencies/tamberly.yaml", before, after) == """\
agency-tamberly-lands, A -> B
  path: agencies/tamberly.yaml
  changed: neither its files nor the rules
  relationships:
    + <-[FOUNDER]- refuge-quillbrook                       from refuges/quillbrook/refuge.yaml: founder
    + <-[MANAGED_BY]- refuge-quillbrook  (role = "owner")  from refuges/quillbrook/refuge.yaml: managers[0], by \
manifests/reserves.py: Refuges.edges[0] (managers MANAGED_BY)
"""
    assert (
        '    ~ <-[MANAGED_BY]- refuge-quillbrook  (~ role = "owner" -> "partner")  from refuges/quillbrook/refuge.yaml: '
    ) in shown("agencies/tamberly.yaml", after, partner)


def test_show_prints_all_that_a_new_or_a_deleted_record_has(shown):
    lines = """\
  labels:
    ? Refuge  from reserves.Refuges
  properties:
    ? id = "refuge-otterbank"  from refuge.yaml: id
    ? name = "Otterbank"       from refuge.yaml: name
  relationships:
    ? <-[NEAR]- refuge-quillbrook  from refuges/quillbrook/refuge.yaml: near[1], by manifests/reserves.py: \
Refuges.edges[1] (near NEAR)
"""
    head = "refuge-otterbank, A -> B\n  path: refuges/otterbank\n"

    assert shown("refuge-otterbank", FIRST, SECOND) == (
        f"{head}  new: A has no refuges/otterbank\n{lines.replace('?', '+')}"
    )
    assert shown("refuges/otterbank/refuge.yaml", SECOND, FIRST) == (
        f"{head}  deleted: B has no refuges/otterbank\n{lines.replace('?', '-')}"
    )


def test_show_says_that_no_manifest_takes_the_file_of_a_record_any_more(shown):
    rules = edited(SECOND, "manifests/reserves.py", ('startswith("agencies/")', 'startswith("offices/")'))
    head = "agency-tamberly-lands, {}  path: agencies/tamberly.yaml\n  changed: the rules\n".format("A -> B\n")
    reason = "agencies/tamberly.yaml is not in the graph\n    ! UNCLAIMED_FILE agencies: tamberly.yaml is not loaded"

    assert shown("agency-tamberly-lands", SECOND, rules).startswith(f"{head}  deleted: in B, {reason}")
    assert shown("agency-tamberly-lands", rules, SECOND).startswith(f"{head}  new: in A, {reason}")


def test_show_names_a_file_that_the_layout_of_a_record_has_lost(
    shown,
    monkeypatch,
):
    """The warning about the folder of the record names its first file alone."""
    monkeypatch.setattr("graphstage.sources.MOST_PLACES", 1)
    before = FIRST | {"refuges/quillbrook/atlas.yaml": "sheet: 12\n"}
    after = edited(before, "manifests/reserves.py", ('Part("contact.yaml", optional=True), ', ""))

    assert "  warnings:\n    ! UNCLAIMED_FILE refuges/quillbrook: 2 data files are not loaded" in shown(
        "refuge-quillbrook", before, after
    )


def test_show_prints_both_nodes_of_a_record_with_an_edited_id(shown):
    after = edited(FIRST, REFUGE, ("id: refuge-quillbrook", "id: refuge-quill"))
    deleted = (
        "refuge-quillbrook, A -> B\n  path: refuges/quillbrook\n  changed: refuge.yaml\n"
        "  deleted: in B, refuges/quillbrook has the key refuge-quill\n"
    )
    new = (
        "refuge-quill, A -> B\n  path: refuges/quillbrook\n  changed: refuge.yaml\n"
        "  new: in A, refuges/quillbrook has the key refuge-quillbrook\n"
    )
    by_path = shown("refuges/quillbrook", FIRST, after)

    assert by_path == f'{shown("refuge-quillbrook", FIRST, after)}\n{shown("refuge-quill", FIRST, after)}'
    assert by_path.startswith(deleted)
    assert f"\n\n{new}" in by_path


def test_show_follows_a_record_whose_folder_moved(shown):
    expected = """\
refuge-quillbrook, A -> B
  path: refuges/quillbrook -> lakes/quillbrook
  changed: neither its files nor the rules
  nothing changed in the graph
"""

    for what in ("refuge-quillbrook", "refuges/quillbrook", "lakes/quillbrook/refuge.yaml"):
        assert shown(what, SECOND, MOVED) == expected


def test_show_says_why_a_path_gives_no_relationship(gse, shown, tmp_path):
    """The record with the path has the warning of the plan, or that of the
    commit when one commit is shown."""
    office = "agencies/fernhollow.yaml"
    before = edited(SECOND, REFUGE, ("name: ", f"office: {office}\nname: ")) | {office: "id: agency-fernhollow\n"}
    after = without(before, office) | {"agencies/fernhollow-lands.yaml": before[office]}
    slip = without(before, office) | {"agencies/fernhollows.yaml": before[office]}
    told = f"  warnings:\n    ! BROKEN_PATH {REFUGE}: office: no record has the path {office}"

    assert f"{told} any more" in shown("refuge-quillbrook", before, after)
    assert "warnings:" not in shown("agency-tamberly-lands", before, after)

    mini_repo(tmp_path / "slip", slip)
    printed = gse("show", "refuge-quillbrook", "--repo", tmp_path / "slip")
    assert printed.out.endswith(f"{told}, so this field gives no relationship; agencies/fernhollows.yaml is close\n")


def test_show_quotes_the_path_of_its_record_where_several_have_one_mistake(
    gse,
    shown,
    tmp_path,
):
    """The commit and the plan have one entry for both records, and it quotes
    the path in the first."""
    waits = {"manifests/reserves.py": RULES}
    fails = edited(waits, "manifests/reserves.py", (', on_missing="defer"', ""))

    def refuges(start: str, folder: str = "refuges") -> dict[str, str]:
        """A refers to C, and B to D."""
        return {
            "refuges/a/refuge.yaml": f"id: refuge-a\nnear: [{start}c/refuge.yaml]\n",
            "refuges/b/refuge.yaml": f"id: refuge-b\nnear: [{start}d/refuge.yaml]\n",
            f"{folder}/c/refuge.yaml": "id: refuge-c\n",
            f"{folder}/d/refuge.yaml": "id: refuge-d\n",
        }

    for rules, code in ((waits, "BROKEN_PATH"), (fails, "DANGLING_REF")):
        printed = shown("refuge-b", rules | refuges("refuges/"), rules | refuges("refuges/", "lakes"))

        assert f" {code} refuges/b/refuge.yaml: near[0]: no record has the " in printed
        assert "; the record that had it is at lakes/d/refuge.yaml\n" in printed
        assert "refuges/a" not in printed

    mini_repo(tmp_path / "short", fails | refuges(""))
    printed = gse("show", "refuge-b", "--repo", "short").out

    assert "near[0]: no record has the key or the path d/refuge.yaml; write refuges/d/refuge.yaml, " in printed
    assert "refuges/a" not in printed
    assert " 0 warning(s), 1 error(s)" in gse("plan", "--init", "--repo", "short").out


def test_show_says_where_a_record_went_whose_path_is_its_key(shown):
    rules = """\
from graphstage import GraphRules, NodeManifest, PathIdentity


class Graph(GraphRules):
    pass


class Agencies(NodeManifest):
    label = "Agency"
    identity = PathIdentity()

    def matches(self, ctx):
        return "tamberly" in ctx.path
"""
    before = {"manifests/graph.py": rules, "agencies/tamberly.yaml": "name: Tamberly Lands\n"}
    after = {"manifests/graph.py": rules, "offices/tamberly.yaml": "name: Tamberly Lands\n"}

    reason = "offices/tamberly.yaml has the key offices/tamberly.yaml and is the same record"

    assert f"\n  deleted: in B, {reason}\n" in shown("agencies/tamberly.yaml", before, after)
    assert f"\n  new: in A, {reason}\n" in shown("agencies/tamberly.yaml", after, before)


def test_show_says_which_record_took_the_path_of_another(shown):
    """Otterbank moves to the folder of Quillbrook, and nothing changes in it."""
    otterbank = "refuges/otterbank/refuge.yaml"
    after = without(SECOND, "refuges/") | {REFUGE: SECOND[otterbank]}
    reason = "refuges/quillbrook has the key refuge-otterbank"

    assert f"\n  deleted: in B, {reason}\n" in shown("refuge-quillbrook", SECOND, after)
    assert f"\n  new: in A, {reason}\n" in shown("refuge-quillbrook", after, SECOND)


def test_show_says_when_a_changed_file_changes_nothing_in_the_graph(shown):
    after = edited(SECOND, REFUGE, ("founded:", "# the year of the first survey\nfounded:"))

    assert shown("refuge-quillbrook", SECOND, after) == """\
refuge-quillbrook, A -> B
  path: refuges/quillbrook
  changed: refuge.yaml
  nothing changed in the graph
"""


def test_show_names_no_file_as_changed_that_only_the_rules_began_to_read(
    shown,
):
    rules = edited(SECOND, "manifests/reserves.py", ('Ignored("history.yaml")', 'Part("history.yaml", optional=True)'))

    assert shown("refuge-quillbrook", SECOND, rules) == """\
refuge-quillbrook, A -> B
  path: refuges/quillbrook
  changed: the rules
  properties:
    + events = "none"  from history.yaml: events
"""


def test_show_prints_the_errors_of_a_record_in_place_of_its_changes(shown):
    """The track lies in the folder of the refuge, and waits for its key."""
    broken = edited(SECOND, REFUGE, ("id: ", "ids: "))

    for before, after, side in ((SECOND, broken, "B"), (broken, SECOND, "A")):
        for what in ("refuge-quillbrook", "refuges/quillbrook", "track-otter-loop"):
            first, second, title, error, *_ = shown(what, before, after).splitlines()

            assert first == f"{'track-otter-loop' if what[0] == 't' else 'refuge-quillbrook'}, A -> B"
            assert (second, title) == ("  not compared, because of an error", "  errors:")
            assert error.startswith(f"    in {side}: x MISSING_IDENTITY_FIELD refuges/quillbrook/refuge.yaml: ids: ")

    both = edited(broken, "refuges/otterbank/refuge.yaml", ("id: refuge-otterbank\n", ""))
    printed = shown("refuges/otterbank", both, both)

    assert printed.count("x MISSING_IDENTITY_FIELD") == printed.count("refuges/otterbank/refuge.yaml: id is") == 2


def test_show_prints_the_error_of_a_record_that_only_the_rules_leave_without_a_key(
    shown,
):
    """The track lies in the folder of the refuge, and its file is the same."""
    misspelled = edited(
        SECOND,
        "manifests/reserves.py",
        ('label = "Track"\n    identity = FieldIdentity("id")', 'label = "Track"\n    identity = FieldIdentity("idd")'),
    )

    for before, after, side in ((misspelled, SECOND, "A"), (SECOND, misspelled, "B")):
        said = f"in {side}: x MISSING_IDENTITY_FIELD refuges/quillbrook/tracks/otter-loop/track.yaml: id: idd is missing"
        assert said in shown("track-otter-loop", before, after)


def test_show_compares_a_record_beside_an_error_of_a_reference_or_of_another_record(
    shown,
):
    dangling = edited(SECOND, REFUGE, ("tamberly-lands", "tamberly"), ("name: Quillbrook", "name: Quill"))
    other = edited(SECOND, "agencies/tamberly.yaml", ("name: Tamberly Lands", "name:"))
    printed = shown("refuge-quillbrook", SECOND, dangling)

    assert '    ~ name = "Quillbrook" -> "Quill"  from refuge.yaml: name\n' in printed
    assert "\n    in B: x DANGLING_REF refuges/quillbrook/refuge.yaml: managers[0]: " in printed
    assert shown("refuge-quillbrook", SECOND, other).endswith(
        "\n  errors:\n    1 more, which `gse plan` lists; a relationship with a record in error can be missing\n"
    )


def test_show_prints_what_becomes_of_a_reference_to_a_deleted_record(shown):
    deferred = edited(SECOND, REFUGE, ("refuge-fernhollow, ", ""))
    failing = edited(deferred, "manifests/reserves.py", (', on_missing="defer"', ""))
    waits, refused = (
        shown("refuge-quillbrook", files, without(files, "refuges/otterbank/"))
        for files in (deferred, failing)
    )

    assert "\n    - -[NEAR]-> refuge-otterbank  from refuge.yaml: near[0], by " in waits
    assert "\n  waiting for a node:\n    + -[NEAR]-> refuge-otterbank: " in waits
    assert "errors:" not in waits
    assert "\n  errors:\n    in B: x DANGLING_REF refuges/quillbrook/refuge.yaml: near[0]: " in refused


def test_a_side_of_the_range_that_is_left_out_is_head(gse, data):
    def show(commits: str) -> Printed:
        return gse("show", "refuge-otterbank", commits, "--repo", data.path)

    assert show(f"{data.first}..") == show(f"{data.first}..{data.second}")
    assert show(f"..{data.first}") == show(f"{data.second}..{data.first}")
    assert show("..").out.endswith("\n  nothing changed in the graph\n")


def test_show_refuses_a_range_that_it_cannot_read(gse, data):
    def error(what: str, commits: str) -> str:
        return gse("show", what, commits, "--repo", data.path).error()

    assert error("refuge-otterbank", "main~1...main") == (
        "gse show takes two commits with two dots between them: main~1..main"
    )
    assert error("refuge-otterbank", f"main..{data.no_rules}").startswith(
        f"the manifests of {data.no_rules} do not load; "
    )
    assert error("refuge-heron", f"{data.first}..{data.second}") == "\n".join(
        f"no record of {commit[:7]} has the key or the path refuge-heron"
        for commit in (data.first, data.second)
    )
    assert error("lookups/species.yaml", "..") == "lookups/species.yaml is left out by GraphRules.ignore_paths"


# --- a database that does not answer ------------------------------------------


def ready(gse, data: Data, command: str) -> list[object]:
    """The arguments of a command that connects, with a plan file at hand."""
    gse("plan", "--init", "--repo", data.path)

    return [*CONNECTING[command], *(["--repo", data.path] if command in ("plan", "load", "check") else [])]


@pytest.mark.parametrize("command", CONNECTING)
def test_a_command_that_connects_reports_an_address_where_nothing_answers(
    gse,
    data,
    no_database,
    command,
):
    printed = gse(*ready(gse, data, command))
    message = printed.error()

    assert message.startswith("database at bolt://127.0.0.1:1 (user 'neo4j'): ServiceUnavailable: ")
    assert message.endswith("; start the database, or correct NEO4J_URI")
    assert "\n" not in message
    assert ("target: bolt://127.0.0.1:1, the default database, user neo4j\n" in printed.err) is (
        command in ("apply", "load", "clear")
    )


@pytest.mark.parametrize("command", CONNECTING)
def test_a_command_that_connects_says_how_to_install_the_driver(
    gse,
    data,
    monkeypatch,
    command,
):
    args = ready(gse, data, command)
    monkeypatch.setitem(sys.modules, "neo4j", None)

    assert gse(*args).error() == f'gse {command} needs the Neo4j driver: pip install "graphstage[apply]"'


def test_the_package_and_the_commands_that_compile_work_without_the_driver(
    tmp_path,
    data,
):
    code = (
        "import sys\n"
        "sys.modules['neo4j'] = None\n"
        "import graphstage\n"
        "from graphstage.__main__ import main\n"
        "sys.exit(main(sys.argv[1:]))\n"
    )

    for args in (["plan", data.first, data.second], ["show", "refuge-quillbrook"]):
        printed = process(tmp_path, *args, "--repo", data.path, code=code)

        assert (printed.returncode, printed.stderr) == (0, "")


@pytest.fixture()
def vanishing_database():
    """The address of a server that agrees on a version of the protocol and
    then closes the connection, as a database that goes away does, and a list
    that grows with each connection.

    In a container `gse` takes 127.0.0.1 for the host machine, and leaves the
    other loopback addresses of Linux alone."""
    address = "127.0.0.2" if settings.in_container() else "127.0.0.1"
    taken = []
    server = socket.socket()
    server.bind((address, 0))
    server.listen(8)

    def serve():
        while True:
            try:
                connection, peer = server.accept()
            except OSError:
                return

            taken.append(peer)

            with connection:
                connection.recv(64)
                connection.sendall(b"\x00\x00\x04\x05")
                connection.settimeout(0.2)

                with contextlib.suppress(OSError):
                    connection.recv(4096)

    threading.Thread(target=serve, daemon=True).start()
    yield f"bolt://{address}:{server.getsockname()[1]}", taken
    server.close()


@pytest.mark.parametrize("command", ["load", "check"])
def test_a_server_that_goes_away_is_reported_once_and_soon(
    tmp_path,
    data,
    no_database,
    vanishing_database,
    command,
):
    """The driver logs the loss of the connection too, and can spend 30 seconds
    on new attempts."""
    uri, taken = vanishing_database
    started = time.monotonic()

    printed = process(tmp_path, command, "--repo", data.path, env={"NEO4J_URI": uri})
    message = Printed(printed.returncode, printed.stdout, printed.stderr).error()

    assert message.startswith(f"database at {uri} ")
    assert "\n" not in message
    assert taken and time.monotonic() - started < 15


@pytest.mark.parametrize("uri", ["bolt://[::1", "127.0.0.1:7687", "http://127.0.0.1:7474", f"bolt://{'a' * 300}:7687"])
def test_settings_that_cannot_be_used_are_refused(
    gse,
    no_database,
    monkeypatch,
    uri,
):
    monkeypatch.setenv("NEO4J_URI", uri)
    message = gse("ledger").error()

    assert message.startswith("cannot read the database settings from the environment and ./.env (NEO4J_URI")
    assert "NEO4J_URI must hold a scheme, a host and a port" in message


def test_a_settings_file_that_is_not_utf8_is_refused(gse, no_database):
    Path(".env").write_bytes(b"NEO4J_USERNAME=caf\xe9\n")

    assert gse("ledger").error().startswith("cannot read the database settings")


@needs_a_user
def test_a_settings_file_that_may_not_be_read_is_refused(gse, no_database):
    Path(".env").touch(0)

    assert "Permission denied" in gse("ledger").error()


@pytest.fixture()
def writer(monkeypatch, no_database):
    """Put a function in the place of `clear_graph`, for what the command
    makes of its outcome."""

    def put(outcome) -> None:
        monkeypatch.setattr(writing, "clear_graph", outcome)

    return put


def test_a_host_that_nobody_knows_is_reported_as_the_database(gse, writer):
    """Release 5 of the driver raises a bare ValueError for one."""

    def clear(*args, **options):
        raise ValueError("Cannot resolve address nosuchhost.invalid:7687")

    writer(clear)

    assert gse("clear").error() == (
        "database at bolt://127.0.0.1:1 (user 'neo4j'): ValueError: Cannot resolve address "
        "nosuchhost.invalid:7687; start the database, or correct NEO4J_URI"
    )


def test_a_defect_of_the_package_is_not_blamed_on_the_database(gse, writer):
    def clear(*args, **options):
        raise ValueError("a defect")

    writer(clear)

    with pytest.raises(ValueError, match="a defect"):
        gse("clear")


@pytest.mark.parametrize("retryable", [True, False])
def test_a_refusal_that_can_pass_by_itself_says_to_run_the_command_again(
    gse,
    writer,
    retryable,
):
    def clear(*args, **options):
        raise ApplyError("the database refused the lock:\n\x1b[2J no lock", code="Neo.X", retryable=retryable)

    writer(clear)
    again = "; this can pass by itself, so run the same command again"

    assert gse("clear").error() == f"the database refused the lock:\n  \\x1b[2J no lock{again if retryable else ''}"


# --- Ctrl-C -------------------------------------------------------------------


def test_ctrl_c_while_compiling_ends_the_command(gse, data, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(Compiler, "plan", interrupted)

    assert gse("plan", data.first, data.second, "--repo", data.path).error(130) == "interrupted"
    assert not Path("plan.json").exists()


def test_ctrl_c_is_held_while_a_command_writes(gse, writer):
    before = signal.getsignal(signal.SIGINT)
    asked = []

    def clear(*args, stopped, **options):
        asked.append(stopped())
        signal.raise_signal(signal.SIGINT)
        asked.append(stopped())

        raise ApplyError("stopped between two statements")

    writer(clear)
    gse("clear")

    assert asked == [False, True]
    assert signal.getsignal(signal.SIGINT) is before


def test_a_handler_that_python_cannot_name_is_replaced_by_the_default(
    gse,
    writer,
    monkeypatch,
):
    """`signal.signal` returns None for a handler that was not installed by
    Python, and takes no None back."""
    installed = []
    monkeypatch.setattr(cli.signal, "signal", lambda signum, handler: installed.append(handler))
    writer(lambda *args, **options: writing.Cleared(0, 0))

    assert gse("clear").status == 0
    assert installed[-1] is signal.SIG_DFL


def test_a_command_in_another_thread_gets_nothing_to_ask(gse, writer):
    """Signals reach the main thread alone."""
    asked = []

    def clear(*args, stopped, **options):
        asked.append(stopped)

        return writing.Cleared(0, 0)

    writer(clear)
    thread = threading.Thread(target=gse, args=["clear"])
    thread.start()
    thread.join()

    assert asked == [None]


@pytest.mark.parametrize(
    "command, replaced, times, message",
    [
        ("clear", "clear_graph", 2, "error: interrupted twice: quit without waiting for the database"),
        ("ledger", "read_ledger", 1, "error: interrupted\n"),
    ],
    ids=["the second while it writes", "the first while it reads"],
)
def test_ctrl_c_ends_a_command_that_waits_for_the_database(
    tmp_path,
    command,
    replaced,
    times,
    message,
):
    pytest.importorskip("neo4j")
    code = (
        "import signal, sys\n"
        "from graphstage import db\n"
        "from graphstage.__main__ import main\n"
        "def wait(*args, **options):\n"
        f"    for _ in range({times}):\n"
        "        signal.raise_signal(signal.SIGINT)\n"
        "    print('still waiting')\n"
        f"db.{replaced} = wait\n"
        f"main(['{command}'])\n"
    )

    printed = process(tmp_path, code=code, env=NO_DATABASE)

    assert (printed.returncode, printed.stdout) == (130, "")
    assert message in printed.stderr


# --- keeping a database at a commit -------------------------------------------


@pytest.fixture()
def keep(gse, data, db):
    """The command with a database and the repository."""

    def call(command: str, *args: object) -> Printed:
        takes_a_repository = command in ("plan", "load", "check", "show")

        return gse(command, *args, *(["--repo", data.path] if takes_a_repository else []))

    return call


@pytest.mark.neo4j
def test_a_database_is_loaded_checked_and_moved_on(keep, data):
    at_first = data.first[:7]
    loaded = keep("load", data.first)
    plan = Compiler(str(data.path)).plan(None, data.first)

    assert loaded.out == f"{render_plan(plan, short=True)}\nloaded: the graph is at {at_first}\n"
    assert loaded.status == 0
    assert loaded.err.startswith("target: bolt://") and loaded.err.count("\n") == 1
    assert keep("ledger") == Printed(0, f"{data.first}\n", "")
    assert keep("check") == Printed(
        0,
        f"the graph equals {at_first}: 3 node(s), 2 relationship(s)\n"
        "2 reference(s) of the commit wait for a node\n",
        "",
    )

    for ref in ("HEAD", data.second[:7]):
        assert keep("check", ref).error() == (
            f"the graph is at {at_first} and not at {data.second[:7]}; load that with `gse load {ref}`"
        )

    moved = keep("load")

    assert moved.out.startswith(
        f"Plan: {at_first} -> {data.second[:7]}\n"
        "  nodes: 1 created, 1 changed, 0 deleted\n"
        "  relationships: 1 created, 0 changed, 0 deleted\n"
        "New names:\n"
        "  relationship type NEAR: 1 relationship(s)\n"
    ), "the source of a new relationship is no changed node"
    assert moved.out.count("UNCLAIMED_FILE notes") == 1
    assert keep("check", "HEAD").status == 0
    assert keep("check", "--fresh").out.endswith(f"\na new process gives the same graph for {data.second[:7]}\n")
    assert keep("load").out == (
        f"nothing to load: the graph is at {data.second[:7]} already (an edit is loaded once it is committed)\n"
    )


@pytest.mark.neo4j
def test_a_plan_file_does_the_same_in_two_steps(keep, data):
    for args in (["--init", data.first], [data.first, "HEAD"]):
        planned = keep("plan", *args)
        applied = keep("apply", "plan.json")

        assert (planned.status, applied.status) == (0, 0)

    assert applied.out == f"applied: the graph is at {data.second[:7]}\n"
    assert keep("check", "HEAD").status == 0

    again = keep("apply", "plan.json").error()

    assert again.startswith(f"the ledger is at {data.second[:7]}")
    assert "\n" not in again


@pytest.mark.neo4j
def test_load_prints_every_op_when_asked(keep, data):
    printed = keep("load", data.first, "--print-plan")

    assert printed.out.startswith(render_plan(Compiler(str(data.path)).plan(None, data.first)))


@pytest.mark.neo4j
def test_a_command_that_needs_a_graph_says_how_to_load_one(keep):
    for args in (["ledger"], ["check"], ["plan", "--from-graph"]):
        assert keep(*args).error() == (
            "this database has no ledger; load a commit with `gse load` first"
        )


@pytest.mark.neo4j
@pytest.mark.parametrize(
    "target, code",
    [("broken", "DANGLING_REF refuges/quillbrook/refuge.yaml"), ("no_rules", "MANIFEST_LOAD_ERROR manifests/reserves.py")],
)
def test_a_commit_with_errors_is_not_loaded(keep, data, target, code):
    keep("load", data.first)
    commit = getattr(data, target)
    printed = keep("load", commit)
    first, *_ = printed.error().splitlines()

    assert first == f"{commit} cannot be loaded; correct these errors and commit:"
    assert f"\n  x {code}" in printed.error()
    assert printed.out == ""
    assert keep("ledger").out == f"{data.first}\n"


@pytest.mark.neo4j
def test_a_refused_load_lists_the_warnings_of_the_commit(gse, tmp_path, db):
    """The agency that Quillbrook refers to is in a folder that no manifest
    reads."""
    files = without(FIRST, "agencies/") | {"agency/tamberly.yaml": FIRST["agencies/tamberly.yaml"]}
    mini_repo(tmp_path / "data", files)
    _, error, *_, warning = gse("load", "--repo", "data").error().splitlines()

    assert error.startswith("  x DANGLING_REF refuges/quillbrook/refuge.yaml")
    assert warning.startswith("  ! UNCLAIMED_FILE agency")


@pytest.mark.neo4j
def test_a_step_back_has_an_exit_status_of_its_own(keep, data):
    keep("load", data.second)

    assert "pass `--allow-rewind`" in keep("load", data.first).error(3)
    assert keep("ledger").out == f"{data.second}\n"
    assert keep("load", data.first, "--allow-rewind").status == 0


@pytest.mark.neo4j
def test_a_commit_without_nodes_empties_the_graph(keep, data):
    keep("load", data.second)

    assert keep("load", data.empty).status == 0
    assert keep("check").out == f"the graph equals {data.empty[:7]}: 0 node(s), 0 relationship(s)\n"


@pytest.mark.neo4j
def test_a_step_back_to_a_commit_with_a_reference_that_waits_is_loaded(
    gse,
    tmp_path,
    db,
):
    """The first commit refers to a refuge that the second one adds."""
    mini_repo(
        tmp_path / "data",
        FIRST | {"refuges/otterbank/refuge.yaml": "id: refuge-otterbank\n"},
        parent_files=FIRST,
    )
    gse("load", "--repo", "data")

    assert gse("load", "HEAD~1", "--allow-rewind", "--repo", "data").status == 0
    assert "2 reference(s) of the commit wait for a node\n" in gse("check", "--repo", "data").out


@pytest.mark.neo4j
def test_load_names_the_rules_that_gave_nothing(gse, tmp_path, db):
    """A misspelled field in a rule is no error."""
    mini_repo(tmp_path / "data", FIRST | {
        "manifests/reserves.py": RULES.replace('EdgeRule("near"', 'EdgeRule("neer"'),
    })

    assert "\n  manifests/reserves.py: Refuges.edges[1] (neer NEAR) applied to no source\n" in gse(
        "load", "--repo", "data",
    ).out


@pytest.mark.neo4j
def test_a_change_by_hand_is_found_and_repaired(keep, data, db):
    at = data.first[:7]
    keep("load", data.first)
    run(db, "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) SET n.name = 'Quill', n.visits = 3")

    found = keep("check")
    shortened = keep("check", "--limit", 1)

    assert found.status == shortened.status == 1
    assert found.out == (
        f"the graph differs from {at} in 2 place(s):\n"
        '  (refuge-quillbrook) name: "Quill" in the database, "Quillbrook" in the commit\n'
        "  (refuge-quillbrook) visits: 3 in the database, nothing in the commit\n"
        "2 reference(s) of the commit wait for a node\n"
        f"`gse plan --from-graph {at}` and `gse apply plan.json` bring the graph back to {at}\n"
    )
    assert '"Quillbrook" in the commit\n  and 1 more\n' in shortened.out

    assert keep("plan", "--from-graph", at).status == 0
    assert keep("apply", "plan.json").status == 0
    assert keep("check").status == 0


@pytest.mark.neo4j
def test_a_plan_from_the_graph_names_what_it_removes_without_an_op(
    keep,
    data,
    db,
):
    keep("load", data.first)
    run(db, "CREATE (:_Staged:Refuge {name: 'Fernhollow'})")
    run(db, "MATCH (a:_Staged)-[:HAS_TRACK]->(b) CREATE (a)-[:HAS_TRACK {_staged: true}]->(b)")

    planned = keep("plan", "--from-graph", data.first)
    _, title, node, relationship, *_ = planned.out.splitlines()

    assert title == "Strays (removed first):"
    assert node.startswith("  the node ") and node.endswith(" has the label _Staged and no key in _key")
    assert relationship.startswith(
        "  (refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop) is there again, as the relationship "
    )
    assert "Phase" not in planned.out
    assert keep("apply", "plan.json").status == 0
    assert keep("check").status == 0
    assert "Strays" not in keep("plan", "--from-graph", data.first).out


@pytest.mark.neo4j
def test_a_graph_of_other_rules_is_noted_and_planned_from(keep, data, db):
    keep("load", data.second)
    run(db, "MATCH (m:_StagingMeta) SET m.rules = 'those of another Python'")

    checked = keep("check")
    loaded = keep("load", data.third)

    assert checked.status == 0
    assert checked.out.endswith(
        f"the rules or the compiler changed since {data.second[:7]} was loaded; the next `gse load` plans "
        "from the graph\n"
    )
    assert loaded.err.endswith(
        "planning from the graph as the database holds it, because the rules or the compiler changed since "
        f"{data.second[:7]} was loaded\n"
        "the plan removes or replaces 1 thing(s) that the database holds:\n"
        '  (refuge-otterbank) name: "Otterbank" in the database, "Otterbank Marsh" in the commit\n'
    )
    assert loaded.out.startswith(f"Plan: the graph as read -> {data.third[:7]}\n")
    assert loaded.out.count("UNCLAIMED_FILE") == 1
    assert keep("check", data.third).status == 0


@pytest.mark.neo4j
def test_a_load_that_plans_from_the_graph_names_what_it_takes(
    keep,
    data,
    db,
    monkeypatch,
):
    """Somebody deleted a node that the plan changes, and others wrote values
    that are kept nowhere else."""
    monkeypatch.setattr(cli, "LOST", 2)
    keep("load", data.second)
    run(db, "MATCH (n:_Staged) SET n.visits = 3")
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")

    loaded = keep("load", data.third)

    assert loaded.err.endswith(
        "planning from the graph as the database holds it, because it lacks what the plan changes\n"
        "the plan removes or replaces 3 thing(s) that the database holds:\n"
        "  (agency-tamberly-lands) visits: 3 in the database, nothing in the commit\n"
        "  (refuge-quillbrook) visits: 3 in the database, nothing in the commit\n"
        "  and 1 more\n"
    )
    assert loaded.out.count("Plan: ") == loaded.out.count("UNCLAIMED_FILE") == 2, "each plan is printed whole"
    assert keep("check", data.third).status == 0


@pytest.mark.neo4j
def test_a_plan_from_the_graph_is_refused_after_a_clear_and_another_load(
    keep,
    data,
    db,
):
    """The ledger then holds the commit and the number of loads that it held
    for the plan, which lacks the node that somebody had deleted."""
    keep("load", data.second)
    run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) DETACH DELETE n")
    keep("plan", "--from-graph", data.first)
    keep("clear")
    keep("load", data.second)

    assert f"a load has moved the graph to {data.second[:7]}" in keep("apply", "plan.json").error()
    assert keep("check", data.second).status == 0


@pytest.mark.neo4j
def test_relationships_of_other_programs_are_protected_and_listed(
    keep,
    data,
    db,
):
    keep("plan", data.second, data.first)

    for args in (["load", data.first, "--allow-rewind"], ["apply", "plan.json"]):
        keep("clear")
        keep("load", data.second)
        run(db, "MATCH (n:_Staged {_key: 'refuge-otterbank'}) CREATE (:Person {name: 'Ada'})-[:VISITED]->(n)")

        refused = keep(*args).error()
        done = keep(*args, "--foreign", "detach")

        assert "VISITED" in refused and "--foreign detach" in refused
        assert done.status == 0
        assert "1 relationship(s) of other programs went with the deleted nodes:\n  (:Person " in done.out
        assert "[VISITED]->(refuge-otterbank)" in done.out


@pytest.mark.neo4j
@pytest.mark.parametrize("key", ["refuge-by-hand", None])
@pytest.mark.parametrize("command", ["load", "apply"])
def test_a_lost_answer_to_a_delete_says_what_is_not_listed(
    keep,
    data,
    db,
    monkeypatch,
    command,
    key,
):
    from neo4j.exceptions import IncompleteCommit

    keep("load", data.first)
    run(db, "CREATE (:Person)-[:VISITED]->(n:_Staged) SET n._key = $key", key=key)
    run(db, "MATCH (m:_StagingMeta) SET m.rules = 'others', m.move = 'another'")  # so that a load reads the graph
    keep("plan", "--from-graph", data.first)
    commit = transactions._commit

    def lose_the_answer(tx) -> None:
        commit(tx)

        raise IncompleteCommit("the connection was lost during the commit")

    monkeypatch.setattr(transactions, "_commit", lose_the_answer)
    printed = keep(command, data.first if command == "load" else "plan.json", "--foreign", "detach")
    said = {
        "load": "with the nodes of that transaction, if there were any, are not listed\n",
        "apply": "it was applied, and relationships of other programs may have gone with the nodes\n",
    }

    assert printed.status == (0 if command == "load" else 2)
    assert said[command] in printed.err
    assert not run(db, "MATCH ()-[r:VISITED]->() RETURN r")


@needs_posix
@pytest.mark.neo4j
def test_a_load_goes_on_when_nothing_takes_its_list(tmp_path, keep, data, db):
    keep("load", data.first)
    run(db, "UNWIND ['a', 'b'] AS key CREATE (:Person)-[:VISITED]->(:_Staged {_key: key})")
    keep("plan", "--from-graph", data.first)

    with open(os.devnull) as unwritable:
        printed = process(
            tmp_path,
            *("apply", "plan.json", "--foreign", "detach", "--transaction-rows", "1"),
            stdout=unwritable,
        )

    assert printed.returncode == 2
    assert "\nerror: cannot write to standard output: " in printed.stderr
    assert keep("check").status == 0


@pytest.mark.neo4j
def test_clear_removes_the_graph_and_says_how_much_that_was(keep, data, db):
    keep("load", data.first)
    run(db, "MATCH (n:_Staged {_key: 'refuge-quillbrook'}) CREATE (:Person {name: 'Ada'})-[:VISITED]->(n)")

    cleared = keep("clear")

    assert (cleared.status, cleared.out) == (
        0,
        "cleared: 3 node(s), and with them 1 relationship(s) of other programs\n",
    )
    assert keep("ledger").status == 2
    assert [
        row["name"]
        for row in run(db, "MATCH (n) RETURN n.name AS name")
    ] == ["Ada"]


@pytest.mark.neo4j
@pytest.mark.parametrize("by", ["option", "setting"])
@pytest.mark.parametrize("command", CONNECTING)
def test_a_command_reaches_the_database_that_is_named(
    gse,
    data,
    db,
    monkeypatch,
    command,
    by,
):
    args = ready(gse, data, command)

    if by == "setting":
        monkeypatch.setenv("NEO4J_DATABASE", "nosuch")
    else:
        args += ["--database", "nosuch"]

    printed = gse(*args)

    assert "nosuch" in printed.error()
    assert printed.error().endswith("; correct NEO4J_DATABASE or `--database`")
    assert "\n" not in printed.error()


@pytest.mark.neo4j
def test_every_session_of_a_command_is_with_the_database_of_the_setting(
    keep,
    data,
    monkeypatch,
):
    """`neo4j` is the name of the default database of a new server."""
    import neo4j

    open_session = neo4j.Driver.session
    asked = []

    def session(driver, **config):
        asked.append(config.get("database"))

        return open_session(driver, **config)

    monkeypatch.setattr(neo4j.Driver, "session", session)
    monkeypatch.setenv("NEO4J_DATABASE", "neo4j")
    commands = [
        ["load", data.first],
        ["check"],
        ["plan", "--from-graph", data.second],
        ["apply", "plan.json"],
        ["ledger"],
        ["clear"],
    ]

    for command in commands:
        asked.clear()

        assert keep(*command).status == 0, command
        assert asked and set(asked) == {"neo4j"}, command


@pytest.mark.neo4j
def test_a_wrong_password_is_reported_with_what_to_correct(
    keep,
    monkeypatch,
):
    monkeypatch.setenv("NEO4J_PASSWORD", "wrong")
    message = keep("ledger").error()

    assert "the server refused the user or the password; correct NEO4J_USERNAME and" in message
    assert "\n" not in message and "'wrong'" not in message


# --- a time limit -------------------------------------------------------------

LEDGER = "MATCH (m:_StagingMeta) SET m.held = true"
TRACK = "MATCH (n:_Staged {_key: 'track-otter-loop'}) SET n.held = true"
OUT_OF_TIME = (
    "the transaction ran longer than the 0.5 s of `--timeout`; another program may hold a lock that it waits for; "
)


@contextlib.contextmanager
def held(db, statement: str) -> Iterator[None]:
    """Hold the locks of a statement, as another program does. The database
    takes them back after 20 seconds, so a command that waits for them without
    a limit goes on and fails its test."""
    with db.session() as session, session.begin_transaction(timeout=20) as other:
        other.run(statement).consume()
        yield
        other.rollback()


@pytest.mark.neo4j
@pytest.mark.parametrize(
    "command, lock, refused, left",
    [
        ("apply", LEDGER, "the lock on the ledger", "the graph and the ledger are unchanged"),
        ("load", TRACK, "`~ (track-otter-loop) set: miles`", "the graph and the ledger are unchanged"),
        ("clear", LEDGER, "the removal of the ledger", "run `gse clear` again to remove what is left of the graph"),
        ("clear", TRACK, "the removal of the staged nodes", "run `gse clear` again to remove what is left of the graph"),
    ],
    ids=["apply, ledger", "load, node", "clear, ledger", "clear, node"],
)
def test_a_command_with_a_limit_gives_up_on_a_lock_and_passes_once_it_is_gone(
    keep,
    data,
    db,
    command,
    lock,
    refused,
    left,
):
    """A clear removes the ledger in a transaction before those for the nodes."""
    keep("load", data.first)
    keep("plan", data.first, data.second)
    before, ledger = contents(db), ledger_props(db)

    with held(db, lock):
        message = keep(*CONNECTING[command], "--timeout", 0.5).error()

    assert message.endswith(
        f"the database refused {refused}: {OUT_OF_TIME}{left}; this can pass by itself, so run the same command again"
    )
    assert contents(db) == before
    assert ledger_props(db) == (None if (command, lock) == ("clear", TRACK) else ledger)

    assert keep(*CONNECTING[command], "--timeout", 30).status == 0
    assert keep("ledger").out == ("" if command == "clear" else f"{data.second}\n")


@pytest.mark.neo4j
def test_a_load_that_ran_out_of_time_part_of_the_way_is_finished_by_the_next_one(
    keep,
    data,
    db,
):
    """The new refuge goes in before the change of the track."""
    keep("load", data.first)

    with held(db, TRACK):
        message = keep("load", "--transaction-rows", 1, "--timeout", 0.5).err

    assert (
        f"the database refused `~ (track-otter-loop) set: miles`: {OUT_OF_TIME}this run of the plan stored 1 of 3 "
        f"transactions, and a load from {data.first[:7]} to {data.second[:7]} has not ended; apply the same plan again, or run "
        "`gse load`, to finish it"
    ) in message

    assert keep("load", "--takeover-wait", 3600).status == 0
    assert keep("check", "HEAD").status == 0


# --- a load that does not end -------------------------------------------------

SIZE = 300


@pytest.fixture()
def loading(tmp_path, db):
    """Start a load of 300 refuges, one in each transaction, in a process of
    its own, and wait until it has stored some of them. Gives the process and
    the id of the commit."""
    started = []

    def start() -> tuple[subprocess.Popen, str]:
        _, _, head = mini_repo(tmp_path / "many", {"manifests/reserves.py": RULES} | {
            f"refuges/{number:03}/refuge.yaml": f"id: refuge-{number:03}\n"
            for number in range(SIZE)
        })
        load = subprocess.Popen(
            [sys.executable, "-m", "graphstage", "load", "--repo", "many", "--transaction-rows", "1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=tmp_path,
            env=environment(),
        )
        started.append(load)

        for line in load.stderr:
            if f"in transaction 5 of {SIZE}" in line:
                break

        return load, str(head)

    yield start

    for load in started:
        load.kill()
        load.communicate()


@pytest.mark.neo4j
@needs_posix
def test_a_load_that_was_killed_is_reported_and_finished(gse, loading):
    load, head = loading()
    load.kill()
    load.wait()

    ledger, checked = gse("ledger"), gse("check", "--repo", "many")
    finished = gse("load", "--repo", "many", "--takeover-wait", 0)

    assert ledger == Printed(3, "", (
        f"a first load of {head[:7]} is under way; if its process is gone, finish it with `gse load`\n"
    ))
    assert f"a first load of {head[:7]} is under way" in checked.error()
    assert finished.status == 0
    assert (
        f"a first load of {head[:7]} has not ended; it is taken over once it has stored nothing for 0 s "
        "(`--takeover-wait 0` waits for no other process)\n"
        "planning from the graph as the database holds it, because a first load of "
        f"{head[:7]} did not end\n"
    ) in finished.err
    assert finished.out.endswith(f"loaded: the graph is at {head[:7]}\n")
    assert gse("check", "--repo", "many").out == f"the graph equals {head[:7]}: {SIZE} node(s), 0 relationship(s)\n"


@pytest.mark.neo4j
@needs_posix
def test_apply_says_that_it_waits_for_the_process_of_a_load(gse, loading):
    load, head = loading()
    load.kill()
    load.wait()

    gse("plan", "--init", head, "--repo", "many")

    applied = gse("apply", "plan.json", "--takeover-wait", 0.5)

    assert (
        f"a first load of {head[:7]} has not ended; it is taken over once it has stored nothing for 0.5 s "
    ) in applied.err
    assert applied.out == f"applied: the graph is at {head[:7]}\n"


@pytest.mark.neo4j
@needs_posix
def test_ctrl_c_stops_a_load_between_two_transactions(gse, loading):
    load, head = loading()
    load.send_signal(signal.SIGINT)
    _, err = load.communicate(timeout=30)
    message = err[err.index("error: "):]

    assert load.returncode == 130
    assert f"of {SIZE} transactions" in message and "`gse load`" in message
    assert "Traceback" not in err
    assert gse("ledger") == Printed(3, "", (
        f"a first load of {head[:7]} stopped part of the way; finish it with `gse load`\n"
    ))

    finished = gse("load", "--repo", "many", "--takeover-wait", 3600)

    assert finished.status == 0
    assert "is taken over" not in finished.err
    assert gse("check", "--repo", "many").status == 0


@pytest.mark.neo4j
@needs_posix
def test_a_load_waits_for_one_that_makes_progress(gse, loading):
    load, head = loading()

    second = gse("load", "--repo", "many")

    assert load.wait(timeout=30) == 0
    assert second.status == 0
    assert second.out.startswith(f"nothing to load: the graph is at {head[:7]} already")
