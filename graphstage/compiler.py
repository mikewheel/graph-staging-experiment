"""From a commit to its graph.

`Compiler.compile` finds the sources of a tree, evaluates each one, and brings
them together: every key names one node, every reference finds its node, and
the statements of one relationship are joined. `Compiler.plan` compares two
commits.

A mistake stops the source or the reference that it is in and nothing else, so
one compile lists the mistakes of all sources.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import chain
from types import MappingProxyType

import pygit2

from .cache import Cache, CacheFile, Entry
from .context import Candidate, Parent, answer
from .errors import RulesError, UnknownRefError
from .facts import Facts, declared_names, signature, signature_after
from .gitio import TreeView, join, repository_of
from .loader import load_rules
from .mistakes import Mistake, entries
from .model import Edge, Key, Snapshot
from .ops import CompileError, CompileWarning, PendingEdge
from .plan import Plan
from .references import PathReference, Statement, type_problem
from .rules import Rules
from .sources import Found, Source, by_file, find_sources, unclaimed_warnings
from .step import plan_between
from .text import arrow, near, shown
from .twice import Evaluator
from .values import Value, same_value

"""
A number that is raised when a commit compiles to another graph than before. A
graph that was loaded under another one is compared whole before it is changed.
"""
COMPILE_VERSION = 1


_Kept = dict[str, Entry]  # by signature


@dataclass(frozen=True)
class Compiled:
    """The graph of one commit, and what became of each of its sources.

    `graph` holds what the sources and the references without a mistake give.
    `sources` has every data file and folder that a manifest takes, also those
    with a mistake. `errors` lists all mistakes, and `warnings` the data files
    that no manifest takes and the texts that look like a misspelled path of
    one that is taken. `unused` names the rules that applied to nothing,
    without those for which an error can be the reason. `labels` holds those
    that each manifest declares, by its name in `Facts.matched`."""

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

    It keeps the facts of the last two commits that it has compiled, so a
    source that the next one shares with them is not evaluated again. With a
    `Cache`, such as `Cache.of(repo)`, it also finds those that another
    compiler has worked out, and leaves its own there."""

    def __init__(
        self,
        repo: pygit2.Repository | str | os.PathLike,
        *,
        cache: Cache | None = None,
    ):
        self.repo = repository_of(repo)
        self.cache = cache
        self._kept: tuple[_Kept, _Kept] = ({}, {})  # of the last commit, and of the one before it

    def compile(self, ref) -> Compiled:
        """The graph of a commit or of a tree. Raises RulesError when its
        manifests do not load."""
        return self._compiled(TreeView(self.repo, ref))

    def plan(self, from_ref, to_ref) -> Plan:
        """The change from one commit to another. Each side is a ref or a
        `Compiled`, and `from_ref=None` plans from nothing. Manifests that do
        not load are errors of the plan."""
        if to_ref is None:
            raise UnknownRefError("a plan leads to a commit, and to_ref is None")

        old, new = (
            side if side is None or isinstance(side, Compiled) else TreeView(self.repo, side)
            for side in (from_ref, to_ref)
        )

        return plan_between(None if old is None else self._side(old), self._side(new))

    def _side(self, side: Compiled | TreeView) -> Compiled:
        if isinstance(side, Compiled):
            return side

        try:
            return self._compiled(side)
        except RulesError as exc:
            return _put_together(side, None, Found(), exc.errors)

    def _compiled(self, tree: TreeView) -> Compiled:
        rules = load_rules(tree)

        if rules is None:
            return _put_together(tree, None, Found())

        with self.cache.open(rules.id) if self.cache else CacheFile() as cached:
            compiling = _Compiling(Evaluator(rules, tree), (*self._kept, cached))
            found = find_sources(rules, tree, compiling.facts_of)
            cached.add(compiling.evaluated, compiling.kept)

        self._kept = (compiling.kept, self._kept[0])

        return _put_together(tree, rules, found)


