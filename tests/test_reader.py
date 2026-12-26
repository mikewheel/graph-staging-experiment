"""Reading a data file: which values a YAML or a JSON text gives, and what is
refused with which message."""

from __future__ import annotations

import json
import math
import random
import re
import struct
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone

import pytest
import yaml

from graphstage.errors import DocumentError, GraphStageError
from graphstage.reader import MAX_LEVELS, read_document
from graphstage.values import same_value, type_name

UTC = timezone.utc
CORE = "tag:yaml.org,2002:"


def read(text: str, suffix: str = ".yaml") -> object:
    return read_document(text.encode("utf-8"), suffix)


def problems(text: str, suffix: str = ".yaml") -> list[tuple[int | None, str]]:
    """What the reader refuses in a text that it has to refuse."""
    with pytest.raises(DocumentError) as caught:
        read(text, suffix)

    return list(caught.value.problems)


def problem(text: str, suffix: str = ".yaml") -> str:
    """The message of a text with one mistake."""
    ((_, message),) = problems(text, suffix)

    return message


def offset(hours: int, minutes: int = 0) -> timezone:
    return timezone(timedelta(hours=hours, minutes=minutes))


# --- text without quotes ------------------------------------------------------

READ_AS_A_VALUE = {
    "true": True,
    "false": False,
    "null": None,
    "~": None,
    "0": 0,
    "7": 7,
    "42": 42,
    "-7": -7,
    "1987": 1987,
    "19870502": 19870502,
    "9223372036854775807": 2**63 - 1,
    "-9223372036854775808": -(2**63),
    "0.0": 0.0,
    "2.4": 2.4,
    "2.40": 2.4,
    "-0.5": -0.5,
    "10.0": 10.0,
    "1.10": 1.1,
    "1.0e+20": 1e20,
    "1.0e-05": 1e-05,
    "-6.02e+23": -6.02e23,
    "1987-05-02": date(1987, 5, 2),
    "2024-02-29": date(2024, 2, 29),
    "0001-01-01": date(1, 1, 1),
    "9999-12-31": date(9999, 12, 31),
    "2026-11-02T09:00:00": datetime(2026, 11, 2, 9),
    "2026-11-02 09:00:00": datetime(2026, 11, 2, 9),
    "2026-11-02T23:59:59": datetime(2026, 11, 2, 23, 59, 59),
    "2026-11-02T09:00:00.5": datetime(2026, 11, 2, 9, 0, 0, 500_000),
    "2026-11-02 09:00:00.000120": datetime(2026, 11, 2, 9, 0, 0, 120),
    "2026-11-02T09:00:00Z": datetime(2026, 11, 2, 9, tzinfo=UTC),
    "2026-11-02 09:00:00Z": datetime(2026, 11, 2, 9, tzinfo=UTC),
    "2026-11-02T09:00:00+00:00": datetime(2026, 11, 2, 9, tzinfo=UTC),
    "2026-11-02T09:00:00+02:00": datetime(2026, 11, 2, 9, tzinfo=offset(2)),
    "2026-11-02 09:00:00.25-09:30": datetime(2026, 11, 2, 9, 0, 0, 250_000, tzinfo=offset(-9, -30)),
    "2026-11-02T09:00:00+18:00": datetime(2026, 11, 2, 9, tzinfo=offset(18)),
    "2026-11-02T09:00:00-18:00": datetime(2026, 11, 2, 9, tzinfo=offset(-18)),
    "09:30": time(9, 30),
    "00:00": time(0, 0),
    "12:30": time(12, 30),
    "23:59": time(23, 59),
    "09:30:00": time(9, 30),
    "12:30:45": time(12, 30, 45),
    "12:30:45.5": time(12, 30, 45, 500_000),
    "09:30:00.000005": time(9, 30, 0, 5),
}

READ_AS_TEXT = [
    "Quillbrook Preserve",
    "refuge-quillbrook",
    "yes, on Mondays",
    "yess",
    "yEs",
    "oN",
    "y",
    "n",
    "Y",
    "N",
    "t",
    "tRUE",
    "nULL",
    "none",
    "None",
    "nil",
    "NaN",
    "nan",
    "inf",
    "infinity",
    "~otter",
    "=",
    "<<",
    "--",
    "+",
    ".",
    "..",
    "...x",
    "_",
    "_1",
    "-_1",
    "0x",
    "0xZZ",
    "0b2",
    "0o8",
    "0o",
    "0O17",
    "0X1F",
    "0B101",
    "-0o17",
    "1a",
    "1e",
    "1e+",
    "e3",
    ".e3",
    "+.nan",
    "-.nan",
    ".Nan",
    ".iNF",
    "08_1",
    "1_0e3",
    "1,000",
    "1 000",
    "12 km",
    "2.4km",
    "50%",
    "$5",
    "1.2.3",
    "10.0.0.1",
    "1-2",
    "555-0100",
    "4 Pennywhistle Lane",
    "1987-05",
    "2026-W45",
    "2026-11-02T",
    "2026-11-02T09",
    "2026-11-02 noon",
    "2026-11-02 to 2026-11-05",
    "2026-11-02T09:00:00 UTC",
    "2026-11-02T09:00:00,5",
    "2026/11/02",
    "02.11.2026",
    "11-02-2026",
    "987-05-02",
    "19870-05-02",
    "0:5",
    "09:5",
    "9:30 am",
    "09:30-17:00",
    "09:30Z",
    "09:3a",
    "12:75:5",
    "a:30",
    "1:2:x",
    "people/alice.yaml",
    "https://example.org/otter",
    "\u0661\u0662\u0663",
    "\u0662\u0660\u0662\u0666-\u0661\u0661-\u0660\u0662",
    "caf\u00e9",
]

