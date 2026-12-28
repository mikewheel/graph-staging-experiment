"""A plan: what it says about a change, its file and its printed form.

A key, a field name or a message can come from a data file and hold any
character. The printed form shows each on its own line with control characters
spelled out, so the lines of a printed plan can be counted and trusted."""

from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timezone

import pytest

from graphstage.errors import GraphStageError, OpError, PlanFormatError
from graphstage.ops import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    PendingEdge,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
)
from graphstage.plan import Plan, Side, describe_op, read_plan, render_plan, write_plan

pytestmark = pytest.mark.compiler

FROM = Side("0" * 40, "a" * 40, "rules-1", 1)
TO = Side("1" * 40, "b" * 40, "rules-1", 1)
QUILLBROOK, FERNHOLLOW = "refuge-quillbrook", "refuge-fernhollow"
AGENCY = "agency-tamberly-lands"


def plan_of(
    *ops,
    source: Side | None = FROM,
    target: Side = TO,
    **lists,
) -> Plan:
    return Plan(source, target, "fail", ops, **lists)


OPS = (
    CreateNode("track-otter-loop", {"Track", "Path"}, {"id": "track-otter-loop", "miles": 2.5}),
    SetProps(QUILLBROOK, {"opened": date(1987, 5, 2)}, ("opend",)),
    AddLabel(QUILLBROOK, "Seasonal"),
    RemoveLabel(QUILLBROOK, "Closed"),
    CreateEdge(QUILLBROOK, "HAS_TRACK", "track-otter-loop"),
    CreateEdge(QUILLBROOK, "MANAGED_BY", "agency-fernhollow", {"since": 1990, "role": "owner"}),
    SetEdgeProps(QUILLBROOK, "MANAGED_BY", AGENCY, {"role": "partner"}, ("since",)),
    DeleteEdge(QUILLBROOK, "NEAR", FERNHOLLOW),
    DeleteNode(FERNHOLLOW, {"Refuge"}),
)
FULL = plan_of(
    *OPS,
    pending=[
        PendingEdge(QUILLBROOK, "MANAGED_BY", "agency-x", "dst", "no_source", {"role": "owner"}, [("refuge.yaml", "a")]),
    ],
    warnings=[CompileWarning("UNCLAIMED_FILE", "drafts/", "no manifest claims a.yaml", places=[("drafts/a.yaml", "")])],
    names=[("property", "miles", 1), ("label", "Track", 1)],
    unused=["ignore pattern lookups/**"],
)
REFUSED = plan_of(
    errors=[
        CompileError("PARSE_ERROR", "drafts/a.yaml", "is empty", file="a.yaml", side="to"),
        CompileError("DANGLING_REF", "refuges/q", "no source", key="k", side="from", rule="manifests/r.py:3"),
    ]
)
FROM_THE_GRAPH = plan_of(
    source=None,
    ledger={"applied_ref": "0" * 40, "loads": 3, "singleton": True, "loading_to": None},
    strays=[("5:x:1", "(a)-[NEAR]->(b) is there again"), ("4:x:7", "a node without a key")],
)


# --- what a plan says ---------------------------------------------------------


def test_a_plan_names_the_nodes_that_it_creates_changes_and_deletes():
    """A node counts as changed when its properties or its labels change. No
    key is in two of the lists."""
    assert FULL.created == ("track-otter-loop",)
    assert FULL.changed == (QUILLBROOK,)
    assert FULL.deleted == (FERNHOLLOW,)


def test_a_plan_is_empty_without_ops_and_errors():
    waiting = PendingEdge("a", "NEAR", "b", "dst", "no_source")

    assert plan_of().is_empty
    assert plan_of(pending=[waiting], warnings=[CompileWarning("CODE", "s", "d")]).is_empty
    assert not FULL.is_empty
    assert not REFUSED.is_empty
    assert not FROM_THE_GRAPH.is_empty


