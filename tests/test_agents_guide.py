"""AGENTS.md: its examples, its commands and the output that it quotes.

An agent follows the guide with nobody watching, so the tests take the code
out of the file itself. The examples are compiled, and the procedure is run in
an empty folder and against a database.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from datetime import date, datetime, time
from pathlib import Path

import pytest
import yaml

import graphstage
from graphstage import (
    Compiler,
    DocumentError,
    EdgeRule,
    Label,
    NodeManifest,
    __version__,
    read_document,
    render_plan,
)
from graphstage.node import CODES
from tests.support.database import run
from tests.support.guides import GSE, REPO_ROOT, Block, blocks_of, files_of, masked, written_graph
from tests.support.repos import mini_repo

pytestmark = pytest.mark.compiler

GUIDE = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
BLOCKS = blocks_of("AGENTS.md")
RULES = "manifests/graph.py"


def blocks_in(section: str) -> list[Block]:
    found = [
        block
        for block in BLOCKS
        if block.section == section
    ]
    assert found, f"AGENTS.md has no code block under {section!r}"

    return found


def section_of(heading: str) -> str:
    """The text under a heading, up to the next one."""
    return re.split(r"^#+ ", GUIDE.split(f"# {heading}\n", 1)[1], maxsplit=1, flags=re.M)[0]


EXAMPLE = files_of(blocks_in("An example"))


def compiled(tmp_path: Path, files: dict[str, str]):
    repo, _, head = mini_repo(tmp_path / "graph", files)

    return Compiler(repo).compile(head)


def with_the_classes_of(rules: str, classes: str) -> str:
    """The module with each of these classes in the place of the one that has
    its name, or at the end, and with every name of graphstage."""
    for body in re.split(r"\n\n\n(?=class )", classes.strip()):
        name = re.match(r"class (\w+)", body)[1]
        parts = re.split(r"\n\n\n(?=class )", rules.strip())
        kept = [
            body if part.startswith(f"class {name}(") else part
            for part in parts
        ]
        rules = "\n\n\n".join(kept if body in kept else [*kept, body])

    return re.sub(r"^from graphstage import .*$", "from graphstage import *", rules, flags=re.M)


# --- the examples -------------------------------------------------------------


def test_the_example_gives_the_graph_that_the_guide_shows(tmp_path):
    result = compiled(tmp_path, EXAMPLE)

    assert result.errors == result.warnings == result.unused == ()
    assert sorted(written_graph(result)) == sorted(blocks_in("An example")[-1].text.splitlines())


MODELS = list(dict.fromkeys(
    block.section
    for block in BLOCKS
    if block.text.startswith("(") and block.section != "An example"
))
PLACES = {
    "refuge": "refuges/{}/refuge.yaml",
    "region": "regions/{}.yaml",
    "agency": "agencies/{}.yaml",
}


@pytest.mark.parametrize("section", MODELS)
def test_a_model_gives_the_graph_that_the_guide_shows(tmp_path, section):
    """The classes of the section stand in for those of the example. A node
    that its result names and that has no file gets one with a key alone."""
    blocks = blocks_in(section)
    (classes,) = [
        block.text
        for block in blocks
        if block.language == "python"
    ]
    shown = blocks[-1].text.splitlines()
    files = files_of(blocks)
    others = {
        PLACES[kind].format(name): f"id: {kind}-{name}\n"
        for kind, name in re.findall(r"\((\w+)-([\w-]+)\)", blocks[-1].text)
        if f"id: {kind}-{name}\n" not in "".join(files.values())
    }
    result = compiled(tmp_path, files | others | {RULES: with_the_classes_of(EXAMPLE[RULES], classes)})
    keys = [
        source.facts.key
        for source in result.sources.values()
        if source.main in files
    ]
    given = [
        line
        for line in written_graph(result)
        if line.startswith(tuple(f"({key})" for key in keys))
    ]

    assert (result.errors, result.warnings) == ((), ())
    assert set(shown) <= set(written_graph(result))

    if "]->(" in blocks[-1].text:
        assert given == shown


def test_the_modules_of_the_guide_share_a_base_class(tmp_path):
    files = {
        "manifests/graph.py": "from graphstage import GraphRules\n\n\nclass Graph(GraphRules):\n    pass\n",
        "regions/harbor.yaml": EXAMPLE["regions/harbor.yaml"],
        **files_of(blocks_in("Several modules")),
    }
    result = compiled(tmp_path, files)

    assert result.errors == result.warnings == result.unused == ()
    assert written_graph(result) == ['(region-harbor :Region {id: "region-harbor", name: "Harbor Region"})']


def test_every_declaration_of_the_table_is_one_of_graphstage():
    names = {
        **vars(graphstage),
        "Agencies": Label("Agency"),
        "Refuges": Label("Refuge"),
    }
    column = [
        row.split(" | ")[1]
        for row in section_of("From the data to a declaration").splitlines()
        if row.startswith("| ")
    ]
    codes = [
        cell.strip("`")
        for cell in column
        if cell.startswith("`")
    ]
    known = {*vars(NodeManifest), *EdgeRule.__dataclass_fields__}

    assert len(codes) == 17

    for code in codes:
        given = eval(f"dict({code})" if re.match(r"\w+ ?=", code) else f"dict(edges={code})", names)

        assert given.keys() <= known

        if given.keys() <= EdgeRule.__dataclass_fields__.keys():
            EdgeRule("near", **{"type": None if "type_from" in given else "NEAR", "key_from": "to", **given})


def test_the_guide_has_the_models_it_is_meant_to_have():
    """A section whose blocks are written in another form would be passed over."""
    assert len(MODELS) == 5


def test_the_python_blocks_follow_the_layout_of_the_repository():
    spec = importlib.util.spec_from_file_location("check_layout", REPO_ROOT / "tools" / "check_layout.py")
    layout = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = layout
    spec.loader.exec_module(layout)

    for block in BLOCKS:
        if block.language == "python":
            assert layout.check(block.section, block.text) == []


# --- what is not loaded, and rules that apply to nothing ----------------------


def test_the_quoted_warning_is_that_of_a_misspelled_marker(tmp_path):
    files = EXAMPLE | {"refuges/fernhollow/refuge.yml": "id: refuge-fernhollow\n"}
    repo, _, head = mini_repo(tmp_path / "graph", files)

    assert blocks_in("Unclaimed files")[0].text in render_plan(Compiler(repo).plan(None, head))


def test_the_quoted_ignore_paths_cover_the_files_of_other_tools(tmp_path):
    rules = with_the_classes_of(EXAMPLE[RULES], blocks_in("Unclaimed files")[1].text)
    others = {".github/workflows/load.yaml": "on: push\n", "lookups/names/short.yaml": "a: b\n"}

    assert len(compiled(tmp_path / "before", EXAMPLE | others).warnings) == 2
    assert compiled(tmp_path / "after", EXAMPLE | others | {RULES: rules}).warnings == ()


def test_a_misspelled_field_shows_among_the_unused_rules_alone(tmp_path):
    rules = EXAMPLE[RULES].replace('"region", "IN_REGION"', '"regoin", "IN_REGION"')
    repo, _, head = mini_repo(tmp_path / "graph", EXAMPLE | {RULES: rules})
    plan = Compiler(repo).plan(None, head)

    assert blocks_in("Unused rules")[0].text in render_plan(plan)
    assert (plan.warnings, plan.errors, plan.pending) == ((), (), ())


def test_every_code_of_the_guide_is_one_of_graphstage():
    named = set(re.findall(r"`([A-Z]+(?:_[A-Z]+)+)`", GUIDE)) - {"HAS_TRACK", "PARENT_OF"}

    assert "UNCLAIMED_FILE" in GUIDE
    assert named and named <= CODES


# --- data files ---------------------------------------------------------------

READ_AS = {
    "A number": (int, float),
    "A truth value": bool,
    "A date": date,
    "A date with a time": datetime,
    "A time of day": time,
}


def test_text_without_quotes_is_read_as_the_guide_says():
    rows = re.findall(r"^\| (`.*) \| (An? [^|]*) \|$", section_of("Text without quotes in YAML"), flags=re.M)

    assert {said for _, said in rows} == {*READ_AS, "An error that says what to write"}

    for written, said in rows:
        for text in re.findall(r"`([^`]+)`", written):
            data = f"field: {text}\n".encode()

            if said not in READ_AS:
                with pytest.raises(DocumentError):
                    read_document(data, ".yaml")

                continue

            value = read_document(data, ".yaml")["field"]

            assert isinstance(value, READ_AS[said]), text
            assert isinstance(value, datetime) == (said == "A date with a time")
            assert isinstance(value, bool) == (said == "A truth value")
            assert read_document(f'field: "{text}"\n'.encode(), ".yaml") == {"field": text}


@pytest.fixture(scope="module")
def dumper():
    """The class of the guide, as a program gets it that copies the block."""
    names: dict[str, object] = {}
    exec(compile(blocks_in("Many files")[0].text, "dumper.py", "exec"), names)

    return names["Dumper"]


def test_the_dumper_writes_every_value_so_that_it_is_read_back(dumper):
    record = {
        "id": "refuge-quillbrook",
        "gate": time(9, 30),
        "gates": [time(6, 5), time(18, 45, 30, 250_000)],
        "opened": date(1987, 5, 2),
        "counted": datetime(2026, 11, 2, 9, 0),
        "size": 12,
        "share": 1e16,
        "guided": False,
        "texts": [
            "09:30", "6:30", "09:30:15.5", "2026-11-02", "2026-11-02T09:00", "2026-1-2", "01849", "1e3", "0o17",
            "-.5", "12", "1.10", "yes", "null", "~", "", " lot #4", "a: b", "two\nlines", "a\u2028b", "caf\u00e9",
        ],
    }
    written = yaml.dump(record, Dumper=dumper, sort_keys=False, allow_unicode=True)

    assert read_document(written.encode(), ".yaml") == record
    assert written.startswith("id: refuge-quillbrook\ngate: 09:30:00\n")


def test_safe_dump_alone_turns_a_text_into_a_time():
    """The reason for the class of the guide."""
    written = yaml.safe_dump({"gate": "09:30"})

    assert read_document(written.encode(), ".yaml") == {"gate": time(9, 30)}


# --- the commands -------------------------------------------------------------


def test_the_link_for_a_copy_of_the_guide_leads_to_the_reference_of_this_version():
    assert f"https://github.com/mikewheel/graph-staging-experiment/blob/v{__version__}/SPEC.md" in GUIDE


@pytest.fixture()
def folder(tmp_path) -> Path:
    """The data repository after steps 1 to 3 of the procedure: the lines of
    step 1 that install nothing, and the files of the example."""
    folder = tmp_path / "my-graph"
    folder.mkdir()
    (setup,) = blocks_in("1. Create the repository")

    for line in setup.text.splitlines():
        if line.startswith(("git ", "printf ")):
            follow(line, folder)

    for path, text in EXAMPLE.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")

    return folder


def follow(commands: str, folder: Path) -> str:
    """What the lines of a shell block print, with this checkout as the
    installed graphstage."""
    git = {
        f"GIT_{role}_{what}": value
        for role in ("AUTHOR", "COMMITTER")
        for what, value in (("NAME", "guide"), ("EMAIL", "guide@graph-staging.local"))
    }
    ran = subprocess.run(
        ["sh", "-c", commands.replace(".venv/bin/gse", " ".join(map(quoted, GSE)))],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        cwd=folder,
        env={**os.environ, **git, "PYTHONPATH": str(REPO_ROOT), "PYTHONIOENCODING": "utf-8"},
    )

    return ran.stdout


def quoted(word: str) -> str:
    return f"'{word}'"


def test_the_first_plan_prints_what_the_guide_quotes(folder):
    commands, shown = blocks_in("4. Commit and plan")

    assert masked(follow(commands.text, folder)) == masked(shown.text)


@pytest.mark.neo4j
def test_the_procedure_leads_to_a_graph_that_equals_the_commit(db, folder):
    follow(blocks_in("4. Commit and plan")[0].text, folder)
    commands, shown = blocks_in("5. Load and check")

    assert masked(follow(commands.text, folder)) == masked(shown.text)

    marker = folder / "refuges" / "quillbrook" / "refuge.yaml"
    marker.write_text(marker.read_text(encoding="utf-8").replace("role: owner", "role: partner"), encoding="utf-8")
    review, load = blocks_in("Changing the graph")
    printed = follow(review.text, folder)

    assert "exit status 0\n" in printed
    assert "Summary: 1 op(s), 0 pending, 0 new name(s), 0 warning(s), 0 error(s)\n" in printed
    assert "set: role" in (folder / "plan.txt").read_text(encoding="utf-8")
    assert follow(load.text, folder).endswith(": 4 node(s), 3 relationship(s)\nexit status 0\n")
    assert follow("git status --short", folder) == ""
    assert follow(".venv/bin/gse check HEAD --fresh; echo $?", folder).endswith("\n0\n")


@pytest.mark.neo4j
def test_a_plan_from_the_graph_removes_drift_and_leaves_what_others_added(
    db,
    folder,
):
    follow(blocks_in("4. Commit and plan")[0].text, folder)
    follow(blocks_in("5. Load and check")[0].text, folder)
    run(db, "MATCH (n {_key: 'refuge-quillbrook'}) SET n.name = 'Quill', n:Popular")
    run(db, "MATCH (n {_key: 'refuge-quillbrook'}) CREATE (:Note {text: 'kept'})-[:ABOUT]->(n)")

    assert follow(".venv/bin/gse check; echo $?", folder).endswith("\n1\n")

    repair, look = blocks_in("A graph that differs from its commit")

    assert follow(repair.text, folder).endswith(": 4 node(s), 3 relationship(s)\nexit status 0\n")
    assert len(run(db, "MATCH (:Note)-[:ABOUT]->(:Refuge {name: 'Quillbrook Preserve'}) RETURN 1")) == 1

    run(
        db,
        "MATCH (a {_key: 'track-otter-loop'}), (b {_key: 'region-harbor'}) CREATE (a)-[:IN_REGION]->(b)",
    )

    assert follow(".venv/bin/gse check; echo $?", folder).endswith("\n0\n")
    assert [
        list(row.values())
        for row in run(db, look.text)
    ] == [["track-otter-loop", "IN_REGION", "region-harbor"]]


@pytest.mark.neo4j
def test_the_query_of_the_guide_reads_the_graph_of_the_example(db, folder):
    follow(blocks_in("4. Commit and plan")[0].text, folder)
    follow(blocks_in("5. Load and check")[0].text, folder)
    (command,) = blocks_in("Querying the graph")
    (query,) = re.findall(r'"(MATCH .*)"', command.text)

    assert [
        list(row.values())
        for row in run(db, query)
    ] == [["Quillbrook Preserve", "owner", "Tamberly Lands"]]