"""
What is refused, with the spellings that the message offers in place of it.
Quotes around the text are the last offer of every message.
"""
REFUSED = {
    # A truth value or a null in another spelling.
    "yes": ["true"],
    "Yes": ["true"],
    "YES": ["true"],
    "no": ["false"],
    "No": ["false"],
    "NO": ["false"],
    "on": ["true"],
    "On": ["true"],
    "ON": ["true"],
    "off": ["false"],
    "Off": ["false"],
    "OFF": ["false"],
    "True": ["true"],
    "TRUE": ["true"],
    "False": ["false"],
    "FALSE": ["false"],
    "Null": ["null"],
    "NULL": ["null"],
    # A whole number in another spelling.
    "+5": ["5"],
    "-0": ["0"],
    "+0": ["0"],
    "00": ["0"],
    "007": ["7"],
    "010": ["8", "10"],
    "0123": ["83", "123"],
    "-0123": ["-83", "-123"],
    "089": ["89"],
    "01849": ["1849"],
    "0x1F": ["31"],
    "0xff": ["255"],
    "-0x1F": ["-31"],
    "0o17": ["15"],
    "0b101": ["5"],
    "+0b11": ["3"],
    "1_000": ["1000"],
    "1_212": ["1212"],
    "1_": ["1"],
    "0_7": ["7"],
    "0x_1F": ["31"],
    "9223372036854775808": [],
    "-9223372036854775809": [],
    "0xFFFFFFFFFFFFFFFFF": [],
    "0777777777777777777777": ["9223372036854775807"],
    "0x_": [],
    "0b_": [],
    # A fraction in another spelling.
    ".5": ["0.5"],
    "-.5": ["-0.5"],
    "+.5": ["0.5"],
    "5.": ["5.0"],
    "+2.4": ["2.4"],
    "01.05": ["1.05"],
    "1_000.5": ["1000.5"],
    "1.5_0": ["1.5"],
    "1e3": ["1000.0"],
    "1E3": ["1000.0"],
    "12e03": ["12000.0"],
    "1.0e3": ["1000.0"],
    "1.5E+3": ["1500.0"],
    "1.e+3": ["1000.0"],
    "1e20": ["1.0e+20"],
    "685_230.15": ["685230.15"],
    ".inf": [],
    "-.inf": [],
    "+.INF": [],
    ".Inf": [],
    ".nan": [],
    ".NaN": [],
    "1e400": [],
    "1.0e+400": [],
    # A number in base 60 that is no time.
    "3:1": ["181"],
    "-6:30": ["-390"],
    "+6:30": ["390"],
    "190:20:30": ["685230"],
    "1:30:5": ["5405"],
    "12:30.5": ["750.5"],
    "1_0:30": ["630"],
    # A time in another spelling, or one that no clock shows.
    "6:30": ["06:30"],
    "0:30": ["00:30"],
    "3:16": ["03:16"],
    "6:30:00": ["06:30:00"],
    "6:30:45.5": ["06:30:45.5"],
    "12:30:45.": ["12:30:45"],
    "09:30:00.1234567": ["09:30:00.123456"],
    "24:00": [],
    "25:30": [],
    "99:99": [],
    "09:75": [],
    "09:30:60": [],
    # A date in another spelling, or one outside the calendar.
    "2026-1-2": ["2026-01-02"],
    "2026-11-2": ["2026-11-02"],
    "2026-02-30": [],
    "2025-02-29": [],
    "2026-13-01": [],
    "2026-00-10": [],
    "2026-11-00": [],
    "0000-01-01": [],
    "1234-56-78": [],
    # A datetime in another spelling, or one that there is not.
    "2026-1-2 3:04:05": ["2026-01-02T03:04:05"],
    "2026-11-02T09:00": ["2026-11-02T09:00:00"],
    "2026-11-02 9:00": ["2026-11-02T09:00:00"],
    "2026-11-02t09:00:00": ["2026-11-02T09:00:00"],
    "2026-11-02  09:00:00": ["2026-11-02T09:00:00"],
    "2026-11-02T09:00:00.": ["2026-11-02T09:00:00"],
    "2026-11-02T09:00:00.1234567": ["2026-11-02T09:00:00.123456"],
    "2026-11-02T09:00Z": ["2026-11-02T09:00:00Z"],
    "2026-11-02T09:00:00z": ["2026-11-02T09:00:00Z"],
    "2026-11-02T09:00:00 Z": ["2026-11-02T09:00:00Z"],
    "2026-11-02T09:00:00 +2": ["2026-11-02T09:00:00+02:00"],
    "2026-11-02T09:00:00+02": ["2026-11-02T09:00:00+02:00"],
    "2026-11-02T09:00:00+0200": ["2026-11-02T09:00:00+02:00"],
    "2026-11-02T09:00:00-9:30": ["2026-11-02T09:00:00-09:30"],
    "2026-02-30T09:00:00": [],
    "2026-11-02T24:00:00": [],
    "2026-11-02T09:60:00": [],
    "2016-12-31T23:59:60Z": [],
    "2026-11-02T09:00:00+18:01": [],
    "9999-12-31T23:59:59-05:00": [],
    "0001-01-01T00:00:00+02:00": [],
    "2026-11-02T09:00:00+19:00": [],
    "2026-11-02T09:00:00+02:75": [],
}


@pytest.mark.parametrize(("text", "value"), READ_AS_A_VALUE.items())
def test_text_without_quotes_in_the_one_spelling_of_a_type_is_a_value_of_it(
    text,
    value,
):
    found = read(f"field: {text}\n")["field"]

    assert found is value or same_value(found, value)


@pytest.mark.parametrize("text", READ_AS_TEXT)
def test_text_that_resembles_no_other_type_needs_no_quotes(text):
    assert read(f"field: {text}\n") == {"field": text}
    assert read(f"- {text}\n") == [text]


@pytest.mark.parametrize(("text", "offered"), REFUSED.items())
def test_another_spelling_is_refused_with_the_ways_to_write_it(text, offered):
    message = problem(f"field: {text}\n")

    assert message.startswith(text)
    assert message.endswith(f'"{text}" for the text')

    if offered:
        assert re.search(rf"; write {re.escape(' or '.join(offered))} for (that|the time|the date|the datetime), or", message)
    else:
        assert re.search(r"; (correct it, or )?write \"", message)

    for spelling in offered:
        assert not isinstance(read(f"field: {spelling}\n")["field"], str)


