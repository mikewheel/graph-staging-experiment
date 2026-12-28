"""The plan between two compiled commits, and the checks that compare them.

A node can go although both commits are fine: its record was deleted, or has
another key. The checks look at the records of both sides, and `pairs.py` says
which of them are the same.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import replace
from functools import cached_property
from itertools import chain
from typing import TYPE_CHECKING

from .mistakes import Mistake, entries
from .model import Snapshot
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
from .pairs import Pairs, by_key, have_the_same_files, kind_of, own_part
from .plan import Plan, Side
from .references import PathReference, Statement
from .sources import Source
from .text import GIVES_NOTHING, NO_RECORD, renamed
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


# --- the checks ---------------------------------------------------------------


class Step:
    """The checks that compare two commits. They are for commits that both
    compile, apart from `refused_keys` and `with_what_became`. `errors` and
    `warnings` hold what they find, and `ops` leads from the graph of one
    commit to that of the other.

    `pairs` says which records are the same. `rekeyed` holds those with another
    key as pairs of a source before and after, and `refused` those whose key
    the manifests alone changed. `by_the_rules` has the paths of the refused
    ones on the from side, and of the records in one of them whose keys only
    start with its key: all of them have their old keys again once the refused
    ones have."""

    def __init__(self, old: Compiled, new: Compiled):
        self.old = old
        self.new = new
        self.pairs = Pairs(old, new)
        self.rekeyed: list[tuple[Source, Source]] = []
        self.refused: list[tuple[Source, Source]] = []
        self.by_the_rules: set[str] = set()

        for path, now in sorted(self.pairs.now.items()):  # a record comes after the one around it
            was = old.sources[path]

            if None in (was.facts.key, now.facts.key) or was.facts.key == now.facts.key:
                continue

            if self._is_refused(was, now):
                self.refused.append((was, now))
                self.by_the_rules.add(path)
            else:
                self.rekeyed.append((was, now))

                if (
                    was.parent in self.by_the_rules
                    and self._keeps_its_own_part(was, now)
                    and self._keeps_its_start(was, now)
                ):
                    self.by_the_rules.add(path)

    def _is_refused(self, was: Source, now: Source) -> bool:
        """Whether the manifests alone gave a record another key. None of its
        files was edited then, and those of before would give it the old key.

        They would not when the record moved and had its path as its key, or
        moved to another kind. A key that starts with that of the record around
        follows it, whatever the manifests say."""
        if self.old.rules == self.new.rules or not have_the_same_files(was, now):
            return False

        moved = was.main != now.main
        had_its_path = was.facts.key == was.path

        if moved and (had_its_path or self._is_of_another_kind(was, now)):
            return False

        if had_its_path or own_part(self.old, was) is None:
            return True

        follows = was.parent in self.by_the_rules and self._keeps_its_own_part(was, now)

        return not follows and self._keeps_its_start(was, now)

    def _is_of_another_kind(self, was: Source, now: Source) -> bool:
        """Whether other manifests take a record, and not the same ones under
        other names. Two kinds can have a label in common, so labels tell this
        only when neither commit has a manifest of the other."""
        before = self.old.kinds.keys() & was.facts.matched
        after = self.new.kinds.keys() & now.facts.matched
        are_known = not before.isdisjoint(self.new.kinds) or not after.isdisjoint(self.old.kinds)

        return before.isdisjoint(after) and (
            are_known or kind_of(self.old, was).isdisjoint(kind_of(self.new, now))
        )

    def _keeps_its_own_part(self, was: Source, now: Source) -> bool:
        """Whether two keys start with that of the record around and go on
        alike."""
        own = own_part(self.old, was)

        return own is not None and own == own_part(self.new, now)

    def _keeps_its_start(self, was: Source, now: Source) -> bool:
        """Whether the record around one has the key that it had, or would have
        it under the manifests of before. Those of now can make a data file of
        its folder."""
        around = self.old.sources[was.parent]
        around_now, found = self.new.sources.get(now.parent), self.pairs.now.get(around.path)

        if around_now is not None and around_now.facts.key == around.facts.key:
            return True

        return (
            found is not None
            and (found is around_now or was.main == now.main and found.path == around.main)
            and (found.facts.key == around.facts.key or around.path in self.by_the_rules)
        )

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
            found += self.broken_paths()

            if not self.errors:  # A refused plan changes nothing.
                found += [*_mixed_types(self.new, self.ops), *self.changed_keys(), *self.changed_parents()]

        return found

    @property
    def _both_compile(self) -> bool:
        return not self.old.errors and not self.new.errors

    # --- records with another key ---------------------------------------------

    def changed_keys(self) -> Iterator[Mistake]:
        for was, now in self.rekeyed:
            old_key, key = was.facts.key, now.facts.key
            moved = "" if was.path == now.path or was.main == now.main else f"{was.path} moved here. "
            left = (
                f"the node {old_key} is deleted"
                if old_key not in self.pairs.new_keys
                else f"another record takes over the node {old_key}"
            )
            taken = (
                f"{key} is created"
                if key not in self.pairs.old_keys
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
        anew are such a change. Files that get other names are one each."""
        own, other = own_part(self.old, was), own_part(self.new, now)
        are_paths = was.facts.key == was.path and now.facts.key == now.path

        if None in (own, other) or own == other or are_paths:
            return renamed(was.facts.key, now.facts.key)

        return f"{was.facts.key.removesuffix(own)} {now.facts.key.removesuffix(other)}"

    def refused_keys(self) -> Iterator[Mistake]:
        for was, now in self.refused:
            yield Mistake(
                "REIDENTIFICATION_UNSUPPORTED",
                now.path,
                "",
                f"the manifests give this record the key {now.facts.key} in place of {was.facts.key}, "
                "and none of its files was edited. A new key makes a new node, and whatever other programs "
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
        for key, now in self.pairs.new_keys.items():
            was = self.pairs.old_keys.get(key)

            if was is None or not any(
                statement.giver == "ParentEdge"
                for statement in was.facts.statements
            ):
                continue

            old_parent = self.old.sources[was.parent]
            parent = self.new.sources.get(now.parent)

            if parent is None:
                now_under = "has no parent now"
            elif parent.facts.key == old_parent.facts.key or parent is self.pairs.now.get(old_parent.path):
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
        for mistake in mistakes:
            led_to = [] if mistake.lacks is None else self.old.records.named(mistake.lacks)

            if len(led_to) != 1:
                yield mistake

                continue

            [was] = led_to

            if was.path in self.by_the_rules and (
                mistake.lacks == was.facts.key
                or mistake.lacks == was.path and self.pairs.now[was.path].main == was.main
            ):
                continue

            became, group = self._what_became(mistake.lacks, was)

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

    def _again(self, was: Source) -> Source | None:
        """What a reference to a record of the from side can lead to now: the
        record that has its node. A key within that of the record around is a
        place that one record leaves to another, so the files say more."""
        if was.facts.key in self.pairs.new_keys and own_part(self.old, was) is None:
            return self.pairs.new_keys[was.facts.key]

        return self.pairs.now.get(was.path)

    def _waits(self, was: Source) -> bool:
        """Whether a record that is not found lies in a folder without a key
        now. The folder can have moved."""
        around = self.old.sources.get(was.parent)

        while around is not None and around.path not in self.pairs.now:
            around = self.old.sources.get(around.parent)

        return was.path.startswith(self._keyless) or (
            around is not None and self.pairs.now[around.path].facts.key is None
        )

    def _what_became(
        self,
        text: str,
        was: Source,
    ) -> tuple[str | None, str | None]:
        """What to say of the record that a reference with this text led to, and
        the group of the message: a folder that moved and a prefix that all
        keys changed are one mistake, and so is a manifest that no longer takes
        its records. A record that is gone has no group.

        There is nothing to say when the text was a key, and the record or the
        one around it has none now."""
        now = self._again(was)
        by_key = text == was.facts.key

        if now is None and self._waits(was):
            return None, None

        if now is None and was.main in self.new.unclaimed_files:
            manifests = " and ".join(was.facts.matched)

            return f"the record that had it is gone, because no manifest takes {was.main} now", manifests

        if now is None:
            other = was.path if by_key else was.facts.key

            return f"the record that had it{'' if other in (None, text) else f', {other},'} is gone", None

        if by_key and text != was.path:
            key = now.facts.key

            return key and f"the record that had it has the key {key} now", key and renamed(text, key)

        path = now.path if text == was.path != was.main else now.main  # The path of a file leads to a file.

        return f"the record that had it is at {path}", renamed(text, path)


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

    sources = by_key(new.sources)
    kinds = {
        key: kind_of(new, source)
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
