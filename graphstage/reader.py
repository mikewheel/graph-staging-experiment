"""Reading a data file: its bytes in, plain Python values out.

A document is made of mappings, lists, text, whole numbers, fractions, truth
values, dates, times and nulls. Text without quotes is a value of another type
in one spelling of that type:

| Type | Without quotes |
|---|---|
| Truth value | `true`, `false` |
| Whole number | `0`, `42`, `-7` |
| Fraction | `2.4`, `-0.5`, `1.0e+20` |
| Null | `null`, `~`, or nothing at all |
| Date | `1987-05-02` |
| Local datetime | `2026-11-02T09:00:00`, also with a space for the `T` and up to six digits after the second |
| Datetime | The same with `Z` or `+02:00` at the end |
| Time | `09:30`, `09:30:00`, also with up to six digits after the second |

Two kinds of text are refused, with a message that says what to write. One is
another spelling that a reader of YAML takes for a value of these types, such
as `yes`, `0x1F`, `1_000` or `6:30`. The other has the shape of a date or a
time and is neither of them as written, such as `2026-11-02T09:00`, which lacks
its second, or `2026-02-30`. The rest is text, also the letters `y` and `n`,
which YAML 1.1 lists as truth values and most of its readers take for text.
Text in quotes is always text, and so is every text of a `.json` file.
"""

from __future__ import annotations

import json
import math
import re
from bisect import bisect_right
from calendar import monthrange
from collections.abc import Container
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import cached_property
from typing import NamedTuple

import yaml
from yaml.events import (
    AliasEvent,
    Event,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
    SequenceEndEvent,
    StreamEndEvent,
)

from .errors import DocumentError, GraphStageError
from .text import MERGE_CONFLICT, conflict_line, cut, is_unicode, visible
from .values import LARGEST_OFFSET, Scalar, type_name, value_problem

try:
    from yaml.cyaml import CParser
except ImportError:  # PyYAML was built without libyaml
    CParser = None

"""
How large a document may be: how deep its collections nest, and how many keys
and values it holds when each alias counts as a copy of what it names. A few
lines of aliases can stand for billions of values.
"""
MAX_LEVELS = 100
MAX_VALUES = 1_000_000

_TOO_DEEP = f"the document nests more than {MAX_LEVELS} levels deep"
_TOO_MANY = f"the document holds more than {MAX_VALUES:,} keys and values"


def read_document(data: bytes, suffix: str) -> object:
    """The document of a data file as plain `dict`, `list` and scalar values,
    and None for a file that holds nothing. `suffix` is the ending of the
    file's name, `.yaml`, `.yml` or `.json`, in any letter case.

    Raises DocumentError with every value that the file has to change, each
    with its line."""
    if isinstance(data, str):
        raise TypeError("read_document takes the bytes of a file, not its text")

    ending = suffix.lower()

    if ending not in (".yaml", ".yml", ".json"):
        raise ValueError(f"a data file ends in .yaml, .yml or .json, not in {suffix!r}")

    read, stray = (_JsonReading, _STRAY_IN_JSON) if ending == ".json" else (_YamlReading, _STRAY)
    text, problems = _without_stray_characters(_decoded(data), stray)
    reading = read(text)

    try:
        value = reading.document()
    except RecursionError:
        problems.append((None, "the document cannot be read, because the caller has used up Python's stack"))

    problems += reading.refused.problems

    if problems:
        line = conflict_line(text)

        if line is not None:  # every other problem can come from the two versions in one file
            raise DocumentError(((line, MERGE_CONFLICT),))

        problems.sort(key=lambda problem: problem[0] or 0)

        raise DocumentError(tuple(dict.fromkeys(problems)))

    return value


# --- the text of a file -------------------------------------------------------

_LINE_BREAK = re.compile(r"\r\n|\r|\n")

"""
Characters that an editor does not show. YAML forbids the control characters
and takes U+0085, U+2028 and U+2029 for line breaks, and U+FEFF is the byte
order mark. The `json` module finds the control characters of a JSON text.
"""
_STRAY = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")
_STRAY_IN_JSON = re.compile("\ufeff")


