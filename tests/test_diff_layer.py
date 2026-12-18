"""What does git actually tell us? (All green.)

Every test here documents a *fact* about the diff layer — the DiffDelta
objects pygit2 produces for each fixture commit. Nothing here tests our code;
it pins the ground our design will stand on, and draws a precise line between
what git reports and what the compiler will have to figure out on its own.

Run just these:  pytest -m diff
"""

from __future__ import annotations

import pytest
import yaml

pytestmark = pytest.mark.diff

RULE_FILES = {"manifests/people.py", "manifests/teams.py", "manifests/employees.py"}


def shapes(deltas):
    """The comparable silhouette of a delta list: (status letter, old path, new path)."""
    return {
        (d.status_char(), d.old_file.path, d.new_file.path)
        for d in deltas
    }


# --- sanity: the fixture repo itself -----------------------------------------


def test_a0_holds_exactly_the_three_rule_files(fixture_repo):
    """The v2 split, in one tree: Python files are RULES, YAML files are DATA,
    and at A0 there is no data yet. Also a git fact worth pinning: empty
    directories cannot be staged, so people/ and teams/ simply do not exist
    until their first file arrives."""
    assert set(fixture_repo.tree_files("A0")) == RULE_FILES


def test_manifest_code_is_valid_python(fixture_repo):
    """Every manifest blob ever staged parses as Python. compile() is a pure
    syntax check — nothing is imported or executed, so the fact holds even
    though the `graphstage` library the manifests import does not exist yet."""
    for label, path in [
        ("A0", "manifests/people.py"),
        ("A0", "manifests/teams.py"),
        ("A0", "manifests/employees.py"),
        ("B3-CONFLICT", "manifests/identity_probe.py"),
        ("B3-AGREE", "manifests/identity_probe.py"),
        ("E2-BLOCK-1", "manifests/teams.py"),
        ("F1", "manifests/contractors.py"),
        ("F2", "manifests/people.py"),
    ]:
        compile(fixture_repo.file_at(label, path), path, "exec")


def test_data_files_use_both_reference_styles(fixture_repo):
    """alice's `team: analytics` is a KEY reference — meaningful only because
    a declared EdgeRule in people.py says so. carol's `mentor:
    people/alice.yaml` is a PATH string — picked up by auto-hydration only
    because it resolves in the tree. Same YAML, two different laws."""
    alice = yaml.safe_load(fixture_repo.file_at("A1", "people/alice.yaml"))
    assert alice == {
        "id": "alice",
        "name": "Alice Nguyen",
        "email": "alice@acme.example",
        "team": "analytics",
    }
    carol = yaml.safe_load(fixture_repo.file_at("C1", "people/carol.yaml"))
    assert carol["mentor"] == "people/alice.yaml"


def test_commit_ids_are_reproducible(fixture_repo, path_identity_repo):
    """Fixed author + fixed timestamps -> identical SHAs on every rebuild, on
    every machine — in both identity-regime variants. If this fails, fixture
    *content* changed: update the pinned ids here and say so in your commit
    message."""
    assert str(fixture_repo.commits["F2"]) == "9b3dd74203da60149f10ae964086ed985401f69a"
    assert str(fixture_repo.commits["B3-CONFLICT"]) == "0f9d55789fc7b77e26b7affb4d54539b624b7a18"
    assert str(path_identity_repo.commits["B2"]) == "d19aec469cc4d158317d2f26bd9946ad0fc680dd"


def test_regime_variants_differ_only_in_the_people_manifest(
    fixture_repo,
    path_identity_repo,
):
    """The Phase B parametrization is honest: the two repo variants stage the
    same plan, and at every commit the only blob that can differ is
    manifests/people.py (the identity proposal line). At F2 the knob stops
    mattering — both regimes switch People to FieldIdentity("email"), so the
    two variants converge on byte-identical trees."""
    for label in ["A0", "B1", "B2", "F1"]:
        ours = fixture_repo.tree_files(label)
        theirs = path_identity_repo.tree_files(label)
        assert set(ours) == set(theirs)
        differing = {
            path
            for path in ours
            if ours[path] != theirs[path]
        }
        assert differing == {"manifests/people.py"}, label

    assert fixture_repo.tree_files("F2") == path_identity_repo.tree_files("F2")


# --- Phase A: adds, stitching, deferral --------------------------------------


def test_a0_only_rule_files_are_added(fixture_repo):
    assert shapes(fixture_repo.deltas("A0")) == {
        ("A", path, path)
        for path in RULE_FILES
    }


def test_a0_diffing_a_first_commit_needs_a_swap(fixture_repo):
    """A first commit has no parent, so you diff its tree against the empty
    tree. Direction matters: without swapping, git reports every file in the
    commit as *deleted*."""
    tree = fixture_repo.commit("A0").tree
    assert {
        d.status_char()
        for d in tree.diff_to_tree().deltas
    } == {"D"}


