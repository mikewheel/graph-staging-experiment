"""The package as a dependent project gets it: the version, the names and the
exceptions that it exports, and what it needs to be imported."""

from __future__ import annotations

import os
import pickle
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

import graphstage
from graphstage import errors

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("guide", ["README.md", "AGENTS.md", "docs/ci.md"])
def test_the_install_line_names_the_release_of_this_version(guide):
    text = (REPO_ROOT / guide).read_text(encoding="utf-8")
    refs = re.findall(r"git\+https://\S+?\.git([^\s\"]*)", text)

    assert set(refs) == {f"@v{graphstage.__version__}"}


def test_the_package_is_built_with_the_version_it_holds():
    built = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert built["project"]["dynamic"] == ["version"]
    assert built["tool"]["setuptools"]["dynamic"] == {"version": {"attr": "graphstage.__version__"}}


def test_every_public_name_of_the_package_is_exported():
    public = {
        name
        for name, value in vars(graphstage).items()
        if not name.startswith("_") and not isinstance(value, ModuleType)
    }

    assert public - {"annotations"} == set(graphstage.__all__)
    assert len(graphstage.__all__) == len(set(graphstage.__all__))


def test_a_caller_can_catch_every_exception_of_the_package_by_its_base():
    raised = {
        name: value
        for name, value in vars(errors).items()
        if isinstance(value, type) and value.__module__ == errors.__name__
    }

    assert raised.keys() <= set(graphstage.__all__)

    for error in raised.values():
        assert issubclass(error, graphstage.GraphStageError)

    assert issubclass(graphstage.PlanFormatError, ValueError)
    assert issubclass(graphstage.OpError, ValueError)


@pytest.mark.parametrize(
    "error",
    [
        graphstage.DocumentError(((1, "yes reads as true"), (None, "no line"))),
        graphstage.RulesError((graphstage.CompileError("PARSE_ERROR", "a.yaml", "holds nothing"),)),
        graphstage.PlanUnappliable((graphstage.CompileError("PARSE_ERROR", "a.yaml", "holds nothing"),)),
        graphstage.LoadRefused("does not come after 1a2b3c4", "allow_rewind", {"from": "1a2b3c4", "to": "5d6e7f8"}),
        graphstage.PlanFormatError("no plan"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_an_exception_passes_from_one_process_to_another(error):
    """A pool of processes ends when an exception of a call cannot be read."""
    copied = pickle.loads(pickle.dumps(error))

    assert type(copied) is type(error)
    assert str(copied) == str(error)
    assert vars(copied) == vars(error)


@pytest.mark.parametrize("installed", [False, True])
def test_importing_the_package_leaves_the_neo4j_driver_alone(installed):
    """`pip install graphstage` leaves the driver out, and a program that only
    compiles does not wait for it to load."""
    hidden = "" if installed else "sys.modules['neo4j'] = None\n"
    code = f"import sys\n{hidden}from graphstage import *\nprint(sorted(sys.modules.keys() & {{'neo4j'}}), Compiler)"
    printed = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO_ROOT), *sys.path])},
        capture_output=True,
        text=True,
        check=True,
    )

    assert printed.stdout == f"{[] if installed else ['neo4j']} <class 'graphstage.compiler.Compiler'>\n"
