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


def test_records_with_one_main_file_are_told_apart_by_their_parts(tmp_path):
    """The manifests give them another label, so they are of another kind
    now."""
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/contact.yaml": 'phone: "5550134"\n',
        "refuges/fern/refuge.yaml": "name: Marsh\n",
        "refuges/fern/contact.yaml": 'phone: "5550199"\n',
    }
    after = {
        path.replace("marsh", "north").replace("fern", "south"): text.replace('"Refuge"', '"Reserve"')
        for path, text in before.items()
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh": "refuges/north", "refuges/fern": "refuges/south"}


def test_a_record_is_none_of_two_that_have_its_main_file_and_not_its_part(
    tmp_path,
):
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/contact.yaml": 'phone: "5550134"\n',
    }
    after = rules(refuges=PATH) | {
        "refuges/north/refuge.yaml": "name: Marsh\n",
        "refuges/south/refuge.yaml": "name: Marsh\n",
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh": None}


def test_a_record_that_moves_over_one_with_its_main_file_takes_its_place(
    tmp_path,
):
    """The path is the key. The other one had no contact."""
    main, contact = "name: Marsh\n", 'phone: "5550134"\n'
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": main,
        "refuges/marsh/contact.yaml": contact,
        "refuges/north/refuge.yaml": main,
    }
    after = rules(refuges=PATH) | {"refuges/north/refuge.yaml": main, "refuges/north/contact.yaml": contact}
    pairs = Pairs(compiled(tmp_path, before), compiled(tmp_path, after))

    assert pairs.now["refuges/marsh"].path == "refuges/north"
    assert pairs.was["refuges/north"].path == "refuges/marsh"


def test_a_record_that_loses_a_part_is_no_copy_of_it(tmp_path):
    """The manifests give both another key, so the key does not tell them
    apart."""
    marsh, contact = MARSH["refuges/marsh/refuge.yaml"], 'phone: "5550134"\n'
    before = rules() | MARSH | {"refuges/marsh/contact.yaml": contact}
    after = rules(refuges=PATH) | MARSH | {"refuges/north/refuge.yaml": marsh, "refuges/north/contact.yaml": contact}

    assert elsewhere(tmp_path, before, after) == {}


def test_the_files_of_a_record_tell_more_than_what_it_says(tmp_path):
    """One has its main file and lost the contact. The other one has the
    contact too, and another text that says the same."""
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/contact.yaml": 'phone: "5550134"\n',
    }
    after = rules(refuges=PATH) | {
        "refuges/north/refuge.yaml": "name: Marsh\n",
        "refuges/south/refuge.yaml": "# Since May\nname: Marsh\n",
        "refuges/south/contact.yaml": 'phone: "5550134"\n',
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh": "refuges/north"}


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
    ("before", "after"),
    [("loop.yaml", "loop/track.yaml"), ("loop/track.yaml", "loop.yaml"), ("loop.yaml", "loop.json")],
    ids=["a folder now", "a data file now", "JSON now"],
)
def test_an_edited_record_is_the_one_at_its_place_with_another_ending(
    tmp_path,
    before,
    after,
):
    """The path is the key, so each has another one."""
    old, new = (
        rules(tracks=PATH) | {f"tracks/{path}": f'{{"name": "Otter", "opened": {opened}}}\n'}
        for path, opened in ((before, 1987), (after, 1988))
    )
    path, other = (
        f"tracks/{each}".removesuffix("/track.yaml")
        for each in (before, after)
    )

    assert elsewhere(tmp_path, old, new) == {path: other}


def test_a_record_with_another_ending_and_nothing_in_common_is_another_one(
    tmp_path,
):
    """The first track goes. The second one is a folder, gets the number of the
    first one and is edited."""
    before = rules(tracks=PATH) | {"tracks/1.yaml": "name: Otter\n", "tracks/2/track.yaml": "name: Heron\n"}
    after = rules(tracks=PATH) | {"tracks/1/track.yaml": "name: Heron Walk\n"}

    assert elsewhere(tmp_path, before, after) == {"tracks/1.yaml": None, "tracks/2": None}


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


