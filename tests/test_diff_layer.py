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


def shapes(deltas):
    """The comparable silhouette of a delta list: (status letter, old path, new path)."""
    return {(d.status_char(), d.old_file.path, d.new_file.path) for d in deltas}


# --- sanity: the fixture data itself ---------------------------------------


def test_manifest_parses_and_declares_both_datasets(fixture_repo):
    doc = yaml.safe_load(fixture_repo.file_at("C0", "manifest.yaml"))
    assert set(doc["datasets"]) == {"people", "teams"}
    people = doc["datasets"]["people"]
    assert people["key"] == "id"
    assert people["edges"] == [
        {"field": "team", "type": "MEMBER_OF", "target": "teams", "on_missing": "defer"}
    ]


def test_commit_ids_are_reproducible(fixture_repo):
    """Fixed author + fixed timestamps -> identical SHAs on every rebuild, on
    every machine. If this fails, fixture *content* changed: update the pinned
    ids here and say so in your commit message."""
    assert str(fixture_repo.commits["C8"]) == "109053ec59e52ee1ddec1e6d23df2ab2f6cfd9e3"
    assert str(fixture_repo.commits["X-MIXED"]) == "e5238551034d426311863edaf84ca4e3c7a2358c"


# --- the main line, C0..C8 --------------------------------------------------


def test_c0_only_the_manifest_is_added(fixture_repo):
    assert shapes(fixture_repo.deltas("C0")) == {("A", "manifest.yaml", "manifest.yaml")}


def test_c0_diffing_a_first_commit_needs_a_swap(fixture_repo):
    """A first commit has no parent, so you diff its tree against the empty
    tree. Direction matters: without swapping, git reports every file in the
    commit as *deleted*."""
    tree = fixture_repo.commit("C0").tree
    assert {d.status_char() for d in tree.diff_to_tree().deltas} == {"D"}


def test_c1_two_adds_and_nothing_about_the_edge(fixture_repo):
    """alice.yaml says 'team: analytics', which the compiler must turn into an
    edge. The diff layer knows nothing of it: two file adds, full stop."""
    assert shapes(fixture_repo.deltas("C1")) == {
        ("A", "people/alice.yaml", "people/alice.yaml"),
        ("A", "teams/analytics.yaml", "teams/analytics.yaml"),
    }


def test_c2_dangling_reference_is_invisible_to_git(fixture_repo):
    """bob.yaml points at team 'mna', which does not exist yet. Git neither
    knows nor cares. Detecting the dangling edge is entirely our job."""
    assert shapes(fixture_repo.deltas("C2")) == {("A", "people/bob.yaml", "people/bob.yaml")}


def test_c3_pending_edge_commit_never_mentions_bob(fixture_repo):
    """Adding teams/mna.yaml is what finally lets bob's deferred edge land —
    but the delta list names only the team file. A compiler that just looks at
    changed files' own edges will miss it. This is the naive-design catcher."""
    assert shapes(fixture_repo.deltas("C3")) == {("A", "teams/mna.yaml", "teams/mna.yaml")}


def test_c4_property_change_is_one_modified_file(fixture_repo):
    assert shapes(fixture_repo.deltas("C4")) == {
        ("M", "people/alice.yaml", "people/alice.yaml")
    }


def test_c5_raw_diff_reports_delete_plus_add(fixture_repo):
    """Renames don't exist in git's storage model. Until you ask for rename
    detection, a moved file is a deletion here plus an addition there."""
    assert shapes(fixture_repo.deltas("C5")) == {
        ("D", "people/bob.yaml", "people/bob.yaml"),
        ("A", "people/robert.yaml", "people/robert.yaml"),
    }


def test_c5_find_similar_collapses_it_into_a_rename(fixture_repo):
    deltas = fixture_repo.deltas("C5", find_renames=True)
    assert [d.status_char() for d in deltas] == ["R"]
    (rename,) = deltas
    assert rename.old_file.path == "people/bob.yaml"
    assert rename.new_file.path == "people/robert.yaml"
    assert rename.similarity == 100  # byte-identical content


def test_c6_edge_churn_is_just_a_modified_file(fixture_repo):
    assert shapes(fixture_repo.deltas("C6")) == {
        ("M", "people/alice.yaml", "people/alice.yaml")
    }