class _Compiling:
    """The facts of the candidates of one commit. `places` are asked for them
    in this order: the memory of the compiler, then its cache. `kept` gets
    those of the commit, and `evaluated` those that no place had.

    What the facts depend on beside the signature are the answers to the
    questions that the rules asked. A place therefore holds the first question
    under the signature, each later one under the signature after the answers
    before it, and the facts under the last."""

    def __init__(
        self,
        evaluator: Evaluator,
        places: tuple[_Kept | CacheFile, ...],
    ):
        self.evaluator = evaluator
        self.kept: _Kept = {}
        self.evaluated: _Kept = {}
        self.places = (self.kept, *places)

    def facts_of(self, candidate: Candidate, parent: Parent | None) -> Facts:
        known = start = signature(self.evaluator.rules, candidate, parent)
        held: _Kept = {}

        while isinstance(found := self._held_under(known), tuple):
            held[known] = found
            known = signature_after(known, found, answer(found, candidate, parent, self.evaluator.tree))

        if found is None:
            found = self.evaluator.facts_of(start, candidate, parent)
            answered = set(held.values())

            for question, reply in found.asked:
                if question not in answered:
                    held[known] = question
                    known = signature_after(known, question, reply)

            self.evaluated.update(held)
            self.evaluated[known] = found

        self.kept.update(held)
        self.kept[known] = found

        return found

    def _held_under(self, known: str) -> Entry | None:
        for place in self.places:
            found = place.get(known)

            if found is not None:
                return found

        return None


def _held(
    kept: _Kept,
    digest: str,
    ask: Callable[[tuple[str, str]], object],
) -> Facts | None:
    """The facts under a signature and the answers of today, if there are
    any."""
    reply = digest

    while isinstance(found := kept.get(reply), tuple):
        question, kept = found
        reply = ask(question)

    return found


def _hold(
    kept: _Kept,
    digest: str,
    facts: Facts,
) -> None:
    reply = digest

    for question, next_reply in facts.asked:
        _, kept = kept.setdefault(reply, (question, {}))
        reply = next_reply

    kept[reply] = facts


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
        warnings=(
            *unclaimed_warnings(found.unclaimed),
            *entries(CompileWarning, [*_of_several_kinds(rules, found), *together.warnings]),
        ),
        unused=() if rules is None else _unused(rules, found, is_sound=not errors),
        labels=MappingProxyType({
            loaded.qualname: loaded.labels
            for loaded in (rules.manifests if rules else ())
        }),
    )


def _of_several_kinds(rules: Rules | None, found: Found) -> Iterator[Mistake]:
    """The records that several manifests with an identity take. One of them
    with a base class among the others, as `class Marshes(Refuges)`, was
    written to take the same records."""
    kinds = {
        loaded.qualname: loaded
        for loaded in (rules.manifests if rules else ())
        if loaded.identity is not None
    }

    for source in found.sources.values():
        takers = [
            kinds[name]
            for name in source.facts.matched
            if name in kinds
        ]
        apart = [
            taker.name
            for taker in takers
            if not any(
                other is not taker and isinstance(other.manifest, type(taker.manifest))
                for other in takers
            )
        ]

        if source.facts.key is not None and len(apart) > 1:
            names = " and ".join(apart)
            yield Mistake(
                "SEVERAL_KINDS",
                source.path,
                "",
                f"{names} each take this record, so its node has the labels of all of them; narrow a `matches`, "
                "or set identity = None on a manifest that only adds a label",
                key=source.facts.key,
                group=names,
            )


def mistakes_of(source: Source) -> list[Mistake]:
    """The problems that the rules of a source found, at its places in the
    commit."""
    return [
        Mistake(
            problem.code,
            source.path_of(problem.file),
            problem.place,
            problem.message,
            key=source.facts.key,
            rule=problem.rule,
            group=problem.group or None,
        )
        for problem in source.facts.problems
    ]


# --- the sources of a commit together -----------------------------------------

_Stated = tuple[Source, Statement]
_WORD = re.compile(rb"[^\s\"',\[\]{}]+")
_MOST_SEARCHES = 20  # for a close key, and for a close path; each goes through all keys or a whole folder


