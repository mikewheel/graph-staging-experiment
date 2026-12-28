"""One source: what its files give the graph.

A candidate is a data file, or a folder that holds a marker. `evaluate` asks
the manifests about it, runs the rules of those that take it, and returns its
`Facts`: the key, the labels and the properties of its node, its references to
other nodes, and its problems.

`evaluate` is a pure function, so facts can be kept and used again. They depend
on what `signature` digests and on the answers to the questions in
`Facts.asked`, which `signature_after` adds to it. Facts name files inside the
source, so they stay true when a folder moves, unless a rule looked at the
path.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from types import MappingProxyType
from unicodedata import normalize

from .context import Candidate, Parent, Reading, SourceContext, UnreadableFile
from .document import EVERY_NAME, EVERYTHING, MissingField, SourceDocument, below, is_nested, plain
from .gitio import TreeView
from .manifest import FieldIdentity, ParentEdge, Part, PathIdentity, field_problem
from .model import NodeRecord, frozen_props
from .node import FieldRules, Findings, Nested, Node, Problem, how_to_take, quoted, take_the_fields
from .references import (
    ABSENT,
    SCALARS,
    PathReference,
    Statement,
    fields_of_an_entry,
    has_in_an_entry,
    how_to_write,
    key_problem,
    key_text,
    kind_of,
    props_problems,
    statements_of,
)
from .rules import RAISED_BY_RULES, Loaded, Rules, raised_at
from .text import failure, near, shown
from .values import Value, type_name, value_problem


@dataclass(frozen=True)
class Facts:
    """What one candidate gives.

    `matched` names the manifests that take it. It is empty for a candidate
    that none takes, and `tested` then holds the fields that their `matches`
    read, each with its value as a message shows it. A manifest whose
    `matches` raised, or needed a file that cannot be read, is in `matched`.

    `origins` says for each property where its value comes from: a file and a
    place, or a line of a manifest. `asked` holds each question about the tree
    or about the path of the source, with its answer. `used` holds those of
    the manifests' `declared_names` that applied."""

    matched: tuple[str, ...]
    key: str | None
    labels: frozenset[str]
    props: Mapping[str, Value]
    origins: Mapping[str, str]
    statements: tuple[Statement, ...]
    paths: tuple[PathReference, ...]
    problems: tuple[Problem, ...]
    asked: tuple[tuple[tuple[str, str], object], ...]
    used: frozenset[str]
    tested: tuple[tuple[str, str], ...]

    @cached_property
    def node(self) -> NodeRecord:
        """The node that they give. Each graph that holds it has this object,
        so a comparison of two graphs passes over it."""
        return NodeRecord(self.labels, self.props)


def evaluate(
    rules: Rules,
    candidate: Candidate,
    parent: Parent | None,
    tree: TreeView,
    contents: dict[str, dict] | None = None,
) -> Facts:
    """The facts of a candidate. `parent` is the node of the nearest folder
    around it that is a record. `contents` is that of `Reading`: a second
    evaluation that is given the same dict reads no file again."""
    return _Evaluation(rules, candidate, parent, tree, contents).facts()


# --- when facts can be used again ---------------------------------------------


def manifests_for(rules: Rules, candidate: Candidate) -> list[Loaded]:
    """The manifests whose layout takes a candidate. Those that follow others
    are asked about it when one of these takes it."""
    if candidate.marker is None:
        return [
            loaded
            for loaded in rules.manifests
            if loaded.file
        ]

    return [
        loaded
        for loaded in rules.manifests
        if loaded.folder is not None and loaded.folder.marker == candidate.marker
    ]


def files_of(
    candidate: Candidate,
    manifests: Iterable[Loaded],
) -> tuple[tuple[str, str], ...]:
    """The files of a candidate that the layouts of these manifests name, as
    pairs of a name and a blob id, in name order."""
    names = {candidate.main}

    if candidate.marker is not None:
        names.update(
            part.name
            for loaded in manifests
            for part in loaded.folder.parts
        )

    return tuple(
        (name, candidate.entries[name].oid)
        for name in sorted(names)
        if name in candidate.entries
    )


def signature(
    rules: Rules,
    candidate: Candidate,
    parent: Parent | None,
) -> str:
    """A digest of all that the facts of a candidate depend on, apart from the
    answers in `Facts.asked`."""
    inputs = [
        rules.id,
        candidate.marker,
        files_of(candidate, manifests_for(rules, candidate)),
        sorted(
            (name, entry.kind)
            for name, entry in candidate.entries.items()
        ),
        parent and (parent.key, parent.labels, parent.is_sound),
    ]

    return _digest(inputs)