class _Refusals:
    """What is refused in a text: messages, each with the line of its place."""

    def __init__(self, text: str):
        self.text = text
        self.problems: list[tuple[int | None, str]] = []

    @cached_property
    def _line_starts(self) -> list[int]:
        return [
            0,
            *(
                match.end()
                for match in _LINE_BREAK.finditer(self.text)
            ),
        ]

    def line(self, position: int) -> int:
        """The line of a position, as an editor counts lines."""
        return bisect_right(self._line_starts, position)

    def column(self, position: int) -> int:
        return position - self._line_starts[self.line(position) - 1] + 1

    def add(self, position: int, message: str) -> None:
        self.problems.append((self.line(position), message))


def _decoded(data: bytes) -> str:
    """The text of a file, without a byte order mark at its start."""
    try:
        return bytes(data).decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError as exc:
        before = _Refusals(exc.object[: exc.start].decode("utf-8"))
        before.add(len(before.text), "the text is not valid UTF-8 from here on; save the file as UTF-8")

        raise DocumentError(tuple(before.problems)) from None


def _without_stray_characters(
    text: str,
    stray: re.Pattern[str],
) -> tuple[str, list[tuple[int | None, str]]]:
    """The text without the characters that have no place in it, and a problem
    for each of them."""
    refused = _Refusals(text)

    for match in stray.finditer(text):
        code = f"{ord(match[0]):04X}"
        refused.add(
            match.start(),
            f"the invisible character U+{code} stands here; delete it, or write it as \\u{code} in double quotes",
        )

    return (stray.sub("", text) if refused.problems else text, refused.problems)


_LONGEST = 60  # characters of a text of the file in a message


def _shown(text: str) -> str:
    """A text of the file as a message prints it."""
    return visible(cut(text, _LONGEST))


def _quoted(text: str) -> str:
    """A text of the file in double quotes, as YAML and JSON write it."""
    return visible(json.dumps(cut(text, _LONGEST), ensure_ascii=False))


# --- text without quotes ------------------------------------------------------


class _Refused(Exception):
    """Why a text without quotes is refused."""


_WORDS = {"true": True, "false": False, "null": None, "~": None, "": None}

"""
The other words that YAML takes for one of those, with the versions that do
and the value.
"""
_OTHER_WORDS = {
    spelling: [
        (version, value)
        for version in versions
    ]
    for word, value, versions in (
        ("true", True, ("1.1", "1.2")),
        ("false", False, ("1.1", "1.2")),
        ("null", None, ("1.1", "1.2")),
        ("yes", True, ("1.1",)),
        ("no", False, ("1.1",)),
        ("on", True, ("1.1",)),
        ("off", False, ("1.1",)),
    )
    for spelling in (word, word.capitalize(), word.upper())
    if spelling not in _WORDS
}

_NUMBER_STARTS = frozenset("+-.0123456789")

_WHOLE = re.compile(r"0|-?[1-9][0-9]*")
_FRACTION = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]+(?:e[-+][0-9]+)?")

"""
Every text that a reader of YAML takes for a number: under YAML 1.1, which has
numbers in base 60, and under the core schema of YAML 1.2.
"""
_NUMBER_1_1 = re.compile(
    r"""
      [-+]?0b[01_]+
    | [-+]?0x[0-9a-fA-F_]+
    | [-+]?0[0-7_]+
    | [-+]?(?:0|[1-9][0-9_]*)
    | [-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+
    | [-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*
    | [-+]?[0-9][0-9_]*\.[0-9_]*(?:[eE][-+][0-9]+)?
    | \.[0-9][0-9_]*(?:[eE][-+][0-9]+)?
    | [-+]?\.(?:inf|Inf|INF)
    | \.(?:nan|NaN|NAN)
    """,
    re.VERBOSE,
)
_NUMBER_1_2 = re.compile(
    r"""
      0o[0-7]+
    | 0x[0-9a-fA-F]+
    | [-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?
    | [-+]?\.(?:inf|Inf|INF)
    | \.(?:nan|NaN|NAN)
    """,
    re.VERBOSE,
)


