"""Finding the sources of a commit.

A source is what becomes one node: a data file, or a folder that holds a
marker. `find_sources` walks the tree from the root down, because the rules of
a source see the node of the folder around it. It opens no file itself:
`facts_of` asks the manifests about each candidate.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from unicodedata import is_normalized, normalize

from .context import Candidate, Parent
from .facts import Facts, files_of
from .gitio import MANIFESTS, Entry, TreeView, is_data_name, join, near_file
from .mistakes import MOST_PLACES
from .node import Problem
from .ops import CompileWarning
from .rules import Loaded, Rules

FactsOf = Callable[[Candidate, Parent | None], Facts]


@dataclass(frozen=True)
class Source:
    """A candidate that a manifest takes, and what became of it."""

    path: str  # of the file or of the folder
    kind: str  # "file" or "folder"
    marker: str | None  # the name of the main file, for a folder
    files: tuple[tuple[str, str], ...]  # name and blob id of the files that its rules read
    parent: str | None  # path of the source around it
    facts: Facts

    def path_of(self, file: str) -> str:
        """The path of one of its files. "" stands for the source itself."""
        return join(self.path, file) if self.kind == "folder" and file else self.path

    @property
    def main(self) -> str:
        """The path of the data file, or of the marker of the folder."""
        return self.path_of(self.marker or "")


def by_file(sources: Iterable[Source]) -> dict[str, Source]:
    """The source of each file that one reads, by the path of the file."""
    return {
        source.path_of(name): source
        for source in sources
        for name, _ in source.files
    }


class Records:
    """The sources of a commit by what a reference can hold: the key of one,
    its path, or for a folder the path of a data file in it that its rules
    read."""

    def __init__(self, sources: Mapping[str, Source]):
        self.by_path = sources
        self.by_key: dict[str, list[Source]] = {}  # several share a key by mistake

        for source in sources.values():
            if source.facts.key is not None:
                self.by_key.setdefault(source.facts.key, []).append(source)

    @cached_property
    def by_file(self) -> dict[str, Source]:
        return by_file(self.by_path.values())

    def at(self, path: str) -> Source | None:
        """The source at a path."""
        path = self._in_git(path)

        return self.by_path.get(path) or (self.by_file.get(path) if is_data_name(path) else None)

    def with_file(self, path: str) -> Source | None:
        """The source that reads the file at a path."""
        return self.by_file.get(self._in_git(path))

    def _in_git(self, path: str) -> str:
        return path if path.isascii() else self._decomposed.get(path, path)

    @cached_property
    def _decomposed(self) -> dict[str, str]:
        """The paths in which git holds a letter and its accent as two
        characters, by the text with one character for both, which a reference
        holds."""
        return {
            normalize("NFC", path): path
            for path in (*self.by_path, *self.by_file)
            if not is_normalized("NFC", path)
        }

    def named(self, text: str) -> list[Source]:
        """The sources that a reference can mean. It names one record when they
        share one key, and is ambiguous otherwise."""
        found, there = self.by_key.get(text, []), self.at(text)
        is_another = there is not None and not any(
            each is there
            for each in found
        )

        return [*found, there] if is_another else found

    def name_of(self, source: Source) -> str | None:
        """A text that a reference can hold to mean this source alone: its
        path, its key or the path of its main file. None when each of them is
        a name of another source too."""
        return next(
            (
                text
                for text in (source.path, source.facts.key, source.main)
                if self.named(text) == [source]
            ),
            None,
        )


@dataclass
class Found:
    """The sources of a commit by path, and what else the walk saw.

    `waiting` holds, for each folder that is a record without a key, the paths
    of the data files in the folders below it. `unclaimed` holds, for each
    folder, the data files that no manifest takes and the submodules and links
    whose files are not read, each with what may help. `covering` holds the
    patterns of `ignore_paths` that cover one of these."""

    sources: dict[str, Source] = field(default_factory=dict)
    waiting: dict[str, list[str]] = field(default_factory=dict)
    unclaimed: dict[str, dict[str, str]] = field(default_factory=dict)
    covering: set[str] = field(default_factory=set)


def find_sources(
    rules: Rules,
    tree: TreeView,
    facts_of: FactsOf,
) -> Found:
    """The sources of a tree, in the order of their paths."""
    walk = _Walk(rules, tree, facts_of)
    walk.run()
    walk.found.sources = dict(sorted(walk.found.sources.items()))

    return walk.found


@dataclass(frozen=True)
class _Around:
    """What lies around the content of a folder: the nearest record, or the
    path of the nearest one when it has no key. The sources below such a
    folder wait."""

    parent: Parent | None = None
    keyless: str | None = None


class _Walk:
    def __init__(
        self,
        rules: Rules,
        tree: TreeView,
        facts_of: FactsOf,
    ):
        self.rules = rules
        self.tree = tree
        self.facts_of = facts_of
        self.found = Found()
        self.patterns = {
            pattern: _expression(pattern)
            for pattern in rules.ignore_paths
        }
        self.by_marker: dict[str, list[Loaded]] = {}
        self.by_piece: dict[str, Loaded] = {}  # the first manifest whose layout names the file
        self.beside: dict[str, str | None] = {}  # what `_marker_beside` found

        for loaded in rules.manifests:
            if loaded.folder is not None:
                self.by_marker.setdefault(loaded.folder.marker, []).append(loaded)

                for name in _pieces(loaded):
                    self.by_piece.setdefault(name, loaded)

    def run(self) -> None:
        folders = [("", _Around())]

        while folders:
            folder, around = folders.pop()
            listing = self.tree.folder(folder)
            files = self._files_in(folder, listing)
            self._leave_the_unread_folders(folder, files)
            below = self._visit(folder, files, around)
            folders += [
                (join(folder, name), below)
                for name, entry in listing.items()
                if entry.kind == "folder" and (folder or name != MANIFESTS)
            ]

    def _files_in(
        self,
        folder: str,
        listing: Mapping[str, Entry],
    ) -> dict[str, Entry]:
        """What lies in a folder apart from its folders and from what
        `ignore_paths` covers."""
        return {
            name: entry
            for name, entry in listing.items()
            if entry.kind != "folder" and not self._is_covered(join(folder, name), entry.kind)
        }

    def _is_covered(self, path: str, kind: str) -> bool:
        """Whether a pattern covers a file. A submodule or a link can stand
        for a folder, and `vendor/**` covers `vendor` then."""
        forms = (path,) if kind == "file" else (path, f"{path}/")
        covering = [
            pattern
            for pattern, expression in self.patterns.items()
            if any(map(expression.fullmatch, forms))
        ]

        if kind != "file" or is_data_name(path):
            self.found.covering.update(covering)

        return bool(covering)

    def _leave_the_unread_folders(
        self,
        folder: str,
        files: Mapping[str, Entry],
    ) -> None:
        """Note each submodule, and each link that leads to a folder or out of
        the repository. Data files can lie there, and none of them is read."""
        for name, entry in files.items():
            what = "a submodule" if entry.kind == "submodule" else None

            if entry.kind == "link" and not is_data_name(name):
                what = self._folder_behind(folder, entry)

            if what is not None:
                leaves_out = f'ignore_paths = ("{join(folder, name)}/**",) leaves it out'
                self._leave(folder, name, f"{what}, whose files are not read; {leaves_out}")

    def _folder_behind(self, folder: str, link: Entry) -> str | None:
        """What a link leads to when files can lie there, or None."""
        target = self.tree.blob(link.oid).decode("utf-8", "surrogateescape")
        path = posixpath.normpath(join(folder, target))

        if target.startswith("/") or path.split("/")[0] == "..":
            return "a link that leads out of the repository"

        return "a link to a folder" if path == "." or self.tree.kind(path) == "folder" else None

    def _visit(
        self,
        folder: str,
        files: dict[str, Entry],
        around: _Around,
    ) -> _Around:
        """Ask the manifests about a folder and its data files. Returns what
        lies around the folders in it."""
        data = [
            name
            for name in files
            if is_data_name(name)
        ]
        markers = [
            name
            for name in data
            if name in self.by_marker
        ]
        others = [
            name
            for name in data
            if name not in self.by_marker
        ]

        if around.keyless is not None:
            self.found.waiting.setdefault(around.keyless, []).extend(
                join(folder, name)
                for name in data
            )

            return around

        if folder == "":
            for name in markers:
                self._leave(folder, name, f"the marker of {self._takers(name)}, and the root is no record")

            self._ask_about_files(folder, files, others, around)

            return around

        asked = [
            self._ask(Candidate(folder, "folder", marker, files), around)
            for marker in markers
        ]
        taken = [
            source
            for source in asked
            if source.facts.matched
        ]

        if taken:
            return self._take_the_folder(taken, data)

        for source in asked:
            turned_down = f"the marker of {self._takers(source.marker)}, whose `matches` turned the folder down"
            read = _what_was_read(source.facts)
            self._leave(folder, source.marker, f"{turned_down}{read and f' after it read {read}'}")

        self._ask_about_files(folder, files, others, around)

        return around

    def _ask(self, candidate: Candidate, around: _Around) -> Source:
        facts = self.facts_of(candidate, around.parent)
        takers = self._takers_in(facts) if candidate.marker else ()

        return Source(
            path=candidate.path,
            kind=candidate.kind,
            marker=candidate.marker,
            files=files_of(candidate, takers),
            parent=around.parent and around.parent.path,
            facts=facts,
        )

    def _takers_in(self, facts: Facts) -> list[Loaded]:
        """The manifests whose layout is that of a record."""
        return [
            loaded
            for loaded in self.rules.manifests
            if loaded.qualname in facts.matched and not loaded.follows
        ]

    def _take_the_folder(
        self,
        taken: list[Source],
        data: list[str],
    ) -> _Around:
        source = taken[0] if len(taken) == 1 else self._in_conflict(taken)
        self.found.sources[source.path] = source
        takers = self._takers_in(source.facts)
        pieces = {
            name
            for loaded in takers
            for name in (loaded.folder.marker, *_pieces(loaded))
        }
        layout = f"the layout of {_classes(takers)}"

        for name in data:
            if name not in pieces:
                close = near_file(name, sorted(pieces))
                hint = (
                    f"close to {close}, which {layout} names"
                    if close
                    else f"not in {layout}; name it there in a `Part`, or move a record of its own into a folder "
                    "inside this one, such as tracks/"
                )
                self._leave(source.path, name, hint)

        key = source.facts.key

        if key is None:
            return _Around(keyless=source.path)

        return _Around(
            Parent(
                source.path,
                key,
                tuple(sorted(source.facts.labels)),
                is_sound=not source.facts.problems,
                files=tuple(
                    source.path_of(name)
                    for name, _ in source.files
                ),
            )
        )

    def _ask_about_files(
        self,
        folder: str,
        files: Mapping[str, Entry],
        names: Iterable[str],
        around: _Around,
    ) -> None:
        for name in names:
            source = self._ask(Candidate(join(folder, name), "file", None, {name: files[name]}), around)

            if source.facts.matched:
                self.found.sources[source.path] = source
            else:
                self._leave(folder, name, self._hint(folder, name, source.facts))

    def _in_conflict(self, taken: list[Source]) -> Source:
        """The source of a folder that manifests with several markers take. It
        is a record without a key."""
        markers = " and ".join(
            f"{source.marker} ({_classes(self._takers_in(source.facts))})"
            for source in taken
        )
        problem = Problem(
            "MARKER_CONFLICT",
            "",
            "",
            f"holds the markers {markers}, and a folder is one record; move one of the files to a folder of its own",
        )
        files = {
            file
            for source in taken
            for file in source.files
        }
        facts = replace(
            taken[0].facts,
            matched=tuple(dict.fromkeys(
                name
                for source in taken
                for name in source.facts.matched
            )),
            key=None,
            statements=(),
            paths=(),
            problems=(problem,),
        )

        return replace(taken[0], files=tuple(sorted(files)), facts=facts)

    # --- data files that no manifest takes ------------------------------------

    def _leave(self, folder: str, name: str, hint: str) -> None:
        self.found.unclaimed.setdefault(folder, {})[name] = hint

    def _hint(
        self,
        folder: str,
        name: str,
        facts: Facts,
    ) -> str:
        """What a data file outside every record may have been meant to be."""
        close = near_file(name, self.by_marker)

        if close is not None:
            return f"close to {close}, the marker of {self._takers(close)}"

        loaded = self.by_piece.get(name)

        if loaded is not None:
            return f"in the layout of {_classes([loaded])}, for a folder that holds {loaded.folder.marker}"

        marker = self._marker_beside(folder)

        if marker is not None:
            return (
                f"beside folders with {marker}, the marker of {self._takers(marker)}; move it to "
                f'{name.rpartition(".")[0]}/{marker}, or set layout = any_of(File(), Folder("{marker}"))'
            )

        read = _what_was_read(facts)

        if read:
            return f"`matches` read {read}"

        return "correct its path, or the `identity`, `layout` or `matches` of a manifest, or name it in ignore_paths"

    def _marker_beside(self, folder: str) -> str | None:
        """The marker of the first folder that lies in this one and has one,
        when it is that of a kind whose records are all folders."""
        if folder not in self.beside:
            markers = [
                marker
                for marker, manifests in self.by_marker.items()
                if not any(loaded.file for loaded in manifests)
            ]
            self.beside[folder] = next(
                (
                    marker
                    for name, entry in self.tree.folder(folder).items()
                    if entry.kind == "folder"
                    for marker in markers
                    if marker in self.tree.folder(join(folder, name))
                ),
                None,
            )

        return self.beside[folder]

    def _takers(self, marker: str) -> str:
        return _classes(self.by_marker[marker])


def is_ignored(rules: Rules, path: str) -> bool:
    """Whether a pattern of `ignore_paths` covers a path, or all that lies in
    it."""
    return any(
        _expression(pattern).fullmatch(form)
        for pattern in rules.ignore_paths
        for form in (path, f"{path}/")
    )


def _expression(pattern: str) -> re.Pattern:
    """A pattern of `ignore_paths`: `*` stays inside one folder, `**` crosses
    folders, and `**/` at the start also stands for no folder."""
    start = ""

    if pattern.startswith("**/"):
        start, pattern = "(?:.*/)?", pattern.removeprefix("**/")

    parts = [
        {"**": ".*", "*": "[^/]*"}.get(part) or re.escape(part)
        for part in re.split(r"(\*\*|\*)", pattern)
    ]

    return re.compile(start + "".join(parts), re.DOTALL)


def _pieces(loaded: Loaded) -> tuple[str, ...]:
    """The files that a layout names beside its marker."""
    parts = (
        part.name
        for part in loaded.folder.parts
    )

    return (*parts, *loaded.folder.ignored)


def _classes(manifests: Iterable[Loaded]) -> str:
    return " and ".join(
        loaded.name
        for loaded in manifests
    )


def _what_was_read(facts: Facts) -> str:
    """The fields that the `matches` of the manifests read, with their
    values."""
    return " and ".join(
        f"{place}, which is {value}"
        for place, value in facts.tested
    )


# --- the warning about them ---------------------------------------------------

_MOST_HINTS = 3


def unclaimed_warnings(
    unclaimed: Mapping[str, Mapping[str, str]],
) -> tuple[CompileWarning, ...]:
    """One warning for each folder with data files that no manifest takes."""
    return tuple(
        _unclaimed(folder, unclaimed[folder])
        for folder in sorted(unclaimed)
    )


def _unclaimed(folder: str, hints: Mapping[str, str]) -> CompileWarning:
    names = sorted(hints)

    if len(names) == 1:
        detail = f"{names[0]} is not loaded, because no manifest takes it ({hints[names[0]]})"
    else:
        alike: dict[str, list[str]] = {}

        for name in names:
            alike.setdefault(hints[name], []).append(name)

        detail = "\n".join([
            f"{len(names)} data files are not loaded, because no manifest takes them",
            *(
                f"{same[0]}{f' and {len(same) - 1} more' if len(same) > 1 else ''}: {hint}"
                for hint, same in list(alike.items())[:_MOST_HINTS]
            ),
        ])

    return CompileWarning(
        "UNCLAIMED_FILE",
        folder or "the root folder",
        detail,
        file=folder,
        count=len(names),
        places=tuple(
            (join(folder, name), "")
            for name in names[:MOST_PLACES]
        ),
    )