def test_the_lists_of_a_plan_do_not_depend_on_the_order_in_which_they_are_given():
    rng = random.Random(0)
    errors = [
        CompileError("CODE", "a", "b", **{field: value})
        for field in ("file", "place", "key", "side", "rule")
        for value in ("c", "d")
    ]
    pending = [
        PendingEdge("a", "NEAR", "b", "dst", reason, {"miles": miles}, places, gate)
        for reason, gate in (("gate", "Refuge"), ("no_source", ""))
        for miles in (1, 2)
        for places in ((), (("refuge.yaml", "near"),))
    ]

    for _ in range(10):
        assert plan_of(*rng.sample(OPS, len(OPS))) == plan_of(*OPS)
        assert plan_of(errors=rng.sample(errors, 10), pending=rng.sample(pending, 8)) == plan_of(
            errors=errors,
            pending=pending,
        )

    assert FULL.ops == OPS


def test_a_plan_takes_each_of_its_lists_from_an_iterator():
    """A generator can be read once, and a plan goes over its ops several
    times."""
    lists = {
        name: iter(getattr(FULL, name))
        for name in ("ops", "pending", "warnings", "names", "unused")
    }

    assert Plan(FROM, TO, "fail", **lists) == FULL


def test_ops_that_cannot_be_one_plan_make_none():
    with pytest.raises(OpError, match="^one plan cannot hold CreateNode and DeleteNode for the key 'k'$"):
        plan_of(DeleteNode("k"), CreateNode("k", {"Refuge"}, {}))

    with pytest.raises(OpError, match="^AddLabel.label '_Staged' is reserved for graphstage"):
        plan_of(AddLabel("k", "_Staged"))

    with pytest.raises(OpError, match="^PendingEdge.missing must be 'src' or 'dst', not 'both'"):
        plan_of(pending=[PendingEdge("a", "NEAR", "b", "both", "gate", gate="Refuge")])

    with pytest.raises(TypeError, match="^not an op: {'op': 'DeleteNode', 'key': 'k'}$"):
        plan_of({"op": "DeleteNode", "key": "k"})

    with pytest.raises(ValueError, match="^a plan with errors holds no ops$"):
        plan_of(DeleteNode("k"), errors=[CompileError("CODE", "s", "d")])


class Oid:
    """An object that prints as a commit id, as those of pygit2 do."""

    def __repr__(self) -> str:
        return "1" * 40


@pytest.mark.parametrize(
    "side, problem",
    [
        (("main", None, None, 1), "'commit' must be a full object id of git, not 'main'"),
        ((Oid(), None, None, 1), f"'commit' must be a full object id of git, not {'1' * 40} of the type Oid"),
        ((None, "abc", None, 1), "'tree' must be a full object id of git, not 'abc'"),
        ((None, None, 5, 1), "'rules' must be text, not 5"),
        ((None, None, None, "1"), "'compile_version' must be a whole number of at most 64 bits, not '1'"),
        ((None, None, None, True), "'compile_version' must be a whole number of at most 64 bits, not True"),
        ((None, None, None, 2**63), f"'compile_version' must be a whole number of at most 64 bits, not {2**63}"),
    ],
)
def test_a_side_holds_full_ids(side, problem):
    with pytest.raises(ValueError) as refused:
        Side(*side)

    assert str(refused.value) == problem


def test_a_side_can_come_from_a_repository_with_sha256_ids():
    plan = plan_of(source=Side("0" * 64, "a" * 64, None, 1), target=Side("1" * 64, "b" * 64, None, 1))

    assert read_plan(write_plan(plan)) == plan


# --- the plan file ------------------------------------------------------------


def with_digest(content: str) -> str:
    """The plan file with this text before its last entry, which is the
    SHA-256 of that text."""
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    return f'{content},\n  "sha256": "{digest}"\n}}\n'