def signature_after(
    known: str,
    question: tuple[str, str],
    reply: object,
) -> str:
    """The signature of a candidate whose rules have had the answer to one more
    question. The question is part of it: a rule that goes through a set asks
    in another order in each process."""
    return _digest([known, question, reply])


def _digest(inputs: list) -> str:
    return hashlib.blake2b(json.dumps(inputs).encode(), digest_size=16).hexdigest()


# --- the names of the rules ---------------------------------------------------


def _name(loaded: Loaded, what: str = "") -> str:
    """How messages name a manifest or something that it declares, such as
    `manifests/refuges.py: Refuges.matches`. The facts of every record of a
    manifest hold these names, so they share one text."""
    return sys.intern(f"{loaded.path}: {loaded.name}{what and f'.{what}'}")


def _declared_name(
    loaded: Loaded,
    attribute: str,
    what: str,
) -> str:
    """The name of something in an attribute of a manifest, such as
    `manifests/refuges.py: Refuges.edges[0] (steward STEWARDED_BY)`. It has
    the class whose body holds the attribute, so what a base class declares
    has one name for all classes that extend it."""
    return sys.intern(f"{loaded.holders[attribute]}.{attribute}{what}")


def _edge_name(loaded: Loaded, number: int) -> str:
    rule = loaded.edges[number]

    return _declared_name(loaded, "edges", f"[{number}] ({' '.join(filter(None, (rule.field, rule.type)))})")


def _props_from_names(loaded: Loaded, number: int) -> dict[str, str]:
    """The names of the fields that an EdgeRule makes properties of, by
    field."""
    return {
        field: sys.intern(f'{_edge_name(loaded, number)}: props_from "{field}"')
        for _, field in loaded.edges[number].props_from
    }


def _parent_edge_name(loaded: Loaded, number: int) -> str:
    return _declared_name(loaded, "parent_edges", f"[{number}] ({loaded.parent_edges[number].type})")


def _piece_names(loaded: Loaded) -> dict[str, str]:
    """The names of the pieces of a layout beside its marker, by file. A Part
    that may be absent is left out."""
    if loaded.folder is None:
        return {}

    pieces = [
        *(
            ("Part", part.name)
            for part in loaded.folder.parts
            if not part.optional
        ),
        *(
            ("Ignored", file)
            for file in loaded.folder.ignored
        ),
    ]

    return {
        file: _declared_name(loaded, "layout", f': {kind}("{file}")')
        for kind, file in pieces
    }


def _field_name(
    loaded: Loaded,
    attribute: str,
    field: str,
) -> str:
    return _declared_name(loaded, attribute, f': "{field}"')


def declared_names(loaded: Loaded) -> dict[str, str | None]:
    """The names of all that a manifest declares and that can turn out to
    apply to no source: its rules, the fields that they make properties of,
    the files of its layout, and the fields that it flattens or ignores. Each
    has the name of the rule that it is a part of, or None."""
    names = {}

    for number in range(len(loaded.edges)):
        rule = _edge_name(loaded, number)
        names[rule] = None
        names.update(dict.fromkeys(_props_from_names(loaded, number).values(), rule))

    return names | dict.fromkeys([
        *(
            _parent_edge_name(loaded, number)
            for number in range(len(loaded.parent_edges))
        ),
        *_piece_names(loaded).values(),
        *(
            _field_name(loaded, "flatten", field)
            for field in loaded.flatten
        ),
        *(
            _field_name(loaded, "ignore_fields", field)
            for field in loaded.ignore_fields
        ),
    ])


# --- the evaluation -----------------------------------------------------------

_NO_ANSWER = object()  # of a rule that raised


@dataclass(frozen=True)
class _Asked:
    """A manifest that is asked about the candidate, with the context that its
    rules get."""

    loaded: Loaded
    parts: tuple[Part, ...]
    reading: Reading
    ctx: SourceContext

    @property
    def document(self) -> SourceDocument:
        return self.reading.document(self.parts)


