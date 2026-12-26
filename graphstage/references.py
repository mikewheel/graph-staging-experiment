"""References from one source to other nodes.

A `Statement` is one reference. `statements_of` gives those of an `EdgeRule`,
and `node.refer` makes one for each call. The checks of a key, of a
relationship type and of the properties of a relationship serve both.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time

from .document import below
from .manifest import PLAIN_NAME, EdgeRule, is_plain_name, property_problem
from .model import RESERVED_PROPS, frozen_props
from .rules import Gate, Rules
from .text import is_unicode, near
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
    """One reference of a source to the node with a key.

    The relationship starts at the source, and at the other node when
    `incoming` is true. `nesting` is true when a `ParentEdge` gave it."""

    type: str
    key: str  # of the other node
    incoming: bool
    on_missing: str  # "fail" or "defer"
    gate: Gate | None
    props: Mapping[str, Value]
    file: str  # name of the file inside the source, "" for the source itself
    place: str  # such as managers[0]
    rule: str  # the line of a manifest, or the name of a declared rule
    nesting: bool = False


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
    """Why a value cannot be the key of a node, as the rest of a sentence that
    starts with what holds it, or None for one that can.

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


def close_to(name: str, known: Iterable[str]) -> str:
    """The end of a message about an unknown name."""
    close = near(name, sorted(known))

    return f"; {close} is close" if close else ""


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


def statements_of(
    rule: EdgeRule,
    name: str,
    file: str,
    value: object,
    rules: Rules,
) -> Iterator[Statement | tuple[str, str, str]]:
    """What a rule gives for the value of its field: a statement for each key
    or entry, and a code, a place and a message for each problem. `name` is
    that of the rule, and `file` the one that holds the field."""
    gate = rules.gates.get(rule.target)

    for place, element in _elements(rule.field, value):
        problems = list(_problems_of(rule, element, rules))

        if problems:
            yield from (
                (code, below(place, field) if field else place, message)
                for code, field, message in problems
            )

            continue

        key, type_, props = element, rule.type, {}

        if rule.key_from is not None:
            key = dict.get(element, rule.key_from)
            type_ = rule.type or dict.get(element, rule.type_from)
            props = {
                prop: dict.get(element, field)
                for prop, field in rule.props_from
                if dict.__contains__(element, field)
            }

        yield Statement(
            type=type_,
            key=key_text(key),
            incoming=rule.incoming,
            on_missing=rule.on_missing,
            gate=gate,
            props=frozen_props(props),
            file=file,
            place=place,
            rule=name,
        )


def _elements(field: str, value: object) -> Iterator[tuple[str, object]]:
    """The elements of a list with their places, and any other value as a list
    of one."""
    if not isinstance(value, list):
        yield field, value

        return

    for position, element in enumerate(value):
        yield f"{field}[{position}]", element


def _problems_of(
    rule: EdgeRule,
    element: object,
    rules: Rules,
) -> Iterator[tuple[str, str, str]]:
    """What is wrong with a key or an entry that a rule reads: a code, the
    field of the entry or "" for the element itself, and a message."""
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
                advice = f"; take {field} out of props_from, or write one value" if isinstance(value, dict) else ""

                yield "BAD_VALUE", field, f"{problem}{advice}"
