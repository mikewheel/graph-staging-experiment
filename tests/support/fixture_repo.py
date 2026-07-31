"""Builds the fixture git repository that everything else in this project studies.

How the commits are staged
--------------------------
Every commit below is declared as a *complete snapshot* of the file tree: a
plain dict mapping file paths to file contents. The builder turns each
snapshot into a git tree and commits it, wiring parents explicitly. We never
tell git "this was a rename" or "this file was deleted" — git derives that by
comparing trees, exactly the way it will derive diffs from real data drops
later. We stage states; git reports deltas.

Two properties the tests rely on:

- No working directory is involved. Trees are built in memory with
  pygit2's TreeBuilder, so there is no `git add` and no index to mis-stage.
  The checkout at the end exists only so humans can browse the result.
- Commits are reproducible. Author, email, and timestamps are fixed
  constants, so every rebuild produces byte-identical commits with the same
  SHAs, on any machine. A test pins this.

Run `python -m tests.support.fixture_repo` (or `make fixture`) to build the
repo at fixtures/people-and-teams for interactive browsing.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pygit2
from pygit2 import enums

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DEST = REPO_ROOT / "fixtures" / "people-and-teams"

AUTHOR = "Fixture Builder"
EMAIL = "fixtures@graph-staging.local"
BASE_TIME = 1_767_225_600  # 2026-01-01 00:00:00 UTC; each commit is one minute later


def manifest(teams_on_delete: str = "cascade") -> str:
    """The manifest is where the thesis lives: files -> nodes and edges,
    declared, not coded. The c7-block branch flips the teams delete policy."""
    return f"""\
# How files in this repo become nodes and edges in the graph.
datasets:
  people:
    path: "people/*.yaml"
    label: Person
    key: id
    on_delete: cascade
    edges:
      - field: team
        type: MEMBER_OF
        target: teams
        on_missing: defer
  teams:
    path: "teams/*.yaml"
    label: Team
    key: id
    on_delete: {teams_on_delete}
