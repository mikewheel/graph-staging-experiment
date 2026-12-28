"""Which record of one commit is which of another, when records move, get other
keys and are edited in one commit. `test_step.py` covers what a plan says of
them."""

from __future__ import annotations

from pathlib import Path

import pytest

from graphstage.pairs import Pairs
from tests.support.commits import Files, compiled, without

pytestmark = pytest.mark.compiler

ID, NUMBER, PATH = 'FieldIdentity("id")', 'FieldIdentity("number", within_parent=True)', "PathIdentity()"
RULES = '''
class Refuges(NodeManifest):
    label = "Refuge"
    identity = {refuges}
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))


class Tracks(NodeManifest):
    label = "Track"
    identity = {tracks}
    layout = any_of(File(), Folder("track.yaml"))

    def matches(self, ctx):
        return "tracks/" in ctx.path and "signs/" not in ctx.path


class Signs(NodeManifest):
    label = "Sign"
    identity = FieldIdentity("number", within_parent=True)

    def matches(self, ctx):
        return "signs/" in ctx.path


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
'''
MARSH: Files = {"refuges/marsh/refuge.yaml": "id: marsh\nname: Marsh\n"}
FERN: Files = {"refuges/fern/refuge.yaml": "id: fern\nname: Fern\n"}


def rules(refuges: str = ID, tracks: str = ID) -> Files:
    return {"manifests/refuges.py": RULES.format(refuges=refuges, tracks=tracks)}


def elsewhere(
    folder: Path,
    before: Files,
    after: Files,
) -> dict[str, str | None]:
    """The path that each record of the first commit has in the second one, or
    None when it is gone. Those at their old paths are left out."""
    old, new = (
        compiled(folder, files)
        for files in (before, after)
    )
    now = {
        path: source.path
        for path, source in Pairs(old, new).now.items()
    }

    return {
        path: now.get(path)
        for path in old.sources
        if now.get(path) != path
    }


# --- records with other files than before -------------------------------------


def test_a_record_that_moves_and_gets_one_more_file_is_found(tmp_path):
    """Its main file is the same. The record in it moves with it."""
    track = "id: track-otter\n"
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/tracks/otter.yaml": track,
    }
    after = rules(refuges=PATH) | {
        "refuges/north/refuge.yaml": "name: Marsh\n",
        "refuges/north/contact.yaml": 'phone: "5550134"\n',
        "refuges/north/tracks/otter.yaml": track,
    }
    moved = {
        "refuges/marsh": "refuges/north",
        "refuges/marsh/tracks/otter.yaml": "refuges/north/tracks/otter.yaml",
    }

    assert elsewhere(tmp_path, before, after) == moved
    assert elsewhere(tmp_path, after, before) == {new: old for old, new in moved.items()}


@pytest.mark.parametrize(
    ("north", "others", "is_found"),
    [
        ({"contact.yaml": 'phone: "5550134"\n'}, {}, True),
        ({"contact.yaml": 'phone: "5550199"\n'}, {}, False),
        ({}, {}, True),
        ({}, {"refuges/fern/refuge.yaml": "name: Marsh\n"}, False),
    ],
    ids=["the same files", "an edited part", "a part less", "a part less, and another one with this main file"],
)
def test_the_main_file_alone_tells_a_record_when_no_other_one_has_it(
    tmp_path,
    north,
    others,
    is_found,
):
    """The key is the path of the folder, so nothing but the files is left to
    tell it by."""
    before, after = (
        rules(refuges=PATH) | others | {
            f"{folder}/{name}": text
            for name, text in {"refuge.yaml": "name: Marsh\n", **parts}.items()
        }
        for folder, parts in (("refuges/marsh", {"contact.yaml": 'phone: "5550134"\n'}), ("refuges/north", north))
    )

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh": "refuges/north" if is_found else None}


# --- the key or the place -----------------------------------------------------


