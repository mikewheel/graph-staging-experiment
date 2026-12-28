"""How a message quotes a value, and which known name it calls close."""

from datetime import date, datetime, time

import pytest

from graphstage.text import near, renamed, shown

pytestmark = pytest.mark.compiler

KEYS = {"agency", "reserve", "pond", "refuge", "region", "track", "walk"}


def test_a_set_is_quoted_in_sorted_order():
    """Python orders the elements of a set by hashes that change from one
    process to the next, and one commit has to give one message."""
    assert shown(KEYS) == "{'agency', 'pond', 'refuge', 'region', 'reserve', 'track', 'walk'}"
    assert shown(frozenset(KEYS)) == f"frozenset({shown(KEYS)})"
    assert shown({3, "reserve", 2.5, None}) == "{'reserve', 2.5, 3, None}"


def test_a_set_inside_another_value_is_quoted_in_sorted_order():
    assert shown([KEYS]) == f"[{shown(KEYS)}]"
    assert shown((KEYS,)) == f"({shown(KEYS)},)"
    assert shown({"near": KEYS}) == f"{{'near': {shown(KEYS)}}}"


@pytest.mark.parametrize(
    "value",
    [[], (), {}, set(), frozenset(), (1,), (1, "a"), [1, [2]], {"a": {"b": 1}}, {1: (None,)}, "text", 2.0],
)
def test_any_other_value_is_quoted_as_python_writes_it(value):
    assert shown(value) == repr(value)


def test_a_date_and_a_time_are_quoted_as_a_data_file_writes_them():
    assert shown(date(1987, 5, 2)) == "1987-05-02"
    assert shown([datetime(1987, 5, 2, 9, 30), time(17)]) == "[1987-05-02T09:30:00, 17:00:00]"


def test_a_value_that_cannot_be_printed_is_quoted_by_its_type():
    class Lazy:
        def __repr__(self):
            raise RuntimeError("not loaded")

    assert shown(Lazy()) == "<Lazy object>"
    assert shown([Lazy()]) == "<list object>"
    assert shown(10**5000).startswith("<an integer of 16610 bits>")


@pytest.mark.parametrize(
    ("name", "known", "close"),
    [
        ("quilbrook", ["otterbank", "quillbrook"], "quillbrook"),
        ("Open_Hours", ["openhours"], "openhours"),
        ("track-12", ["track-13", "track-1", "track-2"], None),
        ("trakc-12", ["track-13", "track-12"], "track-12"),
        ("refuge-marsh/7", ["refuge-marsh/1", "refuge-marsh"], None),
        ("track-12", ["track-12"], None),
    ],
)
def test_a_name_is_close_to_one_with_the_same_digits(name, known, close):
    """Two numbered records are no misspelling of one another."""
    assert near(name, known) == close


@pytest.mark.parametrize(
    "changes",
    [
        [("refuges/marsh", "refuges/fen"), ("refuges/marsh/tracks/otter.yaml", "refuges/fen/tracks/otter.yaml")],
        [("refuges/marsh", "refuges/marsh-north"), ("refuges/marsh/otter.yaml", "refuges/marsh-north/otter.yaml")],
        [("refuges/marsh", "refuges/marshy"), ("refuges/marsh/otter.yaml", "refuges/marshy/otter.yaml")],
        [("refuges/marsh", "refuges/old-marsh"), ("refuges/marsh/otter.yaml", "refuges/old-marsh/otter.yaml")],
        [("marsh", "refuges/marsh"), ("marsh/otter.yaml", "refuges/marsh/otter.yaml")],
        [("agency-fern", "org-fern"), ("agency-tamberly", "org-tamberly")],
        [("fern", "agency-fern"), ("tamberly", "agency-tamberly")],
        [("agency-fern", "fern"), ("agency-tamberly", "tamberly")],
        [("people/ana", "people/ana.yaml"), ("people/bram", "people/bram.yaml")],
        [("tracks/otter.yaml", "tracks/otter"), ("tracks/heron.yaml", "tracks/heron")],
    ],
)
def test_the_changes_of_one_kind_have_one_description(changes):
    assert len({renamed(*change) for change in changes}) == 1


@pytest.mark.parametrize(
    "changes",
    [
        [("region-otte", "region-otter"), ("region-harbo", "region-harbor")],
        [("region-dune", "region-tune"), ("region-dale", "region-tale")],
        [("refuges/marsh", "refuges/fen"), ("refuges/moor", "refuges/fen")],
        [("tracks/heron.yaml", "tracks/reed.yaml"), ("tracks/otter.yaml", "tracks/dune.yaml")],
    ],
)
def test_two_changes_have_two_descriptions(changes):
    assert len({renamed(*change) for change in changes}) == 2