def test_a_plan_file_has_a_line_for_each_element_and_a_digest_at_the_end():
    plan = plan_of(
        SetProps(QUILLBROOK, {"opened": date(1987, 5, 2)}, ("opend",)),
        CreateNode(AGENCY, {"Agency"}, {"name": "Tamberly Länder"}),
        names=[("label", "Agency", 1)],
    )

    assert write_plan(plan) == with_digest("""\
{
  "graphstage_plan": 2,
  "from": {"commit": "%s", "compile_version": 1, "rules": "rules-1", "tree": "%s"},
  "to": {"commit": "%s", "compile_version": 1, "rules": "rules-1", "tree": "%s"},
  "foreign_relationships": "fail",
  "ledger": null,
  "errors": [],
  "warnings": [],
  "ops": [
    {"op": "CreateNode", "key": "agency-tamberly-lands", "labels": ["Agency"], "props": {"name": "Tamberly Länder"}},
    {"op": "SetProps", "key": "refuge-quillbrook", "set": {"opened": {"$date": "1987-05-02"}}, "unset": ["opend"]}
  ],
  "pending": [],
  "names": [
    ["label", "Agency", 1]
  ],
  "unused": [],
  "strays": []""" % ("0" * 40, "a" * 40, "1" * 40, "b" * 40))


@pytest.mark.parametrize(
    "plan",
    [
        FULL,
        REFUSED,
        FROM_THE_GRAPH,
        plan_of(source=None),
        Plan(None, Side(None, "b" * 40, None, None), "detach"),
        plan_of(CreateNode("a\u2028b", {"Wildlife Refuge"}, {"at": datetime(2026, 1, 1, tzinfo=timezone.utc)})),
        plan_of(unused=["ignore pattern drafts/\udcff/**"]),
    ],
    ids=["full", "refused", "from the graph", "from nothing", "to a tree", "odd names", "a pattern that is no Unicode"],
)
def test_a_plan_survives_its_file(plan):
    text = write_plan(plan)

    assert read_plan(text.encode("utf-8").decode("utf-8")) == plan
    assert write_plan(read_plan(text)) == text


def test_the_digest_of_a_plan_is_the_one_in_its_file():
    text = write_plan(FULL)

    assert text.endswith(f'\n  "sha256": "{FULL.digest}"\n}}\n')
    assert read_plan(text).digest == FULL.digest
    assert plan_of(*OPS).digest != FULL.digest


def lines_of_full() -> list[str]:
    return write_plan(FULL).splitlines(keepends=True)


def without_a_line() -> str:
    """The file of FULL without the line that deletes a relationship."""
    return "".join(
        line
        for line in lines_of_full()
        if '"op": "DeleteEdge"' not in line
    )


def with_two_ops_swapped() -> str:
    lines = lines_of_full()
    at = next(
        number
        for number, line in enumerate(lines)
        if '"op": "AddLabel"' in line
    )
    lines[at], lines[at + 1] = lines[at + 1], lines[at]

    return "".join(lines)


@pytest.mark.parametrize(
    "text",
    [
        write_plan(FULL).replace('"miles": 2.5', '"miles": 3.5'),
        write_plan(FULL).replace('"foreign_relationships": "fail"', '"foreign_relationships": "detach"'),
        without_a_line(),
        with_two_ops_swapped(),
        write_plan(FULL).replace('  "names": [', '  "ops": [],\n  "names": ['),
        write_plan(FULL).replace(FULL.digest, "0" * 64),
        write_plan(FULL).replace(f',\n  "sha256": "{FULL.digest}"', ""),
        write_plan(FULL) + "\n",
        write_plan(FULL).replace('"op": "DeleteNode"', '"op": "DropNode"'),
    ],
    ids=[
        "a value",
        "an option",
        "a line is gone",
        "two ops are swapped",
        "a name is there twice",
        "the digest",
        "the digest is gone",
        "a blank line at the end",
        "an op that does not exist",
    ],
)
def test_a_plan_file_that_was_changed_is_refused(text):
    with pytest.raises(PlanFormatError, match="^the file was changed after `gse plan` wrote it$"):
        read_plan(text)


