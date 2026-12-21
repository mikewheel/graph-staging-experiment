"""Input rules and manifest loading (SPEC §1.1, §1.3, §2).

The edge cases the demo repository has no commit for: which files are
candidates, what is refused, what is ignored, and what the defaults of a
manifest do. Each test builds a small repository of one commit with
tests/support/compiler_harness.mini_repo and calls `materialize`, or
`compile_delta` where the errors inside a changeset matter."""

from __future__ import annotations

import inspect
import json
import sys

import pytest

from graphstage import (
    CompileFailed,
    EdgeRule,
    FileContext,
    NodeManifest,
    NodeRecord,
    Snapshot,
    build_plan,
    compile_delta,
    compile_errors,
    git_delta,
    materialize,
    pending_edges,
    state_ops,
)
from graphstage.manifest import MAX_NESTING, MAX_VALUES, _parse
from tests.support.compiler_harness import compile_pair, mini_repo, raw_repo

pytestmark = pytest.mark.compiler

THINGS_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

# A declared rule with no on_missing: the default fails the compile (SPEC §2.3).
LINKED_THINGS_PY = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams")]

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

TEAMS_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''


# No identity proposal: a matching file is keyed by its path.
BARE_PY = '''\
from graphstage import NodeManifest


class Bare(NodeManifest):
    label = "Bare"

    def matches(self, ctx):
        return ctx.path.startswith("bare/")
'''


def single_error(repo, ref) -> "CompileError":
    """Materialize must fail with exactly one CompileError; return it."""
    with pytest.raises(CompileFailed) as exc_info:
        materialize(repo, ref)

    assert len(exc_info.value.errors) == 1

    return exc_info.value.errors[0]


# --- what is (and is not) a candidate file (§1.3) -----------------------------


def test_non_candidate_files_are_invisible(tmp_path):
    """Candidate data files = tree paths matching .ya?ml/.json outside
    manifests/. Everything else is invisible — no node, no error. A stray
    README cannot detonate a path-based predicate."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n",
            "README.md": "# not data\n",
            "things/notes.txt": "not data either\n",
            "Makefile": "all:\n\ttrue\n",
        },
    )
    snap = materialize(repo, head)
    assert set(snap.nodes) == {"a"}


def test_a_data_file_name_ends_with_its_extension(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n",
            "things/b.yaml\n": "id: b\n",
            "things/c.yaml.bak": "id: c\n",
        },
    )

    assert set(materialize(repo, head).nodes) == {"a"}


def test_unmatched_candidate_is_silently_ignored(tmp_path):
    """A candidate matching ZERO manifests is silently ignored — not a
    node, not a warning."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n",
            "elsewhere/b.yaml": "id: b\n",
        },
    )
    snap = materialize(repo, head)
    assert set(snap.nodes) == {"a"}


def test_json_candidates_are_nodes_too(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.json": '{"id": "a", "size": 3}\n',
        },
    )
    snap = materialize(repo, head)
    assert snap.nodes["a"].props == {"id": "a", "size": 3}


def test_a_json_file_is_read_as_json(tmp_path):
    """What `json.dumps` writes is what the node holds: exponent numbers are
    floats, an escaped surrogate pair is one character, and U+2028 inside a
    string stays where it is."""
    record = {
        "id": "sensor-7",
        "tolerance": 1e-05,
        "max_count": 1e16,
        "note": "shipped \U0001F600",
        "text": "x \u2028 y",
        "k" * 1100: 1,
    }
    files = {
        "manifests/things.py": THINGS_PY,
        "things/escaped.json": json.dumps(record, indent="\t"),
        "things/literal.json": json.dumps(record | {"id": "sensor-8"}, ensure_ascii=False),
    }
    repo, _, head = mini_repo(tmp_path, files)

    nodes = materialize(repo, head).nodes

    assert nodes["sensor-7"].props == record
    assert nodes["sensor-8"].props == record | {"id": "sensor-8"}
    assert type(nodes["sensor-7"].props["max_count"]) is float


@pytest.mark.parametrize(
    "body",
    [
        "",                          # an empty file has no fields, as in YAML
        "\ufeff{}\n",                # a byte-order mark before the object
        "null\n",
    ],
)
def test_a_json_file_with_no_fields_is_a_bare_node(tmp_path, body):
    repo, _, head = mini_repo(tmp_path, {"manifests/bare.py": BARE_PY, "bare/a.json": body})

    assert materialize(repo, head).nodes["bare/a.json"].props == {}


@pytest.mark.parametrize(
    "body",
    [
        "{id: a}\n",                           # YAML flow syntax
        "id: a\n",                             # YAML
        '{"id": "a"} # trailing comment\n',
        '{"id": "a", "name": "one", "name": "two"}\n',
        '{"id": "a", "ratio": NaN}\n',
        '{"id": "a", "big": 1E400}\n',         # reads as infinity
        '{"id": "a", "v": ' + "[" * 100000 + "]" * 100000 + "}\n",
        '["id", "a"]\n',
    ],
)
def test_a_json_file_that_is_not_one_flat_json_object_is_a_parse_error(
    tmp_path,
    body,
):
    repo, _, head = mini_repo(
        tmp_path, {"manifests/things.py": THINGS_PY, "things/a.json": body}
    )

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.json")