def _plain(text: str) -> Scalar | None:
    """The value of a text that stands without quotes. Raises _Refused for one
    that some reader of YAML takes for another value than text, and that is
    not in the one spelling of its type."""
    if text in _WORDS:
        return _WORDS[text]

    if text[0] not in _NUMBER_STARTS:
        if text in _OTHER_WORDS:
            raise _Refused(_advice(text, _OTHER_WORDS[text]))

        return text

    if _WHOLE.fullmatch(text):
        return _whole(text)

    if _FRACTION.fullmatch(text):
        return _fraction(text)

    moment = _moment(text)

    if moment is not None:
        return moment.value(text)

    readings = [
        (version, read(text))
        for version, number, read in (("1.1", _NUMBER_1_1, _yaml_1_1), ("1.2", _NUMBER_1_2, _yaml_1_2))
        if number.fullmatch(text)
    ]

    if readings:
        raise _Refused(_advice(text, readings))

    return text


def _whole(text: str) -> int:
    # 64 bits hold no number of more than 20 characters, and Python reads none of more than 4,300.
    value = int(text) if len(text) <= 20 else None

    if value is None or value_problem(value) is not None:
        raise _Refused(f"{_shown(text)} is a whole number outside 64 bits; write {_quoted(text)} for the text")

    return value


def _fraction(text: str) -> float:
    value = float(text)

    if not math.isfinite(value):
        raise _Refused(f"{_shown(text)} is too large for a fraction; write {_quoted(text)} for the text")

    return value + 0.0  # this makes 0.0 of -0.0


def _yaml_1_1(text: str) -> object:
    """What YAML 1.1 makes of a number, as PyYAML's own reader has it. That
    reader raises for `0x_`, which has no digit, and for a number too long for
    it or for Python."""
    try:
        return yaml.safe_load(text)
    except (ValueError, OverflowError, yaml.YAMLError):
        return math.nan


def _yaml_1_2(text: str) -> object:
    if text[:2] in ("0o", "0x"):
        return int(text[2:], 8 if text[1] == "o" else 16)

    for read in (int, float):
        try:
            return read(text)
        except ValueError:
            continue

    return math.nan  # `.inf` and `.nan`


def _advice(text: str, readings: list[tuple[str, object]]) -> str:
    """What each version of YAML makes of a text, and the ways to write it."""
    versions: dict[str, list[str]] = {}

    for version, value in readings:
        if value is None or value_problem(value) is None:
            versions.setdefault(_spelled(value), []).append(version)

    if not versions:
        return f"{_shown(text)} reads as a number that no property holds; write {_quoted(text)} for the text"

    reading = " and ".join(
        f"as {spelling} in YAML {' and '.join(those)}"
        for spelling, those in versions.items()
    )

    return (
        f"{_shown(text)} reads {reading}; write {' or '.join(versions)} for that, "
        f"or {_quoted(text)} for the text"
    )


def _spelled(value: Scalar | None) -> str:
    """The spelling of a null, a truth value or a number that `_plain` takes."""
    if isinstance(value, float):
        text = repr(value)

        return text if "." in text else text.replace("e", ".0e")

    return json.dumps(value)


# --- dates and times ----------------------------------------------------------

"""
Everything that has the shape of a date or a time, in its one spelling or in
another.
"""
_CLOCK = r"([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]*))?)?"
_OFFSET = r"[ \t]*([Zz]|[-+][0-9]{1,2}(?::?[0-9]{2})?)"
_DATED = re.compile(
    rf"([0-9]{{4}})-([0-9]{{1,2}})-([0-9]{{1,2}})(?:(?:[Tt]|[ \t]+){_CLOCK}(?:{_OFFSET})?)?"
)
_TIMED = re.compile(_CLOCK)


