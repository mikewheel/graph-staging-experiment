"""The rules of a commit, and the checks of what its classes declare.

`Rules` is what the compiler reads. `declared_rules` gives its fields from the
classes that `loader.py` found in the modules under `manifests/`, and notes
every problem of these classes, so that one run reports them all.
"""

from __future__ import annotations

import re
import types
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from .gitio import MANIFESTS, is_data_name
from .manifest import (
    NO_BACKTICK,
    PLAIN_NAME,
    AnyOf,
    EdgeRule,
    FieldIdentity,
    File,
    Folder,
    GraphRules,
    Label,
    NodeManifest,
    ParentEdge,
    PathIdentity,
    call_problem,
    choice_problem,
    field_problem,
    gate_problem,
    is_abstract,
    is_plain_name,
    names_problem,
    property_problem,
)
from .ops import CompileError
from .text import close_to, failure, near, shown

"""
What a rule can raise that is reported as an error of the commit. `sys.exit()`
in a manifest would otherwise end the program that compiles.
"""
RAISED_BY_RULES = (Exception, SystemExit, GeneratorExit)


@dataclass(frozen=True)
class Gate:
    """The nodes that a `target` or a `parent` takes. `any` holds the
    alternatives, and a node passes when it carries every label of one of
    them. `text` names the gate in messages, such as "Refuge or Reserve"."""

    text: str
    any: tuple[frozenset[str], ...]

    def passes(self, labels: Iterable[str]) -> bool:
        carried = frozenset(labels)

        return any(
            alternative <= carried
            for alternative in self.any
        )


@dataclass(frozen=True)
class Loaded:
    """One manifest and what it declares.

    `dataset` is the path of its module below `manifests/` without `.py`, and
    the name that a `target` uses: `reserves/refuges` for
    `manifests/reserves/refuges.py`. `name` is that of the class in the module,
    and `qualname` the dataset, a dot and that name.

    The compiler reads the declarations here, and from `manifest` only the
    methods. An attribute of the instance can be a property that answers
    differently each time."""

    dataset: str
    name: str
    qualname: str
    manifest: NodeManifest
    labels: frozenset[str]
    identity: FieldIdentity | PathIdentity | None
    file: bool  # its layout takes a data file
    folder: Folder | None  # its layout takes a folder
    edges: tuple[EdgeRule, ...]
    parent_edges: tuple[ParentEdge, ...]
    parent_required: bool | Callable[[object], object]  # a method takes the context
    flatten: Mapping[str, str]  # from a field to the prefix of its properties
    ignore_fields: tuple[str, ...]
    projects: bool  # it defines `project`
    holders: Mapping[str, str]  # from an attribute to the class that holds it, as in `manifests/refuges.py: Refuges`

    @property
    def path(self) -> str:
        """The path of its module, such as `manifests/reserves/refuges.py`."""
        return f"{MANIFESTS}/{self.dataset}.py"

    @property
    def follows(self) -> bool:
        """Whether it has no identity and no layout. It is asked about the
        records that other manifests take, and makes none itself."""
        return not self.file and self.folder is None


@dataclass(frozen=True)
class Rules:
    """The rules of one commit: its manifests, in the order of the paths and
    then of their definitions, and what its `GraphRules` class declares.

    `id` is a digest of the manifests and of what they run on. Two commits
    with one id give equal records equal nodes. `gates` holds each `target`
    and each `parent` of the declared rules, as written, with its gate."""

    manifests: tuple[Loaded, ...]
    ignore_paths: tuple[str, ...]
    nesting: ParentEdge | str
    relationship_types: frozenset[str] | None
    node_labels: frozenset[str] | None
    foreign_relationships: str
    id: str
    gates: dict[object, Gate]

    @property
    def nests_keys(self) -> bool:
        """Whether a key can start with that of the record around."""
        return any(
            isinstance(loaded.identity, FieldIdentity) and loaded.identity.within_parent
            for loaded in self.manifests
        )

    def gate(self, written: object) -> Gate | None:
        """The gate of a `target` as a rule writes it, and None for a target
        that takes any node. Raises ValueError for one that cannot work, which
        `node.refer` can be given while a rule runs."""
        problem = gate_problem(written)

        if problem is not None:
            raise ValueError(f"target {problem}")

        if written is not None and written not in self.gates:
            try:
                self.gates[written] = _gate(written, self.manifests, self.node_labels)
            except _Refused as exc:
                raise ValueError(f"target {exc}") from None

        return self.gates.get(written)


