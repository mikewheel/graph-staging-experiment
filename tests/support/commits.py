"""Compiles and plans of commits that a test writes down, and random histories
of a small repository of refuges.

    compiled(tmp_path, {"manifests/reserves.py": RESERVES, "refuges/quillbrook/refuge.yaml": ...})
    planned(tmp_path, before, after)

    history = history_of(seed=7, commits=8)
    repo, commits = commit_all(tmp_path / "data", history)

One seed gives one history. A `World` holds the records and the switches of
the manifests. Most of its edits leave the references whole, so that most
commits compile. It also works out the graph that each commit has to give,
without the code of graphstage, because an equation between two graphs of
graphstage holds when both are wrong in the same way.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from itertools import chain
from pathlib import Path

import pygit2

from graphstage.compiler import Compiled, Compiler
from graphstage.model import Edge, NodeRecord, Snapshot
from graphstage.ops import CompileError, CompileWarning
from graphstage.plan import Plan
from tests.support.fixture_repo import _tree_from_snapshot
from tests.support.repos import _commit, graph_repo
from tests.support.sources import IMPORTS

Files = dict[str, str | bytes]
Edges = dict[Edge, dict[str, object]]  # relationships with their properties

# --- commits that a test writes down ------------------------------------------


def compiled(folder: Path, files: Files) -> Compiled:
    """The graph of a commit with these files. A module under `manifests/`
    needs no import of the names of graphstage."""
    repo, _, head = graph_repo(_free(folder), with_imports(files))

    return Compiler(repo).compile(head)


def planned(
    folder: Path,
    before: Files | None,
    after: Files,
) -> Plan:
    """The plan from one commit to another, or from nothing."""
    parent_files = None if before is None else with_imports(before)
    repo, old, new = graph_repo(_free(folder), with_imports(after), parent_files=parent_files)

    return Compiler(repo).plan(old, new)


def without(files: Files, *starts: str) -> Files:
    """The files apart from those whose path starts with one of these."""
    return {
        path: text
        for path, text in files.items()
        if not path.startswith(starts)
    }


def listed(entries: Iterable[CompileError | CompileWarning]) -> list[str]:
    """Each error or warning as a line."""
    return [
        f"{entry.code} {entry.subject}: {entry.detail}"
        for entry in entries
    ]


def _free(folder: Path) -> Path:
    return folder / f"commits-{len(list(folder.iterdir()))}"


def with_imports(files: Files) -> Files:
    return {
        path: IMPORTS + text.lstrip("\n") if path.endswith(".py") else text
        for path, text in files.items()
    }


# --- the manifests of a history -----------------------------------------------

MANIFESTS = '''\
from graphstage import (
    EdgeRule, FieldIdentity, File, Folder, GraphRules, Ignored, Label, NodeManifest, ParentEdge, Part, any_of
)


class Graph(GraphRules):
    ignore_paths = {ignore_paths}
    nesting = {nesting}


class Refuges(NodeManifest):
    {refuge_labels}
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True), Ignored("history.yaml"))
    {contact}
    edges = [
        EdgeRule("region", "{region_type}", target=Label("Region")),
        EdgeRule("near", "NEAR", target=Label("Refuge"), on_missing="defer"{position}),
        EdgeRule(
            "managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"), on_missing="defer"{position}
        ),
        EdgeRule("links", type_from="type", key_from="to", props_from=("miles",), on_missing="defer"),
        EdgeRule("contact.office.agency", "CONTACT", target=Label("Agency")),
    ]


class Seasonal(NodeManifest):
    label = "Seasonal"
    layout = Folder("refuge.yaml")

    def matches(self, ctx):
        return "season" in ctx.data() and {seasonal}


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("{track_key}")
    layout = any_of(File(), Folder("track.yaml"))
    parent_edges = {track_parents}
    edges = [
        EdgeRule("warden", "PATROLS", target=any_of("reserves", Label("Refuge")), on_missing="defer", incoming=True),
        EdgeRule("crosses", "CROSSES", target=Label("Track"), on_missing="defer"),
    ]

    def matches(self, ctx):
        return "surface" in ctx.data()


class Signs(NodeManifest):
    label = "Sign"
    identity = FieldIdentity("number", within_parent=True)
    layout = any_of(File(), Folder("sign.yaml"))

    def matches(self, ctx):
        return "number" in ctx.data()

    def project(self, ctx, node):
        super().project(ctx, node)

        if "points_to" in ctx.data():
            node.refer("LEADS_TO", ctx.data()["points_to"], on_missing="defer")


class Regions(NodeManifest):
    label = "Region"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.data().get("kind") == "region"
'''

RESERVES = '''\
from graphstage import FieldIdentity, NodeManifest, PathIdentity


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.data().get("kind") == "agency"
{project}

class Notes(NodeManifest):
    label = "Note"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.data().get("kind") == "note" and "notes/" in ctx.path
'''

PROJECT = '''
    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("is_closed", ctx.exists("lookups/closed.txt"))
        record = ctx.data()

        if record.get("open") is True:
            node.label("Open")

        if "partner" in record:
            node.refer("HELPS", record["partner"], on_missing="defer")
        elif ctx.parent is not None:
            node.refer("BASED_IN", ctx.parent.key, props={"how": "folder"})
'''

"""
Manifests without an identity and a layout, which follow those that take a
record. Their module runs before the others.
"""
FOLLOWERS = "from graphstage import EdgeRule, Label, NodeManifest\n"

TAGGED = '''

class Tagged(NodeManifest):
    label = "Tagged"

    def matches(self, ctx):
        return "tags" in ctx.data()
'''

WATCHED = '''

class Watched(NodeManifest):
    label = "Watched"
    edges = [EdgeRule("watcher", "WATCHES", target=Label("Agency"), on_missing="defer", incoming=True)]

    def matches(self, ctx):
        return "watcher" in ctx.data()

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("is_watched", True)
'''

"""
What the class of the refuges says about the mapping `contact`, with the prefix
of the properties that it gives and the places that give none.
"""
CONTACT = {
    'flatten = ("contact",)': ("contact_", ()),
    'flatten = {"contact": ""}': ("", ()),
    'flatten = {"contact": "c_"}\n    ignore_fields = ("contact.desk", "contact.office.hours")': (
        "c_",
        ("contact.desk", "contact.office.hours"),
    ),
    'ignore_fields = ("contact.desk", "contact.office.room", "contact.office.hours")': ("", ("contact",)),
}

"""
The parts of the manifests that change, with the texts that each can have. One
that is listed twice comes twice as often.
"""
SWITCHES: dict[str, tuple[str, ...]] = {
    "ignore_paths": ('("lookups/**",)', '("lookups/**", "**/note-*")'),
    "project": ("", *[PROJECT, PROJECT.replace("parent.key", "parent.path")] * 2),
    "nesting": (
        'ParentEdge("PARENT_OF", start="parent")',
        'ParentEdge("LIES_IN", start="child", props={"by": "folder"})',
        '"ignore"',
    ),
    "refuge_labels": ('label = "Refuge"', 'labels = ("Place", "Refuge")'),
    "region_type": ("IN_REGION", "WITHIN"),
    "contact": tuple(CONTACT),
    "position": ("", *[', position_as="position"'] * 2),
    "seasonal": ("True", "False"),
    "track_key": ("id", "id", "code"),
    "track_parents": (
        '[ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]',
        "[]",
        '[ParentEdge("HAS_TRACK", start="parent", props=lambda ctx, parent: {"of": parent.key})]',
    ),
    "followers": ("", TAGGED, WATCHED, TAGGED + WATCHED),
}

# --- the records --------------------------------------------------------------

MARKERS = {"refuge": "refuge.yaml", "track": "track.yaml", "sign": "sign.yaml"}
PART = "contact.yaml"  # of a refuge
BETWEEN = {
    "refuge": ("refuges", "", "refuges/north"),
    "track": ("tracks", "walks"),
    "sign": ("signs",),
    "agency": ("agencies",),
    "note": ("notes",),
    "region": ("regions", "regions/north"),
}
ZONES = (None, timezone.utc, timezone(timedelta(hours=2)))
VALUES: tuple[Callable[[random.Random], object], ...] = (
    lambda rng: rng.choice(["marsh", "Fernhollow", "", "agencies/none.yaml", "12"]),
    lambda rng: rng.randrange(-3, 4),
    lambda rng: rng.choice([0.0, 1.0, 2.5]),
    lambda rng: rng.random() < 0.5,
    lambda rng: rng.sample(["birds", "otters", "reeds"], rng.randrange(1, 4)),
    lambda rng: date(1987, 5, rng.randrange(1, 4)),
    lambda rng: datetime(2026, 11, 2, rng.randrange(9, 11), tzinfo=rng.choice(ZONES)),
    lambda rng: time(9, rng.choice([0, 30])),
    lambda rng: [date(1987, 5, 2), date(1987, 5, rng.randrange(1, 4))],
)
GIVE_A_LABEL: dict[str, object] = {"open": True, "season": "spring", "tags": ["reeds"]}
NAMES = ("name", "opened", "area", *GIVE_A_LABEL)
IN_THE_CONTACT = (("desk",), ("office", "room"), ("office", "hours", "opens"))

"""
The fields that hold references, by the kind of the record, with the kinds that
they lead to in most cases, or none for all. `contact` holds one in its mapping
`office`, and `guide` has no rule.
"""
REFERENCES: dict[str, dict[str, tuple[str, ...]]] = {
    "refuge": {
        "region": ("region",),
        "near": ("refuge",),
        "managers": ("agency",),
        "links": (),
        "contact": ("agency",),
    },
    "track": {"crosses": ("track",), "warden": ("agency", "note", "refuge")},
    "sign": {"points_to": ()},
    "agency": {"partner": ()},
    "note": {},
    "region": {},
}
OF_EACH_KIND: dict[str, tuple[str, ...]] = {"guide": (), "watcher": ("agency",)}
HOLD_REFERENCES = {*OF_EACH_KIND, *chain.from_iterable(REFERENCES.values())}

"""
The fields with a list, and the share of the references that go into it twice,
by the key and by a path of one record, which is a mistake.
"""
LISTS = {"near": 0.1, "managers": 0.03, "links": 0.03, "crosses": 0.3}


@dataclass(eq=False)
class Record:
    kind: str
    name: str  # of its folder or file
    between: str  # the plain folder that it lies in, "" for none
    fields: dict[str, object]
    parent: Record | None = None  # the record in whose folder all of this lies
    part: dict[str, object] | None = None  # contact.yaml
    is_a_folder: bool = False
    has_its_marker: bool = True
    is_broken: bool = False

    @property
    def path(self) -> str:
        """The path of its folder or its file."""
        around = self.parent and self.parent.path
        ending = "" if self.is_a_folder else ".json" if self.kind == "agency" else ".yaml"

        return "/".join(filter(None, (around, self.between, f"{self.name}{ending}")))

    @property
    def main_file(self) -> str:
        return f"{self.path}/{MARKERS[self.kind]}" if self.is_a_folder else self.path

    @property
    def around(self) -> Record | None:
        """The nearest record in whose folder this one lies. A folder without
        its marker is none."""
        return self.parent if self.parent is None or self.parent.has_its_marker else self.parent.around

    def files(self) -> dict[str, dict[str, object]]:
        """The fields in each of its files. JSON has no dates, so a field with
        one is left out there. The part leaves out what the main file has."""
        fields = {
            name: value
            for name, value in self.fields.items()
            if self.kind != "agency" or not hasattr(value[0] if isinstance(value, list) else value, "isoformat")
        }
        files = {self.main_file: fields} if self.has_its_marker else {}

        if self.part is not None:
            files[f"{self.path}/{PART}"] = {
                name: value
                for name, value in self.part.items()
                if name not in fields
            }

        return files

    def content(self) -> dict[str, object]:
        """The fields of all its files, as the rules read them."""
        return {
            name: value
            for fields in self.files().values()
            for name, value in fields.items()
        }

    def contact(self) -> dict[str, object]:
        """The mapping `contact` of a refuge, which gets one when it has
        none, in the part when there is one."""
        holder = self.fields if self.part is None or "contact" in self.fields else self.part

        return holder.setdefault("contact", {"office": {}})

    def lies_in(self, other: Record) -> bool:
        return self is other or (self.parent is not None and self.parent.lies_in(other))


@dataclass(frozen=True)
class Reference:
    """What a rule reads in a record. `text` is the key or a path of the other
    one, and `kinds` holds the kinds that the rule takes, none for all.
    Without `waits`, one that leads to none of these is a mistake."""

    field: str
    type: str
    text: str
    props: dict[str, object] = field(default_factory=dict)
    kinds: tuple[str, ...] = ()
    is_incoming: bool = False
    waits: bool = True


class World:
    """The records and the manifests of a commit, the graph that they have to
    give, and the edits that lead to the next one. An edit that finds nothing
    to change does nothing."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.number = 0
        self.records: list[Record] = []
        self.is_closed = False  # whether there is a lookups/closed.txt, which a rule asks for
        self.switches = {
            name: rng.choice(choices)
            for name, choices in SWITCHES.items()
        }

        for kind in ("region", "region", *("refuge", "track", "agency") * 3, "note", *["sign"] * 4):
            self.add_a_record(kind)

        for _ in range(26):
            self.add_a_reference()

        for _ in range(7):
            self.edit_a_contact()

    def files(self) -> dict[str, str]:
        files = {
            "manifests/refuges.py": MANIFESTS.format(**self.switches),
            "manifests/reserves.py": RESERVES.format(**self.switches),
            "lookups/regions.yaml": "- not a record\n",
        }

        if self.switches["followers"]:
            files["manifests/followers.py"] = FOLLOWERS + self.switches["followers"]

        if self.is_closed:
            files["lookups/closed.txt"] = "closed\n"

        for record in self.records:
            files |= {
                path: written(fields, as_json=path.endswith(".json"))
                for path, fields in record.files().items()
            }

            if record.is_broken and record.has_its_marker:
                files[record.main_file] = "id: ["

        return files

    # --- what the graph has to hold -------------------------------------------

    def loaded(self) -> list[Record]:
        """The records that a manifest takes."""
        return [
            record
            for record in self.records
            if record.has_its_marker and not (record.kind == "note" and "note" in self.switches["ignore_paths"])
        ]

    def keys(self) -> frozenset[str]:
        return frozenset(filter(None, map(self.key_of, self.loaded())))

    def key_of(self, record: Record) -> str | None:
        """None for a sign that lies in no record."""
        if record.kind == "note":
            return record.path

        if record.kind == "sign":
            around = record.around and self.key_of(record.around)

            return around and f"{around}/{record.fields['number']}"

        return record.fields[self.switches["track_key"] if record.kind == "track" else "id"]

    def names_of(self, record: Record) -> dict[str, str | None]:
        """What a reference to a record can hold: its key, its path, and for a
        folder the paths of its files."""
        names = {"key": self.key_of(record), "path": record.path}

        if record.is_a_folder:
            names["main file"] = record.main_file

        if record.part is not None:
            names["part"] = f"{record.path}/{PART}"

        return names

    def named(self) -> dict[str, list[Record]]:
        """The records that a text can mean, as a key or as a path."""
        named: dict[str, list[Record]] = {}

        for record in self.loaded():
            for text in dict.fromkeys(self.names_of(record).values()):
                named.setdefault(text, []).append(record)

        return named

    def expected(self) -> tuple[Snapshot | None, Edges]:
        """The graph of the commit and the references that wait, worked out
        without graphstage. The graph of a commit with a mistake is None."""
        keys = {
            record: self.key_of(record)
            for record in self.loaded()
        }
        is_sound = len(self.keys()) == len(keys) and not any(record.is_broken for record in keys)
        named = self.named()
        edges: Edges = {}
        waiting: Edges = {}

        for record, own in keys.items():
            stated = set()

            for each in self.references_of(record):
                found = named.get(each.text, [])
                other = found[0] if found and found[0].kind in (each.kinds or BETWEEN) else None
                end = each.text if other is None else keys[other]
                edge = (end, each.type, own) if each.is_incoming else (own, each.type, end)
                is_sound &= len(found) < 2 and (other is not None or each.waits) and (each.field, edge) not in stated
                stated.add((each.field, edge))
                (waiting if other is None else edges).setdefault(edge, {}).update(each.props)

            edges |= self.other_edges_of(record, keys, named)

        if not is_sound:
            return None, {}

        return Snapshot(
            {
                key: NodeRecord(self.labels_of(record), self.props_of(record))
                for record, key in keys.items()
            },
            edges,
        ), waiting

    def references_of(self, record: Record) -> Iterator[Reference]:
        """What the rules read in a record."""
        fields, on = record.content(), self.switches

        def with_position(place: int, **props: object) -> dict[str, object]:
            return props | ({"position": place} if on["position"] else {})

        if "region" in fields:
            yield Reference("region", on["region_type"], fields["region"], kinds=("region",), waits=False)

        for place, text in enumerate(fields.get("near", ()), start=1):
            yield Reference("near", "NEAR", text, with_position(place), ("refuge",))

        for place, entry in enumerate(fields.get("managers", ()), start=1):
            props = with_position(place, role=entry["role"], since=entry["since"])
            yield Reference("managers", "MANAGED_BY", entry["agency"], props)

        for entry in fields.get("links", ()):
            yield Reference("links", entry["type"], entry["to"], {"miles": entry["miles"]})

        if "agency" in fields.get("contact", {}).get("office", {}):
            yield Reference("contact", "CONTACT", fields["contact"]["office"]["agency"], {}, ("agency",), waits=False)

        for text in fields.get("crosses", ()):
            yield Reference("crosses", "CROSSES", text, kinds=("track",))

        if "warden" in fields:
            yield Reference("warden", "PATROLS", fields["warden"], {}, ("agency", "note", "refuge"), is_incoming=True)

        if "points_to" in fields:
            yield Reference("points_to", "LEADS_TO", fields["points_to"])

        if "watcher" in fields and "Watched" in on["followers"]:
            yield Reference("watcher", "WATCHES", fields["watcher"], {}, ("agency",), is_incoming=True)

        if record.kind == "agency" and on["project"]:
            if "partner" in fields:
                yield Reference("partner", "HELPS", fields["partner"])
            elif record.around is not None:
                text = record.around.path if "parent.path" in on["project"] else self.key_of(record.around)
                yield Reference("", "BASED_IN", text, {"how": "folder"}, waits=False)

    def other_edges_of(
        self,
        record: Record,
        keys: dict[Record, str],
        named: dict[str, list[Record]],
    ) -> Edges:
        """The relationships that no reference of a rule gives: those of a
        field without one that holds the path of a data file, and the one with
        the record around."""
        content, on, own = record.content(), self.switches, keys[record]
        edges: Edges = {}

        for name in ("guide", "partner", "points_to", "watcher"):
            text = content.get(name, "")
            others = named.get(text, []) if text.endswith((".yaml", ".json")) else []

            if others not in ([], [record]) and not (name == "watcher" and "Watched" in on["followers"]):
                edges[own, name.upper(), keys[others[0]]] = {}

        if record.around is None or self.names_the_parent(record):
            return edges

        outer, rule = keys[record.around], on["track_parents"]
        takes_the_parent = "lambda" in rule or ("Refuges" in rule and record.around.kind == "refuge")

        if record.kind == "track" and takes_the_parent:
            edges[outer, "HAS_TRACK", own] = {"of": outer} if "lambda" in rule else {}
        elif "PARENT_OF" in on["nesting"]:
            edges[outer, "PARENT_OF", own] = {}
        elif "LIES_IN" in on["nesting"]:
            edges[own, "LIES_IN", outer] = {"by": "folder"}

        return edges

    def names_the_parent(self, record: Record) -> bool:
        """Whether a `node.refer` names the record around, which takes the
        place of the relationship that `nesting` gives."""
        names = self.names_of(record.around).values()

        return any(
            each.type in ("BASED_IN", "HELPS", "LEADS_TO") and each.text in names
            for each in self.references_of(record)
        )

    def labels_of(self, record: Record) -> set[str]:
        content, on = record.content(), self.switches
        given = {
            record.kind.capitalize(): True,
            "Place": record.kind == "refuge" and "Place" in on["refuge_labels"],
            "Seasonal": record.kind == "refuge" and "season" in content and on["seasonal"] == "True",
            "Open": record.kind == "agency" and content.get("open") is True and on["project"] != "",
            "Tagged": "tags" in content and "Tagged" in on["followers"],
            "Watched": "watcher" in content and "Watched" in on["followers"],
        }

        return {
            label
            for label, is_given in given.items()
            if is_given
        }

    def props_of(self, record: Record) -> dict[str, object]:
        content, on = record.content(), self.switches
        props = {
            name: value
            for name, value in content.items()
            if name not in ("managers", "links", "contact")
        }
        props |= _flat(content.get("contact", {}), "contact", *CONTACT[on["contact"]])

        if "watcher" in content and "Watched" in on["followers"]:
            props["is_watched"] = True

        if record.kind == "agency" and on["project"]:
            props["is_closed"] = self.is_closed

        return props

    # --- what the edits use ---------------------------------------------------

    def some(self, *kinds: str) -> Record:
        """A random record, of one of these kinds when some are given. When
        the last one was deleted, it is a new one."""
        found = [
            record
            for record in self.records
            if not kinds or record.kind in kinds
        ]

        if not found:
            self.add_a_record(kinds[0] if kinds else "refuge")

            return self.records[-1]

        return self.rng.choice(found)

    def some_around(self) -> Record:
        """The record in whose folder a random one lies, or that one when it
        lies in none."""
        record = self.some()

        return record.parent or record

    def next_name(self, kind: str) -> str:
        self.number += 1

        return f"{kind}-{self.number}"

    def place(self, record: Record) -> None:
        """Put a record in the folder of another one or in none. A sign lies in
        one when there is one, and gets another number when a sign there has
        its own."""
        folders = [
            other
            for other in self.records
            if other.is_a_folder and not other.lies_in(record) and (other.has_its_marker or record.kind != "sign")
        ]
        share = {"region": 0, "sign": 1}.get(record.kind, 0.6)
        record.parent = self.rng.choice(folders) if folders and self.rng.random() < share else None
        record.between = self.rng.choice(BETWEEN[record.kind])

        if record.kind == "sign" and record.fields["number"] in self.numbers_beside(record):
            self.renumber(record)

    def numbers_beside(self, sign: Record) -> list[object]:
        """The numbers of the other signs in the same record."""
        return [
            other.fields["number"]
            for other in self.records
            if other.kind == "sign" and other is not sign and other.around is sign.around
        ]

    def renumber(self, sign: Record) -> None:
        taken = [sign.fields["number"], *self.numbers_beside(sign)]
        sign.fields["number"] = min({*range(1, len(taken) + 2)}.difference(taken))

    def refer(
        self,
        record: Record,
        name: str,
        other: Record,
    ) -> None:
        """Put a reference into a field of a record. It holds the key of the
        other one in half of the cases, and else one of its paths."""
        key, *paths = self.names_of(other).values()
        texts = [key or paths[0], self.rng.choice(paths)]
        text = self.rng.choice(texts)
        entries = record.fields.get(name, [])

        if name == "contact":
            record.contact().setdefault("office", {})["agency"] = text
        elif name not in LISTS:
            record.fields[name] = text
        elif self.rng.random() < LISTS[name]:
            record.fields[name] = [*entries, self.entry(name, texts[0]), self.entry(name, texts[1])]
        else:
            record.fields[name] = self.each_once([*entries, self.entry(name, text)])

    def entry(self, name: str, text: str) -> object:
        """What a list holds for a reference."""
        if name == "managers":
            return {"agency": text, "role": self.rng.choice(["owner", "warden"]), "since": date(2019, 4, 1)}

        if name == "links":
            return {"type": self.rng.choice(["NEAR", "KNOWS"]), "to": text, "miles": self.rng.randrange(9)}

        return text

    def each_once(self, entries: list) -> list:
        """The entries of a list without those that lead to the record of an
        earlier one with the same type."""
        named = self.named()
        kept = {}

        for entry in entries:
            text = entry if isinstance(entry, str) else entry.get("to") or entry["agency"]
            type_ = None if isinstance(entry, str) else entry.get("type")
            kept.setdefault((type_, *named.get(text, [text])), entry)

        return [*kept.values()]

    def change(self, edit: Callable[[World], None]) -> None:
        """Make an edit. The references by each key that it changed follow in
        most cases, and so do those by each path. Those to a record that it
        deleted go."""
        before = {
            record: self.names_of(record)
            for record in self.records
        }
        edit(self)
        after = {
            record: self.names_of(record)
            for record in self.records
        }
        follows = {
            "key": self.rng.random() < 0.75,
            "path": self.rng.random() < 0.75,
        }
        renamed = {}

        for record, names in before.items():
            now = after.get(record, {})

            for form, text in names.items():
                new = now.get(form, now.get("path"))

                if text not in (None, new) and follows.get(form, follows["path"]):
                    renamed[text] = new

        for record in self.records:
            for fields in filter(None, (record.fields, record.part)):
                for name in [*fields]:
                    if name in HOLD_REFERENCES:
                        fields[name] = _renamed(fields[name], renamed)

                        if fields[name] is None:
                            del fields[name]

    # --- the edits ------------------------------------------------------------

    def add_a_record(self, kind: str | None = None) -> None:
        kind = kind or self.rng.choice(tuple(BETWEEN))
        name = self.next_name(kind)
        fields: dict[str, object] = {"number": 1, "name": name} if kind == "sign" else {"id": name, "name": name}

        if kind == "track":
            fields |= {"code": f"code-{self.number}", "surface": "gravel"}
        elif kind in ("agency", "note", "region"):
            fields["kind"] = kind

        fields |= {
            name: value
            for name, value in GIVE_A_LABEL.items()
            if self.rng.random() < 0.3
        }
        is_a_folder = kind == "refuge" or (kind in MARKERS and self.rng.random() < 0.5)
        record = Record(kind, name, "", fields, is_a_folder=is_a_folder)
        self.place(record)
        self.records.append(record)

        if kind == "refuge":
            self.refer(record, "region", self.some("region"))
            record.part = self.a_part() if self.rng.random() < 0.6 else None
        elif kind in ("agency", "sign") and record.around is not None and self.rng.random() < 0.5:
            self.refer(record, "partner" if kind == "agency" else "points_to", record.around)

    def a_part(self) -> dict[str, object]:
        tags = {"tags": ["reeds"]} if self.rng.random() < 0.5 else {}

        return {"phone": self.rng.randrange(3), "village": "Quillbrook"} | tags

    def set_a_value(self) -> None:
        record = self.some()
        record.fields[self.rng.choice(NAMES)] = self.rng.choice(VALUES)(self.rng)

    def drop_a_value(self) -> None:
        self.some().fields.pop(self.rng.choice(NAMES), None)

    def edit_a_contact(self) -> None:
        """Another value at one of three depths in the mapping of a refuge."""
        mapping = self.some("refuge").contact()
        *outer, name = self.rng.choice(IN_THE_CONTACT)

        for each in outer:
            mapping = mapping.setdefault(each, {})

        mapping[name] = self.rng.choice(VALUES)(self.rng)

    def edit_a_key(self) -> None:
        """Give a record another id, or a sign another number."""
        record = self.some_around()

        if record.kind == "sign":
            self.renumber(record)
        elif record.kind != "note":
            record.fields["id"] = self.next_name(record.kind)

    def swap_two_keys(self) -> None:
        one, other = self.some("refuge"), self.some("refuge")
        one.fields["id"], other.fields["id"] = other.fields["id"], one.fields["id"]

    def swap_two_places(self) -> None:
        """Each of two records of a kind gets the path of the other one."""
        one = self.some()
        other = self.rng.choice([
            record
            for record in self.records
            if (record.kind, record.is_a_folder) == (one.kind, one.is_a_folder)
        ])

        if not (one.lies_in(other) or other.lies_in(one)):
            one.name, other.name = other.name, one.name
            one.between, other.between = other.between, one.between
            one.parent, other.parent = other.parent, one.parent

    def rename_a_folder(self) -> None:
        """Or a file that lies in no record."""
        record = self.some_around()
        record.name = self.next_name(record.kind)

    def move_a_record(self) -> None:
        self.place(self.rng.choice([self.some(), self.some_around()]))

    def take_or_give_a_marker(self) -> None:
        """A refuge keeps it in most cases when a sign would lie in no record
        otherwise."""
        record = self.some("refuge")
        record.has_its_marker = not record.has_its_marker
        has_lost_one = any(
            sign.around is None
            for sign in self.records
            if sign.kind == "sign"
        )

        if has_lost_one and self.rng.random() < 0.8:
            record.has_its_marker = True

    def take_or_give_a_part(self) -> None:
        record = self.some("refuge")
        record.part = self.a_part() if record.part is None else None

    def turn_a_file_into_a_folder(self) -> None:
        """Or a folder into a file, when nothing else lies in it."""
        record = self.some("track", "sign")
        has_others = any(
            other.parent is record
            for other in self.records
        )

        if not has_others:
            record.is_a_folder = not record.is_a_folder

    def delete_a_record(self) -> None:
        """Delete a file or a whole folder."""
        gone = self.some()
        self.records = [
            record
            for record in self.records
            if not record.lies_in(gone)
        ]

    def add_a_reference(self) -> None:
        """Or up to three, in a field with a list. A few lead to a record of a
        kind that the rule does not take."""
        record = self.some(self.rng.choice([*["refuge"] * 4, *["track"] * 3, *REFERENCES]))
        name, kinds = self.rng.choice([*REFERENCES[record.kind].items()] * 2 + [*OF_EACH_KIND.items()])
        kinds = kinds if self.rng.random() < 0.9 else ()

        for _ in range(self.rng.randrange(1, 4) if name in LISTS else 1):
            self.refer(record, name, self.some(*kinds))

    def edit_an_entry(self) -> None:
        """Another value for a property of a relationship."""
        for record in self.records:
            for entry in record.fields.get("managers", ()):
                entry["role"] = self.rng.choice(["owner", "warden", "ranger"])

            for entry in record.fields.get("links", ()):
                entry["miles"] = self.rng.randrange(9)

    def reorder_the_lists(self) -> None:
        for record in self.records:
            for name in LISTS:
                self.rng.shuffle(record.fields.get(name, []))

    def drop_a_reference(self) -> None:
        fields = self.some().fields
        held = [
            name
            for name in fields
            if name in HOLD_REFERENCES
        ]

        if held:
            del fields[self.rng.choice(held)]

    def edit_the_manifests(self) -> None:
        name = self.rng.choice(tuple(SWITCHES))
        self.switches[name] = self.rng.choice(SWITCHES[name])

    def change_the_key_field(self) -> None:
        """Take the keys of the tracks from the other field."""
        self.switches["track_key"] = "code" if self.switches["track_key"] == "id" else "id"

    def open_or_close(self) -> None:
        self.is_closed = not self.is_closed

    def break_a_file(self) -> None:
        """The next commit repairs it."""
        self.some().is_broken = True

    def repair(self) -> None:
        """Mend the broken file, and in most cases what else is a mistake: a
        region or an agency that is none, a list that names a record twice, and
        a sign without a key of its own."""
        named = self.named()

        for record in [*self.records]:
            record.is_broken = False

            if self.rng.random() < 0.05:
                continue

            office = record.content().get("contact", {}).get("office", {})

            for fields, kind in ((record.fields, "region"), (office, "agency")):
                found = named.get(fields.get(kind), [])

                if len(found) != 1 or found[0].kind != kind:
                    fields.pop(kind, None)

            for name in LISTS:
                if name in record.fields:
                    record.fields[name] = self.each_once(record.fields[name])

            if record.kind == "sign" and (
                record.around is None or record.fields["number"] in self.numbers_beside(record)
            ):
                self.place(record)


