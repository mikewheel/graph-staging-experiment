"""The facts of records, kept from one process to the next.

`gse plan main~1 main` evaluates the one record that differs, when an earlier
command has evaluated the others::

    .git/graphstage/facts-5b0d4c71e2a9f830.sqlite

    signature  entry
    9f2c81...  [["reserves.Refuges"], "refuge-quillbrook", ["Refuge"], {"name": "Quillbrook"}, ...]

An entry holds what `Compiler` keeps in memory, under the same signature. A
file serves one id of the rules, one Python, one state of the code of
graphstage and one set of installed packages, so an entry can be missing, and
none has to be brought up to date. The facts of a record with a problem are
left out, because what a rule raised can have a reason outside the commit.

The cache changes the time of a compile and nothing else. A file that is
damaged is made again. One that is locked for long, or that cannot be written,
is left alone, and the compile goes on without it.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import zlib
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import fields
from functools import lru_cache
from operator import attrgetter
from pathlib import Path
from types import MappingProxyType

import pygit2

from .facts import Facts
from .fingerprint import digest_of_package, installed_packages
from .gitio import repository_of
from .model import FrozenProps
from .references import PathReference, Statement
from .rules import Gate
from .values import value_from_json, value_to_json

MOST_FILES = 4  # that a folder keeps, by the time of their last use
WAIT = 10  # seconds for another process that writes

# A file is written anew when it has more than so many times the entries of a commit, and so many more.
GROWTH, SPARE = 4, 5000

Entry = Facts | tuple[str, str]  # the facts under a signature, or the question that comes next


class Cache:
    """A folder with the facts that earlier compiles worked out.

    `Cache.of(repo)` is the one that the commands use, in the git directory of
    a repository, which is given as for `Compiler`. `Cache(folder)` is another
    one, which a job can carry from run to run."""

    def __init__(self, folder: str | os.PathLike):
        self.folder = Path(folder)

    @classmethod
    def of(cls, repo: pygit2.Repository | str | os.PathLike) -> Cache:
        git = Path(repository_of(repo).path)
        linked = git / "commondir"  # says for a linked worktree where the main repository is

        if linked.is_file():
            git /= os.fsdecode(linked.read_bytes()).strip()

        return cls(git / "graphstage")

    def open(self, rules: str) -> CacheFile:
        """The file for the id of some rules."""
        python = [sys.version, sys.flags.optimize]  # `python -O` leaves out what a rule asserts
        parts = [digest_of_package("graphstage"), python, installed_packages(), rules]
        name = hashlib.blake2b(json.dumps(parts).encode(), digest_size=8).hexdigest()

        return CacheFile(self.folder / f"facts-{name}.sqlite")


class CacheFile:
    """The facts under one id of the rules, for one compile. `with` closes it.

    Nothing that goes wrong with the file reaches the caller: `get` then knows
    no entry, and `add` writes none. Without a path it is such a file from the
    start."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._connection: sqlite3.Connection | None = None
        self._was_deleted = False

        if path is not None:
            self._open()

    def __enter__(self) -> CacheFile:
        return self

    def __exit__(self, *_: object) -> None:
        self._close()

    def get(self, known: str) -> Entry | None:
        if self._connection is None:
            return None

        try:
            key = bytes.fromhex(known)
            row = self._connection.execute("SELECT entry FROM facts WHERE signature = ?", (key,)).fetchone()

            if row is None:
                return None

            if not row[0].startswith(key):
                raise ValueError("a damaged index leads to the entry of another signature")

            return read_entry(row[0][len(key):])
        except Exception as exc:
            self._give_up(exc)

            return None

    def add(
        self,
        evaluated: Mapping[str, Entry],
        used: Mapping[str, Entry],
    ) -> None:
        """Write what a compile evaluated, in one transaction. `used` holds all
        that its commit needs. A file with many more entries than that is
        written anew with these. An entry starts with its signature, because
        sqlite does not see every damage to its index."""
        if self._was_deleted:
            self._open()
            evaluated = used

        if self._connection is None or not evaluated:
            return

        try:
            entries = self._connection.execute("SELECT max(rowid) FROM facts").fetchone()[0] or 0
            is_too_large = entries > max(GROWTH * len(used), len(used) + SPARE)
            rows = [
                (key := bytes.fromhex(known), key + written_entry(found))
                for known, found in (used if is_too_large else evaluated).items()
                if isinstance(found, tuple) or not found.problems
            ]
            self._connection.execute("BEGIN IMMEDIATE")

            if is_too_large:
                self._connection.execute("DELETE FROM facts")

            self._connection.executemany("INSERT OR IGNORE INTO facts VALUES (?, ?)", rows)
            self._connection.execute("COMMIT")
        except Exception as exc:
            self._give_up(exc)

    def _open(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(self._path, timeout=WAIT, isolation_level=None)

            if self._connection.execute("PRAGMA auto_vacuum").fetchone() != (1,):  # Setting it writes to the file.
                self._connection.execute("PRAGMA auto_vacuum = FULL")  # the file shrinks with its content

            self._connection.execute("CREATE TABLE IF NOT EXISTS facts (signature BLOB PRIMARY KEY, entry BLOB)")
            _note_the_use(self._path)
        except Exception as exc:
            self._give_up(exc)

    def _give_up(self, exc: Exception) -> None:
        """Go on without the file. One that is locked or that cannot be written
        stays. One that has filled the disk is deleted, to give the space back,
        and so is a damaged one, which any other error speaks of."""
        self._close()
        code = getattr(exc, "sqlite_errorcode", sqlite3.SQLITE_ERROR)
        is_whole = isinstance(exc, sqlite3.OperationalError) and code != sqlite3.SQLITE_ERROR

        if code == sqlite3.SQLITE_FULL or not (is_whole or isinstance(exc, OSError)):
            _delete(self._path)
            self._was_deleted = True

    def _close(self) -> None:
        """Without a COMMIT, this rolls a transaction back."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None


def _note_the_use(opened: Path) -> None:
    """Keep the file that was just opened, whatever the clock says, and those
    that were used last before it."""
    with suppress(OSError):  # The folder can be read-only, and another process can be doing the same.
        opened.touch()
        others = sorted(
            set(opened.parent.glob("facts-*.sqlite")) - {opened},
            key=lambda path: path.stat().st_mtime,
        )

        for path in others[:1 - MOST_FILES]:
            _delete(path)


def _delete(path: Path) -> None:
    """The journal goes first. sqlite would play it into a new file of the
    same name."""
    with suppress(OSError):
        Path(f"{path}-journal").unlink(missing_ok=True)
        path.unlink(missing_ok=True)


# --- an entry -----------------------------------------------------------------

"""
JSON writes each of these as the list of its fields, and `read_entry` makes it
from them. Nothing that the file holds is run.
"""
_FIELDS_OF = {
    kind: attrgetter(*(
        field.name
        for field in fields(kind)
    ))
    for kind in (Facts, Statement, PathReference)
}


def written_entry(found: Entry) -> bytes:
    content = found if isinstance(found, tuple) else _plain(found)
    text = json.dumps(content, default=_plain, ensure_ascii=False, separators=(",", ":"))

    return zlib.compress(text.encode("utf-8", "surrogatepass"), 1)  # the name of a file can hold a surrogate


def _plain(value: object) -> object:
    """What JSON has no form of, in one that it has."""
    if type(value) in _FIELDS_OF:
        return _FIELDS_OF[type(value)](value)

    if isinstance(value, Gate):
        return json.dumps([value.text, list(map(sorted, value.any))])

    if isinstance(value, frozenset):
        return sorted(value)

    return dict(value) if isinstance(value, MappingProxyType) else value_to_json(value)


def read_entry(data: bytes) -> Entry:
    content = json.loads(zlib.decompress(data).decode("utf-8", "surrogatepass"))

    if len(content) == 2:
        return tuple(content)

    matched, key, labels, props, origins, statements, paths, on_delete, _, asked, used, tested = content

    return Facts(
        matched=tuple(matched),
        key=key,
        labels=frozenset(labels),
        props=_props(props),
        origins=MappingProxyType(origins),
        statements=tuple(
            _statement(*each)
            for each in statements
        ),
        paths=tuple(
            PathReference(*each)
            for each in paths
        ),
        on_delete=on_delete,
        problems=(),
        asked=tuple(
            (tuple(question), tuple(reply) if isinstance(reply, list) else reply)
            for question, reply in asked
        ),
        used=frozenset(used),
        tested=tuple(map(tuple, tested)),
    )


def _props(props: dict[str, object]) -> FrozenProps:
    """The properties from their form in JSON, where a list, a date and a time
    are the values that differ from it."""
    return FrozenProps(props | {
        name: value_from_json(value)
        for name, value in props.items()
        if isinstance(value, (list, dict))
    })


def _statement(
    type_: str,
    key: str,
    incoming: bool,
    on_missing: str,
    gate: str | None,
    props: dict[str, object],
    *more: object,
) -> Statement:
    return Statement(type_, key, incoming, on_missing, gate and _gate(gate), _props(props), *more)


@lru_cache(maxsize=1024)
def _gate(written: str) -> Gate:
    """A gate, which the references by one rule share."""
    text, alternatives = json.loads(written)

    return Gate(text, tuple(map(frozenset, alternatives)))
