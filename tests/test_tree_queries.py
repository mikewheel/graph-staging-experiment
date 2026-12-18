"""Predicates that read the tree: `ctx.exists()` and `ctx.children()`.

Such a predicate ties a file's labels, its key, and whether it is a node at
all to paths outside the file. A commit that changes one of those paths has
to recompile the file even though the file is not in the diff. Each test is
an oracle check on a two-commit repo.
"""

from __future__ import annotations

import pytest

from graphstage import (
    AddLabel,
    CreateNode,
    DeleteNode,
    RemoveLabel,
    compile_errors,
    compile_warnings,
    state_ops,
)
from graphstage.compile import _EdgeResolver, _moved_by_the_tree
from graphstage.gitio import TreeView
from graphstage.loader import load_manifests
from tests.support.compiler_harness import as_bag, compile_and_check, compile_pair, mini_repo

pytestmark = pytest.mark.compiler

THINGS = '''\
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

# Things again, with the path as their declared identity.
PATH_KEYED = '''\
from graphstage import NodeManifest, PathIdentity


class Things(NodeManifest):
    label = "Thing"
    identity = PathIdentity()

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''

# Matches things/ only while flags/on.yaml exists.
GATED = '''\
from graphstage import {imports}NodeManifest


class Gated(NodeManifest):
    label = "Gated"
{identity}
    def matches(self, ctx):
        return ctx.path.startswith("things/") and ctx.exists("flags/on.yaml")
'''

# Labels every thing :Crowded once the folder holds more than one file.
CROWDED = '''\
from graphstage import NodeManifest


class Crowded(NodeManifest):
    label = "Crowded"

    def matches(self, ctx):
        return ctx.path.startswith("things/") and len(ctx.children("things")) > 1
'''


BY_THE_TREE = "identity key changed by a rule that reads the tree"


def gated(identity: bool = False) -> str:
    if not identity:
        return GATED.replace("{imports}", "").replace("{identity}", "")

    return GATED.replace("{imports}", "FieldIdentity, ").replace(
        "{identity}", '    identity = FieldIdentity("id")\n'
    )


def test_exists_flips_a_label_on_a_file_outside_the_diff(tmp_path):
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(),
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"flags/on.yaml": "id: on\n"}
    repo, old, new = mini_repo(tmp_path / "on", child, parent_files=parent)

    assert compile_and_check(repo, old, new) == [AddLabel("things/x.yaml", "Gated")]

    repo, old, new = mini_repo(tmp_path / "off", parent, parent_files=child)

    assert compile_and_check(repo, old, new) == [RemoveLabel("things/x.yaml", "Gated")]


def test_exists_makes_and_unmakes_a_node_outside_the_diff(tmp_path):
    """Gated is the only manifest over things/, so x is a node only while the
    flag file exists."""
    parent = {
        "manifests/gated.py": gated(),
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"flags/on.yaml": "id: on\n"}
    repo, old, new = mini_repo(tmp_path / "on", child, parent_files=parent)

    assert compile_and_check(repo, old, new) == [
        CreateNode("things/x.yaml", frozenset({"Gated"}), {"id": "x"})
    ]

    repo, old, new = mini_repo(tmp_path / "off", parent, parent_files=child)

    assert compile_and_check(repo, old, new) == [DeleteNode("things/x.yaml")]


def test_children_relabels_the_files_already_in_the_folder(tmp_path):
    parent = {
        "manifests/things.py": THINGS,
        "manifests/crowded.py": CROWDED,
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"things/y.yaml": "id: y\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert as_bag(state_ops(cs)) == as_bag(
        [
            AddLabel("things/x.yaml", "Crowded"),
            CreateNode("things/y.yaml", frozenset({"Crowded", "Thing"}), {"id": "y"}),
        ]
    )


def test_a_tree_query_can_change_the_key_of_a_file_outside_the_diff(tmp_path):
    """Gated proposes FieldIdentity("id") and matches only once the flag
    exists. x moves from its path key to `x`: the old node is destroyed, the
    new one created, and the plan says so."""
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(identity=True),
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"flags/on.yaml": "id: on\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert as_bag(state_ops(cs)) == as_bag(
        [
            DeleteNode("things/x.yaml"),
            CreateNode("x", frozenset({"Gated", "Thing"}), {"id": "x"}),
        ]
    )
    (warning,) = compile_warnings(cs)
    assert warning.code == "REIDENTIFICATION"
    assert warning.subject == "things/x.yaml"
    assert warning.detail.startswith(f"{BY_THE_TREE}: 'things/x.yaml' -> 'x'")


