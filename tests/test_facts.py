"""One source from its files to its facts: which manifests take it, its key,
its relationships, its problems, and when its facts can be used again."""

from __future__ import annotations

import textwrap
from dataclasses import replace
from datetime import date

import pytest

from graphstage.compiler import Compiler
from graphstage.context import Parent, answer
from graphstage.errors import MissingObjectError
from graphstage.facts import declared_names, signature
from graphstage.gitio import TreeView
from graphstage.loader import load_rules
from tests.support.repos import GRAPH, LINK, raw_repo
from tests.support.sources import IMPORTS, QUILLBROOK, Committed, committed, problems

pytestmark = pytest.mark.compiler

REFUGES = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder(
        "refuge.yaml",
        Part("contact.yaml", optional=True),
        Part("sources.yaml", optional=True, into="sources"),
        Ignored("history.yaml"),
    )
"""
AGENCIES = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("agencies/")
"""
FOLDER = "refuges/quillbrook-preserve"
MARKER = "id: refuge-quillbrook\n"


def refuge(
    tmp_path,
    files: dict[str, str],
    manifests: str = REFUGES,
    parent=None,
):
    """The facts of the refuge `refuge-quillbrook` with these files in its
    folder. A marker that is not among them holds the id alone."""
    placed = {
        f"{FOLDER}/{name}": text
        for name, text in {"refuge.yaml": MARKER, **files}.items()
    }

    return committed(tmp_path, manifests, placed).facts(FOLDER, parent)


def with_edges(*rules: str, manifest: str = REFUGES) -> str:
    return f"{manifest}\n    edges = [{', '.join(rules)}]\n"


def stated(facts) -> list[tuple]:
    """The relationships that a source states: type, key, whether it starts at
    the other node, and properties."""
    return [
        (found.type, found.other, found.incoming, dict(found.props))
        for found in facts.statements
    ]


# --- the files of a folder ----------------------------------------------------------


def test_a_folder_is_one_node_with_the_fields_of_its_marker_and_its_parts(
    tmp_path,
):
    facts = refuge(
        tmp_path,
        {
            "refuge.yaml": f"{MARKER}name: Quillbrook Preserve\n",
            "contact.yaml": "phone: 555 0142\n",
            "sources.yaml": "- a\n- b\n",
            "history.yaml": "id: [",
        },
    )

    assert problems(facts) == []
    assert (facts.matched, facts.key, facts.labels) == (("refuges.Refuges",), "refuge-quillbrook", {"Refuge"})
    assert facts.props == {
        "id": "refuge-quillbrook",
        "name": "Quillbrook Preserve",
        "phone": "555 0142",
        "sources": ["a", "b"],
    }
    assert facts.origins["phone"] == "contact.yaml: phone"


def test_a_field_that_two_files_hold_is_a_conflict_with_both_values(tmp_path):
    facts = refuge(tmp_path, {"contact.yaml": "id: refuge-fernhollow\nphone: 555 0142\n"})

    assert problems(facts) == [
        "PART_CONFLICT contact.yaml: id: is 'refuge-fernhollow' here and 'refuge-quillbrook' in refuge.yaml; "
        "write it in one of the two"
    ]
    assert (facts.key, facts.props["phone"]) == ("refuge-quillbrook", "555 0142")


def test_a_missing_part_is_one_problem_and_the_folder_keeps_its_key(tmp_path):
    manifests = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml"))

    def project(self, ctx, node):
        node.set("phone", ctx.data()["phone"])
"""
    facts = refuge(tmp_path, {"contact.yml": "phone: 555 0142\n"}, manifests)

    assert facts.key == "refuge-quillbrook"
    assert problems(facts) == [
        "MISSING_PART : : contact.yaml is missing; the folder has contact.yml. "
        'Part("contact.yaml", optional=True) allows a folder without it'
    ]


@pytest.mark.parametrize(
    ("field", "told"),
    [
        ("name: Quillbrook Preserve", []),
        (
            "Id: refuge-quillbrook",
            ["MISSING_IDENTITY_FIELD refuge.yaml: Id: id is missing, so the record has no key; it has Id"],
        ),
        ("id:", ["MISSING_IDENTITY_FIELD refuge.yaml: id: has no value, so the record has no key"]),
    ],
    ids=["no key", "a misspelled key", "a key without a value"],
)
def test_a_key_that_a_missing_part_can_hold_is_no_second_problem(
    tmp_path,
    field,
    told,
):
    manifests = REFUGES.replace("optional=True", "optional=False", 1)
    missing, *others = problems(refuge(tmp_path, {"refuge.yaml": f"{field}\n"}, manifests))

    assert missing.startswith("MISSING_PART : : contact.yaml is missing")
    assert others == told


def test_a_missing_part_names_the_manifest_that_declares_it(tmp_path):
    """A manifest that adds a label takes the files that the kind declares."""
    manifests = REFUGES.replace("optional=True", "optional=False", 1) + reachable('ctx.data()["open"]')
    [problem] = refuge(tmp_path, {"refuge.yaml": f"{MARKER}open: true\n"}, manifests).problems

    assert (problem.code, problem.rule) == ("MISSING_PART", "manifests/refuges.py: Refuges.layout")


def reachable(answer: str) -> str:
    """A manifest that adds a label where its `matches` returns this."""
    return f"""

class Reachable(NodeManifest):
    label = "Reachable"

    def matches(self, ctx):
        return {answer}
"""


@pytest.mark.parametrize(
    ("fields", "answer", "also"),
    [
        ("", 'ctx.data()["phone"] != ""', []),
        ("", 'ctx.data().get("phone").startswith("555")', []),
        ("", 'ctx.data()["office"]["phone"] != ""', []),
        ("", 'ctx.data().get("office.phone").startswith("555")', []),
        ("", 'ctx.data()["id"] > 5', ["RULE_ERROR"]),
        ("office: {gate: 17}\n", 'ctx.data()["office"]["phone"] != ""', ["MISSING_FIELD"]),
        ("office: {gate: 17}\n", 'ctx.data()["office"].get("phone").startswith("555")', ["RULE_ERROR"]),
    ],
)
def test_a_predicate_that_stops_at_a_field_of_a_missing_part_is_no_second_problem(
    tmp_path,
    fields,
    answer,
    also,
):
    """One that stops at another field is. A part adds nothing to a mapping of
    the marker."""
    refuges = REFUGES.replace('"contact.yaml", optional=True', '"contact.yaml"')
    in_the_kind = f"{refuges}\n    def matches(self, ctx):\n        return {answer}\n"

    for manifests in (refuges + reachable(answer), in_the_kind):
        assert [
            problem.partition(" ")[0]
            for problem in problems(refuge(tmp_path, {"refuge.yaml": MARKER + fields}, manifests))
        ] == [*also, "MISSING_PART"]


CONTACT, OFFICE = 'Part("contact.yaml")', 'Part("office.yaml")'


@pytest.mark.parametrize(
    ("parts", "answer", "missing"),
    [
        ((CONTACT, ""), 'ctx.data()["kind"] == self.label', ["kind"]),
        ((CONTACT, OFFICE), 'ctx.data()["kind"] == self.label', ["kind"]),
        ((CONTACT, 'Part("contact.yaml", optional=True)'), 'ctx.data()["kind"] == self.label', ["kind"]),
        ((f"{CONTACT}, {OFFICE}", CONTACT), 'ctx.data()["kind"] == self.label', ["contact.yaml"]),
        ((CONTACT, ""), "True", ["contact.yaml"]),
    ],
    ids=["of one kind", "one of each kind", "optional for one kind", "one of both kinds", "of a kind that takes it"],
)
def test_a_part_of_one_kind_is_missing_only_when_that_kind_takes_the_folder(
    tmp_path,
    parts,
    answer,
    missing,
):
    """The record lacks `kind`, which the manifests of both kinds need, and one
    that adds a label. In the last case both kinds take the record without
    it."""
    manifests = reachable('ctx.data()["kind"] != ""') + "".join(
        f"""

class {name}(NodeManifest):
    label = "{name}"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", {its})

    def matches(self, ctx):
        return {answer}