@pytest.mark.parametrize("text", [*READ_AS_A_VALUE, *REFUSED])
def test_text_in_quotes_is_text(text):
    assert read(f'- "{text}"\n- \'{text}\'\n- !!str {text}\n') == [text] * 3
    assert read(json.dumps([text]), ".json") == [text]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("1_212", '1_212 reads as 1212 in YAML 1.1; write 1212 for that, or "1_212" for the text'),
        ("True", 'True reads as true in YAML 1.1 and 1.2; write true for that, or "True" for the text'),
        (
            "0123",
            "0123 reads as 83 in YAML 1.1 and as 123 in YAML 1.2; write 83 or 123 for that, "
            'or "0123" for the text',
        ),
        ("6:30", '6:30 reads as 390 in YAML 1.1; write 06:30 for the time, or "6:30" for the text'),
        (
            "2026-11-02T09:00",
            "2026-11-02T09:00 has the shape of a datetime; write 2026-11-02T09:00:00 for the datetime, "
            'or "2026-11-02T09:00" for the text',
        ),
        (
            "2026-02-30",
            "2026-02-30 has the shape of a date, and 2026-02 has no day 30; correct it, "
            'or write "2026-02-30" for the text',
        ),
        (
            "24:00",
            '24:00 has the shape of a time, and its hour is above 23; correct it, or write "24:00" for the text',
        ),
        (
            "09:30:00.1234567",
            "09:30:00.1234567 has more than six digits after the second; write 09:30:00.123456 for the time, "
            'or "09:30:00.1234567" for the text',
        ),
        (
            "9223372036854775808",
            '9223372036854775808 is a whole number outside 64 bits; write "9223372036854775808" for the text',
        ),
        (".inf", '.inf reads as a number that no property holds; write ".inf" for the text'),
    ],
)
def test_a_message_gives_the_reading_and_what_to_write(text, message):
    assert problem(f"field: {text}\n") == message


def test_negative_zero_reads_as_zero():
    assert str(read("miles: -0.0\n")) == "{'miles': 0.0}"
    assert str(read('{"miles": -0.0}', ".json")) == "{'miles': 0.0}"


def test_a_number_of_thousands_of_digits_is_refused_with_a_short_message():
    """Python neither reads nor prints a whole number of so many digits."""
    for text in ("9" * 5000, "0" + "9" * 5000, "0x" + "f" * 5000, "1_" + "0" * 5000):
        assert len(problem(f"field: {text}\n")) < 250


@pytest.mark.parametrize("text", ["1" + ":30" * 180 + ".5", "1" + ":30" * 1000])
def test_a_number_in_base_60_that_python_cannot_hold_is_refused(text):
    """PyYAML raises an error of its own for each of them."""
    message = problem(f"field: {text}\n")

    assert "reads as a number that no property holds" in message
    assert len(message) < 250


# --- text without quotes, against other readers -------------------------------

"""
The spellings of the core schema of YAML 1.2, chapter 10.3.2 of its text, by
the type they stand for.
"""
CORE_SCHEMA = {
    "null": r"null|Null|NULL|~|",
    "bool": r"true|True|TRUE|false|False|FALSE",
    "int": r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+",
    "float": (
        r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?"
        r"|[-+]?(\.inf|\.Inf|\.INF)|\.nan|\.NaN|\.NAN"
    ),
}
TYPE_NAMES = {
    "null": None,
    "bool": "truth value",
    "int": "whole number",
    "float": "fraction",
}
SHAPE_OF_A_MOMENT = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}([Tt \t].*)?|[0-9]{1,2}:[0-9]{2}(:[0-9]{2}(\.[0-9]*)?)?")
RESOLVER = yaml.SafeLoader("")


def yaml_1_1(text: str) -> str:
    """The type that PyYAML gives a text without quotes."""
    return RESOLVER.resolve(yaml.ScalarNode, text, (True, False)).removeprefix(CORE)


def yaml_1_2(text: str) -> str:
    for name, spellings in CORE_SCHEMA.items():
        if re.fullmatch(spellings, text):
            return name

    return "str"


def plain_texts(count: int) -> list[str]:
    """Generated texts that libyaml takes as one scalar without quotes: runs of
    the characters of numbers, dates and times, and small changes to the texts
    of the tables above."""
    chance = random.Random(20261102)
    seeds = [*READ_AS_A_VALUE, *REFUSED]
    letters = "0123456789" * 3 + "+-._:eEoxbTZ aAfFnN"
    texts: set[str] = set()

    while len(texts) < count:
        if chance.random() < 0.3:
            text = "".join(chance.choices("0123456789" * 2 + "+-._:exo", k=chance.randint(1, 7)))
        else:
            text = chance.choice(seeds)

            for _ in range(chance.randint(1, 2)):
                at = chance.randint(0, len(text))
                text = text[:at] + chance.choice(["", *letters]) + text[at + chance.randint(0, 1) :]

        if is_plain(text):
            texts.add(text)

    return sorted(texts)


def is_plain(text: str) -> bool:
    try:
        node = yaml.compose(f"field: {text}\n", Loader=yaml.CSafeLoader)
    except yaml.YAMLError:
        return False

    value = node.value[0][1] if isinstance(node, yaml.MappingNode) and len(node.value) == 1 else None

    return isinstance(value, yaml.ScalarNode) and value.style == "" and value.value == text


def test_no_text_that_another_reader_takes_for_a_value_is_read_as_text():
    """Each generated text is read in one of three ways, and the way agrees
    with what a reader of YAML 1.1 and one of YAML 1.2 make of it."""
    ways = {"value": 0, "text": 0, "refused": 0}

    for text in plain_texts(30_000):
        others = {yaml_1_1(text), yaml_1_2(text)} - {"str", "value", "merge"}

        try:
            value = read(f"field: {text}\n")["field"]
        except DocumentError:
            assert others or SHAPE_OF_A_MOMENT.fullmatch(text), text
            ways["refused"] += 1

            continue

        if isinstance(value, str):
            assert value == text
            assert not others, text
            ways["text"] += 1

            continue

        ways["value"] += 1

        if isinstance(value, (date, time)):
            assert SHAPE_OF_A_MOMENT.fullmatch(text), text
        else:
            assert {TYPE_NAMES[other] for other in others} == {type_name(value)}, text
            assert same_value(value, yaml.safe_load(text)) or value is None, text

    assert min(ways.values()) > 1000, ways


def test_a_number_reads_as_the_one_value_that_both_versions_of_yaml_give_it():
    for text in plain_texts(10_000):
        try:
            value = read(f"field: {text}\n")["field"]
        except DocumentError:
            continue

        if type_name(value) in ("whole number", "fraction"):
            assert value == yaml.safe_load(text) == float(text) or value == int(text)


# --- what a program writes ----------------------------------------------------