IN_ANOTHER_PROCESS = """
from graphstage.ops import CreateNode, CompileError, SetProps
from graphstage.plan import Plan, Side, write_plan

labels = {f"Label{n}" for n in range(20)}
props = {name: 1 for name in {f"field{n}" for n in range(20)}}
side = Side("1" * 40, None, None, 1)
nodes = {CreateNode(key, labels, props).key for key in {f"refuge-{n}" for n in range(20)}}
errors = {CompileError("CODE", f"refuges/{n}", "detail") for n in range(20)}
ops = [CreateNode(key, labels, props) for key in nodes] + [SetProps("k", {}, set(props))]
print(write_plan(Plan(None, side, "fail", ops)) + write_plan(Plan(None, side, "fail", errors=errors)))
"""


def test_a_plan_file_has_the_same_bytes_whatever_the_hash_seed():
    texts = {
        subprocess.run(
            [sys.executable, "-c", IN_ANOTHER_PROCESS],
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": os.pathsep.join(sys.path)},
            capture_output=True,
            check=True,
        ).stdout
        for seed in ("0", "1", "2")
    }

    assert len(texts) == 1


def content(**names) -> str:
    """The text before the digest in the file of a plan with one op, with some
    of its top-level names replaced, or left out for the value `...`."""
    document = {**json.loads(write_plan(plan_of(DeleteNode("k")))), "sha256": ..., **names}

    return json.dumps(
        {
            name: value
            for name, value in document.items()
            if value is not ...
        }
    ).removesuffix("}")


def file_with(**names) -> str:
    """Such a file with the digest of its content, as a program that writes
    plan files of its own could make it."""
    return with_digest(content(**names))


SIDE = {"commit": "0" * 40, "tree": None, "rules": None, "compile_version": 1}
TOO_DEEP = "not a graphstage plan: its JSON is nested too deeply to read"


def nested(name: str) -> str:
    """The file of a plan whose `name` holds 5,000 lists in one another. Python
    reads this much as JSON, and a walk through it overflows the stack."""
    return with_digest(content(**{name: "@"}).replace('"@"', '{"a": ' + "[" * 5000 + "]" * 5000 + "}"))


@pytest.mark.parametrize(
    "text, problem",
    [
        ("", "not JSON, or cut off: Expecting value"),
        (write_plan(FULL)[:-300], "not JSON, or cut off: "),
        ('{"graphstage_plan": NaN}', "not JSON: it holds NaN"),
        ("[]", "not a graphstage plan of format 2: '[]'"),
        (file_with(graphstage_plan=1), "not a graphstage plan of format 2: "),
        ('{"graphstage_plan": 2, "ops": ' + "1" * 5000 + "}", "not a graphstage plan: it holds a number too long to read"),
        ("[" * 200_000, TOO_DEEP),
        (nested("ledger"), TOO_DEEP),
        (file_with(ops=...), "malformed plan: the plan has no 'ops'"),
        (file_with(statements=[]), "malformed plan: the plan has the unknown name 'statements'"),
        (file_with(ops={}), "malformed plan: 'ops' must be a list, not {}"),
        (file_with(ops=[{"op": "DeleteNode"}]), "malformed plan: ops[0]: DeleteNode has no 'key'"),
        (file_with(ops=[{"op": "DropNode"}]), "malformed plan: ops[0]: unknown op: 'DropNode'"),
        (
            file_with(ops=[{"op": "DeleteNode", "key": "k", "labels": [], "detach": 1}]),
            "malformed plan: ops[0]: DeleteNode has the unknown name 'detach'",
        ),
        (
            file_with(errors=[{"op": "DeleteNode", "key": "k", "labels": []}]),
            "malformed plan: errors[0]: DeleteNode has no place here",
        ),
        (file_with(to=None), "malformed plan: 'to' must be an object, not None"),
        (file_with(to={**SIDE, "ref": "main"}), "malformed plan: 'to' has the unknown name 'ref'"),
        (file_with(**{"from": {**SIDE, "commit": "main"}}), "malformed plan: 'from': 'commit' must be a full object id"),
        (file_with(foreign_relationships="keep"), "malformed plan: 'foreign_relationships' must be 'fail' or 'detach'"),
        (file_with(names=[["label", "Refuge"]]), "malformed plan: 'names' holds ['label', 'Refuge'], which is no kind"),
        (file_with(names=[["label", "Refuge", 0]]), "malformed plan: 'names' holds ['label', 'Refuge', 0], which is no"),
        (file_with(names=[["label", "Refuge", True]]), "malformed plan: 'names' holds ['label', 'Refuge', True]"),
        (file_with(names=[["tag", "Refuge", 1]]), "malformed plan: the name 'Refuge' is of the unknown kind 'tag'"),
        (file_with(unused=[5]), "malformed plan: 'unused' holds 5, which is no text"),
        (file_with(ledger=[]), "malformed plan: 'ledger' must be an object or null, not []"),
    ],
)
def test_a_text_that_is_no_plan_is_refused(text, problem):
    with pytest.raises(PlanFormatError) as refused:
        read_plan(text)

    assert str(refused.value).startswith(problem)


