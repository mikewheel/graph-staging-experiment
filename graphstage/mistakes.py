"""Mistakes of many sources as the entries of a list.

A slip in a rule reaches every record that the rule runs on, and a misspelled
field can stand in a thousand files. Each is one entry of `Compiled.errors` or
`Plan.errors`, which counts the places and holds the first of them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .ops import CompileError, CompileWarning

MOST_PLACES = 1000  # that an entry holds; `count` counts them all


@dataclass(frozen=True)
class Mistake:
    """Something wrong at one place of a commit.

    `message` reads on after the place. Mistakes with one code and one rule are
    the same when they have the same `group`, and without one when they have
    the same message at the same place, where `managers[0]` and `managers[3]`
    count as one place. `waiting` is the number of data files that are not
    compiled because of it. `lacks` is what a reference holds that leads to no
    record. A plan between two commits says what became of the record that it
    led to before, and `side` is the commit of the plan that a mistake belongs
    to."""

    code: str
    path: str
    place: str
    message: str
    key: str | None = None
    rule: str | None = None
    group: str | None = None
    waiting: int = 0
    lacks: str | None = None
    side: str | None = None

    @property
    def kind(self) -> tuple:
        if self.group is not None:
            return (self.side, self.code, self.rule, self.group)

        return (self.side, self.code, self.rule, self.message, re.sub(r"\[\d+\]", "[]", self.place))

    @property
    def position(self) -> tuple:
        """Sorts by the place, with `managers[2]` before `managers[10]`."""
        place = [
            int(part) if number % 2 else part
            for number, part in enumerate(re.split(r"\[(\d+)\]", self.place))
        ]

        return (self.path, place, self.code, self.message)


def entries(
    kind: type[CompileError] | type[CompileWarning],
    mistakes: Iterable[Mistake],
) -> tuple[CompileError | CompileWarning, ...]:
    """One entry for each kind of mistake, in the order of their first
    places."""
    alike: dict[tuple, list[Mistake]] = {}

    for mistake in sorted(mistakes, key=lambda each: each.position):
        alike.setdefault(mistake.kind, []).append(mistake)

    return tuple(
        _entry(kind, same)
        for same in alike.values()
    )


def _entry(
    kind: type[CompileError] | type[CompileWarning],
    same: list[Mistake],
) -> CompileError | CompileWarning:
    first = same[0]
    detail = f"{first.place}: {first.message}" if first.place else first.message
    waiting = sum(
        mistake.waiting
        for mistake in same
    )

    if waiting:
        files = "1 data file below it is" if waiting == 1 else f"{waiting} data files below it are"
        detail += f". {files} not compiled until this is corrected"

    return kind(
        first.code,
        first.path,
        detail,
        file=first.path,
        place=first.place,
        key=first.key,
        side=first.side,
        rule=first.rule,
        count=len(same),
        places=tuple(
            (mistake.path, mistake.place)
            for mistake in same[:MOST_PLACES]
        ),
    )
