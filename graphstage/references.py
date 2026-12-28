"""References from one source to other records.

A `Statement` is one reference. `statements_of` gives those of an `EdgeRule`,
and `node.refer` makes one for each call. The checks of a key, of a
relationship type and of the properties of a relationship serve both.

A reference holds the key or the path of the other record. Which record that
is depends on all others of the commit, and `Records` in `sources.py` finds it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time

from .document import below, is_nested
from .manifest import PLAIN_NAME, EdgeRule, field_problem, is_plain_name, property_problem
from .model import RESERVED_PROPS, frozen_props
from .rules import Gate, Rules
from .text import close_to, is_unicode, near
from .values import Value, type_name, value_problem

LONGEST_KEY = 4000  # bytes of a key in UTF-8
ABSENT = object()  # stands for the value of a field that a mapping lacks

"""
The types of the values that a data file holds. The reader returns none that a
property cannot hold.
"""
SCALARS = frozenset({str, bool, int, float, date, datetime, time})


@dataclass(frozen=True, slots=True)
class Statement:
    """One reference of a source to another record.

    The relationship starts at the source, and at the other node when
    `incoming` is true. `giver` says what gave it: "EdgeRule", "ParentEdge",
    "node.refer", or "" for a field without a rule."""

    type: str
    other: str  # the key or the path of the other record
    incoming: bool
    on_missing: str  # "fail" or "defer"
    gate: Gate | None
    props: Mapping[str, Value]
    file: str  # name of the file inside the source, "" for the source itself
    place: str  # such as managers[0]
    rule: str  # the line of a manifest, or the name of a declared rule
    giver: str

    def edge(self, own: str, other: str) -> tuple[str, str, str]:
        """The relationship between the node of the source and the other one,
        as start, type and end."""
        return (other, self.type, own) if self.incoming else (own, self.type, other)


@dataclass(frozen=True, slots=True)
class PathReference:
    """A text of the default projection that has the ending of a data file. It
    refers to the source with this path, and is plain text when there is
    none."""

    type: str
    path: str
    file: str
    place: str


# --- what can be a key, a type and a property ---------------------------------

_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f]")


def key_problem(value: object) -> str | None:
    """Why a value cannot be the key of a node, or a reference to one, as the
    rest of a sentence that starts with what holds it. None for one that can.

    The messages here leave the value out. A rule that reads the wrong field
    meets another value in each record, and that is one mistake."""
    kind = type_name(value)

    if value is None:
        return "has no value"

    if kind == "whole number":
        return None

    if kind != "text":
        advice = "" if kind is None else "; put it in quotes"

        return f"is {kind_of(value)}, and a key is text or a whole number{advice}"

    if not value.strip():
        return "is empty text"

    if value != value.strip():
        return "has white space at an end, and a key has none there"

    if _CONTROL.search(value) or not is_unicode(value):
        return "holds a control character or half of a surrogate pair, and a key holds neither"

    if len(value.encode("utf-8")) > LONGEST_KEY:
        return f"is longer than {LONGEST_KEY:,} bytes, the most that a key has"

    if not unicodedata.is_normalized("NFC", value):
        return (
            "holds a letter and its accent as two characters, and a key has the Unicode form NFC, in which they "
            "are one; type the letter again"
        )

    return None


def key_text(value: str | int) -> str:
    """The key that a value gives: a text as it is, a whole number as its
    digits."""
    return str.__str__(value) if isinstance(value, str) else str(int(value))


def type_problem(
    value: object,
    rules: Rules,
) -> tuple[str, str] | None:
    """What is wrong with a relationship type that comes from the data, as a
    code and a message, or None."""
    if not is_plain_name(value):
        return "BAD_VALUE", f"cannot be a relationship type, which is {PLAIN_NAME}"

    allowed = rules.relationship_types

    if allowed is None or value in allowed:
        return None

    return "UNLISTED_TYPE", f"is the type {value}, which relationship_types leaves out{close_to(value, allowed)}"


def props_problems(
    props: Mapping[str, object],
) -> Iterator[tuple[str, str, str]]:
    """What is wrong with the properties of a relationship: the name, a code
    and a message for each."""
    for name, value in props.items():
        problem = property_problem(name)

        if problem is not None:
            yield name, code_of_name(name), problem

            continue

        problem = value_problem(value)

        if problem is not None:
            yield name, "BAD_VALUE", problem


def code_of_name(name: object) -> str:
    """The code for a name that `property_problem` refuses."""
    return "RESERVED_NAME" if isinstance(name, str) and name in RESERVED_PROPS else "BAD_VALUE"


def kind_of(value: object) -> str:
    """The kind of a value in a message, such as "a date" or "a list"."""
    if isinstance(value, (Mapping, list, tuple)):
        return "a mapping" if isinstance(value, Mapping) else "a list"

    kind = type_name(value)

    if kind is None:
        return f"a value of the type {type(value).__name__}"

    return kind if kind == "text" else f"a {kind}"


# --- the references of an EdgeRule --------------------------------------------


def fields_of_an_entry(rule: EdgeRule) -> list[str]:
    """The fields that a rule reads in each entry. Empty for a rule without
    `key_from`, which reads keys."""
    names = [rule.key_from, rule.type_from, *(field for _, field in rule.props_from)]

    return [
        name
        for name in names
        if name is not None
    ]


def has_in_an_entry(value: object, field: str) -> bool:
    """Whether an entry of a list, or the one mapping, has a field."""
    return any(
        isinstance(element, dict) and dict.__contains__(element, field)
        for element in (value if isinstance(value, list) else (value,))
    )


def how_to_write(field: str, value: dict | list) -> str:
    """What to write in place of a mapping, or of a list that holds mappings or
    lists, in a field of an entry. No property of a relationship can hold
    it."""
    names = (
        name
        for name in _names_for(field, value)
        if name != field and field_problem(name) is None
    )
    first = next(names, None)
    example = "" if first is None else f", such as {first}"

    return f"write each value in it as a field of the entry{example}, and name that field in props_from"


def _names_for(name: str, value: object) -> Iterator[str]:
    """A name for each value in a mapping or a list, at any depth, such as
    `since_year` for the `year` in `since`."""
    if isinstance(value, dict):
        for inner, content in dict.items(value):
            yield from _names_for(f"{name}_{inner}", content)
    elif is_nested(value):
        for content in value:
            yield from _names_for(name, content)
    else:
        yield name


def statements_of(
    rule: EdgeRule,
    name: str,
    file: str,
    value: object,
    rules: Rules,
) -> Iterator[Statement | tuple[str, ...]]:
    """What a rule gives for the value of its field: a statement for each
    reference or entry, and a code, a place and a message for each problem,
    with a group after a message that shows what the entry holds. `name` is
    that of the rule, and `file` the one that holds the field.

    Two entries of one field that give one relationship are a problem. Joined,
    the properties of both would be those of one relationship, and the graph
    would hold one where the file states two."""
    gate = rules.gates.get(rule.target)
    given: dict[tuple[str, str], str] = {}  # from a type and a reference to the place of the first

    if isinstance(value, list) and not value:
        yield "BAD_REFERENCE", rule.field, "is an empty list; leave the field out"

    for position, (place, element) in enumerate(_elements(rule.field, value), start=1):
        problems = list(_problems_of(rule, element, rules))

        if problems:
            yield from (
                (code, below(place, field) if field else place, *said)
                for code, field, *said in problems
            )

            continue

        other, type_, props = element, rule.type, {}

        if rule.key_from is not None:
            other = dict.get(element, rule.key_from)
            type_ = rule.type or dict.get(element, rule.type_from)
            props = {
                prop: dict.get(element, field)
                for prop, field in rule.props_from
                if dict.__contains__(element, field)
            }

        if rule.position_as is not None:
            props[rule.position_as] = position

        first = given.setdefault((type_, key_text(other)), place)

        if first != place:
            advice = "write it once" if rule.key_from is None else _ONE_ENTRY
            advice = advice if rule.position_as is None else _ONE_POSITION

            yield "EDGE_CONFLICT", place, f"gives the relationship that {first} gives; {advice}"

            continue

        yield Statement(
            type=type_,
            other=key_text(other),
            incoming=rule.incoming,
            on_missing=rule.on_missing,
            gate=gate,
            props=frozen_props(props),
            file=file,
            place=place,
            rule=name,
            giver="EdgeRule",
        )


_ONE_ENTRY = (
    "write one entry, give each a type of its own with type_from, or a record of its own that lies between the "
    "two nodes"
)
_ONE_POSITION = (
    "a relationship holds one position, so write it once, or give each position a record of its own that lies "
    "between the two nodes"
)


def _elements(field: str, value: object) -> Iterator[tuple[str, object]]:
    """The elements of a list with their places, and any other value as a list
    of one."""
    if not isinstance(value, list):
        yield field, value

        return

    for position, element in enumerate(value):
        yield f"{field}[{position}]", element


def _is_no_entry(rule: EdgeRule, value: dict) -> bool:
    """Whether a mapping is empty or holds entries by their keys: it has none
    of the fields that the rule reads, and other mappings alone."""
    fields = {rule.key_from, rule.type_from, *(field for _, field in rule.props_from)}

    return fields.isdisjoint(dict.keys(value)) and all(
        isinstance(inner, dict)
        for inner in dict.values(value)
    )


def _problems_of(
    rule: EdgeRule,
    element: object,
    rules: Rules,
) -> Iterator[tuple[str, ...]]:
    """What is wrong with a key or an entry that a rule reads: a code, the
    field of the entry or "" for the element itself, and a message, with a
    group after one that shows what the entry holds."""
    if element is None:
        yield "BAD_REFERENCE", "", "has no value; leave it out"

        return

    if rule.key_from is None:
        problem = key_problem(element)

        if problem is not None:
            advice = "; key_from reads the key from a field of a mapping" if isinstance(element, dict) else ""

            yield "BAD_REFERENCE", "", f"{problem}{advice}"

        return

    if not isinstance(element, dict):
        message = f"is {kind_of(element)}, and an entry with the field {rule.key_from} belongs here"

        yield "BAD_REFERENCE", "", message

        return

    for field in filter(None, (rule.key_from, rule.type_from)):
        value = dict.get(element, field, ABSENT)

        if value is ABSENT and _is_no_entry(rule, element):
            has = "; this is a mapping of entries, and an EdgeRule reads one entry or a list of them" if element else ""

            yield "BAD_REFERENCE", "", f"{field} is missing{has}"

            return  # The other fields are missing for the same reason.

        if value is ABSENT:
            close = near(field, dict.keys(element))
            has = f"; the entry has {close}" if close else ""

            yield "BAD_REFERENCE", "", f"{field} is missing{has}"
        elif value is None:
            yield "BAD_REFERENCE", field, "has no value"
        elif field == rule.key_from:
            problem = key_problem(value)

            if problem is not None:
                yield "BAD_REFERENCE", field, problem
        else:
            problem = type_problem(value, rules)

            if problem is not None:
                yield problem[0], field, problem[1]

    for _, field in rule.props_from:
        value = dict.get(element, field, ABSENT)

        if value is not ABSENT and type(value) not in SCALARS:
            problem = value_problem(value)

            if problem is not None:
                if value and is_nested(value):
                    yield "BAD_VALUE", field, f"{problem}; {how_to_write(field, value)}", f"{field} {problem}"
                else:
                    yield "BAD_VALUE", field, problem
