"""What the author of a manifest imports.

Data files hold the records of a graph. The Python files under `manifests/`
hold the rules that turn the records into nodes and relationships: one
`GraphRules` class for the graph as a whole, and a `NodeManifest` class for
each kind of node.

The rules are part of the commit, and the same commit has to give the same
graph on every machine and on every day. So a rule reads what it is given and
nothing else: no clock, no network, no file of its own, no random number, and
no state kept from one call to the next. A compile finds many of the rules that
break this, and reports them as `TWO_ANSWERS`.

A wrong argument of a class or a function of this module raises ValueError,
and the commit does not compile until it is corrected.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING, ClassVar

from .gitio import is_data_name
from .model import RESERVED_PROPS, frozen_props
from .text import is_quotable, shown
from .values import Value, value_problem

if TYPE_CHECKING:  # pragma: no cover
    from .facts import SourceContext
    from .node import Node

PLAIN_NAME = "a name of letters, digits and underscores that starts with a letter"
NO_BACKTICK = "a name cannot hold a backtick, a backslash or a character that does not print"
_PLAIN_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def is_plain_name(value: object) -> bool:
    """Whether a value can be a label or a relationship type: letters, digits
    and underscores, with a letter first."""
    return isinstance(value, str) and _PLAIN_NAME.fullmatch(value) is not None


def canon(field: str) -> str:
    """The relationship type that a field's name gives, in upper case with
    underscores::

        canon("mentor")      MENTOR
        canon("reportsTo")   REPORTS_TO
        canon("works-with")  WORKS_WITH

    Nothing for a name with a character outside ASCII, or without a letter or
    a digit.
    """
    if not field.isascii():
        return ""

    parted = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", field)

    return re.sub(r"[^A-Za-z0-9]+", "_", parted).strip("_").upper()


# --- checks that several declarations share -----------------------------------

"""
Each returns None, or what is wrong with a value as the rest of a sentence
that starts with the name of what holds it.
"""


def names_problem(value: object) -> str | None:
    """For a value that has to be a tuple or a list of names. One text is
    refused, because each of its letters would be read as a name."""
    if isinstance(value, str):
        return f"must be a tuple of names, got the text {shown(value)}; write ({value!r},)"

    is_a_list_of_names = isinstance(value, (tuple, list)) and all(
        isinstance(name, str) and name
        for name in value
    )

    return None if is_a_list_of_names else f"must be a tuple of names, got {shown(value)}"


def field_problem(name: object) -> str | None:
    """For the name of one field of a file or an entry. A path into a field,
    which `ignore_fields` takes, would name nothing here."""
    if not isinstance(name, str) or not name:
        return f"must be the name of a field, got {shown(name)}"

    listed = re.fullmatch(r"([^\[\].]+)\[\d*\]", name)

    if listed:
        return f"names the field {name!r}; write {listed[1]!r}, also for a field that holds a list"

    if re.search(r"[\[\].]", name):
        return (
            f"names the field {name!r}, and takes one name, where this is a path into a field; `project` "
            "reads a field whose own name holds a dot or a bracket"
        )

    return None


def path_problem(name: object) -> str | None:
    """For the field of an `EdgeRule`: the name of one, or the names that lead
    to one inside a mapping, such as `contact.agency`."""
    if not isinstance(name, str) or not re.search(r"[\[\].]", name):
        return field_problem(name)

    in_entries = re.fullmatch(r"([^\[\]]+)\[\d*\]\.([^\[\].]+)", name)

    if in_entries:
        return (
            f"names the field {name!r}, which lies in the entries of a list; write {in_entries[1]!r} and "
            f"key_from={in_entries[2]!r}"
        )

    listed = re.fullmatch(r"([^\[\]]+)\[\d*\]", name)

    if listed:
        return f"names the field {name!r}; write {listed[1]!r}, also for a field that holds a list"

    if not re.search(r"[\[\]]", name) and all(name.split(".")):
        return None

    return (
        f"names the field {name!r}, and takes the name of a field, or names with a dot between them, such as "
        "'contact.agency'"
    )


def key_field_problem(name: object) -> str | None:
    """For the field of a `FieldIdentity`, which lies at the top of the
    record. A `project` runs after the key is known and cannot give one."""
    if isinstance(name, str) and re.search(r"[\[\].]", name):
        return (
            f"names the field {name!r}, and a key comes from a field at the top of the record, whose name holds no dot "
            "and no bracket; give the record such a field, or write PathIdentity() to take its path"
        )

    return field_problem(name)


def call_problem(function: object, *arguments: str) -> str | None:
    """For a value that is called with the named arguments. A function whose
    parameters Python cannot tell passes."""
    wanted = f"({', '.join(arguments)})"

    if not callable(function):
        return f"must be a function that takes {wanted}, got {shown(function)}"

    if inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function):
        return "is an `async def`, and nothing awaits what a call of it returns"

    if inspect.isgeneratorfunction(function):
        return "holds a `yield`, so a call of it runs none of its lines"

    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return None

    try:
        signature.bind(*arguments)
    except TypeError:
        return f"is called with {wanted}, and takes {signature}"

    return None


def choice_problem(value: object, *choices: str) -> str | None:
    """For a value that has to be one of a few texts."""
    if isinstance(value, str) and value in choices:
        return None

    return f"must be {' or '.join(f'"{choice}"' for choice in choices)}, got {shown(value)}"


def property_problem(name: object) -> str | None:
    """For the name of a property, also one that comes from a data file. The
    sentence starts with what gives the name."""
    if not isinstance(name, str) or not name:
        return f"names the property {shown(name)}, and a name is text that is not empty"

    if name in RESERVED_PROPS:
        return f"names the property {name}, which graphstage writes for itself"

    if not is_quotable(name) or not name.isprintable():
        return f"names the property {name!r}, and {NO_BACKTICK}"

    return None


def _require(owner: str, name: str, problem: str | None) -> None:
    """Refuse an argument of a constructor that has a problem."""
    if problem is not None:
        raise ValueError(f"{owner}: {name} {problem}")


def _keep_plain(rule: object, *names: str) -> None:
    """Hold the texts of a declaration as plain strings. A member of a string
    enum equals its value and prints as something else."""
    for name in names:
        value = getattr(rule, name)

        if value is not None:
            object.__setattr__(rule, name, str.__str__(value))


# --- the form of a source -----------------------------------------------------


@dataclass(frozen=True)
class File:
    """The layout of a kind of node whose record is one data file. It is the
    default for a manifest with an `identity`::

        class Agencies(NodeManifest):
            label = "Agency"
            identity = FieldIdentity("id")

            def matches(self, ctx):
                return ctx.path.startswith("agencies/")
    """


def _require_data_file(owner: str, name: object) -> None:
    if not isinstance(name, str) or not is_data_name(name) or "/" in name:
        raise ValueError(
            f"{owner}: takes the name of one data file, without a folder, such as "
            f'"refuge.yaml" (a data file ends in .yaml, .yml or .json), got {shown(name)}'
        )


@dataclass(frozen=True)
class Part:
    """A data file of a node folder whose fields join those of the marker.

    ``optional=True`` allows the file to be absent. ``into="sources"`` puts
    the whole content of the file under one field of that name, which a part
    that holds a list needs."""

    name: str
    optional: bool = False
    into: str | None = None

    def __post_init__(self) -> None:
        _require_data_file("Part", self.name)
        owner = f'Part("{self.name}")'

        if not isinstance(self.optional, bool):
            raise ValueError(f"{owner}: optional must be True or False, got {shown(self.optional)}")

        if self.into is not None and not (isinstance(self.into, str) and self.into):
            raise ValueError(
                f'{owner}: into must be the name of a field, such as "sources", got '
                f"{shown(self.into)}"
            )

        _keep_plain(self, "name", "into")


@dataclass(frozen=True)
class Ignored:
    """A data file that belongs to a node folder and is kept out of the graph.
    graphstage does not read it, so an edit of it changes nothing."""

    name: str

    def __post_init__(self) -> None:
        _require_data_file("Ignored", self.name)
        _keep_plain(self, "name")


@dataclass(frozen=True, init=False)
class Folder:
    """The layout of a kind of node whose record is a folder. The marker names
    the file that makes a folder a record of this kind::

        refuges/quillbrook-preserve/     layout = Folder(
          refuge.yaml                        "refuge.yaml",
          contact.yaml                       Part("contact.yaml", optional=True),
          sources.yaml                       Part("sources.yaml", into="sources"),
          history.yaml                       Ignored("history.yaml"),
          tracks/                        )

    The folder is one node with the fields of `refuge.yaml` and `contact.yaml`,
    and with the list of `sources.yaml` in the field `sources`. The files in
    `tracks/` are records of their own, and the refuge is their parent."""

    marker: str
    parts: tuple[Part, ...]
    ignored: tuple[str, ...]

    def __init__(self, marker: str, *pieces: Part | Ignored) -> None:
        _require_data_file("Folder", marker)
        names = [marker]

        for piece in pieces:
            if not isinstance(piece, (Part, Ignored)):
                raise ValueError(
                    f'Folder("{marker}"): each further argument is a Part("contact.yaml") or an '
                    f'Ignored("history.yaml"), got {shown(piece)}'
                )

            if piece.name in names:
                raise ValueError(f'Folder("{marker}"): names the file {piece.name} twice')

            names.append(piece.name)

        parts = tuple(
            piece
            for piece in pieces
            if isinstance(piece, Part)
        )
        ignored = tuple(
            piece.name
            for piece in pieces
            if isinstance(piece, Ignored)
        )
        object.__setattr__(self, "marker", str.__str__(marker))
        object.__setattr__(self, "parts", parts)
        object.__setattr__(self, "ignored", ignored)


# --- which nodes a relationship may reach -------------------------------------


@dataclass(frozen=True)
class Label:
    """One label, as the `target` of an `EdgeRule` or the `parent` of a
    `ParentEdge`. It serves a class that refers to nodes of its own kind, and
    one that refers to a kind whose class is in another module::

        EdgeRule("near", "NEAR", target=Label("Refuge"))

    The label is one that a manifest declares, or that `GraphRules.node_labels`
    lists."""

    name: str

    def __post_init__(self) -> None:
        if not is_plain_name(self.name):
            raise ValueError(f"Label: a label is {PLAIN_NAME}, got {shown(self.name)}")

        _keep_plain(self, "name")


@dataclass(frozen=True)
class AnyOf:
    """What `any_of` returns."""

    alternatives: tuple


Target = "type[NodeManifest] | Label | str | AnyOf | None"


def any_of(*alternatives) -> AnyOf:
    """One of several, for a target or for a layout::

        EdgeRule("managers", "MANAGED_BY", target=any_of("agencies", Label("Person")))
        layout = any_of(File(), Folder("track.yaml", Part("shape.yaml", optional=True)))

    The first takes an agency or a person. The second is for a kind whose
    record is a data file in one place and a folder in another."""
    flat = []

    for alternative in alternatives:
        flat.extend(alternative.alternatives if isinstance(alternative, AnyOf) else [alternative])

    forms = [
        type(one)
        for one in flat
        if isinstance(one, (File, Folder))
    ]

    if forms and not (len(flat) == 2 and set(forms) == {File, Folder}):
        raise ValueError(
            'any_of: a layout is any_of(File(), Folder("track.yaml")), one of each, got '
            f"{shown(alternatives)}"
        )

    if not flat:
        raise ValueError("any_of: needs at least one alternative")

    for one in [] if forms else flat:
        if one is None:
            raise ValueError("any_of: None takes any node, so leave the target out")

        _require("any_of", "an alternative", gate_problem(one))

    return AnyOf(tuple(flat))


def gate_problem(gate: object) -> str | None:
    """What is wrong with the form of a `target` or a `parent`, as the rest of
    a sentence that starts with its name, or None. Whether the module or the
    label exists is for the loader to say."""
    if gate is None or isinstance(gate, Label) or (isinstance(gate, str) and gate):
        return None

    if isinstance(gate, AnyOf) and not isinstance(gate.alternatives[0], (File, Folder)):
        return None

    if isinstance(gate, (tuple, list)):
        return f"is a {type(gate).__name__}; any_of(...) takes one of several, got {shown(gate)}"

    if isinstance(gate, type) and issubclass(gate, NodeManifest) and gate is not NodeManifest:
        if is_abstract(gate):
            return (
                f"is {gate.__name__}, a class with abstract=True, which has no labels; name a "
                'class that extends it, or a label with Label("Track")'
            )

        return None

    return (
        'must be a manifest class, Label("Track"), the name of a module under manifests/ such as '
        f'"tracks", any_of(...), or None for any node, got {shown(gate)}'
    )


# --- relationships ------------------------------------------------------------


@dataclass(frozen=True)
class EdgeRule:
    """Relationships from a field of a data file. A rule has one of three
    forms. Each example shows fields of the record `refuge-quillbrook` on the
    left, the rule on the right, and what the two give below.

    **The field holds a reference, or a list of references**::

        region: region-harbor             EdgeRule("region", "IN_REGION")
        near:                             EdgeRule("near", "NEAR")
          - refuge-fernhollow
          - refuge-otterbank

        (refuge-quillbrook)-[IN_REGION]->(region-harbor)
        (refuge-quillbrook)-[NEAR]->(refuge-fernhollow)
        (refuge-quillbrook)-[NEAR]->(refuge-otterbank)

    **The field holds a list of entries.** `key_from` names the field of an
    entry that holds the reference, and `props_from` the fields that become
    properties of the relationship::

        managers:                         EdgeRule(
          - agency: agency-tamberly-lands     "managers",
            role: owner                       "MANAGED_BY",
            since: 2019                       key_from="agency",
          - agency: agency-fernhollow         props_from=("role", "since"),
            role: warden                  )

        (refuge-quillbrook)-[MANAGED_BY {role: "owner", since: 2019}]->(agency-tamberly-lands)
        (refuge-quillbrook)-[MANAGED_BY {role: "warden"}]->(agency-fernhollow)

    **The field holds a list of entries that name their own type.**
    `type_from` names the field of an entry that holds the relationship type,
    and stands in the place of a type in the rule::

        links:                            EdgeRule(
          - type: NEAR                        "links",
            to: refuge-fernhollow             type_from="type",
            miles: 12                         key_from="to",
          - type: HAS_TRACK                   props_from=("miles",),
            to: track-otter-loop          )

        (refuge-quillbrook)-[NEAR {miles: 12}]->(refuge-fernhollow)
        (refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)

    The names that end in `_from` are all names of fields of an entry. A field
    that holds one entry is read as a list of one. A record without the field
    gives no relationship. An empty list is an error, and so are two entries
    with one type that lead to one record.

    **In each form, the field can lie in a mapping.** Its name is then the
    names that lead to it, with a dot between them::

        contact:                          flatten = ("contact",)
          agency: agency-fernhollow       edges = [EdgeRule("contact.agency", "CONTACT")]
          phone: "5550134"

        (refuge-quillbrook {contact_agency: "agency-fernhollow", contact_phone: "5550134"})
        (refuge-quillbrook)-[CONTACT]->(agency-fernhollow)

    The rule gives the relationship alone, and `NodeManifest.flatten` gives a
    property for each value in the mapping. Without it, nothing reads the
    phone, which is an error.

    A reference is the key of the other record or its path from the root of the
    repository::

        region: region-harbor             the record with this key, wherever it lies
        region: regions/harbor.yaml       the record that lies there, whatever its key is

    The path of a record that is a folder is that of the folder, or of a data
    file in it that belongs to the record.

    `target`
        Which nodes the reference may lead to: a manifest class,
        ``Label("Agency")``, the name of a module under `manifests/` such as
        ``"agencies"`` or ``"reserves/agencies"``, or ``any_of(...)`` of these.
        Without one, any node.

    `on_missing`
        What to do when the reference leads to no such node. ``"fail"`` makes
        it an error. ``"defer"`` leaves the relationship out and lists it as
        pending in every plan, until a commit brings the node.

    `props_from`
        A mapping gives a property another name than the field has:
        ``props_from={"since": "member_since"}`` copies the field
        `member_since` to the property `since`.

    `position_as`
        The name of a property for the place in the list, counted from 1. The
        rule ``EdgeRule("near", "NEAR", position_as="position")`` gives::

            (refuge-quillbrook)-[NEAR {position: 1}]->(refuge-fernhollow)
            (refuge-quillbrook)-[NEAR {position: 2}]->(refuge-otterbank)

    `incoming`
        ``True`` turns the relationship around, so that it starts at the other
        node and ends at this one.
    """

    field: str
    type: str | None = None
    target: Target = None
    on_missing: str = "fail"
    _: KW_ONLY
    type_from: str | None = None
    key_from: str | None = None
    props_from: Sequence[str] | Mapping[str, str] = ()
    position_as: str | None = None
    incoming: bool = False

    def __post_init__(self) -> None:
        _require("EdgeRule", "field", path_problem(self.field))
        _keep_plain(self, "field")
        owner = f'EdgeRule("{self.field}")'
        self._check_the_type(owner)
        self._check_the_entry(owner)
        self._check_the_position(owner)
        _require(owner, "target", gate_problem(self.target))
        _require(owner, "on_missing", choice_problem(self.on_missing, "fail", "defer"))

        if not isinstance(self.incoming, bool):
            raise ValueError(f"{owner}: incoming must be True or False, got {shown(self.incoming)}")

    def _check_the_type(self, owner: str) -> None:
        if (self.type is None) == (self.type_from is None):
            has = "neither" if self.type is None else "both"

            raise ValueError(
                f'{owner}: takes a type, such as "IN_REGION", or type_from, the field of an entry '
                f"that holds the type, and has {has}"
            )

        if self.type is None:
            return

        if not is_plain_name(self.type):
            raise ValueError(f"{owner}: type must be {PLAIN_NAME}, got {shown(self.type)}")

        _keep_plain(self, "type")

    def _check_the_entry(self, owner: str) -> None:
        """Check the arguments that name fields of an entry, and give
        `props_from` its one form: pairs of a property and a field."""
        for name in ("type_from", "key_from"):
            value = getattr(self, name)

            if value is not None:
                _require(owner, name, field_problem(value))

        _keep_plain(self, "type_from", "key_from")
        fields = self.props_from

        if isinstance(fields, Mapping):
            _require(owner, "props_from", names_problem([*fields, *fields.values()]))
            pairs = tuple(fields.items())
        else:
            _require(owner, "props_from", names_problem(fields))
            pairs = tuple(
                (name, name)
                for name in fields
            )

        for name, read in pairs:
            _require(owner, "props_from", field_problem(read))
            _require(owner, "props_from", property_problem(name))

        for name, given in (("type_from", self.type_from), ("props_from", pairs)):
            if given and self.key_from is None:
                raise ValueError(
                    f"{owner}: {name} names fields of an entry, so the rule needs key_from too, "
                    'the field of an entry that holds the key, such as key_from="to"'
                )

        plain = tuple(
            (str.__str__(name), str.__str__(read))
            for name, read in pairs
        )
        object.__setattr__(self, "props_from", plain)

    def _check_the_position(self, owner: str) -> None:
        if self.position_as is None:
            return

        _require(owner, "position_as", property_problem(self.position_as))
        _keep_plain(self, "position_as")

        if self.position_as in dict(self.props_from):
            raise ValueError(
                f"{owner}: position_as and props_from both give the property {self.position_as}; choose another "
                "name for one of them"
            )


@dataclass(frozen=True)
class ParentEdge:
    """The relationship between a record and the record whose folder it lies
    in. `start` says at which of the two it starts::

        ParentEdge("HAS_TRACK", parent=Refuges, start="parent")

        refuges/quillbrook-preserve/              the refuge is the parent
          refuge.yaml
          tracks/otter-loop/                      the track is the child
            track.yaml

        start="parent"   (refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)
        start="child"    (track-otter-loop)-[HAS_TRACK]->(refuge-quillbrook)

    It stands in the `parent_edges` of the child's manifest, or in
    `GraphRules.nesting` for every pair that no manifest names.

    `parent`
        Which parents the rule is for, in the forms of `EdgeRule.target`.
        Without one, any parent.

    `props`
        Properties of the relationship: a mapping, or a function
        ``(ctx, parent)`` that returns one, where `parent` is `ctx.parent`.
    """

    type: str
    _: KW_ONLY
    parent: Target = None
    start: str | None = None  # has to be given, and the check says what to write
    props: Mapping[str, Value] | Callable[..., Mapping[str, Value]] | None = field(
        default=None,
        hash=False,
    )

    def __post_init__(self) -> None:
        if not is_plain_name(self.type):
            raise ValueError(f"ParentEdge: type must be {PLAIN_NAME}, got {shown(self.type)}")

        _keep_plain(self, "type")
        owner = f'ParentEdge("{self.type}")'
        _require(owner, "parent", gate_problem(self.parent))

        if self.start not in ("parent", "child"):
            raise ValueError(
                f'{owner}: start must be "parent", for (parent)-[{self.type}]->(record), or "child", for '
                f"(record)-[{self.type}]->(parent), got {shown(self.start)}"
            )

        if self.props is None:
            return

        if not isinstance(self.props, Mapping):
            _require(owner, "props", call_problem(self.props, "ctx", "parent"))

            return

        _require(owner, "props", names_problem(list(self.props)))

        for name, value in self.props.items():
            _require(owner, "props", property_problem(name))
            _require(owner, f"props[{name!r}]", value_problem(value))

        object.__setattr__(self, "props", frozen_props(self.props))


# --- the key of a node --------------------------------------------------------


@dataclass(frozen=True)
class FieldIdentity:
    """The key of a node is a field of its record::

        id: refuge-quillbrook        identity = FieldIdentity("id")

    The node keeps its key when the file or the folder moves. An edit of the
    field gives another node: the old one is deleted and a new one created. A
    reference to the record holds its key or its path.

    ``within_parent=True`` is for a field that is unique inside one record
    alone, such as a number. The key starts with that of the record around it,
    as in `refuge-quillbrook/2` for::

        refuges/quillbrook-preserve/      id: refuge-quillbrook
          tracks/otter-loop.yaml          number: 2
                                          identity = FieldIdentity("number", within_parent=True)

    The record around is the nearest folder above that is a record, of any
    kind, whatever `parent_edges` names. A record in no such folder is an
    error, and one that moves into another record becomes another node.

    All kinds inside one record share one range of keys, so a second numbered
    kind writes its field as `sign-1`. A key is a place here: when the numbers
    move, another record takes over the key and its node."""

    field: str
    _: KW_ONLY
    within_parent: bool = False

    def __post_init__(self) -> None:
        _require("FieldIdentity", "field", key_field_problem(self.field))
        _keep_plain(self, "field")

        if not isinstance(self.within_parent, bool):
            raise ValueError(
                f'FieldIdentity("{self.field}"): within_parent must be True or False, got '
                f"{shown(self.within_parent)}"
            )


@dataclass(frozen=True)
class PathIdentity:
    """The key of a node is the path of its file or folder, such as
    `refuges/quillbrook.yaml`. A record that moves becomes another node. A
    reference to the record holds its path."""


# --- the classes that a repository extends ------------------------------------


class GraphRules:
    """The rules of the graph as a whole. A repository declares one subclass,
    in any module under `manifests/`::

        from graphstage import GraphRules


        class Graph(GraphRules):
            ignore_paths = ("lookups/**", ".github/**")

    A class with a docstring alone takes every default.

    `ignore_paths`
        Patterns for data files that are no part of the graph, such as the
        configuration of other tools. A pattern is a path from the root of the
        repository, in which ``*`` stays inside one folder and ``**`` crosses
        folders. A data file that no manifest takes and no pattern covers
        gives a warning.

    `nesting`
        The relationship between a record and the record whose folder it lies
        in, for a pair that no `ParentEdge` and no `node.refer` of the child's
        manifests names. By default ``(parent)-[PARENT_OF]->(child)``.
        ``"fail"`` makes such a pair an error, and ``"ignore"`` gives it no
        relationship.

    `relationship_types`
        The relationship types of the graph, such as ``("HAS_TRACK",
        "NEAR")``, with the type that `nesting` gives. Any other type is then
        an error. By default every type is allowed.

    `node_labels`
        The labels that `node.label` may give besides those that manifests
        declare. By default it may give any label.

    `foreign_relationships`
        What a load does with a node that is to be deleted and that has
        relationships of other programs. ``"fail"``, the default, refuses the
        load and lists them. ``"detach"`` deletes them with the node.
    """

    ignore_paths: ClassVar[Sequence[str]] = ()
    nesting: ClassVar[ParentEdge | str] = ParentEdge("PARENT_OF", start="parent")
    relationship_types: ClassVar[Sequence[str] | None] = None
    node_labels: ClassVar[Sequence[str] | None] = None
    foreign_relationships: ClassVar[str] = "fail"


class NodeManifest:
    """The rules of one kind of node: which records are of this kind, and what
    each of them gives the graph::

        class Tracks(NodeManifest):
            label = "Track"
            identity = FieldIdentity("id")
            layout = Folder("track.yaml")
            edges = [EdgeRule("surface", "HAS_SURFACE", target="surfaces")]
            parent_edges = [ParentEdge("HAS_TRACK", parent=Label("Refuge"), start="parent")]

    A field that holds a value, or a list of values of one type, becomes a
    property of the node. One that holds a mapping needs `flatten`, an
    `EdgeRule` with `key_from` or for a field in the mapping, a `project`
    method, or its name in `ignore_fields`. One that holds a list of mappings
    needs an `EdgeRule` with `key_from`, `project` or `ignore_fields`.

    A field without a rule that holds the path of a data file of another
    record, as in ``guide: people/fern.yaml``, also gives a relationship named
    after the field, here `GUIDE`. A list of paths, a path in a mapping and the
    path of a folder are plain text without an `EdgeRule`.

    A record that several manifests take is one node, with the labels of all
    of them.

    `label`, `labels`
        The label of the nodes, or several: ``labels = ("Place", "Refuge")``.
        A manifest sets one of the two.

    `identity`
        Where the key of a node comes from: ``FieldIdentity("id")`` or
        ``PathIdentity()``. ``None``, the default, is for a manifest that adds
        a label to records which another manifest gives a key.

    `layout`
        The form of a record: ``File()``, the default with an `identity`,
        ``Folder(...)``, or ``any_of(File(), Folder(...))`` for a kind that
        has both.

    A manifest with neither is asked about every record that another manifest
    takes, a file as well as a folder, and adds its label where `matches`
    returns ``True``::

        class Seasonal(NodeManifest):
            label = "Seasonal"

            def matches(self, ctx):
                return "season" in ctx.data()

    `edges`
        A list of `EdgeRule`, for relationships that a field gives.

    `parent_edges`
        A list of `ParentEdge`, for the relationship with the record around
        this one. The first rule that fits the parent applies, and
        `GraphRules.nesting` when none does.

    `parent_required`
        ``True`` makes a record that lies in no other record an error. A
        method ``(self, ctx)`` answers for each record.

    `flatten`
        Fields that hold a mapping whose values become properties:
        ``flatten = ("address",)`` gives `address_street` and `address_village`.
        ``flatten = {"address": "home_"}`` sets another prefix and gives
        `home_street`, and ``{"address": ""}`` gives `street`. A mapping inside
        the mapping is taken too, as in `address_gate_code`.

    `ignore_fields`
        Fields that are left out of the graph on purpose. In
        ``("notes", "address.floor", "sources[].url")`` the second is a field
        of the mapping `address`, and the third is the field `url` of each
        entry of the list `sources`. A field that a rule reads still gives its
        relationship, and only the property goes.

    A base class that is no kind of node says so, and sets no label::

        class Record(NodeManifest, abstract=True):
            identity = FieldIdentity("id")


        class Agencies(Record):
            label = "Agency"
    """

    label: ClassVar[str | None] = None
    labels: ClassVar[Sequence[str] | None] = None
    identity: ClassVar[FieldIdentity | PathIdentity | None] = None
    layout: ClassVar[File | Folder | AnyOf | None] = None
    edges: ClassVar[Sequence[EdgeRule]] = ()
    parent_edges: ClassVar[Sequence[ParentEdge]] = ()
    parent_required: ClassVar[bool | Callable[..., bool]] = False
    flatten: ClassVar[Sequence[str] | Mapping[str, str]] = ()
    ignore_fields: ClassVar[Sequence[str]] = ()

    def __init_subclass__(cls, *, abstract: bool = False) -> None:
        super().__init_subclass__()

        if abstract:
            type.__setattr__(cls, _ABSTRACT, True)

    def matches(self, ctx: SourceContext) -> bool:
        """Whether a record is of this kind. Returns ``True`` or ``False``::

            def matches(self, ctx):
                return ctx.path.startswith("agencies/")

        `ctx.path` is the path of the file or the folder from the root of the
        repository, and `ctx.data()` returns its fields.

        A manifest with a ``Folder(...)`` alone takes every folder with the
        marker, and can define it to turn some of them down. Any other has to
        define it."""
        return True

    def project(self, ctx: SourceContext, node: Node) -> None:
        """What the record gives the node. By default each field of the record
        becomes a property. A manifest defines it to compute a value or to
        read a part of the record that has another form::

            def project(self, ctx, node):
                super().project(ctx, node)
                record = ctx.data()
                node.set("length_miles", record["length_km"] / 1.609, at="length_km")

                if record.get("seasonal") is True:
                    node.label("Seasonal")

        The rules in `edges` and `parent_edges` apply in either case."""
        from .node import take_the_fields

        take_the_fields(node)


_ABSTRACT = "_graphstage_abstract"


def is_abstract(cls: type) -> bool:
    """Whether a class was declared with `abstract=True`. Its subclasses were
    not, unless they say so too."""
    return vars(cls).get(_ABSTRACT, False)
