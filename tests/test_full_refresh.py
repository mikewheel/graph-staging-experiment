"""Full-refresh mode: what a change under manifests/ may and may not do.

Full-refresh mode rebuilds the tree at the new commit and diffs it against
the previous state (SPEC §3.3). These tests cover what it reports and what it
refuses, on two-commit repos. The fixture's F1 and F2 commits cover the rest
in tests/test_compiler_contract.py.
"""

from __future__ import annotations

import pytest

from graphstage import (
    AddLabel,
    CreateNode,
    DeleteNode,
    Snapshot,
    build_init_plan,
    compile_delta,
    compile_errors,
    compile_warnings,
    git_delta,
    pending_edges,
    state_ops,
)
from tests.support.compiler_harness import compile_and_check, compile_pair, mini_repo

pytestmark = pytest.mark.compiler

PEOPLE = '''\
from graphstage import EdgeRule, {imports}NodeManifest


class People(NodeManifest):
    label = "Person"
{identity}    on_delete = "cascade"
    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="defer")]

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

TEAMS = '''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''

# A second manifest over the same files, with its own identity proposal.
BADGES = '''\
from graphstage import FieldIdentity, NodeManifest


class Badges(NodeManifest):
    label = "Badged"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("people/")
'''

# A manifest that proposes no identity: adding it re-keys nothing.
INTERNS = '''\
from graphstage import NodeManifest


class Interns(NodeManifest):
    label = "Intern"

    def matches(self, ctx):
        return "school" in ctx.data()
'''

# Things, optionally gated on a field that only files of the current format have.
THINGS = '''\
from graphstage import FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")
    on_delete = "cascade"

    def matches(self, ctx):
        return ctx.path.startswith("things/"){gate}
'''

READS_SCHEMA = ' and ctx.data()["schema"] >= 2'

# People, claimed by a predicate and keyed by a field that each test chooses.
CLAIMED = '''\
from graphstage import FieldIdentity, NodeManifest


class People(NodeManifest):
    label = "Person"
    identity = FieldIdentity("{key}")
    on_delete = "cascade"

    def matches(self, ctx):
        return {predicate}
'''

IN_FOLDER = 'ctx.path.startswith("people/")'
IN_STAFF = 'ctx.path.startswith("staff/")'
HAS_KIND = 'ctx.data().get("kind") == "person"'
HAS_TYPE = 'ctx.data().get("type") == "person"'
HAS_SCHEMA = 'ctx.data()["schema"] >= 2'

# A second manifest over people/, for the files that carry an employee number.
EMPLOYEES = '''\
from graphstage import FieldIdentity, NodeManifest


class Employees(NodeManifest):
    label = "Employee"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("people/") and "employee_no" in ctx.data()
'''