"""
        for name, its in zip(("Refuge", "Agency"), parts)
    )

    assert [
        found.message.partition(" is missing")[0]
        for found in refuge(tmp_path, {}, manifests).problems
    ] == missing


@pytest.mark.parametrize(
    ("files", "found"),
    [
        (
            {"refuge.yaml": "id: refuge-quillbrook\n\topen: yes\n", "contact.yaml": "fax: 0142\n"},
            ["PARSE_ERROR refuge.yaml: : line 2", "PARSE_ERROR contact.yaml: : line 1: 0142"],
        ),
        ({"refuge.yaml": "# nothing yet\n"}, ["PARSE_ERROR refuge.yaml: : holds nothing"]),
        ({"sources.yaml": ""}, ["PARSE_ERROR sources.yaml: : holds nothing"]),
        ({"refuge.yaml": "- a\n"}, ["PARSE_ERROR refuge.yaml: : holds a list, and a data file holds the fields of one record"]),
        (
            {"contact.yaml": "- a\n"},
            [
                "PARSE_ERROR contact.yaml: : holds a list, and a data file holds the fields of one record; "
                'Part("contact.yaml", into="items") puts it into a field'
            ],
        ),
    ],
)
def test_a_file_that_cannot_be_read_is_one_problem_and_no_rule_runs(
    tmp_path,
    files,
    found,
):
    facts = refuge(tmp_path, files)

    assert len(facts.problems) == len(found)
    assert all(map(str.startswith, problems(facts), found))
    assert facts.matched == ("refuges.Refuges",)
    assert (facts.key, dict(facts.props), facts.statements) == (None, {}, ())


# --- matches --------------------------------------------------------------------------

BY_KIND = """
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.data().get("kind") == "agency"
"""


def test_a_candidate_that_no_manifest_takes_has_the_fields_that_were_tested(
    tmp_path,
):
    data = committed(
        tmp_path,
        {"agencies.py": BY_KIND, "tracks.py": BY_KIND.replace("agency", "track").replace("Agenc", "Track")},
        {"a.yaml": "id: agency-fernhollow\nkind: agnecy\n", "b.yaml": "id: agency-fernhollow\n"},
    )
    facts = data.facts("a.yaml")

    assert (facts.matched, facts.key, facts.problems) == ((), None, ())
    assert facts.tested == (("kind", "'agnecy'"),)
    assert data.facts("b.yaml").tested == (("kind", "missing"),)


def test_a_file_that_every_manifest_declines_by_its_path_is_not_read(tmp_path):
    facts = committed(tmp_path, AGENCIES, {"drafts/a.yaml": "id: ["}).facts("drafts/a.yaml")

    assert (facts.matched, facts.problems) == ((), ())


@pytest.mark.parametrize(
    "answers",
    [
        'ctx.data().get("kind") == "agency"',
        "ctx.path.startswith('drafts/')",
        "self.guarded(ctx)",
    ],
)
def test_a_file_that_a_predicate_needs_and_nobody_can_read_is_a_problem(
    tmp_path,
    answers,
):
    manifest = f"""
class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return {answers}

    def guarded(self, ctx):
        try:
            return "kind" in ctx.data()
        except Exception:
            return False
"""
    facts = committed(tmp_path, manifest, {"drafts/a.yaml": "id: ["}).facts("drafts/a.yaml")
    [problem] = facts.problems

    assert facts.matched == ("refuges.Agencies",)
    assert (problem.code, problem.file) == ("PARSE_ERROR", "a.yaml")


@pytest.mark.parametrize("answer", ["None", "'yes'", "1", "ctx.data()"])
def test_matches_has_to_return_a_truth_value(tmp_path, answer):
    manifest = AGENCIES.replace('ctx.path.startswith("agencies/")', answer)
    facts = committed(tmp_path, manifest, {"a.yaml": "id: agency-fernhollow\n"}).facts("a.yaml")
    [problem] = facts.problems

    assert (facts.matched, facts.key) == (("refuges.Agencies",), None)
    assert (problem.code, problem.rule) == ("RULE_ERROR", "manifests/refuges.py: Agencies.matches")
    assert problem.message.startswith("matches returned ")
    assert problem.message.endswith("it has to return True or False; write `return bool(...)`")


def test_a_predicate_that_raises_is_an_error_of_the_record(tmp_path):
    manifest = AGENCIES.replace("ctx.path.startswith", 'ctx.data()["kind"].startswith')
    data = committed(
        tmp_path,
        manifest,
        {"a.yaml": "id: agency-fernhollow\nkind: 7\n", "b.yaml": "id: agency-fernhollow\nknd: x\n"},
    )

    assert problems(data.facts("a.yaml")) == [
        "RULE_ERROR : : AttributeError: 'int' object has no attribute 'startswith'. The last field "
        "read was kind, the whole number 7, in a.yaml"
    ]
    assert problems(data.facts("b.yaml")) == [
        "MISSING_FIELD b.yaml: knd: kind is missing, and a rule needs it; the record has knd"
    ]


def test_a_predicate_that_raises_before_it_reads_a_broken_file_is_a_mistake_too(
    tmp_path,
):
    manifest = AGENCIES.replace('ctx.path.startswith("agencies/")', 'ctx.path["agencies/"]')
    facts = committed(tmp_path, manifest, {"a.yaml": "id: [\n"}).facts("a.yaml")

    assert [
        found.code
        for found in facts.problems
    ] == ["RULE_ERROR", "PARSE_ERROR"]


@pytest.mark.parametrize(
    ("test", "record", "problem"),
    [
        (
            'ctx.data()["kind"] == "{}"',
            "knd: refuge",
            "MISSING_FIELD a.yaml: knd: kind is missing, and a rule needs it; the record has knd",
        ),
        (
            'ctx.data()["kind"].lower() == "{}"',
            "kind: 7",
            "RULE_ERROR : : AttributeError: 'int' object has no attribute 'lower'. The last field read "
            "was kind, the whole number 7, in a.yaml",
        ),
        (
            'ctx.data().get("sort")',
            "kind: refuge",
            "RULE_ERROR : : matches returned None, and it has to return True or False; write `return bool(...)`",
        ),
    ],
)
def test_a_record_that_no_predicate_can_judge_is_one_problem(
    tmp_path,
    test,
    record,
    problem,
):
    """Every manifest is asked about it."""
    manifests = "".join(
        f"""

class {kind}(NodeManifest):
    label = "{kind}"
    identity = PathIdentity()

    def matches(self, ctx):
        return {test.format(kind.lower())}
"""
        for kind in ("Refuge", "Track", "Agency")
    )

    assert problems(committed(tmp_path, manifests, {"a.yaml": f"{record}\n"}).facts("a.yaml")) == [problem]


def test_a_file_that_one_manifest_needs_in_vain_leaves_the_others_to_decline(
    tmp_path,
):
    manifests = """
class Tracks(NodeManifest):
    label = "Track"
    identity = PathIdentity()

    def matches(self, ctx):
        try:
            return "surface" in ctx.data()
        except Exception as exc:
            raise ValueError("no surface") from exc
"""
    facts = committed(tmp_path, manifests + AGENCIES, {"a.yaml": "id: [\n"}).facts("a.yaml")

    assert facts.matched == ("refuges.Tracks",)
    assert [
        found.code
        for found in facts.problems
    ] == ["PARSE_ERROR"]


def test_what_a_manifest_reads_before_it_declines_counts_for_nothing(tmp_path):
    manifests = """
class Tracks(NodeManifest):
    label = "Track"
    identity = PathIdentity()

    def matches(self, ctx):
        return "founded" in ctx.data() and "surface" in ctx.data()


class Agencies(NodeManifest):
    label = "Agency"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return True

    def project(self, ctx, node):
        node.set("id", ctx.data()["id"])
"""
    facts = committed(tmp_path, manifests, {"a.yaml": "id: agency-fernhollow\nfounded: 1887\n"}).facts("a.yaml")

    assert [
        (found.code, found.place)
        for found in facts.problems
    ] == [("UNREAD_FIELD", "founded")]


# --- the key ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("refuge-quillbrook", "refuge-quillbrook"),
        ("7", "7"),
        ('"007"', "007"),
        pytest.param("é" * 2000, "é" * 2000, id="4,000 bytes"),
    ],
)
def test_a_key_is_text_or_the_digits_of_a_whole_number(tmp_path, value, key):
    assert refuge(tmp_path, {"refuge.yaml": f"id: {value}\n"}).key == key


@pytest.mark.parametrize(
    ("marker", "problem"),
    [
        (
            "name: Quillbrook\n",
            "MISSING_IDENTITY_FIELD refuge.yaml: : id is missing, so the record has no key",
        ),
        (
            "Id: refuge-quillbrook\n",
            "MISSING_IDENTITY_FIELD refuge.yaml: Id: id is missing, so the record has no key; it has Id",
        ),
        ("id:\n", "MISSING_IDENTITY_FIELD refuge.yaml: id: has no value, so the record has no key"),
        ('id: "  "\n', "MISSING_IDENTITY_FIELD refuge.yaml: id: is empty text, so the record has no key"),
        (
            "id: 1987-05-02\n",
            "BAD_VALUE refuge.yaml: id: is a date, and a key is text or a whole number; put it in quotes",
        ),
        (
            "id: true\n",
            "BAD_VALUE refuge.yaml: id: is a truth value, and a key is text or a whole number; put it in quotes",
        ),
        ("id: [a]\n", "BAD_VALUE refuge.yaml: id: is a list, and a key is text or a whole number"),
        (
            'id: "refuge "\n',
            "BAD_VALUE refuge.yaml: id: has white space at an end, and a key has none there",
        ),
        (
            'id: "a\\tb"\n',
            "BAD_VALUE refuge.yaml: id: holds a control character or half of a surrogate pair, and a key "
            "holds neither",
        ),
        (
            f"id: {'é' * 2000}x\n",
            "BAD_VALUE refuge.yaml: id: is longer than 4,000 bytes, the most that a key has",
        ),
    ],
)
def test_a_record_without_a_usable_key_is_one_problem_and_no_other_rule_runs(
    tmp_path,
    marker,
    problem,
):
    manifests = with_edges('EdgeRule("name", "NEAR")', 'EdgeRule("region", "IN_REGION")')
    facts = refuge(tmp_path, {"refuge.yaml": marker}, manifests)

    assert problems(facts) == [problem]
    assert (facts.key, facts.statements) == (None, ())


def test_the_field_that_gives_the_key_counts_as_read(tmp_path):
    manifests = REFUGES + "\n    def project(self, ctx, node):\n        node.set('kind', 'refuge')\n"

    assert problems(refuge(tmp_path, {}, manifests)) == []


def test_two_manifests_that_take_a_record_have_to_give_it_one_key(tmp_path):
    named = REFUGES.replace("Refuges", "Places").replace('"id"', '"name"')

    assert problems(refuge(tmp_path, {"refuge.yaml": f"{MARKER}name: x\n"}, REFUGES + "\n\n" + named)) == [
        "IDENTITY_CONFLICT : : has the keys refuge-quillbrook by Refuges and x by Places; the "
        "manifests that take a record give it one key"
    ]


def test_a_missing_id_is_one_problem_for_all_manifests_that_ask_for_it(
    tmp_path,
):
    manifests = REFUGES + "\n\n" + REFUGES.replace("Refuges", "Places")

    assert len(refuge(tmp_path, {"refuge.yaml": "name: x\n"}, manifests).problems) == 1


@pytest.mark.parametrize(
    ("layout", "path", "kind"),
    [
        ('Folder("refuge.yaml")', FOLDER, "folder"),
        ("File()", f"{FOLDER}/refuge.yaml", "file"),
    ],
)
def test_a_manifest_with_a_layout_needs_an_identity(
    tmp_path,
    layout,
    path,
    kind,
):
    refuges = f"""