def raised_at(exc: BaseException) -> str | None:
    """The line of a manifest module at which an exception was raised, such as
    `manifests/refuges.py:12`, or None for one that passed through none. When
    several lines called one another, it is the last."""
    place = None
    trace = exc.__traceback__

    while trace is not None:
        path = path_of_code(trace.tb_frame.f_code.co_filename)
        place = place if path is None else f"{path}:{trace.tb_lineno}"
        trace = trace.tb_next

    if place is None and isinstance(exc, SyntaxError):
        path = path_of_code(exc.filename)
        place = path and f"{path}:{exc.lineno}"

    return place


def path_of_code(filename: str | None) -> str | None:
    """The path of the manifest module that code was compiled from. Python
    looks for no source file under a name in angle brackets, so a traceback
    shows no line of the working directory."""
    if filename is None or not filename.startswith(f"<{MANIFESTS}/"):
        return None

    return filename[1:-1]


# --- the classes that a commit declares ---------------------------------------


@dataclass
class Declared:
    """The classes that the manifest modules of a commit declare, and the
    problems found so far.

    `classes` holds the path of the module, the name and the class of each, in
    the order of the paths and then of the definitions. `incomplete` holds the
    path of each module that may declare something that is not at hand."""

    classes: list[tuple[str, str, type]] = field(default_factory=list)
    incomplete: set[str] = field(default_factory=set)
    errors: list[CompileError] = field(default_factory=list)

    def refuse(
        self,
        path: str,
        detail: str,
        rule: str | None = None,
    ) -> None:
        """Note a problem of a module, once."""
        error = CompileError("MANIFEST_LOAD_ERROR", path, detail, file=path, rule=rule)

        if error not in self.errors:
            self.errors.append(error)

    def refuse_attribute(
        self,
        path: str,
        name: str,
        attribute: str,
        problem: str,
    ) -> None:
        """Note a problem of an attribute of a class."""
        self.refuse(path, f"{name}.{attribute} {problem}", _qualname(path, name))


def dataset_of(path: str) -> str:
    """The path of a manifest module below `manifests/`, without `.py`."""
    return path.removeprefix(f"{MANIFESTS}/").removesuffix(".py")


def _qualname(path: str, name: str) -> str:
    return f"{dataset_of(path)}.{name}"


def declared_by(cls: type, name: str) -> object:
    """What the nearest class in the bases of `cls` holds under a name, as it
    stands in the body of that class. None when no class holds it."""
    return next(
        (
            vars(base)[name]
            for base in cls.__mro__
            if name in vars(base)
        ),
        None,
    )


# --- what the classes declare -------------------------------------------------


class _Refused(Exception):
    """What is wrong with a declaration, as the rest of a sentence that starts
    with its name."""


def _refuse(problem: str | None) -> None:
    if problem is not None:
        raise _Refused(problem)


"""
One function for each kind of declaration. Each takes the value as written and
returns it in the one form that the compiler reads, or raises `_Refused`.
"""


def _one_of(*choices: str) -> Callable[[object], str]:
    def check(value: object) -> str:
        _refuse(choice_problem(value, *choices))

        return value

    return check


def _names(value: object) -> tuple[str, ...]:
    """The names as plain strings. A member of a string enum equals its value
    and prints as something else."""
    _refuse(names_problem(value))

    return tuple(map(str.__str__, value))