# Things keyed by a strategy of their own: a prefix in front of the id.
PREFIXED = '''\
from graphstage import FieldIdentity, NodeManifest


class Prefixed(FieldIdentity):
    def key(self, ctx):
        return "{prefix}" + super().key(ctx)


class Things(NodeManifest):
    label = "Thing"
    identity = Prefixed("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def people(identity: str | None = "id") -> str:
    """manifests/people.py, keyed by a field or (None) by the default, the path."""
    if identity is None:
        return PEOPLE.replace("{imports}", "").replace("{identity}", "")

    line = f'    identity = FieldIdentity("{identity}")\n'

    return PEOPLE.replace("{imports}", "FieldIdentity, ").replace("{identity}", line)


def claimed(predicate: str, key: str | None = "id") -> str:
    """manifests/people.py, keyed by a field or (None) by the default, the path."""
    source = CLAIMED.replace("{predicate}", predicate)

    if key is None:
        return source.replace('    identity = FieldIdentity("{key}")\n', "")

    return source.replace("{key}", key)


def reidentification_errors(cs) -> list:
    errors = compile_errors(cs)
    assert state_ops(cs) == []

    return [
        error
        for error in errors
        if error.code == "REIDENTIFICATION_UNSUPPORTED"
    ]


def test_full_refresh_reports_open_obligations(tmp_path):
    """bob's team does not exist. The commit also edits a manifest, and the
    plan still lists the obligation."""
    parent = {
        "manifests/people.py": people(),
        "manifests/teams.py": TEAMS,
    }
    child = parent | {
        "manifests/teams.py": TEAMS + "\n# an unrelated edit\n",
        "people/bob.yaml": "id: bob\nteam: mna\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert [
        (p.src_key, p.type, p.dst_key_ref)
        for p in pending_edges(cs)
    ] == [
        ("bob", "MEMBER_OF", "mna")
    ]


def test_cold_start_plan_reports_open_obligations(tmp_path):
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/people.py": people(),
            "manifests/teams.py": TEAMS,
            "people/bob.yaml": "id: bob\nteam: mna\n",
        },
    )

    plan = build_init_plan(repo, head)

    assert plan.from_ref is None
    assert [
        (p.src_key, p.type, p.dst_key_ref)
        for p in pending_edges(plan.changeset)
    ] == [
        ("bob", "MEMBER_OF", "mna")
    ]


def test_a_new_manifest_that_rekeys_existing_files_is_refused(tmp_path):
    """People proposes no identity, so alice is keyed by her path. A new
    manifest over the same files proposes FieldIdentity("id"): every existing
    Person would be deleted and re-created under a new key."""
    parent = {
        "manifests/people.py": people(None),
        "manifests/teams.py": TEAMS,
        "people/alice.yaml": "id: alice\n",
    }
    child = parent | {"manifests/badges.py": BADGES}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert error.subject == "manifests/badges.py"
    assert "PathIdentity" in error.detail and 'FieldIdentity("id")' in error.detail
    assert "people/alice.yaml" in error.detail


def test_removing_the_manifest_that_keyed_files_is_refused(tmp_path):
    parent = {
        "manifests/people.py": people(None),
        "manifests/badges.py": BADGES,
        "manifests/teams.py": TEAMS,
        "people/alice.yaml": "id: alice\n",
    }
    child = {
        path: text
        for path, text in parent.items()
        if path != "manifests/badges.py"
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert error.subject == "manifests/badges.py"
    assert "'alice' -> 'people/alice.yaml'" in error.detail


def test_an_identity_change_that_rekeys_nothing_is_allowed(tmp_path):
    """The identity rule changes before any file exists under it. No node is
    re-keyed, so there is nothing to refuse."""
    parent = {
        "manifests/people.py": people(None),
        "manifests/teams.py": TEAMS,
    }
    child = {
        "manifests/people.py": people("id"),
        "manifests/teams.py": TEAMS,
        "people/alice.yaml": "id: alice\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    assert state_ops(cs) == [CreateNode("alice", frozenset({"Person"}), {"id": "alice"})]


def test_a_key_edit_alongside_a_rules_change_is_warned_about(tmp_path):
    """alice's id is edited in the commit that adds an unrelated manifest. The
    edit moved the key, so this is the REIDENTIFICATION warning incremental
    mode gives, and the plan applies."""
    parent = {
        "manifests/people.py": people(),
        "manifests/teams.py": TEAMS,
        "people/alice.yaml": "id: alice\nschool: MIT\n",
    }
    child = parent | {
        "manifests/interns.py": INTERNS,
        "people/alice.yaml": "id: alicia\nschool: MIT\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    (warning,) = compile_warnings(cs)
    assert warning.code == "REIDENTIFICATION"
    assert warning.subject == "people/alice.yaml"
    assert "'alice' -> 'alicia'" in warning.detail


def test_a_manifest_with_no_identity_proposal_adds_labels_only(tmp_path):
    parent = {
        "manifests/people.py": people(),
        "manifests/teams.py": TEAMS,
        "people/alice.yaml": "id: alice\nschool: MIT\n",
    }
    child = parent | {"manifests/interns.py": INTERNS}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert cs == [AddLabel("alice", "Intern")]


def test_rules_that_cannot_read_a_deleted_file_do_not_stop_the_plan(tmp_path):
    """The new predicate reads `schema`, which the old-format file b never
    had. The same commit deletes b, and every file left has the field."""
    parent = {
        "manifests/things.py": THINGS.replace("{gate}", ""),
        "things/a.yaml": "id: a\nschema: 2\n",
        "things/b.yaml": "id: b\n",
    }
    child = {
        "manifests/things.py": THINGS.replace("{gate}", READS_SCHEMA),
        "things/a.yaml": "id: a\nschema: 2\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    assert compile_and_check(repo, old, new) == [DeleteNode("b")]


@pytest.mark.parametrize(
    ("old_predicate", "new_predicate", "old_file", "new_file"),
    [
        (IN_FOLDER, HAS_KIND, "id: alice\n", "id: alicia\nkind: person\n"),
        (IN_FOLDER, HAS_SCHEMA, "id: alice\n", "id: alicia\nschema: 2\n"),
        (HAS_KIND, HAS_TYPE, "id: alice\nkind: person\n", "id: alicia\ntype: person\n"),
    ],
    ids=["old-content-unclaimed", "old-content-unreadable", "neither-claims-the-other"],
)
def test_a_key_edit_is_warned_about_when_the_new_rules_make_no_node_of_the_old_file(
    tmp_path,
    old_predicate,
    new_predicate,
    old_file,
    new_file,
):
    """The predicate changes and the file is edited to satisfy it, with its
    id edited too. The identity strategy is the same at both commits, so the
    edit moved the key."""
    parent = {"manifests/people.py": claimed(old_predicate), "people/alice.yaml": old_file}
    child = {"manifests/people.py": claimed(new_predicate), "people/alice.yaml": new_file}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    (warning,) = compile_warnings(cs)
    assert warning.code == "REIDENTIFICATION"
    assert warning.subject == "people/alice.yaml"
    assert "'alice' -> 'alicia'" in warning.detail


@pytest.mark.parametrize(
    ("old_predicate", "new_predicate", "old_file", "new_file"),
    [
        (IN_FOLDER, HAS_KIND, "id: alice\nemail: a@acme\n", "id: alice\nemail: a@acme\nkind: person\n"),
        (
            HAS_KIND,
            HAS_TYPE,
            "id: alice\nemail: a@acme\nkind: person\n",
            "id: alice\nemail: a@acme\ntype: person\n",
        ),
    ],
    ids=["old-content-unclaimed", "neither-claims-the-other"],
)
def test_an_identity_change_is_refused_when_the_new_rules_make_no_node_of_the_old_file(
    tmp_path,
    old_predicate,
    new_predicate,
    old_file,
    new_file,
):
    """The same predicate changes, with the identity moved from id to email
    and the id left alone. The old strategy still gives the old key, so the
    rules change is what re-keys the file."""
    parent = {"manifests/people.py": claimed(old_predicate), "people/alice.yaml": old_file}
    child = {"manifests/people.py": claimed(new_predicate, key="email"), "people/alice.yaml": new_file}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert "people/alice.yaml: 'alice' -> 'a@acme'" in error.detail


STAFF_BEFORE = {
    "people/alice.yaml": "id: alice\nemail: alice@acme\n",
    "people/bob.yaml": "id: bob\nemail: bob@acme\n",
}
STAFF_AFTER = {
    "staff/alice.yaml": "id: alice\nemail: alice@acme\n",
    "staff/bob.yaml": "id: bob\nemail: bob@acme\n",
}


def test_a_rename_alone_keeps_field_keyed_nodes(tmp_path):
    parent = STAFF_BEFORE | {"manifests/people.py": claimed(IN_FOLDER)}
    child = STAFF_AFTER | {"manifests/people.py": claimed(IN_STAFF)}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    assert compile_and_check(repo, old, new) == []


def test_an_identity_change_is_refused_when_the_files_are_renamed_with_it(
    tmp_path,
):
    """The folder is renamed and the identity moves from id to email in one
    commit. Each file is followed to its new path, where the old strategy
    would have kept its key."""
    parent = STAFF_BEFORE | {"manifests/people.py": claimed(IN_FOLDER)}
    child = STAFF_AFTER | {"manifests/people.py": claimed(IN_STAFF, key="email")}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert "2 existing file(s)" in error.detail
    assert "people/alice.yaml (now staff/alice.yaml): 'alice' -> 'alice@acme'" in error.detail


def test_renaming_path_keyed_files_deletes_and_creates_their_nodes(tmp_path):
    """Under the default identity the path is the key, so the rename is what
    moves it, in a commit that changes the rules as in one that does not."""
    parent = STAFF_BEFORE | {"manifests/people.py": claimed(IN_FOLDER, key=None)}
    child = STAFF_AFTER | {"manifests/people.py": claimed(IN_STAFF, key=None)}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == [] and compile_warnings(cs) == []
    assert sorted(
        op.key
        for op in state_ops(cs)
        if isinstance(op, DeleteNode)
    ) == sorted(STAFF_BEFORE)
    assert sorted(
        op.key
        for op in state_ops(cs)
        if isinstance(op, CreateNode)
    ) == sorted(STAFF_AFTER)


def test_a_refusal_names_the_modules_that_changed(tmp_path):
    """people.py moves its identity from id to email. frank also loses his
    employee number, so employees.py stops claiming him, and that module is
    the same at both commits. One error names people.py for both files."""
    parent = {
        "manifests/people.py": claimed(IN_FOLDER),
        "manifests/employees.py": EMPLOYEES,
        "people/frank.yaml": "id: frank\nemail: frank@acme\nemployee_no: 7\n",
        "people/grace.yaml": "id: grace\nemail: grace@acme\n",
    }
    child = parent | {
        "manifests/people.py": claimed(IN_FOLDER, key="email"),
        "people/frank.yaml": "id: frank\nemail: frank@acme\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert error.subject == "manifests/people.py"
    assert "2 existing file(s)" in error.detail


def test_a_refusal_for_a_changed_key_function_says_so(tmp_path):
    """The strategy is described the same way at both commits, and its key()
    gives a different key."""
    parent = {
        "manifests/things.py": PREFIXED.replace("{prefix}", "thing-"),
        "things/a.yaml": "id: a\n",
    }
    child = parent | {"manifests/things.py": PREFIXED.replace("{prefix}", "t-")}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert error.subject == "manifests/things.py"
    assert error.detail.startswith(
        "FieldIdentity(\"id\") gives a new key to 1 existing file(s): things/a.yaml: 'thing-a' -> 't-a'."
    )


def test_a_refusal_counts_the_files_it_does_not_list(tmp_path):
    people = {
        f"people/{name}.yaml": f"id: {name}\nemail: {name}@acme\n"
        for name in ("ada", "bo", "cy", "di", "ed")
    }
    parent = {"manifests/people.py": claimed(IN_FOLDER)} | people
    child = parent | {"manifests/people.py": claimed(IN_FOLDER, key="email")}
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = reidentification_errors(compile_pair(repo, old, new))

    assert "5 existing file(s)" in error.detail
    assert "people/cy.yaml: 'cy' -> 'cy@acme' (and 2 more)." in error.detail
    assert "people/di.yaml" not in error.detail


def test_a_rules_change_plans_from_a_state_the_old_tree_does_not_explain(
    tmp_path,
):
    """The old commit does not compile, so the caller's previous state came
    from somewhere else. The plan is the difference to the new tree."""
    parent = {
        "manifests/things.py": THINGS.replace("{gate}", ""),
        "things/a.yaml": "id: [unclosed\n",
    }
    child = {
        "manifests/things.py": THINGS.replace("{gate}", "") + "\n# reviewed\n",
        "things/a.yaml": "id: a\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_delta(Snapshot.empty(), repo, old, new, git_delta(repo, old, new))

    assert cs == [CreateNode("a", frozenset({"Thing"}), {"id": "a"})]


# --- rules that import shared code while they read a file of the old commit ----

SHARED = '''\
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]

