"""The version, and the names and patterns that a dependent project imports."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

import graphstage
from graphstage.manifest import IDENTIFIER_RE, PATH_REF_RE

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("guide", ["README.md", "AGENTS.md"])
def test_the_install_line_names_the_release_of_this_version(guide):
    text = (REPO_ROOT / guide).read_text(encoding="utf-8")
    refs = re.findall(r"git\+https://\S+?\.git([^\s\"]*)", text)

    assert refs == [f"@v{graphstage.__version__}"]


def test_the_release_notes_start_with_this_version():
    notes = (REPO_ROOT / "graphstage" / "README.md").read_text(encoding="utf-8")
    releases = re.findall(r"^### (\d\S*)$", notes, flags=re.M)

    assert releases[0] == graphstage.__version__


def test_the_names_that_the_release_notes_call_new_are_exported():
    notes = (REPO_ROOT / "graphstage" / "README.md").read_text(encoding="utf-8")
    listed = " ".join(re.findall(r"^New in `graphstage\.__all__`: (.*)$", notes, flags=re.M))
    names = set(re.findall(r"`(\w+)`", listed))

    assert "same_scalar" in names
    assert names <= set(graphstage.__all__)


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


@pytest.mark.parametrize("method", ["match", "fullmatch", "search"])
@pytest.mark.parametrize(
    "pattern, whole, partial",
    [
        (IDENTIFIER_RE, "MEMBER_OF", ["a-b", "a\n", " a", "1a", ""]),
        (PATH_REF_RE, "people/ada lovelace.yaml", ["a.yaml\n", "a.yaml/b", "/a.yaml", "a.yamlx", "a"]),
    ],
    ids=["IDENTIFIER_RE", "PATH_REF_RE"],
)
def test_a_pattern_matches_the_whole_text_or_nothing(
    method,
    pattern,
    whole,
    partial,
):
    assert getattr(pattern, method)(whole)
    assert [
        text
        for text in partial
        if getattr(pattern, method)(text)
    ] == []
