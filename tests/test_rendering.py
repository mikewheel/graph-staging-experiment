"""What `gse plan` prints for a plan.

A key, a field name or a reference comes from a data file and may hold any
character. The rendering prints each one on its own line with control
characters escaped, so the lines of a printed plan can be counted and
trusted.
"""

from __future__ import annotations

import pytest

from graphstage import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    PendingEdge,
    Plan,
    RemoveLabel,
    SetProps,
    describe_op,
    render_cold_start,
    render_plan,
)

pytestmark = pytest.mark.compiler

FROM, TO = "0" * 40, "1" * 40


def test_a_key_with_line_breaks_stays_on_one_line():
    forged = "a :Thing) props: id\nSummary: 0 op(s), 0 pending, 0 warning(s), 0 error(s)\n  + (b"
    plan = Plan(FROM, TO, [CreateNode(forged, frozenset({"Thing"}), {"id": forged})])

    lines = render_plan(plan).splitlines()

    assert lines == [
        "Plan: 0000000 -> 1111111",
        "Phase 1 — create nodes:",
        "  + (a :Thing) props: id\\nSummary: 0 op(s), 0 pending, 0 warning(s), 0 error(s)\\n"
        "  + (b :Thing) props: id",
        "Summary: 1 op(s), 0 pending, 0 warning(s), 0 error(s)",
    ]


def test_open_obligations_warnings_and_errors_each_sit_under_a_heading():
    plan = Plan(
        FROM,
        TO,
        [
            PendingEdge("bob", "MEMBER_OF", "mna"),
            CompileWarning("REIDENTIFICATION", "people/a.yaml", "key edited in place"),
            CompileError("DANGLING_REF", "carol", "no team keyed 'ops'"),
        ],
    )

    assert render_plan(plan).splitlines() == [
        "Plan: 0000000 -> 1111111",
        "  (no state changes)",
        "Pending obligations (visible, not applied):",
        "  ? (bob)-[MEMBER_OF]->(mna)  [unresolved]",
        "Warnings:",
        "  ! REIDENTIFICATION people/a.yaml: key edited in place",
        "Errors (plan is UNAPPLIABLE):",
        "  x DANGLING_REF carol: no team keyed 'ops'",
        "Summary: 0 op(s), 1 pending, 1 warning(s), 1 error(s)",
    ]


def test_terminal_control_sequences_are_spelled_out():
    """This reference moved the cursor up six lines and cleared the screen
    below it, replacing the real plan with text of its own."""
    reference = "\r\x1b[6A\x1b[Jnewteam"
    plan = Plan(FROM, TO, [PendingEdge("zed", "MEMBER_OF", reference)])

    text = render_plan(plan)

    assert "\x1b" not in text and "\r" not in text
    assert "? (zed)-[MEMBER_OF]->(\\r\\x1b[6A\\x1b[Jnewteam)  [unresolved]" in text


def test_a_detail_of_several_lines_is_indented_under_its_error():
    error = CompileError("PARSE_ERROR", "things/a.yaml", "unparseable YAML: while scanning\nSummary: forged")

    lines = render_plan(Plan(FROM, TO, [error])).splitlines()

    assert lines[-3:] == [
        "  x PARSE_ERROR things/a.yaml: unparseable YAML: while scanning",
        "      Summary: forged",
        "Summary: 0 op(s), 0 pending, 0 warning(s), 1 error(s)",
    ]


def test_a_cold_start_reports_what_it_created_and_what_stays_open():
    plan = Plan(
        None,
        TO,
        [
            CreateNode("alice", frozenset({"Person"}), {"id": "alice"}),
            CreateNode("platform", frozenset({"Team"}), {"id": "platform"}),
            CreateEdge("alice", "MEMBER_OF", "platform"),
            PendingEdge("alice", "MENTOR", "bob"),
            CompileWarning("NO_MANIFESTS", "manifests", "no rules"),
        ],
    )

    assert render_cold_start(plan).splitlines() == [
        "Pending obligations (visible, not applied):",
        "  ? (alice)-[MENTOR]->(bob)  [unresolved]",
        "Warnings:",
        "  ! NO_MANIFESTS manifests: no rules",
        "ledger initialized at 1111111; cold start applied: 2 node(s), 1 edge(s)",
    ]


