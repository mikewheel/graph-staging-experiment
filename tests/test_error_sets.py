"""Both compilers report the same errors for the same commit.

`compile_delta` and the rebuild (`materialize`) see one broken tree. Each test
breaks a two-commit repo in the second commit and compares what the two say.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CompileFailed,
    Snapshot,
    compile_delta,
    compile_errors,
    git_delta,
    materialize,
    pending_edges,
    state_ops,
)
from tests.support.compiler_harness import mini_repo

pytestmark = pytest.mark.compiler

PEOPLE = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams")]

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

"""
alice refers to a team whose manifest blocks deletes: the worst case for a
compile that mistakes a broken file for a deleted one.
"""
BASE = {
    "manifests/people.py": PEOPLE,
    "manifests/teams.py": TEAMS,
    "people/alice.yaml": "id: alice\nteam: analytics\n",
    "teams/analytics.yaml": "id: analytics\n",
}


def errors_of_both(tmp_path, child: dict[str, str]) -> list:
    """The errors of the incremental compile of BASE -> child, after checking
    that the rebuild of `child` reports the same ones."""
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    with pytest.raises(CompileFailed) as rebuild:
        materialize(repo, new)

    cs = compile_delta(materialize(repo, old), repo, old, new, git_delta(repo, old, new))

    assert compile_errors(cs) == list(rebuild.value.errors)
    assert state_ops(cs) == []

    return compile_errors(cs)


@pytest.mark.parametrize(
    "broken, code",
    [
        ("id: analytics\ntags: [x, y]\n", "PARSE_ERROR"),
        ("name: Analytics\n", "MISSING_IDENTITY_FIELD"),
    ],
)
def test_a_file_that_breaks_is_the_only_error(tmp_path, broken, code):
    """The team's file is still in the tree, so nothing was deleted and
    alice's reference does not dangle."""
    errors = errors_of_both(tmp_path, BASE | {"teams/analytics.yaml": broken})

    assert [
        (error.code, error.subject)
        for error in errors
    ] == [(code, "teams/analytics.yaml")]


def test_a_contested_key_is_the_only_error(tmp_path):
    """A second file claims the team's key while the team's own file is
    edited. Neither is deleted."""
    child = BASE | {
        "teams/analytics.yaml": "id: analytics\nname: Analytics\n",
        "teams/copy.yaml": "id: analytics\n",
    }

    errors = errors_of_both(tmp_path, child)

    assert [
        (error.code, error.subject)
        for error in errors
    ] == [("DUPLICATE_KEY", "analytics")]


@pytest.mark.parametrize(
    "added",
    [
        ["teams/zzz.yaml"],
        ["teams/aaa.yaml", "teams/zzz.yaml"],
    ],
)
def test_a_contested_key_names_every_claimant_in_path_order(tmp_path, added):
    """The key's holder is outside the delta. It is named with the files that
    joined it."""
    child = BASE | {
        path: "id: analytics\n"
        for path in added
    }

    (error,) = errors_of_both(tmp_path, child)

    claimants = sorted([*added, "teams/analytics.yaml"])
    positions = [
        error.detail.index(path)
        for path in claimants
    ]

    assert error.detail.startswith(f"{len(claimants)} files resolve to this key: ")
    assert positions == sorted(positions)


"""
Employees inherits People's rule and predicate, so both manifests match
every person and both carry the rule.
"""
STACKED = PEOPLE + '''

class Employees(People):
    label = "Employee"
'''


@pytest.mark.parametrize("on_missing", ["fail", "defer"])
def test_a_rule_shared_by_two_manifests_reports_its_reference_once(
    tmp_path,
    on_missing,
):
    rule = f'target="teams", on_missing="{on_missing}")'
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/people.py": STACKED.replace('target="teams")', rule),
            "manifests/teams.py": TEAMS,
            "people/alice.yaml": "id: alice\nteam: missing\n",
        },
    )

    cs = compile_delta(Snapshot.empty(), repo, None, head, git_delta(repo, None, head))

    assert len([*compile_errors(cs), *pending_edges(cs)]) == 1
