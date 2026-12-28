"""The cache: facts that one compiler works out and the next one finds.

Each compile through a cache is compared with one that has none. The random
histories of `test_invariant.py` do the same with every rule that they know.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import subprocess
import sys
import zlib
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from itertools import combinations
from pathlib import Path
from types import MappingProxyType

import pytest

from graphstage import Cache, Compiler, render_plan, write_plan
from graphstage import cache as cache_module
from graphstage import twice as twice_module
from graphstage.cache import read_entry, written_entry
from graphstage.facts import Facts, evaluate
from graphstage.model import frozen_props
from graphstage.references import PathReference, Statement
from graphstage.rules import Gate
from tests.support.commits import Files, with_imports
from tests.support.repos import GRAPH, graph_repo, raw_repo
from tests.support.sources import IMPORTS

pytestmark = pytest.mark.compiler

RULES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml")
    edges = [
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("since",), target=Label("Agency")),
        EdgeRule("near", "NEAR", target=Label("Refuge"), on_missing="defer"),
    ]


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("has_notes", ctx.exists("notes.txt"))
"""
QUILLBROOK = "refuges/quillbrook/refuge.yaml"
TAMBERLY = "agencies/tamberly.yaml"
RESERVES = {
    "manifests/reserves.py": RULES,
    QUILLBROOK: (
        "id: refuge-quillbrook\nfounded: 1987-05-02\nopens: 06:30:00\nacres: 1.0\n"
        "managers: [{agency: agency-tamberly, since: 1990-01-01}]\nnear: [refuge-fernhollow]\n"
    ),
    TAMBERLY: "id: agency-tamberly\nname: Tamberly Lands\n",
    "minutes/2026.yaml": "topic: ferns\n",
}


@pytest.fixture
def cache(tmp_path):
    return Cache(tmp_path / "cache")


def commit_of(tmp_path, files: Files = RESERVES):
    repo, _, head = graph_repo(tmp_path / f"data-{len(list(tmp_path.iterdir()))}", with_imports(files))

    return repo, head


def texts(repo, head, cache: Cache | None = None) -> tuple[str, str]:
    """The plan of a first load as a file and as it is printed, by a compiler
    of its own."""
    plan = Compiler(repo, cache=cache).plan(None, head)

    return write_plan(plan), render_plan(plan)


def file_of(cache: Cache):
    found, = cache.folder.glob("*.sqlite")

    return found


# --- what it saves ------------------------------------------------------------


def test_the_next_compiler_evaluates_nothing_that_the_last_one_has(
    tmp_path,
    cache,
    evaluated,
):
    repo, head = commit_of(tmp_path)
    expected = texts(repo, head)
    assert texts(repo, head, cache) == expected

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == []


def test_a_changed_record_alone_is_evaluated(tmp_path, cache, evaluated):
    texts(*commit_of(tmp_path), cache)
    changed = commit_of(tmp_path, RESERVES | {QUILLBROOK: "id: refuge-quillbrook\n"})
    expected = texts(*changed)

    evaluated.clear()
    assert texts(*changed, cache) == expected
    assert evaluated == ["refuges/quillbrook"]


def test_a_rule_that_asks_about_the_tree_is_asked_again(tmp_path, cache):
    texts(*commit_of(tmp_path), cache)
    repo, with_notes = commit_of(tmp_path, RESERVES | {"notes.txt": ""})
    compiled = Compiler(repo, cache=cache).compile(with_notes)

    assert compiled.graph.nodes["agency-tamberly"].props["has_notes"] is True
    assert compiled == Compiler(repo).compile(with_notes)


ASKS = {
    "manifests/reserves.py": RULES.replace(
        'node.set("has_notes", ctx.exists("notes.txt"))',
        'for name in ("map", "notes", "photo"): node.set(f"has_{name}", ctx.exists(f"{name}.txt"))',
    )
}


def backwards(*given):
    """The facts of a rule that asks in the opposite order, after `matches`
    has asked for the path. One that goes through a set asks in another order
    in each process."""
    facts = evaluate(*given)

    return replace(facts, asked=(*facts.asked[:1], *facts.asked[:0:-1]))


