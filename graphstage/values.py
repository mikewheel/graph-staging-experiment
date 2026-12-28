"""Property values: which Python values the graph can hold, and how they are
compared, printed, written as JSON and read back from the database.

| Python | Neo4j |
|---|---|
| `str`, `bool`, `int`, `float` | STRING, BOOLEAN, INTEGER, FLOAT |
| `date` | DATE |
| `datetime` without an offset | LOCAL DATETIME |
| `datetime` with a fixed offset | ZONED DATETIME |
| `time` | LOCAL TIME |
| a list of one of these types | LIST |
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from os.path import commonprefix

from .text import LONGEST, cut, is_unicode, shown, visible

Scalar = str | bool | int | float | date | datetime | time
Value = Scalar | list[Scalar]

LARGEST_OFFSET = timedelta(hours=18)  # of a datetime in Neo4j, in either direction
_NANOSECONDS = 1000  # in a microsecond, the smallest step of a Python time

"""
The classes of a zone that is a fixed offset, by module and name. The driver
takes its zones from pytz, which has one object for the zone UTC and for an
offset of zero.
"""
_FIXED_OFFSETS = {("datetime", "timezone"), ("pytz", "_FixedOffset"), ("pytz", "UTC")}


def type_name(value: object) -> str | None:
    """How messages name the type of a value, and None for a value that no
    property can hold. A datetime with an offset and one without are two
    types, as they are in the database."""
    if isinstance(value, datetime):
        return "local datetime" if value.tzinfo is None else "datetime"

    if type(value) in _NAMES:
        return _NAMES[type(value)]

    for kind, name in _NAMES.items():
        if isinstance(value, kind):
            return name

    return None


_NAMES = {str: "text", bool: "truth value", int: "whole number", float: "fraction", date: "date", time: "time"}


def value_problem(value: object) -> str | None:
    """Why a value cannot be a property, as the rest of a sentence that starts
    with what holds it, or None for a value that can."""
    if value is None:
        return "has no value; leave the field out"

    if isinstance(value, Mapping):
        return (
            "is a mapping, and a property holds one value or a list of values"
            if value
            else "is an empty mapping; leave the field out"
        )

    if not _is_list(value):
        return _scalar_problem(value)

    if not value:
        return "is an empty list; leave the field out"

    for element in value:
        if element is None:
            return "is a list that holds an empty value"

        if _is_list(element) or isinstance(element, Mapping):
            return f"is a list that holds {'a list' if _is_list(element) else 'a mapping'}"

        problem = _scalar_problem(element)

        if problem is not None:
            return f"is a list with a value that {problem}"

    types = sorted({
        str(type_name(element))
        for element in value
    })

    if len(types) > 1:
        advice = "; write each as a value of one type"

        if types == ["fraction", "whole number"]:
            advice = "; write the whole numbers with a decimal point, such as 2.0"
        elif "text" in types:
            advice = "; put quotes around each value that is to be text"

        return f"is a list of several types ({', '.join(types)}){advice}"

    return None


def _is_list(value: object) -> bool:
    """A tuple of another class has a meaning of its own, as a point and a
    duration of the database's driver do."""
    return isinstance(value, list) or type(value) is tuple


def _scalar_problem(value: object) -> str | None:
    kind = type_name(value)

    if kind is None:
        return f"is a value of the type {type(value).__name__} that no property holds"

    if kind == "text" and not is_unicode(value):
        return "holds half of a surrogate pair, which is no valid text"

    if kind == "whole number" and not -(2**63) <= value < 2**63:
        return f"is {shown(value)}, a whole number outside 64 bits"

    if kind == "fraction" and not math.isfinite(value):
        return f"is {value}, which is no finite number"

    if kind == "time" and value.tzinfo is not None:
        return "is a time with a zone; give a time without one"

    if kind == "datetime":
        return _offset_problem(value)

    return None


def _offset_problem(value: datetime) -> str | None:
    if type(value.tzinfo) is not timezone:
        return (
            f"is a datetime in the zone {shown(value.tzinfo)}, whose offset can depend on the "
            "machine's time zone database; give a fixed offset, such as timezone.utc"
        )

    offset = value.utcoffset()

    if abs(offset) > LARGEST_OFFSET or offset % timedelta(minutes=1):
        return f"is {value.isoformat()}; its offset has to be whole minutes, at most 18 hours either way"

    try:
        value.astimezone(timezone.utc)  # the form in which the driver sends it
    except OverflowError:
        return f"is {value.isoformat()}, which lies outside the years 1 to 9999 in UTC"

    return None


def clean(value: Value) -> Value:
    """The form in which a value is kept: a plain built-in type, a list for a
    tuple, and `0.0` for `-0.0`. Neo4j skips a write of one zero over the
    other, so only one of them is ever written. A value that `value_problem`
    refuses is still refused in this form."""
    if _is_list(value):
        return [
            clean(element)
            for element in value
        ]

    if isinstance(value, bool):
        return value

    if isinstance(value, float):
        return float(value) + 0.0

    if isinstance(value, int):
        return int(value)

    if isinstance(value, str):
        return str.__str__(value)

    if isinstance(value, datetime):
        return _clean_datetime(value)

    if isinstance(value, date):
        return date(value.year, value.month, value.day)

    if isinstance(value, time) and value.tzinfo is None:
        return time(value.hour, value.minute, value.second, value.microsecond)

    return value