def test_a_record_with_its_own_key_is_the_same_at_the_place_of_another_one(
    tmp_path,
):
    """The first agency goes. The second one moves to its file and is edited,
    so that it says nothing of the same as either of them did."""
    before = rules() | {
        "agencies/1.yaml": "id: agency-lands\nname: Lands\n",
        "agencies/2.yaml": "id: agency-water\nname: Water\n",
    }
    after = rules() | {"agencies/1.yaml": "id: agency-water\nname: Water Trust\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": None, "agencies/2.yaml": "agencies/1.yaml"}


def test_a_new_record_at_the_place_of_one_that_moved_is_another_one(tmp_path):
    before = rules() | MARSH
    after = rules() | {
        "refuges/marsh/refuge.yaml": "id: reed\nname: Reed\n",
        "refuges/north/refuge.yaml": "id: marsh\nname: Marsh North\n",
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh": "refuges/north"}


def test_a_record_at_its_place_with_the_key_of_another_one_is_the_one_that_it_says_more_of(
    tmp_path,
):
    before = rules() | {
        "agencies/1.yaml": "id: agency-lands\nname: Lands\n",
        "agencies/2.yaml": "id: agency-water\nname: Water\n",
    }
    after = rules() | {"agencies/1.yaml": "id: agency-water\nname: Lands\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/2.yaml": None}


@pytest.mark.parametrize(
    ("after", "gone"),
    [
        ({"1.yaml": "id: water\nname: lands\n", "2.yaml": "id: lands\nname: water\n"}, {}),
        ({"1.yaml": "id: moor\nname: lands\n", "3.yaml": "id: lands\nname: reed\n"}, {"agencies/2.yaml": None}),
    ],
    ids=["two exchange their ids", "a new one has the old id"],
)
def test_a_name_that_was_the_id_tells_which_record_it_is(
    tmp_path,
    after,
    gone,
):
    before = {"1.yaml": "id: lands\nname: lands\n", "2.yaml": "id: water\nname: water\n"}
    old, new = (
        rules() | {
            f"agencies/{name}": text
            for name, text in files.items()
        }
        for files in (before, after)
    )

    assert elsewhere(tmp_path, old, new) == gone


@pytest.mark.parametrize("heron", ["Heron", "Heron Loop"], ids=["one is edited", "both are edited"])
def test_two_records_that_exchange_their_numbers_stay_at_their_places(
    tmp_path,
    heron,
):
    """A number within a refuge is a place that one track leaves to another."""
    tracks = "refuges/marsh/tracks"
    before = rules(tracks=NUMBER) | MARSH | {
        f"{tracks}/otter.yaml": "number: 1\nname: Otter\n",
        f"{tracks}/heron.yaml": "number: 2\nname: Heron\n",
    }
    after = rules(tracks=NUMBER) | MARSH | {
        f"{tracks}/otter.yaml": "number: 2\nname: Otter Loop\n",
        f"{tracks}/heron.yaml": f"number: 1\nname: {heron}\n",
    }

    assert elsewhere(tmp_path, before, after) == {}


def test_a_numbered_record_goes_with_the_record_around_it(tmp_path):
    """The first refuge goes, and the second one takes its folder. Its track
    has the number of the one that was there, and is edited."""
    before = rules(tracks=NUMBER) | MARSH | FERN | {
        "refuges/marsh/tracks/1.yaml": "number: 1\nname: Otter\n",
        "refuges/fern/tracks/1.yaml": "number: 1\nname: Heron\n",
    }
    after = rules(tracks=NUMBER) | {
        "refuges/marsh/refuge.yaml": FERN["refuges/fern/refuge.yaml"],
        "refuges/marsh/tracks/1.yaml": "number: 1\nname: Heron Loop\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/fern": "refuges/marsh",
        "refuges/fern/tracks/1.yaml": "refuges/marsh/tracks/1.yaml",
        "refuges/marsh": None,
        "refuges/marsh/tracks/1.yaml": None,
    }


@pytest.mark.parametrize("tracks", [NUMBER, PATH], ids=["the number is the key", "the path is the key"])
def test_the_records_of_a_numbered_list_move_up(tmp_path, tracks):
    """The first track goes. The files are named for the numbers, so the last
    one takes over a file and a key that another track had."""
    before, after = (
        rules(tracks=tracks) | MARSH | {
            f"refuges/marsh/tracks/{number}.yaml": f"number: {number}\nname: {name}\n"
            for number, name in enumerate(names, 1)
        }
        for names in (("Otter", "Heron", "Reed"), ("Heron", "Reed"))
    )

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh/tracks/3.yaml": "refuges/marsh/tracks/2.yaml"}


def test_the_number_that_a_file_is_named_for_tells_no_record(tmp_path):
    """Two tracks say the same apart from their ids and their numbers. The
    first one goes, and the second one gets its number and its file."""
    before = rules() | MARSH | {
        "refuges/marsh/tracks/1.yaml": "id: track-otter\nposition: 1\nsurface: gravel\n",
        "refuges/marsh/tracks/2.yaml": "id: track-heron\nposition: 2\nsurface: gravel\n",
    }
    after = rules() | MARSH | {
        "refuges/marsh/tracks/1.yaml": "id: track-heron\nposition: 1\nsurface: gravel\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/marsh/tracks/1.yaml": None,
        "refuges/marsh/tracks/2.yaml": "refuges/marsh/tracks/1.yaml",
    }


# --- folders with other names -------------------------------------------------


@pytest.mark.parametrize("edited", ["refuge.yaml", "tracks/2.yaml"], ids=["the refuge", "a track"])
@pytest.mark.parametrize(
    ("folder", "other"),
    [
        ("refuges", "reserves"),
        ("refuges", "land/refuges"),
        ("refuges/marsh", "refuges/north"),
        ("refuges/marsh", "reserves/north"),
    ],
    ids=["around the refuge", "one folder more", "of the refuge", "both"],
)
def test_an_edited_record_goes_with_a_folder_that_gets_another_name(
    tmp_path,
    folder,
    other,
    edited,
):
    """The paths are the keys. The records that nobody edited tell the new
    name."""
    refuge = {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/tracks/1.yaml": "name: Otter\n",
        "refuges/marsh/tracks/2.yaml": "name: Heron\n",
    }
    moved = {
        path.replace(folder, other, 1): "name: Reed\n" if path.endswith(edited) else text
        for path, text in refuge.items()
    }
    both = rules(refuges=PATH, tracks=PATH)

    assert elsewhere(tmp_path, both | refuge, both | moved) == {
        path: path.replace(folder, other, 1)
        for path in ("refuges/marsh", "refuges/marsh/tracks/1.yaml", "refuges/marsh/tracks/2.yaml")
    }


@pytest.mark.parametrize("folder", ["north", "south"], ids=["the old one is still there", "the new one was there"])
def test_a_folder_that_some_records_left_has_no_other_name(tmp_path, folder):
    """The first track moves, and the second one is another one."""
    both = rules(tracks=PATH) | {f"tracks/{folder}/3.yaml": "name: Fern\n"}
    before = {"tracks/north/1.yaml": "name: Otter\n", "tracks/north/2.yaml": "name: Heron\n"}
    after = {"tracks/south/1.yaml": "name: Otter\n", "tracks/south/2.yaml": "name: Reed\n"}

    assert elsewhere(tmp_path, both | before, both | after) == {
        "tracks/north/1.yaml": "tracks/south/1.yaml",
        "tracks/north/2.yaml": None,
    }


def test_an_edited_record_goes_with_the_one_around_it_to_the_folder_of_another_one(
    tmp_path,
):
    """Two refuges exchange their folders, and one of them has a track."""
    before = rules(tracks=PATH) | MARSH | FERN | {"refuges/marsh/tracks/1.yaml": "name: Otter\n"}
    after = rules(tracks=PATH) | {
        "refuges/marsh/refuge.yaml": FERN["refuges/fern/refuge.yaml"],
        "refuges/fern/refuge.yaml": MARSH["refuges/marsh/refuge.yaml"],
        "refuges/fern/tracks/1.yaml": "name: Otter Loop\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/marsh": "refuges/fern",
        "refuges/marsh/tracks/1.yaml": "refuges/fern/tracks/1.yaml",
        "refuges/fern": "refuges/marsh",
    }


# --- records with equal files -------------------------------------------------


@pytest.mark.parametrize("backwards", [False, True], ids=["folders now", "data files now"])
def test_equal_data_files_that_become_folders_are_told_apart_by_their_names(
    tmp_path,
    backwards,
):
    text = "surface: gravel\n"
    files, folders = (
        rules(tracks=PATH) | {
            f"tracks/{name}{end}": text
            for name in ("heron", "heron-north")
        }
        for end in (".yaml", "/track.yaml")
    )
    paths = {
        f"tracks/{name}.yaml": f"tracks/{name}"
        for name in ("heron", "heron-north")
    }

    if backwards:
        assert elsewhere(tmp_path, folders, files) == {new: old for old, new in paths.items()}
    else:
        assert elsewhere(tmp_path, files, folders) == paths


def test_equal_records_with_one_key_are_told_apart_by_their_paths(tmp_path):
    """A key that two records have is an error. One of them is edited, one is
    gone and one moves."""
    lands = "id: lands\nname: Lands\n"
    before = rules() | {
        f"agencies/{name}.yaml": lands
        for name in ("1", "2", "3", "4")
    }
    after = without(before, "agencies/3", "agencies/4") | {
        "agencies/2.yaml": "id: lands\nname: Water\n",
        "agencies/north/4.yaml": lands,
    }

    assert elsewhere(tmp_path, before, after) == {
        "agencies/3.yaml": None,
        "agencies/4.yaml": "agencies/north/4.yaml",
    }


def test_a_record_that_comes_to_the_place_of_an_equal_one_is_found(tmp_path):
    """Two refuges change places, and one gets another id. Each has a track
    that holds its number alone."""
    tracks = {
        "refuges/marsh/tracks/1.yaml": "number: 1\n",
        "refuges/fern/tracks/1.yaml": "number: 1\n",
    }
    before = rules(tracks=NUMBER) | tracks | MARSH | FERN
    after = rules(tracks=NUMBER) | tracks | {
        "refuges/marsh/refuge.yaml": FERN["refuges/fern/refuge.yaml"],
        "refuges/fern/refuge.yaml": "id: reed\nname: Marsh\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/fern": "refuges/marsh",
        "refuges/fern/tracks/1.yaml": "refuges/marsh/tracks/1.yaml",
        "refuges/marsh": "refuges/fern",
        "refuges/marsh/tracks/1.yaml": "refuges/fern/tracks/1.yaml",
    }


def test_a_record_is_not_told_to_be_one_of_another_kind_with_equal_files(
    tmp_path,
):
    """A track with a sign in it moves to another refuge, where it gets another
    number. The sign keeps the number that the track had."""
    before = rules(tracks=NUMBER) | MARSH | FERN | {
        "refuges/marsh/tracks/loop/track.yaml": "number: 1\n",
        "refuges/marsh/tracks/loop/signs/gate.yaml": "number: 1\n",
    }
    after = rules(tracks=NUMBER) | MARSH | FERN | {
        "refuges/fern/tracks/loop/track.yaml": "number: 2\n",
        "refuges/fern/tracks/loop/signs/gate.yaml": "number: 1\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/marsh/tracks/loop": None,
        "refuges/marsh/tracks/loop/signs/gate.yaml": "refuges/fern/tracks/loop/signs/gate.yaml",
    }


def test_no_two_records_are_told_to_be_one(tmp_path):
    """The agency says the same as the new one apart from its id. The track in
    the refuge has the files of the new one, and is of another kind."""
    north = "id: north\nname: Water\n"
    before = rules(tracks=PATH) | MARSH | {
        "agencies/lands.yaml": "id: lands\nname: Water\n",
        "refuges/marsh/tracks/1.yaml": north,
    }
    after = without(before, "agencies/", "refuges/marsh/tracks/") | {"agencies/north.yaml": north}

    assert elsewhere(tmp_path, before, after) == {
        "agencies/lands.yaml": "agencies/north.yaml",
        "refuges/marsh/tracks/1.yaml": None,
    }