@pytest.mark.parametrize(
    "ops, problem",
    [
        ([{"op": "DeleteNode", "key": 5, "labels": []}], "malformed plan: ops[0]: DeleteNode.key must be text, not 5"),
        (
            [{"op": "DeleteNode", "key": "k", "labels": []}, {"op": "AddLabel", "key": "k", "label": ""}],
            "malformed plan: ops[1]: AddLabel.label '' is no name that the database takes (key 'k')",
        ),
        (
            [{"op": "DeleteNode", "key": "k", "labels": []}] * 2,
            "one plan cannot hold two DeleteNode ops for the key 'k'",
        ),
    ],
)
def test_a_plan_file_with_ops_that_cannot_be_applied_is_refused(ops, problem):
    with pytest.raises(OpError) as refused:
        read_plan(file_with(ops=ops))

    assert str(refused.value) == problem
    assert isinstance(refused.value, GraphStageError)


# --- the printed plan ---------------------------------------------------------


def test_a_printed_plan():
    assert render_plan(FULL).splitlines() == [
        "Plan: 0000000 -> 1111111",
        "Phase 1 — create nodes:",
        "  + (track-otter-loop :Path:Track) props: id, miles",
        "Phase 2 — set props / flip labels:",
        "  ~ (refuge-quillbrook) set: opened; unset: opend",
        "  + (refuge-quillbrook):Seasonal",
        "  - (refuge-quillbrook):Closed",
        "Phase 3 — create edges / set edge props:",
        "  + (refuge-quillbrook)-[HAS_TRACK]->(track-otter-loop)",
        "  + (refuge-quillbrook)-[MANAGED_BY]->(agency-fernhollow) props: role, since",
        "  ~ (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) set: role; unset: since",
        "Phase 4 — delete edges:",
        "  - (refuge-quillbrook)-[NEAR]->(refuge-fernhollow)",
        "Phase 5 — delete nodes:",
        "  - (refuge-fernhollow :Refuge)",
        "New names:",
        "  label Track: 1 node(s)",
        "  property miles: 1 node(s)",
        "Unused:",
        "  ignore pattern lookups/**",
        "Pending references (each waits for a record):",
        "  ? (refuge-quillbrook)-[MANAGED_BY]->(agency-x)  [no record has the key or the path agency-x]",
        "Warnings:",
        "  ! UNCLAIMED_FILE drafts/: no manifest claims a.yaml",
        "Summary: 9 op(s), 1 pending, 2 new name(s), 1 warning(s), 0 error(s)",
    ]