def test_a_tree_query_can_put_a_file_outside_the_diff_in_error(tmp_path):
    """Things keys x by its path. Once the flag exists Gated claims x as well
    and proposes its id, so the two rules disagree about a file the commit
    did not touch."""
    parent = {
        "manifests/things.py": PATH_KEYED,
        "manifests/gated.py": gated(identity=True),
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"flags/on.yaml": "id: on\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_pair(repo, old, new)

    assert [
        (error.code, error.subject)
        for error in compile_errors(cs)
    ] == [
        ("IDENTITY_CONFLICT", "things/x.yaml")
    ]
    assert state_ops(cs) == []


@pytest.mark.parametrize("mode", ["incremental", "full-refresh"])
def test_a_key_moved_by_the_tree_is_reported_as_such_when_the_file_is_edited_too(
    tmp_path,
    mode,
):
    """The flag arrives and x gains a name in one commit. x's id is the same,
    so the flag is what moved its key."""
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(identity=True),
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"flags/on.yaml": "id: on\n", "things/x.yaml": "id: x\nname: X\n"}

    if mode == "full-refresh":
        child |= {"manifests/things.py": THINGS + "\n# an unrelated edit\n"}

    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (warning,) = compile_warnings(compile_and_check(repo, old, new))

    assert warning.detail.startswith(f"{BY_THE_TREE}: 'things/x.yaml' -> 'x'")


@pytest.mark.parametrize("mode", ["incremental", "full-refresh"])
def test_a_key_moved_by_an_edit_is_reported_as_such_next_to_a_tree_query(
    tmp_path,
    mode,
):
    """The flag is there at both commits, and x's id is edited."""
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(identity=True),
        "flags/on.yaml": "id: on\n",
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"things/x.yaml": "id: x2\n"}

    if mode == "full-refresh":
        child |= {"manifests/things.py": THINGS + "\n# an unrelated edit\n"}

    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (warning,) = compile_warnings(compile_and_check(repo, old, new))

    assert warning.detail.startswith("identity key edited in place: 'x' -> 'x2'")


def test_files_whose_answers_did_not_change_are_left_alone(tmp_path):
    """The flag exists at both commits, so x's tree query has the same answer
    and x is not recompiled. The changeset holds the new file and no more."""
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(),
        "flags/on.yaml": "id: on\n",
        "things/x.yaml": "id: x\n",
    }
    child = parent | {"things/y.yaml": "id: y\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert cs == [CreateNode("things/y.yaml", frozenset({"Gated", "Thing"}), {"id": "y"})]


def recompiled_outside_the_diff(repo, old, new) -> list[str]:
    """The files `old -> new` recompiles although the diff does not list them."""
    new_tree = TreeView(repo, new)
    resolver = _EdgeResolver(load_manifests(repo, new_tree), new_tree)
    in_the_diff = set(new_tree.data_paths()) - set(TreeView(repo, old).data_paths())

    return _moved_by_the_tree(resolver, TreeView(repo, old), new_tree.data_paths(), in_the_diff)


def test_only_files_whose_answers_changed_are_recompiled(tmp_path):
    """x asks whether the flag exists. A commit that adds the flag changes the
    answer, and a commit that adds an unrelated file does not."""
    parent = {
        "manifests/things.py": THINGS,
        "manifests/gated.py": gated(),
        "things/x.yaml": "id: x\n",
    }
    repo, old, new = mini_repo(tmp_path / "flag", parent | {"flags/on.yaml": "id: on\n"}, parent_files=parent)

    assert recompiled_outside_the_diff(repo, old, new) == ["things/x.yaml"]

    repo, old, new = mini_repo(tmp_path / "other", parent | {"notes/n.yaml": "id: n\n"}, parent_files=parent)

    assert recompiled_outside_the_diff(repo, old, new) == []
