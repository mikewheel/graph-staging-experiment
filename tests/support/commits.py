"""Compiles and plans of commits that a test writes down, and random histories
of a small repository of refuges.

    compiled(tmp_path, {"manifests/reserves.py": RESERVES, "refuges/quillbrook/refuge.yaml": ...})
    planned(tmp_path, before, after)

    history = history_of(seed=7, commits=8)
    repo, commits = commit_all(tmp_path / "data", history)

One seed gives one history. A `World` holds the records and the switches of
the manifests. Most of its edits leave the references whole, so that most
commits compile.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pygit2

from graphstage.compiler import Compiled, Compiler
from graphstage.ops import CompileError, CompileWarning
from graphstage.plan import Plan
from tests.support.fixture_repo import _tree_from_snapshot
from tests.support.repos import _commit, graph_repo
from tests.support.sources import IMPORTS

Files = dict[str, str | bytes]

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
    on_delete = "{refuge_policy}"
    edges = [
        EdgeRule("region", "{region_type}", target=Label("Region")),
        EdgeRule("near", "NEAR", target=Label("Refuge"), on_missing="defer"),
        EdgeRule(
            "managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"), on_missing="defer"
        ),
        EdgeRule("links", type_from="type", key_from="to", props_from=("miles",), on_missing="defer"),
    ]


class Seasonal(NodeManifest):
    label = "Seasonal"
    layout = Folder("refuge.yaml")
    on_delete = "{refuge_policy}"

    def matches(self, ctx):
        return "season" in ctx.data() and {seasonal}


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("{track_key}")
    layout = any_of(File(), Folder("track.yaml"))
    on_delete = "{track_policy}"
    parent_edges = {track_parents}
    edges = [
        EdgeRule("warden", "PATROLS", target=any_of("reserves", Label("Refuge")), on_missing="defer", incoming=True),
        EdgeRule("crosses", "CROSSES", target=Label("Track"), on_missing="defer"),
    ]

    def matches(self, ctx):
        return "surface" in ctx.data()


class Regions(NodeManifest):
    label = "Region"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.data().get("kind") == "region"
'''

RESERVES = '''\
from graphstage import FieldIdentity, NodeManifest


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")
    on_delete = "{agency_policy}"

    def matches(self, ctx):
        return "agencies/" in ctx.path
{project}

class Notes(NodeManifest):
    """Its records have their path as their key."""

    label = "Note"
    on_delete = "{note_policy}"

    def matches(self, ctx):
        return ctx.path.rpartition("/")[2].startswith("note-")
'''

PROJECT = '''
    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("is_closed", ctx.exists("lookups/closed.txt"))

        if ctx.data().get("open") is True:
            node.label("Open")

        if ctx.parent is not None:
            node.refer("BASED_IN", ctx.parent.key, props={"how": "folder"})
'''

SWITCHES: dict[str, tuple[str, ...]] = {
    "ignore_paths": ('("lookups/**",)', '("lookups/**", "**/note-*")'),
    "nesting": (
        'ParentEdge("PARENT_OF", start="parent")',
        'ParentEdge("LIES_IN", start="child", props={"by": "folder"})',
        '"ignore"',
    ),
    "refuge_labels": ('label = "Refuge"', 'labels = ("Place", "Refuge")'),
    "refuge_policy": ("cascade", "block"),
    "region_type": ("IN_REGION", "WITHIN"),
    "seasonal": ("True", "False"),
    "track_key": ("id", "id", "code"),
    "track_policy": ("cascade", "block"),
    "track_parents": (
        '[ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]',
        "[]",
        '[ParentEdge("HAS_TRACK", start="parent", props=lambda ctx, parent: {"of": parent.key})]',
    ),
    "agency_policy": ("cascade", "block"),
    "note_policy": ("cascade", "block"),
    "project": ("", PROJECT),
}

# --- the records --------------------------------------------------------------

MARKERS = {"refuge": "refuge.yaml", "track": "track.yaml"}
BETWEEN = {
    "refuge": ("refuges", "", "refuges/north"),
    "track": ("tracks", "walks"),
    "agency": ("agencies",),
    "note": ("notes",),
    "region": ("regions",),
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
NAMES = ("name", "opened", "area", "open", "season", "tags")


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

    def lies_in(self, other: Record) -> bool:
        return self is other or (self.parent is not None and self.parent.lies_in(other))


class World:
    """The records and the manifests of a commit, and the edits that lead to
    the next one. An edit that finds nothing to change does nothing."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.number = 0
        self.records: list[Record] = []
        self.is_closed = False  # whether there is a lookups/closed.txt, which a rule asks for
        self.switches = {
            name: rng.choice(choices)
            for name, choices in SWITCHES.items()
        }

        for kind in ("region", "agency", "refuge", "track", "note") * 2 + ("refuge", "track"):
            self.add_a_record(kind)

        for _ in range(8):
            self.add_a_reference()

    def files(self) -> dict[str, str]:
        files = {
            "manifests/refuges.py": MANIFESTS.format(**self.switches),
            "manifests/reserves.py": RESERVES.format(**self.switches),
            "lookups/regions.yaml": "- not a record\n",
        }

        if self.is_closed:
            files["lookups/closed.txt"] = "closed\n"

        for record in self.records:
            if record.has_its_marker:
                text = written(record.fields, as_json=record.kind == "agency")
                files[record.main_file] = "id: [" if record.is_broken else text

            if record.part is not None:
                files[f"{record.path}/contact.yaml"] = written(record.part)

        return files

    def keys(self) -> frozenset[str]:
        return frozenset(
            self.key_of(record)
            for record in self.records
            if record.has_its_marker and not (record.kind == "note" and "note" in self.switches["ignore_paths"])
        )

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

    def next_name(self, kind: str) -> str:
        self.number += 1

        return f"{kind}-{self.number}"

    def key_of(self, record: Record) -> str:
        if record.kind == "note":
            return record.path

        return str(record.fields[self.switches["track_key"] if record.kind == "track" else "id"])

    def place(self, record: Record) -> None:
        """Put a record in the folder of another one or in none."""
        folders = [
            other
            for other in self.records
            if other.is_a_folder and not other.lies_in(record)
        ]
        is_inside = folders and record.kind != "region" and self.rng.random() < 0.6
        record.parent = self.rng.choice(folders) if is_inside else None
        record.between = self.rng.choice(BETWEEN[record.kind])

    # --- the edits ------------------------------------------------------------

    def add_a_record(self, kind: str | None = None) -> None:
        kind = kind or self.rng.choice(tuple(BETWEEN))
        name = self.next_name(kind)
        fields = {"id": name, "name": name}

        if kind == "track":
            fields |= {"code": f"code-{self.number}", "surface": "gravel"}
        elif kind == "region":
            fields["kind"] = "region"

        record = Record(kind, name, "", fields, is_a_folder=kind == "refuge" or self.rng.random() < 0.5)
        record.is_a_folder &= kind in MARKERS
        self.place(record)
        self.records.append(record)

    def set_a_value(self) -> None:
        record = self.some()
        record.fields[self.rng.choice(NAMES)] = self.rng.choice(VALUES)(self.rng)

    def drop_a_value(self) -> None:
        self.some().fields.pop(self.rng.choice(NAMES), None)

    def edit_a_key(self) -> None:
        """Give a record another id. The references follow in most cases."""
        record = self.some("refuge", "track", "agency", "region")
        old, new = record.fields["id"], self.next_name(record.kind)
        record.fields["id"] = new

        if self.rng.random() < 0.7:
            for other in self.records:
                other.fields = _renamed(other.fields, old, new)

    def swap_two_keys(self) -> None:
        one, other = self.some("refuge"), self.some("refuge")
        one.fields["id"], other.fields["id"] = other.fields["id"], one.fields["id"]

    def rename_a_folder(self) -> None:
        record = self.some()
        record.name = self.next_name(record.kind)

    def move_a_record(self) -> None:
        self.place(self.some())

    def take_or_give_a_marker(self) -> None:
        record = self.some("refuge")
        record.has_its_marker = not record.has_its_marker

    def take_or_give_a_part(self) -> None:
        record = self.some("refuge")
        record.part = {"phone": self.rng.randrange(3), "village": "Quillbrook"} if record.part is None else None

    def turn_a_file_into_a_folder(self) -> None:
        """Or a folder into a file, when nothing else lies in it."""
        record = self.some("track")
        has_others = any(
            other.parent is record
            for other in self.records
        )

        if not has_others:
            record.is_a_folder = not record.is_a_folder

    def delete_a_record(self) -> None:
        """Delete a file or a whole folder. The references go with it in most
        cases."""
        gone = self.some()
        self.records = [
            record
            for record in self.records
            if not record.lies_in(gone)
        ]

        if self.rng.random() < 0.6:
            for record in self.records:
                record.fields = _renamed(record.fields, self.key_of(gone), None)

    def add_a_reference(self) -> None:
        record, other = self.some("refuge", "track", "note"), self.some()
        fields, key = record.fields, self.key_of(other)

        if self.rng.random() < 0.3:
            fields["guide"] = other.main_file
        elif record.kind == "refuge" and other.kind == "region":
            fields["region"] = key
        elif record.kind == "refuge" and other.kind == "refuge" and self.rng.random() < 0.5:
            fields["near"] = _with(fields.get("near", ()), key)
        elif record.kind == "refuge" and other.kind == "agency":
            entry = {"agency": key, "role": self.rng.choice(["owner", "warden"]), "since": date(2019, 4, 1)}
            fields["managers"] = [*_without(fields.get("managers", ()), agency=key), entry]
        elif record.kind == "refuge":
            entry = {"type": self.rng.choice(["NEAR", "KNOWS"]), "to": key, "miles": self.rng.randrange(9)}
            fields["links"] = [*_without(fields.get("links", ()), type=entry["type"], to=key), entry]
        elif record.kind == "track" and other.kind == "track":
            fields["crosses"] = _with(fields.get("crosses", ()), key)
        elif record.kind == "track":
            fields["warden"] = key

    def edit_an_entry(self) -> None:
        """Another value for a property of a relationship."""
        for record in self.records:
            for entry in record.fields.get("managers", ()):
                entry["role"] = self.rng.choice(["owner", "warden", "ranger"])

    def drop_a_reference(self) -> None:
        name = self.rng.choice(["guide", "region", "near", "managers", "links", "crosses", "warden"])
        self.some().fields.pop(name, None)

    def edit_the_manifests(self) -> None:
        name = self.rng.choice(tuple(SWITCHES))
        self.switches[name] = self.rng.choice(SWITCHES[name])

    def change_the_key_field(self) -> None:
        """Take the keys of the tracks from another field. The references to
        them follow in most cases."""
        old, new = self.switches["track_key"], self.rng.choice(SWITCHES["track_key"])
        self.switches["track_key"] = new

        if old == new or self.rng.random() < 0.3:
            return

        keys = [
            (record.fields[old], record.fields[new])
            for record in self.records
            if record.kind == "track"
        ]

        for record in self.records:
            own = {
                name: record.fields[name]
                for name in ("id", "code")
                if name in record.fields
            }

            for old_key, new_key in keys:
                record.fields = _renamed(record.fields, old_key, new_key) | own

    def open_or_close(self) -> None:
        self.is_closed = not self.is_closed

    def break_a_file(self) -> None:
        """The next commit repairs it."""
        self.some().is_broken = True

    def repair(self) -> None:
        """Mend the broken file, and in most cases the references that have to
        find their node."""
        regions = {
            record.fields["id"]
            for record in self.records
            if record.kind == "region"
        }

        for record in self.records:
            record.is_broken = False

            if record.fields.get("region", None) not in regions and self.rng.random() < 0.9:
                record.fields.pop("region", None)


