"""What became of one record, and what changed in it between two commits, as
text for a person: `gse show`."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from os.path import commonprefix

from .compiler import Compiled, mistakes_of
from .gitio import DATA_SUFFIXES, MANIFESTS, TreeView, is_data_name, join
from .mistakes import entries
from .model import Edge, Key
from .ops import CompileError, CompileWarning, SetEdgeProps, SetProps, StateOp, diff
from .plan import describe_entry
from .sources import Source
from .step import Step, content_of, plan_between
from .text import LONGEST, cut, near, printable, visible
from .values import Value

_WIDEST = 60  # a longer text does not move the column of the origins
_SUGGESTED = 3


def written(value: object) -> str:
    """A property value on one line, cut to a readable length. Text stands in
    quotes, so that `"12"`, `12` and `12.0` look different."""
    return cut(_written(value))


def written_apart(one: object, other: object) -> tuple[str, str]:
    """Two values that differ, as `written` gives them. Two long ones that begin
    alike start shortly before their first difference."""
    texts = _written(one), _written(other)
    same = len(commonprefix(texts))

    if same > LONGEST // 2 and max(map(len, texts)) > LONGEST:
        texts = tuple(
            f"...{text[same - LONGEST // 4:]}"
            for text in texts
        )

    return cut(texts[0]), cut(texts[1])


def _written(value: object) -> str:
    if isinstance(value, list):
        return f"[{', '.join(map(_written, value))}]"

    if isinstance(value, (str, bool)):
        return visible(json.dumps(value, ensure_ascii=False))

    return value.isoformat() if hasattr(value, "isoformat") else visible(repr(value))


# --- the records with a key or a path -----------------------------------------


def find(compiled: Compiled, what: str) -> list[Source]:
    """The sources with this key or path. The path of a file in the folder of
    a record leads to the record. A key that two sources have gives both."""
    path = _as_path(what)

    return [
        source
        for source in compiled.sources.values()
        if what == source.facts.key or path in _paths(source)
    ]


def _as_path(what: str) -> str:
    """A path as git writes it. A shell completes a folder with a slash."""
    return what.removeprefix("./").rstrip("/")


def _paths(source: Source) -> set[str]:
    return {
        source.path,
        *(
            source.path_of(name)
            for name, _ in source.files
        ),
    }


def describe(compiled: Compiled, source: Source) -> str:
    """The node that a source became: its key, its labels, each property with
    the place that it comes from, its relationships in both directions, the
    references that wait for their node, and the errors."""
    facts = source.facts
    given = _given(compiled, source)
    head = {
        "key": "none" if facts.key is None else visible(facts.key),
        "labels": ", ".join(sorted(facts.labels)),
        "manifests": ", ".join(facts.matched),
        "files": ", ".join(
            visible(name)
            for name, _ in source.files
        ) if source.marker else "",
        "in the folder of": visible(source.parent or ""),
    }

    return "\n".join([
        visible(source.path),
        *(
            f"  {name}: {text}"
            for name, text in head.items()
            if text
        ),
        *_section("properties", _aligned(given["properties"].values())),
        *_section("relationships", [
            text
            for text, _ in given["relationships"].values()
        ]),
        *_section("waiting for a node", [
            text
            for text, _ in given["waiting for a node"].values()
        ]),
        *_section("errors", map(
            describe_entry,
            # An entry holds the first places of a mistake alone.
            _errors_of(compiled.errors, source) or entries(CompileError, mistakes_of(source)),
        )),
    ])


def _section(title: str, entries: Iterable[str]) -> list[str]:
    indented = [
        "    " + entry.replace("\n", "\n  ")
        for entry in entries
    ]

    return [f"  {title}:", *indented] if indented else []


def _aligned(rows: Iterable[tuple[str, str]]) -> list[str]:
    """Each text with its origin, the origins in one column."""
    rows = list(rows)
    width = max(
        (
            len(text)
            for text, _ in rows
            if len(text) <= _WIDEST
        ),
        default=0,
    )

    return [
        f"{text.ljust(width)}  from {visible(origin)}"
        for text, origin in rows
    ]


def _errors_of(
    errors: Iterable[CompileError],
    *sources: Source,
) -> list[CompileError]:
    """The errors at a file of these sources, or about the node of one."""
    paths = {
        printable(path)
        for source in sources
        for path in _paths(source)
    }
    keys = {
        source.facts.key
        for source in sources
        if source.facts.key is not None
    }

    return [
        error
        for error in errors
        if error.key in keys or not paths.isdisjoint(dict(error.places))
    ]


def _given(
    compiled: Compiled,
    source: Source,
) -> dict[str, dict[object, tuple[str, str]]]:
    """What a commit gives the node of a source, in sections: each thing with
    its text and its origin. Relationships that start at the node come before
    those that end at it."""
    facts, key = source.facts, source.facts.key
    edges, stated = compiled.graph.edges, _stated(compiled, key)
    waiting = {}

    for each in compiled.pending:
        by, missing = (each.dst, each.src) if each.missing == "src" else (each.src, each.dst)

        if by == key:
            edge = (each.src, each.type, each.dst)
            why = f"is no {each.gate}" if each.gate else "is the key of no record"
            text = f"{_arrow(edge, key, each.props)}: {visible(missing)} {visible(why)}"
            waiting[text] = (text, stated[edge])

    return {
        "labels": {
            label: (visible(label), _givers(compiled, source, label))
            for label in sorted(facts.labels)
        },
        "properties": {
            name: (f"{visible(name)} = {written(facts.props[name])}", origin)
            for name, origin in facts.origins.items()
        },
        "relationships": {
            edge: (_arrow(edge, key, edges[edge]), stated[edge])
            for edge in sorted(edges.keys() & stated.keys(), key=lambda edge: (edge[0] != key, edge))
        },
        "waiting for a node": waiting,
    }


def _givers(
    compiled: Compiled,
    source: Source,
    label: str,
) -> str:
    """The manifests that declare a label of a source."""
    return " and ".join(
        name
        for name in source.facts.matched
        if label in compiled.labels[name]
    ) or "node.label"


def _stated(compiled: Compiled, key: Key | None) -> dict[Edge, str]:
    """The places that state each relationship of a node, also one that the
    graph lacks, and the rule at each. A file of the node's own source goes
    without the folder, as in `Facts.origins`."""
    found: dict[Edge, list[str]] = {}
    keys = {
        path: source.facts.key
        for source in compiled.sources.values()
        for path in _paths(source)
    }

    for source in compiled.sources.values():
        own = source.facts.key
        stated = [
            ((each.key, each.type, own) if each.incoming else (own, each.type, each.key), each, f", by {each.rule}")
            for each in source.facts.statements
        ]
        stated += [
            ((own, each.type, keys.get(each.path)), each, "")
            for each in source.facts.paths
        ]

        for edge, each, rule in stated:
            if key in (edge[0], edge[2]):
                file = each.file if own == key and each.file else source.path_of(each.file)
                found.setdefault(edge, []).append(f"{file}{each.place and f': {each.place}'}{rule}")

    return {
        edge: " and ".join(places)
        for edge, places in found.items()
    }


def _arrow(
    edge: Edge,
    key: Key | None,
    props: Mapping[str, object],
) -> str:
    """A relationship as seen from the node with this key."""
    src, rel, dst = map(visible, edge)
    text = f"-[{rel}]-> {dst}" if edge[0] == key else f"<-[{rel}]- {src}"
    given = ", ".join(
        f"{visible(name)} = {written(value)}"
        for name, value in props.items()
    )

    return f"{text}  ({given})" if given else text


# --- one record in two commits ------------------------------------------------


@dataclass(frozen=True)
class _Side:
    """One of the two commits. `again` leads from the path of a record of the
    other commit to the record that has its files or its path here."""

    compiled: Compiled
    tree: TreeView
    by_key: Mapping[Key, Source]
    again: Mapping[str, Source]

    @property
    def name(self) -> str:
        return _short(self.compiled)

    def counterpart(self, source: Source) -> Source | None:
        """What became here of a record of the other commit. A record around
        it that has no key because of an error stands for it."""
        return (
            self.by_key.get(source.facts.key)
            or self.again.get(source.path)
            or _keyless_around(self.compiled, source.path)
        )

    def why_absent(self, source: Source, other: Source | None) -> str:
        """Why no record here has the key of `source`, whose counterpart is
        `other`."""
        if other is not None:
            moved = "" if other.path == source.path else " and the files of this record"

            return f"in {self.name}, {visible(other.path)} has the key {visible(other.facts.key)}{moved}"

        if self.tree.kind(source.path) is None:
            return f"{self.name} has no {visible(source.path)}"

        return f"in {self.name}, {absence(self.compiled, self.tree, source.path)}"


def compare(
    old: tuple[Compiled, TreeView],
    new: tuple[Compiled, TreeView],
    what: str,
) -> list[str]:
    """What changed from one commit to another in each record that has this key
    or path in one of them, and where each change comes from.

    The changes are the ops of the plan between the two. A plan with errors
    has none, so what differs between the two graphs is shown then."""
    step = Step(old[0], new[0])
    came_from = {
        now.path: old[0].sources[path]
        for path, now in step.now.items()
    }
    before = _Side(*old, step.old_keys, {**old[0].sources, **came_from})
    after = _Side(*new, step.new_keys, {**new[0].sources, **step.now})
    plan = plan_between(old[0], new[0])
    ops = diff(old[0].graph, new[0].graph) if plan.errors else plan.ops
    found: dict[str, tuple[Source | None, Source | None]] = {}
    texts = []

    for side, other in ((before, after), (after, before)):
        for source in find(side.compiled, what):
            became = other.counterpart(source)
            key = source.facts.key or (became and became.facts.key) or source.path
            found.setdefault(key, (source, became) if side is before else (became, source))

    for key, (was, now) in found.items():
        errors = [
            f"in {(before if error.side == 'from' else after).name}: {describe_entry(error)}"
            for error in _errors_of(plan.errors, *filter(None, (was, now)))
        ]
        others = len(plan.errors) - len(errors)

        if others:
            errors.append(f"{others} more, which `gse plan` lists; a relationship with a record in error can be missing")

        texts.append("\n".join([
            f"{visible(key)}, {before.name} -> {after.name}",
            *_compared(before, after, key, was, now, ops),
            *_section("errors", errors),
        ]))

    return texts


def _compared(
    before: _Side,
    after: _Side,
    key: Key,
    was: Source | None,
    now: Source | None,
    ops: Iterable[StateOp],
) -> list[str]:
    """What happened to the record with this key, and the changes. `was` or
    `now` has another key when the record has the key in one commit only."""
    old, new = (
        source if source and source.facts.key in (key, None) else None
        for source in (was, now)
    )

    if any(
        source and source.facts.key not in side.compiled.graph.nodes
        for side, source in ((before, old), (after, new))
    ):
        return ["  not compared, because of an error"]

    paths = dict.fromkeys(
        visible(source.path)
        for source in (old, new)
        if source
    )
    edited = _edited_files(before.tree, after.tree, was, now) if was and now else []
    changes = _changes(before.compiled, after.compiled, key, old, new, ops)
    lines = [f"path: {' -> '.join(paths)}"]

    if before.compiled.rules != after.compiled.rules:
        edited.append("the rules")

    if edited or (was and now):
        lines.append(f"changed: {', '.join(edited) or 'neither its files nor the rules'}")

    if new is None:
        lines.append(f"deleted: {after.why_absent(was, now)}")
    elif old is None:
        lines.append(f"new: {before.why_absent(now, was)}")
    elif not changes:
        lines.append("nothing changed in the graph")

    return [
        "  " + line.replace("\n", "\n  ")
        for line in lines
    ] + changes


def _edited_files(
    before: TreeView,
    after: TreeView,
    was: Source,
    now: Source,
) -> list[str]:
    """The files of a record that differ between two commits. One that the
    rules of a single commit read can be the same in both."""
    return sorted({
        visible(file or now.marker or now.path.rpartition("/")[2])
        for file, _ in {*content_of(was)} ^ {*content_of(now)}
        if not file or before.entry(was.path_of(file)) != after.entry(now.path_of(file))
    })


def _changes(
    before: Compiled,
    after: Compiled,
    key: Key,
    old: Source | None,
    new: Source | None,
    ops: Iterable[StateOp],
) -> list[str]:
    """A line for each thing that went, has another value or came. Those that
    the first commit has come first."""
    was = _given(before, old) if old else {}
    now = _given(after, new) if new else {}
    changed = {}
    lines = []

    for op in ops:
        if isinstance(op, SetProps) and op.key == key:
            for name in op.set:
                changed["properties", name] = _change(name, old.facts.props, new.facts.props)
        elif isinstance(op, SetEdgeProps) and key in (op.src, op.dst):
            edge = (op.src, op.type, op.dst)
            changes = ", ".join(
                _change(name, before.graph.edges[edge], after.graph.edges[edge])
                for name in (*op.set, *op.unset)
            )
            changed["relationships", edge] = f"~ {_arrow(edge, key, {})}  ({changes})"

    for title in was or now:
        gone, here = was.get(title, {}), now.get(title, {})
        rows = []

        for item in {**gone, **here}:
            text, origin = here.get(item) or gone[item]

            if item in gone and item in here:
                text = changed.get((title, item))
            else:
                text = f"{'+' if item in here else '-'} {text}"

            if text:
                rows.append((text, origin))

        lines += _section(title, _aligned(rows))

    return lines


def _change(
    name: str,
    props: Mapping[str, Value],
    new_props: Mapping[str, Value],
) -> str:
    """A property that came, went or has another value."""
    if name in props and name in new_props:
        return f"~ {visible(name)} = {' -> '.join(written_apart(props[name], new_props[name]))}"

    mark, value = ("+", new_props[name]) if name in new_props else ("-", props[name])

    return f"{mark} {visible(name)} = {written(value)}"


def _short(compiled: Compiled) -> str:
    return (compiled.commit or compiled.tree)[:7]


# --- a key or a path that no record has ---------------------------------------


def absence(compiled: Compiled, tree: TreeView, what: str) -> str:
    """Why no source has this key or path, as a sentence."""
    path = _as_path(what)
    kind = tree.kind(path)

    if kind is None:
        return (
            f"no record of {_short(compiled)} has the key or the path {visible(what)}"
            f"{_suggestion(compiled, what)}{_keyless(compiled)}"
        )

    if path.partition("/")[0] == MANIFESTS:
        return f"{visible(path)} holds rules, and no data"

    for warning in compiled.warnings:
        if _is_unclaimed(warning, path) or (kind == "folder" and path == warning.file):
            return f"{visible(path)} is not in the graph\n  {describe_entry(warning)}"

    if kind != "folder" and not is_data_name(path):
        return f"{visible(path)} is no data file, whose name ends in one of {', '.join(DATA_SUFFIXES)}"

    folder = path.rpartition("/")[0]
    waits_for = _keyless_around(compiled, path)

    if waits_for is not None:
        return f"{visible(path)} is not compiled until the record around it has a key\n{describe(compiled, waits_for)}"

    if kind == "folder":
        name = visible(path) or "the root folder"
        left_out = [
            name
            for name in tree.folder(path)
            if is_data_name(name) and join(path, name) not in compiled.sources
        ]
        ignored = f"; GraphRules.ignore_paths leaves out {_first(left_out)}" if left_out else ""

        return f"{name} has no marker, so it is no record{ignored}{_records_below(compiled, path)}"

    if folder in compiled.sources:
        return (
            f"{visible(path)} is left out by the layout of the record {visible(folder)}, as Ignored, or by "
            "GraphRules.ignore_paths"
        )

    return f"{visible(path)} is left out by GraphRules.ignore_paths"


def _is_unclaimed(warning: CompileWarning, path: str) -> bool:
    """Whether a file is one of those that the warning about a folder counts.
    It names the first of them, in the order of their names."""
    path = printable(path)
    named = dict(warning.places)

    return path in named or (
        warning.count > len(named)
        and is_data_name(path)
        and path.rpartition("/")[0] == warning.file
        and path > max(named)
    )


def _keyless_around(compiled: Compiled, path: str) -> Source | None:
    """The record without a key whose folder holds this path. What lies in it
    is not compiled."""
    return next((
        source
        for source in compiled.sources.values()
        if source.facts.key is None and path.startswith(f"{source.path}/")
    ), None)


def _suggestion(compiled: Compiled, what: str) -> str:
    """The end of a message about an unknown name: one that is close to it, or
    the first of those that hold it."""
    names = sorted({
        name
        for source in compiled.sources.values()
        for name in (source.facts.key, *_paths(source))
        if name is not None
    })
    close = near(what, names)
    found = [close] if close else [
        name
        for name in names
        if what in name
    ]

    return f"; is it {' or '.join(map(visible, found[:_SUGGESTED]))}?" if found and what else ""


def _keyless(compiled: Compiled) -> str:
    """The second line of a message about an unknown key: the records that have
    none because of an error."""
    paths = [
        path
        for path, source in compiled.sources.items()
        if source.facts.key is None
    ]

    return f"\n  without a key because of an error: {_first(paths)}" if paths else ""


def _first(names: list[str]) -> str:
    more = f" and {len(names) - _SUGGESTED} more" if len(names) > _SUGGESTED else ""

    return f"{', '.join(map(visible, names[:_SUGGESTED]))}{more}"


def _records_below(compiled: Compiled, folder: str) -> str:
    below = [
        path
        for path in compiled.sources
        if path.startswith(f"{folder}/") or not folder
    ]

    return f"; below it lie {_first(below)}" if below else ""