def _clean_datetime(value: datetime) -> datetime:
    zone = value.tzinfo

    if zone is not None and type(zone) is not timezone:
        return value

    return datetime(
        value.year,
        value.month,
        value.day,
        value.hour,
        value.minute,
        value.second,
        value.microsecond,
        None if zone is None else timezone(value.utcoffset()),
    )


def same_value(a: object, b: object) -> bool:
    """Whether two values have one type and one value. Python takes `True`,
    `1` and `1.0` as equal, and two datetimes of one instant under different
    offsets. The database stores each as a value of its own."""
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(same_value, a, b))

    if type(a) is not type(b) or a != b:
        return False

    return not isinstance(a, datetime) or a.utcoffset() == b.utcoffset()


def same_props(a: Mapping[str, object], b: Mapping[str, object]) -> bool:
    """Whether two property maps hold the same names with the same values."""
    return a is b or a.keys() == b.keys() and all(
        same_value(a[name], b[name])
        for name in a
    )


# --- printed ------------------------------------------------------------------


def written(value: object) -> str:
    """A property value on one line, cut to a readable length. Text stands in
    quotes, so that `"12"`, `12` and `12.0` look different."""
    return cut(_written(value))


def written_apart(one: object, other: object) -> tuple[str, str]:
    """Two values that differ, as `written` gives them, with "nothing" for
    None. Two long ones that begin alike start shortly before their first
    difference."""
    texts = _written(one), _written(other)
    same = len(commonprefix(texts))

    if same > LONGEST // 2 and max(map(len, texts)) > LONGEST:
        texts = tuple(
            f"...{text[same - LONGEST // 4:]}"
            for text in texts
        )

    return cut(texts[0]), cut(texts[1])


def _written(value: object) -> str:
    if value is None:
        return "nothing"

    if isinstance(value, list):
        return f"[{', '.join(map(_written, value))}]"

    if isinstance(value, (str, bool)):
        return visible(json.dumps(value, ensure_ascii=False))

    return value.isoformat() if hasattr(value, "isoformat") else visible(repr(value))


# --- JSON ---------------------------------------------------------------------

_TAGS = {"$date": date, "$datetime": datetime, "$time": time}


def value_to_json(value: Value) -> object:
    """A value as a plan file holds it. A date or a time is an object with one
    tag, such as `{"$date": "1987-05-02"}`, since no other property value is an
    object."""
    if isinstance(value, (list, tuple)):
        return [
            value_to_json(element)
            for element in value
        ]

    if isinstance(value, datetime):
        return {"$datetime": value.isoformat()}

    if isinstance(value, date):
        return {"$date": value.isoformat()}

    if isinstance(value, time):
        return {"$time": value.isoformat()}

    return value


def value_from_json(value: object) -> object:
    """The value that `value_to_json` wrote. Raises ValueError for an object
    that it does not write. Whether the result can be a property is for
    `value_problem` to say."""
    if isinstance(value, list):
        return [
            value_from_json(element)
            for element in value
        ]

    if not isinstance(value, dict):
        return value

    if len(value) == 1:
        tag, text = next(iter(value.items()))

        if tag in _TAGS and isinstance(text, str):
            read = _TAGS[tag].fromisoformat(text)

            if value_to_json(read) == value:  # `fromisoformat` takes other spellings and drops digits
                return read

    raise ValueError(f"{shown(value)} is no property value")


# --- the database's driver ----------------------------------------------------


@dataclass(frozen=True)
class Unreadable:
    """A value from the database that graphstage never writes, such as a point,
    a duration, a datetime in a named zone or a time with nanoseconds. It
    equals no property value."""

    text: str

    def __repr__(self) -> str:
        return self.text


def value_from_driver(value: object) -> object:
    """A property value as the driver returns it, in the types of this module.
    The driver has classes of its own for dates and times.

    A value in a named zone is not asked for its offset. For a zone of
    `zoneinfo`, the driver's answer ends the Python process."""
    if isinstance(value, list):
        return [
            value_from_driver(element)
            for element in value
        ]

    if value is None or type(value) in (str, bool, int, float):
        return value

    if type(value).__module__ != "neo4j.time" or not hasattr(value, "to_native"):
        return Unreadable(shown(value))

    zone = getattr(value, "tzinfo", None)

    if zone is not None and (type(zone).__module__, type(zone).__name__) not in _FIXED_OFFSETS:
        return Unreadable(f"{value.replace(tzinfo=None).iso_format()}[{zone}]")

    native = None if getattr(value, "nanosecond", 0) % _NANOSECONDS else _native(value)

    return Unreadable(value.iso_format()) if native is None else native


def _native(value: object) -> date | datetime | time | None:
    """A date or a time of the driver as one of Python, and None for one that
    no property holds. The driver gives an offset as a zone class of another
    package, which becomes a `timezone` here."""
    try:
        native = value.to_native()
    except ValueError:  # a day of the year 0, which the database has and Python lacks
        return None

    if isinstance(native, datetime) and native.tzinfo is not None:
        native = native.replace(tzinfo=timezone(native.utcoffset()))

    return native if value_problem(native) is None else None