def test_a_new_track_at_the_place_of_one_that_moved_is_another_one(tmp_path):
    """Its refuge is the same, and its id is not."""
    before = rules() | MARSH | FERN | {"refuges/marsh/tracks/1.yaml": "id: otter\nname: Otter\n"}
    after = rules() | MARSH | FERN | {
        "refuges/marsh/tracks/1.yaml": "id: heron\nname: Heron\n",
        "refuges/fern/tracks/1.yaml": "id: otter\nname: Otter Loop\n",
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh/tracks/1.yaml": "refuges/fern/tracks/1.yaml"}


@pytest.mark.parametrize(
    "path",
    ["refuges/fern/tracks/1.yaml", "refuges/marsh/tracks/2.yaml"],
    ids=["in another refuge", "in the same one"],
)
def test_a_track_whose_id_starts_with_that_of_its_refuge_is_followed_by_it(
    tmp_path,
    path,
):
    """It is edited, and a new track takes its old file."""
    before = rules() | MARSH | FERN | {"refuges/marsh/tracks/1.yaml": "id: marsh/otter\nname: Otter\n"}
    after = rules() | MARSH | FERN | {
        "refuges/marsh/tracks/1.yaml": "id: marsh/heron\nname: Heron\n",
        path: "id: marsh/otter\nname: Otter Loop\n",
    }

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh/tracks/1.yaml": path}
    assert elsewhere(tmp_path, after, before) == {path: "refuges/marsh/tracks/1.yaml", "refuges/marsh/tracks/1.yaml": None}


def test_a_copy_of_a_record_is_not_the_record(tmp_path):
    """Two records with one key are an error of the second commit."""
    before = rules() | {"agencies/1.yaml": "id: lands\n"}

    assert elsewhere(tmp_path, before, before | {"agencies/2.yaml": "id: lands\n"}) == {}


def test_two_records_without_a_key_are_not_the_same_for_that(tmp_path):
    before = rules() | {"agencies/1.yaml": "name: Lands\n"}
    after = rules() | {"agencies/2.yaml": "name: Water\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": None}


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


def test_a_track_that_leaves_its_number_to_a_new_one_is_followed(tmp_path):
    tracks = "refuges/marsh/tracks"
    before = rules(tracks=NUMBER) | MARSH | {f"{tracks}/otter.yaml": "number: 1\nname: Otter\n"}
    after = rules(tracks=NUMBER) | MARSH | {
        f"{tracks}/heron.yaml": "number: 1\nname: Heron\n",
        f"{tracks}/otter-loop.yaml": "number: 2\nname: Otter\n",
    }

    assert elsewhere(tmp_path, before, after) == {f"{tracks}/otter.yaml": f"{tracks}/otter-loop.yaml"}


def test_a_numbered_track_that_keeps_its_part_stays_at_its_place(tmp_path):
    """It gets another number, and a new one gets the number of before. A
    third one holds that number alone too."""
    numbered = {
        "manifests/refuges.py": rules(tracks=NUMBER)["manifests/refuges.py"].replace(
            'Folder("track.yaml")', 'Folder("track.yaml", Part("contact.yaml", optional=True))'
        ),
    }
    before = numbered | MARSH | FERN | {
        "refuges/marsh/tracks/loop/track.yaml": "number: 1\n",
        "refuges/marsh/tracks/loop/contact.yaml": 'phone: "5550134"\n',
        "refuges/fern/tracks/loop.yaml": "number: 1\n",
    }
    after = before | {
        "refuges/marsh/tracks/loop/track.yaml": "number: 2\n",
        "refuges/marsh/tracks/otter.yaml": "number: 1\n",
    }

    assert elsewhere(tmp_path, before, after) == {}


@pytest.mark.parametrize(
    ("layout", "marker", "moved"),
    [
        ('any_of(File(), Folder("track.yaml"))', "track.yaml", {}),
        ('Folder("walk.yaml")', "walk.yaml", {}),
        ("File()", "track.yaml", {"refuges/marsh/tracks/otter": "refuges/marsh/tracks/otter/track.yaml"}),
    ],
    ids=["the same layout", "another marker", "a data file now"],
)
def test_a_numbered_track_at_its_place_is_the_same_under_another_layout(
    tmp_path,
    layout,
    marker,
    moved,
):
    """The first track goes, and the second one gets its number and another
    name."""
    tracks = "refuges/marsh/tracks"
    before = rules(tracks=NUMBER) | MARSH | {
        f"{tracks}/heron/track.yaml": "number: 1\nname: Heron\n",
        f"{tracks}/otter/track.yaml": "number: 2\nname: Otter\n",
    }
    other = before["manifests/refuges.py"].replace('any_of(File(), Folder("track.yaml"))', layout)
    after = MARSH | {"manifests/refuges.py": other, f"{tracks}/otter/{marker}": "number: 1\nname: Reed\n"}

    assert elsewhere(tmp_path, before, after) == {f"{tracks}/heron": None, **moved}


# --- what a record says -------------------------------------------------------


def test_a_record_with_its_own_key_is_followed_by_it_whatever_another_one_says(
    tmp_path,
):
    before = rules() | {"agencies/1.yaml": "id: lands\nname: Lands\n"}
    after = rules() | {"agencies/2.yaml": "id: lands\nname: Reed\n", "agencies/3.yaml": "id: moor\nname: Lands\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": "agencies/2.yaml"}
    assert elsewhere(tmp_path, after, before) == {"agencies/2.yaml": "agencies/1.yaml", "agencies/3.yaml": None}


def test_a_record_that_says_the_same_as_two_others_is_none_of_them(tmp_path):
    before = rules() | {"agencies/1.yaml": "id: lands\nname: Water\n"}
    after = rules() | {"agencies/2.yaml": "id: moor\nname: Water\n", "agencies/3.yaml": "id: reed\nname: Water\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": None}
    assert elsewhere(tmp_path, after, before) == {"agencies/2.yaml": None, "agencies/3.yaml": None}


def test_the_one_that_kept_its_name_is_followed_before_one_that_lost_it(
    tmp_path,
):
    """The first agency had its id as its name, and says the same as the new
    one without the name."""
    before = rules() | {
        "agencies/1.yaml": "id: lands\nname: lands\nopened: 1987\n",
        "agencies/2.yaml": "id: water\nname: moor\nopened: 1987\n",
    }
    after = rules() | {"agencies/3.yaml": "id: moor\nname: moor\nopened: 1987\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": None, "agencies/2.yaml": "agencies/3.yaml"}


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("refuges/north/refuge.yaml", "id: moor\nname: moor\nopened: 1\n"),
        ("agencies/2.yaml", "id: moor\ntitle: moor\nopened: 1\n"),
        ("agencies/2.yaml", 'id: moor\nname: moor\nopened: "1"\n'),
        ("agencies/2.yaml", "id: moor\nname: moor\nopened: 1.0\n"),
        ("agencies/2.yaml", "id: moor\nname: moor\nopened: true\n"),
    ],
    ids=["another label", "another field with the id", "a text", "a fraction", "a truth value"],
)
def test_a_record_with_another_label_or_property_says_something_else(
    tmp_path,
    path,
    text,
):
    before = rules() | {"agencies/1.yaml": "id: lands\nname: lands\nopened: 1\n"}

    assert elsewhere(tmp_path, before, rules() | {path: text}) == {"agencies/1.yaml": None}