class Refuges(NodeManifest):
    label = "Refuge"
    layout = {layout}

    def matches(self, ctx):
        return True
"""
    files = {f"{FOLDER}/refuge.yaml": MARKER}

    assert problems(committed(tmp_path, refuges, files).facts(path)) == [
        f'NO_IDENTITY : : no manifest gives this {kind} a key; set identity = FieldIdentity("id") on Refuges, or '
        "PathIdentity() to take its path. A manifest that adds a label alone needs no layout"
    ]
    by_path = refuges.replace("    layout", "    identity = PathIdentity()\n    layout")
    assert committed(tmp_path, by_path, files).facts(path).key == path


# --- manifests that add a label -------------------------------------------------------------

SEASONAL = """


class Seasonal(NodeManifest):
    label = "Seasonal"

    def matches(self, ctx):
        return "season" in ctx.data()
"""


def test_a_manifest_without_an_identity_and_a_layout_is_asked_about_what_others_take(
    tmp_path,
):
    """It reads the files that they read, and comes after them."""
    refuges = SEASONAL.lstrip() + "\n\n" + REFUGES
    with_a_season = refuge(tmp_path, {"contact.yaml": "season: winter\n"}, refuges)
    without_one = refuge(tmp_path, {"contact.yaml": "phone: '555'\n"}, refuges)

    assert problems(with_a_season) == []
    assert with_a_season.matched == ("refuges.Refuges", "refuges.Seasonal")
    assert with_a_season.labels == {"Refuge", "Seasonal"}
    assert without_one.matched == ("refuges.Refuges",)


def test_a_file_that_no_other_manifest_takes_gets_no_label(tmp_path):
    files = {
        "agencies/fernhollow.yaml": "id: agency-fernhollow\nseason: winter\n",
        "notes/a.yaml": "season: winter\n",
    }
    data = committed(tmp_path, AGENCIES + SEASONAL, files)

    assert data.facts("agencies/fernhollow.yaml").labels == {"Agency", "Seasonal"}
    assert data.facts("notes/a.yaml").matched == ()


@pytest.mark.parametrize(
    ("fields", "read", "problem"),
    [
        (
            "",
            '["season"]',
            'refuge.yaml: : season is missing, and a rule needs it; ctx.data().get("season") reads a field that '
            "some records lack",
        ),
        (
            "seasn: winter\n",
            '["season"]',
            "refuge.yaml: seasn: season is missing, and a rule needs it; the record has seasn; "
            'ctx.data().get("season") reads a field that some records lack',
        ),
        (
            "opened: {year: 1987}\n",
            '["opened"]["season"]',
            'refuge.yaml: opened: season is missing, and a rule needs it; .get("season") reads a field that some '
            "records lack",
        ),
        ("", "[1987]", "refuge.yaml: : 1987 is missing, and a rule needs it"),
    ],
)
def test_a_manifest_that_is_asked_about_every_kind_is_told_how_to_read_a_field(
    tmp_path,
    fields,
    read,
    problem,
):
    """A record of another kind can be right without the field."""
    seasonal = SEASONAL.replace('"season" in ctx.data()', f'ctx.data(){read} == "winter"')

    assert problems(refuge(tmp_path, {"refuge.yaml": MARKER + fields}, REFUGES + seasonal)) == [
        f"MISSING_FIELD {problem}"
    ]


@pytest.mark.parametrize(
    "lines",
    [
        'def matches(self, ctx):\n        return ctx.data()["season"] != ""',
        "def matches(self, ctx):\n        return True\n\n"
        '    def project(self, ctx, node):\n        node.label(ctx.data()["season"])',
    ],
    ids=["matches", "project"],
)
def test_a_missing_field_that_a_kind_needs_too_is_one_problem(
    tmp_path,
    lines,
):
    """A record of this kind cannot do without the field."""
    label = '\n\nclass Seasonal(NodeManifest):\n    label = "Seasonal"\n'
    one, two = (
        refuge(tmp_path, {}, f"{REFUGES}\n    {lines}\n{label}\n    {other}\n")
        for other in (lines, lines.replace("season", "closed"))
    )

    assert problems(one) == ["MISSING_FIELD refuge.yaml: : season is missing, and a rule needs it"]
    assert [
        found.group
        for found in two.problems
    ] == ["season", "closed"]


# --- relationships from a field -------------------------------------------------------------


def test_a_field_holds_a_key_or_a_list_of_keys(tmp_path):
    facts = refuge(
        tmp_path,
        {"refuge.yaml": f"{MARKER}region: 7\nnear: [refuge-fernhollow, refuge-tamberly]\n"},
        with_edges('EdgeRule("region", "IN_REGION")', 'EdgeRule("near", "NEAR", target=Label("Refuge"))'),
    )

    assert stated(facts) == [
        ("IN_REGION", "7", False, {}),
        ("NEAR", "refuge-fernhollow", False, {}),
        ("NEAR", "refuge-tamberly", False, {}),
    ]
    assert [
        (found.place, found.gate and found.gate.text)
        for found in facts.statements
    ] == [("region", None), ("near[0]", "Refuge"), ("near[1]", "Refuge")]
    assert facts.statements[1].rule == "manifests/refuges.py: Refuges.edges[1] (near NEAR)"
    assert facts.props["near"] == ["refuge-fernhollow", "refuge-tamberly"]


@pytest.mark.parametrize(
    ("near", "message"),
    [
        ("[a, b, a]", "near[2]: gives the relationship that near[0] gives; write it once"),
        ("[]", "near: is an empty list; leave the field out"),
        (
            "cafe\u0301",
            "near: holds a letter and its accent as two characters, and a key has the Unicode form NFC, in which "
            "they are one; type the letter again",
        ),
    ],
)
def test_a_list_of_keys_has_each_once_and_is_not_empty(
    tmp_path,
    near,
    message,
):
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}near: {near}\n"}, with_edges('EdgeRule("near", "NEAR")'))
    code = "EDGE_CONFLICT" if "gives" in message else "BAD_REFERENCE"

    assert problems(facts) == [f"{code} refuge.yaml: {message}"]


def test_a_list_of_keys_of_two_types_is_no_property(tmp_path):
    """The rule can read it, and a property holds values of one type."""
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}near: [refuge-a, 7]\n"}, with_edges('EdgeRule("near", "NEAR")'))

    assert problems(facts) == [
        "BAD_VALUE refuge.yaml: near: is a list of several types (text, whole number); put quotes around each value "
        "that is to be text"
    ]
    assert "near" not in facts.props


MANAGED_BY = 'EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since"))'


def test_an_entry_gives_a_relationship_with_properties_and_no_property_of_the_node(
    tmp_path,
):
    managers = """
managers:
  - {agency: agency-tamberly-lands, role: owner, since: 2019-04-01}
  - {agency: agency-fernhollow}
"""
    facts = refuge(tmp_path, {"refuge.yaml": MARKER + managers}, with_edges(MANAGED_BY))

    assert problems(facts) == []
    assert stated(facts) == [
        ("MANAGED_BY", "agency-tamberly-lands", False, {"role": "owner", "since": date(2019, 4, 1)}),
        ("MANAGED_BY", "agency-fernhollow", False, {}),
    ]
    assert facts.statements[0].place == "managers[0]"
    assert facts.props == {"id": "refuge-quillbrook"}


def test_two_entries_of_a_field_give_two_relationships(tmp_path):
    """Joined, a refuge with two offices of one agency would have one, and
    nothing would say so."""
    managers = """
