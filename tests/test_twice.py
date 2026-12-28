"""Rules that give two answers for one record: the second evaluation of a
compile, and the comparison with a new process."""

from __future__ import annotations

import sys

import pytest

from graphstage import Cache, Compiler, GraphStageError, context, read_document
from graphstage import twice as twice_module
from graphstage.load import compare_with_a_new_process
from tests.support.commits import Files, compiled, listed, with_imports
from tests.support.repos import graph_repo

pytestmark = pytest.mark.compiler

RULES = """
import itertools, random, time

STARTED = time.time_ns()
number = itertools.count()
seen = set()


class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")

    def project(self, ctx, node):
        super().project(ctx, node)
        {rule}
"""
QUILLBROOK = {"refuges/quillbrook.yaml": "id: refuge-quillbrook\nbirds: [heron, ibis, owl, rail, teal, wren, crane]\n"}
A_RULE = (
    "a rule takes its answer from the commit alone, without a clock, a random number or what it kept from "
    "another call"
)


def with_rule(rule: str, records: Files = QUILLBROOK) -> Files:
    return {"manifests/refuges.py": RULES.format(rule=rule), **records}


def named(count: int) -> Files:
    return {
        f"refuges/{number:03}.yaml": f"id: refuge-{number}\n"
        for number in range(count)
    }


@pytest.mark.parametrize(
    ("rule", "name"),
    [
        ('node.set("read_at", time.time_ns(), at="read_at")', "the property read_at"),
        ('node.set("read_at", STARTED, at="read_at")', "the property read_at"),
        ('node.set("position", next(number))', "the property position"),
        ('node.set("miles", 1.0 if next(number) else 1)', "the property miles"),
        ('node.label(f"Refuge{next(number)}")', "the labels"),
        ('node.refer("NEAR", "refuge-quillbrook", props={"position": next(number)})', "the relationships"),
        ('ctx.exists(f"notes/{next(number)}.txt")', "the questions about the tree"),
    ],
)
def test_a_rule_that_gives_two_answers_is_an_error_of_its_record(
    tmp_path,
    rule,
    name,
):
    found, = compiled(tmp_path, with_rule(rule)).errors

    assert (found.code, found.subject) == ("TWO_ANSWERS", "refuges/quillbrook.yaml")
    assert found.detail.startswith(f"two runs of its rules give {name} as ")
    assert found.detail.endswith(f"; {A_RULE}")


def test_the_error_shows_the_two_values_and_the_line_of_the_rule(tmp_path):
    found, = compiled(tmp_path, with_rule('node.set("position", 7 + next(number))')).errors

    assert found.detail == f"two runs of its rules give the property position as 7 and 8; {A_RULE}"
    assert found.rule == "manifests/refuges.py:20"


def test_what_a_rule_leaves_out_the_second_time_is_shown(tmp_path):
    rule = """if ctx.path not in seen:
            seen.add(ctx.path)
            node.set("is_new", True)
            node.refer("NEAR", "refuge-fernhollow", props={"miles": 3}, on_missing="defer")"""

    assert [
        entry.detail.partition(";")[0]
        for entry in compiled(tmp_path, with_rule(rule)).errors
    ] == [
        "two runs of its rules give the property is_new as true and nothing",
        'two runs of its rules give the relationships as ["NEAR to refuge-fernhollow (miles = 3)"] and []',
    ]


@pytest.mark.parametrize(
    ("matches", "taken"),
    [
        ("next(number) == 0", '["refuges.Refuges"] and []'),
        ("next(number) > 0", '[] and ["refuges.Refuges"]'),
    ],
    ids=["the first time", "the second time"],
)
def test_a_record_that_a_manifest_takes_once_has_one_error(
    tmp_path,
    matches,
    taken,
):
    """What follows from this is left out: a property and a label that one run
    lacks, and the warning about a file that no manifest takes."""
    rules = with_rule("pass")
    rules["manifests/refuges.py"] = rules["manifests/refuges.py"].replace(
        'ctx.path.startswith("refuges/")', matches
    )
    result = compiled(tmp_path, rules)
    found, = result.errors

    assert f"give the manifests that take it as {taken}" in found.detail
    assert found.rule == "manifests/refuges.py: Refuges" and result.warnings == ()


@pytest.mark.parametrize(
    "rule",
    [
        'type(self).first = getattr(self, "first", None) or ctx.data()["id"]; node.set("first", self.first)',
        'seen.update({ctx.data()["id"]} if not seen else ()); node.set("first", min(seen))',
    ],
    ids=["in the class", "in the module"],
)
def test_what_a_rule_keeps_from_the_first_record_is_found(tmp_path, rule):
    """A later compile that evaluates one changed record alone would take that
    one for the first."""
    found, = compiled(tmp_path, with_rule(rule, named(3))).errors

    assert [path for path, _ in found.places] == ["refuges/001.yaml", "refuges/002.yaml"]
    assert 'give the property first as "refuge-0" and "refuge-1"' in found.detail


