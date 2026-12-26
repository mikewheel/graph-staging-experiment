"""The demo repository: people, teams and projects, whose history shows one
behaviour in each commit.

`COMMITS` is that history. Each entry has the label of the commit, its message
and what it changes in the files of the commit before it, so the list can be
read from the top like a log with its patches. The letters group the commits:

    A   nodes, properties, and a reference to a record that comes later
    B   a file with another name, and a record with another key
    C   a field that holds the path of another record
    D   a second label for some of the records
    E   the delete of a record that others refer to
    F   records that are folders, relationships with properties, nesting
    G   changes of the rules without a change of the data

A few commits lie on branches of their own. They show what an error looks like,
or the same data under another rule.

The author and the times are fixed, so every build gives the same commit ids.
A commit that is added at the end of the list leaves the ids of the others.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from textwrap import dedent

import pygit2
from pygit2 import enums

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DEST = REPO_ROOT / "fixtures" / "people-and-teams"

AUTHOR = "Fixture Builder"
EMAIL = "fixtures@graph-staging.local"
BASE_TIME = 1_767_225_600  # 2026-01-01 00:00:00 UTC; each commit is one minute later


@dataclass(frozen=True)
class DemoCommit:
    """A commit as the change that it makes to the one before it.

    `files` holds the files that it writes, `edits` a text of a file and what
    replaces it, `moves` the old and the new path of a file or a folder, and
    `deletes` paths. `after` is the label of the commit before it, where that
    is another one than the entry above."""

    label: str
    message: str
    files: Mapping[str, str] = field(default_factory=dict)
    edits: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    moves: Mapping[str, str] = field(default_factory=dict)
    deletes: tuple[str, ...] = ()
    branch: str = "main"
    after: str | None = None


# --- the history --------------------------------------------------------------

COMMITS = [
    DemoCommit(
        "A0",
        "the rules for people and teams",
        files={
            "manifests/graph.py": '''
                from graphstage import GraphRules


                class Graph(GraphRules):
                    """The rules of the whole graph. All of them keep their defaults."""
            ''',
            "manifests/people.py": '''
                from graphstage import EdgeRule, FieldIdentity, NodeManifest


                class People(NodeManifest):
                    label = "Person"
                    identity = FieldIdentity("id")
                    edges = [EdgeRule("team", "MEMBER_OF", target="teams", on_missing="defer")]

                    def matches(self, ctx):
                        return ctx.path.startswith("people/")
            ''',
            "manifests/teams.py": '''
                from graphstage import FieldIdentity, NodeManifest


                class Teams(NodeManifest):
                    label = "Team"
                    identity = FieldIdentity("id")
                    on_delete = "cascade"

                    def matches(self, ctx):
                        return ctx.path.startswith("teams/")
            ''',
        },
    ),
    DemoCommit(
        "A1",
        "add alice and the analytics team",
        files={
            "people/alice.yaml": """
                id: alice
                name: Alice Nguyen
                team: analytics
            """,
            "teams/analytics.yaml": """
                id: analytics
                name: Analytics
            """,
        },
    ),
    DemoCommit(
        "A2",
        "add bob, whose team has no file yet",
        files={
            "people/bob.yaml": """
                id: bob
                name: Bob Okafor
                team: mna
            """,
        },
    ),
    DemoCommit(
        "A3",
        "add the team of bob",
        files={
            "teams/mna.yaml": """
                id: mna
                name: Mergers & Acquisitions
            """,
        },
    ),
    DemoCommit(
        "A4",
        "change the name of alice",
        edits={"people/alice.yaml": ("name: Alice Nguyen", "name: Alicia Nguyen")},
    ),
    DemoCommit(
        "B1",
        "rename bob.yaml to robert.yaml",
        moves={"people/bob.yaml": "people/robert.yaml"},
    ),
    DemoCommit(
        "B2",
        "change the id of alice to alicia",
        edits={"people/alice.yaml": ("id: alice", "id: alicia")},
    ),
    DemoCommit(
        "C1",
        "add carol, whose mentor is the path of alice.yaml",
        files={
            "people/carol.yaml": """
                id: carol
                name: Carol Ibarra
                mentor: people/alice.yaml
            """,
        },
    ),
    DemoCommit(
        "C2",
        "add dave, whose buddy is a path without a file",
        files={
            "people/dave.yaml": """
                id: dave
                name: Dave Patel
                agency: Initech Staffing
                buddy: people/erin.yaml
            """,
        },
    ),
    DemoCommit(
        "C3",
        "add the buddy of dave",
        files={
            "people/erin.yaml": """
                id: erin
                name: Erin Kowalski
                agency: Vandelay Staffing
            """,
        },
    ),
    DemoCommit(
        "C4",
        "change the mentor of carol",
        edits={"people/carol.yaml": ("mentor: people/alice.yaml", "mentor: people/robert.yaml")},
    ),
    DemoCommit(
        "D1",
        "add frank and heidi, and a label for employees",
        files={
            "manifests/employees.py": '''
                from graphstage import NodeManifest


                class Employees(NodeManifest):
                    label = "Employee"

                    def matches(self, ctx):
                        return ctx.path.startswith("people/") and "employee_no" in ctx.data()
            ''',
            "people/frank.yaml": """
                id: frank
                name: Frank Morrow
                employee_no: 7401
            """,
            "people/heidi.yaml": """
                id: heidi
                name: Heidi Lindqvist
                employee_no: 7402
            """,
        },
    ),
    DemoCommit(
        "D2",
        "remove the employee number of frank",
        edits={"people/frank.yaml": ("employee_no: 7401\n", "")},
    ),
    DemoCommit(
        "E1",
        "delete the analytics team",
        deletes=("teams/analytics.yaml",),
    ),
    DemoCommit(
        "E2",
        "alice joins the team of bob",
        edits={"people/alice.yaml": ("team: analytics", "team: mna")},
    ),
    DemoCommit(
        "F1",
        "add the project atlas, which is a folder",
        files={
            "manifests/projects.py": '''
                from graphstage import FieldIdentity, Folder, NodeManifest, Part


                class Projects(NodeManifest):
                    label = "Project"
                    identity = FieldIdentity("id")
                    layout = Folder("project.yaml", Part("budget.yaml", optional=True))
            ''',
            "projects/atlas/project.yaml": """
                id: atlas
                name: Atlas
                starts: 2026-03-02
            """,
            "projects/atlas/budget.yaml": """
                budget_eur: 120000
                approved: 2026-02-10
            """,
        },
    ),
    DemoCommit(
        "F2",
        "list the members of atlas",
        files={
            "manifests/projects.py": '''
                from graphstage import EdgeRule, FieldIdentity, Folder, NodeManifest, Part


                class Projects(NodeManifest):
                    label = "Project"
                    identity = FieldIdentity("id")
                    layout = Folder("project.yaml", Part("budget.yaml", optional=True))
                    edges = [
                        EdgeRule(
                            "members",
                            "HAS_MEMBER",
                            target="people",
                            key_from="person",
                            props_from=("role", "since"),
                        ),
                    ]
            ''',
            "projects/atlas/project.yaml": """
                id: atlas
                name: Atlas
                starts: 2026-03-02
                members:
                  - person: bob
                    role: lead
                    since: 2026-03-02
                  - person: carol
                    role: engineer
                    since: 2026-04-13
            """,
        },
    ),
    DemoCommit(
        "F3",
        "add two milestones in the folder of atlas",
        files={
            "manifests/milestones.py": '''
                from graphstage import FieldIdentity, NodeManifest


                class Milestones(NodeManifest):
                    label = "Milestone"
                    identity = FieldIdentity("id")

                    def matches(self, ctx):
                        return "/milestones/" in ctx.path
            ''',
            "projects/atlas/milestones/beta.yaml": """
                id: atlas-beta
                name: Public beta
                due: 2026-06-30
            """,
            "projects/atlas/milestones/launch.yaml": """
                id: atlas-launch
                name: Launch
                due: 2026-10-01
            """,
        },
    ),
    DemoCommit(
        "F4",
        "name the relationship between a project and a milestone",
        files={
            "manifests/milestones.py": '''
                from graphstage import FieldIdentity, NodeManifest, ParentEdge


                class Milestones(NodeManifest):
                    label = "Milestone"
                    identity = FieldIdentity("id")
                    parent_edges = [ParentEdge("HAS_MILESTONE", parent="projects", start="parent")]

                    def matches(self, ctx):
                        return "/milestones/" in ctx.path
            ''',
        },
    ),
    DemoCommit(
        "F5",
        "add links that name their own type",
        files={
            "manifests/projects.py": '''
                from graphstage import EdgeRule, FieldIdentity, Folder, NodeManifest, Part


                class Projects(NodeManifest):
                    label = "Project"
                    identity = FieldIdentity("id")
                    layout = Folder("project.yaml", Part("budget.yaml", optional=True))
                    edges = [
                        EdgeRule(
                            "members",
                            "HAS_MEMBER",
                            target="people",
                            key_from="person",
                            props_from=("role", "since"),
                        ),
                        EdgeRule("links", type_from="type", key_from="to", props_from=("share",)),
                    ]
            ''',
            "projects/atlas/project.yaml": """
                id: atlas
                name: Atlas
                starts: 2026-03-02
                members:
                  - person: bob
                    role: lead
                    since: 2026-03-02
                  - person: carol
                    role: engineer
                    since: 2026-04-13
                links:
                  - type: SPONSORED_BY
                    to: mna
                    share: 0.5
                  - type: REVIEWED_BY
                    to: heidi
            """,
        },
    ),
    DemoCommit(
        "F6",
        "move the folder of atlas",
        moves={"projects/atlas": "projects/2026/atlas"},
    ),
    DemoCommit(
        "F7",
        "add the project borealis, with a slip in the name of its file",
        files={
            "projects/2026/borealis/projct.yaml": """
                id: borealis
                name: Borealis
                starts: 2026-09-01
            """,
        },
    ),
    DemoCommit(
        "F8",
        "correct the name of the file",
        moves={"projects/2026/borealis/projct.yaml": "projects/2026/borealis/project.yaml"},
    ),
    DemoCommit(
        "G1",
        "add a label for people who come from an agency",
        files={
            "manifests/contractors.py": '''
                from graphstage import NodeManifest


                class Contractors(NodeManifest):
                    label = "Contractor"

                    def matches(self, ctx):
                        return ctx.path.startswith("people/") and "agency" in ctx.data()
            ''',
        },
    ),
    DemoCommit(
        "G2",
        "take the name of a milestone as its key",
        edits={"manifests/milestones.py": ('FieldIdentity("id")', 'FieldIdentity("name")')},
    ),
    DemoCommit(
        "B3-CONFLICT",
        "two manifests give grace different keys",
        branch="b3-conflict",
        after="B2",
        files={
            "manifests/speakers.py": '''
                from graphstage import FieldIdentity, NodeManifest


                class Speakers(NodeManifest):
                    label = "Speaker"
                    identity = FieldIdentity("badge")

                    def matches(self, ctx):
                        return ctx.path.startswith("people/") and "badge" in ctx.data()
            ''',
            "people/grace.yaml": """
                id: grace
                name: Grace Unruh
                badge: S-114
            """,
        },
    ),
    DemoCommit(
        "B3-AGREE",
        "two manifests give grace the same key",
        branch="b3-agree",
        after="B2",
        files={
            "manifests/speakers.py": '''
                from graphstage import FieldIdentity, NodeManifest


                class Speakers(NodeManifest):
                    label = "Speaker"
                    identity = FieldIdentity("id")

                    def matches(self, ctx):
                        return ctx.path.startswith("people/") and "badge" in ctx.data()
            ''',
            "people/grace.yaml": """
                id: grace
                name: Grace Unruh
                badge: S-114
            """,
        },
    ),
    DemoCommit(
        "B4-DUP",
        "add ivan with the id of bob",
        branch="b4-duplicate-key",
        after="B2",
        files={
            "people/ivan.yaml": """
                id: bob
                name: Ivan Petrov
            """,
        },
    ),
    DemoCommit(
        "E1-BLOCK-1",
        "refuse the delete of a team that others refer to",
        branch="e1-block",
        after="D2",
        edits={"manifests/teams.py": ('on_delete = "cascade"', 'on_delete = "block"')},
    ),
    DemoCommit(
        "E1-BLOCK-2",
        "delete the analytics team",
        branch="e1-block",
        deletes=("teams/analytics.yaml",),
    ),
]

MAIN_LABELS = [
    commit.label
    for commit in COMMITS
    if commit.branch == "main"
]

# The label of the commit before each one, and None for the first.
PARENT: dict[str, str | None] = {
    commit.label: commit.after or (above.label if above else None)
    for above, commit in zip([None, *COMMITS], COMMITS)
}


def files_of(label: str) -> dict[str, str]:
    """Every file of a commit, by its path."""
    commit = next(
        commit
        for commit in COMMITS
        if commit.label == label
    )
    files = files_of(PARENT[label]) if PARENT[label] else {}

    for old, new in commit.moves.items():
        files = {
            new + path.removeprefix(old) if _is_in(path, old) else path: text
            for path, text in files.items()
        }

    for path, (old, new) in commit.edits.items():
        assert files[path].count(old) == 1, f"{label}: {path} has to hold {old!r} once"
        files[path] = files[path].replace(old, new)

    for path in commit.deletes:
        del files[path]

    return files | {
        path: dedent(text).lstrip("\n")
        for path, text in commit.files.items()
    }


def _is_in(path: str, moved: str) -> bool:
    return path == moved or path.startswith(f"{moved}/")


# --- the repository -----------------------------------------------------------


@dataclass(frozen=True)
class FixtureRepo:
    """The demo repository on disk, with the id of each commit by its label."""

    path: Path
    repo: pygit2.Repository
    commits: dict[str, pygit2.Oid]

    def file_at(self, label: str, path: str) -> str | None:
        """The content of a file as of a commit, or None when it has none."""
        tree = self.repo[self.commits[label]].tree

        return self.repo[tree[path].id].data.decode() if path in tree else None


def build_fixture_repo(dest: Path | str = DEFAULT_DEST) -> FixtureRepo:
    """Build the demo repository at `dest`, in the place of what is there."""
    dest = Path(dest)

    if dest.exists():
        shutil.rmtree(dest)

    repo = pygit2.init_repository(dest, initial_head="main")
    ids: dict[str, pygit2.Oid] = {}

    for number, commit in enumerate(COMMITS):
        parent = PARENT[commit.label]
        signature = pygit2.Signature(AUTHOR, EMAIL, BASE_TIME + 60 * number, 0)
        ids[commit.label] = repo.create_commit(
            None,
            signature,
            signature,
            f"{commit.label}: {commit.message}",
            _tree_from_snapshot(repo, files_of(commit.label)),
            [ids[parent]] if parent else [],
        )
        repo.references.create(f"refs/heads/{commit.branch}", ids[commit.label], force=True)

    repo.set_head("refs/heads/main")
    repo.checkout_head(strategy=enums.CheckoutStrategy.FORCE | enums.CheckoutStrategy.RECREATE_MISSING)

    return FixtureRepo(path=dest, repo=repo, commits=ids)


def _tree_from_snapshot(
    repo: pygit2.Repository,
    files: Mapping[str, str | bytes],
) -> pygit2.Oid:
    """A git tree that holds these files, each given by its path."""
    root: dict = {}

    for path, text in files.items():
        *folders, name = path.split("/")
        node = root

        for folder in folders:
            node = node.setdefault(folder, {})

        node[name] = repo.create_blob(text if isinstance(text, bytes) else text.encode())

    def write(node: dict) -> pygit2.Oid:
        builder = repo.TreeBuilder()

        for name, value in node.items():
            if isinstance(value, dict):
                builder.insert(name, write(value), enums.FileMode.TREE)
            else:
                builder.insert(name, value, enums.FileMode.BLOB)

        return builder.write()

    return write(root)