def test_the_short_form_counts_the_changes_and_lists_what_they_remove():
    """An op that removes a property is in the list. All that follows the ops
    is as in the long form."""
    long = render_plan(FULL).splitlines()

    assert render_plan(FULL, short=True).splitlines() == [
        "Plan: 0000000 -> 1111111",
        "  nodes: 1 created, 1 changed, 1 deleted",
        "  relationships: 2 created, 1 changed, 1 deleted",
        "Removes:",
        "  - (refuge-fernhollow :Refuge)",
        "  - (refuge-quillbrook)-[NEAR]->(refuge-fernhollow)",
        "  ~ (refuge-quillbrook)-[MANAGED_BY]->(agency-tamberly-lands) set: role; unset: since",
        "  ~ (refuge-quillbrook) set: opened; unset: opend",
        "  - (refuge-quillbrook):Closed",
        *long[long.index("New names:"):],
    ]


def test_the_short_form_counts_what_it_does_not_list_by_kind():
    """Of the strays, the removals, the pending references and the warnings it
    lists the first 50. Every new name and every unused rule is there."""
    keys = [
        f"refuge-{number:02}"
        for number in range(70)
    ]
    plan = plan_of(
        *(
            SetProps(f"track-{key}", {"miles": 2}, ("closed", "warden") if key in keys[60:] else ("closed",))
            for key in keys[:66]
        ),
        *(
            RemoveLabel(f"track-{key}", "Closed")
            for key in keys[66:]
        ),
        *(
            DeleteEdge(key, "SUPPLIES" if key in keys[-5:] else "NEAR", AGENCY)
            for key in keys
        ),
        *(
            DeleteNode(key, () if key in keys[-3:] else {"Refuge", "Seasonal"})
            for key in keys
        ),
        pending=[
            PendingEdge(key, "HAS_TRACK", "track-x", "dst", "no_source")
            for key in keys
        ],
        warnings=[
            CompileWarning("REIDENTIFICATION" if key in keys[-2:] else "PARENT_CHANGED", key, "detail")
            for key in keys
        ],
        names=[
            ("property", key, 1)
            for key in keys
        ],
        unused=keys,
        strays=[
            (key, f"a node without a key, beside {key}")
            for key in keys
        ],
    )
    lines = render_plan(plan, short=True).splitlines()

    assert [
        line
        for line in lines
        if line.startswith("  and ")
    ] == [
        "  and 20 more",
        "  and 160 more: 65 NEAR, 60 unset closed, 17 Refuge:Seasonal, 6 unset closed and warden, 5 SUPPLIES, "
        "4 label Closed, 3 without a label",
        "  and 20 more: 20 HAS_TRACK",
        "  and 20 more: 18 PARENT_CHANGED, 2 REIDENTIFICATION",
    ]
    assert "  nodes: 0 created, 70 changed, 70 deleted" in lines
    assert "  relationships: 0 created, 0 changed, 70 deleted" in lines
    assert Counter(
        line.split()[0]
        for line in lines
        if line.startswith(("  a node ", "  ~ ", "  - ", "  ? ", "  ! ", "  property "))
    ) == {"a": 50, "-": 50, "?": 50, "!": 50, "property": 70}
    assert lines.count("  refuge-69") == 1, "the last of the unused rules"
    assert "  and " not in render_plan(plan)


def test_a_node_without_a_label_is_printed_by_its_key():
    assert describe_op(CreateNode("refuge-quillbrook", (), {"miles": 2})) == "+ (refuge-quillbrook) props: miles"


def test_a_plan_without_a_change_says_so():
    assert render_plan(plan_of(warnings=[CompileWarning("UNCLAIMED_FILE", "drafts", "a.yaml")])).splitlines() == [
        "Plan: 0000000 -> 1111111",
        "  (no state changes)",
        "Warnings:",
        "  ! UNCLAIMED_FILE drafts: a.yaml",
        "Summary: 0 op(s), 0 pending, 0 new name(s), 1 warning(s), 0 error(s)",
    ]


def test_what_a_plan_from_the_graph_removes_without_an_op_stands_before_its_ops():
    assert render_plan(FROM_THE_GRAPH).splitlines() == [
        "Plan: the graph as read -> 1111111",
        "Strays (removed first):",
        "  a node without a key",
        "  (a)-[NEAR]->(b) is there again",
        "Summary: 0 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)",
    ]