def _paths(value: object) -> tuple[str, ...]:
    """Names of fields, and paths such as `sources[].url`, in which `[]` leads
    to a field of each entry. A path with a dot too many passes, because the
    own name of a field can end with one, as in `contact.Tel.`."""
    paths = _names(value)

    for path in paths:
        listed = re.fullmatch(r"(.+?)(?:\[\])+", path)

        if listed:
            raise _Refused(f"holds {path!r}; write {listed[1]!r}, also for a field that holds a list")

    return paths


def _patterns(value: object) -> tuple[str, ...]:
    """A pattern has to be able to cover a data file by its path from the root
    of the repository. One in the style of a `.gitignore` covers none."""
    patterns = _names(value)

    for pattern in patterns:
        last = pattern.rpartition("/")[2]

        if pattern.startswith(("/", "./")) or not ("*" in last or is_data_name(last)):
            raise _Refused(
                f"holds {shown(pattern)}, which covers no data file; a pattern is a path from the "
                'root of the repository, such as "lookups/**" or "lookups/regions.yaml"'
            )

    return patterns


def _plain_names(value: object) -> frozenset[str] | None:
    if value is None:
        return None

    for name in _names(value):
        if not is_plain_name(name):
            raise _Refused(f"holds {shown(name)}, and each has to be {PLAIN_NAME}")

    return frozenset(map(str.__str__, value))


def _label(value: object) -> str | None:
    if value is None:
        return None

    if isinstance(value, (tuple, list)):
        raise _Refused(f"holds one label, got {shown(value)}; `labels` takes several")

    if not is_plain_name(value):
        raise _Refused(f"must be {PLAIN_NAME}, got {shown(value)}")

    return str.__str__(value)


def _identity(value: object) -> FieldIdentity | PathIdentity | None:
    if value is None or type(value) in (FieldIdentity, PathIdentity):
        return value

    raise _Refused(f'must be FieldIdentity("id"), PathIdentity() or None, got {shown(value)}')


def _layout(value: object) -> tuple[bool, Folder | None] | None:
    """Whether a layout takes a data file, and the folder that it takes. None
    for a manifest that sets no layout."""
    if value is None:
        return None

    forms = value.alternatives if isinstance(value, AnyOf) else (value,)
    folders = [
        form
        for form in forms
        if isinstance(form, Folder)
    ]
    takes_a_file = any(
        isinstance(form, File)
        for form in forms
    )

    if not folders and not takes_a_file:
        raise _Refused(
            'must be File(), Folder("refuge.yaml", ...) or any_of(File(), Folder(...)), got '
            f"{shown(value)}"
        )

    return takes_a_file, folders[0] if folders else None


def _list_of(kind: type) -> Callable[[object], tuple]:
    def check(value: object) -> tuple:
        name = kind.__name__

        if isinstance(value, kind):
            raise _Refused(f"is one {name}; write a list, as in [{name}(...)]")

        if not isinstance(value, (list, tuple)):
            raise _Refused(f"must be a list of {name}, got {shown(value)}")

        for rule in value:
            if not isinstance(rule, kind):
                raise _Refused(f"must be a list of {name}, and holds {shown(rule)}")

        return tuple(value)

    return check


def _prefixes(value: object) -> Mapping[str, str]:
    is_a_mapping = isinstance(value, Mapping)
    names = _names(list(value) if is_a_mapping else value)

    for name in names:
        outer = re.split(r"\.|\[\d*\]", name)[0]  # of a path into a field

        if outer and outer != name:
            raise _Refused(
                f"names the field {name!r}; write {outer!r}, which takes each mapping in it too. For a mapping in the "
                "entries of a list, write its values as fields of the entry, such as since_year, and name them in "
                "props_from. `project` reads a field whose own name holds a dot or a bracket"
            )

        _refuse(field_problem(name))

    prefixes = list(value.values()) if is_a_mapping else [
        f"{name}_"
        for name in names
    ]

    for name, prefix in zip(names, prefixes):
        if not isinstance(prefix, str):
            raise _Refused(f"must give each field a prefix that is text, got {shown(value)}")

        if property_problem(f"{prefix}x") is not None:
            raise _Refused(f"gives the values in {name!r} the prefix {prefix!r}, and {NO_BACKTICK}")

    return types.MappingProxyType(dict(zip(names, map(str.__str__, prefixes))))


