"""What the REIDENTIFICATION warning says a key edit does to the graph.

A file whose key changes leaves one node and arrives at another. Each case
edits ids in a two-commit repo and compares the warning with the plan's node
ops, once with the rules untouched (incremental mode) and once with an
unrelated manifest added in the same commit (full-refresh mode).
"""

from __future__ import annotations

import pytest

from graphstage import (
    CreateNode,
    DeleteNode,
    compile_errors,
    compile_warnings,
    state_ops,
)
from tests.support.compiler_harness import compile_and_check, mini_repo

pytestmark = pytest.mark.compiler

PEOPLE = '''\
from graphstage import FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

TEAMS = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''

BASE = {
    "manifests/people.py": PEOPLE,
    "people/one.yaml": "id: k1\nname: One\n",
    "people/two.yaml": "id: k2\nname: Two\n",
}


@pytest.mark.parametrize("rules_change", [False, True], ids=["incremental", "full-refresh"])
@pytest.mark.parametrize(
    "child, effects, deleted, created",
    [
        pytest.param(
            BASE | {"people/one.yaml": "id: k9\nname: One\n"},
            {"people/one.yaml": "the node keyed 'k1' is destroyed and 'k9' created"},
            ["k1"],
            ["k9"],
            id="edit",
        ),
        pytest.param(
            BASE
            | {
                "people/one.yaml": "id: k2\nname: One\n",
                "people/two.yaml": "id: k1\nname: Two\n",
            },
            {
                "people/one.yaml": "another file takes over the node keyed 'k1' "
                "and this file takes over the node keyed 'k2'",
                "people/two.yaml": "another file takes over the node keyed 'k2' "
                "and this file takes over the node keyed 'k1'",
            },
            [],
            [],
            id="swap",
        ),
        pytest.param(
            {"manifests/people.py": PEOPLE, "people/one.yaml": "id: k2\nname: One\n"},
            {
                "people/one.yaml": "the node keyed 'k1' is destroyed "
                "and this file takes over the node keyed 'k2'",
            },
            ["k1"],
            [],
            id="take-over",
        ),
        pytest.param(
            BASE
            | {
                "people/one.yaml": "id: k9\nname: One\n",
                "people/three.yaml": "id: k1\nname: Three\n",
            },
            {
                "people/one.yaml": "another file takes over the node keyed 'k1' "
                "and 'k9' is created",
            },
            [],
            ["k9"],
            id="replaced",
        ),
    ],
)
def test_the_warning_matches_the_plans_node_ops(
    tmp_path,
    rules_change,
    child,
    effects,
    deleted,
    created,
):
    if rules_change:
        child = child | {"manifests/teams.py": TEAMS}

    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    cs = compile_and_check(repo, old, new)
    ops = state_ops(cs)
    said = {
        warning.subject: warning.detail.split("; ", 1)[1]
        for warning in compile_warnings(cs)
    }

    assert compile_errors(cs) == []
    assert said == effects
    assert sorted(
        op.key
        for op in ops
        if isinstance(op, DeleteNode)
    ) == deleted
    assert sorted(
        op.key
        for op in ops
        if isinstance(op, CreateNode)
    ) == created