class _Moment(NamedTuple):
    """The pieces of a date, a datetime or a time as a text gives them, and
    None for those that it lacks."""

    year: str | None
    month: str | None
    day: str | None
    hour: str | None
    minute: str | None
    second: str | None
    part: str | None  # of a second
    offset: str | None

    def value(self, text: str) -> date | datetime | time:
        kind = "time" if self.year is None else "date" if self.hour is None else "datetime"
        fault = self.fault()

        if fault is not None:
            raise _Refused(
                f"{_shown(text)} has the shape of a {kind}, and {fault}; correct it, "
                f"or write {_quoted(text)} for the text"
            )

        spelled = self.spelled()

        if text not in (spelled, spelled.replace("T", " ")):
            raise _Refused(
                f"{_shown(text)} {self.reading(text, kind)}; write {spelled} for the {kind}, "
                f"or {_quoted(text)} for the text"
            )

        if self.hour is None:
            return self.calendar_day()

        clock = time(
            int(self.hour),
            int(self.minute),
            int(self.second or 0),
            int((self.part or "").ljust(6, "0")),
        )

        if self.year is None:
            return clock

        offset = None if self.offset is None else timezone(self.offset_size())
        moment = datetime.combine(self.calendar_day(), clock, offset)

        if value_problem(moment) is not None:
            raise _Refused(
                f"{_shown(text)} lies outside the years 1 to 9999 in UTC, so no property holds it; "
                f"write {_quoted(text)} for the text"
            )

        return moment

    def calendar_day(self) -> date:
        return date(int(self.year), int(self.month), int(self.day))

    def fault(self) -> str | None:
        """Why there is no such date or time, as a clause."""
        if self.year is not None:
            if int(self.year) == 0:
                return "there is no year 0000"

            if not 1 <= int(self.month) <= 12:
                return f"there is no month {self.month}"

            if not 1 <= int(self.day) <= monthrange(int(self.year), int(self.month))[1]:
                return f"{self.year}-{self.month:0>2} has no day {self.day}"

        for name, digits, last in (("hour", self.hour, 23), ("minute", self.minute, 59), ("second", self.second, 59)):
            if digits is not None and int(digits) > last:
                return f"its {name} is above {last}"

        if self.offset is not None:
            if int(self.offset_digits()[1]) > 59:
                return "the minutes of its offset are above 59"

            if abs(self.offset_size()) > LARGEST_OFFSET:
                return "its offset is above 18:00"

        return None

    def offset_digits(self) -> tuple[str, str]:
        """The hours and the minutes of an offset, two digits each."""
        digits = self.offset[1:].replace(":", "")
        hours = digits[:2] if len(digits) != 3 else digits[:1]

        return hours.zfill(2), digits[len(hours) :].zfill(2)

    def offset_size(self) -> timedelta:
        hours, minutes = map(int, self.offset_digits())
        size = timedelta(hours=hours, minutes=minutes)

        return -size if self.offset[0] == "-" else size

    def spelled(self) -> str:
        """The one spelling: two digits for each number, a second in every
        datetime, and at most six digits after it."""
        dated = "" if self.year is None else f"{self.year}-{self.month:0>2}-{self.day:0>2}"

        if self.hour is None:
            return dated

        clock = f"{self.hour:0>2}:{self.minute}"

        if dated or self.second is not None:
            clock += f":{self.second or '00'}"

        if self.part:
            clock += f".{self.part[:6]}"

        if self.offset is not None:
            clock += "Z" if self.offset in "Zz" else f"{self.offset[0]}{':'.join(self.offset_digits())}"

        return f"{dated}T{clock}" if dated else clock

    def reading(self, text: str, kind: str) -> str:
        """What is wrong with another spelling, as the predicate of the text."""
        if len(self.part or "") > 6:
            return "has more than six digits after the second"

        if _NUMBER_1_1.fullmatch(text):
            return f"reads as {_spelled(_yaml_1_1(text))} in YAML 1.1"

        return f"has the shape of a {kind}"


def _moment(text: str) -> _Moment | None:
    dated = _DATED.fullmatch(text)

    if dated is not None:
        return _Moment(*dated.groups())

    timed = _TIMED.fullmatch(text)

    return None if timed is None else _Moment(None, None, None, *timed.groups(), None)


