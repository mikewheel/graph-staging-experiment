"""Which records of two commits are the same.

A record can move, get another key and be edited, and a folder that moves takes
the records in it along. `Pairs` finds each record of one commit in the other
one, so that the checks in `step.py` can tell one that moved from one that is
gone.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Collection, Iterable, Iterator, Mapping
from functools import cached_property
from itertools import product
from typing import TYPE_CHECKING

from .gitio import is_data_name
from .manifest import FieldIdentity
from .model import Key
from .sources import Source

if TYPE_CHECKING:  # pragma: no cover
    from .compiler import Compiled


class Pairs:
    """The records that the from side and the to side both have.

    `old_keys` and `new_keys` hold the records of each side by key. `now` leads
    from the path of a record of the from side to what it is on the to side,
    and `was` from the path of one of the to side to what it was. A record that
    moves to the place of another one can take over its node, as one does whose
    path is its key. `now` then leads from both of them there, and `was` back
    to the one that moved.

    Two records are the same for the first of these reasons that holds:

    1. They have the same key and the same files, at any path.
    2. They are at the same place, with the same key or the same files.
    3. The files of one that left its place lie at another one now.
    4. They say the same apart from their keys.
    5. They have the same key, or they are at the same place, also with
       another ending or in a folder that has another name now. A record that
       shares one of these with each of two others is the one that it has more
       in common with.

    The third and the fourth reason go from the outside in, because a record
    moves with the one around it."""

    def __init__(self, old: Compiled, new: Compiled):
        self.old = old
        self.new = new
        self.old_keys = by_key(old.sources)
        self.new_keys = by_key(new.sources)
        self.now: dict[str, Source] = {}
        self.was: dict[str, Source] = {}
        self._renamed: dict[str, dict[str, None]] = defaultdict(dict)

        self._take_with_key_and_files()
        self._take_in_place()

        self._arrived = {  # what one that left its place can be
            path: now
            for path, now in new.sources.items()
            if path not in self.was or content_of(self.was[path]) != content_of(now)
        }

        for level in _from_the_outside_in(old.sources):
            for follow in (self._follow_files_of_its_kind, self._follow_files_of_its_own, self._follow_what_it_says):
                left = self._left(level)

                if left and self._arrived:
                    follow(left)

        for _ in range(2):  # A record that is found by its key tells the new name of its folder.
            self._take_what_has_the_most_in_common()

    def _take(self, was: Source, now: Source) -> None:
        self.now[was.path] = now
        self.was[now.path] = was

        if was.path != now.path:
            folder, other = _that_differ(was.path, now.path)
            before, after = self._folders

            if folder not in after and other not in before:
                self._renamed[folder][other] = None

    @cached_property
    def _folders(self) -> tuple[set[str], set[str]]:
        """The folders of each side that hold a record. One that is gone has
        another name when a record of it lies in a new one."""
        return _folders_of(self.old.sources), _folders_of(self.new.sources)

    def _follow(self, was: Source, now: Source) -> None:
        """Take a record at another place, which no second one can be."""
        self._take(was, now)
        del self._arrived[now.path]

    def _left(self, sources: Iterable[Source]) -> list[Source]:
        return [
            was
            for was in sources
            if was.path not in self.now
        ]

    # --- what stays the same --------------------------------------------------

    def _take_with_key_and_files(self) -> None:
        """Take the records at their old paths first. A commit can have a key
        twice, which is an error, and then one of the two may not have moved."""

        def at_its_path(now: Source) -> Source | None:
            return self.old.sources.get(now.path)

        def with_its_key(now: Source) -> Source | None:
            return self.old_keys.get(now.facts.key)

        for find in (at_its_path, with_its_key):
            for now in self.new.sources.values():
                was = None if now.path in self.was else find(now)

                if was is not None and was.path not in self.now and _have_the_same_key_and_files(was, now):
                    self._take(was, now)

    def _take_in_place(self) -> None:
        for was in self._left(self.old.sources.values()):
            now = self._at_the_place_of(was)

            if now is None or now.path in self.was:
                continue

            if was.facts.key == now.facts.key or have_the_same_files(was, now):
                self._take(was, now)

    def _at_the_place_of(self, was: Source) -> Source | None:
        """The record of the to side with the main file or the path of one of
        the from side. Another layout can give a file the path of its
        folder."""
        return self._by_main_file.get(was.main) or self.new.sources.get(was.path)

    @cached_property
    def _by_main_file(self) -> dict[str, Source]:
        return {
            now.main: now
            for now in self.new.sources.values()
        }

    # --- what left its place --------------------------------------------------

    def _follow_files_of_its_kind(self, left: list[Source]) -> None:
        """Find records by their files among those of the same kind. Of several
        with the same files, a record is one that lies in the same record as
        before, and then the one with the longest end of the path in common, as
        in a folder that has another name."""
        sought = {
            was.path: (kind_of(self.old, was), content_of(was))
            for was in left
        }
        around = {
            was.path: self._around(was)
            for was in left
        }
        wanted = set(sought.values())
        offered = {
            path: (kind_of(self.new, now), content_of(now))
            for path, now in self._arrived.items()
        }
        fitting = [
            now
            for path, now in self._arrived.items()
            if offered[path] in wanted
        ]
        longest = max(
            len(_names(was.path))
            for was in left
        )

        for within, names in product((True, False), range(longest + 1, -1, -1)):  # one name more tells a longer path
            if not fitting:
                break

            alike: dict[tuple, deque[Source]] = defaultdict(deque)

            for now in fitting:
                alike[offered[now.path], within and now.parent, _end_of(now.path, names)].append(now)

            for was in left:
                there = alike[sought[was.path], within and around[was.path], _end_of(was.path, names)]

                if there:
                    self._follow(was, there.popleft())

            left = self._left(left)
            fitting = [
                now
                for now in fitting
                if now.path in self._arrived
            ]

    def _follow_files_of_its_own(self, left: list[Source]) -> None:
        """Find records by their files among those of any kind, and then by
        their main files alone, because a part can come or go with a move. Such
        records can be alike by chance, as those that hold a number alone, so
        no second record of either side has these files."""
        for content in (content_of, _main_file):
            there = {
                content(now): now
                for now in self._arrived.values()
            }

            for was in self._left(left):
                now = there.get(content(was))

                if now is not None and content(was) in self._of_one_record and have_the_same_files(was, now):
                    self._follow(was, now)

    @cached_property
    def _of_one_record(self) -> set:
        """The files, and the main files alone, that one record of each side
        has."""
        found = set()

        for content in (content_of, _main_file):
            before, after = (
                Counter(map(content, side.sources.values()))
                for side in (self.old, self.new)
            )
            found |= {
                each
                for each, count in before.items()
                if count == after[each] == 1
            }

        return found

    def _around(self, was: Source) -> str | None:
        """The path that the record around one of the from side has on the to
        side, "" when it is gone, and None for a record that lies in no other
        one. When it is not found yet, it has its key or its place there."""
        around = self.old.sources.get(was.parent)

        if around is None:
            return None

        if around.path in self.now:
            return self.now[around.path].path

        there = [
            now
            for now in (self.new_keys.get(around.facts.key), self._at_the_place_of(around))
            if now is not None and now.path not in self.was
        ]

        return max(there, key=lambda now: self._in_common(around, now)).path if there else ""

    def _follow_what_it_says(self, left: list[Source]) -> None:
        """Find records that left their keys too, by what they say apart from
        them. One that says no more than another record of its commit is not
        recognised."""
        gone = {
            said: was
            for was in left
            if self._can_be_another(self.old, was, self.new_keys)
            for said in _apart_from_the_key(self.old, was)
        }

        if not gone:
            return

        came = {
            said: now
            for now in self._arrived.values()
            if self._can_be_another(self.new, now, self.old_keys)
            for said in _apart_from_the_key(self.new, now)
        }
        alike = gone.keys() & came.keys()

        if alike:
            for side in (self.old, self.new):
                counts = Counter(
                    said
                    for source in side.sources.values()
                    for said in _apart_from_the_key(side, source)
                    if said in alike
                )
                alike = {
                    said
                    for said in alike
                    if counts[said] == 1
                }

        for said, was in sorted(gone.items(), key=lambda item: len(item[0][0])):  # the fewest left out first
            if said in alike and was.path not in self.now and came[said].path in self._arrived:
                self._follow(was, came[said])

    @staticmethod
    def _can_be_another(
        compiled: Compiled,
        source: Source,
        keys: Mapping[Key, Source],
    ) -> bool:
        """Whether a record can have another key on the other side, which has
        these. A path, and a key within that of the record around, is a place
        that one record leaves to another, as when all numbers move up."""
        key = source.facts.key

        return key not in keys or key == source.path or own_part(compiled, source) is not None

    # --- what was edited too --------------------------------------------------

    def _take_what_has_the_most_in_common(self) -> None:
        pairs = [
            (self._in_common(was, now), was, now)
            for was in self._left(self.old.sources.values())
            for now in (
                self._at_the_place_of(was),
                self.new_keys.get(was.facts.key),
                *(
                    self._with_these_names(was, path)
                    for path in (was.path, *self._in_renamed_folders(was))
                ),
            )
            if now is not None and now.path not in self.was
        ]

        for _, was, now in sorted(pairs, key=lambda pair: pair[0], reverse=True):
            if was.path not in self.now and now.path not in self.was:
                self._take(was, now)

    def _in_renamed_folders(self, was: Source) -> Iterator[str]:
        """The paths of one in the folders around it that have another name
        now. A folder that is a record itself can also have changed places
        with another one."""
        names = was.path.split("/")

        for end in range(len(names), 0, -1):
            folder = "/".join(names[:end])
            around = self.now.get(folder)

            for other in self._renamed.get(folder, ()) if around is None else (around.path,):
                yield "/".join([other, *names[end:]])

    def _with_these_names(self, was: Source, path: str) -> Source | None:
        """What one can be at a path of the to side. A data file can become a
        folder, and YAML become JSON. A record at a path with another ending
        has to have something in common with it, because the next one in a
        numbered list can have come there."""
        now = self.new.sources.get(path)

        if now is not None:
            return now

        now = self._by_names.get("/".join(_names(path)))

        return now if now is not None and self._in_common(was, now)[0] else None

    @cached_property
    def _by_names(self) -> dict[str, Source]:
        return {
            "/".join(_names(path)): now
            for path, now in self.new.sources.items()
        }

    def _in_common(
        self,
        was: Source,
        now: Source,
    ) -> tuple[int, bool, bool, bool]:
        """How much two records have in common, with what counts the most first:
        their properties and references, without those that hold the key of
        both, then a key of their own, and then the place. A key within that of
        the record around counts less than the place, as long as that one has
        its key."""
        holders = set(_that_hold_the_key(self.old, was)).intersection(_that_hold_the_key(self.new, now))
        before, after = _said(was, holders), _said(now, holders)
        around, around_now = (
            side.sources[source.parent].facts.key if source.parent else None
            for side, source in ((self.old, was), (self.new, now))
        )

        return (
            len(before & after),
            was.facts.key == now.facts.key and own_part(self.old, was) is None,
            around == around_now,
            now is self._at_the_place_of(was),
        )


# --- what one record is -------------------------------------------------------


def by_key(sources: Mapping[str, Source]) -> dict[Key, Source]:
    return {
        source.facts.key: source
        for source in sources.values()
        if source.facts.key is not None
    }


def kind_of(compiled: Compiled, source: Source) -> frozenset[str]:
    """The labels that the manifests with an identity declare for a record. One
    that only adds a label makes no kind."""
    return frozenset().union(*(
        compiled.labels[name]
        for name in source.facts.matched
        if name in compiled.kinds
    ))


def own_part(compiled: Compiled, source: Source) -> str | None:
    """What a key has after that of the record around and a slash, or None for
    one that does not follow from it. An id can start like that too."""
    around, key = compiled.sources.get(source.parent), source.facts.key
    start = around and f"{around.facts.key}/"

    if not start or not key or not key.startswith(start):
        return None

    is_an_id = any(
        isinstance(identity, FieldIdentity) and not identity.within_parent
        for identity in map(compiled.kinds.get, source.facts.matched)
    )

    return None if is_an_id else key.removeprefix(start)


def content_of(source: Source) -> tuple:
    """The files that a source reads. The main one goes without its name, so a
    data file that became a folder with one file has the same content."""
    main = source.marker or source.path.rpartition("/")[2]

    return tuple(sorted(
        ("" if name == main else name, blob)
        for name, blob in source.files
    ))


def _main_file(source: Source) -> str:
    return dict(content_of(source))[""]


def have_the_same_files(was: Source, now: Source) -> bool:
    """Whether two records have the same main file, and no file that both have
    is another one. A part can have come or gone."""
    before, after = dict(content_of(was)), dict(content_of(now))

    return all(
        before[name] == after[name]
        for name in before.keys() & after.keys()
    )


def _have_the_same_key_and_files(was: Source, now: Source) -> bool:
    return was.facts.key == now.facts.key and content_of(was) == content_of(now)


def _apart_from_the_key(
    compiled: Compiled,
    source: Source,
) -> Iterator[tuple[tuple[str, ...], frozenset, frozenset]]:
    """What a record says apart from its key: its labels, and what `_said`
    gives. Several properties can hold the key, so it comes without each of
    these and without all of them, with the names that are left out. Nothing
    comes for a record that says no more than its key."""
    holders = _that_hold_the_key(compiled, source)

    for left_out in dict.fromkeys([*zip(holders), holders]):
        said = _said(source, left_out)

        if said:
            yield left_out, source.facts.labels, said


def _that_hold_the_key(compiled: Compiled, source: Source) -> tuple[str, ...]:
    """The properties of a record that hold its key, its own part of it, its
    path or the name of its file. A number in a list whose files are named for
    it changes with the place."""
    keys = {*_itself(source), own_part(compiled, source), _names(source.path)[-1]} - {None}

    return tuple(
        name
        for name, value in source.facts.props.items()
        if str(value) in keys  # a key can come from a whole number
    )


def _said(source: Source, left_out: Collection[str]) -> frozenset:
    """The properties of a record without these, and its references to others
    without the one to the record around it."""
    facts, itself = source.facts, _itself(source)

    return frozenset((
        *(
            (name, repr(value))  # 1, 1.0 and True are equal
            for name, value in facts.props.items()
            if name not in left_out
        ),
        *(
            (statement.type, statement.other, statement.incoming)
            for statement in facts.statements
            if statement.giver != "ParentEdge" and statement.other not in itself
        ),
        *(
            (reference.type, reference.path)
            for reference in facts.paths
            if reference.path not in itself
        ),
    ))


def _itself(source: Source) -> tuple[Key | None, str, str]:
    """What a record is referred to by."""
    return source.facts.key, source.path, source.main


# --- paths --------------------------------------------------------------------


def _from_the_outside_in(sources: Mapping[str, Source]) -> list[list[Source]]:
    """The records that lie in no other one, those that lie in one of these,
    and so on. A record comes after the one around it in the order of paths."""
    levels: list[list[Source]] = []
    level_of: dict[str | None, int] = {}

    for path, source in sources.items():
        level = level_of[path] = level_of.get(source.parent, -1) + 1

        if level == len(levels):
            levels.append([])

        levels[level].append(source)

    return levels


def _names(path: str) -> list[str]:
    """The names in a path, without the ending of a data file, which the folder
    that takes its place does not have."""
    return (path.rpartition(".")[0] if is_data_name(path) else path).split("/")


def _that_differ(before: str, after: str) -> tuple[str, str]:
    """Two paths without the names at their ends that both have."""
    names, others = _names(before), _names(after)

    while min(len(names), len(others)) > 1 and names[-1] == others[-1]:
        names.pop()
        others.pop()

    return "/".join(names), "/".join(others)


def _folders_of(sources: Mapping[str, Source]) -> set[str]:
    """Each folder that holds a record, at any depth."""
    found: set[str] = set()

    for source in sources.values():
        folder = source.main.rpartition("/")[0]

        while folder and folder not in found:
            found.add(folder)
            folder = folder.rpartition("/")[0]

    return found


def _end_of(path: str, names: int) -> tuple[str, ...]:
    """The last names of a path."""
    return tuple(_names(path)[-names:]) if names else ()