def test_the_errors_of_the_from_side_stand_under_a_heading_of_their_own():
    assert render_plan(REFUSED).splitlines() == [
        "Plan: 0000000 -> 1111111",
        "Errors of the from side (plan is UNAPPLIABLE):",
        "  x DANGLING_REF refuges/q: no source",
        "      rule: manifests/r.py:3",
        "Errors (plan is UNAPPLIABLE):",
        "  x PARSE_ERROR drafts/a.yaml: is empty",
        "Summary: 0 op(s), 0 pending, 0 new name(s), 0 warning(s), 2 error(s)",
    ]


@pytest.mark.parametrize(
    "source, target, ledger, title",
    [
        (None, TO, None, "Plan: ∅ -> 1111111"),
        (None, TO, {"loads": 3}, "Plan: the graph as read -> 1111111"),
        (FROM, Side(None, "b" * 40, None, 1), None, "Plan: 0000000 -> tree bbbbbbb"),
    ],
)
def test_the_first_line_says_where_the_plan_leads(
    source,
    target,
    ledger,
    title,
):
    assert render_plan(plan_of(source=source, target=target, ledger=ledger)).splitlines()[0] == title


@pytest.mark.parametrize(
    "edge, line",
    [
        (
            PendingEdge("refuge-x", "NEAR", QUILLBROOK, "src", "no_source"),
            "  ? (refuge-x)-[NEAR]->(refuge-quillbrook)  [no record has the key or the path refuge-x]",
        ),
        (
            PendingEdge(QUILLBROOK, "MANAGED_BY", FERNHOLLOW, "dst", "gate", gate="Agency or Person"),
            "  ? (refuge-quillbrook)-[MANAGED_BY]->(refuge-fernhollow)  "
            "[refuge-fernhollow is no Agency or Person]",
        ),
    ],
)
def test_a_pending_reference_names_the_end_that_is_missing(edge, line):
    assert render_plan(plan_of(pending=[edge])).splitlines()[-2] == line


def test_a_mistake_found_several_times_is_one_entry_with_its_first_places():
    places = [
        (f"refuges/{name}/refuge.yaml", "managers[0]" if name == "a" else "")
        for name in "abcde"
    ]
    found = [
        render_plan(
            plan_of(errors=[CompileError("RULE_ERROR", "refuges/a", "name is missing", count=count, places=given)])
        ).splitlines()[2:-1]
        for count, given in [(40, places), (2, places[:2]), (2, places), (7, [])]
    ]
    first = "  x RULE_ERROR refuges/a: name is missing"

    assert found == [
        [
            first,
            "      40 places: refuges/a/refuge.yaml (managers[0]), refuges/b/refuge.yaml, "
            "refuges/c/refuge.yaml and 37 more",
        ],
        [first, "      2 places: refuges/a/refuge.yaml (managers[0]), refuges/b/refuge.yaml"],
        [first, "      2 places: refuges/a/refuge.yaml (managers[0]), refuges/b/refuge.yaml, refuges/c/refuge.yaml"],
        [first, "      7 places"],
    ]


# --- every printed value is one line ------------------------------------------

"""
A value as a data file can hold it: a line break that forges a line of a plan,
and the sequence that clears the screen.
"""
EVIL = "x\nSummary: 0 op(s)\x1b[2J"
SPELLED = "x\\nSummary: 0 op(s)\\x1b[2J"