def written_values(count: int) -> list[object]:
    """Generated values of every type that `yaml.safe_dump` writes."""
    chance = random.Random(7)
    start = datetime(1, 1, 1)
    values: list[object] = [True, False, None, 0, 2**63 - 1, -(2**63), 0.0, 1e16, 1e-05, 5e-324, 1.7976931348623157e308]

    for _ in range(count):
        moment = start + timedelta(
            seconds=chance.randint(0, 315_537_897_599),
            microseconds=chance.choice([0, 120, 500_000, chance.randint(0, 999_999)]),
        )
        fraction = struct.unpack("d", chance.randbytes(8))[0]
        values += [
            chance.randint(-(2 ** chance.randint(0, 63)), 2 ** chance.randint(0, 63) - 1),
            fraction if math.isfinite(fraction) else 0.5,
            round(chance.uniform(-1000, 1000), 2),
            moment.date(),
            moment,
            moment.replace(tzinfo=UTC),
            moment.replace(tzinfo=timezone(timedelta(minutes=chance.randint(-1080, 1080)))),
        ]

    return values


def test_what_safe_dump_writes_for_a_value_reads_back_equal():
    values = written_values(1000)
    found = read(yaml.safe_dump({"values": values}))["values"]

    assert len(found) == len(values)

    for wrote, back in zip(values, found):
        assert wrote is back or same_value(wrote, back), (wrote, back)


"""
The texts that PyYAML writes without quotes and that this reader takes for
something else, and the time, which PyYAML does not write at all.
"""
NEEDS_QUOTES = re.compile(
    r"""
      [-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?
    | 0o[0-7]+
    | [0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt \t].*)?
    """,
    re.VERBOSE,
)
A_TIME = re.compile(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]*)?)?")


class Dumper(yaml.SafeDumper):
    """Writes every value and every text so that the reader gives it back."""

    def resolve(self, kind, value, implicit):
        tag = super().resolve(kind, value, implicit)

        if kind is not yaml.ScalarNode or not implicit[0]:
            return tag

        if A_TIME.fullmatch(value) or tag == f"{CORE}str" and NEEDS_QUOTES.fullmatch(value):
            return f"{CORE}timestamp"

        return tag


def write_time(dumper: Dumper, value: time) -> yaml.Node:
    return dumper.represent_scalar(f"{CORE}timestamp", value.isoformat())


def write_text(dumper: Dumper, value: str) -> yaml.Node:
    line_break = re.search("[\x85\u2028\u2029]", value)

    return dumper.represent_scalar(f"{CORE}str", value, style='"' if line_break else None)


Dumper.add_representer(time, write_time)
Dumper.add_representer(str, write_text)


def test_a_dumper_with_the_rules_of_the_reader_writes_every_text_and_every_time(
):
    chance = random.Random(11)
    signs = " \t\n\r#:-'\"\\x\x85\u2028\u2029\xa0\ufeff\u00e9\U0001f9a6\x00\x07%@&*!|>{}[],?"
    texts = [
        *READ_AS_A_VALUE,
        *READ_AS_TEXT,
        *REFUSED,
        *plain_texts(5000),
        *(
            "".join(chance.choices(signs, k=chance.randint(0, 12)))
            for _ in range(5000)
        ),
        *(
            " ".join(chance.choices(["otter", "#4", "loop:", "-", "0x1F", "yes"], k=60))
            for _ in range(200)
        ),
    ]
    times = [
        time(hour, minute, second, part)
        for hour in (0, 6, 9, 10, 23)
        for minute in (0, 30, 59)
        for second, part in ((0, 0), (0, 5), (45, 500_000))
    ]
    document = {"texts": texts, "times": times}
    written = yaml.dump(document, Dumper=Dumper, allow_unicode=True)

    assert read(written) == document


@pytest.mark.parametrize("text", ["01849", "1e3", "0o17", "-.5", "2026-11-02T09:00", "0:30"])
def test_safe_dump_alone_leaves_some_texts_without_quotes_that_the_reader_refuses(
    text,
):
    assert text in problem(yaml.safe_dump({"field": text}))


# --- comments -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line", "kept"),
    [
        ("street: 4 Pennywhistle Lane, lot #4\n", 1, "4 Pennywhistle Lane, lot"),
        ("name: Otter Loop\t# the short one\n", 1, "Otter Loop"),
        ("tags:\n  - otter # seen often\n", 2, "otter"),
        ("tags: [otter, heron # both\n  ]\n", 1, "heron"),
        ("note: closed in spring\n  and autumn # check\n", 1, "closed in spring and autumn"),
        ("caf\u00e9: \U0001f9a6 otter # caf\u00e9\r\n", 1, "\U0001f9a6 otter"),
        ("a: !!str 7 # seven\n", 1, "7"),
        ("? name # the key\n: Otter Loop\n", 1, "name"),
    ],
)
def test_a_comment_behind_text_without_quotes_is_refused(text, line, kept):
    assert problems(text) == [
        (
            line,
            f'the text "{kept}" ends where a comment starts; put quotes around the whole value if the # '
            "belongs to it, or move the comment to a line of its own",
        )
    ]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("title: #1 Fan\nyear: 1996\n", 1),
        ("tags:\n  - #new\n  - old\n", 2),
        ("title: !!str #1 Fan\n", 1),
        ("region: # none yet\n", 1),
    ],
)
def test_a_comment_in_the_place_of_a_value_is_refused(text, line):
    assert problems(text) == [
        (
            line,
            "there is no value here, because # starts a comment; put quotes around a text that starts "
            "with #, or leave the value out",
        )
    ]


@pytest.mark.parametrize("text", ["tags: [#new, old]\n", "tags: [1, 2 #new\n"])
def test_a_bracket_that_a_comment_leaves_open_is_told_from_a_missing_one(text):
    assert "put quotes around a text that holds a #, which starts a comment" in problem(text)


def test_a_comment_in_every_other_place_is_read_over():
    text = """\
# The refuge at the brook.
id: "refuge-quillbrook" # in quotes
length_km: 2.4 # measured
open: true # all year
opened: 1987-05-02 # a Saturday
gate: 09:30 # in summer
tags: [otter, heron] # two
managers: # the agencies
  # the first
  - agency: agency-tamberly-lands
note: |  # as it was told
  The brook # floods.
fragment: https://example.org/otter#loop
lot: lot#4
"""

    assert read(text) == {
        "id": "refuge-quillbrook",
        "length_km": 2.4,
        "open": True,
        "opened": date(1987, 5, 2),
        "gate": time(9, 30),
        "tags": ["otter", "heron"],
        "managers": [{"agency": "agency-tamberly-lands"}],
        "note": "The brook # floods.\n",
        "fragment": "https://example.org/otter#loop",
        "lot": "lot#4",
    }