def _nesting(value: object) -> ParentEdge | str:
    if value in ("fail", "ignore"):
        return value

    if not isinstance(value, ParentEdge):
        raise _Refused(
            'must be a rule such as ParentEdge("PARENT_OF", start="parent"), "fail" or "ignore", got '
            f"{shown(value)}"
        )

    if value.parent is not None:
        raise _Refused(
            "has a parent, and it speaks for every pair that no manifest names; a rule for one "
            "kind of parent belongs in the parent_edges of the child's manifest"
        )

    return value


def _method(name: str, *arguments: str) -> Callable[[object], object]:
    def check(value: object) -> object:
        problem = call_problem(value, *arguments)

        if problem is not None:
            raise _Refused(f"{problem}; write `def {name}({', '.join(('self', *arguments))})`")

        return value

    return check


def _yes_no_or_method(value: object) -> object:
    if isinstance(value, bool):
        return value

    if not callable(value):
        raise _Refused(f"must be True, False or a method (self, ctx), got {shown(value)}")

    return _method("parent_required", "ctx")(value)


_METHODS = ("matches", "project", "parent_required")
_ATTRIBUTES = (
    "label",
    "labels",
    "identity",
    "layout",
    "edges",
    "parent_edges",
    "parent_required",
    "flatten",
    "ignore_fields",
)
_ARGUMENTS = {
    "key_from": "EdgeRule",
    "type_from": "EdgeRule",
    "props_from": "EdgeRule",
    "position_as": "EdgeRule",
    "on_missing": "EdgeRule",
    "incoming": "EdgeRule",
    "within_parent": "FieldIdentity",
    "into": "Part",
    "optional": "Part",
}  # names that a rule or a file of a layout takes, and no manifest
_SETTINGS = {
    "ignore_paths": _patterns,
    "nesting": _nesting,
    "relationship_types": _plain_names,
    "node_labels": _plain_names,
    "foreign_relationships": _one_of("fail", "detach"),
}


class _Declaration:
    """A class of rules, made once, whose attributes are each read once: one
    can be a property that answers differently each time."""

    def __init__(
        self,
        path: str,
        name: str,
        cls: type,
        declared: Declared,
    ):
        self.path = path
        self.name = name
        self.cls = cls
        self.declared = declared
        self.sound = True
        self.refused: set[str] = set()  # attributes with a problem
        self.instance = None

        try:
            self.instance = cls()
        except RAISED_BY_RULES as exc:
            self.sound = False
            declared.incomplete.add(path)
            declared.refuse(
                path,
                f"{name} could not be instantiated: {failure(exc)}",
                _qualname(path, name),
            )

    def read(
        self,
        attribute: str,
        check: Callable[[object], object],
    ) -> object:
        """The value of an attribute in the form that `check` gives it, or
        None after noting what is wrong with it."""
        try:
            return check(getattr(self.instance, attribute))
        except _Refused as exc:
            self.refuse(attribute, str(exc))
        except RAISED_BY_RULES as exc:
            self.refuse(attribute, f"raised {failure(exc)}")

        return None

    def refuse(self, attribute: str, problem: str) -> None:
        """Note a problem at the class that holds the attribute, so that a
        mistake in a base class is one problem and not one for each class that
        extends it."""
        self.declared.refuse_attribute(*self.holder(attribute), attribute, problem)
        self.sound = False
        self.refused.add(attribute)

    def lacks(self, problem: str, *attributes: str) -> None:
        """Note that the class lacks the first of these attributes, unless
        that can follow from a mistake in one of them that is noted already: a
        misspelled name, or a value that was refused."""
        misspelled = {
            meant
            for base in self.cls.__mro__
            for meant in _misspelled(base).values()
        }
        self.sound = False

        if self.refused.union(misspelled).isdisjoint(attributes):
            self.refuse(attributes[0], problem)

    def holder(self, attribute: str) -> tuple[str, str]:
        """The path and the name of the class of the commit that sets an
        attribute, which can be a base of this one."""
        if attribute not in getattr(self.instance, "__dict__", {}):
            for base in self.cls.__mro__:
                for path, name, cls in self.declared.classes:
                    if cls is base and attribute in vars(base):
                        return path, name

        return self.path, self.name