# --- loud refusals: PARSE_ERROR (§1.3) ----------------------------------------


def test_reserved_key_property_is_a_parse_error(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: a\n_key: sneaky\n"},
    )
    error = single_error(repo, head)
    assert error.code == "PARSE_ERROR"
    assert error.subject == "things/a.yaml"
    assert "_key" in error.detail


@pytest.mark.parametrize(
    "body",
    [
        "id: a\ntags: [x, y]\n",          # list value
        "id: a\nmeta:\n  nested: true\n",  # map value
        "id: a\nnickname:\n",              # null value — not a Scalar
        "- just\n- a\n- list\n",           # non-mapping top level
        "id: [unclosed\n",                 # unparseable
        "id: a\nscore: .nan\n",            # NaN breaks value equality — refused
        "id: a\nname: one\nname: two\n",   # a field spelled twice — YAML would keep the last
        'id: a\n"": anonymous\n',          # an empty field name is not a property name
        'id: a\n"a\\0b": 1\n',             # nor is one that holds a NUL
        "id: a\nsize: 9223372036854775808\n",  # one past the largest 64-bit integer
        "id: a\nsize: -9223372036854775809\n",  # one below the smallest
        b"id: a\nname: caf\xe9\n",         # Latin-1 bytes — not UTF-8
    ],
)
def test_non_scalar_or_malformed_content_is_a_parse_error(tmp_path, body):
    """Scalars-only is a declared boundary (§1), enforced loudly rather than
    serialized silently."""
    repo, _, head = mini_repo(
        tmp_path, {"manifests/things.py": THINGS_PY, "things/a.yaml": body}
    )
    error = single_error(repo, head)
    assert error.code == "PARSE_ERROR"
    assert error.subject == "things/a.yaml"


@pytest.mark.parametrize(
    "body",
    [
        "id: a\nshipped: 2024-02-30\n",        # no such day
        "id: a\npart: 1234-56-78\n",           # a part number shaped like a date
        "id: a\nat: 2016-12-31 23:59:60\n",    # a leap second
        "id: a\nn: " + "9" * 5000 + "\n",      # past Python's limit for reading an integer
        "id: a\nn: !!int abc\n",
        "id: a\nn: !!bool maybe\n",
        "id: a\nnote: x\x7fy\n",              # a control character PyYAML refuses to read
    ],
)
def test_a_value_pyyaml_cannot_build_is_a_parse_error(tmp_path, body):
    """PyYAML raises ValueError or KeyError for these. Both compilers report
    the file."""
    files = {"manifests/things.py": THINGS_PY}
    repo, old, new = mini_repo(tmp_path, files | {"things/a.yaml": body}, parent_files=files)

    error = single_error(repo, new)
    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.yaml")
    assert compile_errors(cs) == [error]


@pytest.mark.parametrize(
    ("body", "found"),
    [
        ("id: a\nmeta: !!map none\n", "scalar"),
        ("id: a\ntags: !!set [x, y]\n", "sequence"),
    ],
)
def test_a_mapping_tag_on_another_kind_of_value_is_reported_as_yaml_reports_it(
    tmp_path,
    body,
    found,
):
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, "things/a.yaml": body})

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.yaml")
    assert f"expected a mapping node, but found {found}" in error.detail


@pytest.mark.parametrize(
    "path, body",
    [
        ("things/a.yaml", b"id: a\nname: caf\xe9\n"),
        ("things/a.json", b'{"id": "a", "name": "caf\xe9"}\n'),
    ],
)
def test_content_that_is_not_utf8_is_reported_as_such(tmp_path, path, body):
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, path: body})

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", path)
    assert "not valid UTF-8" in error.detail


@pytest.mark.parametrize(
    "path, body, named",
    [
        ("things/a.yaml", 'id: a\nnote: "ok \\ud83d\\ude00"\n', "'note'"),  # YAML does not pair them
        ("things/a.yaml", 'id: a\n"\\ud800": x\n', "ud800"),
        ("things/a.json", '{"id": "a", "note": "\\ud800"}\n', "'note'"),
        ("things/a.json", '{"id": "a", "\\udfff": 1}\n', "udfff"),
    ],
)
def test_text_with_an_unpaired_surrogate_is_a_parse_error(
    tmp_path,
    path,
    body,
    named,
):
    """An escape can spell half of a surrogate pair. Such a string cannot be
    written to a plan file or stored, and the report of it can."""
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, path: body})

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", path)
    assert named in error.detail
    assert error.detail.encode("utf-8")


def test_a_claimed_file_whose_name_is_not_utf8_is_a_parse_error(tmp_path):
    """Git stores names as bytes. The report spells the stray byte as an
    escape."""
    repo, _, head = raw_repo(
        tmp_path,
        {
            b"bare": {b"Jos\xe9.yaml": b"name: Jose\n"},
            b"manifests": {b"bare.py": BARE_PY.encode()},
        },
    )

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", "bare/Jos\\udce9.yaml")