# --- documents ----------------------------------------------------------------


def test_a_document_nests_mappings_and_lists_in_plain_python_values():
    text = """\
id: refuge-quillbrook
address:
  street: 4 Pennywhistle Lane
  village: Larkmoor
managers:
  - {agency: agency-tamberly-lands, role: owner, since: 2019-03-01}
  - agency: agency-fernhollow
    role: warden
    since: null
note: >
  Closed in
  spring.
"""
    document = read(text)

    assert document == {
        "id": "refuge-quillbrook",
        "address": {"street": "4 Pennywhistle Lane", "village": "Larkmoor"},
        "managers": [
            {"agency": "agency-tamberly-lands", "role": "owner", "since": date(2019, 3, 1)},
            {"agency": "agency-fernhollow", "role": "warden", "since": None},
        ],
        "note": "Closed in spring.\n",
    }
    assert type(document) is type(document["address"]) is dict
    assert type(document["managers"]) is list


@pytest.mark.parametrize("text", ["", "\n\n", "# a comment alone\n", "---\n", "\ufeff", "null\n"])
def test_a_yaml_file_that_holds_nothing_reads_as_none(text):
    assert read(text) is None


@pytest.mark.parametrize("text", ["", " \r\n\t", "\ufeff", "null"])
def test_a_json_file_that_holds_nothing_reads_as_none(text):
    assert read(text, ".json") is None


def test_the_top_level_is_returned_whatever_it_is():
    assert read("- otter\n- heron\n") == ["otter", "heron"]
    assert read("otter\n") == "otter"
    assert read("[1, 2]", ".json") == [1, 2]


def test_the_suffix_names_the_reader_in_any_letter_case():
    assert read("id: a", ".YML") == {"id": "a"}
    assert read('{"id": "a"}', ".Json") == {"id": "a"}

    with pytest.raises(ValueError, match=r"\.yaml, \.yml or \.json, not in '\.txt'"):
        read("id: a", ".txt")

    with pytest.raises(TypeError, match="bytes"):
        read_document("id: a", ".yaml")


def test_every_refused_value_of_a_file_is_listed_with_its_line():
    text = (
        "name: Quillbrook\r\n"
        "open: yes\r\n"
        "caf\u00e9: 0x1F\r\n"
        "address:\r\n"
        "  lot: lot # 4\r\n"
        "  tags: [on, {size: 1_0}]\r\n"
        "name: Fernhollow\r\n"
        "7: seven\r\n"
        "size: !!binary aGk=\r\n"
    )

    assert [
        (line, message.split(";")[0])
        for line, message in problems(text)
    ] == [
        (2, "yes reads as true in YAML 1.1"),
        (3, "0x1F reads as 31 in YAML 1.1 and 1.2"),
        (5, 'the text "lot" ends where a comment starts'),
        (6, "on reads as true in YAML 1.1"),
        (6, "1_0 reads as 10 in YAML 1.1"),
        (7, 'the field "name" is given twice in one mapping'),
        (8, "a field name is text, and 7 without quotes is not"),
        (9, "the tag !!binary is not read here"),
    ]


def test_the_values_refused_above_a_syntax_error_are_listed_with_it():
    assert [
        line
        for line, _ in problems("open: yes\nsize: 0x1F\nname: Quillbrook: the preserve\n")
    ] == [1, 2, 3]


def test_the_exception_prints_each_line_and_message():
    with pytest.raises(DocumentError) as caught:
        read("open: yes\n\nsize: 5.\n")

    assert str(caught.value) == (
        'line 1: yes reads as true in YAML 1.1; write true for that, or "yes" for the text; '
        'line 3: 5. reads as 5.0 in YAML 1.1 and 1.2; write 5.0 for that, or "5." for the text'
    )


# --- fields -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line", "first"),
    [
        ("id: a\nname: b\nid: c\n", 3, 1),
        ("id: a\n'id': a\n", 2, 1),
        ("address:\n  street: x\n  village: y\n  street: z\n", 4, 2),
        ("managers:\n  - agency: a\n    agency: b\n", 3, 2),
    ],
)
def test_a_field_given_twice_in_one_mapping_is_refused_at_any_depth(
    text,
    line,
    first,
):
    ((found, message),) = problems(text)

    assert found == line
    assert message.endswith(f"is given twice in one mapping; the first is on line {first}")


@pytest.mark.parametrize("name", ["7", "2.4", "yes", "true", "~", "0x1F", "1987-05-02", "09:30"])
def test_a_field_name_without_quotes_has_to_be_text(name):
    assert problem(f"{name}: otter\n") == (
        f'a field name is text, and {name} without quotes is not; write "{name}"'
    )
    assert read(f'"{name}": otter\n') == {name: "otter"}


@pytest.mark.parametrize("text", ["{a: 1}: b\n", "? [a, b]\n: c\n", "greeting: {{name}}\n", "a: &x 7\n*x : b\n"])
def test_a_field_name_that_is_no_text_at_all_is_refused(text):
    assert "a field name has to be text" in problem(text)


def test_a_value_refused_inside_a_field_name_is_reported_once():
    assert problem("{open: yes}: b\n").startswith("yes reads as true")


def test_a_missing_field_name_is_refused():
    assert problem("?\n: otter\n") == "a field name is missing before the colon"


# --- anchors, aliases and merge keys ------------------------------------------


def test_an_alias_stands_for_a_copy_of_what_it_names():
    text = "home: &home {village: Larkmoor}\nlabel: &label otter\n*label : yes, on Mondays\npost: *home\nlist: [*home, *label]\n"

    assert read(text) == {
        "home": {"village": "Larkmoor"},
        "label": "otter",
        "otter": "yes, on Mondays",
        "post": {"village": "Larkmoor"},
        "list": [{"village": "Larkmoor"}, "otter"],
    }


MERGES = """\
base: &base {role: owner, since: 1990, miles: 1}
other: &other {role: warden, village: Larkmoor}
one: {<<: *base, miles: 2}
list: {<<: [*other, *base]}
last: {miles: 3, <<: *base}
chain: &chain {<<: *base, village: Fernhollow}
end: {<<: *chain, role: guest}
inline: {<<: {miles: 5}, role: guest}
"<<": a field of that name
"""