PREFIX = "{prefix}"
LEGACY_FOLDER = "{legacy_folder}"


class Parts(NodeManifest):
    label = "Part"

    def matches(self, ctx):
        return ctx.path.startswith("parts/")
'''

# Things keyed by "t-" and the id, which refer to each other and block a delete.
LINKED = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Prefixed(FieldIdentity):
    def key(self, ctx):
{key}


class Things(NodeManifest):
    label = "Thing"
    identity = Prefixed("id")
    on_delete = "{on_delete}"
    edges = [EdgeRule(field="part_of", type="PART_OF", target="things", on_missing="defer")]

    def matches(self, ctx):
{matches}
'''

KEY = '        return "t-" + super().key(ctx)'
IN_THINGS = '        return ctx.path.startswith("things/")'
KEY_WITH_AN_IMPORT = '''\
        if "legacy" in ctx.data():
            from shared_rules import PREFIX

            return PREFIX + super().key(ctx)

''' + KEY
MATCHES_WITH_AN_IMPORT = '''\
        if "legacy" in ctx.data():
            from shared_rules import LEGACY_FOLDER

            return ctx.path.startswith(LEGACY_FOLDER)

''' + IN_THINGS


def test_a_key_edit_is_warned_about_when_the_new_rules_import_shared_code_for_the_old_file(
    tmp_path,
):
    """The new strategy imports a prefix under a second name for a file with
    `legacy`, which only the old version has. The import fails once the
    manifests have loaded, so the new rules give the old version no key and
    the old rules settle that the edit moved it. The import used to find the
    module of the old commit, whose prefix made the edit a change of rules."""
    parent = {
        "manifests/shared.py": SHARED.format(prefix="old-", legacy_folder="things/"),
        "manifests/things.py": LINKED.format(key=KEY, on_delete="block", matches=IN_THINGS),
        "things/a.yaml": "id: a\nlegacy: true\n",
    }
    child = {
        "manifests/shared.py": SHARED.format(prefix="t-", legacy_folder="things/"),
        "manifests/things.py": LINKED.format(
            key=KEY_WITH_AN_IMPORT, on_delete="block", matches=IN_THINGS
        ),
        "things/a.yaml": "id: b\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    cs = compile_and_check(repo, old, new)

    assert compile_errors(cs) == []
    (warning,) = compile_warnings(cs)
    assert warning.code == "REIDENTIFICATION"
    assert "'t-a' -> 't-b'" in warning.detail


def test_a_delete_stays_blocked_when_the_new_rules_import_shared_code_for_the_old_file(
    tmp_path,
):
    """The new rules say `cascade`, and claim a file with `legacy` by a
    folder that they import under a second name. The deleted file is the only
    one with `legacy`. The import fails once the manifests have loaded, so
    the rules that last claimed the file govern its delete. The import used
    to find the module of the old commit, whose folder let the delete pass."""
    parent = {
        "manifests/shared.py": SHARED.format(prefix="t-", legacy_folder="things/"),
        "manifests/things.py": LINKED.format(key=KEY, on_delete="block", matches=IN_THINGS),
        "things/a.yaml": "id: a\nlegacy: true\n",
        "things/b.yaml": "id: b\npart_of: t-a\n",
    }
    child = {
        "manifests/shared.py": SHARED.format(prefix="t-", legacy_folder="nowhere/"),
        "manifests/things.py": LINKED.format(
            key=KEY, on_delete="cascade", matches=MATCHES_WITH_AN_IMPORT
        ),
        "things/b.yaml": "id: b\npart_of: t-a\n",
    }
    repo, old, new = mini_repo(tmp_path, child, parent_files=parent)

    (error,) = compile_errors(compile_pair(repo, old, new))

    assert (error.code, error.subject) == ("BLOCKED_DELETE", "t-a")