def test_c7_delete_is_one_deleted_file(fixture_repo):
    assert shapes(fixture_repo.deltas("C7")) == {
        ("D", "teams/analytics.yaml", "teams/analytics.yaml")
    }


def test_c8_identity_change_looks_like_any_other_edit(fixture_repo):
    """THE TRAP. The id inside robert.yaml changes from 'bob' to 'robert'.
    Git says: one modified file, same as a typo fix. All the semantic drama —
    a node dying, another being born — is invisible at this layer."""
    assert shapes(fixture_repo.deltas("C8")) == {
        ("M", "people/robert.yaml", "people/robert.yaml")
    }


def test_c4_c6_c8_are_indistinguishable_by_delta_shape(fixture_repo):
    """C4 renames a person (property change). C6 moves her to another team
    (edge churn). C8 changes an identity (semantically delete + create).
    To git they are the same event: one modified file. Everything that makes
    them different lives in file *content* — which is exactly where the
    compiler's work begins."""
    assert (
        {d.status_char() for d in fixture_repo.deltas("C4")}
        == {d.status_char() for d in fixture_repo.deltas("C6")}
        == {d.status_char() for d in fixture_repo.deltas("C8")}
        == {"M"}
    )


# --- the c7-block branch: same delta, different law --------------------------


def test_block_branch_first_commit_touches_only_the_manifest(fixture_repo):
    assert shapes(fixture_repo.deltas("B-BLOCK-1")) == {
        ("M", "manifest.yaml", "manifest.yaml")
    }


def test_block_and_cascade_deletes_produce_identical_deltas(fixture_repo):
    """C7 (cascade) and B-BLOCK-2 (block) delete the same file. The deltas are
    indistinguishable; only the manifest *content at the target commit* decides
    between 'quietly cascade' and 'refuse to compile'. Policy is context, not
    diff — the compiler must read the manifest as of the commit it compiles."""
    assert shapes(fixture_repo.deltas("B-BLOCK-2")) == shapes(fixture_repo.deltas("C7"))
    assert fixture_repo.file_at("B-BLOCK-2", "manifest.yaml") != fixture_repo.file_at(
        "C7", "manifest.yaml"
    )


# --- the extras branches ------------------------------------------------------


def test_mixed_commit_shows_four_raw_deltas(fixture_repo):
    assert shapes(fixture_repo.deltas("X-MIXED")) == {
        ("A", "people/carol.yaml", "people/carol.yaml"),
        ("M", "people/alice.yaml", "people/alice.yaml"),
        ("D", "teams/mna.yaml", "teams/mna.yaml"),
        ("A", "teams/m-and-a.yaml", "teams/m-and-a.yaml"),
    }


def test_mixed_commit_rename_detection_works_amid_noise(fixture_repo):
    deltas = fixture_repo.deltas("X-MIXED", find_renames=True)
    assert shapes(deltas) == {
        ("A", "people/carol.yaml", "people/carol.yaml"),
        ("M", "people/alice.yaml", "people/alice.yaml"),
        ("R", "teams/mna.yaml", "teams/m-and-a.yaml"),
    }


def test_key_collision_is_invisible_to_git(fixture_repo):
    """A second file claiming id 'alice' is just another added file here.
    Uniqueness of keys is a compiler invariant, not a git one."""
    assert shapes(fixture_repo.deltas("X-COLLIDE")) == {
        ("A", "people/alice-clone.yaml", "people/alice-clone.yaml")
    }


def test_invalid_yaml_is_a_perfectly_normal_delta(fixture_repo):
    """Git versions bytes, not meaning. The broken file arrives as a clean
    add — and refuses to parse."""
    assert shapes(fixture_repo.deltas("X-INVALID")) == {
        ("A", "people/mallory.yaml", "people/mallory.yaml")
    }
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(fixture_repo.file_at("X-INVALID", "people/mallory.yaml"))


def test_unmatched_file_produces_a_delta_anyway(fixture_repo):
    """docs/notes.md is not graph data, but git reports it like anything else.
    Scoping the world down to manifest-matched paths is the compiler's job."""
    assert shapes(fixture_repo.deltas("X-UNMATCHED")) == {
        ("A", "docs/notes.md", "docs/notes.md")
    }
