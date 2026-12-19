"""The manifest surface: what rule authors import.

YAML files are DATA (one file = one node); Python files under manifests/ are
RULES. A NodeManifest subclass carries up to three strategies — a label
predicate `matches(ctx)`, an optional `identity` proposal, and declared
`edges` rules — every one a pure function of one git tree, seen through a
FileContext.

Purity rule (R-purity, SPEC §2): predicates, identity strategies, and edge
logic are pure functions of FileContext — no filesystem, clock, network,
randomness. Not mechanically enforced in v0; enforced by review and by this
sentence.

Framework defaults are LOUD (SPEC §0.1, ratified 2026-08-01): an unresolved
declared reference FAILS the compile unless the rule explicitly says
`on_missing="defer"`, and a delete with dependents is BLOCKED unless the
manifest explicitly says `on_delete="cascade"`. Quiet is a choice you write
down.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import ClassVar, Mapping, Sequence

import yaml

from .errors import DataFileError, MissingIdentityFieldError
from .model import Scalar
from .text import is_unicode, printable, shown

# One exists()/children() call a rule made, with the answer it got.
TreeQuery = tuple[str, str, object]

# Neo4j (and openCypher) integers are 64-bit.
INT_MIN, INT_MAX = -(2**63), 2**63 - 1

"""
The size a data file may have (SPEC §1.3): how deep its collections nest, and
how many keys and values it holds when each YAML alias counts as a copy of
the value it names. Fixed numbers give a file the same reading at any call
depth, and stop a few aliases from expanding into billions of values.
"""
MAX_NESTING = 100
MAX_VALUES = 1_000_000

# Reserved names (SPEC §1.3): the compiler's own addressing scheme.
RESERVED_PROP = "_key"
RESERVED_LABELS = ("_Staged", "_StagingMeta")

"""
A Cypher-safe unquoted identifier. Labels and declared edge types must match
it in full: `$` also matches before a trailing newline, so use `fullmatch`.
"""
IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")

"""
Auto-hydration candidates (manifest-spec §5): a string shaped like the path
of a data file in a git tree. The lookup against the tree decides whether it
is a reference, so this only spares the lookup for strings no tree can hold.
"""
PATH_REF_RE = re.compile(r"(?:[^/\x00]+/)*[^/\x00]*\.(?:ya?ml|json)")


def is_path_reference(value: str) -> bool:
    """Whether a string could be the path of a data file in a tree: relative,
    ending in a data-file extension, with no empty, `.` or `..` segment."""
    if PATH_REF_RE.fullmatch(value) is None:
        return False

    return not any(
        segment in (".", "..")
        for segment in value.split("/")
    )


def canon(field: str) -> str:
    """The convention layer's edge-type canonicalization — snake/kebab/camel
    to UPPER_SNAKE. One fixed, deterministic mapping, frozen forever:

        canon("mentor")     == "MENTOR"
        canon("reportsTo")  == "REPORTS_TO"
        canon("works-with") == "WORKS_WITH"
    """
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", field)
    s = re.sub(r"[^A-Za-z0-9]+", "_", s)

    return s.strip("_").upper()


@dataclass(frozen=True)
class FileContext:
    """One data file, as seen by manifest code (manifest-spec §2): the
    repo-relative `path`, the parsed `data()`, the `raw()` blob, and two
    tree-level queries for predicates on structure — `exists(path)` and
    `children(path)`. Every read is of one git tree (one commit) — never the
    working directory — which is what keeps strategies pure and rules
    versioned."""

    path: str
    text: str
    tree: object | None = None  # the TreeView this file was read from

    def raw(self) -> bytes:
        return self.text.encode("utf-8", "surrogateescape")

    def exists(self, path: str) -> bool:
        """Does any path (blob or directory) exist in this file's tree?"""
        answer = self.tree is not None and path in self.tree.tree
        self._note("exists", path, answer)

        return answer

    def children(self, path: str) -> list[str]:
        """Immediate child paths of a directory in this tree, sorted
        (repo-relative; empty for a missing or non-directory path)."""
        answer = self._children(path)
        self._note("children", path, tuple(answer))

        return answer

    def data(self) -> dict:
        """The file's top-level fields as written. The file is parsed once,
        and each call returns its own copy of the mapping.

        A file that does not parse to a mapping reads as `{}`, so a predicate
        can test content on any file in the repo. The input discipline
        (SPEC §1.3) applies to the files a manifest claims: see `file_props`.
        """
        return dict(self._parsed().fields)

    def _children(self, path: str) -> list[str]:
        if self.tree is None:
            return []

        folder = path.strip("/")
        at_root = folder in ("", ".")

        try:
            entry = self.tree.tree if at_root else self.tree.tree[folder]
        except KeyError:
            return []

        if not hasattr(entry, "__iter__"):
            return []

        prefix = "" if at_root else f"{folder}/"

        return sorted(
            f"{prefix}{child.name}"
            for child in entry
        )

    def _note(self, kind: str, path: str, answer: object) -> None:
        queries = self.__dict__.get("_queries")

        if queries is None:
            queries = []
            object.__setattr__(self, "_queries", queries)

        queries.append((kind, path, answer))

    def _parsed(self) -> "_Parsed":
        parsed = self.__dict__.get("_parse")

        if parsed is None:
            parsed = _parse(self.path, self.text)
            object.__setattr__(self, "_parse", parsed)

        return parsed