managers:
  - {agency: agency-tamberly-lands, role: owner}
  - {agency: agency-tamberly-lands, since: 2019-04-01}
"""
    facts = refuge(tmp_path, {"refuge.yaml": MARKER + managers}, with_edges(MANAGED_BY))

    assert problems(facts) == [
        "EDGE_CONFLICT refuge.yaml: managers[1]: gives the relationship that managers[0] gives; write one entry, "
        "give each a type of its own with type_from, or a record of its own that lies between the two nodes"
    ]
    assert stated(facts) == [("MANAGED_BY", "agency-tamberly-lands", False, {"role": "owner"})]


def test_a_mapping_of_entries_is_named_as_one(tmp_path):
    managers = "managers:\n  agency-tamberly-lands: {role: owner}\n  agency-fernhollow: {role: warden}\n"
    facts = refuge(tmp_path, {"refuge.yaml": MARKER + managers}, with_edges(MANAGED_BY))

    assert problems(facts) == [
        "BAD_REFERENCE refuge.yaml: managers: agency is missing; this is a mapping of entries, and an EdgeRule "
        "reads one entry or a list of them"
    ]


@pytest.mark.parametrize(
    ("links", "problem"),
    [
        ("{}", "links: to is missing"),
        ("[{}]", "links[0]: to is missing"),
        (
            "{agency-fernhollow: {type: NEAR, miles: 3}}",
            "links: to is missing; this is a mapping of entries, and an EdgeRule reads one entry or a list of them",
        ),
    ],
)
def test_an_entry_that_has_no_field_of_an_entry_is_one_problem(
    tmp_path,
    links,
    problem,
):
    """It lacks the type too."""
    rule = 'EdgeRule("links", type_from="type", key_from="to", props_from=("miles",))'
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}links: {links}\n"}, with_edges(rule))

    assert problems(facts) == [f"BAD_REFERENCE refuge.yaml: {problem}"]


def test_an_entry_with_one_field_of_the_rule_is_told_what_each_other_one_lacks(
    tmp_path,
):
    """The mapping in it is the value of a field, and no entry."""
    rule = 'EdgeRule("links", type_from="type", key_from="to", props_from=("miles",))'
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}links: [{{miles: {{there: 3, back: 4}}}}]\n"}, with_edges(rule))

    assert problems(facts) == [
        "BAD_REFERENCE refuge.yaml: links[0]: to is missing",
        "BAD_REFERENCE refuge.yaml: links[0]: type is missing",
        "BAD_VALUE refuge.yaml: links[0].miles: is a mapping, and a property holds one value or a list of values; "
        "write each value in it as a field of the entry, such as miles_there, and name that field in props_from",
    ]


def test_a_field_with_one_entry_is_a_list_of_one(tmp_path):
    rule = 'EdgeRule("managers", "LOOKS_AFTER", key_from="agency", props_from={"title": "role"}, incoming=True)'
    marker = f"{MARKER}managers: {{agency: agency-fernhollow, role: warden}}\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, with_edges(rule))

    assert stated(facts) == [("LOOKS_AFTER", "agency-fernhollow", True, {"title": "warden"})]
    assert facts.statements[0].place == "managers"


@pytest.mark.parametrize("on_missing", ["fail", "defer"])
def test_a_reference_says_what_a_missing_target_means(tmp_path, on_missing):
    rule = f'EdgeRule("region", "IN_REGION", on_missing="{on_missing}")'
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}region: region-harbor\n"}, with_edges(rule))

    assert facts.statements[0].on_missing == on_missing


LINKS = 'EdgeRule("links", type_from="type", key_from="to", props_from=("miles",))'
CLOSED = """
class Graph(GraphRules):
    relationship_types = ("NEAR", "HAS_TRACK", "PARENT_OF")
"""


def test_an_entry_can_name_its_relationship_type(tmp_path):
    marker = MARKER + "links: [{type: NEAR, to: refuge-fernhollow, miles: 12}, {type: HAS_TRACK, to: track-otter-loop}]\n"

    assert stated(refuge(tmp_path, {"refuge.yaml": marker}, with_edges(LINKS))) == [
        ("NEAR", "refuge-fernhollow", False, {"miles": 12}),
        ("HAS_TRACK", "track-otter-loop", False, {}),
    ]


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        (
            "{type: NAER, to: refuge-fernhollow}",
            "UNLISTED_TYPE refuge.yaml: links[0].type: is the type NAER, which relationship_types "
            "leaves out; NEAR is close",
        ),
        (
            "{type: close to, to: refuge-fernhollow}",
            "BAD_VALUE refuge.yaml: links[0].type: cannot be a relationship type, which is a name of "
            "letters, digits and underscores that starts with a letter",
        ),
        ("{to: refuge-fernhollow}", "BAD_REFERENCE refuge.yaml: links[0]: type is missing"),
        ("{type: , to: refuge-fernhollow}", "BAD_REFERENCE refuge.yaml: links[0].type: has no value"),
        ("{type: NEAR, too: refuge-x}", "BAD_REFERENCE refuge.yaml: links[0]: to is missing; the entry has too"),
        (
            "{type: NEAR, to: 1987-05-02}",
            "BAD_REFERENCE refuge.yaml: links[0].to: is a date, and a key is text or a "
            "whole number; put it in quotes",
        ),
        ("{type: NEAR, to: x, miles: }", "BAD_VALUE refuge.yaml: links[0].miles: has no value; leave the field out"),
        ("refuge-x", "BAD_REFERENCE refuge.yaml: links[0]: is text, and an entry with the field to belongs here"),
        (
            "{type: NEAR, to: x, miles: {by_lane: 12}}",
            "BAD_VALUE refuge.yaml: links[0].miles: is a mapping, and a property holds one value or a list "
            "of values; write each value in it as a field of the entry, such as miles_by_lane, and name that field "
            "in props_from",
        ),
        (
            "{type: NEAR, to: x, miles: {by.lane: 12, on_foot: 14}}",
            "BAD_VALUE refuge.yaml: links[0].miles: is a mapping, and a property holds one value or a list "
            "of values; write each value in it as a field of the entry, such as miles_on_foot, and name that field in "
            "props_from",
        ),
        (
            "{type: NEAR, to: x, miles: [{lane: {length: 12}}]}",
            "BAD_VALUE refuge.yaml: links[0].miles: is a list that holds a mapping; write each value in it as a "
            "field of the entry, such as miles_lane_length, and name that field in props_from",
        ),
        (
            "{type: NEAR, to: x, miles: [[12]]}",
            "BAD_VALUE refuge.yaml: links[0].miles: is a list that holds a list; write each value in it as a field "
            "of the entry, and name that field in props_from",
        ),
        (
            "{type: NEAR, to: x, miles: {}}",
            "BAD_VALUE refuge.yaml: links[0].miles: is an empty mapping; leave the field out",
        ),
        (
            "{type: NEAR, to: [{key: refuge-x}]}",
            "BAD_REFERENCE refuge.yaml: links[0].to: is a list, and a key is text or a whole number",
        ),
        ("null", "BAD_REFERENCE refuge.yaml: links[0]: has no value; leave it out"),
    ],
)
def test_an_entry_that_does_not_fit_is_a_problem_and_the_others_count(
    tmp_path,
    entry,
    problem,
):
    marker = f"{MARKER}links: [{entry}, {{type: NEAR, to: refuge-fernhollow}}]\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, CLOSED + with_edges(LINKS))

    assert problems(facts) == [problem]
    assert stated(facts) == [("NEAR", "refuge-fernhollow", False, {})]


@pytest.mark.parametrize("position", [0, 1, 2])
def test_an_entry_that_is_a_list_is_one_problem_and_the_others_count(
    tmp_path,
    position,
):
    """A dash too many makes a list of it."""
    entries = ["{agency: agency-fernhollow, role: owner}", "{agency: agency-tamberly-lands, role: warden}"]
    entries.insert(position, "[{agency: agency-x, role: owner}]")
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}managers: [{', '.join(entries)}]\n"}, with_edges(MANAGED_BY))

    assert problems(facts) == [
        f"BAD_REFERENCE refuge.yaml: managers[{position}]: is a list, and an entry with the field agency belongs here"
    ]
    assert [
        (found.other, found.props["role"])
        for found in facts.statements
    ] == [("agency-fernhollow", "owner"), ("agency-tamberly-lands", "warden")]


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("", "region: has no value; leave it out"),
        ("true", "region: is a truth value, and a key is text or a whole number; put it in quotes"),
        ('""', "region: is empty text"),
        ("[region-harbor, 2.5]", "region[1]: is a fraction, and a key is text or a whole number; put it in quotes"),
        (
            "{key: region-harbor}",
            "region: is a mapping, and a key is text or a whole number; key_from reads the key from a "
            "field of a mapping",
        ),
    ],
)
def test_a_field_that_holds_no_key_is_the_problem_of_its_rule_alone(
    tmp_path,
    value,
    problem,
):
    facts = refuge(
        tmp_path,
        {"refuge.yaml": f"{MARKER}region: {value}\n"},
        with_edges('EdgeRule("region", "IN_REGION")'),
    )

    assert problems(facts) == [f"BAD_REFERENCE refuge.yaml: {problem}"]


def test_a_field_of_an_entry_that_the_rule_does_not_name_is_unread(tmp_path):
    marker = f"{MARKER}managers: [{{agency: agency-fernhollow, rol: warden}}, {{agency: agency-x}}]\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, with_edges(MANAGED_BY))

    assert problems(facts) == [
        "UNREAD_FIELD refuge.yaml: managers[0].rol: no rule reads this field; a rule looked for role "
        "and did not find it"
    ]


@pytest.mark.parametrize(
    ("field", "content"),
    [
        ("regoin", "region-harbor"),
        ("contcat", "{agency: agency-fernhollow}"),
    ],
)
def test_a_misspelled_field_beside_a_project_names_the_field_of_the_rule(
    tmp_path,
    field,
    content,
):
    project = """

    def project(self, ctx, node):
        node.set("id", ctx.data()["id"])