def test_the_order_in_which_a_rule_asks_changes_no_answer(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    commits = [
        commit_of(tmp_path, RESERVES | ASKS | dict.fromkeys(there, ""))
        for count in range(4)
        for there in combinations(("map.txt", "notes.txt", "photo.txt"), count)
    ]

    for number, (repo, head) in enumerate(commits):
        monkeypatch.setattr(twice_module, "evaluate", backwards if number % 2 else evaluate)
        assert Compiler(repo, cache=cache).compile(head).graph == Compiler(repo).compile(head).graph

    evaluated.clear()

    for repo, head in commits:
        Compiler(repo, cache=cache).compile(head)

    assert evaluated == []


def test_two_compilers_that_ask_in_another_order_can_write_at_once(
    tmp_path,
    cache,
    monkeypatch,
):
    """Neither has seen the questions of the other. The second one's entries
    are copied, as if both had started with an empty file."""
    other = Cache(tmp_path / "other")
    texts(*commit_of(tmp_path, RESERVES | ASKS), cache)
    monkeypatch.setattr(twice_module, "evaluate", backwards)
    texts(*commit_of(tmp_path, RESERVES | ASKS | {"map.txt": ""}), other)

    with contextlib.closing(sqlite3.connect(file_of(cache))) as connection, connection:
        connection.execute("ATTACH ? AS other", (str(file_of(other)),))
        connection.execute("INSERT OR IGNORE INTO facts SELECT * FROM other.facts")

    repo, head = commit_of(tmp_path, RESERVES | ASKS | {"photo.txt": ""})
    assert texts(repo, head, cache) == texts(repo, head)


def test_a_compiler_uses_no_cache_unless_it_is_given_one(tmp_path):
    repo, head = commit_of(tmp_path)
    Compiler(repo).compile(head)

    assert not Cache.of(repo).folder.exists()


@pytest.mark.parametrize(
    "changed",
    [
        {"manifests/reserves.py": RULES + "\n    # a comment\n"},
        {"manifests/graph.py": GRAPH + "\n    ignore_paths = ('drafts/**',)\n"},
    ],
)
def test_other_rules_have_a_file_of_their_own(tmp_path, cache, changed):
    texts(*commit_of(tmp_path), cache)
    texts(*commit_of(tmp_path, RESERVES | changed), cache)

    assert len(list(cache.folder.iterdir())) == 2


def test_another_release_of_graphstage_reads_none_of_it(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    repo, head = commit_of(tmp_path)
    texts(repo, head, cache)
    evaluated.clear()
    monkeypatch.setattr(cache_module, "digest_of_package", lambda name: f"another {name}")
    texts(repo, head, cache)

    assert len(evaluated) == 3 and len(list(cache.folder.iterdir())) == 2


def test_the_upgrade_of_an_installed_package_starts_a_new_file(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    """A package that a manifest imports can take its answer from another
    one."""
    repo, head = commit_of(tmp_path)
    (tmp_path / "site/ferns-1.0.dist-info").mkdir(parents=True)
    monkeypatch.syspath_prepend(tmp_path / "site")
    texts(repo, head, cache)
    evaluated.clear()
    (tmp_path / "site/ferns-1.0.dist-info").rename(tmp_path / "site/ferns-1.1.dist-info")
    texts(repo, head, cache)

    assert len(evaluated) == 3 and len(list(cache.folder.iterdir())) == 2


# --- what an entry holds ------------------------------------------------------

STRANGE = "A\u0000\u0085\u2028\ud800\U0001f43f \\\"'"
ELSEWHERE = timezone(-timedelta(hours=9, minutes=30))
VALUES = frozen_props({
    "a boolean": False,
    "a zero": 0,
    "a whole float": 1.0,
    "a negative zero": -0.0,
    "a large float": 1e300,
    "a small float": 5e-324,
    "the largest integer": 2**63 - 1,
    "a text": STRANGE,
    "a text like a date": "2026-01-01",
    "a date": date(1, 1, 1),
    "a local datetime": datetime(2026, 6, 1, 12, 30, 0, 5),
    "a datetime in utc": datetime(2026, 6, 1, 12, 30, tzinfo=timezone.utc),
    "a datetime elsewhere": datetime(2026, 6, 1, 12, 30, tzinfo=ELSEWHERE),
    "a local time": time(6, 30, 0, 1),
    "a time": time(6, 30, tzinfo=ELSEWHERE),
    "a list": ["b", "a", STRANGE],
    "an empty list": [],
    "a list of dates": [date(2026, 1, 1), date(2025, 1, 1)],
})
PUBLIC = Gate("Agency or Public Office", (frozenset({"Agency"}), frozenset({"Office", "Public"})))
FACTS = Facts(
    matched=("reserves.Refuges", "reserves.Seasonal"),
    key=STRANGE,
    labels=frozenset({"Refuge", "Seasonal"}),
    props=VALUES,
    origins=MappingProxyType({"a text": "refuge.yaml: name"}),
    statements=(
        Statement("NEAR", STRANGE, False, "defer", None, frozen_props({}), "refuge.yaml", "near", "a rule", "EdgeRule"),
        Statement("MANAGED_BY", "agency-tamberly", True, "fail", PUBLIC, VALUES, "", "managers[0]", "another rule", "ParentEdge"),
    ),
    paths=(PathReference("GUIDE", "guides/otters.yaml", "refuge.yaml", "guide"),),
    problems=(),
    asked=(
        (("exists", "notes.txt"), True),
        (("children", "."), ("a.txt", STRANGE)),
        (("path", ""), "refuges/quillbrook"),
        (("parent path", ""), None),
        (("parent reads", f"notes/{STRANGE}"), False),
    ),
    used=frozenset({"a rule", "another rule"}),
    tested=(("name", '"Quillbrook"'),),
)


@pytest.mark.parametrize(
    "found",
    [
        FACTS,
        replace(FACTS, matched=(), key=None, labels=frozenset(), props=frozen_props({}), statements=(), paths=()),
        ("exists", f"notes/{STRANGE}"),
        ("path", ""),
    ],
)
def test_an_entry_is_read_as_it_was_written(found):
    assert repr(in_order(read_entry(written_entry(found)))) == repr(in_order(found))


def in_order(found: Facts | tuple) -> object:
    """An entry with the elements of its sets in order. The text of a value
    shows its type, the sign of a zero and the offset of a time."""
    if isinstance(found, tuple):
        return found

    return replace(
        found,
        labels=sorted(found.labels),
        used=sorted(found.used),
        statements=[
            (statement, statement.gate and [*map(sorted, statement.gate.any)])
            for statement in (
                replace(each, gate=each.gate and replace(each.gate, any=tuple(map(sorted, each.gate.any))))
                for each in found.statements
            )
        ],
    )


def test_a_name_that_is_not_utf8_goes_through_the_cache(
    tmp_path,
    cache,
    evaluated,
):
    rules = IMPORTS + """
class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()
    layout = Folder("note.yaml")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("files", len(ctx.children(ctx.path)))
"""
    repo, _, head = raw_repo(tmp_path / "data", {
        b"manifests": {b"graph.py": GRAPH.encode(), b"notes.py": rules.encode()},
        b"ferns": {b"note.yaml": b"topic: ferns\n", b"caf\xe9.txt": b""},
    })
    expected = texts(repo, head)

    assert '"files": 2' in expected[0]
    assert texts(repo, head, cache) == expected

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == []


def test_a_record_with_a_problem_is_evaluated_each_time(
    tmp_path,
    cache,
    evaluated,
):
    """What a rule raises can have a reason outside the commit, such as a
    file that could not be opened."""
    repo, head = commit_of(tmp_path, RESERVES | {TAMBERLY: "name: Tamberly Lands\n"})
    expected = texts(repo, head)
    assert "MISSING_IDENTITY" in expected[1]
    assert texts(repo, head, cache) == expected

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == [TAMBERLY]


# --- the file -----------------------------------------------------------------


def test_the_cache_of_a_repository_lies_in_its_git_directory(tmp_path):
    repo, head = commit_of(tmp_path)
    linked = tmp_path / "linked"
    repo.create_reference("refs/heads/main", head, force=True)
    repo.add_worktree("linked", str(linked))

    assert Cache.of(repo).folder.resolve() == (tmp_path / "data-0/.git/graphstage").resolve()
    assert Cache.of(linked).folder.resolve() == Cache.of(repo).folder.resolve()


def test_the_folders_above_a_cache_are_made_with_it(tmp_path):
    cache = Cache(tmp_path / "job/kept")
    texts(*commit_of(tmp_path), cache)

    assert file_of(cache).stat().st_size


def test_a_folder_keeps_the_files_that_were_used_last(tmp_path, cache):
    versions = [
        commit_of(tmp_path, RESERVES | {"manifests/reserves.py": f"{RULES}\n# {number}\n"})
        for number in range(6)
    ]
    made = []

    for number, version in enumerate(versions):
        texts(*version, cache)
        new, = set(cache.folder.iterdir()) - set(made)
        made.append(new)
        os.utime(new, (number, number))

        if number == 4:
            texts(*versions[1], cache)

    assert set(cache.folder.iterdir()) == {made[1], *made[3:]}


def test_the_file_in_use_stays_when_the_clock_was_set_back(
    tmp_path,
    cache,
    evaluated,
):
    cache.folder.mkdir()

    for number in range(6):
        later = cache.folder / f"facts-{number}.sqlite"
        later.touch()
        os.utime(later, (4_000_000_000 + number,) * 2)

    repo, head = commit_of(tmp_path)
    texts(repo, head, cache)
    assert len(list(cache.folder.iterdir())) == 4

    evaluated.clear()
    texts(repo, head, cache)
    assert evaluated == []


def test_a_file_that_grew_far_beyond_its_commit_is_written_anew(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    monkeypatch.setattr(cache_module, "SPARE", 20)
    filler = {
        f"agencies/{number}.yaml": f"id: agency-{number}\nname: {'ab' * number}\n"
        for number in range(300)
    }
    texts(*commit_of(tmp_path, RESERVES | filler), cache)
    large = file_of(cache).stat().st_size
    texts(*commit_of(tmp_path), cache)
    assert file_of(cache).stat().st_size == large, "nothing was evaluated, so nothing is written"

    changed = commit_of(tmp_path, RESERVES | {TAMBERLY: "id: agency-tamberly\n"})
    expected = texts(*changed)
    assert texts(*changed, cache) == expected
    assert file_of(cache).stat().st_size < large / 2

    evaluated.clear()
    assert texts(*changed, cache) == expected
    assert evaluated == []


def damaged_in_the_middle(good: bytes) -> bytes:
    middle = len(good) // 2

    return good[:middle] + bytes(len(good) - middle)


@pytest.mark.parametrize(
    "damaged",
    [
        lambda good: b"",
        lambda good: b"no database at all",
        lambda good: good[:len(good) // 2],
        lambda good: good[:100],
        damaged_in_the_middle,
    ],
    ids=["empty", "text", "half of it", "its start", "zeros"],
)
def test_a_damaged_file_is_made_again(tmp_path, cache, evaluated, damaged):
    repo, head = commit_of(tmp_path)
    expected = texts(repo, head)
    texts(repo, head, cache)
    file_of(cache).write_bytes(damaged(file_of(cache).read_bytes()))
    assert texts(repo, head, cache) == expected

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == []


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE facts SET entry = signature || x'00'",
        f"UPDATE facts SET entry = signature || x'{zlib.compress(b'{"key": "refuge-quillbrook"}').hex()}'",
        "UPDATE facts SET entry = (SELECT entry FROM facts ORDER BY signature LIMIT 1)",
        "UPDATE facts SET entry = CAST(x'ff' AS TEXT)",
        "ALTER TABLE facts RENAME COLUMN entry TO something",
    ],
    ids=["no zlib", "other JSON", "that of another record", "no text", "another column"],
)
def test_an_entry_that_cannot_be_read_is_made_again(
    tmp_path,
    cache,
    evaluated,
    damage,
):
    repo, head = commit_of(tmp_path)
    expected = texts(repo, head, cache)

    with contextlib.closing(sqlite3.connect(file_of(cache))) as connection, connection:
        connection.execute(damage)

    assert texts(repo, head, cache) == expected

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == []


def test_a_locked_file_is_left_alone(tmp_path, cache, evaluated, monkeypatch):
    """While another process collects what it writes, the file can be read."""
    monkeypatch.setattr(cache_module, "WAIT", 0.05)
    repo, head = commit_of(tmp_path)
    expected = texts(repo, head, cache)
    before = file_of(cache).stat().st_ino

    with contextlib.closing(sqlite3.connect(file_of(cache), isolation_level=None)) as other:
        for lock, times in ("IMMEDIATE", 0), ("EXCLUSIVE", 3):
            evaluated.clear()
            other.execute(f"BEGIN {lock}")
            assert texts(repo, head, cache) == expected
            assert len(evaluated) == times
            other.execute("ROLLBACK")

        assert file_of(cache).stat().st_ino == before, "the file was deleted and made again"


def test_a_full_disk_costs_the_cache_alone(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    connect = sqlite3.connect

    def on_a_small_disk(*args, **options):
        connection = connect(*args, **options)
        connection.execute("PRAGMA max_page_count = 4")

        return connection

    filler = {
        f"agencies/{number}.yaml": f"id: agency-{number}\n"
        for number in range(300)
    }
    repo, head = commit_of(tmp_path, RESERVES | filler)
    expected = texts(repo, head)
    monkeypatch.setattr(sqlite3, "connect", on_a_small_disk)
    assert texts(repo, head, cache) == expected
    assert list(cache.folder.iterdir()) == [], "the plan file needs the space"

    monkeypatch.undo()
    assert texts(repo, head, cache) == expected


AS_A_USER = pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root writes anywhere")


@AS_A_USER
def test_a_cache_that_cannot_be_written_is_read(
    tmp_path,
    cache,
    evaluated,
    monkeypatch,
):
    """A job can use the files of another user, which it may not change."""

    def refused(path):
        raise PermissionError(f"{path} belongs to another user")

    texts(*commit_of(tmp_path), cache)
    changed = commit_of(tmp_path, RESERVES | {TAMBERLY: "id: agency-tamberly\n"})
    expected = texts(*changed)
    file, before = file_of(cache), file_of(cache).read_bytes()
    evaluated.clear()
    monkeypatch.setattr(Path, "touch", refused)
    file.chmod(0o444)
    cache.folder.chmod(0o555)

    try:
        assert texts(*changed, cache) == expected
        assert evaluated == [TAMBERLY] and file.read_bytes() == before
    finally:
        cache.folder.chmod(0o755)


@AS_A_USER
def test_a_folder_that_cannot_be_written_costs_the_cache_alone(
    tmp_path,
    cache,
):
    repo, head = commit_of(tmp_path)
    expected = texts(repo, head)
    git = Cache.of(repo).folder.parent
    git.chmod(0o555)

    try:
        assert texts(repo, head, Cache.of(repo)) == expected
        assert not Cache.of(repo).folder.exists()
    finally:
        git.chmod(0o755)

    cache.folder.write_text("a file where the folder would be")
    assert texts(repo, head, cache) == expected


COMPILES = """
import sys

from graphstage import Cache, Compiler, write_plan

sys.stdin.readline()
plan = Compiler(sys.argv[1], cache=Cache(sys.argv[2])).plan(None, sys.argv[3])
sys.stdout.buffer.write(write_plan(plan).encode())
"""


def test_several_processes_use_one_file_at_once(tmp_path, cache, evaluated):
    filler = {
        f"agencies/{number}.yaml": f"id: agency-{number}\n"
        for number in range(300)
    }
    repo, head = commit_of(tmp_path, RESERVES | filler)
    expected = texts(repo, head)
    running = [
        subprocess.Popen(
            [sys.executable, "-c", COMPILES, repo.path, str(cache.folder), str(head)],
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(4)
    ]

    for process in running:
        process.stdin.write(b"\n")
        process.stdin.flush()

    for process in running:
        out, said = process.communicate(timeout=60)
        assert (out.decode(), said) == (expected[0], b"")

    evaluated.clear()
    assert texts(repo, head, cache) == expected
    assert evaluated == []
