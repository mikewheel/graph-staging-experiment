"""Builds the fixture git repository that everything else in this project studies.

The split (fixture v2)
----------------------
YAML files are DATA: one file = one node. Python files are RULES: manifest
classes under manifests/, versioned in the same tree as the data they govern.
There are no YAML manifests. The manifest classes reference a library surface
(`from graphstage import NodeManifest, FieldIdentity, EdgeRule`) that does not
exist yet — that is fine; nothing here imports them. They are staged as text,
and the future compiler must load them from the git tree of the commit it
compiles (commits F1/F2 depend on exactly that).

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

The identity-regime knob
------------------------
Phase B runs under two identity regimes. `build_fixture_repo` takes
`people_identity`: the field People proposes as its FieldIdentity ("id" by
default), or None for no proposal, in which case every person falls to the
repo-wide default, PathIdentity. The two variants stage the same commit plan
and differ in exactly one blob: manifests/people.py.

Run `python -m tests.support.fixture_repo` (or `just fixture`) to build the
default-regime repo at fixtures/people-and-teams for interactive browsing.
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


# --- the rules: Python manifest classes, staged as text ----------------------


def people_py(identity: str | None = "id") -> str:
    """manifests/people.py — the Person rules. Two knobs turn during the story:
    `identity` is None in the PathIdentity-regime variant (People proposes
    nothing), and commit F2 switches it from "id" to "email" — a manifest edit
    that mass re-identifies a whole dataset."""
    imports = "EdgeRule, FieldIdentity, NodeManifest" if identity else "EdgeRule, NodeManifest"
    identity_line = f'    identity = FieldIdentity("{identity}")\n' if identity else ""

    return f'''\
from graphstage import {imports}


class People(NodeManifest):
    label = "Person"
{identity_line}    edges = [EdgeRule(field="team", type="MEMBER_OF", target="teams", on_missing="defer")]

    def matches(self, ctx):
        return ctx.path.startswith("people/") or "email" in ctx.data()
'''


def teams_py(on_delete: str = "cascade") -> str:
    """manifests/teams.py — the e2-block branch flips the delete policy."""
    return f'''\
from graphstage import FieldIdentity, NodeManifest


class Teams(NodeManifest):
    label = "Team"
    identity = FieldIdentity("id")
    on_delete = "{on_delete}"

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''


"""
Stacks with Person (D1): a second label on the same node, and a second
identity proposal that must agree for the compile to stay silent.
"""
EMPLOYEES_PY = '''\
from graphstage import FieldIdentity, NodeManifest


class Employees(NodeManifest):
    label = "Employee"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return "employee_no" in ctx.data()
'''

# Arrives only in commit F1: a schema change with zero data files touched.
CONTRACTORS_PY = '''\
from graphstage import NodeManifest


class Contractors(NodeManifest):
    label = "Contractor"

    def matches(self, ctx):
        return "agency" in ctx.data()
'''


def identity_probe_py(identity_field: str) -> str:
    """manifests/identity_probe.py — exists only on the b3-* branches. It
    matches any file with a `probe` field and proposes its own identity. With
    "email" it disagrees with People's FieldIdentity("id") and the compile
    must fail (unanimity rule); with "id" both proposals agree and the same
    tree compiles clean."""
    return f'''\
from graphstage import FieldIdentity, NodeManifest


class IdentityProbe(NodeManifest):
    label = "Probe"
    identity = FieldIdentity("{identity_field}")

    def matches(self, ctx):
        return "probe" in ctx.data()
'''


# --- the data: one YAML file per node ----------------------------------------

"""
Versions are spelled out so that each commit changes one thing. Every person
carries an email: People's predicate uses it, and commit F2, where identity
switches to the email field, needs it on every node.
"""

ALICE_V1 = "id: alice\nname: Alice Nguyen\nemail: alice@acme.example\nteam: analytics\n"
ALICE_V2 = "id: alice\nname: Alicia Nguyen\nemail: alice@acme.example\nteam: analytics\n"  # A4: name only
ALICE_V3 = "id: alicia\nname: Alicia Nguyen\nemail: alice@acme.example\nteam: analytics\n"  # B2: id only — the trap
BOB_V1 = "id: bob\nname: Bob Okafor\nemail: bob@acme.example\nteam: mna\n"
# B1 stages BOB_V1 bytes unchanged at people/robert.yaml: a pure file rename.
CAROL_V1 = "id: carol\nname: Carol Ibarra\nemail: carol@acme.example\nmentor: people/alice.yaml\n"
CAROL_V2 = "id: carol\nname: Carol Ibarra\nemail: carol@acme.example\nmentor: people/robert.yaml\n"  # C4
DAVE_V1 = "id: dave\nname: Dave Patel\nemail: dave@acme.example\nagency: Initech Staffing\nbuddy: people/erin.yaml\n"
ERIN_V1 = "id: erin\nname: Erin Kowalski\nemail: erin@acme.example\nagency: Vandelay Staffing\n"
FRANK_V1 = "id: frank\nname: Frank Morrow\nemail: frank@acme.example\nemployee_no: 7401\n"
FRANK_V2 = "id: frank\nname: Frank Morrow\nemail: frank@acme.example\n"  # D2: employee_no removed
GRACE_V1 = "id: grace\nname: Grace Unruh\nemail: grace@acme.example\nprobe: unanimity\n"  # b3-* only

"""
b4 only: a second file claiming robert.yaml's id. Under FieldIdentity both
files resolve to the key 'bob', which a keyed dict would merge silently, so
the compile fails with DUPLICATE_KEY (SPEC §0.1). Under PathIdentity paths
are unique within a tree and the same tree compiles clean.
"""
IVAN_V1 = "id: bob\nname: Ivan Petrov\nemail: ivan@acme.example\n"
ANALYTICS = "id: analytics\nname: Analytics\n"
MNA = "id: mna\nname: Mergers & Acquisitions\n"


def _without(files: dict[str, str], *paths: str) -> dict[str, str]:
    out = dict(files)

    for path in paths:
        del out[path]

    return out


@dataclass(frozen=True)
class CommitSpec:
    label: str  # how tests refer to this commit
    branch: str  # ref the commit lands on
    parent: str | None  # label of the parent commit
    message: str
    files: dict[str, str] = field(repr=False)


def specs(people_identity: str | None = "id") -> list[CommitSpec]:
    """The whole commit plan as complete tree snapshots, one per commit.

    `people_identity` parametrizes the identity regime (see module docstring);
    everything else is identical between the two variants.
    """
    manifests = {
        "manifests/people.py": people_py(people_identity),
        "manifests/teams.py": teams_py(),
        "manifests/employees.py": EMPLOYEES_PY,
    }

    """
    Phase A — adds, stitching, deferral. Git cannot stage an empty folder, so
    at A0 the people/ and teams/ folders do not exist.
    """
    s_a0 = dict(manifests)
    s_a1 = s_a0 | {"people/alice.yaml": ALICE_V1, "teams/analytics.yaml": ANALYTICS}
    s_a2 = s_a1 | {"people/bob.yaml": BOB_V1}
    s_a3 = s_a2 | {"teams/mna.yaml": MNA}
    s_a4 = s_a3 | {"people/alice.yaml": ALICE_V2}

    # Phase B — identity regimes.
    s_b1 = _without(s_a4, "people/bob.yaml") | {"people/robert.yaml": BOB_V1}
    s_b2 = s_b1 | {"people/alice.yaml": ALICE_V3}
    s_b3_conflict = s_b2 | {
        "manifests/identity_probe.py": identity_probe_py("email"),
        "people/grace.yaml": GRACE_V1,
    }
    s_b3_agree = s_b2 | {
        "manifests/identity_probe.py": identity_probe_py("id"),
        "people/grace.yaml": GRACE_V1,
    }
    s_b4 = s_b2 | {"people/ivan.yaml": IVAN_V1}

    # Phase C — auto-hydrated edges.
    s_c1 = s_b2 | {"people/carol.yaml": CAROL_V1}
    s_c2 = s_c1 | {"people/dave.yaml": DAVE_V1}
    s_c3 = s_c2 | {"people/erin.yaml": ERIN_V1}
    s_c4 = s_c3 | {"people/carol.yaml": CAROL_V2}

    # Phase D — labels are derived, not sticky.
    s_d1 = s_c4 | {"people/frank.yaml": FRANK_V1}
    s_d2 = s_d1 | {"people/frank.yaml": FRANK_V2}

    # Phase E — deletes and policy.
    s_e1 = _without(s_d2, "teams/analytics.yaml")
    s_e2_1 = s_d2 | {"manifests/teams.py": teams_py(on_delete="block")}
    s_e2_2 = _without(s_e2_1, "teams/analytics.yaml")

    """
    Phase F — manifest evolution. dave and erin already carry `agency`
    fields, so F1 adds two :Contractor labels without touching data.
    """
    s_f1 = s_e1 | {"manifests/contractors.py": CONTRACTORS_PY}
    s_f2 = s_f1 | {"manifests/people.py": people_py("email")}

    return [
        CommitSpec("A0", "main", None, "A0: manifests only — empty graph", s_a0),
        CommitSpec("A1", "main", "A0", "A1: add alice and analytics — two nodes, one declared edge", s_a1),
        CommitSpec("A2", "main", "A1", "A2: add bob, whose team mna does not exist yet", s_a2),
        CommitSpec("A3", "main", "A2", "A3: add teams/mna.yaml — the pending edge can now land", s_a3),
        CommitSpec("A4", "main", "A3", "A4: change alice's name — a property update, nothing else", s_a4),
        CommitSpec("B1", "main", "A4", "B1: rename bob.yaml to robert.yaml, same id inside", s_b1),
        CommitSpec("B2", "main", "B1", "B2: alice's id becomes alicia in place — the identity trap", s_b2),
        CommitSpec("C1", "main", "B2", "C1: carol's mentor names people/alice.yaml — an auto-edge", s_c1),
        CommitSpec("C2", "main", "C1", "C2: dave's buddy names a file that does not exist", s_c2),
        CommitSpec("C3", "main", "C2", "C3: add erin — dave's auto-edge can now land", s_c3),
        CommitSpec("C4", "main", "C3", "C4: carol's mentor moves to people/robert.yaml — edge churn", s_c4),
        CommitSpec("D1", "main", "C4", "D1: frank has email and employee_no — labels stack", s_d1),
        CommitSpec("D2", "main", "D1", "D2: frank loses employee_no — a label comes off", s_d2),
        CommitSpec("E1", "main", "D2", "E1: delete teams/analytics.yaml — cascade", s_e1),
        CommitSpec("F1", "main", "E1", "F1: add manifests/contractors.py — schema change, zero data files", s_f1),
        CommitSpec("F2", "main", "F1", "F2: people.py switches identity to email — mass re-identification", s_f2),
        CommitSpec("B3-CONFLICT", "b3-conflict", "B2", "b3-conflict: grace matches two manifests that disagree on identity", s_b3_conflict),
        CommitSpec("B3-AGREE", "b3-agree", "B2", "b3-agree: grace matches two manifests that agree on identity", s_b3_agree),
        CommitSpec("E2-BLOCK-1", "e2-block", "D2", "e2-block 1/2: switch teams to on_delete: block", s_e2_1),
        CommitSpec("E2-BLOCK-2", "e2-block", "E2-BLOCK-1", "e2-block 2/2: delete analytics — compile must refuse", s_e2_2),
        # Appended last so every earlier commit keeps its timestamp (and SHA).
        CommitSpec("B4-DUP", "b4-duplicate-key", "B2", "b4: ivan claims id bob — two files, one key under FieldIdentity", s_b4),
    ]


# The default-regime plan, for anything that wants it without building a repo.
SPECS: list[CommitSpec] = specs()

MAIN_LABELS = ["A0", "A1", "A2", "A3", "A4", "B1", "B2", "C1", "C2", "C3", "C4", "D1", "D2", "E1", "F1", "F2"]
BRANCH_LABELS = [
    s.label
    for s in SPECS
    if s.label not in MAIN_LABELS
]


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

    def deltas(
        self,
        label: str,
        find_renames: bool = False,
    ) -> list[pygit2.DiffDelta]:
        return list(self.diff_for(label, find_renames).deltas)

    def file_at(self, label: str, path: str) -> str | None:
        """The content of one file as of one commit, or None if absent."""
        tree = self.commit(label).tree

        if path not in tree:
            return None

        return self.repo[tree[path].id].data.decode()

    def tree_files(self, label: str) -> dict[str, str]:
        """Every blob in the commit's tree, as {path: blob id}. The full
        inventory of one state — what a wipe-and-rebuild oracle starts from."""
        out: dict[str, str] = {}

        def walk(tree: pygit2.Tree, prefix: str) -> None:
            for entry in tree:
                path = f"{prefix}{entry.name}"

                if entry.type_str == "tree":
                    walk(self.repo[entry.id], f"{path}/")
                else:
                    out[path] = str(entry.id)

        walk(self.commit(label).tree, "")

        return out


def _tree_from_snapshot(
    repo: pygit2.Repository,
    files: dict[str, str],
) -> pygit2.Oid:
    """A git tree (with subtrees) from a {path: content} dict."""
    root: dict = {}

    for path, text in files.items():
        parts = path.split("/")
        node = root

        for part in parts[:-1]:
            node = node.setdefault(part, {})

        node[parts[-1]] = repo.create_blob(text if isinstance(text, bytes) else text.encode())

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


def build_fixture_repo(
    dest: Path | str = DEFAULT_DEST,
    people_identity: str | None = "id",
) -> FixtureRepo:
    """Build the whole fixture repo at `dest`, wiping whatever was there.

    Safe to call any time: the destination only ever holds generated data.
    `people_identity` selects the identity regime (see module docstring).
    """
    dest = Path(dest)

    if dest.exists():
        shutil.rmtree(dest)

    repo = pygit2.init_repository(dest, initial_head="main")

    commits: dict[str, pygit2.Oid] = {}

    for index, spec in enumerate(specs(people_identity)):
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
        print(f"  {short}  {spec.branch:<12} {spec.message}")

    print("\nBrowse it:")
    print(f"  cd {dest}")
    print("  git log --oneline --graph --all")


if __name__ == "__main__":
    main(sys.argv)