def test_a1_two_adds_and_nothing_about_the_edge(fixture_repo):
    """alice.yaml says 'team: analytics', which the compiler must turn into an
    edge. The diff layer knows nothing of it: two file adds, full stop."""
    assert shapes(fixture_repo.deltas("A1")) == {
        ("A", "people/alice.yaml", "people/alice.yaml"),
        ("A", "teams/analytics.yaml", "teams/analytics.yaml"),
    }


def test_a2_dangling_reference_is_invisible_to_git(fixture_repo):
    """bob.yaml points at team 'mna', which does not exist yet. Git neither
    knows nor cares. Detecting the dangling edge is entirely our job."""
    assert shapes(fixture_repo.deltas("A2")) == {("A", "people/bob.yaml", "people/bob.yaml")}


def test_a3_pending_edge_commit_never_mentions_bob(fixture_repo):
    """Adding teams/mna.yaml is what finally lets bob's deferred edge land —
    but the delta list names only the team file. A compiler that just looks at
    changed files' own edges will miss it. The first commutation-forcer."""
    assert shapes(fixture_repo.deltas("A3")) == {("A", "teams/mna.yaml", "teams/mna.yaml")}


def test_a4_property_change_is_one_modified_file(fixture_repo):
    assert shapes(fixture_repo.deltas("A4")) == {
        ("M", "people/alice.yaml", "people/alice.yaml")
    }


# --- Phase B: identity regimes -----------------------------------------------


def test_b1_raw_diff_reports_delete_plus_add(fixture_repo):
    """Renames don't exist in git's storage model. Until you ask for rename
    detection, a moved file is a deletion here plus an addition there."""
    assert shapes(fixture_repo.deltas("B1")) == {
        ("D", "people/bob.yaml", "people/bob.yaml"),
        ("A", "people/robert.yaml", "people/robert.yaml"),
    }


def test_b1_find_similar_collapses_it_into_a_rename(fixture_repo):
    deltas = fixture_repo.deltas("B1", find_renames=True)
    assert [d.status_char() for d in deltas] == ["R"]
    (rename,) = deltas
    assert rename.old_file.path == "people/bob.yaml"
    assert rename.new_file.path == "people/robert.yaml"
    assert rename.similarity == 100  # byte-identical content


def test_b2_identity_change_looks_like_any_other_edit(fixture_repo):
    """THE TRAP. The id inside alice.yaml changes from 'alice' to 'alicia'.
    Git says: one modified file, same as a typo fix. All the semantic drama —
    under FieldIdentity, a node dying and another being born — is invisible
    at this layer."""
    assert shapes(fixture_repo.deltas("B2")) == {
        ("M", "people/alice.yaml", "people/alice.yaml")
    }


def test_b_commits_produce_identical_deltas_in_both_regimes(
    fixture_repo,
    path_identity_repo,
):
    """B1 and B2 hand the compiler byte-for-byte the same deltas in both
    identity regimes; only manifests/people.py *content* (context, not diff)
    makes the expected graphs differ. The whole Phase B table rests on this."""
    for label in ["B1", "B2"]:
        assert shapes(fixture_repo.deltas(label)) == shapes(path_identity_repo.deltas(label))
        assert shapes(fixture_repo.deltas(label, find_renames=True)) == shapes(
            path_identity_repo.deltas(label, find_renames=True)
        )

    assert fixture_repo.file_at("B2", "manifests/people.py") != path_identity_repo.file_at(
        "B2", "manifests/people.py"
    )


def test_b4_duplicate_key_is_one_added_file(fixture_repo, path_identity_repo):
    """b4 adds people/ivan.yaml, whose `id: bob` collides with robert.yaml's —
    under FieldIdentity the compile must fail (DUPLICATE_KEY, SPEC §0.1);
    under PathIdentity the same tree compiles clean. Git sees one added file
    in both regimes: the collision lives entirely in content plus rules."""
    assert (
        shapes(fixture_repo.deltas("B4-DUP"))
        == shapes(path_identity_repo.deltas("B4-DUP"))
        == {("A", "people/ivan.yaml", "people/ivan.yaml")}
    )
    ivan = yaml.safe_load(fixture_repo.file_at("B4-DUP", "people/ivan.yaml"))
    robert = yaml.safe_load(fixture_repo.file_at("B4-DUP", "people/robert.yaml"))
    assert ivan["id"] == robert["id"] == "bob"


def test_b3_branches_differ_in_content_not_shape(fixture_repo):
    """b3-conflict must fail compile; b3-agree must compile clean. To git they
    are the same event — two added files at the same paths. The difference is
    one line inside the probe manifest: ambiguity lives in content."""
    conflict, agree = fixture_repo.deltas("B3-CONFLICT"), fixture_repo.deltas("B3-AGREE")
    assert shapes(conflict) == shapes(agree) == {
        ("A", "manifests/identity_probe.py", "manifests/identity_probe.py"),
        ("A", "people/grace.yaml", "people/grace.yaml"),
    }
    assert fixture_repo.file_at("B3-CONFLICT", "manifests/identity_probe.py") != fixture_repo.file_at(
        "B3-AGREE", "manifests/identity_probe.py"
    )


