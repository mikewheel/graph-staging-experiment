"""tools/check_upgrade.py: when it writes to a database, and the repository
with every declaration that it loads."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from dataclasses import MISSING, fields
from pathlib import Path

import pytest

import graphstage.manifest
from graphstage import Compiler, EdgeRule, FieldIdentity, GraphRules, Node, NodeManifest, ParentEdge, Part
from graphstage.context import ContextParent, SourceContext
from graphstage.settings import Neo4jSettings
from tests.support.database import contents, first_plan
from tests.support.repos import files_in, mini_repo

pytest.importorskip("neo4j")

REPO_ROOT = Path(__file__).resolve().parents[1]
FILES = files_in(REPO_ROOT / "tests" / "every_declaration")
NOWHERE = "bolt://127.0.0.1:1"


def load_tool():
    """The tool as a module, loaded by its path because `tools/` holds scripts."""
    spec = importlib.util.spec_from_file_location("check_upgrade", REPO_ROOT / "tools" / "check_upgrade.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


check_upgrade = load_tool()

# --- the repository with every declaration ------------------------------------


@pytest.mark.compiler
def test_every_file_and_rule_of_the_repository_gives_something(tmp_path):
    repo, _, head = mini_repo(tmp_path / "data", FILES)
    found = Compiler(repo).compile(head)

    assert (found.errors, found.warnings, found.unused) == ((), (), ())
    assert [edge.dst for edge in found.pending] == ["refuge-otterbank", "refuge-quillbrook/3"]


def names_of(holder: type) -> list[str]:
    return [
        name
        for name in vars(holder)
        if not name.startswith("_")
    ]


def test_the_repository_holds_every_declaration_and_every_option():
    """So that a check of an upgrade loads what each of them gives. A new one
    belongs there too."""
    manifests = "\n".join(
        text
        for path, text in FILES.items()
        if path.startswith("manifests/")
    )
    classes = [
        name
        for name, declared in vars(graphstage.manifest).items()
        if name in graphstage.__all__ and getattr(declared, "__module__", "") == "graphstage.manifest"
    ]
    options = [
        option.name
        for rule in (EdgeRule, FieldIdentity, ParentEdge, Part)
        for option in fields(rule)
        if option.default is not MISSING and option.name != "type"  # which has no name where it is written
    ]
    arguments = [
        argument.name
        for name in names_of(Node)
        for argument in inspect.signature(getattr(Node, name)).parameters.values()
        if argument.kind is argument.KEYWORD_ONLY
    ]
    written = [
        *classes,
        *(
            f"{name}="
            for name in (*options, *arguments)
        ),
        *(
            f"    {name} = "
            for name in (*names_of(GraphRules), *names_of(NodeManifest))
            if name not in ("matches", "project")
        ),
        *(
            f"node.{name}("
            for name in names_of(Node)
        ),
        *(
            f"ctx.{name}"
            for name in names_of(SourceContext)
        ),
        *(
            f"parent.{name}"
            for name in names_of(ContextParent)
        ),
    ]

    assert {"EdgeRule", "position_as=", "    flatten = ", "node.refer(", "ctx.children", "parent.path"} <= {*written}
    assert [
        text
        for text in written
        if text not in manifests
    ] == []


# --- when the tool writes to a database ---------------------------------------


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"NEO4J_URI": NOWHERE, "NEO4J_DATABASE": "somebodys"}, "NEO4J_DATABASE is set"),
        ({"NEO4J_URI": "", "NEO4J_DATABASE": ""}, "NEO4J_URI "),
    ],
)
def test_the_tool_needs_a_database_that_may_be_wiped(
    monkeypatch,
    settings,
    reason,
):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)

    monkeypatch.setattr(check_upgrade, "installed", None)

    with pytest.raises(SystemExit, match=reason):
        check_upgrade.main(["check_upgrade.py", "v0.3.0"])


@pytest.mark.neo4j
def test_the_tool_leaves_a_graph_that_was_there(monkeypatch, db):
    from graphstage.db import apply_plan

    apply_plan(db, first_plan())
    before = contents(db)
    monkeypatch.setattr(check_upgrade, "installed", None)

    with pytest.raises(SystemExit, match="holds a graph of graphstage"):
        check_upgrade.main(["check_upgrade.py", "v0.3.0"])

    assert contents(db) == before


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-ins are shell scripts")
def test_the_tool_stops_before_a_release_that_reads_another_address(tmp_path):
    """As one does that has other names for the settings."""
    for name, line in {"python": "echo neo4j://127.0.0.1:7687", "gse": "echo $* >> calls"}.items():
        program = tmp_path / name
        program.write_text(f"#!/bin/sh\n{line}\n")
        program.chmod(0o755)

    env = check_upgrade.environment(Neo4jSettings(NOWHERE, "neo4j", "unused", rewritten=False))

    with pytest.raises(check_upgrade.Failed, match="would write to neo4j://127.0.0.1:7687"):
        check_upgrade.check(tmp_path, [tmp_path], env)

    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize(
    ("problem", "calls"),
    [
        ("error: the server refused the user", ["load"]),
        ("REIDENTIFICATION_UNSUPPORTED refuges/marsh", ["load", "clear", "load"]),
    ],
)
def test_the_tool_clears_a_graph_after_a_failed_load_when_keys_changed(
    tmp_path,
    problem,
    calls,
):
    mini_repo(tmp_path, FILES)
    called = []

    def before(command: str, *_: str) -> str:
        called.append(command)

        if command == "load":
            raise check_upgrade.Failed(problem)

        return ""

    with pytest.raises(check_upgrade.Failed):
        check_upgrade.go_on(before, None, tmp_path)

    assert called == calls


def test_no_variable_leads_a_program_to_other_code_or_another_database(
    monkeypatch,
):
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    monkeypatch.setenv("NEO4J_DATABASE", "somebodys")
    monkeypatch.setenv("LOCAL_NEO4J_URI", "bolt://127.0.0.1:2")
    env = check_upgrade.environment(Neo4jSettings(NOWHERE, "neo4j", "unused", rewritten=False))

    assert not {"PYTHONPATH", "NEO4J_DATABASE"} & env.keys()
    assert env["LOCAL_NEO4J_URI"] == env["NEO4J_URI"] == NOWHERE
