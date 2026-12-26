"""The node that a record becomes.

`project` fills a `Node`, and `take_the_fields` is what it does when a manifest
defines none: each field of the record becomes a property. Both write to the
`Findings` of the record, which also hold its references to other nodes and its
problems. A value that does not fit is a problem at a place of the record, and
the rule carries on after it, so that one run shows every problem.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import islice

from .document import Reads, SourceDocument, below
from .gitio import is_data_name
from .manifest import (
    PLAIN_NAME,
    Target,
    canon,
    choice_problem,
    is_plain_name,
    property_problem,
)
from .model import frozen_props
from .references import (
    SCALARS,
    PathReference,
    Statement,
    close_to,
    code_of_name,
    key_problem,
    key_text,
    kind_of,
    props_problems,
    type_problem,
)
from .rules import Rules, path_of_code
from .text import shown
from .values import Value, clean, same_value, value_problem

# The codes of graphstage itself, which `node.problem` refuses.
CODES = frozenset(
    """
    MANIFEST_LOAD_ERROR PARSE_ERROR MISSING_IDENTITY_FIELD NO_IDENTITY IDENTITY_CONFLICT
    DUPLICATE_KEY MARKER_CONFLICT MISSING_PART PART_CONFLICT MISSING_FIELD UNREAD_FIELD
    RULE_ERROR BAD_VALUE BAD_REFERENCE PROPERTY_CONFLICT EDGE_CONFLICT RESERVED_NAME
    UNLISTED_TYPE UNLISTED_LABEL NEEDS_PARENT NO_RULE_FOR_PARENT DANGLING_REF BLOCKED_DELETE
    REIDENTIFICATION_UNSUPPORTED UNCLAIMED_FILE REIDENTIFICATION PARENT_CHANGED MIXED_TYPES
    """.split()
)


# --- what the rules of a source give ------------------------------------------


@dataclass(frozen=True, slots=True)
class Problem:
    """Something wrong with one source.

    `message` reads on after the place: `opened` and "has no value; leave the
    field out". `file` is a name inside the source, and "" stands for the
    source itself. `rule` is the line of a manifest, or the name of what one
    declares.

    One change of a manifest can mend a problem of many sources whose messages
    differ, because they show what each source holds. Such problems have the
    same `code`, `rule` and `group`. For a rule that raised, `group` is the
    type of the exception."""

    code: str
    file: str
    place: str
    message: str
    rule: str | None = None
    group: str = ""


@dataclass(frozen=True)
class Nested:
    """A mapping, or a list of mappings or lists, that the default projection
    passed over. `path` holds the names that lead to it, and `prop` is the name
    that a property of it would have."""

    path: tuple[str, ...]
    prop: str
    value: dict | list

    @property
    def place(self) -> str:
        return ".".join(self.path)


@dataclass
class Findings:
    """What the rules of one source have given so far.

    `stopped` is set when a rule raised or reported a problem of its own,
    because it may have left the rest of its work undone. Then nothing is
    concluded from what the rules did not do."""

    rules: Rules
    props: dict[str, Value] = field(default_factory=dict)
    origins: dict[str, str] = field(default_factory=dict)
    givers: dict[str, tuple[str, str]] = field(default_factory=dict)  # name -> (manifest, place)
    labels: set[str] = field(default_factory=set)
    statements: list[Statement] = field(default_factory=list)
    referred: set[str] = field(default_factory=set)  # keys that `node.refer` was given
    paths: list[PathReference] = field(default_factory=list)
    nested: dict[str, Nested] = field(default_factory=dict)  # by place
    problems: list[Problem] = field(default_factory=list)
    stopped: bool = False

    def problem(
        self,
        code: str,
        where: tuple[str, str],
        message: str,
        rule: str | None = None,
        group: str = "",
    ) -> None:
        self.problems.append(Problem(code, *where, message, rule, group))


@dataclass(frozen=True)
class Settings:
    """What the manifests of a source declare about its fields, joined."""

    flatten: Mapping[str, str]  # from a field to a prefix
    ignored: frozenset[str]
    entries: frozenset[str]  # fields that a rule with key_from reads
    references: frozenset[str]  # fields that another EdgeRule reads


# --- what `project` is given --------------------------------------------------


class Node:
    """The node of a record, which `project` fills::

        def project(self, ctx, node):
            record = ctx.data()
            node.set("name", record["name"])
            node.set("length_miles", record["length_km"] / 1.609, at="length_km")

            if record.get("seasonal") is True:
                node.label("Seasonal")

            for number, manager in enumerate(record.get("managers", ())):
                node.refer(
                    "MANAGED_BY",
                    manager["agency"],
                    props={"role": manager["role"]},
                    at=f"managers[{number}]",
                )

    `at` is the place in the record that a value comes from, such as
    `contact.phone` or `managers[0]`. An error message names it.

    A value that the graph cannot hold is an error of the record, and the
    method carries on. A wrong argument, such as ``on_missing="ignore"``,
    raises ValueError."""

    __slots__ = ("_findings", "_document", "_settings", "_reads", "_manifest")

    def __init__(
        self,
        findings: Findings,
        document: SourceDocument,
        settings: Settings,
        reads: Reads,
        manifest: str,
    ):
        self._findings = findings
        self._document = document
        self._settings = settings
        self._reads = reads
        self._manifest = manifest

    def set(
        self,
        name: str,
        value: Value,
        *,
        at: str | None = None,
    ) -> None:
        """One property: text, a whole number, a fraction, a truth value, a
        date, a time, or a list of one of these.

        A call without `at` speaks of the field with the property's name. A
        second call for a name and a place replaces the first, so a method can
        change what `super().project(ctx, node)` has set. Two values from two
        places are an error, and so are two from one line, as in a loop."""
        rule = _line_of_the_rule()
        place = _checked_place(at) if at is not None else name if isinstance(name, str) else ""
        problem = property_problem(name)

        if problem is not None:
            self._problem(code_of_name(name), place, f"node.set {problem}", rule)

            return

        problem = value_problem(value)

        if problem is not None:
            self._problem("BAD_VALUE", place, f"the property {name} {problem}", rule)

            return

        self._give(str.__str__(name), clean(value), place, rule, rule)

    def label(
        self,
        name: str,
        *,
        at: str | None = None,
    ) -> None:
        """One more label, beside those that the manifest declares."""
        rule = _line_of_the_rule()
        rules = self._findings.rules
        place = _checked_place(at)

        if not is_plain_name(name):
            message = f"node.label is given {shown(name)}, and a label is {PLAIN_NAME}"
            self._problem("BAD_VALUE", place, message, rule, group="label")

            return

        if rules.node_labels is not None:
            known = rules.node_labels.union(*(
                loaded.labels
                for loaded in rules.manifests
            ))

            if name not in known:
                message = (
                    f"node.label gives {name}, a label that no manifest declares and that "
                    f"node_labels does not list{close_to(name, known)}"
                )
                self._problem("UNLISTED_LABEL", place, message, rule)

                return

        self._findings.labels.add(str.__str__(name))

    def refer(
        self,
        type: str,
        key: str | int,
        *,
        target: Target = None,
        props: Mapping[str, Value] | None = None,
        on_missing: str = "fail",
        incoming: bool = False,
        at: str | None = None,
    ) -> None:
        """One relationship with the node that has a key. `target`,
        `on_missing` and `incoming` are those of `EdgeRule`, and `props` holds
        the properties of the relationship.

        A reference to the key of `ctx.parent` takes the place of the
        relationship that `GraphRules.nesting` gives."""
        rule = _line_of_the_rule()
        gate = self._findings.rules.gate(target)
        problem = choice_problem(on_missing, "fail", "defer")

        if problem is not None:
            raise ValueError(f"node.refer: on_missing {problem}")

        if not isinstance(incoming, bool):
            raise ValueError(f"node.refer: incoming must be True or False, got {shown(incoming)}")

        if props is not None and not isinstance(props, Mapping):
            raise ValueError(f"node.refer: props must be a mapping, got {shown(props)}")

        place = _checked_place(at)
        problems = []

        if (wrong := type_problem(type, self._findings.rules)) is not None:
            code, message = wrong

            if code == "BAD_VALUE":
                problems.append((code, f"the type {shown(type)} of node.refer {message}", "type"))
            else:
                problems.append((code, f"what node.refer gives {message}", ""))

        if (wrong := key_problem(key)) is not None:
            problems.append(("BAD_REFERENCE", f"the key of the reference {wrong}", ""))
        else:
            self._findings.referred.add(key_text(key))

        problems += [
            (code, f"props[{shown(name)}] {message}", "")
            for name, code, message in props_problems(props or {})
        ]

        for code, message, group in problems:
            self._problem(code, place, message, rule, group)

        if not problems:
            file, found = self._where(place)
            self._findings.statements.append(
                Statement(
                    type=str.__str__(type),
                    key=key_text(key),
                    incoming=incoming,
                    on_missing=on_missing,
                    gate=gate,
                    props=frozen_props(props or {}),
                    file=file,
                    place=found,
                    rule=rule,
                )
            )

    def problem(
        self,
        message: str,
        *,
        at: str | None = None,
        code: str = "REFUSED",
    ) -> None:
        """An error of the record that the manifest finds itself::

            if record["length_km"] <= 0:
                node.problem("a track has a length above zero", at="length_km")

        `code` is a name of your own in upper case, such as ``"BAD_LENGTH"``."""
        rule = _line_of_the_rule()

        if not isinstance(message, str) or not message:
            raise ValueError(f"node.problem: message must be text, got {shown(message)}")

        if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", code):
            raise ValueError(
                f'node.problem: code must be a name in upper case, such as "BAD_LENGTH", got {shown(code)}'
            )

        if code in CODES:
            raise ValueError(f"node.problem: {code} is a code of graphstage; choose another name")

        self._problem(code, _checked_place(at), message, rule)
        self._findings.stopped = True

    def _where(self, place: str) -> tuple[str, str]:
        """The file of a place and the part of the place that the record has.
        A call without a place speaks of the whole source."""
        return self._document.locate(place) if place else ("", "")

    def _problem(
        self,
        code: str,
        place: str,
        message: str,
        rule: str | None,
        group: str = "",
    ) -> None:
        self._findings.problem(code, self._where(place), message, rule, group)

    def _give(
        self,
        name: str,
        value: Value,
        place: str,
        origin: str,
        rule: str | None = None,
    ) -> None:
        """Hold a property whose name and value are fine."""
        findings = self._findings
        giver = (self._manifest, place)

        if name in findings.props and not same_value(value, findings.props[name]):
            other = f"{shown(findings.props[name])} from {findings.origins[name]}"

            if findings.origins[name] == origin:
                other = f"{shown(findings.props[name])} before; give it one list of all values"

            if findings.origins[name] == origin or findings.givers[name] != giver:
                known = any(
                    (problem.code, problem.rule, problem.group) == ("PROPERTY_CONFLICT", rule, name)
                    for problem in findings.problems
                )

                if not known:  # A loop comes here for each value.
                    message = f"the property {name} gets {shown(value)} here and {other}"
                    self._problem("PROPERTY_CONFLICT", place, message, rule, group=name)

                return

        findings.props[name] = value
        findings.givers[name] = giver
        findings.origins[name] = origin


def _checked_place(at: object) -> str:
    if at is None:
        return ""

    if not isinstance(at, str) or not at:
        raise ValueError(f'at must be a place of the record, such as "managers[0]", got {shown(at)}')

    return at


def _line_of_the_rule() -> str:
    """The line of a manifest module that called a method of the node, such as
    `manifests/refuges.py:31`."""
    frame = sys._getframe(2)

    while frame is not None:
        path = path_of_code(frame.f_code.co_filename)

        if path is not None:
            return f"{path}:{frame.f_lineno}"

        frame = frame.f_back

    return ""


# --- the default projection ---------------------------------------------------


def take_the_fields(node: Node, alone: bool = False) -> None:
    """Give a property for each field of the document, apart from those in
    `ignore_fields` and those that a rule with `key_from` reads. A field of
    `flatten` gives a property for each name in it.

    A mapping that `flatten` does not name, and a list of mappings, are left
    for the lines after `super().project(ctx, node)`. `alone` says that no
    manifest of the record defines `project`. Nothing else can read such a
    value then, so it is an error that says how to take it."""
    settings, document, reads = node._settings, node._document, node._reads

    for name, value in dict.items(document.fields):
        if name in settings.ignored:
            continue

        if name in settings.flatten and isinstance(value, dict):
            reads.log.append((document.fields, name))

            for inner, content in dict.items(value):
                place = below(name, inner)

                if place not in settings.ignored:
                    _take(node, (name, inner), settings.flatten[name] + inner, content, alone)
        elif name in settings.flatten:
            problem = value_problem(value) if value is None else f"is {kind_of(value)}, and flatten takes a mapping"
            node._problem("BAD_VALUE", name, problem, None)
            reads.taken.add(name)
        elif name in settings.entries:
            continue
        elif type(value) not in SCALARS and name in settings.references and value_problem(value):
            reads.taken.add(name)  # The rule that reads the field reports what is wrong with it.
        else:
            _take(node, (name,), name, value, alone)

            if type(value) is str and is_data_name(value) and name not in settings.references:
                node._findings.paths.append(PathReference(canon(name), value, document.files[name], name))


def _is_nested(value: object) -> bool:
    """Whether a value is a mapping, or a list that holds mappings or lists."""
    return isinstance(value, dict) or (
        isinstance(value, list)
        and any(
            isinstance(inner, (dict, list))
            for inner in value
        )
    )


_problem_of_a_name = lru_cache(maxsize=4096)(property_problem)  # Records share their field names.


def _take(
    node: Node,
    path: tuple[str, ...],
    name: str,
    value: object,
    alone: bool,
) -> None:
    """Make a property of a value of the document, to which `path` leads."""
    place = ".".join(path)

    if type(value) not in SCALARS and _is_nested(value):
        nested = Nested(path, name, value)

        if not alone:
            node._findings.nested[place] = nested

            return

        message = "is an empty mapping; leave the field out"

        if value:
            message = f"is {_form_of(value)}, and a property holds one value or a list of values. {how_to_take(nested, alone)}"

        node._problem("BAD_VALUE", place, message, node._manifest, group=place)
        node._reads.taken.add(place)

        return

    node._reads.taken.add(place)
    problem = _problem_of_a_name(name)

    if problem is not None:
        node._problem(code_of_name(name), place, problem, None)

        return

    if type(value) not in SCALARS:
        problem = value_problem(value)

        if problem is not None:
            node._problem("BAD_VALUE", place, problem, None)

            return

        value = clean(value)

    # Many records share an origin, and the facts of each hold it.
    node._give(name, value, place, sys.intern(f"{node._where(place)[0]}: {place}"))


# --- how to take a mapping or a list of mappings ------------------------------

_MOST_LINES = 8


def _form_of(value: dict | list) -> str:
    if isinstance(value, dict):
        return "a mapping"

    return "a list of mappings" if _is_a_list_of_mappings(value) else "a list that holds lists"


def _is_a_list_of_mappings(value: list) -> bool:
    return all(
        isinstance(inner, dict)
        for inner in value
    )


def how_to_take(nested: Nested, alone: bool) -> str:
    """What to write in the manifest for a mapping or a list of mappings.
    `alone` says that the manifest has no `project` yet."""
    top, value = nested.path[0], nested.value
    leaves_out = f"ignore_fields = ({_quoted(nested.place)},) leaves it out"

    if isinstance(value, dict) and len(nested.path) == 1:
        return f"flatten = ({_quoted(top)},) makes a property of each value in it, and {leaves_out}"

    lines = list(islice(_lines_for(nested.prop, _read(nested.path), nested.place, value), _MOST_LINES))

    if not lines:
        return f"`project` can make properties of it, and {leaves_out}"

    edges = f"EdgeRule({_quoted(top)}, ..., key_from=...) makes a relationship of each entry, "
    parent = "record" if len(nested.path) == 1 else f"record.get({_quoted(top)}, {{}})"
    body = [
        "record = ctx.data()",
        "",
        f"if {_quoted(nested.path[-1])} in {parent}:",
        *(
            f"    {line}"
            for line in lines
        ),
    ]

    if alone:
        body = [
            "def project(self, ctx, node):",
            "    super().project(ctx, node)",
            *(
                f"    {line}".rstrip()
                for line in body
            ),
        ]

    return "\n".join([
        f"{edges if len(nested.path) == 1 else ''}{leaves_out}, and these lines of `project` give properties:",
        *(
            f"    {line}".rstrip()
            for line in body
        ),
    ])


def _read(path: tuple[str, ...]) -> str:
    """The expression that reads a value, such as
    `record["contact"]["phone"]`."""
    return "record" + "".join(
        f"[{_quoted(name)}]"
        for name in path
    )


def _lines_for(
    name: str,
    expression: str,
    place: str,
    value: object,
) -> Iterator[str]:
    """The lines of `project` that make properties of a value of the document,
    which `expression` reads: one for each value in a mapping, and one for
    each name of the entries of a list."""
    if isinstance(value, dict):
        for inner, content in dict.items(value):
            read = f"{expression}[{_quoted(inner)}]"

            yield from _lines_for(f"{name}_{inner}", read, below(place, inner), content)
    elif _is_nested(value) and _is_a_list_of_mappings(value):
        names = dict.fromkeys(
            inner
            for entry in value
            for inner, content in dict.items(entry)
            if type(content) in SCALARS
        )

        for inner in names:
            in_each = all(
                dict.__contains__(entry, inner)
                for entry in value
            )
            test = "" if in_each else f" if {_quoted(inner)} in entry"
            read = f"[entry[{_quoted(inner)}] for entry in {expression}{test}]"

            yield f"node.set({_quoted(f'{name}_{inner}')}, {read}, at={_quoted(place)})"
    elif value_problem(value) is None:
        yield f"node.set({_quoted(name)}, {expression}, at={_quoted(place)})"


def _quoted(text: str) -> str:
    """A text as Python source, in double quotes where that is possible."""
    return f'"{text}"' if text.isprintable() and not set(text) & {'"', "\\"} else repr(text)
