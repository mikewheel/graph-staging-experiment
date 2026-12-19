"""Delete policy: what `on_delete="block"` refuses, in both compile modes.

A delete is refused while a surviving node's file still refers to the deleted
node. Each test builds a two-commit repo and compiles the second commit from
the rebuilt state of the first.
"""

from __future__ import annotations

import pytest

from graphstage import (
    CreateEdge,
    DeleteEdge,
    DeleteNode,
    NodeRecord,
    Snapshot,
    compile_delta,
    compile_errors,
    compile_warnings,
    git_delta,
    materialize,
    pending_edges,
    state_ops,
)
from tests.support.compiler_harness import compile_and_check, compile_pair, mini_repo

pytestmark = pytest.mark.compiler

PEOPLE = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("id")
    on_delete = "{on_delete}"
    edges = [
        EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="defer"),
        EdgeRule(field="lead", type="LED_BY", target="people", on_missing="defer"),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

TEAMS = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "{on_delete}"

    def matches(self, ctx):
        return ctx.path.startswith("teams/"){extra}
'''

# A second manifest over teams/, with a delete policy of its own.
PROTECTED = '''\
from graphstage import NodeManifest


class Protected(NodeManifest):
    label = "Protected"
    on_delete = "block"

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''


def people(on_delete: str = "cascade") -> str:
    return PEOPLE.replace("{on_delete}", on_delete)


def teams(on_delete: str = "block", extra: str = "") -> str:
    return TEAMS.replace("{on_delete}", on_delete).replace("{extra}", extra)


BASE = {
    "manifests/people.py": people(),
    "manifests/teams.py": teams(),
    "people/alice.yaml": "id: alice\nteam: analytics\n",
    "teams/analytics.yaml": "id: analytics\n",
}


def without(files: dict[str, str], *paths: str) -> dict[str, str]:
    return {
        path: text
        for path, text in files.items()
        if path not in paths
    }


def in_mode(mode: str, files: dict[str, str]) -> dict[str, str]:
    """A commit's files, with a comment added to a manifest when the compile
    is to go through full-refresh mode."""
    if mode == "incremental":
        return files

    return files | {"manifests/teams.py": files["manifests/teams.py"] + "\n# an unrelated edit\n"}


BOTH_MODES = pytest.mark.parametrize("mode", ["incremental", "full-refresh"])


def blocked(cs) -> list[tuple[str, str]]:
    """(subject, detail) of every BLOCKED_DELETE in a changeset, after
    asserting that an erroring changeset carries no state ops."""
    errors = compile_errors(cs)

    if errors:
        assert state_ops(cs) == []

    return [
        (error.subject, error.detail)
        for error in errors
        if error.code == "BLOCKED_DELETE"
    ]


def test_block_refuses_a_delete_while_a_member_still_refers_to_it(tmp_path):
    child = without(BASE, "teams/analytics.yaml")
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "teams/analytics.yaml" in detail
    assert "(alice)-[MEMBER_OF]->(analytics)" in detail