"""
    facts = refuge(
        tmp_path,
        {"refuge.yaml": f"{MARKER}{field}: {content}\n"},
        with_edges('EdgeRule("region", "IN_REGION")', 'EdgeRule("contact.agency", "CONTACT")') + project,
    )
    meant = {"regoin": "region", "contcat": "contact"}[field]

    assert problems(facts) == [
        f"UNREAD_FIELD refuge.yaml: {field}: no rule reads this field; a rule looked for {meant} and did not find it"
    ]


@pytest.mark.parametrize(
    ("field", "advice"),
    [
        (
            "rank: 1",
            "; props_from of the EdgeRule can give it to the relationship, and ignore_fields = "
            '("managers[].rank",) leaves it out',
        ),
        (
            "rank: {first: {year: 1987}}",
            "; write each value in it as a field of the entry, such as rank_first_year, and name that field in "
            'props_from; ignore_fields = ("managers[].rank",) leaves it out',
        ),
        (
            "rank: [{name: warden}]",
            "; write each value in it as a field of the entry, such as rank_name, and name that field in "
            'props_from; ignore_fields = ("managers[].rank",) leaves it out',
        ),
        ("rank: ", ", and it has no value; leave the field out"),
        ("rank: []", ", and it is an empty list; leave the field out"),
        (
            '"rank.no": 1',
            '; `project` can read it, and ignore_fields = ("managers[].rank.no",) leaves it out',
        ),
    ],
)
def test_an_unread_field_of_an_entry_comes_with_the_ways_to_take_it(
    tmp_path,
    field,
    advice,
):
    marker = f"{MARKER}managers: [{{agency: agency-fernhollow, {field}}}]\n"
    place = field.partition(":")[0].strip('"')

    assert problems(refuge(tmp_path, {"refuge.yaml": marker}, with_edges(MANAGED_BY))) == [
        f"UNREAD_FIELD refuge.yaml: managers[0].{place}: no rule reads this field{advice}"
    ]


def test_an_unread_field_of_an_entry_names_the_rule_that_reads_the_list(
    tmp_path,
):
    """A manifest that adds a label can hold it."""
    managed = SEASONAL.replace("Seasonal", "Managed").replace("season", "managers")
    rule = f'EdgeRule("near", "NEAR", key_from="refuge"), {MANAGED_BY}'
    facts = refuge(
        tmp_path,
        {"refuge.yaml": f"{MARKER}managers: [{{agency: agency-fernhollow, rank: 1, rol: warden}}]\nopen: 1\n"},
        f"{REFUGES}\n    def project(self, ctx, node):\n        pass\n{with_edges(rule, manifest=managed)}",
    )

    assert [
        (found.place, found.rule)
        for found in facts.problems
    ] == [
        ("managers[0].rank", "manifests/refuges.py: Managed.edges[1] (managers MANAGED_BY)"),
        ("managers[0].rol", "manifests/refuges.py: Managed.edges[1] (managers MANAGED_BY)"),
        ("open", "manifests/refuges.py: Refuges"),
    ]


def test_a_misspelled_field_of_an_entry_names_what_looked_for_it(tmp_path):
    """One of two rules that read the list, or a `project`."""
    lines = """
    def project(self, ctx, node):
        super().project(ctx, node)

        for manager in ctx.data()["managers"]:
            node.label(manager.get("grade", "Known"))
"""
    rules = with_edges('EdgeRule("managers", "KNOWS", key_from="agency")', MANAGED_BY)
    marker = f"{MARKER}managers: [{{agency: agency-fernhollow, rol: owner, grad: 1, rank: 2}}]\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, rules + lines)

    assert [
        (found.place, found.rule)
        for found in facts.problems
    ] == [
        ("managers[0].rol", "manifests/refuges.py: Refuges.edges[1] (managers MANAGED_BY)"),
        ("managers[0].grad", "manifests/refuges.py: Refuges"),
        ("managers[0].rank", "manifests/refuges.py: Refuges.edges[0] (managers KNOWS)"),
    ]


def test_a_single_entry_gets_the_same_help_as_a_list_of_entries(tmp_path):
    marker = f"{MARKER}managers: {{agency: agency-fernhollow, rank: 1}}\n"

    assert problems(refuge(tmp_path, {"refuge.yaml": marker}, with_edges(MANAGED_BY))) == [
        "UNREAD_FIELD refuge.yaml: managers.rank: no rule reads this field; props_from of the EdgeRule "
        'can give it to the relationship, and ignore_fields = ("managers.rank",) leaves it out'
    ]


def test_a_rule_that_two_manifests_declare_applies_once(tmp_path):
    manifests = with_edges('EdgeRule("region", "IN_REGION")')
    both = f'{manifests}\n\n{manifests.replace("Refuge", "Place")}'

    assert len(refuge(tmp_path, {"refuge.yaml": f"{MARKER}region: region-harbor\n"}, both).statements) == 1
    assert len(refuge(tmp_path, {"refuge.yaml": f"{MARKER}region: 2.5\n"}, both).problems) == 1


def test_manifests_that_extend_one_base_class_apply_its_rules_once(tmp_path):
    base = with_edges(
        'EdgeRule("region", "IN_REGION"), EdgeRule("near", "NEAR")',
        manifest=REFUGES.replace("Refuges(NodeManifest)", "Record(NodeManifest, abstract=True)").replace(
            '    label = "Refuge"\n', ""
        ),
    )
    classes = '\n\nclass Refuges(Record):\n    label = "Refuge"\n\n\nclass Places(Record):\n    label = "Place"\n'
    base += '    parent_edges = [ParentEdge("HOLDS", start="parent")]\n'
    base += "\n    def project(self, ctx, node):\n        super().project(ctx, node)\n"
    marker = f"{MARKER}region: region-harbor\nnear: 2.5\nclosed:\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, base + classes, QUILLBROOK)

    assert facts.labels == {"Refuge", "Place"}
    assert stated(facts) == [
        ("IN_REGION", "region-harbor", False, {}),
        ("HOLDS", "refuge-quillbrook", True, {}),
    ]
    assert sorted(problems(facts)) == [
        "BAD_REFERENCE refuge.yaml: near: is a fraction, and a key is text or a whole number; put it in quotes",
        "BAD_VALUE refuge.yaml: closed: has no value; leave the field out",
    ]


# --- the record around a record ---------------------------------------------------------------

TRACKS = """
class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("id")
    layout = Folder("track.yaml")
"""
TRACK_FOLDER = f"{FOLDER}/tracks/otter-loop"


def track(
    tmp_path,
    lines: str = "",
    parent: Parent | None = QUILLBROOK,
    graph: str = "",
    fields: str = "",
):
    """The facts of the track `track-otter-loop` in the folder of a refuge,
    with these lines more in its manifest."""
    data = committed(
        tmp_path,
        {"refuges.py": REFUGES, "tracks.py": TRACKS + lines, "graph.py": graph or "class Graph(GraphRules):\n    pass\n"},
        {
            f"{FOLDER}/refuge.yaml": MARKER,
            f"{TRACK_FOLDER}/track.yaml": f"id: track-otter-loop\n{fields}",
        },
    )

    return data.facts(TRACK_FOLDER, parent)


def graph(nesting: str) -> str:
    return f"class Graph(GraphRules):\n    nesting = {nesting}\n"


def test_a_nested_record_gets_the_relationship_of_the_graph(tmp_path):
    [found] = track(tmp_path).statements

    assert (found.type, found.other, found.incoming, found.giver) == ("PARENT_OF", "refuge-quillbrook", True, "ParentEdge")
    assert track(tmp_path, parent=None).statements == ()
    assert track(tmp_path, graph=graph('"ignore"')).statements == ()


def test_the_first_parent_rule_that_fits_takes_the_place_of_that_of_the_graph(
    tmp_path,
):
    lines = """
    parent_edges = [
        ParentEdge("LOOPS_IN", parent=Label("Track"), start="child"),
        ParentEdge("IN_REFUGE", parent=Label("Refuge"), start="child", props={"by": "folder"}),
        ParentEdge("HAS_TRACK", start="parent"),
    ]