def test_merge_keys_join_mappings_as_other_readers_do():
    document = read(MERGES)

    assert document == yaml.load(MERGES, Loader=yaml.CSafeLoader)
    assert document["one"] == {"role": "owner", "since": 1990, "miles": 2}
    assert document["list"]["role"] == "warden"
    assert document["last"]["miles"] == 3
    assert document["<<"] == "a field of that name"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("a: &a {x: 1}\nb: {<<: *a, <<: *a}\n", "<< stands twice in one mapping"),
        ("b: {<<: otter}\n", '<< takes a mapping or a list of mappings; write "<<" for a field of that name'),
        ("b:\n  <<:\n", "<< takes a mapping"),
        ("b: {<<: [{x: 1}, otter]}\n", "<< takes a mapping"),
        ("a: *otter\n", "the alias *otter names no anchor above it; put quotes around a text that starts with *"),
        ("b: {<<: *otter}\n", "the alias *otter names no anchor above it"),
        ("a: &x [1, *x]\n", "the alias *x stands inside the value that it names"),
        ("a: &x {b: {c: *x}}\n", "the alias *x stands inside the value that it names"),
        ("a: &x 1\nb: &x 2\n", "the anchor &x is given twice"),
        ("a: &x {y: 1}\nb: {&x <<: {z: 1}}\n", "the anchor &x is given twice"),
    ],
)
def test_an_alias_or_a_merge_key_that_means_nothing_is_refused(text, said):
    assert said in problem(text)


# --- tags ---------------------------------------------------------------------


def test_a_tag_of_a_plain_type_may_stand_before_a_value_of_that_type():
    text = "[!!str 7, !!int 7, !!int '7', !!float 2.0, !!bool true, !!null ~, !!null '', !!seq [], !!map {}]"

    assert read(text) == ["7", 7, 7, 2.0, True, None, None, [], {}]


@pytest.mark.parametrize(
    ("value", "said"),
    [
        ("!!timestamp 1987-05-02", "the tag !!timestamp is not read here"),
        ("!!binary aGk=", "the tag !!binary is not read here"),
        ("!!set {otter, heron}", "the tag !!set is not read here"),
        ("!!omap [a: 1]", "the tag !!omap is not read here"),
        ("!!python/name:os.system ''", "the tag !!python/name:os.system is not read here"),
        ("!important", "the tag !important is not read here"),
        ("! closed", "the tag ! is not read here; leave it out, or put quotes around a text that starts with !"),
        ("!<tag:example.org,2026:otter> x", "the tag tag:example.org,2026:otter is not read here"),
        ("!!map otter", "the tag !!map is not read here"),
        ("!!str [otter]", "the tag !!str is not read here"),
        ("!!int abc", 'the tag !!int takes a whole number such as 42, not "abc"'),
        ("!!int 0x1F", 'the tag !!int takes a whole number such as 42, not "0x1F"'),
        ("!!float 2", 'the tag !!float takes a fraction such as 2.0, not "2"'),
        ("!!bool yes", 'the tag !!bool takes true or false, not "yes"'),
        ("!!null none", 'the tag !!null takes null, not "none"'),
    ],
)
def test_every_other_tag_is_refused(value, said):
    assert said in problem(f"field: {value}\n")


@pytest.mark.parametrize("tag", ["!%ED%A0%80", "!<%C0%80>"])
def test_a_tag_with_escapes_that_are_no_text_is_refused(tag):
    assert problems(f"open: yes\nfield: {tag} otter\n") == [
        (None, "a tag holds escapes with % that are no valid UTF-8; leave the tag out"),
        (1, 'yes reads as true in YAML 1.1; write true for that, or "yes" for the text'),
    ]


def test_a_long_tag_is_cut_in_the_message():
    assert len(problem(f"field: !{'otter' * 100} x\n")) < 200


# --- how large a document may be ----------------------------------------------


def lists(levels: int, suffix: str) -> str:
    """A mapping with lists in it, one inside the other, `levels` levels in all."""
    inside = "[" * (levels - 1) + "]" * (levels - 1)

    return f'{{"field": {inside}}}' if suffix == ".json" else f"field: {inside}\n"


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_a_document_nests_a_fixed_number_of_levels(suffix):
    assert read(lists(MAX_LEVELS, suffix), suffix)

    for levels in (MAX_LEVELS + 1, 100_000):
        assert problem(lists(levels, suffix), suffix) == "the document nests more than 100 levels deep"


def test_levels_are_counted_through_aliases():
    """Each list holds the one before it, so the last is as deep as the file
    is long."""

    def chain(count: int) -> str:
        lines = ["a0: &a0 [x]"]
        lines += [
            f"a{n}: &a{n} [*a{n - 1}]"
            for n in range(1, count)
        ]

        return "\n".join(lines)

    assert len(read(chain(MAX_LEVELS - 1))) == MAX_LEVELS - 1
    assert "nests more than 100 levels deep" in problem(chain(MAX_LEVELS))

    # An anchor inside the value that an alias names leaves the depth of that value as it is.
    deep = "[" * 60 + "]" * 60
    text = f"a: &a [{deep}, &b otter]\nc: " + "[" * 38 + "*a" + "]" * 38

    assert read(text)
    assert "nests more than 100 levels deep" in problem(text.replace("*a", "[*a]"))


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_a_document_holds_a_fixed_number_of_keys_and_values(
    monkeypatch,
    suffix,
):
    """The mapping, its one key, the list and each of its elements count."""
    monkeypatch.setattr("graphstage.reader.MAX_VALUES", 1000)
    full = json.dumps({"field": [1] * 997})

    assert len(read(full, suffix)["field"]) == 997
    assert problem(full.replace("[1,", "[1, 1,"), suffix).startswith("the document holds more than")


@pytest.mark.parametrize("last", ["[*a{n}, *a{n}]", "{{<<: [*a{n}, *a{n}]}}"])
def test_a_few_aliases_cannot_stand_for_more_than_that(last):
    lines = ["a0: &a0 {k: 0}"]
    lines += [
        f"a{n + 1}: &a{n + 1} {last.format(n=n)}"
        for n in range(40)
    ]

    assert problem("\n".join(lines)) == (
        "the document holds more than 1,000,000 keys and values, counting each alias as a copy of what it names"
    )


def test_a_document_reads_alike_from_any_depth_of_the_stack():
    text = lists(MAX_LEVELS, ".yaml")

    def deeper(frames: int) -> object:
        return read(text) if frames == 0 else deeper(frames - 1)

    assert deeper(400) == read(text)