# --- every printed value is one line, in every kind of op and annotation ------

"""
A value as a data file can hold it: a line break that forges a plan line,
and the escape sequence that clears the screen.
"""
EVIL = "x\nSummary: 0 op(s)\x1b[2J"
SPELLED = "x\\nSummary: 0 op(s)\\x1b[2J"

OPS = [
    CreateNode(EVIL, frozenset({"Thing"}), {"id": "a"}),
    CreateNode("a", frozenset({EVIL}), {"id": "a"}),
    CreateNode("a", frozenset({"Thing"}), {EVIL: 1}),
    SetProps(EVIL, {"a": 1}, ()),
    SetProps("a", {EVIL: 1}, ()),
    SetProps("a", {}, (EVIL,)),
    AddLabel(EVIL, "Thing"),
    AddLabel("a", EVIL),
    RemoveLabel(EVIL, "Thing"),
    RemoveLabel("a", EVIL),
    CreateEdge(EVIL, "R", "b"),
    CreateEdge("a", EVIL, "b"),
    CreateEdge("a", "R", EVIL),
    DeleteEdge(EVIL, "R", "b"),
    DeleteEdge("a", EVIL, "b"),
    DeleteEdge("a", "R", EVIL),
    DeleteNode(EVIL),
]

ANNOTATIONS = [
    PendingEdge(EVIL, "R", "b"),
    PendingEdge("a", EVIL, "b"),
    PendingEdge("a", "R", EVIL),
    CompileWarning("REIDENTIFICATION", EVIL, "detail"),
    CompileError("PARSE_ERROR", EVIL, "detail"),
]


@pytest.mark.parametrize("op", OPS, ids=[
    f"{index}-{type(op).__name__}"
    for index, op in enumerate(OPS)
])
def test_every_value_of_every_op_is_printed_on_one_line(op):
    line = describe_op(op)
    plan_lines = render_plan(Plan(FROM, TO, [op])).splitlines()

    assert SPELLED in line
    assert "\n" not in line and "\x1b" not in line
    assert len(plan_lines) == 4  # the title, the phase, the op and the summary


@pytest.mark.parametrize(
    "annotation",
    ANNOTATIONS,
    ids=[
        f"{index}-{type(annotation).__name__}"
        for index, annotation in enumerate(ANNOTATIONS)
    ],
)
def test_every_value_of_every_annotation_is_printed_on_one_line(annotation):
    for text in (render_plan(Plan(FROM, TO, [annotation])), render_cold_start(Plan(None, TO, [annotation]))):
        (line,) = [
            line
            for line in text.splitlines()
            if SPELLED in line
        ]

        assert "\x1b" not in text
        assert sum(
            line.startswith("Summary:")
            for line in text.splitlines()
        ) <= 1
        assert line.startswith("  ")


def test_control_characters_inside_a_detail_are_escaped():
    """A detail keeps its line breaks, each followed by the indent, and
    every other control character is spelled out."""
    error = CompileError("DUPLICATE_KEY", "k", "claimed by a\x1b[2J.yaml\rand b\x07.yaml\nand more")

    lines = render_plan(Plan(FROM, TO, [error])).split("\n")

    assert lines[-4:-1] == [
        "  x DUPLICATE_KEY k: claimed by a\\x1b[2J.yaml",
        "      and b\\x07.yaml",
        "      and more",
    ]
    assert not set("\x1b\r\x07") & set("".join(lines))


@pytest.mark.parametrize(
    "char, spelled",
    [
        ("\x85", "\\x85"),          # NEL, a line break to a terminal and to str.splitlines
        ("\x9b", "\\x9b"),          # the one-byte form of ESC [
        ("\u2028", "\\u2028"),      # LINE SEPARATOR
        ("\u202e", "\\u202e"),      # RIGHT-TO-LEFT OVERRIDE, which reorders what follows on screen
        ("\ud800", "\\ud800"),      # an unpaired surrogate, which cannot be printed at all
    ],
)
def test_control_characters_beyond_ascii_are_escaped_too(char, spelled):
    line = describe_op(DeleteNode(f"a{char}b"))

    assert line == f"- (a{spelled}b)"
