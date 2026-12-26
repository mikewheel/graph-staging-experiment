"""One record of a small repository, evaluated.

    data = committed(tmp_path, REFUGES, {"refuges/quillbrook/refuge.yaml": "id: refuge-quillbrook\\n"})
    facts = data.facts("refuges/quillbrook")
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from graphstage.context import Candidate, Parent
from graphstage.facts import Facts, evaluate
from graphstage.gitio import TreeView
from graphstage.loader import load_rules
from graphstage.rules import Rules
from tests.support.repos import graph_repo

# One line and two blank ones, so that the text of a manifest starts at line 4.
IMPORTS = (
    "from graphstage import EdgeRule, FieldIdentity, File, Folder, GraphRules, Ignored, Label, "
    "NodeManifest, ParentEdge, Part, PathIdentity, any_of\n\n\n"
)

QUILLBROOK = Parent("refuges/quillbrook-preserve", "refuge-quillbrook", ("Refuge",))


@dataclass(frozen=True)
class Committed:
    rules: Rules
    tree: TreeView

    def candidate(self, path: str) -> Candidate:
        """The data file or the folder at a path. The marker of a folder is
        the first one of the manifests that it holds."""
        if self.tree.kind(path) != "folder":
            name = path.rpartition("/")[2]

            return Candidate(path, "file", None, {name: self.tree.entry(path)})

        entries = {
            name: entry
            for name, entry in self.tree.folder(path).items()
            if entry.kind != "folder"
        }
        marker = next(
            loaded.folder.marker
            for loaded in self.rules.manifests
            if loaded.folder is not None and loaded.folder.marker in entries
        )

        return Candidate(path, "folder", marker, entries)

    def facts(self, path: str, parent: Parent | None = None) -> Facts:
        return evaluate(self.rules, self.candidate(path), parent, self.tree)


def committed(
    folder: Path,
    manifests: str | dict[str, str],
    files: dict[str, str | bytes],
) -> Committed:
    """A commit with these manifests and data files. One text of manifests
    becomes `manifests/refuges.py`."""
    modules = {"refuges.py": manifests} if isinstance(manifests, str) else manifests
    texts = {
        f"manifests/{name}": IMPORTS + text.lstrip("\n")
        for name, text in modules.items()
    }
    number = len(list(folder.iterdir()))
    repo, _, head = graph_repo(folder / f"data-{number}", {**texts, **files})
    tree = TreeView(repo, head)

    return Committed(load_rules(tree), tree)


def problems(facts: Facts) -> list[str]:
    """The problems of a source, each as a line."""
    return [
        f"{found.code} {found.file}: {found.place}: {found.message}"
        for found in facts.problems
    ]
