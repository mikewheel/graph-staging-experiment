"""Property values: what the graph can hold, what counts as the same value, and
the forms a value takes in a plan file and in the database's driver."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from enum import IntEnum
from typing import NamedTuple
from zoneinfo import ZoneInfo

import pytest

from graphstage.values import (
    Unreadable,
    clean,
    same_props,
    same_value,
    type_name,
    value_from_driver,
    value_from_json,
    value_problem,
    value_to_json,
)

NINE = datetime(2026, 11, 2, 9)
SUMMER = timezone(timedelta(hours=2))

# One or two values of each type that a property can hold, by the name of the type.
STORABLE = [
    ("text", "Quillbrook Preserve"),
    ("text", ""),
    ("text", "caf\u00e9 \U0001f9a6"),
    ("truth value", True),
    ("truth value", False),
    ("whole number", 0),
    ("whole number", 2**63 - 1),
    ("whole number", -(2**63)),
    ("fraction", 2.4),
    ("fraction", 1e300),
    ("date", date(1987, 5, 2)),
    ("local datetime", NINE),
    ("local datetime", datetime(2026, 11, 2, 9, 0, 0, 120)),
    ("datetime", NINE.replace(tzinfo=timezone.utc)),
    ("datetime", NINE.replace(tzinfo=SUMMER)),
    ("datetime", NINE.replace(tzinfo=timezone(-timedelta(hours=18)))),
    ("time", time(9, 30)),
    ("time", time(9, 30, 0, 5)),
]
VALUES = [
    value
    for _, value in STORABLE
]


# --- what a property can hold -------------------------------------------------


@pytest.mark.parametrize(("name", "value"), STORABLE)
def test_a_value_of_each_type_can_be_stored_alone_and_in_a_list(name, value):
    assert type_name(value) == name
    assert value_problem(value) is None
    assert value_problem([value, value]) is None


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (None, "has no value; leave the field out"),
        ({"street": "4 Pennywhistle Lane"}, "is a mapping, and a property holds one value or a list of values"),
        ({}, "is an empty mapping; leave the field out"),
        (b"otter", "a value of the type bytes that no property holds"),
        (timedelta(days=1), "a value of the type timedelta that no property holds"),
        ("half \ud83e", "half of a surrogate pair"),
        (2**63, "a whole number outside 64 bits"),
        (-(2**63) - 1, "a whole number outside 64 bits"),
        pytest.param(10**5000, "a whole number outside 64 bits", id="more digits than Python prints"),
        (float("nan"), "no finite number"),
        (float("-inf"), "no finite number"),
        (time(9, 30, tzinfo=timezone.utc), "a time with a zone"),
        (NINE.replace(tzinfo=timezone(timedelta(hours=18, minutes=1))), "at most 18 hours"),
        (NINE.replace(tzinfo=timezone(-timedelta(hours=18, minutes=1))), "is 2026-11-02T09:00:00-18:01; its offset"),
        (NINE.replace(tzinfo=timezone(timedelta(seconds=30))), "whole minutes"),
        (datetime(1, 1, 1, tzinfo=SUMMER), "is 0001-01-01T00:00:00+02:00, which lies outside the years 1 to 9999 in UTC"),
        (datetime(9999, 12, 31, 23, tzinfo=timezone(-timedelta(hours=1))), "outside the years 1 to 9999 in UTC"),
    ],
)
def test_a_value_that_no_property_holds_is_refused_with_the_reason(
    value,
    said,
):
    assert said in value_problem(value)
    assert said in value_problem(clean(value))


def test_a_number_of_an_enumeration_is_a_whole_number():
    class Level(IntEnum):
        HIGH = 3
        BEYOND = 2**64

    assert value_problem(Level.HIGH) is None
    assert type(clean(Level.HIGH)) is int
    assert "outside 64 bits" in value_problem(Level.BEYOND)


def test_a_tuple_of_a_class_of_its_own_is_no_list():
    """A point and a duration of the database's driver are such tuples, and a
    list of their numbers would lose what they are."""

    class Place(NamedTuple):
        x: float
        y: float

    assert value_problem((1.0, 2.0)) is None
    assert "a value of the type Place that no property holds" in value_problem(Place(1.0, 2.0))
    assert "a value of the type Place that no property holds" in value_problem([Place(1.0, 2.0)])
    assert type(clean(Place(1.0, 2.0))) is Place


def test_a_datetime_in_a_named_zone_is_refused_with_the_advice_to_give_an_offset():
    """Its offset comes from the time zone database of the machine, so one
    commit could give two values on two machines."""
    zoned = NINE.replace(tzinfo=ZoneInfo("UTC"))

    assert "give a fixed offset, such as timezone.utc" in value_problem(zoned)
    assert "give a fixed offset, such as timezone.utc" in value_problem(clean(zoned))


@pytest.mark.parametrize(
    ("values", "said"),
    [
        ([], "is an empty list; leave the field out"),
        ([[1], [2]], "is a list that holds a list"),
        ([{"agency": "agency-tamberly-lands"}], "is a list that holds a mapping"),
        (["otter", None], "is a list that holds an empty value"),
        (["otter", 2**63], "is a list with a value that is 9223372036854775808"),
        (["otter", 7], "is a list of several types (text, whole number); put quotes around each"),
        ([True, 1], "is a list of several types (truth value, whole number); write each as a value of one"),
        ([date(2026, 11, 2), NINE], "is a list of several types (date, local datetime)"),
        ([NINE, NINE.replace(tzinfo=SUMMER)], "is a list of several types (datetime, local datetime)"),
    ],
)
def test_a_list_holds_values_of_one_type(values, said):
    assert said in value_problem(values)
    assert said in value_problem(clean(values))


def test_a_list_inside_a_list_is_called_a_list_whatever_its_class():
    class Entries(list):
        """A kind of list, as the document that a manifest reads holds it."""

    assert value_problem([Entries([1])]) == "is a list that holds a list"
    assert value_problem(Entries([1, 2])) is None


def test_a_list_of_fractions_and_whole_numbers_is_told_how_to_become_one_type():
    assert "write the whole numbers with a decimal point, such as 2.0" in value_problem([2, 2.5])
    assert "decimal point" not in value_problem([2, "two"])


# --- the stored form ----------------------------------------------------------


def test_the_stored_form_is_a_plain_value_of_a_built_in_type():
    class Slug(str):
        """A kind of text that a manifest may use."""

        def __str__(self):
            return "another text"

    assert type(clean(Slug("otter-loop"))) is str
    assert clean(Slug("otter-loop")) == "otter-loop"
    assert clean((1, 2)) == [1, 2]
    assert clean(True) is True


def test_a_date_or_a_time_of_a_class_of_its_own_is_stored_as_one_of_python():
    class Day(date):
        """A kind of date that a manifest may use."""

    class Moment(datetime):
        """A kind of datetime that a manifest may use."""

    day, moment = Day(1987, 5, 2), Moment(2026, 11, 2, 9, 0, 0, 120, tzinfo=SUMMER)

    assert value_problem([day, day]) is value_problem(moment) is None
    assert same_value(clean(day), date(1987, 5, 2))
    assert same_value(clean(moment), datetime(2026, 11, 2, 9, 0, 0, 120, tzinfo=SUMMER))


def test_negative_zero_is_stored_as_zero():
    assert str(clean(-0.0)) == "0.0"
    assert [
        str(value)
        for value in clean([-0.0, -1.5])
    ] == ["0.0", "-1.5"]


def test_a_named_offset_and_a_fold_are_left_out_of_the_stored_form():
    named = NINE.replace(tzinfo=timezone(timedelta(0), "Greenwich"), fold=1)

    assert clean(named).tzinfo is timezone.utc
    assert clean(named).fold == 0
    assert clean(time(9, 30, fold=1)).fold == 0


@pytest.mark.parametrize("value", VALUES)
def test_the_stored_form_is_the_same_value(value):
    assert same_value(clean(value), value)
    assert same_value(clean([value]), [value])


# --- the same value -----------------------------------------------------------


def test_every_value_is_the_same_as_itself_and_as_no_other():
    for at, a in enumerate(VALUES):
        for other, b in enumerate(VALUES):
            assert same_value(a, b) is (at == other), (a, b)
            assert same_value([a], [b]) is (at == other), (a, b)


def test_a_number_and_a_truth_value_that_python_takes_as_equal_are_three_values():
    assert not same_value(1, True)
    assert not same_value(1, 1.0)
    assert not same_value(1.0, True)
    assert not same_value([1, 2], [1, 2.0])


def test_one_instant_under_two_offsets_is_two_values():
    utc = NINE.replace(tzinfo=timezone.utc)
    summer = utc.astimezone(SUMMER)

    assert utc == summer
    assert not same_value(utc, summer)


def test_lists_are_the_same_when_every_place_is():
    assert same_value(["otter", "heron"], ("otter", "heron"))
    assert not same_value(["otter", "heron"], ["heron", "otter"])
    assert not same_value(["otter"], ["otter", "otter"])
    assert not same_value(["otter"], "otter")


def test_property_maps_are_compared_by_name_and_typed_value():
    assert same_props({"miles": 1, "role": "owner"}, {"role": "owner", "miles": 1})
    assert not same_props({"miles": 1}, {"miles": 1.0})
    assert not same_props({"miles": 1}, {"miles": 1, "role": "owner"})


# --- JSON ---------------------------------------------------------------------


@pytest.mark.parametrize("value", VALUES + [[value, value] for value in VALUES])
def test_a_value_comes_back_from_json_as_it_was(value):
    text = json.dumps(value_to_json(value), allow_nan=False)

    assert same_value(value_from_json(json.loads(text)), value)


def test_dates_and_times_are_objects_with_one_tag_in_json():
    assert value_to_json(date(1987, 5, 2)) == {"$date": "1987-05-02"}
    assert value_to_json(NINE) == {"$datetime": "2026-11-02T09:00:00"}
    assert value_to_json(NINE.replace(tzinfo=timezone.utc)) == {"$datetime": "2026-11-02T09:00:00+00:00"}
    assert value_to_json([time(9, 30)]) == [{"$time": "09:30:00"}]


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"$day": "1987-05-02"},
        {"$date": 19870502},
        {"$date": "1987-05-02", "$time": "09:30:00"},
        {"$date": "1987-02-30"},
        {"$time": "half past nine"},
        {"$time": "09:30"},
        {"$datetime": "2026-11-02T09:00:00.1234567"},
        {"$datetime": "2026-11-02"},
        [{"street": "4 Pennywhistle Lane"}],
    ],
)
def test_an_object_that_is_no_tagged_value_is_refused(value):
    with pytest.raises(ValueError):
        value_from_json(value)


# --- the database's driver ----------------------------------------------------


@pytest.fixture
def driver_time():
    return pytest.importorskip("neo4j.time")


@pytest.mark.parametrize("value", ["Otter Loop", True, 7, 2.4, None, ["otter", "heron"]])
def test_a_plain_value_of_the_driver_stays_as_it_is(value):
    assert value_from_driver(value) == value


def test_dates_and_times_of_the_driver_become_those_of_python(driver_time):
    read = value_from_driver(
        [
            driver_time.Date(1987, 5, 2),
            driver_time.DateTime(2026, 11, 2, 9, 0, 0, 120_000),
            driver_time.Time(9, 30, 0, 5_000),
        ]
    )

    assert read == [date(1987, 5, 2), datetime(2026, 11, 2, 9, 0, 0, 120), time(9, 30, 0, 5)]
    assert [
        type(value)
        for value in read
    ] == [date, datetime, time]


@pytest.mark.parametrize("minutes", [0, 120, -570, 1080])
def test_a_datetime_comes_back_from_the_driver_with_its_offset(
    driver_time,
    minutes,
):
    """The driver gives an offset as a zone of the package pytz, whose zone for
    an offset of zero is the one it names UTC."""
    pytz = pytest.importorskip("pytz")
    returned = driver_time.DateTime(2026, 11, 2, 9, 0, 0, 0, tzinfo=pytz.FixedOffset(minutes))

    assert same_value(
        value_from_driver(returned),
        NINE.replace(tzinfo=timezone(timedelta(minutes=minutes))),
    )


def test_a_value_that_graphstage_never_writes_equals_no_property_value(
    driver_time,
):
    pytz = pytest.importorskip("pytz")
    noon = driver_time.DateTime(2026, 11, 2, 12, 0, 0, 0, tzinfo=pytz.utc)
    foreign = {
        "2026-11-02T09:00:00.000000001": driver_time.DateTime(2026, 11, 2, 9, 0, 0, 1),
        "2026-11-02T13:00:00.000000000[Europe/Oslo]": noon.as_timezone(pytz.timezone("Europe/Oslo")),
        "09:30:00.000000001": driver_time.Time(9, 30, 0, 1),
        "09:30:00.000000000+01:00": driver_time.Time(9, 30, 0, 0, tzinfo=pytz.FixedOffset(60)),
        "09:30:00.000000000+00:00": driver_time.Time(9, 30, 0, 0, tzinfo=pytz.FixedOffset(0)),
        "0000-00-00": driver_time.Date.from_ordinal(0),
        "0000-00-00T09:30:00.000000000": driver_time.DateTime.combine(
            driver_time.Date.from_ordinal(0),
            driver_time.Time(9, 30, 0, 0),
        ),
    }

    for text, value in foreign.items():
        read = value_from_driver(value)

        assert isinstance(read, Unreadable)
        assert repr(read) == text
        assert not any(
            same_value(read, stored)
            for stored in VALUES
        )


def test_a_value_in_a_named_zone_is_not_asked_for_its_offset():
    """For a zone of `zoneinfo`, the driver's class ends the Python process
    when it is asked. A stand-in takes its place here."""

    class DateTime:
        nanosecond = 0

        def __init__(self, tzinfo):
            self.tzinfo = tzinfo

        def replace(self, *, tzinfo):
            return DateTime(tzinfo)

        def iso_format(self):
            assert self.tzinfo is None

            return "2026-11-02T09:00:00.000000000"

        def to_native(self):
            raise AssertionError("a value in a named zone has no form in Python")

    DateTime.__module__ = "neo4j.time"

    for zone in ("Europe/Oslo", "UTC"):
        read = value_from_driver(DateTime(ZoneInfo(zone)))

        assert isinstance(read, Unreadable)
        assert repr(read) == f"2026-11-02T09:00:00.000000000[{zone}]"


def test_a_duration_and_a_point_are_unreadable(driver_time):
    spatial = pytest.importorskip("neo4j.spatial")

    for value in (driver_time.Duration(days=1), spatial.CartesianPoint((1.0, 2.0))):
        assert isinstance(value_from_driver(value), Unreadable)
        assert isinstance(value_from_driver([value])[0], Unreadable)