def test_a_rule_that_raises_the_second_time_is_shown(tmp_path):
    rule = 'seen.add(next(number)); node.set("first", 1 // (2 - len(seen)))'
    found, = compiled(tmp_path, with_rule(rule)).errors

    assert "give the errors as [] and [\"RULE_ERROR: " in found.detail and "ZeroDivisionError" in found.detail
    assert found.rule == "manifests/refuges.py:20"


def test_a_rule_that_remembers_an_answer_about_the_tree_is_found(tmp_path):
    """The compiler asks a question again when the tree changes, and this rule
    asks it for the first record alone."""
    manifests = """
is_closed = {}


class Refuges(NodeManifest):
    label = "Refuge"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("refuges/")

    def project(self, ctx, node):
        super().project(ctx, node)

        if not is_closed:
            is_closed["all"] = ctx.exists("closed.txt")

        node.set("closed", is_closed["all"])
"""
    found, = compiled(tmp_path, {"manifests/refuges.py": manifests, **QUILLBROOK}).errors

    assert 'give the questions about the tree as ["exists closed.txt"] and []' in found.detail


def test_a_mistake_of_many_records_is_one_entry(tmp_path):
    found, = compiled(tmp_path, with_rule('node.set("position", next(number))', named(30))).errors

    assert found.count == len(found.places) == 30


def test_rules_that_share_code_and_remember_what_stays_true_are_no_mistake(
    tmp_path,
):
    """The second load gives each module its second name again, and a memo of
    a pure function changes no answer."""
    files = {
        "manifests/a_shared.py": """
import functools, re, sys

sys.modules["shared_rules"] = sys.modules[__name__]


class Record(NodeManifest, abstract=True):
    identity = FieldIdentity("id")


@functools.cache
def slug(text):
    return re.sub("[^a-z]+", "-", text.lower())
""",
        "manifests/refuges.py": """
from shared_rules import Record, slug


class Refuges(Record):
    label = "Refuge"
    layout = Folder("refuge.yaml")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("slug", slug(ctx.data()["name"]), at="name")


class Tracks(Record):
    label = "Track"
    layout = Folder("track.yaml")
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]
""",
        "refuges/quillbrook/refuge.yaml": "id: refuge-quillbrook\nname: Quillbrook Marsh\n",
        "refuges/quillbrook/tracks/otter/track.yaml": "id: track-otter\n",
    }
    found = compiled(tmp_path, files)

    assert listed(found.errors) == []
    assert found.graph.nodes["refuge-quillbrook"].props["slug"] == "quillbrook-marsh"
    assert "shared_rules" not in sys.modules


@pytest.mark.parametrize(
    "rule",
    [
        "seen.add(ctx.path)",
        'type(self).ids = getattr(self, "ids", {}); id = ctx.data()["id"]; '
        'node.set("code", self.ids.setdefault(id, id.upper()))',
    ],
    ids=["a set that no rule reads", "a memo in the class"],
)
def test_what_a_rule_keeps_and_changes_no_answer_is_no_mistake(tmp_path, rule):
    assert listed(compiled(tmp_path, with_rule(rule, named(3))).errors) == []


def test_a_module_that_cannot_run_twice_in_a_process_says_so(tmp_path):
    rules = with_rule("pass")
    rules["manifests/refuges.py"] += """
if hasattr(random, "of_the_refuges"):
    raise ValueError("the refuges are there already")

random.of_the_refuges = True
"""
    repo, _, head = graph_repo(tmp_path / "data", with_imports(rules))
    plan = Compiler(repo).plan(None, head)

    assert listed(plan.errors) == [
        "MANIFEST_LOAD_ERROR manifests/refuges.py: when it runs for the second time in one process, "
        "ValueError: the refuges are there already"
    ]


# --- which records run again --------------------------------------------------


def test_a_share_of_many_records_runs_again(tmp_path, monkeypatch):
    """The first records of a kind and about one in eight of the others."""
    monkeypatch.setattr(twice_module, "FIRST_OF_A_KIND", 10)
    rule = 'node.set("position", next(number))'
    found, = compiled(tmp_path, with_rule(rule, named(400))).errors

    assert 10 + 20 < found.count < 10 + 90


def test_the_modules_run_three_times_for_any_number_of_records(
    tmp_path,
    capsys,
):
    rules = with_rule("pass", named(30))
    rules["manifests/refuges.py"] += "\nprint('loaded')\n"
    compiled(tmp_path, rules)

    assert capsys.readouterr().out == "loaded\n" * 3


