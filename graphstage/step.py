"""The plan between two compiled commits, and the checks that compare them.

A node can go although both commits are fine: its record was deleted, or has
another key. The checks look at the sources of both sides, and find a record
again by its key, its path, its files or what it says.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import replace
from functools import cached_property
from itertools import chain, product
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
from .references import PathReference, Statement
from .sources import Source
from .text import GIVES_NOTHING, NO_RECORD, printable, renamed
from .values import Value, type_name

if TYPE_CHECKING:  # pragma: no cover
    from .compiler import Compiled


def plan_between(old: Compiled | None, new: Compiled) -> Plan:
    """The plan that leads from the graph of `old` to that of `new`, or from
    nothing when `old` is None. When a side has an error, or a check of the
    step finds one, the plan lists the errors and has no ops."""
    step = Step(old or _without_records(new), new)
    errors = (
        *_of_manifests_that_do_not_load(step.old, "from"),
        *_of_manifests_that_do_not_load(new, "to"),
        *entries(CompileError, step.errors),
    )

    return Plan(
        source=old and _side(old),
        target=_side(new),
        foreign_relationships=new.foreign_relationships,
        ops=() if errors else step.ops,
        pending=new.pending,
        warnings=(*_of_side(new.unclaimed, "to"), *entries(CompileWarning, step.warnings)),
        errors=errors,
        names=() if errors else _new_names(step.old.graph, new.graph),
        unused=new.unused,
    )


def _without_records(compiled: Compiled) -> Compiled:
    """What a first load starts from."""
    return replace(compiled, graph=Snapshot(), sources={}, errors=(), mistakes=(), slips=())


def _of_manifests_that_do_not_load(
    compiled: Compiled,
    side: str,
) -> list[CompileError]:
    """The errors of a commit without a single mistake in a record."""
    return [] if compiled.mistakes else _of_side(compiled.errors, side)


def _side(compiled: Compiled) -> Side:
    return Side(compiled.commit, compiled.tree, compiled.rules, compiled.compile_version)


def _of_side(found: Iterable, side: str) -> list:
    """These mistakes or entries, as those of one commit of a plan."""
    return [
        replace(each, side=side)
        for each in found
    ]


# --- the sources of the two sides ---------------------------------------------


class Step:
    """Which records of two commits are the same, and the checks that compare
    them. The checks are for commits that both compile, apart from
    `refused_keys` and `with_what_became`. `errors` and `warnings` hold what
    they find, and `ops` leads from the graph of one commit to that of the
    other.

    `old_keys` and `new_keys` hold the records of each side by key. `now`
    leads from the path of a record of the from side to what it is on the to
    side, and `taken` holds the paths of these. `rekeyed` holds the records
    with another key as pairs of a source before and after, and `refused` those
    whose key only the rules changed."""

    def __init__(self, old: Compiled, new: Compiled):
        self.old = old
        self.new = new
        self.old_keys = _by_key(old.sources)
        self.new_keys = _by_key(new.sources)
        self.now: dict[str, Source] = {}
        self.taken: set[str] = set()
        self._find_again()
        self.rekeyed: list[tuple[Source, Source]] = []
        self.refused: list[tuple[Source, Source]] = []

        for path, now in self.now.items():
            was = old.sources[path]

            if None not in (was.facts.key, now.facts.key) and was.facts.key != now.facts.key:
                by_the_rules = (
                    old.rules != new.rules
                    and not _left_its_key(was, now)
                    and not _have_other_files(was, now)
                    and not self._is_within_another_key(was, now)
                )
                (self.refused if by_the_rules else self.rekeyed).append((was, now))

    @cached_property
    def ops(self) -> tuple[StateOp, ...]:
        return diff(self.old.graph, self.new.graph)

    @cached_property
    def errors(self) -> list[Mistake]:
        """The mistakes of both commits and of the step between them, one by
        one. Those of manifests that do not load are not among them."""
        return [
            *_of_side(self.old.mistakes, "from"),
            *_of_side(self.with_what_became(self.new.mistakes), "to"),
            *(self.refused_keys() if self.new.mistakes or self._both_compile else ()),
        ]

    @cached_property
    def warnings(self) -> list[Mistake]:
        """What to look at in this step and in the commit that it leads to,
        one by one, without the data files that no manifest takes."""
        found = _of_side(
            (
                slip
                for slip in self.new.slips
                # `broken_paths` tells the paths that led to a record before.
                if slip.lacks is None or self.old.records.with_file(slip.lacks) is None
            ),
            "to",
        )

        if self._both_compile:
            found += [*_mixed_types(self.new, self.ops), *self.broken_paths()]

            if not self.errors:  # A refused plan changes no key and no parent.
                found += [*self.changed_keys(), *self.changed_parents()]

        return found

    @property
    def _both_compile(self) -> bool:
        return not self.old.errors and not self.new.errors

    def _find_again(self) -> None:
        """Fill `now` and `taken` with the records that both sides have. Two
        are the same for the first of these reasons that holds:

        1. They have the same key and the same files, at any path.
        2. They have the same path, and the same key or the same files.
        3. The files of one that left its path lie at another one now.
        4. They say the same apart from their keys.
        5. They have the same path.

        The third and the fourth reason go from the outside in, because a
        record moves with the one around it."""
        old = self.old.sources
        others: list[Source] = []

        for now in self.new.sources.values():
            was = self.old_keys.get(now.facts.key)

            if was is not None and content_of(was) == content_of(now):
                self._take(was, now)
            else:
                others.append(now)

        stayed = [
            (old[now.path], now)
            for now in others
            if now.path in old and now.path not in self.now
        ]

        for was, now in stayed:
            if was.facts.key == now.facts.key or content_of(was) == content_of(now):
                self._take(was, now)

        arrived = [
            now
            for now in others
            if now.path not in old or content_of(old[now.path]) != content_of(now)
        ]

        for level in _from_the_outside_in(old):
            arrived = self._find_by_files(self._left(level), arrived)
            self._find_by_what_they_say(self._left(level))

        for was, now in stayed:
            if was.path not in self.now and now.path not in self.taken:
                self._take(was, now)

    def _take(self, was: Source, now: Source) -> None:
        self.now[was.path] = now
        self.taken.add(now.path)

    def _left(self, sources: Iterable[Source]) -> list[Source]:
        return [
            was
            for was in sources
            if was.path not in self.now
        ]

    def _find_by_files(
        self,
        left: list[Source],
        arrived: list[Source],
    ) -> list[Source]:
        """Find each record that left its path by its files, among the records
        that have files now which their path had not before, and return the
        other ones of these.

        Of several with the same files, it is one of the same kind that lies in
        the same record as before, and then the one with the longest end of the
        path in common, as in a folder that has another name. A record of
        another kind can have the same files by chance, such as a number alone,
        so it has to be the only one that has them."""
        sought = {
            was.path: (_kind_of(self.old, was), content_of(was))
            for was in left
        }
        around = {
            was.path: self._around(was)
            for was in left
        }
        offered = {
            now.path: (_kind_of(self.new, now), content_of(now))
            for now in arrived
        }
        wanted = set(sought.values())
        fitting = [
            now
            for now in arrived
            if offered[now.path] in wanted
        ]
        longest = max(
            (
                was.path.count("/") + 1
                for was in left
            ),
            default=0,
        )
        found: set[str] = set()

        for in_the_same, names in product((True, False), range(longest, -1, -1)):
            if not fitting:
                break

            alike: dict[tuple, deque[Source]] = defaultdict(deque)

            for now in fitting:
                alike[offered[now.path], in_the_same and now.parent, _end_of(now.path, names)].append(now)

            for was in left:
                there = alike[sought[was.path], in_the_same and around[was.path], _end_of(was.path, names)]

                if there:
                    now = there.popleft()
                    self._take(was, now)
                    found.add(now.path)

            left = self._left(left)
            fitting = [
                now
                for now in fitting
                if now.path not in found
            ]

        there = {
            content_of(now): now
            for now in arrived
            if now.path not in found
        }

        for was in left:
            now = there.get(content_of(was))

            if now is not None and content_of(was) in self._of_one_record:
                self._take(was, now)
                found.add(now.path)

        return [
            now
            for now in arrived
            if now.path not in found
        ]

    @cached_property
    def _of_one_record(self) -> set[tuple]:
        """The files that no two records of one side have."""
        sides = [
            Counter(map(content_of, side.sources.values()))
            for side in (self.old, self.new)
        ]

        return {
            content
            for content in sides[0].keys() | sides[1].keys()
            if max(sides[0][content], sides[1][content]) == 1
        }

    def _around(self, was: Source) -> str | None:
        """Where the record around one of the from side is now, or None for a
        record that lies in no other one."""
        around = self.old.sources.get(was.parent)

        if around is None:
            return None

        return (self._again(around) or around).path

    def _find_by_what_they_say(self, left: list[Source]) -> None:
        """Find each record that left its path and its key by the new record
        that says the same apart from its key. One that says no more than
        another record of its commit is not recognised."""
        gone = {
            said: was
            for was in left
            if self._can_be_another(self.old, was, self.new_keys)
            for said in _apart_from_the_key(self.old, was)
        }

        if not gone:
            return

        came = {
            said: now
            for path, now in self.new.sources.items()
            if path not in self.taken and self._can_be_another(self.new, now, self.old_keys)
            for said in _apart_from_the_key(self.new, now)
        }
        alike = gone.keys() & came.keys()

        if alike:
            for side in (self.old, self.new):
                counts = Counter(
                    said
                    for source in side.sources.values()
                    for said in _apart_from_the_key(side, source)
                    if said in alike
                )
                alike = {
                    said
                    for said in alike
                    if counts[said] == 1
                }

        for said, was in sorted(gone.items(), key=lambda item: len(item[0][0])):  # the fewest left out first
            if said in alike and was.path not in self.now and came[said].path not in self.taken:
                self._take(was, came[said])

    @staticmethod
    def _can_be_another(
        compiled: Compiled,
        source: Source,
        keys: Mapping[Key, Source],
    ) -> bool:
        """Whether a record can have another key on the other side, which has
        these. A key within that of the record around is a place that one
        record leaves to another, as when all numbers move up."""
        return source.facts.key not in keys or _own_part(compiled, source) is not None

    def _is_within_another_key(self, was: Source, now: Source) -> bool:
        """Whether two keys start with that of the record around and go on
        alike. A move changes such a key, and so does another key of that
        record."""
        own = _own_part(self.old, was)

        return own is not None and own == _own_part(self.new, now)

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
                group=self._change_of(was, now),
            )

    def _change_of(self, was: Source, now: Source) -> str:
        """What changed in the key of a record, the same for all records that
        one change gave another key. The records in a folder that are numbered
        anew are such a change."""
        own, other = _own_part(self.old, was), _own_part(self.new, now)

        if None in (own, other) or own == other:
            return renamed(was.facts.key, now.facts.key)

        return f"{was.facts.key.removesuffix(own)} {now.facts.key.removesuffix(other)}"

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
                statement.giver == "ParentEdge"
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

    # --- references that led to a record --------------------------------------

    def broken_paths(self) -> Iterator[Mistake]:
        """The references by a path that was one of a record and is one of none
        now. A record can keep the path of a file that it had itself, and a
        reference with `on_missing="defer"` can wait for a record that is
        gone."""
        before, after = self.old.records, self.new.records

        for source in self.new.sources.values():
            for reference in source.facts.paths:
                was = before.with_file(reference.path)

                if was is None or after.with_file(reference.path) or self._again(was) is source:
                    continue

                yield self._broken(source, reference, reference.path, was, GIVES_NOTHING)

            for statement in source.facts.statements:
                was = before.at(statement.other) if statement.on_missing == "defer" else None

                if was is None or after.named(statement.other) or self._again(was) is None:
                    continue

                yield self._broken(source, statement, statement.other, was, "so the relationship waits")

    def _broken(
        self,
        source: Source,
        stated: PathReference | Statement,
        path: str,
        was: Source,
        so: str,
    ) -> Mistake:
        file = source.path_of(stated.file)
        became, group = self._what_became(path, was)
        close = "" if group else self._close.get((file, stated.place), "")

        return Mistake(
            "BROKEN_PATH",
            file,
            stated.place,
            f"no record has the path {path} any more, {so}; {became}{close}",
            key=source.facts.key,
            group=group and f"{so} {group}",
        )

    @cached_property
    def _close(self) -> dict[tuple[str, str], str]:
        """The ends of the messages about paths that lead to no record and are
        close to that of one, by file and place."""
        return {
            (slip.path, slip.place): slip.message.partition(GIVES_NOTHING)[2]
            for slip in self.new.slips
        }

    def with_what_became(
        self,
        mistakes: Iterable[Mistake],
    ) -> Iterator[Mistake]:
        """The mistakes of the to side. One about a reference that led to a
        record before says what became of that record. It is left out when the
        record has no key now, or another one by the rules alone. Each of these
        is a mistake of its own, and without it the reference is right."""
        refused = {
            was.path
            for was, _ in self.refused
        }

        for mistake in mistakes:
            led_to = [] if mistake.lacks is None else self.old.records.named(mistake.lacks)

            if len(led_to) != 1:
                yield mistake

                continue

            if led_to[0].path in refused:
                continue

            became, group = self._what_became(mistake.lacks, led_to[0])

            if became is not None:
                lacks = f"{NO_RECORD} {mistake.lacks}"
                close = mistake.message.removeprefix(lacks) if group is None else ""  # for a record that is gone
                yield replace(mistake, message=f"{lacks}; {became}{close}", group=group)

    @cached_property
    def _keyless(self) -> tuple[str, ...]:
        """The folders of the records of the to side that have no key. What
        lies in them is not compiled."""
        return tuple(
            f"{path}/"
            for path, source in self.new.sources.items()
            if source.facts.key is None
        )

    @cached_property
    def _unclaimed(self) -> set[str]:
        """The data files of the to side that no manifest takes."""
        return {
            path
            for warning in self.new.unclaimed
            for path, _ in warning.places
        }

    def _again(self, was: Source) -> Source | None:
        """What a record of the from side is on the to side. A key that can
        pass to another record says less than the files."""
        by_key, by_files = self.new_keys.get(was.facts.key), self.now.get(was.path)

        if _own_part(self.old, was) is None:
            return by_key or by_files

        return by_files or (by_key if by_key and by_key.path not in self.taken else None)

    def _what_became(
        self,
        text: str,
        was: Source,
    ) -> tuple[str | None, str | None]:
        """What to say of the record that a reference with this text led to, and
        the group of the message: a folder that moved and a prefix that all
        keys changed are one mistake, and so is a file that no manifest takes.
        A record that is gone has no group.

        There is nothing to say when the text was a key, and the record or the
        one around it has none now."""
        now = self._again(was)
        by_key = text == was.facts.key

        if now is None and was.path.startswith(self._keyless):
            return None, None

        if now is None and printable(was.main) in self._unclaimed:
            return f"the record that had it is gone, because no manifest takes {was.main} now", was.main

        if now is None:
            other = was.path if by_key else was.facts.key

            return f"the record that had it{'' if other in (None, text) else f', {other},'} is gone", None

        if by_key and text != was.path:
            key = now.facts.key

            return key and f"the record that had it has the key {key} now", key and renamed(text, key)

        path = now.path if text == was.path != was.main else now.main  # The path of a file leads to a file.

        return f"the record that had it is at {path}", renamed(text, path)


def _by_key(sources: Mapping[str, Source]) -> dict[Key, Source]:
    return {
        source.facts.key: source
        for source in sources.values()
        if source.facts.key is not None
    }


def _kind_of(compiled: Compiled, source: Source) -> frozenset[str]:
    """The labels that the manifests with an identity declare for a record. One
    that only adds a label makes no kind."""
    return frozenset().union(*(
        compiled.labels[name]
        for name in source.facts.matched
        if name in compiled.kinds
    ))


def _from_the_outside_in(sources: Mapping[str, Source]) -> list[list[Source]]:
    """The records that lie in no other one, those that lie in one of these,
    and so on. A record comes after the one around it in the order of paths."""
    levels: list[list[Source]] = []
    level_of: dict[str | None, int] = {}

    for path, source in sources.items():
        level = level_of[path] = level_of.get(source.parent, -1) + 1

        if level == len(levels):
            levels.append([])

        levels[level].append(source)

    return levels


def _end_of(path: str, names: int) -> tuple[str, ...]:
    """The last names of a path. A shorter path is its own end alone."""
    return (*[""] * (names - path.count("/") - 1), *path.split("/")[-names:]) if names else ()


def content_of(source: Source) -> tuple:
    """The files that a source reads. The main one goes without its name, so a
    data file that became a folder with one file has the same content."""
    main = source.marker or source.path.rpartition("/")[2]

    return tuple(sorted(
        ("" if name == main else name, blob)
        for name, blob in source.files
    ))


def _apart_from_the_key(
    compiled: Compiled,
    source: Source,
) -> Iterator[tuple[tuple[str, ...], frozenset, frozenset]]:
    """What a record says apart from its key and its folder: its labels, and its
    properties and references. Several properties can hold the key, so it comes
    without each of these and without all of them, with the names that are left
    out. Nothing comes for a record that says no more than its key."""
    facts = source.facts
    keys = {facts.key, _own_part(compiled, source)} - {None}
    holders = tuple(
        name
        for name, value in facts.props.items()
        if str(value) in keys  # a key can come from a whole number
    )
    references = [
        *(
            (statement.type, statement.other, statement.incoming)
            for statement in facts.statements
            if statement.giver != "ParentEdge"
        ),
        *(
            (reference.type, reference.path)
            for reference in facts.paths
        ),
    ]

    for left_out in dict.fromkeys([*zip(holders), holders]):
        said = frozenset((
            *(
                (name, repr(value))  # 1, 1.0 and True are equal
                for name, value in facts.props.items()
                if name not in left_out
            ),
            *references,
        ))

        if said:
            yield left_out, facts.labels, said


def _have_other_files(was: Source, now: Source) -> bool:
    """Whether a file that the rules of both sides read has changed."""
    before, after = dict(content_of(was)), dict(content_of(now))

    return any(
        before[name] != after[name]
        for name in before.keys() & after.keys()
    )


def _left_its_key(was: Source, now: Source) -> bool:
    """Whether a record that had its path as its key has moved. It becomes
    another node under any rules. Another layout gives the same file the path
    of its folder, or the other way round."""
    return was.facts.key == was.path and was.main != now.main


def _own_part(compiled: Compiled, source: Source) -> str | None:
    """What a key has after that of the record around and a slash, or None for
    one that does not start with it."""
    around, key = compiled.sources.get(source.parent), source.facts.key
    start = around and f"{around.facts.key}/"

    return key.removeprefix(start) if start and key and key.startswith(start) else None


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
    changed = {
        op.key
        for op in ops
        if isinstance(op, (CreateNode, SetProps, AddLabel, RemoveLabel))
    }

    if not changed:
        return

    sources = _by_key(new.sources)
    kinds = {
        key: _kind_of(new, source)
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
