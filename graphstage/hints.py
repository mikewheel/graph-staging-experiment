"""What a reference that leads to no record may mean, for the end of the message
about it: the whole key or path to write, what lies at the path, or a name that
is close.

A search here can go through all records or a whole folder. It runs for a
mistake alone.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable
from functools import cached_property
from typing import NamedTuple

from .gitio import DATA_SUFFIXES, TreeView, is_data_name, join, suffix_of
from .references import PathReference, Statement
from .rules import Gate, Rules
from .sources import Records, Source, is_ignored
from .text import near, renamed

_WHOLE_PATH = "the whole path from the root of the repository"
_MOST_SEARCHES = 20  # for a close key, and for a close path; each goes through all keys or a whole folder


class Hint(NamedTuple):
    """The end of a message. References with one `group` are one mistake, such
    as all paths that lack the same folder."""

    text: str
    group: str


class Hints:
    """The hints for the references of one commit. `fits` says whether a gate
    takes the node of a source."""

    def __init__(
        self,
        tree: TreeView,
        rules: Rules | None,
        records: Records,
        fits: Callable[[Gate | None, Source], bool],
    ):
        self.tree = tree
        self.rules = rules
        self.records = records
        self.fits = fits
        self.close_keys: dict[str, str | None] = {}  # what `_close_to` found
        self.close_paths: dict[str, str | None] = {}

    def for_a_path(
        self,
        source: Source,
        reference: PathReference,
    ) -> Hint | None:
        """For the path in a field without a rule. It gets a hint when it leads
        to the file of another record from the folder of its own, or is one
        slip away from it. Any other path can be that of a file outside the
        repository, such as exports/raw.json."""
        meant = self._meant(source, reference.path, ["", source.main.rpartition("/")[0]])

        if meant is not None:
            return Hint(f"write {meant}, {_WHOLE_PATH}", renamed(reference.path, meant))

        close = self._close_path(reference.path)
        other = close and self.records.with_file(close)

        if not other or other is source:
            return None

        return Hint(f"{close} is close", renamed(reference.path, close))

    def for_a_reference(
        self,
        source: Source,
        statement: Statement,
    ) -> Hint | None:
        """For what a rule reads: a key, or a path from the root of the
        repository."""
        text, gate = statement.other, statement.gate
        whole_key = self._whole_key(source, statement)

        if whole_key is not None:
            return Hint(f"write {whole_key}, the whole key", renamed(text, whole_key))

        folders = _folders_around(source.main)
        is_a_path = text.strip("/") != "" and ("/" in text or is_data_name(text))
        meant = self._meant(source, text, ["", *folders]) if is_a_path else None
        end = posixpath.normpath(re.sub(r"^(?:\.{0,2}/)+", "", text))
        kind = self.tree.kind(end)

        if meant is None and kind is not None:
            why = "GraphRules.ignore_paths leaves it out" if is_ignored(self.rules, end) else "no manifest takes it"

            return Hint(f"that {kind} is no record, because {why}", f"{posixpath.dirname(end)} {why}")

        ending = self._by_end.get(end)
        other = ending and self.records.at(ending)

        if other is source or not (other and self.fits(gate, other)):
            ending = None

        if is_a_path and (meant or ending):
            return Hint(f"write {meant or ending}, {_WHOLE_PATH}", renamed(text, meant or ending))

        spelled = [end, posixpath.normpath(join("".join(folders[:1]), text))] if is_a_path else []
        close = (
            self._close_record(spelled)
            or self._close_to(text, self.records.by_key, self.close_keys)
            or ending
        )

        return Hint(f"{close} is close", renamed(text, close)) if close else None

    # --- a part of a key or of a path -----------------------------------------

    def _whole_key(
        self,
        source: Source,
        statement: Statement,
    ) -> str | None:
        """The key that ends with a slash and this text, and starts with that
        of a record around the source or of the source itself."""
        starts = []
        inner = source

        while (around := self.records.by_path.get(inner.parent)) is not None:
            starts.append(around.facts.key)
            inner = around

        for start in (*starts, source.facts.key):
            key = f"{start}/{statement.other}"

            if any(
                other is not source and self.fits(statement.gate, other)
                for other in self.records.by_key.get(key, ())
            ):
                return key

        return None

    def _meant(
        self,
        source: Source,
        text: str,
        folders: Iterable[str],
    ) -> str | None:
        """The path of another record to which a path leads from one of these
        folders, also without its suffix."""
        suffixes = ("",) if is_data_name(text) else ("", *DATA_SUFFIXES)
        spelled = (
            posixpath.normpath(join(folder, text.strip("/"))) + suffix
            for folder in folders
            for suffix in suffixes
        )

        return next(
            (
                path
                for path in spelled
                if self.records.at(path) not in (None, source)
            ),
            None,
        )

    @cached_property
    def _by_end(self) -> dict[str, str | None]:
        """The path of the one record, or data file of a record, that ends with
        these names, also without its suffix. None when several do."""
        found: dict[str, str | None] = {}

        for source in self.records.by_path.values():
            for path in {source.path, source.main}:
                ends = [
                    path.split("/", start)[start]
                    for start in range(path.count("/") + 1)
                ]

                if is_data_name(path):
                    ends += [
                        end[:-len(suffix_of(path))]
                        for end in ends
                    ]

                for end in ends:
                    found[end] = None if end in found else path

        return found

    # --- a name that is close -------------------------------------------------

    def _close_record(self, paths: Iterable[str]) -> str | None:
        """The path of a record that is close to one of these."""
        for path in paths:
            close = self._close_path(path)

            if close is not None and self.records.at(close) is not None:
                return close

        return None

    def _close_path(self, path: str) -> str | None:
        """A path in which the first name that the commit lacks is replaced by
        a close one from the same folder. None when there is none, and for the
        path of a file."""
        folder, names = "", path.split("/")

        while len(names) > 1 and self.tree.kind(join(folder, names[0])) == "folder":
            folder = join(folder, names.pop(0))

        absent = join(folder, names[0])

        if self.tree.kind(absent) is not None:
            return None

        beside = (
            join(folder, name)
            for name in self.tree.folder(folder)
        )
        close = self._close_to(absent, beside, self.close_paths)

        return close and "/".join([close, *names[1:]])

    @staticmethod
    def _close_to(
        name: str,
        known: Iterable[str],
        found: dict[str, str | None],
    ) -> str | None:
        """The first of the known names that `name` is close to, or None.
        `found` holds the answers so far."""
        if name not in found and len(found) < _MOST_SEARCHES:
            found[name] = near(name, sorted(known))

        return found.get(name)


def _folders_around(path: str) -> list[str]:
    """The folders that a file lies in, the inner ones first, without the
    root."""
    names = path.split("/")

    return [
        "/".join(names[:end])
        for end in range(len(names) - 1, 0, -1)
    ]