def test_an_unclaimed_file_whose_name_is_not_utf8_is_ignored(tmp_path):
    repo, _, head = raw_repo(
        tmp_path,
        {
            b"bare": {b"a.yaml": b"name: A\n"},
            b"manifests": {b"bare.py": BARE_PY.encode()},
            b"notes": {b"caf\xe9.yaml": b"name: cafe\n"},
        },
    )

    assert set(materialize(repo, head).nodes) == {"bare/a.yaml"}


@pytest.mark.parametrize(
    "before, after",
    [(None, b"1"), (b"1", b"2"), (b"1", None)],
    ids=["added", "changed", "deleted"],
)
def test_a_range_can_touch_a_file_whose_name_is_not_utf8(
    tmp_path,
    before,
    after,
):
    """pygit2 before 1.20 cannot read such a name in a diff."""

    def tree(photo):
        photos = {b"a.png": b"0"}

        if photo is not None:
            photos[b"caf\xe9.png"] = photo

        return {b"manifests": {b"bare.py": BARE_PY.encode()}, b"photos": photos}

    repo, old, new = raw_repo(tmp_path, tree(after), parent_entries=tree(before))

    assert build_plan(repo, old, new).changeset == []


def test_a_manifest_whose_name_is_not_utf8_is_a_load_error(tmp_path):
    repo, _, head = raw_repo(tmp_path, {b"manifests": {b"caf\xe9.py": BARE_PY.encode()}})

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/caf\\udce9.py")


@pytest.mark.parametrize(
    "body, state",
    [
        ("name: A\n", "absent"),
        ('id: ""\nname: A\n', "blank"),
        ('id: "   "\nname: A\n', "blank"),
    ],
)
def test_an_identity_field_with_no_value_is_refused(tmp_path, body, state):
    """A blank id would key the node as an empty string, and every reference
    left blank would resolve to it."""
    repo, _, head = mini_repo(
        tmp_path, {"manifests/things.py": THINGS_PY, "things/a.yaml": body}
    )

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("MISSING_IDENTITY_FIELD", "things/a.yaml")
    assert f"field 'id' is {state} in the file" in error.detail


@pytest.mark.parametrize(
    "body, said",
    [
        ("id: a\nsize: 0x" + "f" * 4000 + "\n", "field 'size': integer <an integer of 16000 bits> does not fit"),
        ("id: a\nsize: 0b" + "1" * 15000 + "\n", "field 'size': integer <an integer of 15000 bits> does not fit"),
        ("id: a\n? 0x" + "f" * 4000 + "\n: 1\n", "field names must be strings, got <an integer of 16000 bits>"),
        ("id: a\nsize: 0x1" + "0" * 20 + "\n", "field 'size': integer 1208925819614629174706176 does not fit"),
    ],
    ids=["hexadecimal", "binary", "as a field name", "short enough to print"],
)
def test_an_integer_too_long_to_print_is_a_parse_error(tmp_path, body, said):
    """PyYAML reads a hexadecimal or binary integer of any length, and Python
    refuses to print one of more than 4,300 digits. Writing the error message
    raised ValueError."""
    files = {"manifests/things.py": THINGS_PY, "things/a.yaml": "id: a\n"}
    repo, old, new = mini_repo(tmp_path, files | {"things/a.yaml": body}, parent_files=files)

    error = single_error(repo, new)
    (planned,) = compile_errors(
        compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))
    )

    assert error == planned
    assert error.code == "PARSE_ERROR"
    assert said in error.detail


def test_the_largest_64_bit_integers_are_accepted(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\nhigh: 9223372036854775807\nlow: -9223372036854775808\n",
        },
    )

    props = materialize(repo, head).nodes["a"].props

    assert props["high"] == 2**63 - 1 and props["low"] == -(2**63)


# --- content predicates and the files they do not claim (§1.3) ----------------

# Claims a file by path OR by content, like the fixture's People manifest.
BY_CONTENT_PY = THINGS_PY.replace(
    'return ctx.path.startswith("things/")',
    'return ctx.path.startswith("things/") or "serial" in ctx.data()',
)

WORKFLOW_YML = """\
name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
"""


def test_content_predicates_ignore_files_they_do_not_claim(tmp_path):
    """A predicate that reads ctx.data() runs over every YAML and JSON file in
    the repo. Files it does not claim are invisible whatever they hold: a CI
    workflow with lists and nested maps, a multi-document file, a file that
    is not YAML at all."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": BY_CONTENT_PY,
            "things/a.yaml": "id: a\n",
            ".github/workflows/ci.yml": WORKFLOW_YML,
            "deploy/k8s.yaml": "kind: Service\n---\nkind: Deployment\n",
            "notes/broken.yaml": "id: [unclosed\n",
            "notes/release.yaml": "shipped: 2024-02-30\n",
            "package.json": '{"name": "x", "scripts": {"test": "pytest"}}\n',
        },
    )

    assert set(materialize(repo, head).nodes) == {"a"}


def test_a_file_claimed_by_content_must_pass_the_discipline(tmp_path):
    """spare.yaml is outside things/ and has a `serial`, so the manifest
    claims it. Its list value is then a PARSE_ERROR, as it would be for a
    file claimed by path."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": BY_CONTENT_PY,
            "misc/spare.yaml": "id: spare\nserial: 7\ntags: [x, y]\n",
        },
    )

    error = single_error(repo, head)

    assert error.code == "PARSE_ERROR"
    assert error.subject == "misc/spare.yaml"
    assert "tags" in error.detail