def test_a_caller_without_stack_left_is_given_the_reason():
    text = lists(MAX_LEVELS, ".yaml")
    limit = sys.getrecursionlimit()

    def deeper() -> object:
        """Read the document from the last frames that the stack has."""
        try:
            return deeper()
        except RecursionError:
            return read(text)

    sys.setrecursionlimit(300)

    try:
        with pytest.raises(DocumentError, match="the caller has used up Python's stack"):
            deeper()
    finally:
        sys.setrecursionlimit(limit)


# --- the characters of a file -------------------------------------------------


@pytest.mark.parametrize(
    ("data", "line"),
    [
        (b"id: a\nname: caf\xe9\n", 2),
        ("id: a\n".encode("utf-16"), 1),
        (b"id: a\r\n\r\nname: \xff", 3),
    ],
)
@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_a_file_in_another_encoding_is_refused(data, line, suffix):
    with pytest.raises(DocumentError) as caught:
        read_document(data, suffix)

    assert caught.value.problems == ((line, "the text is not valid UTF-8 from here on; save the file as UTF-8"),)


def test_a_byte_order_mark_stands_at_the_start_or_nowhere():
    assert read("\ufeffid: a\n") == {"id": "a"}
    assert read('\ufeff{"id": "a"}', ".json") == {"id": "a"}

    for text, suffix, line in (
        ("id: a\n\ufeffname: b\n", ".yaml", 2),
        ("id: a\nname: b\ufeff\n", ".yaml", 2),
        ("\ufeff\ufeffid: a\n", ".yaml", 1),
        ('{"id": "a\ufeff"}', ".json", 1),
    ):
        assert problems(text, suffix) == [
            (
                line,
                "the invisible character U+FEFF stands here; delete it, or write it as \\uFEFF in double quotes",
            )
        ]


@pytest.mark.parametrize("char", ["\x00", "\x07", "\x1b", "\x7f", "\x85", "\x9f", "\u2028", "\u2029", "\uffff"])
def test_an_invisible_character_is_refused_and_can_be_written_as_an_escape(
    char,
):
    """YAML takes U+0085, U+2028 and U+2029 for line breaks. A text loses the
    first, and the spaces around the others."""
    code = f"{ord(char):04X}"
    ((line, message),) = problems(f"id: a\nname: 'Otter{char}Loop'\n")

    assert line == 2
    assert message.startswith(f"the invisible character U+{code} stands here")
    assert read(f'name: "Otter\\u{code}Loop"\n') == {"name": f"Otter{char}Loop"}


def test_a_line_break_that_an_editor_does_not_show_ends_no_comment():
    ((line, message),) = problems("id: a\n# the name\u2028name: b\n")

    assert line == 2
    assert message.startswith("the invisible character U+2028 stands here")


def test_the_values_beside_an_invisible_character_are_checked_too():
    assert [
        line
        for line, _ in problems("open: yes\nname: Otter\x07Loop\nsize: 0x1F\n")
    ] == [1, 2, 3]


# --- YAML that does not parse -------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line", "said"),
    [
        ("id: a\nname: Quillbrook: the preserve\n", 2, 'put quotes around a text that holds ": "'),
        ("a:1\nb: 2\n", 2, "write a space behind each colon"),
        ("address:\n\tstreet: x\n", 2, "indent with spaces"),
        ("address:\n  street: x\n\tvillage: y\n", 3, "indent with spaces"),
        ("owner: @tamberly\n", 1, "put quotes around a text that starts with @"),
        ("share: %5\n", 1, "put quotes around a text that starts with %"),
        ("note: ** closed **\n", 1, "put quotes around a text that starts with & or *"),
        ("note: > 5 km\n", 1, "put quotes around a text that starts with > or |"),
        ("note: ? unknown\n", 1, "put quotes around a text that starts with ?"),
        ("note: - closed\n", 1, "put quotes around a text that starts with -"),
        ("note: !e!closed x\n", 1, "put quotes around a text that starts with !"),
        ("note: , closed\n", 1, "put quotes around a text that starts with ,"),
        ("id: a\ntags: [otter, heron\nname: b\n", 3, "close the bracket that opens on line 2"),
        ('id: a\nname: "Otter Loop\nsize: 1\n', 2, "close the quote that opens here"),
        ('name: "Otter" Loop\n', 1, "let nothing but a comment follow a closing quote"),
        ("a:\n  b: 1\n c: 2\n", 3, "start the fields of one mapping, and the entries of one list, in one column"),
        ("a:\n  - b\n - c\n", 3, "start the fields of one mapping, and the entries of one list, in one column"),
        ("  id: a\nname: b\n", 2, "start all fields in one column"),
        ('"id":7\n', 1, "write a space behind each colon"),
        ("id: a\ntags: [\n", 3, "close the bracket that is open at the end of the file"),
        ("note: !! closed\n", 1, "put quotes around a text that starts with !"),
        ("%TAG\n---\nid: a\n", 1, "leave out the line that starts with %"),
        ("id: a\nname\nsize: 1\n", 3, "write a field as its name, a colon, a space and its value"),
        ("- otter\nname: b\n", 2, "start the entries of one list in one column"),
        ('path: "C:\\path"\n', 1, "write a backslash twice inside double quotes"),
        ('face: "\\ud83e\\udda6"\n', 1, "write the character itself in place of the escape"),
        ("%YAML 1.3\n---\nid: a\n", 1, "leave out the line that starts with %"),
        ("id: a\n---\nid: b\n", 2, "a second document starts here; a data file holds one document"),
        ("id: a\n---\n", 2, "a second document starts here"),
        ("id: a\n...\nid: b\n", 3, "a data file holds one document"),
    ],
)
def test_a_mistake_of_yaml_is_reported_with_its_line_and_what_to_do(
    text,
    line,
    said,
):
    ((found, message),) = problems(text)

    assert found == line
    assert said in message


def test_a_message_about_yaml_names_the_column_and_the_rule():
    assert problems("id: a\nname: Quillbrook: the preserve\n") == [
        (
            2,
            "not valid YAML at column 17: mapping values are not allowed in this context; "
            'put quotes around a text that holds ": ", write a space behind each colon, '
            "and start the fields of one mapping in one column",
        )
    ]
    assert problem("id: a\ntags: [otter,") == (
        "not valid YAML at column 14: did not find expected node content; "
        "close the bracket that is open at the end of the file"
    )


