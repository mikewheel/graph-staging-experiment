"""The plan between two compiled commits, and the checks that compare them.

A node can go although both commits are fine: its record was deleted, or has
another key. The checks look at the sources of both sides, and follow one that
moved by the files that it reads.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Container, Iterable, Iterator, Mapping
from dataclasses import replace
from itertools import chain
from os.path import commonprefix
from typing import TYPE_CHECKING

from .mistakes import Mistake, entries
from .model import Key, Snapshot
from .ops import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    StateOp,
    diff,
)
from .plan import Plan, Side
from .sources import Source, by_file
from .text import printable
from .values import Value, type_name

if TYPE_CHECKING:  # pragma: no cover
    from .compiler import Compiled


def plan_between(old: Compiled | None, new: Compiled) -> Plan:
    """The plan that leads from the graph of `old` to that of `new`, or from
    nothing when `old` is None. When a side has an error, or a check of the
    step finds one, the plan lists the errors and has no ops."""
    errors = _of_side(new.errors, "to")
    warnings = _of_side(new.warnings, "to")
    ops = ()

    if old is not None:
        errors = _of_side(old.errors, "from") + errors

    if not errors:
        ops = diff(old.graph if old else Snapshot(), new.graph)
        warnings += entries(CompileWarning, _mixed_types(new, ops))

        if old is not None:
            step = Step(old, new)
            blocked = [*step.blocked_deletes()]
            errors = entries(CompileError, [*step.refused_keys(), *blocked])
            broken = [*step.broken_paths(_places_of(blocked))]
            told = {  # Where the record is now says more than a path that is close.
                tuple(map(printable, place))
                for place in _places_of(broken)
            }
            warnings = tuple(
                warning
                for warning in warnings
                if told.isdisjoint(warning.places)
            )
            warnings += entries(CompileWarning, [*broken, *step.changed_keys(), *step.changed_parents()])

    return Plan(
        source=old and _side(old),
        target=_side(new),
        foreign_relationships=new.foreign_relationships,
        ops=() if errors else ops,
        pending=new.pending,
        warnings=warnings,
        errors=errors,
        names=() if errors else _new_names(old.graph if old else Snapshot(), new.graph),
        unused=new.unused,
    )


def _side(compiled: Compiled) -> Side:
    return Side(compiled.commit, compiled.tree, compiled.rules, compiled.compile_version)


def _of_side(
    found: tuple[CompileError | CompileWarning, ...],
    side: str,
) -> tuple[CompileError | CompileWarning, ...]:
    return tuple(
        replace(entry, side=side)
        for entry in found
    )


def _places_of(mistakes: Iterable[Mistake]) -> set[tuple[str, str]]:
    return {
        (mistake.path, mistake.place)
        for mistake in mistakes
    }


# --- the sources of the two sides ---------------------------------------------


class Step:
    """Which records of two commits are the same, and the checks that compare
    them. The checks are for commits that both compile.

    `old_keys` and `new_keys` hold the records of each side by key. `now`
    leads from the path of a record of the from side to what it is on the to
    side. `rekeyed` holds the records with another key as pairs of a source
    before and after, and `refused` those whose key only the rules changed."""

    def __init__(self, old: Compiled, new: Compiled):
        self.old = old
        self.new = new
        self.old_keys = _by_key(old.sources)
        self.new_keys = _by_key(new.sources)
        self.new_files = by_file(new.sources.values())
        self.now = self._found_again()
        self.rekeyed: list[tuple[Source, Source]] = []
        self.refused: list[tuple[Source, Source]] = []

        for path, now in self.now.items():
            was = old.sources[path]

            if was.facts.key != now.facts.key:
                by_the_rules = (
                    old.rules != new.rules
                    and not _left_its_key(was, now)
                    and not _have_other_files(was, now)
                )
                (self.refused if by_the_rules else self.rekeyed).append((was, now))

    def _found_again(self) -> dict[str, Source]:
        """The records that both sides have. One with the same key and the
        same files is the same record at any path. Another one is the record
        that had its path before. A record that left its path is the first
        one, in path order, that has its files now and had not before, and
        else the one that gives the same apart from its key."""
        old, new = self.old.sources, self.new.sources
        found: dict[str, Source] = {}
        others: list[Source] = []
        arrived: dict[tuple, list[Source]] = {}

        for now in new.values():
            was = self.old_keys.get(now.facts.key)

            if was is not None and content_of(was) == content_of(now):
                found[was.path] = now
            else:
                others.append(now)

        for now in others:
            was = old.get(now.path)

            if was is not None:
                found.setdefault(now.path, now)

            if was is None or content_of(was) != content_of(now):
                arrived.setdefault(content_of(now), []).append(now)

        for path, was in old.items():
            if path not in found and arrived.get(content_of(was)):
                found[path] = arrived[content_of(was)].pop(0)

        found.update(self._moved_with_another_key(found))

        return found

    def _moved_with_another_key(
        self,
        found: Mapping[str, Source],
    ) -> dict[str, Source]:
        """The records that left their path and their key, by that path, with
        the new record that gives the same apart from its key. One that says
        no more than another record of its commit is not recognised."""
        old, new = self.old.sources, self.new.sources
        taken = {
            now.path
            for now in found.values()
        }
        left = {
            _apart_from_the_key(was): was
            for path, was in old.items()
            if path not in found and was.facts.key not in self.new_keys
        }
        came = {
            _apart_from_the_key(now): now
            for path, now in new.items()
            if path not in taken and now.facts.key not in self.old_keys
        }
        alike = left.keys() & came.keys() - {None}

        if alike:
            for sources in (old, new):
                counts = Counter(map(_apart_from_the_key, sources.values()))
                alike = {
                    given
                    for given in alike
                    if counts[given] == 1
                }

        return {
            was.path: came[given]
            for given, was in left.items()
            if given in alike
        }

    # --- records with another key ---------------------------------------------

    def changed_keys(self) -> Iterator[Mistake]:
        for was, now in self.rekeyed:
            old_key, key = was.facts.key, now.facts.key
            moved = "" if was.path == now.path else f"{was.path} moved here. "
            left = (
                f"the node {old_key} is deleted"
                if old_key not in self.new_keys
                else f"another record takes over the node {old_key}"
            )
            taken = (
                f"{key} is created"
                if key not in self.old_keys
                else f"this one takes over the node {key}"
            )

            yield Mistake(
                "REIDENTIFICATION",
                now.path,
                "",
                f"{moved}The key was {old_key} and is {key}: {left}, and {taken}",
                key=key,
                group=_renamed(old_key, key),
            )

    def refused_keys(self) -> Iterator[Mistake]:
        for was, now in self.refused:
            yield Mistake(
                "REIDENTIFICATION_UNSUPPORTED",
                now.path,
                "",
                f"the manifests give this record the key {now.facts.key} in place of {was.facts.key}, "
                "and its files did not change. A new key makes a new node, and whatever other programs "
                "added to the old one would be lost. Keep the key, or clear the graph with `gse clear` "
                "and load it again",
                key=now.facts.key,
                rule=" and ".join(now.facts.matched),
                group="",
            )

    # --- records in another folder --------------------------------------------

    def changed_parents(self) -> Iterator[Mistake]:
        """A record whose folder gave it a relationship, and that lies in the
        folder of another record now, or of none."""
        for key, now in self.new_keys.items():
            was = self.old_keys.get(key)

            if was is None or not any(
                statement.nesting
                for statement in was.facts.statements
            ):
                continue

            old_parent = self.old.sources[was.parent]
            parent = self.new.sources.get(now.parent)

            if parent is None:
                now_under = "has no parent now"
            elif parent.facts.key == old_parent.facts.key or parent is self.now.get(old_parent.path):
                continue
            else:
                now_under = f"is under {parent.facts.key}"

            yield Mistake(
                "PARENT_CHANGED",
                now.path,
                "",
                f"was under {old_parent.facts.key} and {now_under}",
                key=key,
            )

    # --- paths that led to a record -------------------------------------------

    def broken_paths(
        self,
        said: Container[tuple[str, str]],
    ) -> Iterator[Mistake]:
        """The path references to a file that was one of a record and is one of
        none now, apart from those at the places in `said`, which have an error.
        A record can keep the path of a file that it had itself."""
        files = by_file(self.old.sources.values())

        for source in self.new.sources.values():
            for reference in source.facts.paths:
                was = files.get(reference.path)
                path = source.path_of(reference.file)

                if was is None or reference.path in self.new_files or (path, reference.place) in said:
                    continue

                now = self.new_keys.get(was.facts.key) or self.now.get(was.path)

                if now is source:
                    continue

                became = f"the record that had it is at {now.main}" if now else f"the record {was.facts.key} is gone"

                yield Mistake(
                    "BROKEN_PATH",
                    path,
                    reference.place,
                    f"no record has the path {reference.path} any more, so this field gives no relationship; {became}",
                    key=source.facts.key,
                    group=now and _renamed(reference.path, now.main),
                )

    # --- records that others still refer to -----------------------------------

    def blocked_deletes(self) -> Iterator[Mistake]:
        """The references to a node that goes under `on_delete="block"`, by
        its key or by the path of its file, from the sources that had a
        relationship with it. The entry of a node stands at the first of them
        and has the key of the node. A path at which a record still lies leads
        to the node of that one."""
        refused = {
            was.facts.key
            for was, _ in self.refused
        }
        going = {
            key: source
            for key, source in self.old_keys.items()
            if key not in self.new_keys and key not in refused and source.facts.on_delete == "block"
        }

        if not going:
            return

        related = self._related(going)

        for key, by, path, place in self._references(going):
            if by in related[key]:
                yield Mistake(
                    "BLOCKED_DELETE",
                    path,
                    place,
                    f"still refers to {key}. The node goes, because {self._why_it_goes(going[key])}, and its "
                    'manifest says on_delete = "block" in the commit that the plan starts from. Change the '
                    'reference in the same commit, or set on_delete = "cascade" in one that is loaded before it',
                    key=key,
                    group=key,
                )

    def _related(self, going: Mapping[Key, Source]) -> dict[Key, set[Key]]:
        """For each node that goes, the keys of the sources that had a
        relationship with it, those of before and those of now."""
        related: dict[Key, set[Key]] = {
            key: set()
            for key in going
        }

        for src, _, dst in self.old.graph.edges:
            for gone, other in ((src, dst), (dst, src)):
                if gone in related and other != gone:
                    now = self.now.get(self.old_keys[other].path)
                    related[gone].update({other} if now is None else {other, now.facts.key})

        return related

    def _references(
        self,
        going: Mapping[Key, Source],
    ) -> Iterator[tuple[Key, Key, str, str]]:
        """The references of the to side to nodes that go: the key of the
        node, the key of the source that refers to it, and the place."""
        for edge in self.new.pending:
            gone, by = (edge.src, edge.dst) if edge.missing == "src" else (edge.dst, edge.src)

            if gone in going:
                for path, place in edge.places:
                    yield gone, by, path, place

        files = by_file(going.values())

        for source in self.new.sources.values():
            for reference in source.facts.paths:
                if reference.path in files and reference.path not in self.new_files:
                    path = source.path_of(reference.file)

                    yield files[reference.path].facts.key, source.facts.key, path, reference.place

    def _why_it_goes(self, source: Source) -> str:
        now = self.now.get(source.path) or self.new.sources.get(source.path)

        if now is None:
            return f"{source.path} is no record any more"

        moved = "" if now.path == source.path else f"moved to {now.path} and "

        return f"{source.path} {moved}has the key {now.facts.key} now"


def _by_key(sources: Mapping[str, Source]) -> dict[Key, Source]:
    return {
        source.facts.key: source
        for source in sources.values()
        if source.facts.key is not None
    }


def content_of(source: Source) -> tuple:
    """The files that a source reads. The main one goes without its name, so a
    data file that became a folder with one file has the same content."""
    main = source.marker or source.path.rpartition("/")[2]

    return tuple(sorted(
        ("" if name == main else name, blob)
        for name, blob in source.files
    ))


def _apart_from_the_key(source: Source) -> tuple[frozenset, frozenset] | None:
    """The labels, and the properties and references without the key and what
    comes from the folder. None when there are no such properties and
    references."""
    facts = source.facts
    is_text = facts.key in facts.props.values()
    given = frozenset(chain(
        (
            (name, repr(value))  # 1, 1.0 and True are equal
            for name, value in facts.props.items()
            if (value if is_text else str(value)) != facts.key  # a key can come from a whole number
        ),
        (
            (statement.type, statement.key, statement.incoming)
            for statement in facts.statements
            if not statement.nesting
        ),
        (
            (reference.type, reference.path)
            for reference in facts.paths
        ),
    ))

    return (facts.labels, given) if given else None


def _have_other_files(was: Source, now: Source) -> bool:
    """Whether a file that the rules of both sides read has changed."""
    before, after = dict(content_of(was)), dict(content_of(now))

    return any(
        before[name] != after[name]
        for name in before.keys() & after.keys()
    )


def _left_its_key(was: Source, now: Source) -> bool:
    """Whether a record that had its path as its key has moved. It becomes
    another node under any rules."""
    return was.facts.key == was.path != now.path


def _renamed(was: Key, now: Key) -> str:
    """The starts of two keys, up to the end that they share. They are the
    same for all records that moved with one folder and have their paths as
    their keys, or whose keys got another prefix."""
    shared = len(commonprefix((was[::-1], now[::-1])))

    return f"{was[:len(was) - shared]} {now[:len(now) - shared]}"


# --- the names and the types of a graph ---------------------------------------


def _new_names(
    old: Snapshot,
    new: Snapshot,
) -> tuple[tuple[str, str, int], ...]:
    """The labels, the types and the names of properties that `new` has and
    `old` lacks, each with its count."""
    before = _names(old)

    return tuple(
        (kind, name, count)
        for kind, counts in _names(new).items()
        for name, count in counts.items()
        if name not in before[kind]
    )


def _names(graph: Snapshot) -> dict[str, Counter[str]]:
    nodes = graph.nodes.values()

    return {
        "label": Counter(chain.from_iterable(record.labels for record in nodes)),
        "relationship type": Counter(rel for _, rel, _ in graph.edges),
        "property": Counter(chain.from_iterable(record.props for record in nodes)),
        "relationship property": Counter(chain.from_iterable(graph.edges.values())),
    }


def _mixed_types(
    new: Compiled,
    ops: Iterable[StateOp],
) -> Iterator[Mistake]:
    """What the plan creates or changes and what holds a value of another type
    than as many nodes of its kind, or as many relationships of its type, hold
    under that name."""
    ops = tuple(ops)

    yield from _mixed_on_nodes(new, ops)
    yield from _mixed_on_relationships(new, ops)


_MOMENTS = {"date", "datetime", "local datetime", "time"}


def _types_beside(counts: Counter[str], value: Value) -> str | None:
    """The types of a property with the number of values of each, when another
    type than that of `value` is as frequent."""
    own = _type_of(value)

    if all(
        count < counts[own]
        for kind, count in counts.items()
        if kind != own
    ):
        return None

    listed = ", ".join(
        f"{kind} on {count}"
        for kind, count in sorted(counts.items(), key=lambda each: (-each[1], each[0]))
    )
    advice = (
        "; YAML has a date or a time without quotes, and `project` can make one of the text of a JSON file"
        if "text" in counts and not _MOMENTS.isdisjoint(counts)
        else ""
    )

    return listed + advice


def _mixed_on_relationships(
    new: Compiled,
    ops: Iterable[StateOp],
) -> Iterator[Mistake]:
    changed = [
        (op.src, op.type, op.dst)
        for op in ops
        if isinstance(op, (CreateEdge, SetEdgeProps))
    ]
    types = {
        rel: defaultdict(Counter)
        for _, rel, _ in changed
    }

    for (_, rel, _), props in new.graph.edges.items():
        if rel in types:
            for name, value in props.items():
                types[rel][name][_type_of(value)] += 1

    paths = {
        source.facts.key: source.path
        for source in new.sources.values()
    }

    for edge in changed:
        for name, value in new.graph.edges[edge].items():
            listed = _types_beside(types[edge[1]][name], value)

            if listed is not None:
                yield Mistake(
                    "MIXED_TYPES",
                    paths[edge[0]],
                    "",
                    f"the property {name} of the {edge[1]} relationships has values of several types: {listed}",
                    key=edge[0],
                )


def _mixed_on_nodes(
    new: Compiled,
    ops: Iterable[StateOp],
) -> Iterator[Mistake]:
    """Nodes are of one kind when their manifests declare the same labels."""
    changed = {
        op.key
        for op in ops
        if isinstance(op, (CreateNode, SetProps, AddLabel, RemoveLabel))
    }

    if not changed:
        return

    sources = _by_key(new.sources)
    kinds = {
        key: frozenset().union(*map(new.labels.get, source.facts.matched))
        for key, source in sources.items()
    }
    types = {
        kinds[key]: defaultdict(Counter)
        for key in changed
    }

    for key, record in new.graph.nodes.items():
        counts = types.get(kinds[key])

        if counts is not None:
            for name, value in record.props.items():
                counts[name][_type_of(value)] += 1

    for key in changed:
        for name, value in new.graph.nodes[key].props.items():
            listed = _types_beside(types[kinds[key]][name], value)

            if listed is not None:
                yield Mistake(
                    "MIXED_TYPES",
                    sources[key].path,
                    "",
                    f"the property {name} of the {':'.join(sorted(kinds[key]))} nodes has values of "
                    f"several types: {listed}",
                    key=key,
                )


def _type_of(value: Value) -> str:
    """The type of a value, where all numbers are one."""
    if isinstance(value, list):
        return f"list of {_type_of(value[0])}"

    name = type_name(value)

    return "number" if name in ("whole number", "fraction") else name