def declared_rules(declared: Declared) -> dict[str, object]:
    """The fields of the `Rules` that the classes declare, apart from the id.
    They serve when `declared.errors` is empty afterwards. Every check runs
    also when an earlier one has found a problem."""
    for path, name, cls in declared.classes:
        _check_the_names(path, name, cls, declared)

    settings = _settings(declared)
    manifests = tuple(
        loaded
        for path, name, cls in declared.classes
        if issubclass(cls, NodeManifest)
        and (loaded := _loaded(path, name, cls, declared)) is not None
    )
    _check_the_layouts(manifests, declared)
    _check_the_types(manifests, settings, declared)
    gates = _checked_gates(manifests, settings, declared)

    return {**settings, "manifests": manifests, "gates": gates}


def _check_the_names(
    path: str,
    name: str,
    cls: type,
    declared: Declared,
) -> None:
    """Refuse an attribute that states a rule under a name which graphstage
    does not read. It would be the author's own, and the rule would be missing
    without a message."""
    problems_of = _unknown_settings if issubclass(cls, GraphRules) else _lost_attributes
    others = {
        other
        for _, _, other in declared.classes
        if other is not cls
    }

    for owner in cls.__mro__:
        if owner in others:
            continue

        for attribute, problem in problems_of(owner):
            declared.refuse_attribute(path, name, attribute, problem)


def _unknown_settings(owner: type) -> Iterator[tuple[str, str]]:
    """Every name in the body of a GraphRules class that is none of its
    settings, apart from those that start with an underscore."""
    for attribute in vars(owner):
        if attribute.startswith("_") or attribute in _SETTINGS:
            continue

        close = near(attribute, _SETTINGS)
        known = f"{close} is one" if close else f"the settings are {', '.join(_SETTINGS)}"

        yield attribute, f"is no setting of GraphRules; {known}"


def _lost_attributes(owner: type) -> Iterator[tuple[str, str]]:
    """The names in the body of a manifest class that are misspelled, and
    those that belong to GraphRules or to a rule."""
    for attribute, close in _misspelled(owner).items():
        yield attribute, (
            f"is no attribute of a manifest, and {close} is; a helper of your own needs another "
            "name"
        )

    for attribute, value in vars(owner).items():
        if _is_a_method(value):
            continue

        if attribute in _SETTINGS:
            yield attribute, "is a setting of the class that extends GraphRules, and of no manifest"
        elif attribute in _ARGUMENTS:
            kind = _ARGUMENTS[attribute]

            yield attribute, f"is an argument of {kind}, and no attribute of a manifest; give it to each {kind}(...)"


def _misspelled(owner: type) -> dict[str, str]:
    """The names in the body of a manifest class that are close to one that
    graphstage reads, each with that one. A method is compared with the
    methods of a manifest, and any other value with its attributes."""
    found = {}

    for attribute, value in vars(owner).items():
        if attribute.startswith("_") or attribute in _ATTRIBUTES:
            continue

        close = near(attribute, _METHODS if _is_a_method(value) else _ATTRIBUTES)

        if close is not None:
            found[attribute] = close

    return found


def _is_a_method(value: object) -> bool:
    return isinstance(value, (types.FunctionType, staticmethod, classmethod))


