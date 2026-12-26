"""From a commit to its graph.

`Compiler.compile` finds the sources of a tree, evaluates each one, and brings
them together: every key names one node, every reference finds its node, and
the statements of one relationship are joined. `Compiler.plan` compares two
commits.

A mistake stops the source or the reference that it is in and nothing else, so
one compile lists every mistake of a commit.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property, partial
from itertools import chain
from types import MappingProxyType

import pygit2

from .context import Candidate, Parent, answer
from .errors import RulesError
from .facts import Facts, declared_names, evaluate, signature
from .gitio import TreeView
from .loader import load_rules
from .mistakes import Mistake, entries
from .model import Edge, Key, NodeRecord, Snapshot
from .ops import CompileError, CompileWarning, PendingEdge
from .plan import Plan
from .references import PathReference, Statement, type_problem
from .rules import Rules
from .sources import Found, Source, find_sources, unclaimed_warnings
from .step import plan_between, plan_without_changes
from .text import shown
from .values import Value, same_value

"""
A number that is raised when a commit compiles to another graph than before. A
graph that was loaded under another one is compared whole before it is changed.
"""
COMPILE_VERSION = 1


@dataclass(frozen=True)
class Compiled:
    """The graph of one commit, and what became of each of its sources.

    `graph` holds what the sources and the references without a mistake give.
    `sources` has every data file and folder that a manifest takes, also those
    with a mistake. `errors` lists all mistakes, and `warnings` the data files
    that no manifest takes. `unused` names the rules that applied to nothing,
    and is empty beside an error, which can be the reason. `labels` holds
    those that each manifest declares, by its name in `Facts.matched`."""

    commit: str | None  # None for a tree that no commit names
    tree: str
    rules: str | None  # the id of the rules
    compile_version: int
    foreign_relationships: str
    graph: Snapshot
    sources: Mapping[str, Source]  # by path
    pending: tuple[PendingEdge, ...]
    errors: tuple[CompileError, ...]
    warnings: tuple[CompileWarning, ...]
    unused: tuple[str, ...]
    labels: Mapping[str, frozenset[str]]


class Compiler:
    """Compiles commits of one repository, given as a path or as a
    `pygit2.Repository`.

    It keeps the facts of every source that it has evaluated, so a source that
    two commits share is evaluated once. A new compiler starts without
    them."""

    def __init__(self, repo: pygit2.Repository | str | os.PathLike):
        self.repo = repo if isinstance(repo, pygit2.Repository) else pygit2.Repository(os.fspath(repo))
        self._kept: dict[tuple, Facts | tuple[str, str]] = {}

    def compile(self, ref) -> Compiled:
        """The graph of a commit or of a tree. Raises RulesError when its
        manifests do not load."""
        tree = TreeView(self.repo, ref)

        return self._compiled(tree, load_rules(tree))

    def plan(self, from_ref, to_ref) -> Plan:
        """The change from one commit to another. Each side is a ref or a
        `Compiled`, and `from_ref=None` plans from nothing. A plan between two
        equal trees is empty, and no source is looked at."""
        old, new = (
            side if side is None or isinstance(side, Compiled) else TreeView(self.repo, side)
            for side in (from_ref, to_ref)
        )

        if old is None:
            return plan_between(None, self._side(new))

        if _tree_of(old) == _tree_of(new):
            return plan_without_changes(self._side(old, evaluated=False), self._side(new, evaluated=False))

        return plan_between(self._side(old), self._side(new))

    def _side(
        self,
        side: Compiled | TreeView,
        evaluated: bool = True,
    ) -> Compiled:
        """A side of a plan. The errors of manifests that do not load are
        those of the side."""
        if isinstance(side, Compiled):
            return side

        try:
            rules = load_rules(side)
        except RulesError as exc:
            return _put_together(side, None, Found(), exc.errors)

        return self._compiled(side, rules) if evaluated else _put_together(side, rules, Found())

    def _compiled(self, tree: TreeView, rules: Rules | None) -> Compiled:
        if rules is None:
            return _put_together(tree, None, Found())

        return _put_together(tree, rules, find_sources(rules, tree, partial(self._facts_of, rules, tree)))

    def _facts_of(
        self,
        rules: Rules,
        tree: TreeView,
        candidate: Candidate,
        parent: Parent | None,
    ) -> Facts:
        """The facts of a candidate, evaluated or kept.

        What the facts depend on beside the signature are the answers to the
        questions that the rules asked. `_kept` holds the first question under
        the signature, the next one under the signature and the first answer,
        and the facts under all the answers."""
        digest = signature(rules, candidate, parent)
        known = (digest,)

        while isinstance(found := self._kept.get(known), tuple):
            known += (answer(found, candidate, parent, tree),)

        if found is not None:
            return found

        facts = evaluate(rules, candidate, parent, tree)
        known = (digest,)

        for question, reply in facts.asked:
            self._kept[known] = question
            known += (reply,)

        self._kept[known] = facts

        return facts


def _tree_of(side: Compiled | TreeView) -> str:
    return side.tree if isinstance(side, Compiled) else side.id


def _put_together(
    tree: TreeView,
    rules: Rules | None,
    found: Found,
    errors: tuple[CompileError, ...] = (),
) -> Compiled:
    """The graph that the sources of a tree give together. `errors` holds
    those of manifests that do not load."""
    together = _Together(tree, rules, found)
    errors = errors or entries(CompileError, together.mistakes)

    return Compiled(
        commit=tree.commit,
        tree=tree.id,
        rules=rules and rules.id,
        compile_version=COMPILE_VERSION,
        foreign_relationships=rules.foreign_relationships if rules else "fail",
        graph=together.graph(),
        sources=MappingProxyType(found.sources),
        pending=together.pending(),
        errors=errors,
        warnings=unclaimed_warnings(found.unclaimed),
        unused=() if errors or rules is None else _unused(rules, found),
        labels=MappingProxyType({
            loaded.qualname: loaded.labels
            for loaded in (rules.manifests if rules else ())
        }),
    )


# --- the sources of a commit together -----------------------------------------

_Stated = tuple[Source, Statement]


class _Together:
    """Resolves the keys, the references and the relationships of a commit.
    `mistakes` holds what is wrong with the sources and between them."""

    def __init__(
        self,
        tree: TreeView,
        rules: Rules | None,
        found: Found,
    ):
        self.tree = tree
        self.rules = rules
        self.found = found
        self.mistakes: list[Mistake] = []
        self.holders: dict[Key, list[Source]] = {}
        self.stated: dict[Edge, list[_Stated]] = {}
        self.waiting: dict[tuple[Edge, str, str, str], list[_Stated]] = {}

        for source in found.sources.values():
            self._note_the_problems(source)

            if source.facts.key is not None:
                self.holders.setdefault(source.facts.key, []).append(source)

        self._refuse_shared_keys()
        self.nodes = {
            key: NodeRecord(sources[0].facts.labels, sources[0].facts.props)
            for key, sources in self.holders.items()
            if self._is_sound(sources)
        }

        for sources in self.holders.values():
            for source in sources:
                self._resolve(source)

        self.edges = self._joined(self.stated)
        self.obligations = self._joined(self.waiting)

    @staticmethod
    def _is_sound(sources: list[Source]) -> bool:
        """Whether a key has one source and that source has no mistake."""
        return len(sources) == 1 and not sources[0].facts.problems

    def _note_the_problems(self, source: Source) -> None:
        waiting = len(self.found.waiting.get(source.path, ()))

        for problem in source.facts.problems:
            self.mistakes.append(
                Mistake(
                    problem.code,
                    source.path_of(problem.file),
                    problem.place,
                    problem.message,
                    key=source.facts.key,
                    rule=problem.rule,
                    group=problem.group or None,
                    waiting=waiting,
                )
            )
            waiting = 0  # One entry of the source speaks for those below it.

    def _refuse_shared_keys(self) -> None:
        for key, sources in self.holders.items():
            if len(sources) > 1:
                self.mistakes += [
                    Mistake(
                        "DUPLICATE_KEY",
                        source.path,
                        "",
                        f"{len(sources)} sources have the key {key}, and a key is that of one node",
                        key=key,
                    )
                    for source in sources
                ]

    # --- references -----------------------------------------------------------

    def _resolve(self, source: Source) -> None:
        for statement in source.facts.statements:
            self._resolve_statement(source, statement)

        for reference in source.facts.paths:
            other = self._by_file.get(reference.path)

            if other is not None and other.facts.key is not None:
                self._refer_by_path(source, reference, other.facts.key)

    @cached_property
    def _by_file(self) -> dict[str, Source]:
        """The source of each file that one reads."""
        return {
            source.path_of(name): source
            for source in self.found.sources.values()
            for name, _ in source.files
        }

    def _refer_by_path(
        self,
        source: Source,
        reference: PathReference,
        key: Key,
    ) -> None:
        problem = type_problem(reference.type, self.rules)

        if problem is not None:
            code, message = problem
            self._refuse(
                code,
                source,
                reference,
                f"holds the path of {key}, and {reference.type}, from the name of the field, {message}",
            )

            return

        self.stated.setdefault((source.facts.key, reference.type, key), []).append(
            (
                source,
                Statement(
                    type=reference.type,
                    key=key,
                    incoming=False,
                    on_missing="fail",
                    gate=None,
                    props={},
                    file=reference.file,
                    place=reference.place,
                    rule="",
                ),
            )
        )

    @cached_property
    def _keys_to_come(self) -> set[bytes]:
        """What can be the key of a record that has none because of a mistake,
        in its own files or in the folder around it: its path, and each word of
        its files."""
        files = list(chain.from_iterable(self.found.waiting.values()))

        for source in self.found.sources.values():
            if source.facts.key is None:
                files += [
                    source.path_of(name)
                    for name, _ in source.files
                ]

        found = set()

        for file in files:
            found.update(re.findall(rb"[^\s\"',\[\]{}]+", self.tree.read(file) or b""))
            found.update(
                path.encode("utf-8", "surrogateescape")
                for path in (file, file.rpartition("/")[0])
            )

        return found

    def _resolve_statement(
        self,
        source: Source,
        statement: Statement,
    ) -> None:
        """Hold a statement as a relationship, or as one that waits for its
        other node, or note that the node is missing. A reference to a source
        with a mistake is no second mistake, also when that source has no key
        yet."""
        others = self.holders.get(statement.key)

        if others is None and statement.key.encode() in self._keys_to_come:
            return

        gate = statement.gate
        ends = (source.facts.key, statement.key)
        src, dst = reversed(ends) if statement.incoming else ends
        edge = (src, statement.type, dst)

        if others is not None and (
            gate is None or not self._is_sound(others) or gate.passes(others[0].facts.labels)
        ):
            self.stated.setdefault(edge, []).append((source, statement))
        elif statement.on_missing == "defer":
            missing = "src" if statement.incoming else "dst"
            reason = ("no_source", "") if others is None else ("gate", gate.text)
            self.waiting.setdefault((edge, missing, *reason), []).append((source, statement))
        elif others is None:
            message = f"no source has the key {statement.key}"
            self._refuse("DANGLING_REF", source, statement, message, statement.rule)
        else:
            labels = ", ".join(sorted(others[0].facts.labels))
            message = f"{statement.key} is no {gate.text}; its labels are {labels}"
            self._refuse("DANGLING_REF", source, statement, message, statement.rule)

    def _refuse(
        self,
        code: str,
        source: Source,
        stated: Statement | PathReference,
        message: str,
        rule: str | None = None,
    ) -> None:
        self.mistakes.append(
            Mistake(
                code,
                source.path_of(stated.file),
                stated.place,
                message,
                key=source.facts.key,
                rule=rule,
            )
        )

    # --- relationships --------------------------------------------------------

    def _joined(
        self,
        stated: Mapping[tuple, list[_Stated]],
    ) -> dict[tuple, Mapping[str, Value]]:
        """The properties of each relationship, joined over the statements that
        give it. One with two values for a property is left out."""
        joined = {}

        for edge, statements in stated.items():
            props = statements[0][1].props if len(statements) == 1 else self._join(statements)

            if props is not None:
                joined[edge] = props

        return joined

    def _join(self, statements: list[_Stated]) -> Mapping[str, Value] | None:
        """The properties that the statements give together, or None after
        noting the ones that differ. Two records with one key are a mistake of
        their own, so nothing is noted between them."""
        givers: dict[str, _Stated] = {}
        is_sound = True

        for source, statement in statements:
            conflicts = []

            for name, value in statement.props.items():
                other, first = givers.setdefault(name, (source, statement))
                are_copies = other is not source and other.facts.key == source.facts.key

                if not are_copies and not same_value(first.props[name], value):
                    conflicts.append(
                        f"{name} is {shown(value)} here and {shown(first.props[name])} in "
                        f"{_where(other, first)}"
                    )

            if conflicts:
                is_sound = False
                ends = (source.facts.key, statement.key)
                src, dst = reversed(ends) if statement.incoming else ends
                message = f"({src})-[{statement.type}]->({dst}) is stated twice; {', '.join(conflicts)}"
                self._refuse("EDGE_CONFLICT", source, statement, message, statement.rule)

        if not is_sound:
            return None

        return {
            name: statement.props[name]
            for name, (_, statement) in givers.items()
        }

    # --- what they give -------------------------------------------------------

    def graph(self) -> Snapshot:
        return Snapshot(
            self.nodes,
            {
                edge: props
                for edge, props in self.edges.items()
                if edge[0] in self.nodes and edge[2] in self.nodes
            },
        )

    def pending(self) -> tuple[PendingEdge, ...]:
        """The references that wait, of the sources without a mistake, in the
        order of their places."""
        found = [
            PendingEdge(
                *edge,
                missing=missing,
                reason=reason,
                props=props,
                places=tuple(
                    (source.path_of(statement.file), statement.place)
                    for source, statement in self.waiting[edge, missing, reason, gate]
                ),
                gate=gate,
            )
            for (edge, missing, reason, gate), props in self.obligations.items()
            if edge[2 if missing == "src" else 0] in self.nodes
        ]

        return tuple(sorted(found, key=lambda each: each.places[0]))


def _where(source: Source, statement: Statement) -> str:
    path = source.path_of(statement.file)

    return f"{path}: {statement.place}" if statement.place else path


def _unused(rules: Rules, found: Found) -> tuple[str, ...]:
    """A line for each rule that applied to no source, and for each pattern of
    `ignore_paths` that covers no data file."""
    facts = [
        source.facts
        for source in found.sources.values()
    ]
    matched = set().union(*(each.matched for each in facts))
    used = set().union(*(each.used for each in facts))
    lines = []

    for loaded in rules.manifests:
        if loaded.qualname in matched:
            lines += [
                f"{name} applied to no source"
                for name in declared_names(loaded)
                if name not in used
            ]
        else:
            lines.append(f"{loaded.path}: {loaded.qualname.removeprefix(f'{loaded.dataset}.')} takes no source")

    lines += [
        f'GraphRules.ignore_paths: "{pattern}" covers no data file'
        for pattern in rules.ignore_paths
        if pattern not in found.covering
    ]

    return tuple(lines)