def test_a_record_that_gets_another_id_in_another_refuge_says_the_same(
    tmp_path,
):
    """Its relationship with the refuge is none of its own references."""
    before = rules() | MARSH | FERN | {"refuges/marsh/tracks/1.yaml": "id: otter\nname: Otter\n"}
    after = rules() | MARSH | FERN | {"refuges/fern/tracks/2.yaml": "id: heron\nname: Otter\n"}

    assert elsewhere(tmp_path, before, after) == {"refuges/marsh/tracks/1.yaml": "refuges/fern/tracks/2.yaml"}


WITH_LINKS = {
    "manifests/refuges.py": f"""{RULES.format(refuges=ID, tracks=ID)}
    edges = [
        EdgeRule("links", type_from="type", key_from="to", on_missing="defer"),
        EdgeRule("sources", type_from="type", key_from="to", on_missing="defer", incoming=True),
    ]
""",
}


@pytest.mark.parametrize(
    ("links", "is_found"),
    [
        ("links: [{type: NEAR, to: water}]", True),
        ("links: [{type: NEAR, to: fern}]", False),
        ("links: [{type: SUPPLIES, to: water}]", False),
        ("sources: [{type: NEAR, to: water}]", False),
    ],
    ids=["the same one", "to another record", "of another type", "in the other direction"],
)
def test_a_record_that_says_no_more_than_a_reference_is_told_by_it(
    tmp_path,
    links,
    is_found,
):
    """The entries of a list are no properties."""
    before = WITH_LINKS | {"agencies/1.yaml": "id: lands\nlinks: [{type: NEAR, to: water}]\n"}
    after = WITH_LINKS | {"agencies/2.yaml": f"id: moor\n{links}\n"}

    assert elsewhere(tmp_path, before, after) == {"agencies/1.yaml": "agencies/2.yaml" if is_found else None}