def _settings(declared: Declared) -> dict[str, object]:
    """What the one GraphRules class of the commit declares, by the names of
    its attributes. Empty when there is none, and when there are several.

    A class that another class of the commit extends is a base and declares
    nothing itself."""
    classes = [
        (path, name, cls)
        for path, name, cls in declared.classes
        if issubclass(cls, GraphRules)
    ]
    extended = {
        base
        for _, _, cls in classes
        for base in cls.__mro__[1:]
    }
    found = [
        each
        for each in classes
        if each[2] not in extended
    ]

    if len(found) == 1:
        declaration = _Declaration(*found[0], declared)

        if declaration.instance is not None:
            return _read_settings(declaration)
    elif found:
        listed = " and ".join(
            f"{name} in {path}"
            for path, name, _ in found
        )
        path = found[1][0]
        declared.incomplete.add(path)
        declared.refuse(
            path,
            f"declares GraphRules a second time: {listed}; a repository has one such class, so "
            "move the settings of both into it",
        )
    elif not declared.incomplete:  # A module that did not load can be the one that declares them.
        declared.refuse(
            MANIFESTS,
            "no module declares the rules of the graph as a whole; write `from graphstage import "
            "GraphRules` and `class Graph(GraphRules): pass` in one, such as manifests/graph.py",
        )

    return {}


def _read_settings(declaration: _Declaration) -> dict[str, object]:
    settings = {"node_labels": declaration.read("node_labels", _plain_names)}

    if not declaration.sound:  # A target can name a label that the list was to hold.
        declaration.declared.incomplete.add(declaration.path)

    for name, check in _SETTINGS.items():
        if name not in settings:
            settings[name] = declaration.read(name, check)

    nesting, allowed = settings["nesting"], settings["relationship_types"]

    if isinstance(nesting, ParentEdge) and allowed is not None and nesting.type not in allowed:
        declaration.refuse(
            "nesting",
            f"gives relationships {_unlisted(nesting.type, allowed)}; list it, or set nesting to a "
            'ParentEdge with a listed type, to "fail" or to "ignore"',
        )

    return settings


def _loaded(
    path: str,
    name: str,
    cls: type[NodeManifest],
    declared: Declared,
) -> Loaded | None:
    """A manifest with its declarations checked. None for a class with
    `abstract=True`, which is no manifest, and for one without labels. Where
    another declaration has a problem, None or nothing stands in its place,
    so that the checks of what manifests declare together still run."""
    if is_abstract(cls):
        for attribute in ("label", "labels"):
            if declared_by(cls, attribute) is not None:
                declared.refuse_attribute(
                    path,
                    name,
                    attribute,
                    "is set, and a class with abstract=True puts no label on a node; set it on the "
                    "classes that extend this one",
                )

        return None

    declaration = _Declaration(path, name, cls, declared)

    if declaration.instance is None:
        return None

    labels = _labels(declaration)

    if labels is None:
        declared.incomplete.add(path)

    read = declaration.read
    matches = read("matches", _method("matches", "ctx"))
    project = read("project", _method("project", "ctx", "node"))
    identity = read("identity", _identity)
    layout = read("layout", _layout)
    takes_a_file, folder = layout or (identity is not None, None)
    found = Loaded(
        dataset=dataset_of(path),
        name=name,
        qualname=_qualname(path, name),
        manifest=declaration.instance,
        labels=labels,
        identity=identity,
        file=takes_a_file,
        folder=folder,
        edges=read("edges", _list_of(EdgeRule)) or (),
        parent_edges=read("parent_edges", _list_of(ParentEdge)) or (),
        parent_required=read("parent_required", _yes_no_or_method),
        flatten=read("flatten", _prefixes),
        ignore_fields=read("ignore_fields", _paths),
        projects=getattr(project, "__func__", None) is not NodeManifest.project,
        holders=types.MappingProxyType({
            attribute: ": ".join(declaration.holder(attribute))
            for attribute in _ATTRIBUTES
        }),
    )

    if getattr(matches, "__func__", None) is NodeManifest.matches:
        _require_matches(declaration, found, has_a_layout=layout is not None)

    return found if labels else None