# --- YAML ---------------------------------------------------------------------

_CORE = "tag:yaml.org,2002:"
_MAPPING_TAGS = (None, f"{_CORE}map")
_LIST_TAGS = (None, f"{_CORE}seq")
_TEXT_TAG = f"{_CORE}str"

"""
The tags of the other scalars, with the type that the value must have
(`values.type_name`), and what messages call it.
"""
_SCALAR_TAGS = {
    f"{_CORE}bool": ("truth value", "true or false"),
    f"{_CORE}int": ("whole number", "a whole number such as 42"),
    f"{_CORE}float": ("fraction", "a fraction such as 2.0"),
    f"{_CORE}null": (None, "null"),
}

_COMMENT = re.compile(r"[ \t]+#")

"""
What to do about an error of libyaml, by a piece of its message, which says
first what libyaml was reading. `{char}` is the character at the error and
`{line}` the line on which that piece of YAML starts.
"""
_ADVICE = {
    "mapping values are not allowed": (
        'put quotes around a text that holds ": ", write a space behind each colon, '
        "and start the fields of one mapping in one column"
    ),
    "tab character": "indent with spaces",
    "cannot start any token": "put quotes around a text that starts with {char}",
    "expected node content": "put quotes around a text that starts with {char}",
    "alphabetic or numeric character": "put quotes around a text that starts with & or *",
    "tag handle": "put quotes around a text that starts with !",
    "comment or line break": "put quotes around a text that starts with > or |",
    "mapping keys are not allowed": "put quotes around a text that starts with ?",
    "block sequence entries": "start a list on the line below its field, or put quotes around a text that starts with -",
    "end of stream": "close the quote that opens here",
    "unknown escape character": "write a backslash twice inside double quotes, or use single quotes",
    "Unicode character escape": "write the character itself in place of the escape",
    "expected ',' or": "close the bracket that opens on line {line}",
    "expected '-' indicator": "start the entries of one list in one column",
    "expected ':'": "write a field as its name, a colon, a space and its value",
    "expected key": (
        "start the fields of one mapping, and the entries of one list, in one column, "
        "and let nothing but a comment follow a closing quote"
    ),
    "document start": (
        "start all fields in one column and write a space behind each colon; a data file holds one document"
    ),
    "YAML document": "leave out the line that starts with %",
    "directive": "leave out the line that starts with %",
    "a tag": "put quotes around a text that starts with !",
}


class _Stop(Exception):
    """The rest of the file is not read. The reason is among the findings."""


@dataclass
class _Anchored:
    """A value that an alias can name."""

    value: object = None
    size: int = 0  # its keys and values, itself included
    levels: int = 0  # how deep the collections in it nest, itself included
    complete: bool = False