def test_a_reference_of_a_record_to_itself_changes_with_its_key(tmp_path):
    before, after = (
        WITH_LINKS | {f"agencies/{key}.yaml": f"id: {key}\nname: Water\nlinks: [{{type: NEAR, to: {key}}}]\n"}
        for key in ("lands", "moor")
    )

    assert elsewhere(tmp_path, before, after) == {"agencies/lands.yaml": "agencies/moor.yaml"}


@pytest.mark.parametrize(
    ("first", "second", "found"),
    [
        ("guide: agencies/9.yaml\n", "name: Lands\n", {}),
        ("author: agencies/9.yaml\n", "", {"agencies/1.yaml": "agencies/2.yaml"}),
    ],
    ids=["the same one", "one of another type"],
)
def test_a_reference_by_path_counts_beside_the_property_that_holds_it(
    tmp_path,
    first,
    second,
    found,
):
    """One agency has the old place, and the other one the old id."""
    before = rules() | {"agencies/1.yaml": "id: lands\nname: Lands\nguide: agencies/9.yaml\n"}
    after = rules() | {"agencies/1.yaml": f"id: moor\n{first}", "agencies/2.yaml": f"id: lands\n{second}"}

    assert elsewhere(tmp_path, before, after) == found


@pytest.mark.parametrize("identity", [ID, PATH], ids=["by an id", "by the path"])
@pytest.mark.parametrize(
    ("folder", "other", "holds"),
    [
        ("refuges/marsh", "refuges/north", ""),
        ("refuges/marsh", "refuges/north", "/refuge.yaml"),
    ],
    ids=["of its folder", "of its file"],
)
def test_the_path_that_a_record_holds_of_itself_tells_no_record(
    tmp_path,
    identity,
    folder,
    other,
    holds,
):
    """The record moves, and both the path and the id change."""
    before, after = (
        rules(refuges=identity) | {f"{path}/refuge.yaml": f"id: {path[-5:]}\nfile: {path}{holds}\nname: Marsh\n"}
        for path in (folder, other)
    )

    assert elsewhere(tmp_path, before, after) == {folder: other}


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