_BY_ITS_PATH = '`def matches(self, ctx)` with `return ctx.path.startswith("refuges/")`'


def _require_matches(
    declaration: _Declaration,
    loaded: Loaded,
    has_a_layout: bool,
) -> None:
    """Note a missing `matches`, which every manifest needs apart from one
    whose records are all folders."""
    if loaded.file and has_a_layout:
        declaration.lacks(
            "is missing, and a manifest whose layout takes a data file says which files are its records, such as "
            f"{_BY_ITS_PATH}",
            "matches",
        )
    elif loaded.file:
        declaration.lacks(
            "is missing, and a kind without a layout has data files as its records and says which ones, such as "
            f'{_BY_ITS_PATH}. A kind whose records are folders has `layout = Folder("refuge.yaml")` and needs no '
            "`matches`",
            "matches",
            "layout",
        )
    elif loaded.follows:
        declaration.lacks(
            "is missing, and a manifest without an identity and a layout says which records of other manifests get "
            'its label, such as `def matches(self, ctx)` with `return "season" in ctx.data()`. A kind of node of its '
            'own has an identity, such as FieldIdentity("id")',
            "matches",
            "layout",
            "identity",
        )


def _labels(declaration: _Declaration) -> frozenset[str] | None:
    """The labels of a manifest, from the one of `label` and `labels` that it
    sets, or None after noting what is wrong with them. They are the first
    attributes to be read."""
    label = declaration.read("label", _label)
    labels = declaration.read("labels", _plain_names)

    if label is not None and labels is not None:
        declaration.refuse(
            "labels",
            "is set, and so is label; set one of the two (`label = None` takes back one that a "
            "base class sets)",
        )
    elif label is None and not labels and declaration.sound:
        declaration.lacks(
            'is missing; write label = "Refuge", or labels = ("Place", "Refuge"). A base class '
            f"that is no manifest is a `class {declaration.name}(NodeManifest, abstract=True)`",
            "label",
            "labels",
        )

    return (labels or frozenset([label])) if declaration.sound else None


# --- what the manifests declare together --------------------------------------


def _each_rule(
    manifests: tuple[Loaded, ...],
) -> Iterator[tuple[Loaded, str, EdgeRule | ParentEdge]]:
    """Every EdgeRule and ParentEdge once, with its manifest and the name by
    which messages call it. Classes that extend one base share its rules."""
    seen = set()

    for loaded in manifests:
        for attribute in ("edges", "parent_edges"):
            for rule in getattr(loaded, attribute):
                if id(rule) in seen:
                    continue

                seen.add(id(rule))
                arguments = ", ".join(
                    f'"{argument}"'
                    for argument in (getattr(rule, "field", None), rule.type)
                    if argument is not None
                )
                called = f"{type(rule).__name__}({arguments})"

                yield loaded, f"{loaded.name}.{attribute}: {called}", rule


def _check_the_layouts(
    manifests: tuple[Loaded, ...],
    declared: Declared,
) -> None:
    """Refuse two manifests that name one marker and give one file of its
    folder two meanings."""
    named: dict[tuple[str, str], tuple[str, Loaded]] = {}

    for loaded in manifests:
        if loaded.folder is None:
            continue

        marker = loaded.folder.marker
        meanings = {
            name: f'Ignored("{name}")'
            for name in loaded.folder.ignored
        }

        for part in loaded.folder.parts:
            into = f', into="{part.into}"' if part.into else ""
            meanings[part.name] = f'Part("{part.name}"{into})'

        for name, meaning in meanings.items():
            first, other = named.setdefault((marker, name), (meaning, loaded))

            if meaning != first:
                declared.refuse(
                    loaded.path,
                    f"{loaded.qualname} has {meaning} in the layout of {marker}, and "
                    f"{other.qualname} has {first}; manifests with one marker name a file the "
                    "same way",
                    loaded.qualname,
                )