MEDDLING_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        data = ctx.data()
        data.pop("kind", None)
        data.setdefault("status", "active")

        return ctx.path.startswith("things/")
'''


def test_a_predicate_cannot_change_a_files_fields(tmp_path):
    """`data()` hands out a copy, so what a predicate does to it stays out of
    the node's properties and out of the next manifest's view of the file."""
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": MEDDLING_PY, "things/a.yaml": "id: a\nkind: person\n"},
    )

    assert materialize(repo, head).nodes["a"].props == {"id": "a", "kind": "person"}


def test_data_reads_as_empty_for_a_file_that_is_not_a_mapping():
    from graphstage import FileContext

    assert FileContext("a.yaml", "id: [unclosed\n").data() == {}
    assert FileContext("a.yaml", "- a\n- list\n").data() == {}
    assert FileContext("a.yaml", "").data() == {}
    assert FileContext("a.yaml", "id: a\ntags: [x]\n").data() == {"id": "a", "tags": ["x"]}


# --- how large a data file may be (§1.3) --------------------------------------


def merged(levels: int) -> str:
    """`id: d` and one field per merge level, each level inside the last. The
    merge keys flatten to plain fields, so the file is a node at any depth
    that can be read."""
    opened = "".join(
        f"{{f{level}: {level}, <<: "
        for level in range(1, levels)
    )

    return f"id: d\n<<: {opened}{{f{levels}: {levels}}}" + "}" * (levels - 1) + "\n"


def nested_lists(path: str, depth: int) -> str:
    """A data file whose `v` field holds `depth` lists, one inside the other."""
    lists = "[" * depth + "]" * depth

    if path.endswith(".json"):
        return f'{{"id": "a", "v": {lists}}}'

    return f"id: a\nv: {lists}\n"


def merge_bomb(levels: int) -> str:
    """A mapping that merges the one before it twice, `levels` times over."""
    lines = ["id: a", "a0: &a0 {k: 0}"]
    lines += [
        f"a{level}: &a{level} {{<<: [*a{level - 1}, *a{level - 1}]}}"
        for level in range(1, levels + 1)
    ]

    return "\n".join(lines) + "\n"


def alias_bomb(levels: int) -> str:
    """A list that holds the one before it twice, `levels` times over, as the
    value of the identity field."""
    lines = ["a0: &a0 [x, x]"]
    lines += [
        f"a{level}: &a{level} [*a{level - 1}, *a{level - 1}]"
        for level in range(1, levels + 1)
    ]

    return "\n".join(lines) + f"\nid: *a{levels}\n"


def at_depth(frames: int, call):
    """Run `call` from `frames` more Python frames down the stack."""
    if frames == 0:
        return call()

    return at_depth(frames - 1, call)


def reading(repo, ref) -> object:
    """What a rebuild makes of the commit: its nodes' fields, or its errors."""
    try:
        snapshot = materialize(repo, ref)
    except CompileFailed as failed:
        return [
            (error.code, error.subject, error.detail)
            for error in failed.errors
        ]

    return {
        key: dict(node.props)
        for key, node in snapshot.nodes.items()
    }


TOO_DEEP = f"nested more than {MAX_NESTING} levels deep"


@pytest.mark.parametrize("levels", [MAX_NESTING - 1, MAX_NESTING, 300, 490])
def test_every_compile_judges_nesting_by_the_same_fixed_limit(
    tmp_path,
    levels,
):
    """The top-level mapping is one level, so `MAX_NESTING - 1` merge levels
    are the most a file can hold. PyYAML reads nesting by recursion, and the
    rebuild, the incremental compile and the full refresh reach it at
    different stack depths: without a fixed limit a file near Python's own
    limit was a node in one and a PARSE_ERROR in another."""
    rules = {"manifests/things.py": THINGS_PY}
    files = rules | {"things/d.yaml": merged(levels)}
    added, old, new = mini_repo(tmp_path / "added", files, parent_files=rules)
    refreshed, was, now = mini_repo(
        tmp_path / "refreshed",
        files,
        parent_files={"manifests/things.py": THINGS_PY + "# reworded\n"},
    )

    rebuilt = reading(added, new)
    incremental = compile_errors(compile_pair(added, old, new))
    full_refresh = compile_errors(compile_pair(refreshed, was, now))

    if levels < MAX_NESTING:
        fields = {"id": "d"} | {
            f"f{level}": level
            for level in range(1, levels + 1)
        }

        assert rebuilt == {"d": fields}
        assert incremental == full_refresh == []
    else:
        assert rebuilt == [("PARSE_ERROR", "things/d.yaml", TOO_DEEP)]
        assert [error.detail for error in incremental] == [TOO_DEEP]
        assert [error.detail for error in full_refresh] == [TOO_DEEP]


@pytest.mark.parametrize("levels", [MAX_NESTING - 1, MAX_NESTING, 300])
def test_what_a_file_reads_as_does_not_depend_on_the_callers_stack(
    tmp_path,
    levels,
):
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": THINGS_PY, "things/d.yaml": merged(levels)},
    )

    assert at_depth(400, lambda: reading(repo, head)) == reading(repo, head)


def test_a_file_read_with_almost_no_stack_left_is_too_deep_to_read():
    """The nesting limit keeps PyYAML far from Python's recursion limit. A
    caller that has used the stack up itself is still given the reason."""
    text = "a: " + "[" * 90 + "]" * 90 + "\n"
    depth = len(inspect.stack())
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(depth + 60)

    try:
        parsed = _parse("things/a.yaml", text)
    finally:
        sys.setrecursionlimit(limit)

    assert parsed.problem == "nested too deeply to read"
    assert _parse("things/a.yaml", text).problem is None


@pytest.mark.parametrize("path", ["things/a.yaml", "things/a.json"])
def test_yaml_and_json_share_the_nesting_limit(tmp_path, path):
    def refusal(depth: int) -> str:
        repo, _, head = mini_repo(
            tmp_path / str(depth),
            {"manifests/things.py": THINGS_PY, path: nested_lists(path, depth)},
        )
        error = single_error(repo, head)

        assert (error.code, error.subject) == ("PARSE_ERROR", path)

        return error.detail

    assert "scalars only" in refusal(MAX_NESTING - 1)
    assert refusal(MAX_NESTING) == TOO_DEEP
    assert refusal(200_000) == TOO_DEEP


def test_nesting_is_measured_through_aliases():
    """Each list holds the one before it, so the last is as deep as the file
    is long while no line of the file nests more than two levels."""
    from graphstage import FileContext

    def chain(lists: int) -> str:
        lines = ["a0: &a0 [x]"]
        lines += [
            f"a{n}: &a{n} [*a{n - 1}]"
            for n in range(1, lists)
        ]

        return "\n".join(lines) + "\n"

    assert len(FileContext("notes/n.yaml", chain(MAX_NESTING - 1)).data()) == MAX_NESTING - 1
    assert FileContext("notes/n.yaml", chain(MAX_NESTING)).data() == {}


@pytest.mark.parametrize("bomb", [merge_bomb, alias_bomb])
def test_a_file_whose_aliases_expand_past_the_size_limit_is_a_parse_error(
    tmp_path,
    bomb,
):
    """Twenty lines of aliases name a million values. Flattening the merge
    keys, or printing the identity field, doubled the work with every line."""
    rules = {"manifests/things.py": THINGS_PY}
    repo, old, new = mini_repo(tmp_path, rules | {"things/a.yaml": bomb(20)}, parent_files=rules)

    error = single_error(repo, new)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.yaml")
    assert error.detail == (
        f"holds more than {MAX_VALUES:,} keys and values, "
        "counting each alias as a copy of the value it names"
    )
    assert compile_errors(compile_pair(repo, old, new)) == [error]


def test_a_predicate_reads_an_oversized_file_it_does_not_claim_as_empty(
    tmp_path,
):
    from graphstage import FileContext

    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": BY_CONTENT_PY,
            "things/a.yaml": "id: a\n",
            "notes/scratch.yaml": merge_bomb(20),
        },
    )

    assert set(materialize(repo, head).nodes) == {"a"}
    assert FileContext("notes/scratch.yaml", merge_bomb(20)).data() == {}


@pytest.mark.parametrize(
    "body, alias",
    [
        ("id: a\nloop: &loop [*loop]\n", "loop"),
        ("&me {id: a, self: *me}\n", "me"),
        ("&me {id: a, <<: *me}\n", "me"),
        ("id: a\nouter: &outer {inner: [1, *outer]}\n", "outer"),
    ],
    ids=["a list in itself", "the file in a field", "the file merged into itself", "two levels down"],
)
def test_an_alias_inside_the_value_it_names_is_a_parse_error(
    tmp_path,
    body,
    alias,
):
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, "things/a.yaml": body})

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.yaml")
    assert error.detail == f"alias *{alias} sits inside the value it names"


@pytest.mark.parametrize(
    "path, body",
    [
        ("things/a.yaml", "id: a\nb: 1\nc: 2\n"),
        ("things/a.json", '{"id": "a", "b": 1, "c": 2}'),
    ],
)
def test_keys_values_and_collections_all_count_toward_the_size_limit(
    tmp_path,
    monkeypatch,
    path,
    body,
):
    """One mapping, three keys and three values make seven."""
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, path: body})

    monkeypatch.setattr("graphstage.manifest.MAX_VALUES", 7)

    assert set(materialize(repo, head).nodes) == {"a"}

    monkeypatch.setattr("graphstage.manifest.MAX_VALUES", 6)

    assert single_error(repo, head).detail.startswith("holds more than 6 keys and values")


def test_an_alias_counts_as_a_copy_of_the_value_it_names(monkeypatch):
    """The mapping, two keys, a list of three and its copy make eleven."""
    from graphstage import FileContext

    text = "a: &a [1, 2, 3]\nb: *a\n"

    monkeypatch.setattr("graphstage.manifest.MAX_VALUES", 11)

    assert FileContext("notes/n.yaml", text).data() == {"a": [1, 2, 3], "b": [1, 2, 3]}

    monkeypatch.setattr("graphstage.manifest.MAX_VALUES", 10)

    assert FileContext("notes/n.yaml", text).data() == {}


# --- loud refusals: MANIFEST_LOAD_ERROR (§2) ----------------------------------


def test_manifests_init_py_may_be_empty(tmp_path):
    """An `__init__.py` makes manifests/ a package for editors and linters. It
    is the one module there that may define no manifest."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/__init__.py": "",
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n",
        },
    )

    assert set(materialize(repo, head).nodes) == {"a"}


def test_a_module_that_defines_no_manifest_is_a_load_error(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/helpers.py": "LIMIT = 3\n",
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n",
        },
    )

    error = single_error(repo, head)

    assert error.code == "MANIFEST_LOAD_ERROR"
    assert error.subject == "manifests/helpers.py"


def test_a_predicate_that_raises_is_reported_against_its_manifest(tmp_path):
    """matches() raises KeyError on a file with no `kind`. The compile fails
    with one error that names the manifest module, the method, the exception
    and the file being read, in both compile modes."""
    source = THINGS_PY.replace(
        'return ctx.path.startswith("things/")',
        'return ctx.data()["kind"] == "thing"',
    )
    files = {
        "manifests/things.py": source,
        "things/a.yaml": "id: a\nkind: thing\n",
        "things/b.yaml": "id: b\n",
    }
    repo, _, head = mini_repo(tmp_path / "one", files)

    error = single_error(repo, head)

    assert error.code == "MANIFEST_LOAD_ERROR"
    assert error.subject == "manifests/things.py"
    assert "things.Things.matches()" in error.detail
    assert "KeyError" in error.detail and "things/b.yaml" in error.detail

    parent = {
        path: text
        for path, text in files.items()
        if path != "things/b.yaml"
    }
    repo, old, new = mini_repo(tmp_path / "two", files, parent_files=parent)
    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert [
        (e.code, e.subject)
        for e in compile_errors(cs)
    ] == [
        ("MANIFEST_LOAD_ERROR", "manifests/things.py")
    ]
    assert state_ops(cs) == []


def test_a_predicate_that_raises_names_the_same_file_in_a_plan_and_a_rebuild(
    tmp_path,
):
    """Two files make matches() raise, and the error names one of them: the
    first in the tree, whichever of the two the change added."""
    source = THINGS_PY.replace(
        'return ctx.path.startswith("things/")',
        'return ctx.data()["kind"] == "thing"',
    )
    parent = {
        "manifests/things.py": source,
        "things/a.yaml": "id: a\nkind: thing\n",
        "things/m.yaml": "id: m\nkind: thing\n",
    }
    files = parent | {"things/a.yaml": "id: a\n", "things/z.yaml": "id: z\n"}
    repo, old, new = mini_repo(tmp_path, files, parent_files=parent)

    error = single_error(repo, new)

    assert error.detail == "things.Things.matches() raised KeyError: 'kind' (while reading things/a.yaml)"
    assert compile_errors(compile_pair(repo, old, new)) == [error]


def test_an_identity_strategy_that_raises_is_reported_against_its_manifest(
    tmp_path,
):
    source = """\
from graphstage import FieldIdentity, NodeManifest


class Halved(FieldIdentity):
    def key(self, ctx):
        return str(10 // ctx.data()[self.field])


class Things(NodeManifest):
    label = "Thing"
    identity = Halved("size")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
"""
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": source, "things/a.yaml": "size: 0\n"},
    )

    error = single_error(repo, head)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/things.py")
    assert "things.Things.identity.key() raised ZeroDivisionError" in error.detail
    assert "things/a.yaml" in error.detail


@pytest.mark.parametrize(
    "body, returned",
    [
        ("id: 7\n", "returned 7"),
        ("id: '  '\n", "returned '  '"),
    ],
)
def test_an_identity_strategy_must_return_a_string_key_that_is_not_blank(
    tmp_path,
    body,
    returned,
):
    source = """\
from graphstage import FieldIdentity, NodeManifest


class Numbered(FieldIdentity):
    def key(self, ctx):
        return ctx.data()[self.field]


class Things(NodeManifest):
    label = "Thing"
    identity = Numbered("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
"""
    repo, _, head = mini_repo(
        tmp_path, {"manifests/things.py": source, "things/a.yaml": body}
    )

    error = single_error(repo, head)

    assert error.code == "MANIFEST_LOAD_ERROR"
    assert error.subject == "manifests/things.py"
    assert f"identity.key() {returned}" in error.detail and "things/a.yaml" in error.detail


def test_manifest_syntax_error_is_a_load_error(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/broken.py": "def (\n", "things/a.yaml": "id: a\n"},
    )
    error = single_error(repo, head)
    assert error.code == "MANIFEST_LOAD_ERROR"
    assert error.subject == "manifests/broken.py"


def test_manifest_reserved_label_is_a_load_error(tmp_path):
    """_Staged and _StagingMeta are the compiler's own namespace (§1.3); the
    leading-letter rule for labels keeps ALL underscore names out of reach."""
    source = THINGS_PY.replace('label = "Thing"', 'label = "_Staged"')
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": source, "things/a.yaml": "id: a\n"})
    error = single_error(repo, head)
    assert error.code == "MANIFEST_LOAD_ERROR"
    assert "_Staged" in error.detail


def test_unknown_edge_target_dataset_is_a_load_error(tmp_path):
    """An EdgeRule's target names a manifest module (manifests/<target>.py).
    A target that names nothing is a rule bug, reported against the rules,
    not silently unresolvable data."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": LINKED_THINGS_PY,  # target="teams", but no teams.py
            "things/a.yaml": "id: a\nteam: t1\n",
        },
    )
    error = single_error(repo, head)
    assert error.code == "MANIFEST_LOAD_ERROR"
    assert "teams" in error.detail


# --- the defaults that refuse (SPEC §2) ---------------------------------------


def test_framework_defaults_are_loud():
    """Ratified 2026-08-01, re-confirmed 2026-08-02: the base defaults are
    fail/block. Fixture manifests declare their quiet policies EXPLICITLY."""
    assert NodeManifest.on_delete == "block"
    assert EdgeRule(field="team", type="MEMBER_OF", target="teams").on_missing == "fail"

    with pytest.raises(ValueError):
        EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="maybe")


def test_dangling_ref_fails_compile_under_default_policy(tmp_path):
    """Without an explicit on_missing="defer", an unresolved declared
    reference is DANGLING_REF, in both compile modes."""
    files = {
        "manifests/things.py": LINKED_THINGS_PY,
        "manifests/teams.py": TEAMS_PY,
        "things/a.yaml": "id: a\nteam: ghost\n",
    }
    repo, _, head = mini_repo(tmp_path, files)
    error = single_error(repo, head)
    assert error.code == "DANGLING_REF"
    assert error.subject == "a"
    assert "team" in error.detail and "ghost" in error.detail

    # The in-band path: an incremental compile reports the same code.
    repo2, old, new = mini_repo(
        tmp_path / "two",
        files,
        parent_files={"manifests/things.py": LINKED_THINGS_PY, "manifests/teams.py": TEAMS_PY},
    )
    prev = materialize(repo2, old)
    cs = compile_delta(prev, repo2, old, new, git_delta(repo2, old, new))
    assert [e.code for e in compile_errors(cs)] == ["DANGLING_REF"]
    assert state_ops(cs) == []


# --- resolution gating (§1.1) -------------------------------------------------


def test_global_keys_do_not_cross_stitch_types(tmp_path):
    """A declared reference resolves only against nodes carrying the target
    manifest's label. A Thing whose `team` names the key of some OTHER
    dataset's node must not stitch to it — with defer, the obligation just
    stays open."""
    source = LINKED_THINGS_PY.replace(
        'target="teams")', 'target="teams", on_missing="defer")'
    )
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": source,
            "manifests/teams.py": TEAMS_PY,
            "manifests/rooms.py": TEAMS_PY.replace("Teams", "Rooms")
            .replace('"Team"', '"Room"')
            .replace("teams/", "rooms/"),
            "things/a.yaml": "id: a\nteam: t1\n",
            "rooms/t1.yaml": "id: t1\n",  # a Room keyed 't1' — NOT a Team
        },
    )
    snap = materialize(repo, head)
    assert set(snap.nodes) == {"a", "t1"}
    assert snap.edges == frozenset()  # no cross-type stitch, ever


# Every data file is a node, keyed by its path.
EVERYTHING_PY = '''\
from graphstage import NodeManifest


