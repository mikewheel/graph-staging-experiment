"""What became of one record, as text for a person: `gse show`."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from os.path import commonprefix

from .compiler import Compiled, mistakes_of
from .gitio import DATA_SUFFIXES, MANIFESTS, TreeView, is_data_name, join
from .mistakes import entries
from .model import Edge, Key
from .ops import CompileError, CompileWarning
from .plan import describe_entry
from .sources import Source
from .text import LONGEST, cut, near, visible

_WIDEST = 48  # a longer property does not move the column of the places
_SUGGESTED = 3


def written(value: object) -> str:
    """A property value on one line, cut to a readable length. Text stands in
    quotes, so that `"12"`, `12` and `12.0` look different."""
    return cut(_written(value))


def written_apart(one: object, other: object) -> tuple[str, str]:
    """Two values that differ, as `written` gives them. Two long ones that begin
    alike start shortly before their first difference."""
    texts = _written(one), _written(other)
    same = len(commonprefix(texts))

    if same > LONGEST // 2 and max(map(len, texts)) > LONGEST:
        texts = tuple(
            f"...{text[same - LONGEST // 4:]}"
            for text in texts
        )

    return cut(texts[0]), cut(texts[1])


def _written(value: object) -> str:
    if isinstance(value, list):
        return f"[{', '.join(map(_written, value))}]"

    if isinstance(value, (str, bool)):
        return visible(json.dumps(value, ensure_ascii=False))

    return value.isoformat() if hasattr(value, "isoformat") else visible(repr(value))


# --- the records with a key or a path -----------------------------------------


def find(compiled: Compiled, what: str) -> list[Source]:
    """The sources with this key or path. The path of a file in the folder of
    a record leads to the record. A key that two sources have gives both."""
    path = _as_path(what)

    return [
        source
        for source in compiled.sources.values()
        if what == source.facts.key or path in _paths(source)
    ]


def _as_path(what: str) -> str:
    """A path as git writes it. A shell completes a folder with a slash."""
    return what.removeprefix("./").rstrip("/")


def _paths(source: Source) -> set[str]:
    return {
        source.path,
        *(
            source.path_of(name)
            for name, _ in source.files
        ),
    }


def describe(compiled: Compiled, source: Source) -> str:
    """The node that a source became: its key, its labels, each property with
    the place that it comes from, its relationships in both directions, the
    references that wait for their node, and the errors."""
    facts = source.facts
    key = facts.key
    errors = [
        describe_entry(error)
        for error in compiled.errors
        if any(
            path in _paths(source)
            for path, _ in error.places
        )
    ] or [  # An entry holds the first places of a mistake alone.
        describe_entry(error)
        for error in entries(CompileError, mistakes_of(source))
    ]
    head = {
        "key": "none" if key is None else visible(key),
        "labels": ", ".join(sorted(facts.labels)),
        "manifests": ", ".join(facts.matched),
        "files": ", ".join(
            visible(name)
            for name, _ in source.files
        ) if source.marker else "",
        "in the folder of": visible(source.parent or ""),
    }

    return "\n".join([
        visible(source.path),
        *(
            f"  {name}: {text}"
            for name, text in head.items()
            if text
        ),
        *_section("properties", _properties(facts.props, facts.origins)),
        *_section("relationships", _relationships(compiled, key)),
        *_section("waiting for a node", _waiting(compiled, key)),
        *_section("errors", errors),
    ])


def _section(title: str, entries: Iterable[str]) -> list[str]:
    indented = [
        "    " + entry.replace("\n", "\n  ")
        for entry in entries
    ]

    return [f"  {title}:", *indented] if indented else []


def _properties(
    props: Mapping[str, object],
    origins: Mapping[str, str],
) -> list[str]:
    given = {
        name: f"{visible(name)} = {written(value)}"
        for name, value in props.items()
    }
    width = max(
        (
            len(text)
            for text in given.values()
            if len(text) <= _WIDEST
        ),
        default=0,
    )

    return [
        f"{text.ljust(width)}  from {visible(origins[name])}"
        for name, text in given.items()
    ]


def _relationships(compiled: Compiled, key: Key | None) -> Iterator[str]:
    """Those that start at the node, then those that end at it."""
    edges = compiled.graph.edges

    for edge in sorted(edges):
        if edge[0] == key:
            yield _arrow(edge, key, edges[edge])

    for edge in sorted(edges):
        if edge[2] == key != edge[0]:
            yield _arrow(edge, key, edges[edge])


def _waiting(compiled: Compiled, key: Key | None) -> Iterator[str]:
    for each in compiled.pending:
        by, missing = (each.dst, each.src) if each.missing == "src" else (each.src, each.dst)

        if by == key:
            why = f"is no {each.gate}" if each.gate else "is the key of no record"

            yield f"{_arrow((each.src, each.type, each.dst), key, each.props)}: {visible(missing)} {visible(why)}"


def _arrow(edge: Edge, key: Key | None, props: Mapping[str, object]) -> str:
    """A relationship as seen from the node with this key."""
    src, rel, dst = map(visible, edge)
    text = f"-[{rel}]-> {dst}" if edge[0] == key else f"<-[{rel}]- {src}"
    given = ", ".join(
        f"{visible(name)} = {written(value)}"
        for name, value in props.items()
    )

    return f"{text}  ({given})" if given else text


# --- a key or a path that no record has ---------------------------------------


def absence(compiled: Compiled, tree: TreeView, what: str) -> str:
    """Why no source has this key or path, as a sentence."""
    path = _as_path(what)
    kind = tree.kind(path)

    if kind is None:
        return (
            f"no record of {(tree.commit or tree.id)[:7]} has the key or the path {visible(what)}"
            f"{_suggestion(compiled, what)}{_keyless(compiled)}"
        )

    if path.partition("/")[0] == MANIFESTS:
        return f"{visible(path)} holds rules, and no data"

    for warning in compiled.warnings:
        if _is_about(warning, path) or (kind == "folder" and path == warning.file):
            return f"{visible(path)} is not in the graph\n  {describe_entry(warning)}"

    if kind != "folder" and not is_data_name(path):
        return f"{visible(path)} is no data file, whose name ends in one of {', '.join(DATA_SUFFIXES)}"

    folder = path if kind == "folder" else path.rpartition("/")[0]
    around = [
        source
        for source in compiled.sources.values()
        if folder == source.path or folder.startswith(f"{source.path}/")
    ]
    waits_for = next((
        source
        for source in around
        if source.facts.key is None
    ), None)

    if waits_for is not None:
        return f"{visible(path)} is not compiled until the record around it has a key\n{describe(compiled, waits_for)}"

    if kind == "folder":
        name = visible(path) or "the root folder"
        left_out = [
            name
            for name in tree.folder(path)
            if is_data_name(name) and join(path, name) not in compiled.sources
        ]
        ignored = f"; GraphRules.ignore_paths leaves out {_first(left_out)}" if left_out else ""

        return f"{name} has no marker, so it is no record{ignored}{_records_below(compiled, path)}"

    if any(
        source.path == folder
        for source in around
    ):
        return (
            f"{visible(path)} is left out by the layout of the record {visible(folder)}, as Ignored, or by "
            "GraphRules.ignore_paths"
        )

    return f"{visible(path)} is left out by GraphRules.ignore_paths"


def _is_about(warning: CompileWarning, path: str) -> bool:
    """Whether a warning is about a file. It holds the first of its places,
    in the order of their names, and counts them all."""
    is_beyond = (
        warning.count > len(warning.places)
        and is_data_name(path)
        and path.rpartition("/")[0] == warning.file
        and path > warning.places[-1][0]
    )

    return is_beyond or (path, "") in warning.places


def _suggestion(compiled: Compiled, what: str) -> str:
    """The end of a message about an unknown name: one that is close to it, or
    the first of those that hold it."""
    names = sorted({
        name
        for source in compiled.sources.values()
        for name in (source.facts.key, *_paths(source))
        if name is not None
    })
    close = near(what, names)
    found = [close] if close else [
        name
        for name in names
        if what in name
    ]

    return f"; is it {' or '.join(map(visible, found[:_SUGGESTED]))}?" if found and what else ""


def _keyless(compiled: Compiled) -> str:
    """The second line of a message about an unknown key: the records that have
    none because of an error."""
    paths = [
        path
        for path, source in compiled.sources.items()
        if source.facts.key is None
    ]

    return f"\n  without a key because of an error: {_first(paths)}" if paths else ""


def _first(names: list[str]) -> str:
    more = f" and {len(names) - _SUGGESTED} more" if len(names) > _SUGGESTED else ""

    return f"{', '.join(map(visible, names[:_SUGGESTED]))}{more}"


def _records_below(compiled: Compiled, folder: str) -> str:
    below = [
        path
        for path in compiled.sources
        if path.startswith(f"{folder}/") or not folder
    ]

    return f"; below it lie {_first(below)}" if below else ""