"""
    facts = track(tmp_path, lines)

    assert stated(facts) == [("IN_REFUGE", "refuge-quillbrook", False, {"by": "folder"})]
    assert facts.statements[0].rule == "manifests/tracks.py: Tracks.parent_edges[1] (IN_REFUGE)"


def test_the_rule_of_the_graph_speaks_for_a_parent_that_no_parent_rule_fits(
    tmp_path,
):
    lines = '    parent_edges = [ParentEdge("LOOPS_IN", parent=Label("Track"), start="child")]\n'

    assert stated(track(tmp_path, lines)) == [("PARENT_OF", "refuge-quillbrook", True, {})]


def test_a_reference_of_project_to_the_parent_names_the_pair(tmp_path):
    lines = """
    def project(self, ctx, node):
        super().project(ctx, node)
        node.refer("STARTS_IN", ctx.parent.key)
"""

    assert stated(track(tmp_path, lines)) == [("STARTS_IN", "refuge-quillbrook", False, {})]
    assert track(tmp_path, lines, graph=graph('"fail"')).problems == ()


def test_the_properties_of_a_nesting_relationship_can_come_from_the_record(
    tmp_path,
):
    lines = """
    parent_edges = [
        ParentEdge(
            "HAS_TRACK",
            start="parent",
            props=lambda ctx, parent: {"since": ctx.data()["since"], "of": ":".join(parent.labels)},
        ),
    ]

    def project(self, ctx, node):
        node.set("id", ctx.data()["id"])
"""
    facts = track(tmp_path, lines, fields="since: 2019\n")

    assert problems(facts) == []
    assert stated(facts) == [("HAS_TRACK", "refuge-quillbrook", True, {"since": 2019, "of": "Refuge"})]

    without = track(tmp_path, lines)
    assert problems(without) == [
        "MISSING_FIELD track.yaml: : since is missing, and a rule needs it"
    ]

    refused = track(tmp_path, lines, fields="since:\n")
    assert refused.statements == ()
    assert problems(refused) == [
        "BAD_VALUE : : props['since'] has no value; leave the field out"
    ]

    empty = track(tmp_path, lines.replace('{"since": ctx.data()["since"], "of": ":".join(parent.labels)}', "None"))
    assert problems(empty) == [
        "RULE_ERROR : : props returned None, and it has to return a mapping"
    ]


def test_a_pair_that_no_rule_names_is_an_error_when_the_graph_says_so(
    tmp_path,
):
    lines = '    parent_edges = [ParentEdge("LOOPS_IN", parent=Label("Track"), start="child")]\n'

    assert problems(track(tmp_path, lines, graph=graph('"fail"'))) == [
        "NO_RULE_FOR_PARENT : : lies in the folder of refuge-quillbrook (Refuge), and no rule of "
        "Tracks names such a parent. Its parent_edges take Track (a folder with track.yaml)"
    ]
    assert problems(track(tmp_path, graph=graph('"fail"')))[0].endswith("Tracks has no parent_edges")


def test_two_manifests_refuse_a_place_in_the_tree_once(tmp_path):
    lines = """
    parent_required = True


class Loops(NodeManifest):
    label = "Loop"
    layout = Folder("track.yaml")
    parent_required = True
    parent_edges = [ParentEdge("HAS_LOOP", parent="refuges", start="parent")]
"""
    fern = Parent("fern", "track-fern", ("Track",))

    [problem] = problems(track(tmp_path, lines, parent=fern, graph=graph('"fail"')))
    assert "no rule of Loops names such a parent" in problem

    [problem] = problems(track(tmp_path, lines, parent=None))
    assert problem.startswith("NEEDS_PARENT")

    within = """
    identity = FieldIdentity("id", within_parent=True)


class Loops(NodeManifest):
    label = "Loop"
    identity = FieldIdentity("number", within_parent=True)
    layout = Folder("track.yaml")
"""

    assert problems(track(tmp_path, within, parent=None, fields="number: 1\n")) == [
        "NEEDS_PARENT : : has no key, because Tracks puts that of the record around it before the field id, and no "
        "folder around this one is a record"
    ]


def test_a_rule_that_raised_can_be_the_one_that_names_the_parent(tmp_path):
    lines = """
    def project(self, ctx, node):
        node.refer("STARTS_IN", ctx.parent.key, props={"at": ctx.data()["entrance"]})
"""

    assert problems(track(tmp_path, lines, graph=graph('"fail"'))) == [
        "MISSING_FIELD track.yaml: : entrance is missing, and a rule needs it"
    ]


def test_a_parent_with_a_mistake_can_lack_the_label_that_a_rule_names(
    tmp_path,
):
    """The mistake of the parent is one, and that of each record in its folder
    would follow from it."""
    parents = 'parent_edges = [ParentEdge("HOLDS", parent=Label("Open"), start="parent")]'
    graph = 'class Graph(GraphRules):\n    nesting = "fail"\n    node_labels = ("Open",)\n'
    manifests = f"{REFUGES}\n    {parents}\n\n\n{graph}"

    assert [
        problem.split(" ")[0]
        for problem in problems(refuge(tmp_path, {}, manifests, QUILLBROOK))
    ] == ["NO_RULE_FOR_PARENT"]
    assert problems(refuge(tmp_path, {}, manifests, replace(QUILLBROOK, is_sound=False))) == []


def test_two_parent_rules_with_values_of_two_types_both_count(tmp_path):
    """`True == 1`, and they are two values of a property."""
    holds = '\n    parent_edges = [ParentEdge("HOLDS", start="parent", props={"main": VALUE})]\n'
    places = REFUGES.replace("Refuge", "Place")
    both = f"{REFUGES}{holds.replace('VALUE', '1')}\n\n{places}{holds.replace('VALUE', 'True')}"

    assert [
        repr(props["main"])
        for *_, props in stated(refuge(tmp_path, {}, both, QUILLBROOK))
    ] == ["1", "True"]


def test_a_record_that_needs_a_parent_and_has_none_is_a_problem(tmp_path):
    lines = """
    parent_edges = [ParentEdge("HAS_TRACK", parent="refuges", start="parent")]
    parent_required = True
"""

    assert track(tmp_path, lines).problems == ()
    assert problems(track(tmp_path, lines, parent=None)) == [
        "NEEDS_PARENT : : Tracks says that its records lie in the folder of another record, and no "
        "folder around this one is a record. Its parent_edges take Refuge (a folder with refuge.yaml)"
    ]


def test_a_method_can_say_which_records_need_a_parent(tmp_path):
    lines = """
    def parent_required(self, ctx):
        return ctx.data().get("standalone") is not True
"""

    assert track(tmp_path, lines, parent=None, fields="standalone: true\n").problems == ()
    assert [
        found.code
        for found in track(tmp_path, lines, parent=None).problems
    ] == ["NEEDS_PARENT"]

    wrong = track(tmp_path, lines.replace(" is not True", ""))
    [problem] = problems(wrong)
    assert "parent_required returned None, and it has to return True or False" in problem

    [problem] = problems(track(tmp_path, lines.replace("get(", "missing("), parent=None))
    assert problem.startswith("RULE_ERROR : : AttributeError: ")


# --- a rule that raises, and fields that nothing read --------------------------------------------


def test_a_field_that_a_rule_needs_is_reported_with_the_name_that_the_record_has(
    tmp_path,
):
    lines = """
    def project(self, ctx, node):
        for number, manager in enumerate(ctx.data()["managers"]):
            node.refer("MANAGED_BY", manager["agency"], at=f"managers[{number}]")
"""
    marker = f"{MARKER}opened: 1987\nmanagers: [{{agency: agency-x}}, {{agncy: agency-fernhollow}}]\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, REFUGES + lines)

    assert problems(facts) == [
        "MISSING_FIELD refuge.yaml: managers[1].agncy: agency is missing, and a rule needs it; the "
        "record has agncy"
    ]
    assert (facts.problems[0].rule, facts.problems[0].group) == ("manifests/refuges.py:16", "agency")
    assert stated(facts) == [("MANAGED_BY", "agency-x", False, {})]


def test_a_rule_that_raises_names_the_last_field_that_it_read(tmp_path):
    lines = """
    edges = [EdgeRule("region", "IN_REGION")]

    def project(self, ctx, node):
        if ctx.data()["area_ha"] > 100:
            node.label("Large")
