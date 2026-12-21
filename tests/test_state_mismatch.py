"""What `compile_delta` raises when its arguments do not fit together.

`prev` is the graph at the old commit and `delta` the diff of the two commits
(SPEC §3.2). A library caller passes both, and `gse plan` builds both, so
there only a manifest that gives two answers for one file leads here.
"""

from __future__ import annotations

import pytest

from graphstage import (
    GraphStageError,
    Snapshot,
    StateMismatchError,
    compile_delta,
    git_delta,
    materialize,
)
from tests.support.compiler_harness import mini_repo

pytestmark = pytest.mark.compiler

PEOPLE = '''\
from graphstage import FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

OLD = {
    "manifests/people.py": PEOPLE,
    "people/alice.yaml": "id: alice\n",
    "people/bob.yaml": "id: bob\nage: 1\n",
}
NEW = OLD | {
    "people/bob.yaml": "id: bob\nage: 2\n",
    "people/carol.yaml": "id: carol\n",
}


def without(state: Snapshot, key: str) -> Snapshot:
    nodes = {
        other: record
        for other, record in state.nodes.items()
        if other != key
    }

    return Snapshot(nodes, state.edges)


@pytest.mark.parametrize(
    "change_prev, stray, named",
    [
        (lambda prev: without(prev, "alice"), [], "'people/alice.yaml' has the key 'alice' under people.People"),
        (lambda prev: without(prev, "bob"), [], "'people/bob.yaml' has the key 'bob' under people.People"),
        (
            lambda prev: Snapshot(prev.nodes | {"carol": prev.nodes["alice"]}, prev.edges),
            [],
            "'people/carol.yaml' has the key 'carol' under people.People",
        ),
        (lambda prev: prev, [("D", "people/dan.yaml")], "the delta lists D 'people/dan.yaml'"),
        (lambda prev: prev, [("M", "people/dan.yaml")], "the delta lists M 'people/dan.yaml'"),
    ],
    ids=["untouched file", "modified file", "new file's key", "stray delete", "stray edit"],
)
def test_a_state_or_a_delta_of_another_commit_is_named(
    tmp_path,
    change_prev,
    stray,
    named,
):
    repo, old, new = mini_repo(tmp_path, NEW, parent_files=OLD)
    prev = change_prev(materialize(repo, old))

    with pytest.raises(StateMismatchError) as refused:
        compile_delta(prev, repo, old, new, [*git_delta(repo, old, new), *stray])

    assert named in str(refused.value)
    assert f"commit {str(old)[:7]}" in str(refused.value)


def test_a_mismatch_is_caught_as_either_base_class():
    """Callers of `compile_delta` caught ValueError before it had an error of
    its own for this."""
    assert issubclass(StateMismatchError, GraphStageError)
    assert issubclass(StateMismatchError, ValueError)
