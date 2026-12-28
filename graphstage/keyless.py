"""The records of a commit that have no key because of a mistake.

Their key field is missing, their file cannot be read, or a rule fails on them.
A reference to such a record leads nowhere, which is no second mistake. So the
compiler asks here whether a key that no record has can be that of one of
these: it stands in the file, maybe under another name or in a comment. A
reference that was left out for this reason and is wrong is listed once the
record has its key.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from functools import cached_property
from itertools import chain

from .gitio import TreeView
from .manifest import FieldIdentity
from .model import Key
from .rules import Rules
from .sources import Found, Records, Source

_WORD = re.compile(rb"[^\s\"',\[\]{}]+")


class Keyless:
    """Tells which keys these records can have."""

    def __init__(
        self,
        tree: TreeView,
        rules: Rules | None,
        found: Found,
        records: Records,
    ):
        self.tree = tree
        self.rules = rules
        self.found = found
        self.records = records
        self.within: dict[Key, _Said] = {}  # what `_said_within` found

    def can_have(self, key: str) -> bool:
        """Whether one of them can have a key. The file of one with its key
        within that of the record around holds the last part of it alone."""
        if self._said.holds(key):
            return True

        around, _, own = key.rpartition("/")

        if "" in (around, own) or not self.rules.nests_keys:
            return False

        if around in self.records.by_key:
            return self._said_within(around).holds(own)

        return self.can_have(around) and self._said.holds(own)

    @cached_property
    def _by_parent(self) -> dict[str | None, list[Source]]:
        """These records by the path of the record around them."""
        found: dict[str | None, list[Source]] = {}

        for source in self.found.sources.values():
            if source.facts.key is None:
                found.setdefault(source.parent, []).append(source)

        return found

    @cached_property
    def _said(self) -> _Said:
        """What the files of all of them say, and those of the records in
        them, which wait for that key."""
        waiting = chain.from_iterable(self.found.waiting.values())

        return self._said_by([*_files_of(chain.from_iterable(self._by_parent.values())), *waiting])

    def _said_within(self, around: Key) -> _Said:
        """What the files of those say that lie in the record with this key."""
        if around not in self.within:
            keyless = chain.from_iterable(
                self._by_parent.get(source.path, ())
                for source in self.records.by_key[around]
            )
            self.within[around] = self._said_by(_files_of(keyless))

        return self.within[around]

    def _said_by(self, files: list[str]) -> _Said:
        text = b"\n".join(
            self.tree.read(file) or b""
            for file in files
        )
        paths = {
            path
            for file in files
            for path in (file, file.rpartition("/")[0])
        }

        return _Said(paths, self._references.sub(b"", text))

    @cached_property
    def _references(self) -> re.Pattern[bytes]:
        """A field that an EdgeRule reads, with the lines below it. What it
        holds is the key of another record."""
        manifests = self.rules.manifests
        keys = {
            loaded.identity.field
            for loaded in manifests
            if isinstance(loaded.identity, FieldIdentity)
        }
        fields = {
            rule.field.partition(".")[0]
            for loaded in manifests
            for rule in loaded.edges
        }
        names = b"|".join(
            re.escape(name.encode())
            for name in sorted(fields - keys)
        )

        return re.compile(
            rb"^([ \t]*)[\"']?(?:%s)[\"']?[ \t]*:.*(?:\n(?:\1[ \t-].*)?)*" % (names or b"(?!)"),
            re.MULTILINE,
        )


def _files_of(sources: Iterable[Source]) -> list[str]:
    return [
        source.path_of(name)
        for source in sources
        for name, _ in source.files
    ]


class _Said:
    """The paths of some files, and the words in them with their places."""

    def __init__(self, paths: set[str], text: bytes):
        self.paths = paths
        self.text = text
        self.places: dict[bytes, list[int]] = {}

        for word in _WORD.finditer(text):
            self.places.setdefault(word[0], []).append(word.start())

    def holds(self, key: str) -> bool:
        """Whether a key is one of the paths or stands in the text, as it is or
        as JSON writes it."""
        return key in self.paths or any(
            self._stands_there(spelling)
            for spelling in (key.encode(), json.dumps(key)[1:-1].encode())
        )

    def _stands_there(self, text: bytes) -> bool:
        """Looks at the places of the rarest word of a text."""
        rarest = min(
            _WORD.finditer(text),
            key=lambda word: len(self.places.get(word[0], ())),
            default=None,
        )

        return rarest is not None and any(
            self.text.startswith(text, max(0, place - rarest.start()))
            for place in self.places.get(rarest[0], ())
        )
