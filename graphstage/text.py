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
