"""Rules that give two answers for one record::

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("read_at", time.time(), at="read_at")

Each run of this rule gives the record another property, so the graph never
equals its commit, and a cache would keep whichever value came first. The
`Evaluator` of a compile therefore runs the rules of a record again, on the
files that it has read. A difference is a `TWO_ANSWERS` of the record.

| Run | Shows |
|---|---|
| With the same modules | A clock, a random number, and what a module keeps from call to call, such as a counter |
| With the modules loaded anew | A value from the time when a module ran, such as `NOW = time.time()`, and what a rule keeps from the first record |

An answer that stays the same in a process is not seen, such as the date of
today or the order of a set. `gse check --fresh` finds the second one.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from functools import cached_property

from .context import Candidate, Parent
from .errors import RulesError
from .facts import Facts, evaluate
from .gitio import TreeView
from .loader import load_rules
from .node import Problem
from .references import Statement
from .rules import Rules
from .values import same_props, same_value, written, written_apart

"""
Which records run again: the first ones of each kind that a compile evaluates,
and one in eight of the others, by the first digit of the signature.
"""
FIRST_OF_A_KIND = 200
DIGITS = "01"


class Evaluator:
    """Evaluates the records of one commit."""

    def __init__(self, rules: Rules, tree: TreeView):
        self.rules = rules
        self.tree = tree
        self.evaluated: Counter[tuple[str, ...]] = Counter()  # records, by the manifests that take them

    @cached_property
    def loaded_anew(self) -> Rules:
        """The rules from another run of the modules. The first record has one of
        its own, and the later ones share one that has not seen the first. A
        rule that keeps something of the first record then differs."""
        try:
            return load_rules(self.tree)
        except RulesError as exc:
            raise RulesError(tuple(
                replace(error, detail=f"when it runs for the second time in one process, {error.detail}")
                for error in exc.errors
            )) from exc

    def facts_of(
        self,
        signature: str,
        candidate: Candidate,
        parent: Parent | None,
    ) -> Facts:
        contents: dict[str, dict] = {}
        facts = evaluate(self.rules, candidate, parent, self.tree, contents)
        self.evaluated[facts.matched] += 1
        is_chosen = self.evaluated[facts.matched] <= FIRST_OF_A_KIND or signature[0] in DIGITS

        if facts.problems or not is_chosen:
            return facts

        for rules in (self.rules, self.loaded_anew):
            again = evaluate(rules, candidate, parent, self.tree, contents)

            if again != facts or not same_props(again.props, facts.props):
                problems = tuple(_problems(facts, again, self.rules))

                if problems:
                    return replace(facts, matched=facts.matched or again.matched, problems=problems)

        if self.evaluated.total() == 1:
            del self.loaded_anew

        return facts


def _problems(
    first: Facts,
    again: Facts,
    rules: Rules,
) -> Iterator[Problem]:
    """One for each property, and for each other part of the facts, that two
    runs give differently. Its rule is the line of a manifest where one is
    known, and the names of the manifests otherwise."""
    manifests = " and ".join(
        f"{loaded.path}: {loaded.name}"
        for loaded in rules.manifests
        if loaded.qualname in (first.matched or again.matched)
    )

    for name, one, other, rule in _differences(first, again):
        one, other = written_apart(one, other)

        yield Problem(
            "TWO_ANSWERS",
            "",
            "",
            f"two runs of its rules give {name} as {one} and {other}; a rule takes its answer from the commit "
            "alone, without a clock, a random number or what it kept from another call",
            rule or manifests,
            group=name,
        )


def _differences(
    first: Facts,
    again: Facts,
) -> Iterator[tuple[str, object, object, str | None]]:
    """What differs: a name for it, the two values, and the line of the rule.
    Of two lists, each is given as what the other one lacks."""
    if again.problems:
        found = again.problems[0]

        yield "the errors", [], [f"{found.code}: {found.message}"], found.rule

        return

    if first.matched != again.matched:
        yield "the manifests that take it", [*first.matched], [*again.matched], None

        return

    for name in sorted(first.props.keys() | again.props.keys()):
        one, other = first.props.get(name), again.props.get(name)

        if not same_value(one, other):
            origin = again.origins.get(name) or first.origins[name]

            yield f"the property {name}", one, other, origin if origin.startswith("manifests/") else None

    lists = _lists(again)

    for name, said in _lists(first).items():
        said_again = lists[name]
        one, other = sorted(said.keys() - said_again.keys()), sorted(said_again.keys() - said.keys())

        if one or other:
            yield name, one, other, (said | said_again)[(other or one)[0]]


def _lists(facts: Facts) -> dict[str, dict[str, str | None]]:
    """What the rules said beside properties: texts, with the line of the rule
    where one is known."""
    return {
        "the labels": dict.fromkeys(facts.labels),
        "the relationships": {
            _stated(statement): statement.rule
            for statement in facts.statements
        },
        "the questions about the tree": dict.fromkeys(
            " ".join(question).strip()
            for question, _ in facts.asked
        ),
    }


def _stated(statement: Statement) -> str:
    props = ", ".join(
        f"{name} = {written(value)}"
        for name, value in statement.props.items()
    )

    return f"{statement.type} {'from' if statement.incoming else 'to'} {statement.other}{props and f' ({props})'}"