def test_an_edited_record_tells_the_new_name_of_its_folder_by_its_key(
    tmp_path,
):
    """The path is the key of the refuge, which is edited too."""
    before = rules(refuges=PATH) | {
        "refuges/marsh/refuge.yaml": "name: Marsh\n",
        "refuges/marsh/tracks/1.yaml": "id: otter\nname: Otter\n",
    }
    after = rules(refuges=PATH) | {
        "refuges/north/refuge.yaml": "name: North\n",
        "refuges/north/tracks/1.yaml": "id: otter\nname: Otter Loop\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "refuges/marsh": "refuges/north",
        "refuges/marsh/tracks/1.yaml": "refuges/north/tracks/1.yaml",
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


def test_the_data_files_of_a_folder_with_another_name_can_become_folders(
    tmp_path,
):
    before = rules(tracks=PATH) | {
        "tracks/north/1.yaml": "name: Otter\n",
        "tracks/north/2.yaml": "name: Heron\nsurface: gravel\n",
    }
    after = rules(tracks=PATH) | {
        "tracks/south/1/track.yaml": "name: Otter\n",
        "tracks/south/2/track.yaml": "name: Heron Walk\nsurface: gravel\n",
    }

    assert elsewhere(tmp_path, before, after) == {
        "tracks/north/1.yaml": "tracks/south/1",
        "tracks/north/2.yaml": "tracks/south/2",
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


@pytest.mark.parametrize(
    ("folder", "other"),
    [("north/tracks", "coast/tracks"), ("tracks", "north/tracks")],
    ids=["in another folder", "in a folder with one name more"],
)
def test_a_data_file_that_becomes_a_folder_is_no_equal_one_elsewhere(
    tmp_path,
    folder,
    other,
):
    text = "surface: gravel\n"
    before = rules(tracks=PATH) | {f"{folder}/loop.yaml": text, "tracks/otter.yaml": "surface: sand\n"}
    after = rules(tracks=PATH) | {f"{folder}/loop/track.yaml": text, f"{other}/loop.yaml": text}

    assert elsewhere(tmp_path, before, after) == {f"{folder}/loop.yaml": f"{folder}/loop", "tracks/otter.yaml": None}


@pytest.mark.parametrize(
    ("refuges", "found"),
    [
        ({"refuges/north": "id: marsh\nname: Marsh\n"}, "refuges/north"),
        ({"refuges/north": "id: marsh\nname: North\n", "refuges/marsh": "id: reed\nname: Reed\n"}, "refuges/north"),
        ({"refuges/marsh": "id: reed\nname: Reed\n"}, "refuges/marsh"),
        ({"refuges/marsh": "id: reed\nname: Marsh\narea: 12\n", "refuges/fern": "id: marsh\n"}, "refuges/marsh"),
    ],
    ids=[
        "moved",
        "moved and edited, with another one at its place",
        "another id and another name",
        "another id, and a new one with the old id",
    ],
)
def test_of_several_equal_records_the_one_in_the_same_record_is_found(
    tmp_path,
    refuges,
    found,
):
    """The track gets another name in its refuge. A new one in another refuge
    has its files and its old name."""
    text = "surface: gravel\n"
    before = rules(tracks=PATH) | MARSH | {"refuges/marsh/tracks/loop.yaml": text}
    after = rules(tracks=PATH) | FERN | {
        "refuges/fern/tracks/loop.yaml": text,
        f"{found}/tracks/otter.yaml": text,
        **{
            f"{folder}/refuge.yaml": refuge
            for folder, refuge in refuges.items()
        },
    }

    assert elsewhere(tmp_path, before, after)["refuges/marsh/tracks/loop.yaml"] == f"{found}/tracks/otter.yaml"


def test_of_several_equal_records_one_in_no_record_stays_in_none(tmp_path):
    text = "surface: gravel\n"
    before = rules(tracks=PATH) | FERN | {"tracks/loop.yaml": text}
    after = rules(tracks=PATH) | FERN | {"refuges/fern/tracks/loop.yaml": text, "tracks/otter.yaml": text}

    assert elsewhere(tmp_path, before, after) == {"tracks/loop.yaml": "tracks/otter.yaml"}


def test_a_record_whose_refuge_is_gone_is_the_equal_one_with_its_name(
    tmp_path,
):
    """Another refuge has the folder now. The other two tracks lie in that one
    and in no refuge."""
    text = "surface: gravel\n"
    before = rules(tracks=PATH) | MARSH | FERN | {"refuges/marsh/tracks/loop.yaml": text}
    after = rules(tracks=PATH) | {
        "refuges/marsh/refuge.yaml": FERN["refuges/fern/refuge.yaml"],
        "refuges/marsh/tracks/otter.yaml": text,
        "refuges/reed/refuge.yaml": "id: reed\n",
        "refuges/reed/tracks/loop.yaml": text,
        "tracks/otter.yaml": text,
    }

    assert elsewhere(tmp_path, before, after)["refuges/marsh/tracks/loop.yaml"] == "refuges/reed/tracks/loop.yaml"


def test_equal_records_that_are_renamed_keep_their_order(tmp_path):
    before, after = (
        rules(tracks=PATH) | {
            f"tracks/{name}.yaml": "surface: gravel\n"
            for name in names
        }
        for names in ("12", "34")
    )

    assert elsewhere(tmp_path, before, after) == {
        "tracks/1.yaml": "tracks/3.yaml",
        "tracks/2.yaml": "tracks/4.yaml",
    }


def test_equal_folders_with_a_dot_in_their_names_are_told_apart(tmp_path):
    before = rules(refuges=PATH) | {
        f"refuges/marsh.{number}/refuge.yaml": "name: Marsh\n"
        for number in (1, 2)
    }
    after = rules(refuges=PATH) | {"refuges/north/marsh.2/refuge.yaml": "name: Marsh\n"}

    assert elsewhere(tmp_path, before, after) == {
        "refuges/marsh.1": None,
        "refuges/marsh.2": "refuges/north/marsh.2",
    }


def test_equal_records_whose_marker_gets_another_name_are_followed(tmp_path):
    """The new name comes before that of the contact."""
    before, after = (
        {
            "manifests/refuges.py": rules(refuges=PATH)["manifests/refuges.py"].replace("refuge.yaml", marker),
            **{
                f"{folder}/{name}/{file}": text
                for name in ("fern", "marsh")
                for file, text in {marker: "name: Marsh\n", "contact.yaml": 'phone: "5550134"\n'}.items()
            },
        }
        for folder, marker in (("refuges", "refuge.yaml"), ("refuges/north", "area.yaml"))
    )

    assert elsewhere(tmp_path, before, after) == {
        "refuges/fern": "refuges/north/fern",
        "refuges/marsh": "refuges/north/marsh",
    }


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