"""


# One YAML file per node. Versions are spelled out so each commit's change is
# exactly one thing (one line, usually).
ALICE_V1 = "id: alice\nname: Alice\nteam: analytics\n"
ALICE_V2 = "id: alice\nname: Alicia\nteam: analytics\n"  # C4: name change only
ALICE_V3 = "id: alice\nname: Alicia\nteam: mna\n"  # C6: team change only
ALICE_V4 = "id: alice\nname: Alicia Q.\nteam: mna\n"  # extras/mixed-commit
BOB_V1 = "id: bob\nname: Bob\nteam: mna\n"
ROBERT_V2 = "id: robert\nname: Bob\nteam: mna\n"  # C8: id change only — the trap
CAROL_V1 = "id: carol\nname: Carol\nteam: mna\n"
ALICE_IMPOSTOR = "id: alice\nname: A Second Alice\nteam: mna\n"  # same id, new file
BROKEN_YAML = "id: [mallory\nname: Mallory\n"  # will not parse
ANALYTICS = "id: analytics\nname: Analytics\n"
MNA = "id: mna\nname: Mergers & Acquisitions\n"
NOTES_MD = "# Scratch notes\n\nThis file matches no dataset glob in the manifest.\n"


def _without(files: dict[str, str], *paths: str) -> dict[str, str]:
    out = dict(files)
    for path in paths:
        del out[path]
    return out


# The snapshots. Each one is the full tree at that commit.
S_C0 = {"manifest.yaml": manifest()}
S_C1 = S_C0 | {"people/alice.yaml": ALICE_V1, "teams/analytics.yaml": ANALYTICS}
S_C2 = S_C1 | {"people/bob.yaml": BOB_V1}
S_C3 = S_C2 | {"teams/mna.yaml": MNA}
S_C4 = S_C3 | {"people/alice.yaml": ALICE_V2}
S_C5 = _without(S_C4, "people/bob.yaml") | {"people/robert.yaml": BOB_V1}
S_C6 = S_C5 | {"people/alice.yaml": ALICE_V3}
S_C7 = _without(S_C6, "teams/analytics.yaml")
S_C8 = S_C7 | {"people/robert.yaml": ROBERT_V2}

S_BLOCK1 = S_C6 | {"manifest.yaml": manifest(teams_on_delete="block")}
S_BLOCK2 = _without(S_BLOCK1, "teams/analytics.yaml")

S_MIXED = _without(S_C8, "teams/mna.yaml") | {
    "teams/m-and-a.yaml": MNA,  # same bytes, new path: a pure file rename
    "people/carol.yaml": CAROL_V1,
    "people/alice.yaml": ALICE_V4,
}
S_COLLIDE = S_C8 | {"people/alice-clone.yaml": ALICE_IMPOSTOR}
S_INVALID = S_C8 | {"people/mallory.yaml": BROKEN_YAML}
S_UNMATCHED = S_C8 | {"docs/notes.md": NOTES_MD}


@dataclass(frozen=True)
class CommitSpec:
    label: str  # how tests refer to this commit
    branch: str  # ref the commit lands on
    parent: str | None  # label of the parent commit
    message: str
    files: dict[str, str] = field(repr=False)


SPECS: list[CommitSpec] = [
    CommitSpec("C0", "main", None, "C0: manifest only — empty graph", S_C0),
    CommitSpec("C1", "main", "C0", "C1: add alice and analytics — two nodes, one edge", S_C1),
    CommitSpec("C2", "main", "C1", "C2: add bob, whose team mna does not exist yet", S_C2),
    CommitSpec("C3", "main", "C2", "C3: add teams/mna.yaml — the pending edge can now land", S_C3),
    CommitSpec("C4", "main", "C3", "C4: change alice's name — a property update, nothing else", S_C4),
    CommitSpec("C5", "main", "C4", "C5: rename bob.yaml to robert.yaml, same id inside", S_C5),
    CommitSpec("C6", "main", "C5", "C6: alice moves from analytics to mna — edge churn", S_C6),
    CommitSpec("C7", "main", "C6", "C7: delete teams/analytics.yaml — cascade", S_C7),
    CommitSpec("C8", "main", "C7", "C8: bob's id becomes robert in place — the trap", S_C8),
    CommitSpec("B-BLOCK-1", "c7-block", "C6", "c7-block 1/2: switch teams to on_delete: block", S_BLOCK1),
    CommitSpec("B-BLOCK-2", "c7-block", "B-BLOCK-1", "c7-block 2/2: delete analytics — compile must refuse", S_BLOCK2),
    CommitSpec("X-MIXED", "extras/mixed-commit", "C8", "extras: add carol + edit alice + rename team file, one commit", S_MIXED),
    CommitSpec("X-COLLIDE", "extras/key-collision", "C8", "extras: a second file claims id alice", S_COLLIDE),
    CommitSpec("X-INVALID", "extras/invalid-yaml", "C8", "extras: a file that will not parse", S_INVALID),
    CommitSpec("X-UNMATCHED", "extras/unmatched-file", "C8", "extras: a file no dataset glob matches", S_UNMATCHED),
]

MAIN_LABELS = ["C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"]
BRANCH_LABELS = [s.label for s in SPECS if s.label not in MAIN_LABELS]


@dataclass
class FixtureRepo:
    path: Path
    repo: pygit2.Repository
    commits: dict[str, pygit2.Oid]

    def commit(self, label: str) -> pygit2.Commit:
        return self.repo[self.commits[label]]

    def diff_for(self, label: str, find_renames: bool = False) -> pygit2.Diff:
        """The diff that *created* this commit: parent tree vs. commit tree.

        A first commit has no parent, so we diff its tree against the empty
        tree — swapped, or git would report every file as deleted.
        """
        commit = self.commit(label)
        if commit.parents:
            diff = self.repo.diff(commit.parents[0].tree, commit.tree)
        else:
            diff = commit.tree.diff_to_tree(swap=True)
        if find_renames:
            diff.find_similar()  # pairs delete+add into a rename, when similar enough
        return diff

    def deltas(self, label: str, find_renames: bool = False) -> list[pygit2.DiffDelta]:
        return list(self.diff_for(label, find_renames).deltas)

    def file_at(self, label: str, path: str) -> str | None:
        """The content of one file as of one commit, or None if absent."""
        tree = self.commit(label).tree
        if path not in tree:
            return None
        return self.repo[tree[path].id].data.decode()


def _tree_from_snapshot(repo: pygit2.Repository, files: dict[str, str]) -> pygit2.Oid:
    """A git tree (with subtrees) from a {path: content} dict."""
    root: dict = {}
    for path, text in files.items():
        parts = path.split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = repo.create_blob(text.encode())

    def write(node: dict) -> pygit2.Oid:
        builder = repo.TreeBuilder()
        for name in sorted(node):
            value = node[name]
            if isinstance(value, dict):
                builder.insert(name, write(value), enums.FileMode.TREE)
            else:
                builder.insert(name, value, enums.FileMode.BLOB)
        return builder.write()

    return write(root)


def build_fixture_repo(dest: Path | str = DEFAULT_DEST) -> FixtureRepo:
    """Build the whole fixture repo at `dest`, wiping whatever was there.

    Safe to call any time: the destination only ever holds generated data.
    """
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    repo = pygit2.init_repository(dest, initial_head="main")

    commits: dict[str, pygit2.Oid] = {}
    for index, spec in enumerate(SPECS):
        signature = pygit2.Signature(AUTHOR, EMAIL, BASE_TIME + 60 * index, 0)
        tree = _tree_from_snapshot(repo, spec.files)
        parents = [commits[spec.parent]] if spec.parent else []
        oid = repo.create_commit(None, signature, signature, spec.message, tree, parents)
        repo.references.create(f"refs/heads/{spec.branch}", oid, force=True)
        commits[spec.label] = oid

    repo.set_head("refs/heads/main")
    repo.checkout_head(strategy=enums.CheckoutStrategy.FORCE | enums.CheckoutStrategy.RECREATE_MISSING)
    return FixtureRepo(path=dest, repo=repo, commits=commits)


def main(argv: list[str]) -> None:
    dest = Path(argv[1]) if len(argv) > 1 else DEFAULT_DEST
    fx = build_fixture_repo(dest)
    print(f"Fixture repo built at {fx.path}\n")
    for spec in SPECS:
        short = str(fx.commits[spec.label])[:7]
        print(f"  {short}  {spec.branch:<21} {spec.message}")
    print("\nBrowse it:")
    print(f"  cd {dest}")
    print("  git log --oneline --graph --all")


if __name__ == "__main__":
    main(sys.argv)
