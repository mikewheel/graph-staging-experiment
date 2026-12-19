"""What `gse plan` prints for a plan.

A key, a field name or a reference comes from a data file and may hold any
character. The rendering prints each one on its own line with control
characters escaped, so the lines of a printed plan can be counted and
trusted.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    PendingEdge,
    Plan,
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