EDITS = {
    World.add_a_record: 4,
    World.set_a_value: 6,
    World.drop_a_value: 2,
    World.edit_a_key: 2,
    World.swap_two_keys: 1,
    World.rename_a_folder: 3,
    World.move_a_record: 4,
    World.take_or_give_a_marker: 3,
    World.take_or_give_a_part: 2,
    World.turn_a_file_into_a_folder: 2,
    World.delete_a_record: 3,
    World.add_a_reference: 12,
    World.edit_an_entry: 2,
    World.drop_a_reference: 2,
    World.edit_the_manifests: 3,
    World.change_the_key_field: 1,
    World.open_or_close: 1,
    World.break_a_file: 2,
}


def _renamed(value: object, old: str, new: str | None) -> object:
    """A value in which one text takes the place of another. With None, what
    holds the text goes."""
    if isinstance(value, dict):
        return {
            name: _renamed(inner, old, new)
            for name, inner in value.items()
            if new is not None or not _holds(inner, old)
        }

    if isinstance(value, list):
        return [
            _renamed(inner, old, new)
            for inner in value
            if new is not None or not _holds(inner, old)
        ]

    return new if value == old else value


def _holds(value: object, text: str) -> bool:
    """Whether a value is a text, or an entry or a list of one element with
    it."""
    if isinstance(value, dict):
        return text in value.values()

    return value == text or value == [text] or (
        isinstance(value, list) and len(value) == 1 and _holds(value[0], text)
    )