class Everything(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return True
'''


@pytest.mark.parametrize(
    "target",
    [
        "things/zoë.yaml",
        "things/日本.yml",
        ".archive/old.yaml",
        "things/Mary Ann.json",
        "things/v1.2/part-7.yaml",
        "things/.yaml",
        ".json",
    ],
)
def test_a_path_reference_resolves_whatever_the_path_is_made_of(
    tmp_path,
    target,
):
    """A string equal to the path of a node's file is an edge to that node."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/everything.py": EVERYTHING_PY,
            "a.yaml": f"buddy: {json.dumps(target, ensure_ascii=False)}\n",
            target: "{}\n",
        },
    )

    assert materialize(repo, head).edges == frozenset({("a.yaml", "BUDDY", target)})


@pytest.mark.parametrize(
    "value",
    [
        "./things/b.yaml",
        "things//b.yaml",
        "things/../things/b.yaml",
        "/things/b.yaml",
        "things/b.yaml/",
        "see things/b.yaml for details",
    ],
)
def test_a_string_that_is_not_exactly_a_tree_path_stays_a_property(
    tmp_path,
    value,
):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/everything.py": EVERYTHING_PY,
            "a.yaml": f"buddy: {json.dumps(value)}\n",
            "things/b.yaml": "{}\n",
        },
    )

    snap = materialize(repo, head)

    assert snap.edges == frozenset()
    assert snap.nodes["a.yaml"].props == {"buddy": value}


def test_auto_hydration_ignores_paths_that_are_not_nodes(tmp_path):
    """An auto-hydration candidate resolves only if the named path is a data
    file that IS a node in this tree. A path that exists but matches no
    manifest stays an inert property."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\nbuddy: elsewhere/b.yaml\n",
            "elsewhere/b.yaml": "id: b\n",  # candidate, but matches no manifest
        },
    )
    snap = materialize(repo, head)
    assert set(snap.nodes) == {"a"}
    assert snap.edges == frozenset()
    assert snap.nodes["a"].props["buddy"] == "elsewhere/b.yaml"


def test_duplicate_key_across_files_synthetic(tmp_path):
    """The unit-level complement of fixture B4: one global namespace, two
    files, one key — DUPLICATE_KEY, naming both files."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: same\n",
            "things/b.yaml": "id: same\n",
        },
    )
    error = single_error(repo, head)
    assert error.code == "DUPLICATE_KEY"
    assert error.subject == "same"
    assert "things/a.yaml" in error.detail and "things/b.yaml" in error.detail


# --- the diff layer contract (§3) ---------------------------------------------


def test_git_delta_reports_renames_as_delete_plus_add(fixture_repo):
    """GitDelta is raw statuses with rename detection OFF — find_similar is
    never called. B1 must arrive as D+A; identity strategies, not similarity
    heuristics, decide what a rename means."""
    delta = git_delta(
        fixture_repo.repo, fixture_repo.commits["A4"], fixture_repo.commits["B1"]
    )
    assert set(delta) == {("A", "people/robert.yaml"), ("D", "people/bob.yaml")}


def test_empty_delta_compiles_to_an_empty_changeset(fixture_repo):
    """Idempotence (SPEC §8): same ref on both sides -> empty delta -> empty
    changeset."""
    ref = fixture_repo.commits["D2"]
    prev = materialize(fixture_repo.repo, ref)
    assert git_delta(fixture_repo.repo, ref, ref) == []
    assert compile_delta(prev, fixture_repo.repo, ref, ref, []) == []


# --- field names, merge keys, rule arguments and record equality --------------

@pytest.mark.parametrize(
    "body, name",
    [
        ("id: a\n1: one\n", "1"),
        ("id: a\n2.5: ratio\n", "2.5"),
        ("id: a\ntrue: flag\n", "True"),
        ("id: a\n~: nothing\n", "None"),
        ("id: a\n2024-01-01: day\n", "datetime.date(2024, 1, 1)"),
    ],
)
def test_a_field_name_that_is_not_a_string_is_a_parse_error(
    tmp_path,
    body,
    name,
):
    """YAML reads these keys as a number, a boolean, a null and a date."""
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": THINGS_PY, "things/a.yaml": body})

    with pytest.raises(CompileFailed) as failure:
        materialize(repo, head)

    (error,) = failure.value.errors

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/a.yaml")
    assert error.detail == f"field names must be strings, got {name}"


def test_a_yaml_merge_key_gives_its_fields_to_the_node(tmp_path):
    """`<<` is YAML's merge key. Its fields become the file's own, and the
    key itself is no field."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": THINGS_PY,
            "things/a.yaml": "id: a\n<<: {size: 3, colour: red}\n",
        },
    )

    assert materialize(repo, head).nodes["a"].props == {"id": "a", "size": 3, "colour": "red"}


COMPOSE = """\
defaults: &defaults
  restart: always
web:
  <<: *defaults
  image: nginx
worker:
  <<: *defaults
  <<: {image: worker}
"""


def test_data_reads_a_file_that_uses_anchors_and_merge_keys():
    """A content predicate sees every YAML file in the repository, a
    Compose file included."""
    data = FileContext("docker-compose.yml", COMPOSE).data()

    assert data["web"] == {"restart": "always", "image": "nginx"}
    assert set(data) == {"defaults", "web", "worker"}


@pytest.mark.parametrize("name", ["field", "type", "target"])
def test_an_edge_rule_needs_a_field_a_type_and_a_target(name):
    arguments = {"field": "team", "type": "MEMBER_OF", "target": "teams"} | {name: ""}

    with pytest.raises(ValueError, match=f"EdgeRule: {name} must be a non-empty string, got ''"):
        EdgeRule(**arguments)


def test_records_are_equal_only_with_the_same_labels_and_the_same_fields():
    """Snapshot equality is the oracle, and it compares records with this."""
    record = NodeRecord(frozenset({"Thing"}), {"x": 1})

    assert record == NodeRecord({"Thing"}, {"x": 1})
    assert record != NodeRecord(frozenset({"Thing", "Extra"}), {"x": 1})
    assert record != NodeRecord(frozenset(), {"x": 1})
    assert record != NodeRecord(frozenset({"Thing"}), {"x": 1, "y": 2})
    assert NodeRecord(frozenset({"Thing"}), {"x": 1, "y": 2}) != record
    assert record != NodeRecord(frozenset({"Thing"}), {})
    assert NodeRecord(frozenset({"Thing"}), {}) != record
    assert Snapshot({"a": record}) != Snapshot({"a": NodeRecord(frozenset({"Other"}), {"x": 1})})
    assert Snapshot({"a": record}) != Snapshot({"a": NodeRecord(frozenset({"Thing"}), {"x": 1, "y": 2})})
