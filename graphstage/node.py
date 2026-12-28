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
from functools import cached_property, lru_cache
from itertools import islice

from .document import Document, Reads, SourceDocument, all_ignored, below, is_nested, note_whole
from .gitio import is_data_name
from .manifest import (
    PLAIN_NAME,
    Target,
    canon,
    choice_problem,
    field_problem,
    is_plain_name,
    property_problem,
)
from .model import frozen_props
from .references import (
    SCALARS,
    PathReference,
    Statement,
    code_of_name,
    key_problem,
    key_text,
    kind_of,
    props_problems,
    type_problem,
)
from .rules import Rules, path_of_code
from .text import close_to, near, shown
from .values import Value, clean, same_value, value_problem

# The codes of graphstage itself, which `node.problem` refuses.
CODES = frozenset(
    """
    MANIFEST_LOAD_ERROR PARSE_ERROR MISSING_IDENTITY_FIELD NO_IDENTITY IDENTITY_CONFLICT
    DUPLICATE_KEY MARKER_CONFLICT MISSING_PART PART_CONFLICT MISSING_FIELD UNREAD_FIELD
    RULE_ERROR BAD_VALUE BAD_REFERENCE PROPERTY_CONFLICT EDGE_CONFLICT RESERVED_NAME
    UNLISTED_TYPE UNLISTED_LABEL NEEDS_PARENT NO_RULE_FOR_PARENT DANGLING_REF AMBIGUOUS_REF
    REIDENTIFICATION_UNSUPPORTED UNCLAIMED_FILE SEVERAL_KINDS BROKEN_PATH REIDENTIFICATION
    PARENT_CHANGED MIXED_TYPES TWO_ANSWERS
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
    type of the exception, or the name of the field that the record lacks."""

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
    givers: dict[str, set[tuple[str, str]]] = field(default_factory=dict)  # name -> manifests and places
    labels: set[str] = field(default_factory=set)
    statements: list[Statement] = field(default_factory=list)
    referred: set[str] = field(default_factory=set)  # keys and paths that `node.refer` was given
    paths: list[PathReference] = field(default_factory=list)
    nested: dict[tuple[str, ...], Nested] = field(default_factory=dict)  # by path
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
class FieldRules:
    """What the manifests of a source declare about its fields, joined. A
    field in a mapping stands under its place, such as `contact.agency`."""

    flatten: Mapping[str, tuple[str, ...]]  # from a field to its prefixes, one for most fields
    ignored: frozenset[str]
    entries: frozenset[str]  # fields that a rule with key_from reads
    references: frozenset[str]  # fields that another EdgeRule reads

    @cached_property
    def around(self) -> frozenset[str]:
        """The fields with a mapping that the field of an EdgeRule lies in,
        such as `contact` for `contact.office.agency`."""
        return frozenset(
            field.partition(".")[0]
            for field in self.entries | self.references
            if "." in field
        )

    def missed(self, document: SourceDocument, field: str) -> str | None:
        """A field that a rule reads, that the record lacks, and whose name is
        close to this one."""
        named = [*self.flatten, *sorted(self.entries | self.references | self.around)]

        return near(field, [
            other
            for other in named
            if other not in document.files
        ])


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

    __slots__ = ("_findings", "_document", "_field_rules", "_reads", "_manifest")

    def __init__(
        self,
        findings: Findings,
        document: SourceDocument,
        field_rules: FieldRules,
        reads: Reads,
        manifest: str,
    ):
        self._findings = findings
        self._document = document
        self._field_rules = field_rules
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
        second call of one manifest for a name and a place replaces the first,
        so a method can change what `super().project(ctx, node)` has set. Two
        different values from two places are an error, and so are two from two
        manifests or from one line, as in a loop."""
        rule = _line_of_the_rule()
        place = _checked_place(at) if at is not None else name if isinstance(name, str) else ""
        problem = property_problem(name)

        if problem is not None:
            self._problem(code_of_name(name), place, f"node.set {problem}", rule)

            return

        problem = value_problem(value)

        if problem is not None:
            note_whole(value)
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
        """One relationship with another record. `key` is its key or its
        path. `target`, `on_missing` and `incoming` are those of `EdgeRule`,
        and `props` holds the properties of the relationship.

        A field without a rule that holds the path of a data file gives a
        relationship named after the field. One that `at` names gives only the
        one of this call.

        A reference to `ctx.parent`, by `key` or by `path`, takes the place of
        the relationship that `GraphRules.nesting` gives."""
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
            problems.append(("BAD_REFERENCE", f"the reference {wrong}", ""))
        else:
            self._findings.referred.add(key_text(key))

        problems += [
            (code, f"props[{shown(name)}] {message}", "")
            for name, code, message in props_problems(props or {})
        ]

        for value in (key, *(props or {}).values()) if problems else ():
            note_whole(value)

        for code, message, group in problems:
            self._problem(code, place, message, rule, group)

        if not problems:
            file, found = self._where(place)
            self._findings.statements.append(
                Statement(
                    type=str.__str__(type),
                    other=key_text(key),
                    incoming=incoming,
                    on_missing=on_missing,
                    gate=gate,
                    props=frozen_props(props or {}),
                    file=file,
                    place=found,
                    rule=rule,
                    giver="node.refer",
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
        """Hold a property whose name and value are fine. A manifest can
        replace what it alone gave from the same place."""
        findings = self._findings
        giver = (self._manifest, place)
        givers = findings.givers.setdefault(name, set())

        if name in findings.props and not same_value(value, findings.props[name]):
            other = f"{shown(findings.props[name])} from {findings.origins[name]}"

            if findings.origins[name] == origin:
                other = f"{shown(findings.props[name])} before; give it one list of all values"

            if findings.origins[name] == origin or givers != {giver}:
                known = any(
                    (problem.code, problem.rule, problem.group) == ("PROPERTY_CONFLICT", rule, name)
                    for problem in findings.problems
                )

                if not known:  # A loop comes here for each value.
                    message = f"the property {name} gets {shown(value)} here and {other}"
                    self._problem("PROPERTY_CONFLICT", place, message, rule, group=name)

                return

        findings.props[name] = value
        givers.add(giver)
        findings.origins[name] = origin


def _checked_place(at: object) -> str:
    if at is None:
        return ""

    if not isinstance(at, str) or not at:
        raise ValueError(f'at must be a place of the record, such as "managers[0]", got {shown(at)}')

    return str.__str__(at)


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
    `flatten` gives a property for each value in it, at any depth.

    A mapping that `flatten` does not name, and a list of mappings, are left
    for a `project`, such as the lines after `super().project(ctx, node)`.
    `alone` says that no manifest of the record defines one. Nothing else can
    read such a value then, so it is an error that says how to take it. A
    mapping that the field of an EdgeRule lies in needs nothing more."""
    field_rules, document, reads = node._field_rules, node._document, node._reads

    for name, value in dict.items(document.fields):
        if name in field_rules.ignored:
            continue

        path = (name,)

        if name in field_rules.flatten and isinstance(value, dict):
            for prefix in field_rules.flatten[name]:
                _flatten(node, document.fields, path, prefix, alone)
        elif name in field_rules.flatten:
            problem = value_problem(value) if value is None else f"is {kind_of(value)}, and flatten takes a mapping"
            node._problem("BAD_VALUE", name, problem, None)
            reads.taken.add(path)
        elif is_nested(value) and name in field_rules.around:
            continue  # The rule says when it does not find a mapping there.
        elif not _is_left_to_a_rule(node, path, name, value):
            _take(node, path, name, value, alone)

            if type(value) is str and is_data_name(value) and name not in field_rules.references:
                node._findings.paths.append(PathReference(canon(name), value, document.files[name], name))


def _flatten(
    node: Node,
    holder: Document,
    path: tuple[str, ...],
    prefix: str,
    alone: bool,
) -> None:
    """Give a property for each value in a mapping, to which `path` leads and
    which is a field of `holder`. The values of a mapping in it get its name
    as a further prefix."""
    mapping = dict.__getitem__(holder, path[-1])
    node._reads.log.append((holder, path[-1]))

    for name, value in dict.items(mapping):
        inner = (*path, name)
        place = ".".join(inner)

        if place in node._field_rules.ignored or _is_left_to_a_rule(node, inner, place, value):
            continue

        if isinstance(value, dict):
            _flatten(node, mapping, inner, f"{prefix}{name}_", alone)
        else:
            _take(node, inner, prefix + name, value, alone)


def _is_left_to_a_rule(
    node: Node,
    path: tuple[str, ...],
    place: str,
    value: object,
) -> bool:
    """Whether an EdgeRule alone reads a value: the entries of one with
    `key_from`, and what no property can hold in the field of another one."""
    field_rules = node._field_rules

    if place in field_rules.entries:
        return True

    if type(value) in SCALARS or place not in field_rules.references or not value_problem(value):
        return False

    if node._document.names_of(place) != [*path]:  # The rule looks along other names.
        return False

    node._reads.taken.add(path)

    if _holds_keys(value):  # Otherwise the rule that reads the field reports what is wrong with it.
        node._problem("BAD_VALUE", place, value_problem(value), None)

    return True


def _holds_keys(value: object) -> bool:
    """Whether a value is a list of keys, of whichever types."""
    return isinstance(value, list) and value != [] and not any(map(key_problem, value))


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

    if type(value) not in SCALARS and is_nested(value):
        nested = Nested(path, name, value)
        is_known = path in node._findings.nested  # by another prefix of the mapping
        node._findings.nested[path] = nested

        if not alone or is_known or all_ignored(value, node._field_rules.ignored):
            return

        missed = node._field_rules.missed(node._document, name) if len(path) == 1 else None
        group = place

        if not value:
            group = ""  # A record with a value there gets other advice.
            message = value_problem(value)
        elif missed is not None:
            message = f"is {_form_of(value)}, and no rule reads this field; one reads {missed}, which the record lacks"
        else:
            message = f"is {_form_of(value)}, and a property holds one value or a list of values. {how_to_take(nested)}"

        node._problem("BAD_VALUE", place, message, node._manifest, group)
        node._reads.taken.add(path)

        return

    node._reads.taken.add(path)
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
    node._give(name, value, place, sys.intern(f"{node._document.files[path[0]]}: {place}"))


# --- how to take a mapping or a list of mappings ------------------------------

_MOST_LINES = 8


def _form_of(value: dict | list) -> str:
    if isinstance(value, dict):
        return "a mapping"

    if _is_a_list_of_mappings(value):
        return "a list of mappings"

    holds_a_list = any(
        isinstance(inner, list)
        for inner in value
    )

    return f"a list that holds {'lists' if holds_a_list else 'a mapping'}"


def _is_a_list_of_mappings(value: list) -> bool:
    return all(
        isinstance(inner, dict)
        for inner in value
    )


def how_to_take(nested: Nested) -> str:
    """What to write in the manifest for a mapping or a list of mappings."""
    value = nested.value
    leaves_out = f"ignore_fields = ({quoted(nested.place)},) leaves it out"
    is_a_field = not any(map(field_problem, nested.path))  # one that flatten and an EdgeRule can name
    is_a_property = property_problem(nested.prop) is None

    if isinstance(value, dict) and is_a_field and is_a_property and len(nested.path) == 1:
        return f"flatten = ({quoted(nested.place)},) makes a property of each value in it, and {leaves_out}"

    lines = []
    ways = ""

    if is_a_property:
        lines += islice(_lines_for(nested.prop, _read(nested.path), nested.place, value), _MOST_LINES)

    if lines and lines[-1].endswith(":"):  # a `for` without the line below it, which did not fit
        lines.pop()

    if is_a_field and isinstance(value, list) and _is_a_list_of_mappings(value):
        ways = f"EdgeRule({quoted(nested.place)}, ..., key_from=...) makes a relationship of each entry, "

    if not lines:
        return f"{ways}`project` can make properties of it, and {leaves_out}"

    parent = "record" + "".join(
        f".get({quoted(name)}, {{}})"
        for name in nested.path[:-1]
    )
    body = [
        "record = ctx.data()",
        "",
        f"if {quoted(nested.path[-1])} in {parent}:",
        *(
            f"    {line}"
            for line in lines
        ),
    ]

    return "\n".join([
        f"{ways}{leaves_out}, and these lines give properties, in `def project(self, ctx, node):` after "
        "`super().project(ctx, node)`:",
        *(
            f"    {line}".rstrip()
            for line in body
        ),
    ])


def _read(path: tuple[str, ...]) -> str:
    """The expression that reads a value, such as
    `record["contact"]["phone"]`."""
    return "record" + "".join(
        f"[{quoted(name)}]"
        for name in path
    )


def _lines_for(
    name: str,
    expression: str,
    place: str,
    value: object,
) -> Iterator[str]:
    """The lines of `project` that make properties of a value of the document,
    which `expression` reads. They serve other records too: a loop takes each
    value of a mapping, and a line each name that every entry of a list has. A
    list for a name that some entries lack would be shorter than the others,
    and its values would stand beside those of other entries."""
    if isinstance(value, dict) and not any(map(is_nested, dict.values(value))):
        yield f"for name, value in {expression}.items():"
        yield f"    node.set({_template(f'{name}_')}, value, at={_template(below(place, ''))})"
    elif isinstance(value, dict):
        for inner, content in dict.items(value):
            read = f"{expression}[{quoted(inner)}]"

            yield from _lines_for(f"{name}_{inner}", read, below(place, inner), content)
    elif is_nested(value) and _is_a_list_of_mappings(value):
        for inner in dict.keys(value[0]):
            has_each_a_value = all(
                type(dict.get(entry, inner)) in SCALARS
                for entry in value
            )

            if has_each_a_value:
                read = f"[entry[{quoted(inner)}] for entry in {expression}]"

                yield f"node.set({quoted(f'{name}_{inner}')}, {read}, at={quoted(place)})"
    elif value_problem(value) is None:
        yield f"node.set({quoted(name)}, {expression}, at={quoted(place)})"


def _template(start: str) -> str:
    """An f-string that joins the variable `name` to a text."""
    return f"f{quoted(start.replace('{', '{{').replace('}', '}}') + '{name}')}"


def quoted(text: str) -> str:
    """A text as Python source, in double quotes where that is possible."""
    return f'"{text}"' if text.isprintable() and not set(text) & {'"', "\\"} else repr(text)