def tree_queries(ctx: FileContext) -> tuple[TreeQuery, ...]:
    """Every exists()/children() call made on this context, with its answer."""
    return tuple(ctx.__dict__.get("_queries", ()))


def same_answers(queries: Sequence[TreeQuery], tree: object) -> bool:
    """Whether `tree` gives every recorded tree query the answer it got before."""
    probe = FileContext("", "", tree=tree)

    for kind, path, answer in queries:
        now = probe.exists(path) if kind == "exists" else tuple(probe.children(path))

        if now != answer:
            return False

    return True


@dataclass(frozen=True)
class _Parsed:
    """One data file's content, read once."""

    fields: dict  # the top-level mapping as written; {} when there is none
    problem: str | None  # why the file is not a readable mapping
    repeated: tuple[str, ...]  # field names the file spells more than once


class _Unreadable(Exception):
    """Why a data file's text does not parse."""


def _too_deep() -> _Unreadable:
    return _Unreadable(f"nested more than {MAX_NESTING} levels deep")


def _too_many(counting: str = "") -> _Unreadable:
    return _Unreadable(f"holds more than {MAX_VALUES:,} keys and values{counting}")


@dataclass
class _Open:
    """A collection the YAML composer is still reading."""

    anchor: str | None
    count_before: int  # keys and values read before it started
    levels: int = 0  # the deepest nesting among what it holds so far


class _FieldLoader(yaml.SafeLoader):
    """SafeLoader that remembers the keys a mapping spells more than once,
    where PyYAML keeps the last one and says nothing, and that measures the
    document while the composer reads it. A document past MAX_NESTING or
    MAX_VALUES is refused before any of it is built."""

    def __init__(self, stream: str):
        super().__init__(stream)
        self.repeated: list[str] = []
        self._count = 0  # keys and values read so far, with aliases written out
        self._open: list[_Open] = []
        self._measured: dict[str, tuple[int, int]] = {}  # anchor -> (count, levels)

    def get_event(self):
        """Every event the composer consumes passes through here once."""
        event = super().get_event()
        self._measure(event)

        return event

    def _measure(self, event: yaml.Event) -> None:
        if isinstance(event, yaml.AliasEvent):
            if any(
                collection.anchor == event.anchor
                for collection in self._open
            ):
                raise _Unreadable(f"alias *{event.anchor} sits inside the value it names")

            # An alias that no anchor defines counts as one value; the composer refuses it next.
            count, levels = self._measured.get(event.anchor, (1, 0))
            self._add(count, levels)

        elif isinstance(event, yaml.ScalarEvent):
            self._add(1, 0)

            if event.anchor is not None:
                self._measured[event.anchor] = (1, 0)

        elif isinstance(event, yaml.CollectionStartEvent):
            self._add(1, 1)
            self._open.append(_Open(event.anchor, self._count - 1))

        elif isinstance(event, yaml.CollectionEndEvent):
            done = self._open.pop()
            levels = done.levels + 1

            if done.anchor is not None:
                self._measured[done.anchor] = (self._count - done.count_before, levels)

            if self._open:
                self._open[-1].levels = max(self._open[-1].levels, levels)

    def _add(self, count: int, levels: int) -> None:
        """Count a value of `count` keys and values that nests `levels`
        collections deep, at the place the composer has reached."""
        if len(self._open) + levels > MAX_NESTING:
            raise _too_deep()

        self._count += count

        if self._count > MAX_VALUES:
            raise _too_many(", counting each alias as a copy of the value it names")

        if self._open:
            self._open[-1].levels = max(self._open[-1].levels, levels)

    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            return super().construct_mapping(node, deep=deep)  # raises: `!!map` on a scalar or a list

        seen: set = set()

        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag == "tag:yaml.org,2002:merge":
                continue

            key = self.construct_object(key_node)

            if key in seen:
                self.repeated.append(str(key))

            seen.add(key)

        return super().construct_mapping(node, deep=deep)


class _JsonObject(dict):
    """A JSON object that remembers the names it spells more than once.
    `json` keeps the last value and says nothing."""

    def __init__(self, pairs: list[tuple[str, object]]):
        super().__init__(pairs)
        counts = Counter(name for name, _ in pairs)
        self.repeated = [
            name
            for name, count in counts.items()
            if count > 1
        ]