class _YamlReading:
    """One pass over a YAML text. libyaml gives the text as events, such as
    the start of a mapping or a scalar, and each method takes the event that
    its value starts with. The pass goes on after a value that it refuses."""

    def __init__(self, text: str):
        if CParser is None:
            raise GraphStageError(
                "this installation of PyYAML lacks libyaml, which graphstage reads YAML with; "
                "install PyYAML from one of its wheels: "
                "pip install --force-reinstall --only-binary PyYAML PyYAML"
            )

        self.text = text
        self.refused = _Refusals(text)
        self._next = CParser(text).get_event
        self._has_comments = "#" in text
        self._anchors: dict[str, _Anchored] = {}
        self._size = 0  # keys and values so far
        self._level = 0  # how many collections are open
        self._deepest = 0  # the largest level since the last anchor

    def document(self) -> object:
        try:
            self._next()  # the start of the stream
            event = self._next()

            if type(event) is StreamEndEvent:
                return None

            value = self._value(self._next())
            self._next()  # the end of the document
            event = self._next()

            if type(event) is not StreamEndEvent:
                self._refuse(event, "a second document starts here; a data file holds one document")

            return value
        except _Stop:
            return None
        except yaml.YAMLError as exc:
            self.refused.add(*self._syntax_error(exc))

            return None
        except UnicodeDecodeError:  # PyYAML reads the escapes of a tag, and gives no place for this error
            message = "a tag holds escapes with % that are no valid UTF-8; leave the tag out"
            self.refused.problems.append((None, message))

            return None

    def _refuse(self, event: Event, message: str) -> None:
        self.refused.add(event.start_mark.index, message)

    def _value(self, event: Event) -> object:
        if type(event) is AliasEvent:
            return self._alias(event)

        if event.anchor is not None:
            return self._anchor(event)

        return self._content(event)

    def _content(self, event: Event) -> object:
        self._count(event, 1)

        if type(event) is ScalarEvent:
            return self._scalar(event)

        self._level += 1
        self._reach(event, self._level)
        read = self._mapping if type(event) is MappingStartEvent else self._list
        value = read(event)
        self._level -= 1

        return value

    # --- the size of the document ---

    def _count(self, event: Event, size: int) -> None:
        self._size += size

        if self._size > MAX_VALUES:
            self._refuse(event, f"{_TOO_MANY}, counting each alias as a copy of what it names")

            raise _Stop

    def _reach(self, event: Event, level: int) -> None:
        self._deepest = max(self._deepest, level)

        if level > MAX_LEVELS:
            self._refuse(event, _TOO_DEEP)

            raise _Stop

    # --- anchors and aliases ---

    def _anchor(self, event: Event) -> object:
        if event.anchor in self._anchors:
            self._refuse(event, f"the anchor &{event.anchor} is given twice; give each anchor a name of its own")

        held = self._anchors[event.anchor] = _Anchored()
        size, deepest = self._size, self._deepest
        self._deepest = self._level
        held.value = self._content(event)
        held.size = self._size - size
        held.levels = self._deepest - self._level
        held.complete = True
        self._deepest = max(deepest, self._deepest)

        return held.value

    def _alias(self, event: AliasEvent) -> object:
        held = self._anchors.get(event.anchor)

        if held is None:
            self._refuse(
                event,
                f"the alias *{event.anchor} names no anchor above it; "
                "put quotes around a text that starts with *",
            )

            return None

        if not held.complete:
            self._refuse(event, f"the alias *{event.anchor} stands inside the value that it names")

            return None

        self._count(event, held.size)
        self._reach(event, self._level + held.levels)

        return held.value

    # --- collections ---

    def _list(self, start: Event) -> list:
        self._check_tag(start, _LIST_TAGS)
        values = []

        while type(event := self._next()) is not SequenceEndEvent:
            values.append(self._value(event))

        return values

    def _mapping(self, start: Event) -> dict:
        self._check_tag(start, _MAPPING_TAGS)
        fields: dict[str, object] = {}
        positions: dict[str, int] = {}
        merged: dict[str, object] | None = None

        while type(event := self._next()) is not MappingEndEvent:
            if _is_merge_key(event):
                if merged is not None:
                    self._refuse(event, "<< stands twice in one mapping; write one with a list, such as <<: [*a, *b]")

                self._value(event)
                merged = self._merged(self._next())
                continue

            name = self._name(event)
            value = self._value(self._next())

            if name is None:
                continue

            if name in fields:
                self._refuse(event, _given_twice(name, self.refused.line(positions[name])))

            fields[name] = value
            positions[name] = event.start_mark.index

        return {**merged, **fields} if merged else fields

    def _name(self, event: Event) -> str | None:
        """The name of a field, or None for a key that is refused."""
        if type(event) is ScalarEvent and event.style == "" and event.tag is None and event.anchor is None:
            self._count(event, 1)
            name = _name_or_none(event.value)

            if name is None:
                self._refuse(
                    event,
                    f"a field name is text, and {_shown(event.value)} without quotes is not; "
                    f"write {_quoted(event.value)}"
                    if event.value
                    else "a field name is missing before the colon",
                )
            else:
                self._check_comment(event)

            return name

        before = len(self.refused.problems)
        name = self._value(event)

        if isinstance(name, str):
            return name

        if len(self.refused.problems) == before:
            self._refuse(event, "a field name has to be text; put quotes around a text that starts with { or [")

        return None

    def _merged(self, event: Event) -> dict:
        """The fields that a merge key brings: those of a mapping, or of a list
        of mappings where the first that has a field gives its value."""
        before = len(self.refused.problems)
        value = self._value(event)
        sources = value if isinstance(value, list) else [value]
        fields: dict[str, object] = {}

        if all(
            isinstance(source, dict)
            for source in sources
        ):
            for source in reversed(sources):
                fields.update(source)
        elif len(self.refused.problems) == before:
            self._refuse(event, '<< takes a mapping or a list of mappings; write "<<" for a field of that name')

        return fields

    # --- scalars ---

    def _scalar(self, event: ScalarEvent) -> Scalar | None:
        if event.tag is not None and event.tag != _TEXT_TAG:
            return self._tagged(event)

        if event.style != "":
            return event.value

        value = event.value

        if event.tag is None:
            try:
                value = _plain(value)
            except _Refused as exc:
                self._refuse(event, str(exc))

                return None

        if isinstance(value, str) or event.value == "":
            self._check_comment(event)

        return value

    def _tagged(self, event: ScalarEvent) -> Scalar | None:
        """A value with one of the tags `!!int`, `!!float`, `!!bool` and
        `!!null`. It has to be written as that type is without the tag."""
        if not self._check_tag(event, _SCALAR_TAGS):
            return None

        kind, example = _SCALAR_TAGS[event.tag]

        try:
            value = _plain(event.value)

            if type_name(value) == kind:
                return value
        except _Refused:
            pass

        self._refuse(event, f"the tag {_tag_name(event.tag)} takes {example}, not {_quoted(event.value)}")

        return None

    def _check_tag(self, event: Event, allowed: Container[str | None]) -> bool:
        if event.tag in allowed:
            return True

        self._refuse(
            event,
            f"the tag {_tag_name(event.tag)} is not read here; leave it out, "
            "or put quotes around a text that starts with !",
        )

        return False

    def _check_comment(self, event: ScalarEvent) -> None:
        """Refuse a comment after a text without quotes, or in the place of a
        value. ` #` starts one, and YAML drops the rest of the line."""
        if self._has_comments and _COMMENT.match(self.text, event.end_mark.index):
            self._refuse(
                event,
                f"the text {_quoted(event.value)} ends where a comment starts; put quotes around the whole "
                "value if the # belongs to it, or move the comment to a line of its own"
                if event.value
                else "there is no value here, because # starts a comment; put quotes around a text that starts "
                "with #, or leave the value out",
            )

    # --- errors of libyaml ---

    def _syntax_error(self, exc: yaml.YAMLError) -> tuple[int, str]:
        problem = exc.problem
        position = exc.problem_mark.index
        start = position if exc.context_mark is None else exc.context_mark.index

        if "nesting depth" in problem:  # libyaml has a limit of its own, and scans ahead of the events
            return position, _TOO_DEEP

        if "end of stream" in problem:
            position = start  # a quote that is never closed is noticed at the end of the file

        char = self.text[position : position + 1]
        advice = next(
            (
                advice
                for piece, advice in _ADVICE.items()
                if piece in f"{exc.context}: {problem}"
            ),
            None,
        )

        if char == "\t":
            advice = _ADVICE["tab character"]
        elif char == "" and "node content" in problem:
            advice = "close the bracket that is open at the end of the file"

        if advice is not None and "close the bracket" in advice and self._has_comments:
            advice += ", and put quotes around a text that holds a #, which starts a comment"

        message = f"not valid YAML at column {self.refused.column(position)}: {problem}"

        if advice is not None:
            message += f"; {advice.format(char=_shown(char), line=self.refused.line(start))}"

        return position, message