def test_the_runs_of_a_record_read_its_file_once(tmp_path, monkeypatch):
    read = []

    def noted(data, suffix):
        read.append(data)

        return read_document(data, suffix)

    monkeypatch.setattr(context, "read_document", noted)
    compiled(tmp_path, with_rule("pass"))

    assert read == [QUILLBROOK["refuges/quillbrook.yaml"].encode()]


def test_facts_with_two_answers_are_not_kept_in_a_cache(tmp_path):
    rule = 'node.set("position", next(number))'
    repo, _, head = graph_repo(tmp_path / "data", with_imports(with_rule(rule)))
    cache = Cache(tmp_path / "cache")
    first, second = (
        Compiler(repo, cache=cache).compile(head)
        for _ in range(2)
    )

    assert first == second and listed(first.errors) == listed(second.errors) != []


def test_facts_from_a_cache_run_no_rule(tmp_path, capsys):
    repo, _, head = graph_repo(tmp_path / "data", with_imports(with_rule("print(ctx.path)")))
    cache = Cache(tmp_path / "cache")
    Compiler(repo, cache=cache).compile(head)
    assert capsys.readouterr().out == "refuges/quillbrook.yaml\n" * 3

    Compiler(repo, cache=cache).compile(head)
    assert capsys.readouterr().out == ""


# --- a new process ------------------------------------------------------------


def compared(tmp_path, files: Files) -> tuple[str, ...]:
    repo, _, head = graph_repo(tmp_path / "data", with_imports(files))

    return compare_with_a_new_process(Compiler(repo), str(head))


def test_a_new_process_gives_the_graph_of_rules_that_hold_to_the_commit(
    tmp_path,
):
    rule = 'node.set("kinds", sorted(set(ctx.data()["birds"]))); node.refer("NEAR", "refuge-9", on_missing="defer")'

    assert compared(tmp_path, with_rule(rule)) == ()


def test_the_order_of_a_set_is_another_one_in_a_new_process(tmp_path):
    rule = 'node.set("kinds", list(set(ctx.data()["birds"])))'
    found, = compared(tmp_path, with_rule(rule))

    assert found.startswith('(refuge-quillbrook) kinds: ["')
    assert '"] in this process, ["' in found and found.endswith('"] in a new one')


@pytest.mark.parametrize("seed", ["0", "1", "2"])
def test_a_new_process_has_another_seed_for_hashes(
    tmp_path,
    monkeypatch,
    seed,
):
    """A job can set the seed that decides the order of a set."""
    monkeypatch.setenv("PYTHONHASHSEED", seed)
    found, = compared(tmp_path, with_rule('import os; node.set("seed", os.environ["PYTHONHASHSEED"])'))

    assert found.startswith(f'(refuge-quillbrook) seed: "{seed}" in this process, "')


def test_a_new_process_shows_what_a_package_kept(tmp_path, monkeypatch):
    """This process holds a setting that no other one has."""
    monkeypatch.setattr(sys, "of_this_process", True, raising=False)
    rule = """if hasattr(sys, "of_this_process"):
            node.label("Marked")
            node.refer("NEAR", "refuge-fernhollow", on_missing="defer")
        else:
            node.refer("NEAR", "refuge-quillbrook")"""
    files = with_rule(rule)
    files["manifests/refuges.py"] = "import sys\n" + files["manifests/refuges.py"]

    assert compared(tmp_path, files) == (
        "(refuge-quillbrook) label Marked: in this process alone",
        "(refuge-quillbrook)-[NEAR]->(refuge-quillbrook): in a new one alone",
    )


def test_a_reference_that_waits_in_one_process_alone_is_a_difference(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(sys, "of_this_process", True, raising=False)
    rule = """if hasattr(sys, "of_this_process"):
            node.refer("NEAR", "refuge-fernhollow", on_missing="defer")"""
    files = with_rule(rule)
    files["manifests/refuges.py"] = "import sys\n" + files["manifests/refuges.py"]

    assert compared(tmp_path, files) == ("the references that wait for a node, or the unused rules, differ",)


def test_an_error_of_the_new_process_alone_is_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "of_this_process", 1, raising=False)
    files = with_rule('node.set("setting", sys.of_this_process)')
    files["manifests/refuges.py"] = "import sys\n" + files["manifests/refuges.py"]
    found, = compared(tmp_path, files)

    assert found.startswith("in a new one alone: RULE_ERROR refuges/quillbrook.yaml: ")


def test_a_new_process_that_gives_no_plan_is_an_error(tmp_path, monkeypatch):
    broken = tmp_path / "graphstage"
    broken.mkdir()
    (broken / "__init__.py").write_text("raise ImportError('half of the package')\n")
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])

    with pytest.raises(GraphStageError, match="(?s)the new process gave no plan of .*half of the package"):
        compared(tmp_path, with_rule("pass"))