"""
    marker = f"{MARKER}region:\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker, "contact.yaml": "area_ha: 120 ha\n"}, REFUGES + lines)

    assert problems(facts) == [
        "RULE_ERROR : : TypeError: '>' not supported between instances of 'str' and 'int'. The last "
        "field read was area_ha, the text '120 ha', in contact.yaml",
        "BAD_REFERENCE refuge.yaml: region: has no value; leave it out",
    ]
    assert (facts.problems[0].rule, facts.problems[0].group) == ("manifests/refuges.py:17", "TypeError")


@pytest.mark.parametrize(
    ("managers", "problem"),
    [
        ("[{agency: agency-x, role: }]", "BAD_VALUE refuge.yaml: managers[0].role: has no value; leave the field out"),
        (
            "[{agncy: agency-x, role: owner}]",
            "BAD_REFERENCE refuge.yaml: managers[0]: agency is missing; the entry has agncy",
        ),
        (
            "[agency-x]",
            "BAD_REFERENCE refuge.yaml: managers[0]: is text, and an entry with the field agency belongs here",
        ),
    ],
)
def test_a_rule_that_raises_because_of_another_problem_is_no_second_one(
    tmp_path,
    managers,
    problem,
):
    lines = """
    def project(self, ctx, node):
        super().project(ctx, node)

        for manager in ctx.data()["managers"]:
            node.label(manager["role"].title() + manager["agency"][:1])
"""
    facts = refuge(tmp_path, {"refuge.yaml": f"{MARKER}managers: {managers}\n"}, with_edges(MANAGED_BY) + lines)

    assert problems(facts) == [problem]


def test_ten_mistakes_in_one_record_are_ten_problems(tmp_path):
    manifests = CLOSED + with_edges(
        'EdgeRule("region", "NEAR")',
        'EdgeRule("near", "NEAR")',
        MANAGED_BY.replace('"MANAGED_BY"', '"NEAR"'),
        LINKS,
    ) + """
    flatten = ("address",)

    def project(self, ctx, node):
        super().project(ctx, node)
        record = ctx.data()
        node.set("opened", record.get("opened"))

        if record["area_ha"] > 0:
            node.label(record["season"])
"""
    marker = f"""{MARKER}region: 2.5
near: [refuge-fernhollow, true]
managers:
  - {{agency: agency-tamberly-lands, rol: owner}}
  - {{agncy: agency-fernhollow}}
links: [{{type: NAER, to: refuge-fernhollow}}]
address: Pennywhistle Lane
tags: []
notes: {{by: warden}}
area_ha: 12
season: late winter
"""

    assert sorted(
        (found.code, found.place)
        for found in refuge(tmp_path, {"refuge.yaml": marker}, manifests).problems
    ) == [
        ("BAD_REFERENCE", "managers[1]"),
        ("BAD_REFERENCE", "near[1]"),
        ("BAD_REFERENCE", "region"),
        ("BAD_VALUE", ""),
        ("BAD_VALUE", ""),
        ("BAD_VALUE", "address"),
        ("BAD_VALUE", "tags"),
        ("UNLISTED_TYPE", "links[0].type"),
        ("UNREAD_FIELD", "managers[0].rol"),
        ("UNREAD_FIELD", "notes"),
    ]


@pytest.mark.parametrize(
    "lines",
    [
        "",
        'flatten = ("name", "contact")',
        'edges = [EdgeRule("name", "NEAR", key_from="to")]\nignore_fields = ("contact",)',
        'edges = [EdgeRule("opened", "NEAR")]\nignore_fields = ("contact",)',
        'identity = FieldIdentity("opened")',
        "def matches(self, ctx):\n    return ctx.data().get('closed')",
        "def project(self, ctx, node):\n    node.refer(ctx.data()['id'], 'NEAR')",
        "def project(self, ctx, node):\n    node.label(ctx.data()['name'])",
        "def project(self, ctx, node):\n    node.set('names', {ctx.data()['name']})",
        "def project(self, ctx, node):\n    for part in ctx.data()['name'].split():\n        node.set('part', part)",
        "def project(self, ctx, node):\n    return ctx.data()['name']",
    ],
)
def test_a_mistake_of_a_manifest_is_one_entry_for_all_records(
    tmp_path,
    lines,
):
    """The records hold different values, and one lacks a field that the
    others have."""
    lines = lines.replace("node):\n", "node):\n    str(ctx.data())\n")
    body = textwrap.indent(f"\n{lines}", "    ")
    names = ("Quill brook moor", "Fern hollow wood", "Marlow fen east")
    files = {
        f"refuges/{number}/refuge.yaml": f"id: refuge-{number}\nname: {name}\nopened: 198{number}-05-02\n"
        f"contact: {{phone: {number}{', closed: true' if number else ''}}}\n{'closed: x' if number else ''}\n"
        for number, name in enumerate(names)
    }
    data = committed(tmp_path, f"{REFUGES}{body}\n", files)
    errors = Compiler(data.tree.repo).compile(data.tree.commit).errors
    kinds = {
        (error.code, error.rule)
        for error in errors
    }

    assert errors and len(errors) == len(kinds)
    assert {
        error.count
        for error in errors
    } == {3}


def test_a_rule_that_ends_the_program_is_an_error_of_the_record(tmp_path):
    facts = refuge(tmp_path, {}, REFUGES + "\n    def project(self, ctx, node):\n        raise SystemExit(3)\n")

    assert problems(facts) == ["RULE_ERROR : : SystemExit: 3"]


def test_a_rule_cannot_write_to_the_document(tmp_path):
    lines = "\n    def project(self, ctx, node):\n        ctx.data()['name'] = 'x'\n"
    [problem] = problems(refuge(tmp_path, {}, REFUGES + lines))

    assert problem.startswith("RULE_ERROR : : TypeError: the document of a record is read-only; copy.deepcopy")


def test_an_object_that_the_repository_lacks_is_no_error_of_the_record(
    tmp_path,
):
    class Partial(TreeView):
        def children(self, path):
            raise MissingObjectError("the object store lacks a tree")

    lines = "\n    def matches(self, ctx):\n        return bool(ctx.children('maps'))\n"
    data = committed(tmp_path, REFUGES + lines, {f"{FOLDER}/refuge.yaml": MARKER})
    partial = Committed(data.rules, Partial(data.tree.repo, data.tree.commit))

    with pytest.raises(MissingObjectError):
        partial.facts(FOLDER)


@pytest.mark.parametrize("after", ["", "\n            raise ValueError('no maps') from None"])
def test_a_rule_that_catches_the_error_about_a_missing_object_decides_nothing(
    tmp_path,
    after,
):
    """The commit has a file that the repository lacks, and the graph would
    say that it has none."""
    class Partial(TreeView):
        def children(self, path):
            raise MissingObjectError("the object store lacks a tree")

    lines = f"""
    def matches(self, ctx):
        try:
            return bool(ctx.children("maps"))
        except Exception:
            found = False{after}

        return found
"""
    data = committed(tmp_path, REFUGES + lines, {f"{FOLDER}/refuge.yaml": MARKER})
    partial = Committed(data.rules, Partial(data.tree.repo, data.tree.commit))

    with pytest.raises(MissingObjectError):
        partial.facts(FOLDER)


def test_a_problem_below_a_field_hides_the_unread_names_beside_it(tmp_path):
    marker = f"{MARKER}managers: [{{agncy: agency-fernhollow}}]\n"
    facts = refuge(tmp_path, {"refuge.yaml": marker}, with_edges(MANAGED_BY))

    assert problems(facts) == [
        "BAD_REFERENCE refuge.yaml: managers[0]: agency is missing; the entry has agncy"
    ]


# --- facts that are used again -----------------------------------------------------------------------

EVERYTHING = """
class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder("refuge.yaml", Part("contact.yaml", optional=True))
    edges = [EdgeRule("near", "NEAR"), EdgeRule("managers", "MANAGED_BY", key_from="agency")]

    def project(self, ctx, node):
        super().project(ctx, node)
        record = ctx.data()
        node.set("tag_count", len(record["tags"]), at="tags")

        for source in record["sources"]:
            node.refer("CITES", source["url"])
"""
FULL = {
    "refuge.yaml": f"""{MARKER}near: [refuge-fernhollow, 2.5]
tags: [wetland, heron]
managers: [{{agency: agency-fernhollow, rol: warden}}]
sources: [{{url: a, read: 2026}}]
""",
    "contact.yaml": "phone: 555 0142\nmap: maps/quillbrook.yaml\n",
}


def test_the_facts_of_a_source_are_the_same_each_time_and_wherever_it_lies(
    tmp_path,
):
    moved = "campgrounds/old/quillbrook"
    data = committed(
        tmp_path,
        EVERYTHING,
        {
            f"{folder}/{name}": text
            for folder in (FOLDER, moved)
            for name, text in FULL.items()
        },
    )
    first = data.facts(FOLDER, QUILLBROOK)

    assert first.problems and first.statements and first.paths
    assert first.asked == ((("parent path", ""), QUILLBROOK.path),)
    assert data.facts(FOLDER, QUILLBROOK) == first
    assert data.facts(moved, QUILLBROOK) == first
    assert signature(data.rules, data.candidate(FOLDER), QUILLBROOK) == signature(
        data.rules, data.candidate(moved), QUILLBROOK
    )


def test_a_question_about_the_tree_is_kept_with_its_answer(tmp_path):
    lines = """
    def matches(self, ctx):
        return ctx.exists("open.txt")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("files", list(ctx.children("maps")))
        node.set("under", ctx.parent.path)
        node.set("path", ctx.path)