class _Evaluation:
    """The steps of `evaluate`. Each notes what it finds and leaves the next
    ones to run, so that one run shows every problem that does not follow from
    another one."""

    def __init__(
        self,
        rules: Rules,
        candidate: Candidate,
        parent: Parent | None,
        tree: TreeView,
        contents: dict[str, dict] | None,
    ):
        self.rules = rules
        self.candidate = candidate
        self.parent = parent
        self.reading = Reading(candidate, parent, tree, contents)
        self.findings = Findings(rules)
        self.used: set[str] = set()
        self.tested: dict[str, str] = {}
        self.read_last: dict[Problem, str] = {}  # what a rule had read when it raised
        self.at_a_gap: set[Problem] = set()  # of a rule that raised at a field that the record lacks
        self.is_kind_open = False  # The `matches` of a kind of node gave no answer.
        self.lacks_a_part = False

    def facts(self) -> Facts:
        takers = self._ask_the_manifests()
        document = self._read_the_files(takers) if takers else None
        key = None

        if document is not None:
            self._note_the_missing_parts(takers)

            if not self.findings.stopped:
                key = self._find_the_key(takers, document)

            if key is not None and not self.lacks_a_part:
                self._run_the_rules(takers, document)

        self.reading.reads.log.clear()  # The log and the mappings of the document hold one another.

        return self._collected(takers, key)

    def _run_the_rules(
        self,
        takers: list[_Asked],
        document: SourceDocument,
    ) -> None:
        """Run the rules that make the node. They do not run when the folder
        lacks a part, because each field that they miss would be a problem of
        its own."""
        field_rules = _field_rules(takers)
        self._note_the_declared_names(takers, document)
        self._project(takers, document, field_rules)
        self._apply_the_edge_rules(takers, document)
        self._apply_the_parent_rules(takers)
        self._require_a_parent(takers)

        if not self.findings.stopped:
            self._find_the_unread_fields(takers, document, field_rules)

    def _collected(
        self,
        takers: list[_Asked],
        key: str | None,
    ) -> Facts:
        findings = self.findings
        declared = [
            taker.loaded.labels
            for taker in takers
        ]
        referred = {
            (statement.file, statement.place)
            for statement in findings.statements
            if statement.giver == "node.refer"
        }

        return Facts(
            matched=tuple(
                taker.loaded.qualname
                for taker in takers
            ),
            key=key,
            labels=frozenset(findings.labels.union(*declared)),
            props=frozen_props(findings.props),
            origins=MappingProxyType(dict(findings.origins)),  # a copy, since a manifest can keep the node
            statements=tuple(findings.statements),
            paths=tuple(dict.fromkeys(  # Each `project` of several manifests gives them.
                reference
                for reference in findings.paths
                if (reference.file, reference.place) not in referred
            )),
            problems=self._mistakes(),
            asked=tuple(self.reading.asked.items()),
            used=frozenset(self.used),
            tested=() if takers else tuple(self.tested.items()),
        )

    def _mistakes(self) -> tuple[Problem, ...]:
        """The problems without those that follow from another one.

        Two manifests can meet one mistake, each with a rule of its own. The
        default projection can meet one with each prefix of a mapping, and
        names another property each time. Of two rules that need one missing
        field, that of a manifest without an identity is told more. A rule can
        set a property from a value that is a problem already, or raise because
        of one."""
        once: dict[tuple, Problem] = {}
        bad_values = set()

        for found in self.findings.problems:
            has_several_messages = found.rule is None or found.code == "MISSING_FIELD"
            told_apart_by = found.group if has_several_messages else found.message
            once.setdefault((found.code, found.file, found.place, told_apart_by), found)

            if found.code == "BAD_VALUE" and found.rule is None:
                bad_values.add(found.place)

        others = [
            found
            for found in once.values()
            if found not in self.read_last
        ]

        return tuple(
            found
            for found in once.values()
            if not (found.code == "BAD_VALUE" and found.rule is not None and found.place in bad_values)
            and not (found in self.read_last and _has_one_at(self.read_last[found], others))
        )

    # --- calling a rule -------------------------------------------------------

    def _call(
        self,
        name: str,
        function: Callable[..., object],
        asked: _Asked,
        *more: object,
    ) -> object:
        """What a function of a manifest returns, or `_NO_ANSWER` after noting
        what it raised. `name` takes the place of the line of the manifest
        when the exception has none."""
        reading = self.reading
        start = len(reading.reads.log)
        returned = _NO_ANSWER

        try:
            returned = function(asked.ctx, *more)
        except UnreadableFile:
            pass
        except RAISED_BY_RULES as exc:
            if not reading.needed and reading.missing is None:
                self.findings.stopped = True
                self._report(exc, raised_at(exc) or name, asked, start)

        if reading.missing is not None:  # The rule can have caught it.
            raise reading.missing

        return returned

    def _report(
        self,
        exc: BaseException,
        rule: str,
        asked: _Asked,
        start: int,
    ) -> None:
        """Note what a rule raised. `start` is where its reads begin in the
        log. A field that the record itself lacks is a gap, which a part of the
        folder can fill. No part adds a field to a mapping of another file."""
        where, code, group = ("", ""), "RULE_ERROR", type(exc).__name__

        if isinstance(exc, MissingField):
            close = exc.close
            place = exc.place if close is None else below(exc.place, close)
            has = "" if close is None else f"; the record has {close}"
            where, code, group = asked.document.locate(place), "MISSING_FIELD", str(exc.name)
            message, last = f"{exc.name} is missing, and a rule needs it{has}", exc.place
            is_at_a_gap = exc.place == ""

            if asked.loaded.follows and isinstance(exc.name, str):  # It is asked about records of every kind.
                read = f"{'' if exc.place else 'ctx.data()'}.get({quoted(exc.name)})"
                message += f"; {read} reads a field that some records lack"
        else:
            said, last = self._last_read(asked, start)
            message = failure(exc) + said
            is_at_a_gap = last != "" and asked.document.locate(last)[1] == ""

        self.findings.problem(code, where, message, rule, group)
        problem = self.findings.problems[-1]
        self.read_last[problem] = last

        if is_at_a_gap:
            self.at_a_gap.add(problem)

    def _last_read(self, asked: _Asked, start: int) -> tuple[str, str]:
        """The end of the message about a rule that raised, and the place that
        it names: what the rule read last, which is often the value that it did
        not expect."""
        log = self.reading.reads.log

        if len(log) == start:
            return "", ""

        mapping, name = log[-1]

        if name is EVERY_NAME or name is EVERYTHING:
            return f". The rule had read all of {mapping._place or 'the record'} last", mapping._place

        place = below(mapping._place, str(name))
        value = dict.get(mapping, name, ABSENT)

        if value is ABSENT:
            what = "which the record lacks"
        elif value is None:
            what = "which has no value"
        elif isinstance(value, (dict, list)):
            what = kind_of(value)
        else:
            what = f"the {type_name(value)} {shown(value)}"

        return f". The last field read was {place}, {what}, in {asked.document.locate(place)[0]}", place

    def _truth(
        self,
        attribute: str,
        method: Callable[..., object],
        asked: _Asked,
    ) -> object:
        """What a method that answers yes or no returns, or `_NO_ANSWER`."""
        name = _name(asked.loaded, attribute)
        found = self._call(name, method, asked)

        if found is True or found is False or found is _NO_ANSWER or self.reading.needed:
            return found

        self._refuse_what_was_returned(name, attribute, found, "has to return True or False; write `return bool(...)`")

        return _NO_ANSWER

    def _refuse_what_was_returned(
        self,
        name: str,
        function: str,
        found: object,
        wanted: str,
    ) -> None:
        kind = "None" if found is None else kind_of(found)
        self.findings.stopped = True
        message = f"{function} returned {kind}, and it {wanted}"
        self.findings.problem("RULE_ERROR", ("", ""), message, name, group="returned")

    # --- which manifests take the candidate -----------------------------------

    def _ask_the_manifests(self) -> list[_Asked]:
        """The manifests that take the candidate. One whose `matches` gives no
        answer counts among them, because the candidate is a record with a
        mistake then."""
        takers = self._takers_among(
            (loaded, loaded.folder.parts if self.candidate.marker else ())
            for loaded in manifests_for(self.rules, self.candidate)
        )

        if not takers:
            return []

        self.is_kind_open = self.findings.stopped
        parts = _parts_of(takers)

        return takers + self._takers_among(
            (loaded, parts)
            for loaded in self.rules.manifests
            if loaded.follows
        )

    def _takers_among(
        self,
        manifests: Iterable[tuple[Loaded, tuple[Part, ...]]],
    ) -> list[_Asked]:
        """Ask each of these manifests, which reads the parts beside it."""
        takers = []
        reading = self.reading
        log = reading.reads.log

        for loaded, parts in manifests:
            asked = _Asked(loaded, parts, reading, SourceContext(reading, parts))
            start = len(log)
            reading.needed = False
            found = self._truth("matches", loaded.manifest.matches, asked)

            if found is False and not reading.needed:
                self._note_what_was_tested(start)
                del log[start:]
            else:
                takers.append(asked)

        return takers

    def _note_what_was_tested(self, start: int) -> None:
        for mapping, name in self.reading.reads.log[start:]:
            if isinstance(name, str):
                value = dict.get(mapping, name, ABSENT)
                self.tested[below(mapping._place, name)] = (
                    "missing" if value is ABSENT else shown(plain(value))
                )

    # --- the files and the key ------------------------------------------------

    def _read_the_files(self, takers: list[_Asked]) -> SourceDocument | None:
        """The document with the parts of every manifest that takes the
        candidate, after noting what is wrong with a file. None when one of
        them cannot be read."""
        try:
            document = self.reading.document(_parts_of(takers))
        except UnreadableFile:
            for file, message in self.reading.refused.items():
                self.findings.problem("PARSE_ERROR", (file, ""), message)

            return None

        for file, field, message in document.conflicts:
            self.findings.problem("PART_CONFLICT", (file, field), message, group=field)

        return document

    def _note_the_missing_parts(self, takers: list[_Asked]) -> None:
        """Each part that the folder has to have and lacks is a problem. That
        of a rule that raised at a field that the record lacks is dropped then,
        since the part can hold the field.

        When a kind gave no answer, it is open of which kind the record is, and
        only a part that each of them has to have counts."""
        missing = {
            part.name: taker.loaded
            for taker in takers
            for part in taker.parts
            if part.name not in self.candidate.entries and not part.optional and not taker.loaded.follows
            if not self.is_kind_open or all(
                part in other.parts
                for other in takers
            )
        }

        if missing:
            self.findings.problems = [
                found
                for found in self.findings.problems
                if found not in self.at_a_gap
            ]

        for file, loaded in missing.items():
            close = near(file, self.candidate.entries)
            has = f"; the folder has {close}" if close else ""
            self.findings.problem(
                "MISSING_PART",
                ("", ""),
                f'{file} is missing{has}. Part("{file}", optional=True) allows a folder without it',
                _name(loaded, "layout"),
            )

        self.lacks_a_part = bool(missing)

    def _find_the_key(
        self,
        takers: list[_Asked],
        document: SourceDocument,
    ) -> str | None:
        """The key that the manifests agree on, or None after noting why there
        is none."""
        identities = {}

        for taker in takers:
            if taker.loaded.identity is not None:
                identities.setdefault(taker.loaded.identity, taker.loaded)

        if not identities:
            classes = " or ".join(
                taker.loaded.name
                for taker in takers
                if not taker.loaded.follows
            )
            self.findings.problem(
                "NO_IDENTITY",
                ("", ""),
                f'no manifest gives this {self.candidate.kind} a key; set identity = FieldIdentity("id") on '
                f"{classes}, or PathIdentity() to take its path. A manifest that adds a label alone needs no layout",
            )

            return None

        keys = {}

        for identity, loaded in identities.items():
            if isinstance(identity, PathIdentity):
                key = self._path_as_key()
            else:
                key = self._key_in_a_field(identity, loaded, document)

                if identity.within_parent:
                    key = self._key_within_the_parent(key, identity, loaded, document)

            keys.setdefault(key, loaded)

        if None in keys:
            return None

        if len(keys) > 1:
            given = " and ".join(
                f"{key} by {loaded.name}"
                for key, loaded in keys.items()
            )
            message = f"has the keys {given}; the manifests that take a record give it one key"
            self.findings.problem("IDENTITY_CONFLICT", ("", ""), message, group=" ".join(
                loaded.qualname
                for loaded in keys.values()
            ))

            return None

        return next(iter(keys))

    def _path_as_key(self) -> str | None:
        path = self.reading.ask("path")
        problem = key_problem(path)

        if problem is None:
            return path

        self.findings.problem("BAD_VALUE", ("", ""), f"the path, which gives the key, {problem}")

        return None

    def _key_in_a_field(
        self,
        identity: FieldIdentity,
        loaded: Loaded,
        document: SourceDocument,
    ) -> str | None:
        """The key that a field holds, or None after noting what is wrong with
        it."""
        name = identity.field
        value = document.fields.get(name, ABSENT)
        rule = _name(loaded, "identity")

        if value is ABSENT:
            close = near(name, document.files)
            has = f"; it has {close}" if close else ""

            if close or not self.lacks_a_part:  # The missing part can hold the field.
                self.findings.problem(
                    "MISSING_IDENTITY_FIELD",
                    document.locate(close or ""),
                    f"{name} is missing, so the record has no key{has}",
                    rule,
                )

            return None

        problem = key_problem(value)

        if problem is None:
            return key_text(value)

        is_blank = value is None or (isinstance(value, str) and not value.strip())
        self.findings.problem(
            "MISSING_IDENTITY_FIELD" if is_blank else "BAD_VALUE",
            document.locate(name),
            f"{problem}, so the record has no key" if is_blank else problem,
            rule,
        )

        return None

    def _key_within_the_parent(
        self,
        own: str | None,
        identity: FieldIdentity,
        loaded: Loaded,
        document: SourceDocument,
    ) -> str | None:
        """The key of the record around and the own one after it, or None after
        noting what is wrong."""
        if self.parent is None:
            is_known = any(
                found.code == "NEEDS_PARENT"
                for found in self.findings.problems
            )

            if not is_known:  # Another manifest can have such an identity too.
                self.findings.problem(
                    "NEEDS_PARENT",
                    ("", ""),
                    f"has no key, because {loaded.name} puts that of the record around it before the field "
                    f"{identity.field}, and no folder around this one is a record",
                    _name(loaded, "identity"),
                )

            return None

        if own is None:
            return None

        key = f"{self.parent.key}/{own}"
        problem = key_problem(key)

        if problem is None:
            return key

        self.findings.problem(
            "BAD_VALUE",
            document.locate(identity.field),
            f"the key, which starts with that of the record around, {problem}",
            _name(loaded, "identity"),
        )

        return None

    # --- the node -------------------------------------------------------------

    def _note_the_declared_names(
        self,
        takers: list[_Asked],
        document: SourceDocument,
    ) -> None:
        """Note which files of a layout and which fields of `flatten` and
        `ignore_fields` the record has."""
        for taker in takers:
            loaded = taker.loaded

            if self.candidate.marker is not None:
                self.used.update(
                    name
                    for file, name in _piece_names(loaded).items()
                    if file in self.candidate.entries
                )

            for attribute in ("flatten", "ignore_fields"):
                self.used.update(
                    _field_name(loaded, attribute, field)
                    for field in getattr(loaded, attribute)
                    if document.has(field)
                )

    def _project(
        self,
        takers: list[_Asked],
        document: SourceDocument,
        field_rules: FieldRules,
    ) -> None:
        """Run the default projection, unless a kind of node defines its own,
        and then each `project`. That of a manifest without an identity adds
        to what the kind gives."""
        reads = self.reading.reads
        projecting = [
            taker
            for taker in takers
            if taker.loaded.projects
        ]

        if not any(map(_is_a_kind_with_a_project, takers)):
            node = Node(self.findings, document, field_rules, reads, _name(takers[0].loaded))
            take_the_fields(node, alone=not projecting)

        for taker in projecting:
            loaded = taker.loaded
            node = Node(self.findings, taker.document, field_rules, reads, _name(loaded))
            name = _name(loaded, "project")
            returned = self._call(name, loaded.manifest.project, taker, node)

            if returned is not None and returned is not _NO_ANSWER:
                self._refuse_what_was_returned(name, "project", returned, "returns nothing; node.set gives a property")

    # --- relationships --------------------------------------------------------

    def _apply_the_edge_rules(
        self,
        takers: list[_Asked],
        document: SourceDocument,
    ) -> None:
        """Run each EdgeRule once, also when two manifests declare it."""
        done = set()

        for taker in takers:
            for number, rule in enumerate(taker.loaded.edges):
                names = document.names_of(rule.field)

                if names[0] not in document.fields:
                    continue

                name = _edge_name(taker.loaded, number)
                value = self._value_at(names, name, document)

                if value is ABSENT:
                    continue

                self.used.add(name)
                self.used.update(
                    part
                    for field, part in _props_from_names(taker.loaded, number).items()
                    if has_in_an_entry(value, field)
                )

                if rule in done:
                    continue

                done.add(rule)
                self.reading.reads.note_entries(value, fields_of_an_entry(rule))
                file = document.files[names[0]]

                for found in statements_of(rule, name, file, value, self.rules):
                    if isinstance(found, Statement):
                        self.findings.statements.append(found)
                    else:
                        code, place, message, *group = found
                        self.findings.problem(code, (file, place), message, name, *group)

    def _value_at(
        self,
        names: list[str],
        rule: str,
        document: SourceDocument,
    ) -> object:
        """The value to which these names lead, one mapping after another.
        ABSENT when the record lacks it, and after noting a value on the way
        that is no mapping."""
        value: object = document.fields
        place = ""

        for name in names:
            if not isinstance(value, dict):
                self._refuse_what_is_no_mapping(value, document.locate(place), name, rule)

                return ABSENT

            value = value.get(name, ABSENT)

            if value is ABSENT:
                break

            place = below(place, name)

        return value

    def _refuse_what_is_no_mapping(
        self,
        value: object,
        where: tuple[str, str],
        name: str,
        rule: str,
    ) -> None:
        """Note a value in which a rule looks for the field `name`. The
        default projection can have found it wrong already."""
        if any(
            (found.file, found.place) == where
            for found in self.findings.problems
        ):
            return

        message = f"is {kind_of(value)}, and a mapping with the field {name} belongs here"

        if value is None:
            message = "has no value; leave it out"
        elif isinstance(value, list):
            message += "; key_from reads a field of each entry of a list"

        self.findings.problem("BAD_REFERENCE", where, message, rule)

    def _apply_the_parent_rules(self, takers: list[_Asked]) -> None:
        """For each manifest the first ParentEdge that fits the parent, and
        `GraphRules.nesting` when nothing named the parent."""
        if self.parent is None:
            return

        has_a_rule = False
        done = []

        for taker in takers:
            for number, rule in enumerate(taker.loaded.parent_edges):
                gate = self.rules.gates.get(rule.parent)

                if gate is not None and not gate.passes(self.parent.labels):
                    continue

                has_a_rule = True
                name = _parent_edge_name(taker.loaded, number)
                self.used.add(name)

                if not any(rule is other for other in done):  # Rules with the values 1 and True are equal.
                    done.append(rule)
                    self._nest(rule, name, taker)

                break

        nesting = self.rules.nesting

        if has_a_rule or nesting == "ignore" or self._refers_to_the_parent():
            return

        if isinstance(nesting, ParentEdge):
            self._nest(nesting, "GraphRules.nesting", takers[0])
        elif self.parent.is_sound and not self.findings.stopped:
            """
            A parent with a mistake can lack the label that a rule looks for,
            and a rule that stopped can be the one that names the parent.
            """
            self._refuse_the_parent(takers)

    def _refers_to_the_parent(self) -> bool:
        """Whether a `node.refer` names the parent: its key, its folder, or a
        file in the folder that its rules read. A reference has one character
        for a letter with its accent, and git can hold two."""
        referred = self.findings.referred

        if not referred or self.parent.key in referred:
            return bool(referred)

        folder = normalize("NFC", self.reading.ask("parent path"))

        return folder in referred or any(
            self.reading.ask("parent reads", text)
            for text in sorted(referred)
            if text.rpartition("/")[0] == folder
        )

    def _nest(
        self,
        rule: ParentEdge,
        name: str,
        taker: _Asked,
    ) -> None:
        props = {} if rule.props is None else rule.props

        if callable(props):
            props = self._call(name, props, taker, taker.ctx.parent)

            if props is _NO_ANSWER:
                return

            if not isinstance(props, Mapping):
                self._refuse_what_was_returned(name, "props", props, "has to return a mapping")

                return

            problems = list(props_problems(props))

            for prop, code, message in problems:
                self.findings.problem(code, ("", ""), f"props[{shown(prop)}] {message}", name)

            if problems:
                return

        self.findings.statements.append(
            Statement(
                type=rule.type,
                other=self.parent.key,
                incoming=rule.start == "parent",
                on_missing="fail",
                gate=None,
                props=frozen_props(props),
                file="",
                place="",
                rule=name,
                giver="ParentEdge",
            )
        )

    def _refuse_the_parent(self, takers: list[_Asked]) -> None:
        manifests = [
            taker.loaded
            for taker in takers
        ]
        loaded = next(filter(lambda each: each.parent_edges, manifests), manifests[0])
        labels = ":".join(self.parent.labels)
        self.findings.problem(
            "NO_RULE_FOR_PARENT",
            ("", ""),
            f"lies in the folder of {self.parent.key} ({labels}), and no rule of {loaded.name} "
            f"names such a parent. {self._allowed_parents(loaded)}",
            _name(loaded, "parent_edges"),
            group=labels,
        )

    def _require_a_parent(self, takers: list[_Asked]) -> None:
        """Refuse a record without a parent when a manifest requires one."""
        for taker in takers:
            loaded = taker.loaded
            required = loaded.parent_required

            if callable(required):
                required = self._truth("parent_required", required, taker)

            if required is True and self.parent is None:
                self.findings.problem(
                    "NEEDS_PARENT",
                    ("", ""),
                    f"{loaded.name} says that its records lie in the folder of another record, "
                    f"and no folder around this one is a record. {self._allowed_parents(loaded)}",
                    _name(loaded, "parent_required"),
                )

                return

    def _allowed_parents(self, loaded: Loaded) -> str:
        """The parents that a manifest names, with the markers of their
        folders."""
        if not loaded.parent_edges:
            return f"{loaded.name} has no parent_edges"

        allowed = dict.fromkeys(
            self._parents_by(rule)
            for rule in loaded.parent_edges
        )

        return f"Its parent_edges take {', '.join(allowed)}"

    def _parents_by(self, rule: ParentEdge) -> str:
        gate = self.rules.gates.get(rule.parent)

        if gate is None:
            return "any record"

        markers = dict.fromkeys(
            loaded.folder.marker
            for loaded in self.rules.manifests
            if loaded.folder is not None and gate.passes(loaded.labels)
        )

        return f"{gate.text} (a folder with {' or '.join(markers)})" if markers else gate.text

    # --- fields that nothing read ---------------------------------------------

    def _find_the_unread_fields(
        self,
        takers: list[_Asked],
        document: SourceDocument,
        field_rules: FieldRules,
    ) -> None:
        """Note each field that no rule read, with what can read it."""
        faulty = {
            found.place
            for found in self.findings.problems
            if found.file
        }
        unread = list(self.reading.reads.unread(document.fields, field_rules.ignored, faulty))

        if not unread:
            return

        loaded = next(filter(_is_a_kind_with_a_project, takers), takers[0]).loaded
        nested = self.findings.nested
        readers = _readers_of_entries(takers)

        for mapping, path, missed in unread:
            name = path[-1]
            place, pattern = below(mapping._place, name), below(mapping._shape, name)
            value = dict.__getitem__(mapping, name)
            reader = readers.get((mapping._shape, missed))
            is_in_an_entry = reader is not None and field_problem(name) is None
            is_beside_a_rule = (
                reader is None
                and not loaded.projects
                and ".".join(path) == place
                and path[0] in field_rules.around
            )
            leaves_out = f"ignore_fields = ({quoted(pattern)},) leaves it out"
            group = ""  # set where the advice shows what the record holds, which differs between records

            if missed is not None:
                advice = f"; a rule looked for {missed} and did not find it"
            elif not value and type(value) not in SCALARS:
                advice = f", and it {value_problem(value)}"
            elif path in nested:
                group = pattern
                advice = f"; {how_to_take(nested[path])}"
            elif is_in_an_entry and is_nested(value):
                group = pattern
                advice = f"; {how_to_write(name, value)}; {leaves_out}"
            elif is_in_an_entry:
                advice = f"; props_from of the EdgeRule can give it to the relationship, and {leaves_out}"
            elif is_beside_a_rule and isinstance(value, list) and is_nested(value):
                group = pattern
                advice = f"; {how_to_take(Nested(path, '_'.join(path), value))}"
            elif is_beside_a_rule:
                group = path[0]  # One `flatten` takes every value in the mapping.
                advice = f"; flatten = ({quoted(group)},) makes a property of each value in {group}, and {leaves_out}"
            elif len(path) == 1 and not is_nested(value):
                advice = f"; node.set or super().project(ctx, node) makes it a property, and {leaves_out}"
            else:
                advice = f"; `project` can read it, and {leaves_out}"

            self.findings.problem(
                "UNREAD_FIELD",
                (document.files[path[0]], place),
                f"no rule reads this field{advice}",
                reader or _name(loaded),
                group=group,
            )