# --- Phase C: auto-hydrated edges --------------------------------------------


def test_c1_auto_edge_candidate_is_just_an_added_file(fixture_repo):
    """carol's mentor field names people/alice.yaml, which exists. The edge
    this implies is the convention layer's job; git reports one add."""
    assert shapes(fixture_repo.deltas("C1")) == {("A", "people/carol.yaml", "people/carol.yaml")}


def test_c2_unresolvable_path_is_invisible_to_git(fixture_repo):
    """dave's buddy field names people/erin.yaml, which does NOT exist in this
    tree. Git does not validate strings inside blobs; whether that string is
    an edge, inert data, or a typo is entirely the compiler's question."""
    assert shapes(fixture_repo.deltas("C2")) == {("A", "people/dave.yaml", "people/dave.yaml")}


def test_c3_arrival_commit_never_mentions_dave(fixture_repo):
    """Adding erin is what lets dave's auto-edge materialize — but the delta
    names only erin's file. The second commutation-forcer: existence-gating
    is only honest if some reverse index re-checks old candidates."""
    assert shapes(fixture_repo.deltas("C3")) == {("A", "people/erin.yaml", "people/erin.yaml")}


def test_c4_reference_update_is_one_modified_file(fixture_repo):
    assert shapes(fixture_repo.deltas("C4")) == {
        ("M", "people/carol.yaml", "people/carol.yaml")
    }


# --- Phase D: labels are derived, not sticky ---------------------------------


def test_d1_label_stack_is_one_added_file(fixture_repo):
    """frank carries both an email and an employee_no; two manifests will
    match him. Git sees one added file — label stacking is pure derivation."""
    assert shapes(fixture_repo.deltas("D1")) == {("A", "people/frank.yaml", "people/frank.yaml")}


def test_d2_label_removal_is_one_modified_file(fixture_repo):
    assert shapes(fixture_repo.deltas("D2")) == {
        ("M", "people/frank.yaml", "people/frank.yaml")
    }


def test_a4_b2_c4_d2_are_indistinguishable_by_delta_shape(fixture_repo):
    """A4 renames a person (property update). B2 changes an identity (under
    FieldIdentity: a node dies, another is born). C4 repoints a mentor (edge
    churn). D2 drops a label. Four different compiler stories — and to git
    they are the same event: one modified file. Everything that separates
    them lives in file *content*, which is where the compiler's work begins."""
    assert (
        {
            d.status_char()
            for d in fixture_repo.deltas("A4")
        }
        == {
            d.status_char()
            for d in fixture_repo.deltas("B2")
        }
        == {
            d.status_char()
            for d in fixture_repo.deltas("C4")
        }
        == {
            d.status_char()
            for d in fixture_repo.deltas("D2")
        }
        == {"M"}
    )


# --- Phase E: deletes and policy ---------------------------------------------


def test_e1_delete_is_one_deleted_file(fixture_repo):
    assert shapes(fixture_repo.deltas("E1")) == {
        ("D", "teams/analytics.yaml", "teams/analytics.yaml")
    }


def test_e2_first_commit_touches_only_the_rules(fixture_repo):
    assert shapes(fixture_repo.deltas("E2-BLOCK-1")) == {
        ("M", "manifests/teams.py", "manifests/teams.py")
    }


def test_e2_block_and_e1_cascade_deletes_produce_identical_deltas(
    fixture_repo,
):
    """E1 (cascade) and E2-BLOCK-2 (block) delete the same file. The deltas
    are indistinguishable; only the teams manifest *at the target commit*
    decides between 'quietly cascade' and 'refuse to compile'. Policy is
    context, not diff — the compiler must read the rules as of the commit it
    compiles."""
    assert shapes(fixture_repo.deltas("E2-BLOCK-2")) == shapes(fixture_repo.deltas("E1"))
    assert fixture_repo.file_at("E2-BLOCK-2", "manifests/teams.py") != fixture_repo.file_at(
        "E1", "manifests/teams.py"
    )


# --- Phase F: manifest evolution ---------------------------------------------


def test_f1_schema_change_touches_no_data_files(fixture_repo):
    """F1 adds a manifest and nothing else — yet two existing people (dave
    and erin, who have carried `agency` fields all along) must gain a label.
    The diff cannot name them; full-refresh mode exists for exactly this."""
    assert shapes(fixture_repo.deltas("F1")) == {
        ("A", "manifests/contractors.py", "manifests/contractors.py")
    }


def test_f2_mass_reidentification_is_one_modified_python_file(fixture_repo):
    """The largest semantic event in the whole fixture — every Person node
    re-keyed — is the smallest possible diff: one line in one rule file."""
    assert shapes(fixture_repo.deltas("F2")) == {
        ("M", "manifests/people.py", "manifests/people.py")
    }
    before = fixture_repo.file_at("F1", "manifests/people.py")
    after = fixture_repo.file_at("F2", "manifests/people.py")
    assert 'FieldIdentity("id")' in before and 'FieldIdentity("email")' in after