def _with(keys: list[str], key: str) -> list[str]:
    """The keys with one more, each once."""
    return list(dict.fromkeys([*keys, key]))


def _without(entries: list[dict], **fields: str) -> list[dict]:
    return [
        entry
        for entry in entries
        if any(
            entry[name] != value
            for name, value in fields.items()
        )
    ]


# --- the files ----------------------------------------------------------------


def written(fields: dict[str, object], as_json: bool = False) -> str:
    """The text of a data file. JSON has no dates, so a field with one is left
    out there."""
    if as_json:
        return json.dumps({
            name: value
            for name, value in fields.items()
            if not hasattr(value[0] if isinstance(value, list) else value, "isoformat")
        })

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
    """One commit of a history."""

    files: dict[str, str]
    edits: tuple[str, ...]  # the names of the edits that led to it
    keys: frozenset[str]  # of the nodes that its graph has


def history_of(seed: int, commits: int) -> list[Moment]:
    rng = random.Random(seed)
    world = World(rng)
    states, history = [], []

    for _ in range(commits):
        if history and rng.random() < 0.1:
            edits = ("return_to_an_earlier_commit",)
            world.records, world.switches, world.is_closed = deepcopy(rng.choice(states))
        else:
            chosen = rng.choices(tuple(EDITS), tuple(EDITS.values()), k=rng.randrange(1, 5))
            edits = tuple(
                edit.__name__
                for edit in chosen
            )
            world.repair()

            for edit in chosen:
                edit(world)

        states.append(deepcopy((world.records, world.switches, world.is_closed)))
        history.append(Moment(world.files(), edits, world.keys()))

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