def _is_a_kind_with_a_project(taker: _Asked) -> bool:
    return taker.loaded.projects and taker.loaded.identity is not None


def _readers_of_entries(
    takers: list[_Asked],
) -> dict[tuple[str, str | None], str]:
    """The name of the first rule that reads a field of an entry, by the shape
    of the entry and the field. With None for the field, it is the first rule
    that reads the entry. The shape is `managers[]` in a list, and `managers`
    for one mapping in place of the list."""
    readers = {}

    for taker in takers:
        for number, rule in enumerate(taker.loaded.edges):
            if rule.key_from is None:
                continue

            for field in (None, *fields_of_an_entry(rule)):
                for shape in (rule.field, f"{rule.field}[]"):
                    readers.setdefault((shape, field), _edge_name(taker.loaded, number))

    return readers


def _parts_of(takers: list[_Asked]) -> tuple[Part, ...]:
    """The parts of all these manifests, each file once."""
    parts = {
        part.name: part
        for taker in takers
        for part in taker.parts
    }

    return tuple(parts.values())


def _has_one_at(place: str, problems: list[Problem]) -> bool:
    """Whether a problem is at a place or below it."""
    return place != "" and any(
        found.place == place or found.place.startswith((f"{place}.", f"{place}["))
        for found in problems
    )


def _field_rules(takers: list[_Asked]) -> FieldRules:
    """What the manifests of a source declare about its fields, joined."""
    flatten = {}
    ignored = set()
    rules = []

    for taker in takers:
        for name, prefix in taker.loaded.flatten.items():
            flatten.setdefault(name, []).append(prefix)

        ignored.update(taker.loaded.ignore_fields)
        rules += taker.loaded.edges

    return FieldRules(
        flatten={
            name: tuple(dict.fromkeys(prefixes))
            for name, prefixes in flatten.items()
        },
        ignored=frozenset(ignored),
        entries=frozenset(
            rule.field
            for rule in rules
            if rule.key_from is not None
        ),
        references=frozenset(
            rule.field
            for rule in rules
            if rule.key_from is None
        ),
    )