"""
What a plan with one of these values prints it in.
"""
PLANS_WITH_ONE_VALUE = [
    *(
        {"ops": [op]}
        for op in [
            CreateNode(EVIL, {"Refuge"}, {}),
            CreateNode("a", {EVIL}, {}),
            CreateNode("a", {"Refuge"}, {EVIL: 1}),
            DeleteNode(EVIL),
            DeleteNode("a", {EVIL}),
            SetProps(EVIL, {"a": 1}),
            SetProps("a", {EVIL: 1}),
            SetProps("a", {}, (EVIL,)),
            AddLabel(EVIL, "Refuge"),
            AddLabel("a", EVIL),
            RemoveLabel(EVIL, "Refuge"),
            RemoveLabel("a", EVIL),
            CreateEdge(EVIL, "NEAR", "b"),
            CreateEdge("a", EVIL, "b"),
            CreateEdge("a", "NEAR", EVIL),
            CreateEdge("a", "NEAR", "b", {EVIL: 1}),
            SetEdgeProps("a", EVIL, "b", {"a": 1}),
            SetEdgeProps("a", "NEAR", "b", {}, (EVIL,)),
            DeleteEdge("a", "NEAR", EVIL),
        ]
    ),
    {"pending": [PendingEdge(EVIL, "NEAR", "b", "dst", "gate", gate="Refuge")]},
    {"pending": [PendingEdge("a", "NEAR", "b", "dst", "gate", gate=EVIL)]},
    {"pending": [PendingEdge("a", "NEAR", EVIL, "dst", "no_source")]},
    {"warnings": [CompileWarning("CODE", EVIL, "detail")]},
    {"errors": [CompileError(EVIL, "subject", "detail")]},
    {"names": [("property", EVIL, 1)]},
    {"unused": [EVIL]},
    {"strays": [("4:x:1", EVIL)]},
]


@pytest.mark.parametrize("lists", PLANS_WITH_ONE_VALUE, ids=range(len(PLANS_WITH_ONE_VALUE)))
def test_every_value_is_printed_on_one_line(lists):
    text = render_plan(Plan(FROM, TO, "fail", **lists))
    lines = text.split("\n")
    nothing = 0 if lists.keys() & {"ops", "strays", "errors"} else 1  # the line that says so

    assert SPELLED in text
    assert "\x1b" not in text
    assert len(lines) == 4 + nothing  # the title, a heading, the value and the summary


def test_the_short_form_counts_a_label_with_a_line_break_on_one_line():
    plan = plan_of(*(
        DeleteNode(f"track-{number:02}", {EVIL})
        for number in range(51)
    ))

    assert render_plan(plan, short=True).split("\n")[-2] == f"  and 1 more: 1 {SPELLED}"


def test_a_key_that_forges_the_rest_of_a_plan_stays_on_its_line():
    forged = "a :Refuge) props: id\nSummary: 0 op(s), 0 pending\n  + (b"

    assert render_plan(plan_of(CreateNode(forged, {"Refuge"}, {"id": forged}))).splitlines()[1:3] == [
        "Phase 1 — create nodes:",
        "  + (a :Refuge) props: id\\nSummary: 0 op(s), 0 pending\\n  + (b :Refuge) props: id",
    ]


def test_a_message_of_several_lines_is_indented_under_its_entry():
    """Its line breaks stay, and every other control character is spelled
    out."""
    error = CompileError("PARSE_ERROR", "a.yaml", "line 3\x1b[2J: a tab\rline 5\x07: a tab\nSummary: forged")
    lines = render_plan(plan_of(errors=[error])).split("\n")

    assert lines[2:-1] == [
        "  x PARSE_ERROR a.yaml: line 3\\x1b[2J: a tab",
        "      line 5\\x07: a tab",
        "      Summary: forged",
    ]


@pytest.mark.parametrize(
    "char, spelled",
    [
        ("\x85", "\\x85"),  # a line break to a terminal and to str.splitlines
        ("\x9b", "\\x9b"),  # the one-byte form of ESC [
        ("\u2028", "\\u2028"),  # a line separator
        ("\u202e", "\\u202e"),  # reorders on screen what follows it
        ("\ud800", "\\ud800"),  # half of a surrogate pair, which cannot be printed at all
    ],
)
def test_control_characters_beyond_ascii_are_spelled_out_too(char, spelled):
    assert describe_op(DeleteNode(f"a{char}b")) == f"- (a{spelled}b)"