EDITS = {
    World.add_a_record: 4,
    World.set_a_value: 6,
    World.drop_a_value: 2,
    World.edit_a_contact: 4,
    World.edit_a_key: 3,
    World.swap_two_keys: 1,
    World.swap_two_places: 2,
    World.rename_a_folder: 4,
    World.move_a_record: 5,
    World.take_or_give_a_marker: 3,
    World.take_or_give_a_part: 2,
    World.turn_a_file_into_a_folder: 2,
    World.delete_a_record: 3,
    World.add_a_reference: 12,
    World.edit_an_entry: 2,
    World.reorder_the_lists: 3,
    World.drop_a_reference: 2,
    World.edit_the_manifests: 5,
    World.change_the_key_field: 1,
    World.open_or_close: 1,
    World.break_a_file: 1,
}


def _renamed(value: object, renamed: dict[str, str | None]) -> object:
    """The value of a field with other names of records. A name that leads to
    None goes, with the entry of a list that holds it, and with the list when
    it held nothing else."""
    if isinstance(value, dict):
        return {
            name: new
            for name, inner in value.items()
            if (new := _renamed(inner, renamed)) is not None
        }

    if isinstance(value, list):
        kept = [
            new
            for entry in value
            if (new := _renamed(entry, renamed)) is not None
            and not (isinstance(entry, dict) and len(new) < len(entry))
        ]

        return kept or None

    return renamed.get(value, value) if isinstance(value, str) else value