"""
    files = {
        f"{FOLDER}/refuge.yaml": MARKER,
        "moved/refuge.yaml": MARKER,
        "maps/a.png": "",
        "open.txt": "",
    }
    data = committed(tmp_path, REFUGES + lines, files)
    facts = data.facts(FOLDER, QUILLBROOK)

    assert facts.asked == (
        (("exists", "open.txt"), True),
        (("children", "maps"), ("a.png",)),
        (("parent path", ""), QUILLBROOK.path),
        (("path", ""), FOLDER),
    )
    changed = committed(tmp_path, REFUGES + lines, {**files, "maps/b.png": ""})

    assert [
        [
            answer(question, tried.candidate(path), QUILLBROOK, tried.tree) == known
            for question, known in facts.asked
        ]
        for tried, path in ((data, FOLDER), (data, "moved"), (changed, FOLDER))
    ] == [
        [True, True, True, True],
        [True, True, True, False],
        [True, False, True, True],
    ]


def test_the_records_that_ask_for_one_folder_share_the_answer(tmp_path):
    """Ten thousand records can ask for a folder with ten thousand files."""
    tree = committed(tmp_path, REFUGES, {"maps/a.png": "", "maps/b.png": ""}).tree

    assert tree.children("maps") == ("a.png", "b.png")
    assert tree.children("maps") is tree.children("maps")


def test_the_children_of_a_path_that_is_no_folder_are_none(tmp_path):
    """The empty path is the root folder."""
    lines = """
    def project(self, ctx, node):
        super().project(ctx, node)

        for name, path in (("root", ""), ("maps", "maps"), ("file", "maps/a.png"), ("missing", "charts")):
            node.set(name, ",".join(ctx.children(path)))
"""
    files = {f"{FOLDER}/refuge.yaml": MARKER, "maps/b.png": "", "maps/a.png": ""}
    facts = committed(tmp_path, REFUGES + lines, files).facts(FOLDER)

    assert not facts.problems
    assert facts.props == {
        "id": "refuge-quillbrook",
        "root": "manifests,maps,refuges",
        "maps": "a.png,b.png",
        "file": "",
        "missing": "",
    }


@pytest.mark.parametrize(
    "path",
    [
        "None",
        "3",
        "'maps/'",
        "'/maps'",
        "'./maps'",
        "'maps/../maps'",
        "'maps//a'",
        "__import__('pathlib').Path('maps')",
    ],
)
def test_a_question_about_no_path_of_the_tree_is_an_error(tmp_path, path):
    lines = f"\n    def matches(self, ctx):\n        return ctx.exists({path}) or bool(ctx.children({path}))\n"
    [problem] = problems(refuge(tmp_path, {"maps.txt": ""}, REFUGES + lines))

    assert problem.startswith("RULE_ERROR : : ValueError: a path is text from the root of the repository, such as")


def test_the_parent_prints_the_same_text_each_time(tmp_path):
    lines = "\n    def project(self, ctx, node):\n        node.set('id', f'{ctx.data()[\"id\"]} in {ctx.parent}')\n"

    assert refuge(tmp_path, {}, REFUGES + lines, QUILLBROOK).props == {
        "id": "refuge-quillbrook in <the parent refuge-quillbrook>"
    }


def test_a_key_that_is_the_path_is_a_question_about_the_path(tmp_path):
    facts = refuge(tmp_path, {}, REFUGES.replace('FieldIdentity("id")', "PathIdentity()"))

    assert facts.asked == ((("path", ""), FOLDER),)


def test_the_signature_changes_with_what_the_rules_can_see(tmp_path):
    def signed(
        files: dict[str, str],
        parent: Parent | None = None,
        manifest: str = REFUGES,
    ) -> str:
        placed = {
            f"{FOLDER}/{name}": text
            for name, text in {"refuge.yaml": MARKER, "history.yaml": "a: 1\n", **files}.items()
        }
        data = committed(tmp_path, manifest, placed)

        return signature(data.rules, data.candidate(FOLDER), parent)

    start = signed({})

    assert signed({"history.yaml": "a: 2\n"}) == start
    assert len({
        start,
        signed({"refuge.yaml": f"{MARKER}name: x\n"}),
        signed({"contact.yaml": "phone: 1\n"}),
        signed({"contact.yaml": "phone: 2\n"}),
        signed({"contcat.yaml": "phone: 1\n"}),
        signed({}, QUILLBROOK),
        signed({}, Parent(QUILLBROOK.path, "refuge-fernhollow", ("Refuge",))),
        signed({}, Parent(QUILLBROOK.path, "refuge-quillbrook", ("Place", "Refuge"))),
        signed({}, replace(QUILLBROOK, is_sound=False)),
        signed({}, manifest=REFUGES.replace('"Refuge"', '"Preserve"')),
    }) == 10


def test_the_signature_tells_a_file_from_a_link_with_the_same_bytes(tmp_path):
    data = committed(tmp_path, REFUGES, {f"{FOLDER}/refuge.yaml": MARKER})
    folder = data.candidate(FOLDER)
    link = replace(folder.entries["refuge.yaml"], kind="link")
    changed = replace(folder, entries={"refuge.yaml": link})

    assert signature(data.rules, changed, None) != signature(data.rules, folder, None)


# --- what applied, and the bytes of a file ------------------------------------------------------------


def test_the_declared_names_that_applied_are_noted(tmp_path):
    manifest = with_edges('EdgeRule("region", "IN_REGION")', MANAGED_BY) + """
    parent_edges = [ParentEdge("HOLDS", start="parent")]
    flatten = ("address",)
    ignore_fields = ("notes", "sources[].url")
"""
    managers = "managers: [{agency: agency-fernhollow}, {agency: agency-tamberly-lands, role: owner}]\n"
    files = {
        f"{FOLDER}/refuge.yaml": f"{MARKER}region: region-harbor\nnotes: x\n{managers}",
        f"{FOLDER}/sources.yaml": "- {read: 2026}\n",
        f"{FOLDER}/history.yaml": "a: 1\n",
    }
    data = committed(tmp_path, manifest, files)
    [refuges] = data.rules.manifests
    names = declared_names(refuges)
    unused = [
        name.removeprefix("manifests/refuges.py: Refuges.")
        for name in names
        if name not in data.facts(FOLDER).used
    ]

    assert len(names) == 9
    assert data.facts(FOLDER).used <= set(names)
    assert unused == [
        'edges[1] (managers MANAGED_BY): props_from "since"',
        "parent_edges[0] (HOLDS)",
        'flatten: "address"',
        'ignore_fields: "sources[].url"',
    ]


def test_a_rule_can_read_the_bytes_of_the_files_of_its_record(tmp_path):
    lines = """
    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("size", len(ctx.raw()) + len(ctx.raw("contact.yaml")), at="id")
        node.set("has_sources", ctx.raw("sources.yaml") is not None, at="id")
        ctx.raw("history.yaml")
"""
    facts = refuge(tmp_path, {"contact.yaml": "phone: 1\n", "history.yaml": "a: 1\n"}, REFUGES + lines)

    assert (facts.props["size"], facts.props["has_sources"]) == (len(MARKER) + 9, False)
    assert problems(facts) == [
        "RULE_ERROR : : ValueError: ctx.raw('history.yaml'): the files of this record are refuge.yaml, "
        "contact.yaml, sources.yaml"
    ]


def test_a_predicate_can_decline_a_file_that_is_no_text_by_its_bytes(tmp_path):
    lines = AGENCIES.replace('ctx.path.startswith("agencies/")', 'ctx.raw()[:4] != b"\\xffTAG"')
    files = {"agencies/fern.yaml": "id: agency-fern\n", "scans/caf\u00e9.yaml": b"\xffTAG caf\xe9 \x00"}
    data = committed(tmp_path, lines, files)

    assert data.facts("agencies/fern.yaml").key == "agency-fern"
    declined = data.facts("scans/caf\u00e9.yaml")
    assert (declined.matched, declined.problems) == ((), ())


def test_a_link_at_the_place_of_a_file_is_a_problem_when_a_manifest_takes_it(
    tmp_path,
):
    link = {b"fernhollow.yaml": (LINK, b"../a.yaml")}
    repo, _, head = raw_repo(
        tmp_path / "data",
        {
            b"manifests": {b"graph.py": GRAPH.encode(), b"agencies.py": (IMPORTS + AGENCIES.lstrip()).encode()},
            b"agencies": link,
            b"drafts": link,
        },
    )
    tree = TreeView(repo, head)
    data = Committed(load_rules(tree), tree)

    assert problems(data.facts("agencies/fernhollow.yaml")) == [
        "PARSE_ERROR fernhollow.yaml: : is a symbolic link, and a record is read from files of its own"
    ]
    assert data.facts("drafts/fernhollow.yaml").problems == ()
