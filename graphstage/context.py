"""What a rule is given about its record: `ctx`.

A `Reading` holds the files of one candidate, each read once and when a rule
first needs it, and the questions that the rules asked about the tree. Each
manifest gets a `SourceContext` over it, with the files that its own layout
names.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from unicodedata import normalize

from .document import Reads, SourceDocument, read_only
from .errors import DocumentError, MissingObjectError
from .gitio import Entry, TreeView, join, suffix_of
from .manifest import Part
from .reader import read_document
from .references import kind_of
from .text import shown


@dataclass(frozen=True)
class Candidate:
    """What the manifests are asked about.

    `entries` holds a data file under its own name, and for a folder every
    file, link and submodule directly in it that no pattern of `ignore_paths`
    covers. `marker` is the name of the marker, for a folder."""

    path: str  # of the file or of the folder
    kind: str  # "file" or "folder"
    marker: str | None
    entries: Mapping[str, Entry]

    @property
    def main(self) -> str:
        """The name of the file that is read first."""
        return next(iter(self.entries)) if self.marker is None else self.marker


@dataclass(frozen=True)
class Parent:
    """The node of the nearest folder around a source that is a record.

    `is_sound` is False for a record with a mistake, which can lack a label
    that it is to have. `files` has the paths of those that its rules read."""

    path: str
    key: str
    labels: tuple[str, ...]  # sorted
    is_sound: bool = True
    files: tuple[str, ...] = ()


def answer(
    question: tuple[str, str],
    candidate: Candidate,
    parent: Parent | None,
    tree: TreeView,
) -> object:
    """The answer to a question that a rule asked: `("exists", path)`,
    `("children", path)`, `("path", "")` for the path of the source,
    `("parent path", "")`, or `("parent reads", path)`."""
    asks, path = question

    if asks == "path":
        return candidate.path

    if asks == "parent path":
        return parent and parent.path

    if asks == "parent reads":
        return parent is not None and any(
            path == normalize("NFC", file)
            for file in parent.files
        )

    return tree.kind(path) is not None if asks == "exists" else tree.children(path)


class UnreadableFile(Exception):
    """A rule needs a file that cannot be read."""


class Reading:
    """The files of one candidate and the questions about the tree.

    `refused` says why a file cannot be read, by its name, and `needed` is set
    when a rule asked for such a file. `missing` is the error for an object
    that git did not give. A rule can catch it, and what the rule gives then
    is no answer about the commit. `contents` holds the fields of each file
    that was read, by its name. Two readings of one candidate can share it."""

    def __init__(
        self,
        candidate: Candidate,
        parent: Parent | None,
        tree: TreeView,
        contents: dict[str, dict] | None = None,
    ):
        self.candidate = candidate
        self.parent = parent
        self.tree = tree
        self.asked: dict[tuple[str, str], object] = {}
        self.reads = Reads()
        self.refused: dict[str, str] = {}
        self.needed = False
        self.missing: Exception | None = None
        self._contents = {} if contents is None else contents
        self._documents: dict[tuple, SourceDocument] = {}

    def ask(self, asks: str, path: str = "") -> object:
        question = (asks, path)

        if question not in self.asked:
            with self._noting_what_is_missing():
                self.asked[question] = answer(question, self.candidate, self.parent, self.tree)

        return self.asked[question]

    def raw(self, name: str) -> bytes:
        entry = self.candidate.entries[name]

        if entry.kind != "file":
            kind = "a symbolic link" if entry.kind == "link" else f"a {entry.kind}"
            self.refused[name] = f"is {kind}, and a record is read from files of its own"
            self.needed = True

            raise UnreadableFile

        path = join(self.candidate.path, name) if self.candidate.marker else self.candidate.path

        with self._noting_what_is_missing():
            return self.tree.blob(entry.oid, path)

    @contextmanager
    def _noting_what_is_missing(self) -> Iterator[None]:
        try:
            yield
        except (MissingObjectError, OSError) as exc:
            self.missing = exc

            raise

    def document(self, parts: Iterable[Part]) -> SourceDocument:
        """The main file joined with these parts, apart from those that the
        folder lacks. Every file is tried before UnreadableFile is raised, so
        `refused` holds all that cannot be read."""
        pieces = (
            (self.candidate.main, None),
            *(
                (part.name, part.into)
                for part in parts
                if part.name in self.candidate.entries
            ),
        )

        if pieces not in self._documents:
            for name, into in pieces:
                if name not in self._contents:
                    self._read(name, into)

            if any(
                name in self.refused
                for name, _ in pieces
            ):
                self.needed = True

                raise UnreadableFile

            self._documents[pieces] = self._joined([name for name, _ in pieces])

        return self._documents[pieces]

    def _read(self, name: str, into: str | None) -> None:
        """Hold the fields of a file, or why it cannot be read."""
        try:
            content = read_document(self.raw(name), suffix_of(name))
        except UnreadableFile:
            return
        except DocumentError as exc:
            self.refused[name] = str(exc)

            return

        if content is None:
            self.refused[name] = "holds nothing; write the fields of the record, or delete the file"
        elif into is not None:
            self._contents[name] = {into: content}
        elif isinstance(content, dict):
            self._contents[name] = content
        else:
            advice = (
                ""
                if name == self.candidate.main
                else f'; Part("{name}", into="items") puts it into a field'
            )
            self.refused[name] = f"holds {kind_of(content)}, and a data file holds the fields of one record{advice}"

    def _joined(self, names: list[str]) -> SourceDocument:
        fields = dict(self._contents[names[0]])
        files = dict.fromkeys(fields, names[0])
        conflicts = []

        for name in names[1:]:
            for field, value in self._contents[name].items():
                if field in files:
                    message = (
                        f"is {shown(value)} here and {shown(fields[field])} in {files[field]}; "
                        "write it in one of the two"
                    )
                    conflicts.append((name, field, message))
                else:
                    fields[field] = value
                    files[field] = name

        return SourceDocument(
            read_only(fields, self.reads.log),
            files,
            names[0],
            tuple(conflicts),
        )


class ContextParent:
    """The record around this one, as a rule sees it: its `key`, its `labels`
    and its `path`."""

    __slots__ = ("key", "labels", "_reading")

    def __init__(self, reading: Reading):
        self.key = reading.parent.key
        self.labels = reading.parent.labels
        self._reading = reading

    def __repr__(self) -> str:
        return f"<the parent {self.key}>"

    @property
    def path(self) -> str:
        return self._reading.ask("parent path")


class SourceContext:
    """What a rule is given about its record, as `ctx`::

        def matches(self, ctx):
            return ctx.path.startswith("tracks/") and "surface" in ctx.data()

    `ctx.parent` is the record whose folder this one lies in, with its `key`,
    `labels` and `path`, or None.

    A record is evaluated again when an answer of `path`, `exists` or
    `children` changes, so a rule that asks none of them costs nothing when a
    folder moves."""

    def __init__(
        self,
        reading: Reading,
        parts: tuple[Part, ...],
    ):
        self.parent = None if reading.parent is None else ContextParent(reading)
        self._reading = reading
        self._parts = parts

    @property
    def path(self) -> str:
        """The path of the data file or of the folder, from the root of the
        repository."""
        return self._reading.ask("path")

    def data(self) -> dict[str, object]:
        """The fields of the record: those of the data file, or those of the
        marker and the parts of the folder. The dict cannot be changed.

        ``record["name"]`` reads a field that every record needs, and a record
        without it is an error. ``record.get("name")`` reads one that can be
        absent."""
        return self._reading.document(self._parts).fields

    def raw(self, name: str | None = None) -> bytes | None:
        """The bytes of the data file or of the marker, or those of the part
        with this name. None for a part that the folder lacks."""
        candidate = self._reading.candidate
        name = candidate.main if name is None else name
        known = [
            candidate.main,
            *(
                part.name
                for part in self._parts
            ),
        ]

        if name not in known:
            raise ValueError(f"ctx.raw({name!r}): the files of this record are {', '.join(known)}")

        return self._reading.raw(name) if name in candidate.entries else None

    def exists(self, path: str) -> bool:
        """Whether the commit has something at a path from the root of the
        repository, such as `maps/otter-loop.png`."""
        return self._reading.ask("exists", _checked_path(path))

    def children(self, path: str) -> tuple[str, ...]:
        """The names directly in a folder of the commit, in name order. Empty
        for a path that is no folder."""
        return self._reading.ask("children", _checked_path(path))


def _checked_path(path: object) -> str:
    """A path that git can hold, or "" for the root. The commit has nothing at
    any other, so a rule would get an answer that is wrong without a
    message."""
    if not isinstance(path, str) or (path and not {"", ".", ".."}.isdisjoint(path.split("/"))):
        raise ValueError(
            'a path is text from the root of the repository, such as "maps/otter-loop.png", without a slash at '
            f"either end and without . and .., got {shown(path)}"
        )

    return path