class _Together:
    """Resolves the keys, the references and the relationships of a commit.
    `mistakes` holds what is wrong with the sources and between them, and
    `warnings` what looks wrong."""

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
        self.warnings: list[Mistake] = []
        self.holders: dict[Key, list[Source]] = {}
        self.stated: dict[Edge, list[_Stated]] = {}
        self.waiting: dict[tuple[Edge, str, str, str], list[_Stated]] = {}
        self.close_keys: dict[str, str | None] = {}  # what `_close_to` found
        self.close_paths: dict[str, str | None] = {}

        for source in found.sources.values():
            self._note_the_problems(source)

            if source.facts.key is not None:
                self.holders.setdefault(source.facts.key, []).append(source)

        self._refuse_shared_keys()
        self.nodes = {
            key: sources[0].facts.node
            for key, sources in self.holders.items()
            if self._is_sound(sources)
        }

        for sources in self.holders.values():
            for source in sources:
                self._resolve(source)

        self.edges = self._joined(self.stated)
        self.pending_edges = self._joined(self.waiting)

    @staticmethod
    def _is_sound(sources: list[Source]) -> bool:
        """Whether a key has one source and that source has no mistake."""
        return len(sources) == 1 and not sources[0].facts.problems

    def _note_the_problems(self, source: Source) -> None:
        mistakes = mistakes_of(source)

        if mistakes:  # One entry of the source speaks for those below it.
            mistakes[0] = replace(mistakes[0], waiting=len(self.found.waiting.get(source.path, ())))

        self.mistakes += mistakes

    def _refuse_shared_keys(self) -> None:
        for key, sources in self.holders.items():
            if len(sources) > 1:
                self.mistakes += [
                    Mistake(
                        "DUPLICATE_KEY",
                        source.path,
                        "",
                        f"{len(sources)} sources have the key {key}, and a key is that of one node; "
                        "change all but one",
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

            if other is None:
                self._warn_about_a_slip(source, reference)
            elif other is not source and other.facts.key is not None:
                self._refer_by_path(source, reference, other.facts.key)

    @cached_property
    def _by_file(self) -> dict[str, Source]:
        return by_file(self.found.sources.values())

    def _warn_about_a_slip(
        self,
        source: Source,
        reference: PathReference,
    ) -> None:
        """Warn when a path leads to nothing and is one slip away from the
        file of another record. Any other path can be that of a file outside
        the repository, such as exports/raw.json, and is plain text."""
        close = self._close_path(reference.path)
        other = self._by_file.get(close)

        if other is not None and other is not source:
            self.warnings.append(
                Mistake(
                    "BROKEN_PATH",
                    source.path_of(reference.file),
                    reference.place,
                    f"no record has the path {reference.path}, so this field gives no relationship; {close} is close",
                    key=source.facts.key,
                )
            )

    def _close_path(self, path: str) -> str | None:
        """A path in which the first name that the commit lacks is replaced by
        a close one from the same folder. None when there is none, and for the
        path of a file."""
        folder, names = "", path.split("/")

        while len(names) > 1 and self.tree.kind(join(folder, names[0])) == "folder":
            folder = join(folder, names.pop(0))

        absent = join(folder, names[0])

        if self.tree.kind(absent) is not None:
            return None

        beside = (
            join(folder, name)
            for name in self.tree.folder(folder)
        )
        close = self._close_to(absent, beside, self.close_paths)

        return close and "/".join([close, *names[1:]])

    @staticmethod
    def _close_to(
        name: str,
        known: Iterable[str],
        found: dict[str, str | None],
    ) -> str | None:
        """The first of the known names that `name` is close to, or None. Two
        numbered ones, such as track-12 and track-13, are no misspelling of one
        another. `found` holds the answers so far."""
        if name not in found and len(found) < _MOST_SEARCHES:
            digits = re.sub(r"\D", "", name)
            found[name] = near(name, sorted(
                other
                for other in known
                if re.sub(r"\D", "", other) == digits
            ))

        return found.get(name)

    def _refer_by_path(
        self,
        source: Source,
        reference: PathReference,
        key: Key,
    ) -> None:
        problem = type_problem(reference.type, self.rules)

        if problem is not None:
            code, message = problem
            said = (
                f"{reference.type}, from the name of the field, {message}"
                if reference.type
                else "the name of the field gives no relationship type, because it holds other letters than A to Z; "
                "write the key in place of the path, and an EdgeRule for the field"
            )
            self._refuse(code, source, reference, f"holds the path of {key}, and {said}")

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
    def _without_a_key(self) -> tuple[set[bytes], bytes]:
        """What can hold the key of a record that has none because of a
        mistake, in its own files or in the folder around it: its path and each
        word of its files, and the text of all these files."""
        files = list(chain.from_iterable(self.found.waiting.values()))

        for source in self.found.sources.values():
            if source.facts.key is None:
                files += [
                    source.path_of(name)
                    for name, _ in source.files
                ]

        text = b"\n".join(
            self.tree.read(file) or b""
            for file in files
        )
        paths = {
            path.encode("utf-8", "surrogateescape")
            for file in files
            for path in (file, file.rpartition("/")[0])
        }

        return paths.union(_WORD.findall(text)), text

    def _is_to_come(self, key: Key) -> bool:
        """Whether a key can be that of a record that has none yet."""
        words, text = self._without_a_key

        return any(
            spelling in words or (not _WORD.fullmatch(spelling) and spelling in text)
            for spelling in (key.encode(), json.dumps(key)[1:-1].encode())
        )

    def _say_what_is_close(self, key: Key) -> str:
        """The end of a message about a key that no source has: the key of the
        record that has it as its path, or one that is close to it."""
        named = self.found.sources.get(key) or self._by_file.get(key)

        if named is not None and named.facts.key is not None:
            manifest = named.facts.matched[0].rpartition(".")[2]
            by_path = f", or set identity = PathIdentity() on {manifest}, which makes the path the key"

            return (
                f"; the record there has the key {named.facts.key}: write that key"
                f"{by_path if named.path == key else ''}"
            )

        close = self._close_to(key, self.holders, self.close_keys)

        return f"; {close} is close" if close else ""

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

        if others is None and self._is_to_come(statement.key):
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
            message = f"no source has the key {statement.key}{self._say_what_is_close(statement.key)}"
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
                message = (
                    f"{arrow(src, statement.type, dst)} is stated twice; {', '.join(conflicts)}; write one "
                    "value, or give each its own type or its own record between the two"
                )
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
        order of their places, and of their ends where they share a place."""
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
            for (edge, missing, reason, gate), props in self.pending_edges.items()
            if edge[2 if missing == "src" else 0] in self.nodes
        ]

        return tuple(sorted(found, key=lambda each: (each.places[0], each.src, each.type, each.dst)))


def _where(source: Source, statement: Statement) -> str:
    path = source.path_of(statement.file)

    return f"{path}: {statement.place}" if statement.place else path


def _unused(
    rules: Rules,
    found: Found,
    is_sound: bool,
) -> tuple[str, ...]:
    """A line for each rule that applied to no source, and for each pattern of
    `ignore_paths` that covers no data file.

    In a commit that is not sound, a rule can be left out because the rules of
    a source with a mistake did not all run, and a manifest because sources
    wait below one."""
    facts = [
        source.facts
        for source in found.sources.values()
    ]
    matched = set().union(*(each.matched for each in facts))
    used = set().union(*(each.used for each in facts))
    folder_kind = next((
        loaded.name
        for loaded in rules.manifests
        if loaded.folder is not None
    ), None)
    lines = []

    for loaded in rules.manifests:
        if loaded.qualname not in matched and not found.waiting:
            why = (
                f"; it is asked about data files alone, and layout = {folder_kind}.layout asks it about folders"
                if folder_kind and loaded.folder is None and loaded.identity is None
                else ""
            )
            lines.append(f"{loaded.path}: {loaded.name} takes no source{why}")
        elif loaded.qualname in matched and is_sound:
            lines += [
                f"{name} applied to no source"
                for name, rule in declared_names(loaded).items()
                if name not in used and (rule is None or rule in used)
            ]

    lines += [
        f'GraphRules.ignore_paths: "{pattern}" covers no data file'
        for pattern in rules.ignore_paths
        if pattern not in found.covering
    ]

    return tuple(dict.fromkeys(lines))  # The manifests that extend one base class share its rules.