def _measure_json(value: object) -> None:
    """Refuse a JSON value past MAX_NESTING or MAX_VALUES. `json` reads
    nesting as deep as the C stack allows, which varies with the Python
    version and the platform."""
    count = 0
    depth = 0  # the number of collections around each value of `level`
    level = [value]

    while level:
        count += len(level)
        inside: list[object] = []

        for item in level:
            if not isinstance(item, (dict, list)):
                continue

            if depth == MAX_NESTING:
                raise _too_deep()

            if isinstance(item, dict):
                count += len(item)
                inside.extend(item.values())
            else:
                inside.extend(item)

        if count + len(inside) > MAX_VALUES:
            raise _too_many()

        depth += 1
        level = inside


def _read_yaml(text: str) -> tuple[object, list[str]]:
    loader = None

    try:
        loader = _FieldLoader(text)

        return loader.get_single_data(), loader.repeated
    except _Unreadable:
        raise
    except yaml.YAMLError as exc:
        raise _Unreadable(f"unparseable YAML: {exc}") from exc
    except RecursionError:
        raise _Unreadable("nested too deeply to read") from None
    except Exception as exc:
        """
        PyYAML builds each value as it reads it, and the constructors raise
        errors of their own: ValueError for 2024-02-30 or a date-shaped part
        number, KeyError for `!!bool maybe`.
        """
        raise _Unreadable(
            f"a value does not read as its YAML type ({exc}); quote it if it is text"
        ) from exc
    finally:
        if loader is not None:
            loader.dispose()


def _read_json(text: str) -> tuple[object, list[str]]:
    body = text.removeprefix("\ufeff")

    if not body.strip():
        return None, []

    try:
        raw = json.loads(body, object_pairs_hook=_JsonObject)
    except RecursionError:
        raise _too_deep() from None
    except ValueError as exc:
        raise _Unreadable(f"unparseable JSON: {exc}") from exc

    _measure_json(raw)

    return raw, raw.repeated if isinstance(raw, _JsonObject) else []


def _parse(path: str, text: str) -> _Parsed:
    """Read a data file's text. A `.json` file is JSON; `.yaml` and `.yml`
    are YAML 1.1. An empty file of either kind has no fields."""
    if not is_unicode(text):
        return _Parsed({}, "not valid UTF-8", ())

    try:
        raw, repeated = _read_json(text) if path.endswith(".json") else _read_yaml(text)
    except _Unreadable as exc:
        return _Parsed({}, str(exc), ())

    if raw is None:
        return _Parsed({}, None, ())

    if not isinstance(raw, Mapping):
        return _Parsed({}, f"top level must be a mapping, got {type(raw).__name__}", ())

    return _Parsed(dict(raw), None, tuple(repeated))


def file_props(ctx: FileContext) -> dict[str, Scalar]:
    """The properties of a file some manifest claims: a flat mapping of
    str -> scalar. Enforces the input discipline (SPEC §1.3): unparseable
    content, content past MAX_NESTING or MAX_VALUES, a non-mapping top level,
    repeated or empty or non-string field names, non-scalar values
    (lists/maps/null), integers outside 64 bits, non-finite floats, the
    reserved `_key` field, a symbolic link, and a file name, field name or
    string that is not valid Unicode all raise DataFileError, and the compile
    reports PARSE_ERROR for the file."""
    if not is_unicode(ctx.path):
        raise DataFileError(printable(ctx.path), "the file's name is not valid UTF-8")

    if ctx.tree is not None and ctx.tree.kind(ctx.path) == "link":
        raise DataFileError(
            ctx.path,
            "is a symbolic link; data is read from regular files, and links are not followed",
        )

    parsed = ctx._parsed()

    if parsed.problem is not None:
        raise DataFileError(ctx.path, parsed.problem)

    if parsed.repeated:
        raise DataFileError(ctx.path, f"field {shown(parsed.repeated[0])} appears more than once")

    props: dict[str, Scalar] = {}

    for field, value in parsed.fields.items():
        if not isinstance(field, str):
            raise DataFileError(ctx.path, f"field names must be strings, got {shown(field)}")

        if field == "" or "\x00" in field or not is_unicode(field):
            raise DataFileError(ctx.path, f"field name {field!r} cannot be stored as a property name")

        if field == RESERVED_PROP:
            raise DataFileError(ctx.path, f"{RESERVED_PROP!r} is reserved for the compiler")

        if not isinstance(value, (str, int, float, bool)) or value is None:
            raise DataFileError(
                ctx.path,
                f"field {field!r}: scalars only in v0 (str/int/float/bool), got {type(value).__name__}",
            )

        if isinstance(value, str) and not is_unicode(value):
            raise DataFileError(
                ctx.path,
                f"field {field!r}: {value!r} holds an unpaired surrogate, which is not valid Unicode",
            )

        if isinstance(value, float) and not math.isfinite(value):
            # NaN breaks value equality — and Snapshot equality IS the oracle.
            raise DataFileError(
                ctx.path, f"field {field!r}: non-finite floats (nan/inf) are not scalars in v0"
            )

        if isinstance(value, int) and not isinstance(value, bool) and not INT_MIN <= value <= INT_MAX:
            raise DataFileError(
                ctx.path, f"field {field!r}: integer {shown(value)} does not fit in 64 bits"
            )

        props[field] = value

    return props