def test_block_holds_when_the_dependent_is_edited_in_the_same_commit(tmp_path):
    """alice's file changes in the commit that deletes her team, and still
    names the team. Editing the dependent does not release the delete."""
    child = without(BASE, "teams/analytics.yaml") | {
        "people/alice.yaml": "id: alice\nteam: analytics\nname: Alice\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]


def test_block_allows_the_delete_once_every_dependent_is_repointed(tmp_path):
    parent = BASE | {"teams/platform.yaml": "id: platform\n"}
    child = without(parent, "teams/analytics.yaml") | {
        "people/alice.yaml": "id: alice\nteam: platform\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert DeleteNode("analytics") in cs
    assert CreateEdge("alice", "MEMBER_OF", "platform") in cs


def test_block_holds_when_the_same_commit_touches_a_manifest(tmp_path):
    """A change under manifests/ sends the compile through full-refresh mode.
    The delete policy applies there too."""
    child = without(BASE, "teams/analytics.yaml") | {
        "manifests/people.py": people() + "\n# an unrelated edit\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(alice)-[MEMBER_OF]->(analytics)" in detail


def test_block_holds_when_the_rules_stop_claiming_the_file(tmp_path):
    """The team file stays and gains a field that Teams now excludes. The
    rules at the target commit claim the file as it was, and their policy
    decides."""
    child = BASE | {
        "manifests/teams.py": teams(extra=' and "retired" not in ctx.data()'),
        "teams/analytics.yaml": "id: analytics\nretired: true\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]


def test_the_rules_at_the_target_commit_decide_the_policy(tmp_path):
    """One range flips the policy and deletes the team. The policy in force
    is the one written at the commit being compiled to."""
    cascade_then = BASE | {"manifests/teams.py": teams("cascade")}
    block_now = without(BASE, "teams/analytics.yaml")
    repo, old, new = mini_repo(tmp_path / "to-block", block_now, parent_files=cascade_then)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]

    cascade_now = without(cascade_then, "teams/analytics.yaml")
    repo, old, new = mini_repo(tmp_path / "to-cascade", cascade_now, parent_files=BASE)
    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert DeleteNode("analytics") in cs
    assert DeleteEdge("alice", "MEMBER_OF", "analytics") in cs


REFERRED_BY_PATH = {
    "manifests/teams.py": teams(),
    "people/alice.yaml": "id: alice\n",
    "people/carol.yaml": "id: carol\nmentor: people/alice.yaml\n",
}


@pytest.mark.parametrize(
    "carol_after",
    [
        "id: carol\nmentor: people/alice.yaml\n",
        "id: carol\nmentor: people/alice.yaml\nname: Carol\n",
    ],
    ids=["dependent-untouched", "dependent-edited"],
)
def test_block_refuses_rekeying_a_node_that_others_point_at(
    tmp_path,
    carol_after,
):
    """alice's id is edited in place, which destroys the node keyed `alice`
    and creates `alicia`. carol's `mentor` names alice's file, so the old
    node has a dependent and block refuses to destroy it."""
    parent = REFERRED_BY_PATH | {"manifests/people.py": people("block")}
    child = parent | {
        "people/alice.yaml": "id: alicia\n",
        "people/carol.yaml": carol_after,
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_pair(repo, old, new)
    ((subject, detail),) = blocked(cs)

    assert subject == "alice"
    assert "(carol)-[MENTOR]->(alice)" in detail
    assert [
        warning.code
        for warning in compile_warnings(cs)
    ] == ["REIDENTIFICATION"]


def test_cascade_repoints_a_path_reference_to_a_rekeyed_file(tmp_path):
    """The same edit under cascade: carol's reference follows alice's file to
    its new key."""
    parent = REFERRED_BY_PATH | {"manifests/people.py": people("cascade")}
    child = parent | {"people/alice.yaml": "id: alicia\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert CreateEdge("carol", "MENTOR", "alicia") in cs
    assert DeleteEdge("carol", "MENTOR", "alice") in cs
    assert [
        warning.code
        for warning in compile_warnings(cs)
    ] == ["REIDENTIFICATION"]


def test_block_allows_rekeying_once_the_reference_is_dropped(tmp_path):
    parent = REFERRED_BY_PATH | {"manifests/people.py": people("block")}
    child = parent | {
        "people/alice.yaml": "id: alicia\n",
        "people/carol.yaml": "id: carol\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert DeleteNode("alice") in cs


def test_block_gates_on_the_labels_the_target_rules_give(tmp_path):
    """One commit renames the Team label to Squad and deletes a team that
    alice still names. The reference is to a `teams` node under either label,
    so the delete is refused."""
    renamed = teams().replace('label = "Team"', 'label = "Squad"')
    child = without(BASE, "teams/analytics.yaml") | {"manifests/teams.py": renamed}
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]


def test_block_holds_when_a_relabelled_dataset_stops_claiming_the_file(
    tmp_path,
):
    """Teams becomes Squads: a new label, and a new folder that the team file
    was not moved to. alice's reference is to the `teams` dataset, and the
    node it found is about to go."""
    squads = teams().replace('label = "Team"', 'label = "Squad"').replace('"teams/"', '"squads/"')
    child = BASE | {"manifests/teams.py": squads}
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]


def test_a_key_reference_to_a_rekeyed_node_is_a_dependent(tmp_path):
    """bob's `lead` names alice's KEY. Re-keying alice leaves that reference
    pointing at nothing, which is what block exists to refuse."""
    parent = {
        "manifests/people.py": people("block"),
        "manifests/teams.py": teams(),
        "people/alice.yaml": "id: alice\n",
        "people/bob.yaml": "id: bob\nlead: alice\n",
    }
    child = parent | {"people/alice.yaml": "id: alicia\n"}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "alice"
    assert "(bob)-[LED_BY]->(alice)" in detail


@BOTH_MODES
def test_block_holds_when_the_dependent_is_rekeyed_in_the_same_commit(
    tmp_path,
    mode,
):
    """alice's id is edited in the commit that deletes her team. Her node is
    new, and her file names the team as before."""
    child = without(BASE, "teams/analytics.yaml") | {
        "people/alice.yaml": "id: alicia\nteam: analytics\n",
    }
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=BASE)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(alicia)-[MEMBER_OF]->(analytics)" in detail


@BOTH_MODES
def test_block_holds_when_the_dependent_is_renamed_in_the_same_commit(
    tmp_path,
    mode,
):
    """People are keyed by path, so renaming alice's file deletes her node and
    creates another. The new file names the team as the old one did."""
    by_path = people().replace('    identity = FieldIdentity("id")\n', "")
    parent = BASE | {"manifests/people.py": by_path}
    child = without(parent, "teams/analytics.yaml", "people/alice.yaml") | {
        "people/alicia.yaml": parent["people/alice.yaml"],
    }
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(people/alicia.yaml)-[MEMBER_OF]->(analytics)" in detail


@BOTH_MODES
def test_block_holds_for_a_path_reference_from_a_rekeyed_dependent(
    tmp_path,
    mode,
):
    parent = REFERRED_BY_PATH | {"manifests/people.py": people("block")}
    child = without(parent, "people/alice.yaml") | {
        "people/carol.yaml": "id: caroline\nmentor: people/alice.yaml\n",
    }
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "alice"
    assert "(caroline)-[MENTOR]->(alice)" in detail


def test_block_holds_when_the_edge_type_is_renamed_in_the_same_commit(
    tmp_path,
):
    renamed = people().replace('type="MEMBER_OF"', 'type="BELONGS_TO"')
    child = without(BASE, "teams/analytics.yaml") | {"manifests/people.py": renamed}
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(alice)-[BELONGS_TO]->(analytics)" in detail


@BOTH_MODES
@pytest.mark.parametrize("writer", ["alice", "bob"], ids=["existing-node", "new-node"])
def test_a_reference_first_written_in_the_deleting_commit_does_not_block(
    tmp_path,
    mode,
    writer,
):
    """Nothing referred to the team before. A `team` that first names it in
    the commit that deletes it is an open obligation and not a dependent."""
    parent = BASE | {"people/alice.yaml": "id: alice\n"}
    child = without(parent, "teams/analytics.yaml") | {
        f"people/{writer}.yaml": f"id: {writer}\nteam: analytics\n",
    }
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert DeleteNode("analytics") in cs
    assert [
        (p.src_key, p.dst_key_ref)
        for p in pending_edges(cs)
    ] == [(writer, "analytics")]


@BOTH_MODES
def test_block_wins_when_two_manifests_over_one_file_disagree(tmp_path, mode):
    parent = BASE | {
        "manifests/teams.py": teams("cascade"),
        "manifests/protected.py": PROTECTED,
    }
    child = without(parent, "teams/analytics.yaml")
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    assert [
        subject
        for subject, _ in blocked(compile_pair(repo, old, new))
    ] == ["analytics"]


@pytest.mark.parametrize("policy", ["cascade", "block"])
def test_a_file_the_rules_stop_claiming_keeps_the_policy_it_last_had(
    tmp_path,
    policy,
):
    """Teams now wants a charter, which the untouched team file lacks. No rule
    at the target commit claims the file, so the policy it was last under
    decides what becomes of alice's reference."""
    parent = BASE | {"manifests/teams.py": teams(policy)}
    child = parent | {"manifests/teams.py": teams(policy, extra=' and "charter" in ctx.data()')}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_pair(repo, old, new)

    if policy == "block":
        assert [subject for subject, _ in blocked(cs)] == ["analytics"]
    else:
        assert compile_errors(cs) == []
        assert DeleteEdge("alice", "MEMBER_OF", "analytics") in cs
        assert DeleteNode("analytics") in cs


@BOTH_MODES
def test_a_refused_plan_still_lists_open_obligations(tmp_path, mode):
    """bob's team never existed. The plan that refuses to delete analytics
    reports that obligation next to the error."""
    parent = BASE | {"people/bob.yaml": "id: bob\nteam: mna\n"}
    child = in_mode(mode, without(parent, "teams/analytics.yaml"))
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_pair(repo, old, new)

    assert [subject for subject, _ in blocked(cs)] == ["analytics"]
    assert sorted(
        (p.src_key, p.dst_key_ref)
        for p in pending_edges(cs)
    ) == [
        ("alice", "analytics"),
        ("bob", "mna"),
    ]


@BOTH_MODES
def test_a_refused_plan_still_carries_its_warnings(tmp_path, mode):
    """alice's id is edited while bob still names her as his lead. The delete
    of the old key is refused, and the plan still says what moved the key."""
    parent = {
        "manifests/people.py": people("block"),
        "manifests/teams.py": teams(),
        "people/alice.yaml": "id: alice\n",
        "people/bob.yaml": "id: bob\nlead: alice\n",
    }
    child = parent | {"people/alice.yaml": "id: alicia\n"}
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    cs = compile_pair(repo, old, new)

    assert [subject for subject, _ in blocked(cs)] == ["alice"]
    assert [
        (w.code, w.subject)
        for w in compile_warnings(cs)
    ] == [
        ("REIDENTIFICATION", "people/alice.yaml")
    ]


@BOTH_MODES
def test_a_node_that_refers_to_itself_is_not_its_own_dependent(tmp_path, mode):
    """alice leads herself, by key, and her id is edited. No other node
    depends on the old key, so the re-key goes ahead and her reference to it
    stays open."""
    parent = {
        "manifests/people.py": people("block"),
        "manifests/teams.py": teams(),
        "people/alice.yaml": "id: alice\nlead: alice\n",
    }
    child = parent | {"people/alice.yaml": "id: alicia\nlead: alice\n"}
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert DeleteNode("alice") in cs
    assert [
        (p.src_key, p.dst_key_ref)
        for p in pending_edges(cs)
    ] == [("alicia", "alice")]


def test_a_node_no_file_accounts_for_is_held_by_a_reference_to_it(tmp_path):
    """The previous state holds a team that no file of the old commit
    produces, with an edge from alice, whose file names it. Nothing says how
    that node may be deleted, so the default, block, applies."""
    parent = BASE | {"people/alice.yaml": "id: alice\nteam: ghost\n"}
    child = in_mode("full-refresh", parent)
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)
    rebuilt = materialize(repo, old)
    prev = Snapshot(
        nodes=rebuilt.nodes | {"ghost": NodeRecord(frozenset({"Team"}), {"id": "ghost"})},
        edges=rebuilt.edges | {("alice", "MEMBER_OF", "ghost")},
    )

    cs = compile_delta(prev, repo, old, new, git_delta(repo, old, new))

    ((subject, detail),) = blocked(cs)

    assert subject == "ghost"
    assert detail.startswith("on_delete=block refuses the delete")


TWO_PEOPLE = BASE | {
    "people/one.yaml": "id: alice\nteam: analytics\n",
    "people/two.yaml": "id: bob\n",
}
del TWO_PEOPLE["people/alice.yaml"]

BY_PATH = TWO_PEOPLE | {
    "manifests/people.py": people().replace('    identity = FieldIdentity("id")\n', ""),
}

"""
Each commit deletes the team while one.yaml, which named it before, still
names it. The file's node arrives under a key that is already in the graph.
"""
ONTO_AN_EXISTING_KEY = {
    "the two files exchange ids": (
        TWO_PEOPLE,
        without(TWO_PEOPLE, "teams/analytics.yaml")
        | {"people/one.yaml": "id: bob\nteam: analytics\n", "people/two.yaml": "id: alice\n"},
        "(bob)-[MEMBER_OF]->(analytics)",
    ),
    "the file takes the id of a deleted file": (
        TWO_PEOPLE,
        without(TWO_PEOPLE, "teams/analytics.yaml", "people/two.yaml")
        | {"people/one.yaml": "id: bob\nteam: analytics\n"},
        "(bob)-[MEMBER_OF]->(analytics)",
    ),
    "another file takes the id the file gave up": (
        TWO_PEOPLE,
        without(TWO_PEOPLE, "teams/analytics.yaml")
        | {"people/one.yaml": "id: alicia\nteam: analytics\n", "people/two.yaml": "id: alice\n"},
        "(alicia)-[MEMBER_OF]->(analytics)",
    ),
    "the file is moved over another file": (
        BY_PATH,
        without(BY_PATH, "teams/analytics.yaml", "people/one.yaml")
        | {"people/two.yaml": BY_PATH["people/one.yaml"]},
        "(people/two.yaml)-[MEMBER_OF]->(analytics)",
    ),
}


@BOTH_MODES
@pytest.mark.parametrize("case", ONTO_AN_EXISTING_KEY)
def test_block_holds_when_the_dependent_lands_on_a_key_already_in_the_graph(
    tmp_path,
    mode,
    case,
):
    parent, child, dependent = ONTO_AN_EXISTING_KEY[case]
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert dependent in detail


@BOTH_MODES
def test_a_first_reference_holds_the_node_when_a_dependent_goes_with_it(
    tmp_path,
    mode,
):
    """alice's file is deleted with her team, and bob's file names the team
    for the first time. A dependent that left may be the one that arrived, so
    the delete is refused."""
    parent = BASE | {"people/bob.yaml": "id: bob\n"}
    child = without(parent, "teams/analytics.yaml", "people/alice.yaml") | {
        "people/bob.yaml": "id: bob\nteam: analytics\n",
    }
    repo, old, new = mini_repo(tmp_path, in_mode(mode, child), parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(bob)-[MEMBER_OF]->(analytics)" in detail


AUDITED = '''\
from graphstage import NodeManifest


class Audited(NodeManifest):
    label = "Audited"
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.data()["schema"] >= 2
'''


@pytest.mark.parametrize("policy", ["cascade", "block"])
def test_a_rule_that_cannot_read_the_old_file_leaves_the_others_their_claim(
    tmp_path,
    policy,
):
    """Teams changes its policy in the commit that deletes the team file. A
    second manifest added there raises on that file, which has no `schema`.
    Teams still claims the file, so its policy at the target commit decides."""
    before = "block" if policy == "cascade" else "cascade"
    parent = BASE | {
        "manifests/teams.py": teams(before),
        "people/alice.yaml": "id: alice\nschema: 2\nteam: analytics\n",
    }
    child = without(parent, "teams/analytics.yaml") | {
        "manifests/teams.py": teams(policy),
        "manifests/audited.py": AUDITED,
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_pair(repo, old, new)

    if policy == "block":
        assert [subject for subject, _ in blocked(cs)] == ["analytics"]
    else:
        assert compile_errors(cs) == []
        assert DeleteNode("analytics") in cs


def test_block_holds_when_another_manifest_still_claims_the_deleted_file(
    tmp_path,
):
    """Teams moves to squads/ and the team file is deleted. Protected still
    claims teams/, so the node is put back as Protected only, without the
    label alice's reference is gated on. Her node had the edge, and that
    is enough."""
    parent = BASE | {"manifests/protected.py": PROTECTED}
    child = without(parent, "teams/analytics.yaml") | {
        "manifests/teams.py": teams().replace('"teams/"', '"squads/"'),
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(alice)-[MEMBER_OF]->(analytics)" in detail


def test_block_holds_when_the_dataset_module_is_renamed(tmp_path):
    """Teams becomes Squads in a module of its own name, squads.py, and the
    team file is left behind in teams/. No module of the target commit gives
    the old node a label, and alice's reference still names it."""
    squads = (
        teams()
        .replace("class Teams", "class Squads")
        .replace('label = "Team"', 'label = "Squad"')
        .replace('"teams/"', '"squads/"')
    )
    child = without(BASE, "manifests/teams.py") | {
        "manifests/squads.py": squads,
        "manifests/people.py": people().replace('target="teams"', 'target="squads"'),
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=BASE)

    ((subject, detail),) = blocked(compile_pair(repo, old, new))

    assert subject == "analytics"
    assert "(alice)-[MEMBER_OF]->(analytics)" in detail
