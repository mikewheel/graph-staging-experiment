"""Strings that can be printed and stored.

Git stores file names as bytes, and a YAML or JSON escape can spell half of a
surrogate pair. Both reach the compiler as a `str` holding an unpaired
surrogate, which UTF-8 cannot encode: it cannot be written to a plan file,
printed, or sent to the database.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, time

LONGEST = 80  # characters of a value in a message
MERGE_CONFLICT = "a merge that git could not finish left its marks here; resolve the conflict and commit"
NO_RECORD = "no record has the key or the path"  # what a reference holds follows
GIVES_NOTHING = "so this field gives no relationship"  # after a path that leads to no record
_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+")
_WORDS = re.compile(r"[^\W_]+|[\W_]+")  # and what stands between them


def stable(text: str) -> str:
    """`text` without the memory addresses a default `repr` carries, so one
    commit gives the same message on every run."""
    return _ADDRESS.sub("", text)


def conflict_line(text: str) -> int | None:
    """The line at which git marked a merge conflict in a file, or None."""
    marks = [
        number
        for number, line in enumerate(text.split("\n"), 1)
        if line.startswith("<<<<<<< ")
    ]

    return marks[0] if marks else None


def cut(text: str, longest: int = LONGEST) -> str:
    """`text`, or its start and three dots when it is longer."""
    return text if len(text) <= longest else f"{text[:longest - 3]}..."


def shown(value: object) -> str:
    """A value as an error message quotes it: its `repr`, with sets in sorted
    order and without memory addresses, cut to a readable length. A date or a
    time is written as in a data file. Python refuses to print an integer of
    more than 4,300 digits, so such a number is given by its size."""
    try:
        text = stable(_written(value))
    except Exception:
        text = f"<{type(value).__name__} object>"

        if isinstance(value, int):
            text = f"<an integer of {value.bit_length()} bits>"

    return cut(text)


def _written(value: object) -> str:
    """The `repr` of a value, with the elements of each set in the order of
    their texts. Python puts them in another order in each process."""
    kind = type(value)

    if isinstance(value, (date, time)):
        return value.isoformat()

    if kind is dict:
        items = ", ".join(
            f"{_written(name)}: {_written(content)}"
            for name, content in value.items()
        )

        return f"{{{items}}}"

    if kind not in (list, tuple, set, frozenset) or not value:
        return repr(value)

    elements = list(map(_written, value))

    if kind is list:
        return f"[{', '.join(elements)}]"

    if kind is tuple:
        return f"({', '.join(elements)}{',' if len(elements) == 1 else ''})"

    text = f"{{{', '.join(sorted(elements))}}}"

    return text if kind is set else f"frozenset({text})"


def failure(exc: BaseException) -> str:
    """`Type: message` for an exception that manifest code raised."""
    name = type(exc).__name__

    try:
        text = str(exc)
    except Exception:
        text = ""

    return stable(f"{name}: {text}") if text else name


def renamed(was: str, now: str) -> str:
    """What two keys or paths do not share, the same for all that one change
    gave another start, as in a folder that moved, or that got or lost a start
    or an end, such as the suffix of a file. They share whole words, so two
    keys that lack the same letter are two mistakes."""
    before, after = _WORDS.findall(was), _WORDS.findall(now)

    while before and after and before[-1] == after[-1]:
        before.pop()
        after.pop()

    got, lost = _around(before, after), _around(after, before)

    if got is not None:
        return got

    return f"{''.join(before)} {''.join(after)}" if lost is None else f"without {lost}"


def _around(words: list[str], text: list[str]) -> str | None:
    """A text with a star in place of these words, or None when it does not
    hold them one after the other."""
    for start in range(len(text) - len(words) + 1):
        end = start + len(words)

        if text[start:end] == words:
            return f"{''.join(text[:start])}*{''.join(text[end:])}"

    return None


def is_unicode(text: str) -> bool:
    """Whether `text` encodes as UTF-8, which is to say it holds no unpaired
    surrogate."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False

    return True


def is_name(text: str) -> bool:
    """Whether the database takes `text` as the name of a property, a label or
    a relationship type."""
    return text != "" and "\x00" not in text and is_unicode(text)


def is_quotable(text: str) -> bool:
    """Whether a name can stand between backticks in a Cypher query. Neo4j
    replaces `\\uXXXX` escapes in the query text before it parses the query, so
    a name that holds `\\u0060` ends its own quoting, as a backtick does."""
    return is_name(text) and "`" not in text and "\\" not in text


def printable(text: str) -> str:
    """`text` with each unpaired surrogate spelled as a backslash escape."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def visible(text: str) -> str:
    """`text` as one printable line: each character that `str.isprintable`
    refuses, such as a control character, a line break or an unpaired
    surrogate, is spelled as a backslash escape. A key or a value printed this
    way cannot start a new line of a rendering or move the terminal's
    cursor."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def visible_block(text: str, indent: str) -> str:
    """`text` with its line breaks kept and every other control character
    escaped. Lines after the first start with `indent`, so none of them can
    pass for a line of the rendering it sits in."""
    return f"\n{indent}".join(
        visible(line)
        for line in text.splitlines()
    )


def arrow(src: str, rel: str, dst: str) -> str:
    """A relationship by its type and the keys of its two nodes, as printed."""
    return f"({visible(src)})-[{visible(rel)}]->({visible(dst)})"


def near(name: str, known: Iterable[str]) -> str | None:
    """The first of the known names that `name` is close to, or None.

    Close is one letter added, left out, changed or swapped with its
    neighbour, a final `s` or `es`, or a difference in letter case and
    underscores alone. Two numbered names, such as track-12 and track-13, are
    no misspelling of one another."""
    digits = _digits_of(name)

    return next(
        (
            other
            for other in known
            if other != name and _digits_of(other) == digits and _is_close(name, other)
        ),
        None,
    )


def _digits_of(name: str) -> str:
    return re.sub(r"\D", "", name)


def close_to(name: str, known: Iterable[str]) -> str:
    """The end of a message about an unknown name: the known one that it is
    close to, or nothing."""
    close = near(name, sorted(known))

    return f"; {close} is close" if close else ""


def _is_close(a: str, b: str) -> bool:
    if a.replace("_", "").lower() == b.replace("_", "").lower():
        return True

    short, long = sorted((a, b), key=len)

    if long in (f"{short}s", f"{short}es"):
        return True

    start = next(
        (
            at
            for at, (left, right) in enumerate(zip(short, long))
            if left != right
        ),
        len(short),
    )

    if len(long) == len(short) + 1:
        return short[start:] == long[start + 1 :]

    if len(long) > len(short):
        return False

    swapped = short[start + 1 : start + 2] + short[start : start + 1] + short[start + 2 :]

    return short[start + 1 :] == long[start + 1 :] or swapped == long[start:]