def _flat(
    mapping: dict[str, object],
    place: str,
    prefix: str,
    left_out: tuple[str, ...],
) -> dict[str, object]:
    """The properties that a mapping gives, apart from those at the places
    that are left out."""
    props = {}

    for name, value in mapping.items():
        inner = f"{place}.{name}"

        if place in left_out or inner in left_out:
            continue

        if isinstance(value, dict):
            props |= _flat(value, inner, f"{prefix}{name}_", left_out)
        else:
            props[f"{prefix}{name}"] = value

    return props


# --- the files ----------------------------------------------------------------


def written(fields: dict[str, object], as_json: bool = False) -> str:
    """The text of a data file."""
    if as_json:
        return json.dumps(fields)

    return "".join(
        f"{name}: {_flow(value)}\n"
        for name, value in fields.items()
    )


def _flow(value: object) -> str:
    """A value in the flow style of YAML."""
    if isinstance(value, dict):
        inner = ", ".join(
            f"{name}: {_flow(content)}"
            for name, content in value.items()
        )

        return f"{{{inner}}}"

    if isinstance(value, list):
        return f"[{', '.join(map(_flow, value))}]"

    return value.isoformat() if hasattr(value, "isoformat") else json.dumps(value)


# --- a history ----------------------------------------------------------------