def _check_the_types(
    manifests: tuple[Loaded, ...],
    settings: dict[str, object],
    declared: Declared,
) -> None:
    """Refuse a rule whose relationship type `relationship_types` leaves
    out."""
    allowed = settings.get("relationship_types")

    if allowed is None:
        return

    for loaded, called, rule in _each_rule(manifests):
        if rule.type is not None and rule.type not in allowed:
            declared.refuse(
                loaded.path,
                f"{called} gives relationships {_unlisted(rule.type, allowed)}",
                loaded.qualname,
            )


def _unlisted(type_: str, allowed: frozenset[str]) -> str:
    return f"of the type {type_}, which relationship_types leaves out{close_to(type_, allowed)}"


def _checked_gates(
    manifests: tuple[Loaded, ...],
    settings: dict[str, object],
    declared: Declared,
) -> dict[object, Gate]:
    """The gate of each `target` and `parent`. A name that a module with a
    problem of its own may declare is not reported as missing."""
    gates: dict[object, Gate] = {}
    incomplete = set(map(dataset_of, declared.incomplete))

    for loaded, called, rule in _each_rule(manifests):
        argument = "target" if isinstance(rule, EdgeRule) else "parent"
        written = getattr(rule, argument)

        if written is None:
            continue

        try:
            gates[written] = _gate(written, manifests, settings.get("node_labels"), incomplete)
        except _Refused as exc:
            declared.refuse(loaded.path, f"{called}: {argument} {exc}", loaded.qualname)

    return gates


def _gate(
    written: object,
    manifests: tuple[Loaded, ...],
    node_labels: frozenset[str] | None,
    incomplete: Iterable[str] = (),
) -> Gate:
    """The gate that a target stands for. `incomplete` names the modules whose
    manifests are not all at hand."""
    each = written.alternatives if isinstance(written, AnyOf) else (written,)
    found, problems = [], []

    for one in each:
        try:
            found.extend(_alternatives(one, manifests, node_labels, incomplete))
        except _Refused as exc:
            problems.append(str(exc))

    _refuse("; ".join(problems) or None)
    found = list(dict.fromkeys(found))
    text = " or ".join(
        ":".join(sorted(labels))
        for labels in found
    )

    return Gate(text, tuple(found))


def _alternatives(
    one: object,
    manifests: tuple[Loaded, ...],
    node_labels: frozenset[str] | None,
    incomplete: Iterable[str],
) -> list[frozenset[str]]:
    """The sets of labels that a manifest class, a `Label` or the name of a
    module stands for."""
    labels = {
        label
        for loaded in manifests
        for label in loaded.labels
    }

    if isinstance(one, Label):
        known = labels | (node_labels or set())

        if one.name not in known and not incomplete:
            raise _Refused(
                f'Label("{one.name}") names a label that no manifest gives and that node_labels '
                f"does not list{close_to(one.name, known)}"
            )

        return [frozenset([one.name])]

    if isinstance(one, str):
        found = [
            loaded.labels
            for loaded in manifests
            if loaded.dataset == one
        ]

        if not found and one not in incomplete:
            is_a_label = f'; {one} is a label, which is Label("{one}")' if one in labels else ""

            raise _Refused(
                f'"{one}" names no module under {MANIFESTS}/ that has a manifest'
                f"{is_a_label or _close_module(one, manifests)}"
            )

        return found

    found = [
        loaded.labels
        for loaded in manifests
        if type(loaded.manifest) is one
    ]

    if not found and not incomplete:
        raise _Refused(f"{one.__name__} is a class that is no manifest of this commit")

    return found


def _close_module(name: str, manifests: tuple[Loaded, ...]) -> str:
    """The end of a message about a name that leads to no module. The name can
    leave out a module's folder, or be the path of its file or the name of a
    class in it."""
    modules = sorted({
        loaded.dataset
        for loaded in manifests
    })
    parts = re.split(r"[/.]", name)
    meant = [
        module
        for module in modules
        if module.rpartition("/")[2] in parts
    ]

    return close_to(name, modules) or (f'; "{meant[0]}" is one' if meant else "")