def _given_twice(name: str, line: int) -> str:
    return f"the field {_quoted(name)} is given twice in one mapping; the first is on line {line}"


def _is_merge_key(event: Event) -> bool:
    return type(event) is ScalarEvent and event.value == "<<" and event.style == "" and event.tag is None


def _name_or_none(text: str) -> str | None:
    try:
        name = _plain(text)
    except _Refused:
        return None

    return name if isinstance(name, str) else None


def _tag_name(tag: str) -> str:
    """A tag as a file spells it, such as `!!int`."""
    return _shown(f"!!{tag.removeprefix(_CORE)}" if tag.startswith(_CORE) else tag)


# --- JSON ---------------------------------------------------------------------

"""
A piece of a JSON text: a string, a bracket, a colon, a comma, or a run of
other characters, which is a number or a word.
"""
_JSON_PIECE = re.compile(r'"(?:[^"\\]++|\\.)*+"?|[\[\]{}:,]|[^\s"\[\]{}:,]+', re.DOTALL)
_JSON_WORDS = ("true", "false", "null")
_JSON_FRACTION = re.compile("[.eENI]")  # `NaN` and `Infinity` too, which the `json` module reads


class _JsonReading:
    """One JSON text. The `json` module reads it, and a pass over its pieces
    finds what that module lets through: a name given twice, a number that no
    property holds and half of a surrogate pair. The results are as those of
    `_YamlReading`."""

    def __init__(self, text: str):
        self.text = text
        self.refused = _Refusals(text)

    def document(self) -> object:
        if not self.text.strip(" \t\r\n"):
            return None

        try:
            self._check_pieces()
            value = json.loads(self.text, parse_int=_json_whole, parse_float=_json_fraction)
        except _Stop:
            return None
        except json.JSONDecodeError as exc:
            # What the pass over the pieces found says nothing about a text that is no JSON.
            self.refused.problems.clear()
            reason = exc.msg.removesuffix(" at").removesuffix(" starting")
            self.refused.add(exc.pos, f"not valid JSON at column {self.refused.column(exc.pos)}: {reason}")

            return None

        return value

    def _check_pieces(self) -> None:
        size = 0
        previous = ""
        names: list[dict[str, int] | None] = []  # of each open object, and None for an open list

        for piece in _JSON_PIECE.finditer(self.text):
            text = piece[0]

            if text in "]}":
                if names:
                    names.pop()
            elif text not in ":,":
                size += 1

                if text in "[{":
                    names.append({} if text == "{" else None)
                elif text[0] == '"':
                    string = self._string(piece)

                    if names and names[-1] is not None and previous in "{,":
                        self._name(piece.start(), string, names[-1])
                elif text not in _JSON_WORDS:
                    self._number(piece)

            if len(names) > MAX_LEVELS or size > MAX_VALUES:
                self.refused.add(piece.start(), _TOO_DEEP if len(names) > MAX_LEVELS else _TOO_MANY)

                raise _Stop

            previous = text

    def _string(self, piece: re.Match[str]) -> str:
        text = piece[0][1:-1]

        if "\\" in text:
            try:
                text = json.loads(piece[0])
            except json.JSONDecodeError:
                return text

            if not is_unicode(text):
                self.refused.add(
                    piece.start(),
                    f"the text {_quoted(text)} holds half of a surrogate pair, which is no character",
                )

        return text

    def _name(
        self,
        position: int,
        name: str,
        names: dict[str, int],
    ) -> None:
        if name in names:
            self.refused.add(position, _given_twice(name, self.refused.line(names[name])))

        names[name] = position

    def _number(self, piece: re.Match[str]) -> None:
        text = piece[0]

        try:
            value = float(text) if _JSON_FRACTION.search(text) else _json_whole(text)
        except ValueError:  # a word that is no JSON, which the `json` module reports
            return

        if value is None or value_problem(value) is not None:
            self.refused.add(
                piece.start(),
                f"{_shown(text)} is a number that no property holds; write {_quoted(text)} for the text",
            )


def _json_whole(text: str) -> int | None:
    """A whole number, and None for one far outside 64 bits. Python reads none
    of more than 4,300 digits."""
    return int(text) if len(text) <= 20 else None


def _json_fraction(text: str) -> float:
    return float(text) + 0.0  # this makes 0.0 of -0.0