@dataclass(frozen=True)
class Moment:
    """One commit of a history. `graph` is the one that it has to give, and
    None when the commit has a mistake. `waiting` holds the references that are
    pending, each with its text at the end that is missing."""

    files: dict[str, str]
    edits: tuple[str, ...]  # the names of the edits that led to it
    keys: frozenset[str]  # of the nodes that its graph has
    graph: Snapshot | None = None
    waiting: Edges = field(default_factory=dict)


def history_of(seed: int, commits: int) -> list[Moment]:
    rng = random.Random(seed)
    world = World(rng)
    states, history = [], []

    for _ in range(commits):
        if history and rng.random() < 0.1:
            edits = ("return_to_an_earlier_commit",)
            world.records, world.switches, world.is_closed = deepcopy(rng.choice(states))
        else:
            chosen = rng.choices(tuple(EDITS), tuple(EDITS.values()), k=rng.randrange(1, 6))
            edits = tuple(
                edit.__name__
                for edit in chosen
            )

            for edit in (World.repair, *chosen):
                world.change(edit)

        states.append(deepcopy((world.records, world.switches, world.is_closed)))
        history.append(Moment(world.files(), edits, world.keys(), *world.expected()))

    return history


def commit_all(
    dest: Path,
    history: list[Moment],
) -> tuple[pygit2.Repository, list[str]]:
    """A repository with these commits, each the parent of the next one."""
    repo = pygit2.init_repository(str(dest), initial_head="main")
    commits = []

    for moment in history:
        parent = commits[-1] if commits else None
        commits.append(_commit(repo, _tree_from_snapshot(repo, moment.files), parent))

    return repo, [
        str(commit)
        for commit in commits
    ]
