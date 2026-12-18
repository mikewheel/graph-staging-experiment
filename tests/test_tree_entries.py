"""Symbolic links and submodules in the tree being compiled.

The compiler reads the regular files of one commit. It does not follow a
link or enter a submodule, and it says so wherever reading the entry as a
file would change the graph.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CompileFailed,
    compile_delta,
    compile_errors,
    git_delta,
    materialize,
    state_ops,
)
from tests.support.compiler_harness import LINK, SUBMODULE, raw_repo

pytestmark = pytest.mark.compiler

THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

PARENT = {
    "manifests/things.py": THINGS,
    "things/a.yaml": "id: a\n",
    "things/b.yaml": "id: b\nbuddy: things/a.yaml\n",
}
DATA = {b"a.yaml": b"id: a\n", b"b.yaml": b"id: b\nbuddy: things/a.yaml\n"}
A_COMMIT = b"\x11" * 20


def errors_of_both(tmp_path, entries: dict[bytes, object]) -> list:
    """The errors of compiling PARENT -> a head commit with `entries`, after
    checking that the rebuild of the head reports the same ones and that the
    plan changes nothing."""
    repo, old, new = raw_repo(tmp_path, entries, parent_files=PARENT)

    with pytest.raises(CompileFailed) as rebuild:
        materialize(repo, new)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert compile_errors(cs) == list(rebuild.value.errors)
    assert state_ops(cs) == []

    return compile_errors(cs)


@pytest.mark.parametrize(
    "manifests, what",
    [
        ((LINK, b"rules"), "a symbolic link"),
        ((SUBMODULE, A_COMMIT), "a submodule"),
        (b"not a folder\n", "a file"),
    ],
)
def test_rules_that_are_not_a_folder_of_the_commit_are_refused(tmp_path, manifests, what):
    """Read as a commit with no rules, this would be a plan that deletes
    every node."""
    entries = {
        b"manifests": manifests,
        b"rules": {b"things.py": THINGS.encode()},
        b"things": DATA,
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests")
    assert f"is {what} in this commit" in error.detail


@pytest.mark.parametrize(
    "module, what",
    [
        ((LINK, b"../rules/things.py"), "a symbolic link"),
        ((SUBMODULE, A_COMMIT), "a submodule"),
    ],
)
def test_a_manifest_module_that_is_not_a_file_is_refused(tmp_path, module, what):
    entries = {
        b"manifests": {b"things.py": module},
        b"rules": {b"things.py": THINGS.encode()},
        b"things": DATA,
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/things.py")
    assert f"is {what}" in error.detail


def test_a_claimed_data_file_that_is_a_link_is_refused(tmp_path):
    entries = {
        b"manifests": {b"things.py": THINGS.encode()},
        b"things": DATA | {b"c.yaml": (LINK, b"a.yaml")},
    }

    (error,) = errors_of_both(tmp_path, entries)

    assert (error.code, error.subject) == ("PARSE_ERROR", "things/c.yaml")
    assert "is a symbolic link" in error.detail


def test_links_and_submodules_no_manifest_claims_are_ignored(tmp_path):
    entries = {
        b"manifests": {b"things.py": THINGS.encode()},
        b"things": DATA,
        b"notes": {b"alias.yaml": (LINK, b"../things/a.yaml")},
        b"vendor": {b"lib.json": (SUBMODULE, A_COMMIT)},
        b"shared.yaml": (SUBMODULE, A_COMMIT),
    }
    repo, old, new = raw_repo(tmp_path, entries, parent_files=PARENT)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert cs == []
    assert set(materialize(repo, new).nodes) == {"a", "b"}
