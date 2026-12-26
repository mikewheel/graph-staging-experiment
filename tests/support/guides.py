"""What the tests of the guides share: the code blocks of a markdown page, the
files in them, and the graph of a commit as a guide writes it."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from graphstage import Compiled
from graphstage.facts import Facts

REPO_ROOT = Path(__file__).resolve().parents[2]
GSE = [sys.executable, "-m", "graphstage"]


@dataclass(frozen=True)
class Block:
    """A code block. `section` is the heading above it."""

    section: str
    language: str
    text: str

    @property
    def path(self) -> str | None:
        """The path in its first line, for a block that is a file."""
        named = re.match(r"# ([\w./-]+\.(?:py|ya?ml))\n", self.text)

        return named and named[1]


def blocks_of(page: str) -> list[Block]:
    """The code blocks of a page, in order."""
    section, fence = "", None
    lines: list[str] = []
    found = []

    for line in (REPO_ROOT / page).read_text(encoding="utf-8").splitlines(keepends=True):
        if fence is None and line.startswith("```"):
            fence, lines = line[3:].strip(), []
        elif fence is None and line.startswith("#"):
            section = line.lstrip("#").strip()
        elif line == "```\n":
            found.append(Block(section, fence, "".join(lines)))
            fence = None
        else:
            lines.append(line)

    assert fence is None, f"{page} ends inside a code block"

    return found


def files_of(blocks: Iterable[Block]) -> dict[str, str]:
    """The files that these blocks give, by path."""
    return {
        block.path: block.text
        for block in blocks
        if block.path
    }


def written_graph(compiled: Compiled) -> list[str]:
    """A line for each node, with its properties in the order of the record,
    and one for each relationship."""
    return [
        *(
            f"({source.facts.key} :{':'.join(sorted(source.facts.labels))}{_props(_as_given(source.facts))})"
            for source in compiled.sources.values()
        ),
        *(
            f"({src})-[{rel}{_props(props)}]->({dst})"
            for (src, rel, dst), props in compiled.graph.edges.items()
        ),
    ]


def _as_given(facts: Facts) -> dict[str, object]:
    """The properties of a node in the order of its record, as `gse show`
    prints them. A graph holds them by name."""
    return {
        name: facts.props[name]
        for name in facts.origins
    }


def _props(props: Mapping[str, object]) -> str:
    listed = ", ".join(
        f"{name}: {_value(value)}"
        for name, value in props.items()
    )

    return f" {{{listed}}}" if listed else ""


def _value(value: object) -> str:
    if isinstance(value, list):
        return f"[{', '.join(map(_value, value))}]"

    return value.isoformat() if hasattr(value, "isoformat") else json.dumps(value, ensure_ascii=False)


def masked(output: str) -> str:
    """The output of a command without what differs from one computer to the
    next: the ids of commits, and the address and the user of the database."""
    output = re.sub(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{7}\b", "COMMIT", output)

    return re.sub(r"^target: \S+, (.*), user \S+$", r"target: ADDRESS, \1, user USER", output, flags=re.M)
