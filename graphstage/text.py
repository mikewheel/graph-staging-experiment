"""Strings that can be printed and stored.

Git stores file names as bytes, and a YAML or JSON escape can spell half of a
surrogate pair. Both reach the compiler as a `str` holding an unpaired
surrogate, which UTF-8 cannot encode: it cannot be written to a plan file,
printed, or sent to the database.
"""

from __future__ import annotations


def is_unicode(text: str) -> bool:
    """Whether `text` encodes as UTF-8, which is to say it holds no unpaired
    surrogate."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False

    return True


def printable(text: str) -> str:
    """`text` with each unpaired surrogate spelled as a backslash escape."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def visible(text: str) -> str:
    """`text` as one printable line: each control character, line break and
    unpaired surrogate is spelled as a backslash escape. A key or a value
    printed this way cannot start a new line of a rendering or move the
    terminal's cursor."""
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