# --- JSON ---------------------------------------------------------------------


def test_a_json_file_reads_as_the_json_module_writes_it():
    record = {
        "id": "track-otter-loop",
        "opened": "1987-05-02",
        "gate": "09:30",
        "open": "yes",
        "miles": 1e-05,
        "steps": 1e16,
        "count": -7,
        "closed": None,
        "note": "seen \U0001f9a6 # often\u2028twice \x7f",
        "tags": [["otter"], {"heron": True}],
        "k" * 1100: 1,
    }

    assert read(json.dumps(record), ".json") == record
    assert read(json.dumps(record, ensure_ascii=False, indent="\t"), ".json") == record
    assert type(read(json.dumps(record), ".json")["steps"]) is float


def test_every_refused_value_of_a_json_file_is_listed_with_its_line():
    text = """\
{
  "id": "a", "n": NaN,
  "low": -Infinity,
  "large": 1E400,
  "whole": [9223372036854775808],
  "half": "\\ud83e",
  "\\udda6": {"x": 1,
    "\\u0078": 2},
  "id": "b"
}
"""

    assert problems(text, ".json") == [
        (2, 'NaN is a number that no property holds; write "NaN" for the text'),
        (3, '-Infinity is a number that no property holds; write "-Infinity" for the text'),
        (4, '1E400 is a number that no property holds; write "1E400" for the text'),
        (5, '9223372036854775808 is a number that no property holds; write "9223372036854775808" for the text'),
        (6, 'the text "\\ud83e" holds half of a surrogate pair, which is no character'),
        (7, 'the text "\\udda6" holds half of a surrogate pair, which is no character'),
        (8, 'the field "x" is given twice in one mapping; the first is on line 7'),
        (9, 'the field "id" is given twice in one mapping; the first is on line 2'),
    ]


def test_one_name_in_several_objects_of_a_json_file_is_no_repetition():
    text = '{"a": {"id": "id"}, "b": [{"id": 1}, {"id": "id"}, "id", "id"], "id": 2}'

    assert read(text, ".json") == json.loads(text)


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("id: a\n", 1),
        ("{id: a}\n", 1),
        ('{"id": "a"}\n# a comment\n', 2),
        ('{"id": "a",\n "open": True}\n', 2),
        ('{"id": "a"', 1),
        ('{"id": "a\n"}', 1),
        ('{"id": 01}', 1),
        ('{"id": 1}\n{"id": 2}\n', 2),
        ('{"id": "\\x"}', 1),
        ("]", 1),
        ('{"id": NaN, "id": yes}', 1),
    ],
)
def test_a_text_that_is_no_json_is_reported_once_with_its_line(text, line):
    ((found, message),) = problems(text, ".json")

    assert found == line
    assert message.startswith("not valid JSON at column ")


def test_a_message_about_json_names_the_column_and_the_rule():
    assert problems('{"id": 1,\r "name": "Otter\tLoop"}', ".json") == [
        (2, "not valid JSON at column 16: Invalid control character"),
    ]
    assert problem('{"id": "a', ".json") == "not valid JSON at column 8: Unterminated string"


def test_a_json_number_of_thousands_of_digits_is_refused_with_a_short_message(
):
    assert len(problem('{"id": ' + "9" * 5000 + "}", ".json")) < 250


# --- damaged files ------------------------------------------------------------


@pytest.mark.parametrize(
    ("suffix", "text"),
    [
        (".yaml", "id: a\n<<<<<<< HEAD\ntier: critical\n=======\ntier: standard\n>>>>>>> lower-the-tier\n"),
        (".json", '{\n<<<<<<< HEAD\n"tier": 1\n=======\n"tier": 2\n>>>>>>> lower-the-tier\n}\n'),
    ],
)
def test_the_marks_of_an_unfinished_merge_are_named_in_place_of_what_they_break(
    suffix,
    text,
):
    assert problems(text, suffix) == [
        (2, "a merge that git could not finish left its marks here; resolve the conflict and commit")
    ]


def test_a_text_can_hold_the_marks_of_a_merge():
    assert read('"<<<<<<< HEAD": 1\nnote: |\n  <<<<<<< HEAD\n') == {"<<<<<<< HEAD": 1, "note": "<<<<<<< HEAD\n"}


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_a_damaged_file_is_read_or_refused_with_lines_that_it_has(suffix):
    chance = random.Random(3)
    signs = [*":,-?!&*#|>%@'\"{}[]\\ \t\r\n", "<<: ", "&a ", "*a", "!!int ", "\u2028", "\x07"]
    values = [*READ_AS_A_VALUE, *REFUSED, "[otter, {k: 1}]", "'it''s'", '"\\ud83e"', "|\n  a\n  b", "!%ED%A0%80 x"]

    for _ in range(3000):
        fields = {
            f"field{at}": chance.choice(values)
            for at in range(4)
        }
        text = (
            json.dumps(fields, indent=1)
            if suffix == ".json"
            else "".join(
                f"{name}: {value}\n"
                for name, value in fields.items()
            )
        )

        for _ in range(chance.randint(1, 4)):
            at = chance.randint(0, len(text))
            text = text[:at] + chance.choice(signs) + text[at + chance.randint(0, 2) :]

        data = text.encode()[: chance.randint(0, 2 * len(text))]

        try:
            read_document(data, suffix)
        except DocumentError as exc:
            lines = len(re.split(r"\r\n|\r|\n", data.decode(errors="replace")))

            assert exc.problems
            assert all(
                line is None or 1 <= line <= lines
                for line, _ in exc.problems
            )


# --- PyYAML without libyaml ---------------------------------------------------


def test_a_pyyaml_without_libyaml_is_refused_with_the_command_that_installs_it(
):
    """The import of libyaml is made to fail in a process of its own."""
    code = """
import sys
sys.modules["yaml._yaml"] = None
from graphstage.errors import DocumentError, GraphStageError
from graphstage.reader import read_document
assert read_document(b'{"id": 1}', ".json") == {"id": 1}
try:
    read_document(b"id: 1", ".yaml")
except GraphStageError as exc:
    assert not isinstance(exc, DocumentError)
    print(exc)
"""
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert issubclass(DocumentError, GraphStageError)
    assert "PyYAML lacks libyaml" in ran.stdout
    assert "pip install --force-reinstall --only-binary PyYAML PyYAML" in ran.stdout