# --- identity strategies ------------------------------------------------------


@dataclass(frozen=True)
class FieldIdentity:
    """The node's key is a field inside the file. Survives renames (fixture
    B1); the sharp edge is that editing the field re-keys the node — a typo
    fix destroys history, loudly (fixture B2)."""

    field: str

    def __post_init__(self) -> None:
        if not isinstance(self.field, str) or not self.field:
            raise ValueError(f"FieldIdentity: the field name must be a non-empty string, got {self.field!r}")

    def key(self, ctx: FileContext) -> str:
        data = ctx.data()

        if self.field not in data:
            raise MissingIdentityFieldError(self.field)

        key = str(data[self.field])

        if not key.strip():
            raise MissingIdentityFieldError(self.field, "blank")

        return key

    def describe(self) -> str:
        return f'FieldIdentity("{self.field}")'


@dataclass(frozen=True)
class PathIdentity:
    """The node's key is the file's tree path. The repo-wide default when no
    matching manifest proposes anything: tree-unique by construction, zero
    configuration — and a file rename is a delete plus a create (fixture B1,
    the documented tradeoff)."""

    def key(self, ctx: FileContext) -> str:
        return ctx.path

    def describe(self) -> str:
        return "PathIdentity"


IdentityStrategy = FieldIdentity | PathIdentity

# The repo-wide default, applied only when NO matching manifest proposes.
DEFAULT_IDENTITY = PathIdentity()


# --- edge rules ---------------------------------------------------------------


@dataclass(frozen=True)
class EdgeRule:
    """A declared edge: `field`'s value is a KEY of a node in the `target`
    dataset (the manifest module manifests/<target>.py). Resolution is
    label-gated — a global key of the wrong type never satisfies the rule
    (SPEC §1.1).

    on_missing: "fail" (framework default — unresolved reference is a
    CompileError DANGLING_REF) or "defer" (node lands, the obligation is
    reported as a visible PendingEdge and re-checked on every later compile).
    """

    field: str
    type: str
    target: str
    on_missing: str = "fail"

    def __post_init__(self) -> None:
        for name in ("field", "type", "target"):
            value = getattr(self, name)

            if not isinstance(value, str) or not value:
                raise ValueError(f"EdgeRule: {name} must be a non-empty string, got {value!r}")

        if not isinstance(self.on_missing, str) or self.on_missing not in ("fail", "defer"):
            raise ValueError(
                f'EdgeRule(field={self.field!r}): on_missing must be "fail" or "defer", '
                f"got {self.on_missing!r}"
            )

        if not IDENTIFIER_RE.fullmatch(self.type):
            raise ValueError(
                f"EdgeRule(field={self.field!r}): type {self.type!r} is not a safe "
                "relationship identifier"
            )


# --- the manifest base class --------------------------------------------------


class NodeManifest:
    """One rule-set: which files this manifest matches, what label they get,
    how they are keyed, and which of their fields are edges.

    Subclass in a Python file under manifests/ — the compiler loads manifest
    code from the git tree of the commit it compiles, never the working
    directory, so rules are versioned with the data they govern.

    Class attributes::

        label      REQUIRED. The label stamped on matching nodes. Labels
                   stack: a file matched by several manifests is ONE node
                   carrying every matching label (fixture D1).
        identity   An identity proposal (FieldIdentity/PathIdentity), or None
                   to propose nothing. All proposals for one file must agree
                   (the unanimity rule) — conflict fails the compile; zero
                   proposals fall to the repo default, PathIdentity.
        edges      Declared EdgeRules over this manifest's files.
        on_delete  "block" (framework default — deleting a node with
                   dependent incoming edges fails the compile with
                   BLOCKED_DELETE) or "cascade" (dependent edges are deleted
                   with the node, explicitly, in the plan).
    """

    label: ClassVar[str]
    identity: ClassVar[IdentityStrategy | None] = None
    edges: ClassVar[Sequence[EdgeRule]] = ()
    on_delete: ClassVar[str] = "block"

    def matches(self, ctx: FileContext) -> bool:
        """The label predicate: a pure function of one FileContext."""
        raise NotImplementedError(f"{type(self).__name__} must implement matches(ctx)")
