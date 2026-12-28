"""The document of a record: a read-only `dict` that notes what a rule reads.

A field that no rule reads is reported, and so is one that a rule needs and the
record lacks. Both come from the notes that `Reads` holds.

These count as reading:

| What a rule does | What it reads |
|---|---|
| `record["name"]`, `record.get("name")`, `"name" in record` | The field, also when the record lacks it |
| A loop over a mapping, `keys()`, `values()`, `items()`, `dict(record)`, `{**record}`, `copy()` | Every field of that mapping |
| `str()`, `repr()`, a format, `==`, `copy.deepcopy` | Every field at every depth |

`json.dumps` goes through `items()` at each depth. A list has no names of its
own, so it is read with the field that holds it, and `len()` reads nothing. A
name that is read in one entry of a list counts as read in all of them.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NoReturn

from .text import near

# Stand in the notes for the names of a mapping, and for these and all that lies below them.
EVERY_NAME = object()
EVERYTHING = object()


class MissingField(KeyError):
    """A rule read `record["agency"]`, and the mapping has no such name.
    `place` is that of the mapping."""

    def __init__(
        self,
        name: object,
        mapping: Document,
    ):
        super().__init__(name)
        self.name = name
        self.place = mapping._place
        self._mapping = mapping

    @property
    def close(self) -> str | None:
        """A name of the mapping that is close to the missing one and that no
        rule asked for, or None."""
        asked = names_read(self._mapping._log)[self._mapping._shape]
        others = (
            other
            for other in dict.keys(self._mapping)
            if other not in asked
        )

        return near(self.name, others) if isinstance(self.name, str) else None


def _refuse(self, *_, **__) -> NoReturn:
    raise TypeError(
        "the document of a record is read-only; copy.deepcopy(...) gives a copy that can be changed"
    )


class Document(dict):
    """A mapping of the document.

    `_place` is where it stands, such as `managers[0]`, and "" for the whole
    document. `_shape` is the same without positions, `managers[]`, which all
    entries of a list share."""

    __slots__ = ("_log", "_place", "_shape")

    def __getitem__(self, name):
        value = dict.__getitem__(self, name)
        self._log.append((self, name))

        return value

    def __missing__(self, name):
        self._log.append((self, name))

        raise MissingField(name, self)

    def get(self, name, default=None):
        value = dict.get(self, name, default)
        self._log.append((self, name))

        return value

    def __contains__(self, name):
        found = dict.__contains__(self, name)
        self._log.append((self, name))

        return found

    def __iter__(self):
        self._log.append((self, EVERY_NAME))

        return dict.__iter__(self)

    def __reversed__(self):
        self._log.append((self, EVERY_NAME))

        return dict.__reversed__(self)

    def keys(self):
        self._log.append((self, EVERY_NAME))

        return dict.keys(self)

    def values(self):
        self._log.append((self, EVERY_NAME))

        return dict.values(self)

    def items(self):
        self._log.append((self, EVERY_NAME))

        return dict.items(self)

    def copy(self):
        """A dict that can be changed. The values in it are read-only."""
        self._log.append((self, EVERY_NAME))

        return dict.copy(self)

    __copy__ = copy

    def __or__(self, other):
        return self.copy() | other

    def __ror__(self, other):
        return other | self.copy()

    def __eq__(self, other):
        self._log += [
            (mapping, EVERYTHING)
            for mapping in (self, other)
            if isinstance(mapping, Document)  # The other one can be of the document too.
        ]

        return dict.__eq__(self, other)

    def __ne__(self, other):
        return not self == other

    __hash__ = None

    def __repr__(self):
        self._log.append((self, EVERYTHING))

        return dict.__repr__(self)

    def __deepcopy__(self, _):
        self._log.append((self, EVERYTHING))

        return plain(self)

    __init__ = __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse


class DocumentList(list):
    """A list of the document. A slice of it, and what `copy()` and `+` give,
    are lists that can be changed."""

    __slots__ = ()

    def __copy__(self):
        return self.copy()

    def __deepcopy__(self, _):
        return [
            copy.deepcopy(inner)
            for inner in self
        ]

    __init__ = __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = clear = extend = insert = pop = remove = reverse = sort = _refuse


def plain(value: object) -> object:
    """A value of the document as plain dicts and lists, which reads nothing."""
    if isinstance(value, dict):
        return {
            name: plain(inner)
            for name, inner in dict.items(value)
        }

    if isinstance(value, list):
        return [
            plain(inner)
            for inner in value
        ]

    return value


def is_nested(value: object) -> bool:
    """Whether a value is a mapping, or a list that holds mappings or lists."""
    return isinstance(value, dict) or (
        isinstance(value, list)
        and any(
            isinstance(inner, (dict, list))
            for inner in value
        )
    )


def read_only(
    value: object,
    log: list,
    place: str = "",
    shape: str = "",
) -> object:
    """A value of plain dicts and lists as one of this module. Its reads go to
    `log`, as pairs of a mapping and a name."""
    kind = type(value)

    if kind is dict:
        mapping = dict.__new__(Document)
        mapping._log = log
        mapping._place = place
        mapping._shape = shape
        dict.update(mapping, value)

        for name, inner in value.items():
            if type(inner) is dict or type(inner) is list:
                wrapped = read_only(inner, log, below(place, name), below(shape, name))
                dict.__setitem__(mapping, name, wrapped)

        return mapping

    if kind is list:
        elements = DocumentList.__new__(DocumentList)
        list.extend(
            elements,
            [
                read_only(inner, log, f"{place}[{position}]", f"{shape}[]")
                if type(inner) is dict or type(inner) is list
                else inner
                for position, inner in enumerate(value)
            ],
        )

        return elements

    return value


# --- what was read ------------------------------------------------------------


@dataclass
class Reads:
    """What the rules read of one record.

    `log` holds a pair of a mapping and a name for each read of a rule, in
    their order. `taken` holds each value that the default projection reads,
    with everything below it, by the names that lead to it: `contact.phone` is
    the place of a value in `contact`, and also that of a field whose own name
    holds the dot. The log is left out of the `repr`, because that of a mapping
    adds to it."""

    log: list[tuple[Document, object]] = field(default_factory=list, repr=False)
    taken: set[tuple[str, ...]] = field(default_factory=set)

    def note_entries(
        self,
        value: object,
        names: Iterable[str],
    ) -> None:
        """Note names as read in the entries of a list, or in one mapping. The
        first entry that is a mapping stands for them all."""
        entries = value if isinstance(value, list) else [value]
        entry = next(
            (
                each
                for each in entries
                if type(each) is Document
            ),
            None,
        )

        if entry is not None:
            self.log += [
                (entry, name)
                for name in names
            ]

    def unread(
        self,
        document: Document,
        ignored: Collection[str],
        faulty: Collection[str] = (),
    ) -> Iterator[tuple[Document, tuple[str, ...], str | None]]:
        """Each field that nothing read: the mapping that holds it, the names
        that lead to it, and a close name that a rule looked for beside it and
        did not find, or None. What lies below an unread field is left out.

        `faulty` holds the places that have a problem already. The fields in
        such a value are left out, at any depth, because the problem can be
        the reason that nothing read them. In the document itself, only those
        with a close name are left out."""
        names = names_read(self.log)

        for mapping, path, close in _unread(document, (), names, self.taken, ignored):
            place = mapping._place

            if place == "":
                is_explained = close is not None and "" in faulty
            else:
                is_explained = any(
                    place[:end] in faulty
                    for end in _ends(place)
                )

            if not is_explained:
                yield mapping, path, close


def names_read(log: list[tuple[Document, object]]) -> dict[str, set[object]]:
    """The names that were read, by the shape of the mapping."""
    names: dict[str, set[object]] = {}

    for mapping, name in log:
        names.setdefault(mapping._shape, set()).add(name)

    return names


def _unread(
    mapping: Document,
    path: tuple[str, ...],
    names: Mapping[str, set[object]],
    taken: Collection[tuple[str, ...]],
    ignored: Collection[str],
) -> Iterator[tuple[Document, tuple[str, ...], str | None]]:
    """The unread fields of a mapping, to which `path` leads."""
    read = names.get(mapping._shape, set())

    if EVERYTHING in read:
        return

    for name, value in dict.items(mapping):
        inner = (*path, name)

        if inner in taken or (ignored and below(mapping._shape, name) in ignored):
            continue

        if name in read or EVERY_NAME in read:
            for each in _mappings_in(value):
                yield from _unread(each, inner, names, taken, ignored)
        elif not all_ignored(value, ignored):
            missed = sorted(
                other
                for other in read
                if isinstance(other, str) and not dict.__contains__(mapping, other)
            )

            yield mapping, inner, near(name, missed)


def _mappings_in(value: object) -> Iterator[Document]:
    """The value itself when it is a mapping, and those in it when it is a
    list."""
    if type(value) is Document:
        yield value
    elif type(value) is DocumentList:
        for inner in value:
            yield from _mappings_in(inner)


def note_whole(value: object) -> None:
    """Note a value that a rule hands on as read, with everything in it. The
    rule can have put mappings of the document into a list of its own."""
    if type(value) is Document:
        value._log.append((value, EVERYTHING))
    elif isinstance(value, (list, tuple)):
        for inner in value:
            note_whole(inner)


def all_ignored(value: object, ignored: Collection[str]) -> bool:
    """Whether a value is a mapping, or a list of mappings, and `ignored`
    names each value in it."""
    mappings = value if isinstance(value, list) else [value]

    return bool(mappings) and all(
        isinstance(mapping, Document) and len(mapping) > 0 and all(
            below(mapping._shape, name) in ignored or all_ignored(inner, ignored)
            for name, inner in dict.items(mapping)
        )
        for mapping in mappings
    )


# --- places -------------------------------------------------------------------

_POSITION = re.compile(r"\[(\d*)\]")


def below(place: str, name: str) -> str:
    """The place of a name in the mapping at `place`, such as
    `address.street`."""
    return f"{place}.{name}" if place else name


@lru_cache(maxsize=4096)  # Records share their places.
def _ends(place: str) -> tuple[int, ...]:
    """Where a name in a place can end, the last position first: before each
    dot and each opening bracket, and at the end of the place."""
    ends = [
        end.start()
        for end in re.finditer(r"[.\[]|\Z", place)
    ]

    return tuple(reversed(ends))


@dataclass(frozen=True)
class SourceDocument:
    """The document of a source and the files that it was read from. `files`
    holds the file of each field, and `main` is the marker of a folder, or the
    one file. `conflicts` holds a file, a field and a message for each field
    that an earlier file has too."""

    fields: Document
    files: Mapping[str, str]
    main: str
    conflicts: tuple[tuple[str, str, str], ...] = ()

    def locate(self, place: str) -> tuple[str, str]:
        """The file that a place such as `managers[0].agency` is in, and the
        longest part of the place that the document has."""
        if place in self.files:
            return self.files[place], place

        end, names = _furthest(self.fields, place)

        return self.files[names[0]] if names else self.main, place[:end]

    def names_of(self, field: str) -> list[str]:
        """The names that lead to the field of a rule, which can lie in a
        mapping, as `contact.agency` does. A field of the record whose own name
        holds the dot comes first."""
        return [field] if field in self.files else field.split(".")

    def has(self, place: str) -> bool:
        """Whether the document has a field at a place, such as
        `sources[].url`. It has none at the entries of a list, as in
        `sources[]`, and none at a position, as in `sources[0].url`, unless
        that is the own name of a field."""
        if place in self.files:
            return True

        end, names = _furthest(self.fields, place)

        return (
            end == len(place)
            and place.endswith(names[-1])
            and ".".join(names).replace("[]", "") == place.replace("[]", "")
        )


def _furthest(
    value: object,
    place: str,
    start: int = 0,
    names: tuple[str, ...] = (),
) -> tuple[int, tuple[str, ...]]:
    """How far a place leads into a value: the length of the part that the
    value has, and the names in that part. `start` is the length of the part
    that led to the value, and `names` holds its names. A name can hold a dot,
    so several names of a mapping can fit. The one that leads furthest counts.
    `[]` stands for every element of a list."""
    furthest = start, names

    if isinstance(value, dict):
        begin = start + 1 if names else 0  # after the dot

        for end in _ends(place):
            name = place[begin:end]

            if end >= begin and dict.__contains__(value, name):
                furthest = max(furthest, _furthest(dict.__getitem__(value, name), place, end, (*names, name)))
    elif isinstance(value, list) and (step := _POSITION.match(place, start)):
        position = step[1]

        for inner in value[int(position):int(position) + 1] if position else value:
            furthest = max(furthest, _furthest(inner, place, step.end(), names))

            if furthest[0] == len(place):
                break

    return furthest
