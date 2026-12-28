"""How the loader finds the rules of a commit.

A manifest module is code from the commit being compiled. The tests commit one
or more modules and check which classes the loader takes for manifests, that
the rules of one commit do not reach another in the same process, and what the
errors say. What a class may declare is in `test_rules.py`.
"""

from __future__ import annotations

import builtins
import gc
import importlib.util
import json
import os
import pickle
import shutil
import subprocess
import sys
import sysconfig
import threading
import types
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pygit2
import pytest

import graphstage
from graphstage import loader
from graphstage.errors import RulesError
from graphstage.gitio import TreeView
from graphstage.loader import load_rules
from graphstage.manifest import EdgeRule, FieldIdentity
from graphstage.ops import CompileError
from graphstage.rules import Loaded, raised_at
from tests.support.repos import GRAPH, LINK, SUBMODULE, graph_repo, mini_repo, raw_repo

pytestmark = pytest.mark.compiler

# The folder that Python imports graphstage from.
IMPORT_ROOT = Path(graphstage.__file__).parents[1]


class Record:
    """What a `matches` of these tests asks a context for."""

    def __init__(self, path: str):
        self.path = path


def manifests_of(repo, ref) -> tuple[Loaded, ...]:
    return load_rules(TreeView(repo, ref)).manifests


def names(repo, ref) -> list[str]:
    """The names of the manifests that a commit declares, in their order."""
    return [
        loaded.qualname
        for loaded in manifests_of(repo, ref)
    ]


def label_of(loaded: Loaded) -> str:
    (label,) = loaded.labels

    return label


def labelled(repo, ref) -> list[tuple[str, str]]:
    """The name and the label of each manifest."""
    return [
        (loaded.qualname, label_of(loaded))
        for loaded in manifests_of(repo, ref)
    ]


def labels_at(repo, ref, path: str) -> set[str]:
    """The labels of the manifests that take the file at a path."""
    return {
        label_of(loaded)
        for loaded in manifests_of(repo, ref)
        if loaded.manifest.matches(Record(path))
    }


def errors_of(repo, ref) -> tuple[CompileError, ...]:
    """The errors of a commit whose manifests do not load."""
    with pytest.raises(RulesError) as failure:
        load_rules(TreeView(repo, ref))

    for error in failure.value.errors:
        assert (error.code, error.file) == ("MANIFEST_LOAD_ERROR", error.subject)

    return failure.value.errors


def refusal(repo, ref) -> str:
    """The one error of a commit whose manifests do not load, as a line."""
    (error,) = errors_of(repo, ref)

    return f"{error.subject}: {error.detail}"


THINGS = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = {label!r}
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="near", type={edge_type!r}, target="things")]

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def load_error(tmp_path, source: str | bytes) -> CompileError:
    """The one error of a commit that holds `source` as manifests/things.py."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": source})
    (error,) = errors_of(repo, head)

    assert error.subject == "manifests/things.py"

    return error


@pytest.mark.parametrize(
    "label, edge_type, named",
    [
        ("Thing\n", "NEAR", "Things.label"),
        ("Thing", "NEAR\n", 'EdgeRule("near"): type must be'),
    ],
)
def test_an_identifier_with_a_trailing_newline_is_refused(
    tmp_path,
    label,
    edge_type,
    named,
):
    """In a statement the line break would end the name `Thing`."""
    error = load_error(tmp_path, THINGS.format(label=label, edge_type=edge_type))

    assert named in error.detail


DECLARES = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest, PathIdentity

RULE = EdgeRule(field="near", type="NEAR", target="things")


class Things(NodeManifest):
    label = "Thing"
{body}

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "body, named",
    [
        ("    edges = RULE", "Things.edges is one EdgeRule; write a list, as in [EdgeRule(...)]"),
        ("    edges = None", "Things.edges must be"),
        ("    edges = (rule for rule in [RULE])", "Things.edges must be"),
        ("    edges = {RULE}", "Things.edges must be"),
        ('    edges = [("near", "NEAR", "things")]', "Things.edges must be"),
        ("    @property\n    def edges(self):\n        return iter([RULE])", "Things.edges must be"),
        ("    @property\n    def edges(self):\n        return 1 / 0", "Things.edges raised ZeroDivisionError"),
        ('    def __init__(self):\n        self.parent_required = "yes"', "Things.parent_required must be"),
        ('    def __init__(self):\n        self.label = "_StagingMeta"', "Things.label must be"),
        ('    def __init__(self):\n        self.identity = "id"', "Things.identity must be"),
        ('    edges = [EdgeRule(field=["near"], type="NEAR", target="things")]', 'field must be the name of a field'),
        ('    edges = [EdgeRule(field="near", type="NEAR", target=["a", "b"])]', 'EdgeRule("near"): target is a list; any_of(...) takes one of several'),
        ('    edges = [EdgeRule(field="near", type=None, target="things")]', 'EdgeRule("near"): takes a type'),
        ('    identity = FieldIdentity(["org", "id"])', "FieldIdentity: field must be the name of a field"),
        ('    identity = FieldIdentity("")', "FieldIdentity: field must be the name of a field"),
    ],
)
def test_a_declaration_the_compiler_cannot_use_is_refused(
    tmp_path,
    body,
    named,
):
    error = load_error(tmp_path, DECLARES.format(body=body))

    assert named in error.detail


def test_declarations_made_in_init_or_as_a_tuple_are_used(tmp_path):
    body = (
        "    edges = (RULE,)\n\n"
        "    def __init__(self):\n"
        '        self.identity = FieldIdentity("id")\n'
        "        self.parent_required = True"
    )
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/things.py": DECLARES.format(body=body),
        },
    )
    (things,) = manifests_of(repo, head)

    assert things.edges == (EdgeRule("near", "NEAR", "things"),)
    assert (things.identity, things.parent_required) == (FieldIdentity("id"), True)


def test_a_manifest_in_a_subfolder_is_a_target_under_its_path(tmp_path):
    things = THINGS.format(label="Thing", edge_type="NEAR")
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/stock/things.py": things.replace('target="things"', 'target="stock/things"'),
        },
    )
    rules = load_rules(TreeView(repo, head))
    (loaded,) = rules.manifests

    assert (loaded.dataset, loaded.qualname) == ("stock/things", "stock/things.Things")
    assert rules.gates["stock/things"].any == ({"Thing"},)


ANSWERS_ONCE = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


def once(value):
    answers = [value]

    return property(lambda self: answers.pop())


class Things(NodeManifest):
    label = once("Thing")
    identity = once(FieldIdentity("id"))
    edges = once([EdgeRule(field="near", type="NEAR", target="things")])
    parent_required = once(True)

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_a_declaration_is_read_once(tmp_path):
    """A second read of a property can raise, or answer with something that
    was never checked."""
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/things.py": ANSWERS_ONCE,
        },
    )
    (things,) = manifests_of(repo, head)

    assert things.labels == {"Thing"}
    assert things.edges == (EdgeRule("near", "NEAR", "things"),)
    assert (things.identity, things.parent_required) == (FieldIdentity("id"), True)


SLUG = '''\
from graphstage import FieldIdentity, NodeManifest


class Slug(FieldIdentity):
    def key(self, ctx):
        return ctx.data()["id"].lower()


class Things(NodeManifest):
    label = "Thing"
    identity = Slug("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_an_identity_with_code_of_its_own_is_refused(tmp_path):
    """graphstage works the key out of the field itself, so `Slug.key` would
    never run."""
    error = load_error(tmp_path, SLUG)

    assert error.detail == (
        "Things.identity must be FieldIdentity(\"id\"), PathIdentity() or None, got "
        "Slug(field='id', within_parent=False)"
    )


DATACLASS = '''\
{future}from dataclasses import dataclass
from typing import ClassVar

from graphstage import NodeManifest


@dataclass(frozen=True)
class Folder:
    prefix: str
    label: ClassVar[str] = "Thing"


FOLDER = Folder("things/")


class Things(NodeManifest):
    label = FOLDER.label

    def matches(self, ctx) -> bool:
        return ctx.path.startswith(FOLDER.prefix)
'''


@pytest.mark.parametrize("future", ["", "from __future__ import annotations\n\n"])
def test_a_manifest_module_can_define_a_dataclass(tmp_path, future):
    """With or without the module's own `from __future__ import annotations`."""
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/things.py": DATACLASS.format(future=future),
        },
    )

    assert labels_at(repo, head, "things/a.yaml") == {"Thing"}
    assert "graphstage_manifests.things" not in sys.modules



IN_A_LOOP = '''\
from graphstage import NodeManifest

for folder in ("things", "parts", "tools"):

    class Folder(NodeManifest):
        label = folder.capitalize()
        prefix = folder + "/"

        def matches(self, ctx):
            return ctx.path.startswith(self.prefix)
'''

IN_A_LIST = '''\
from graphstage import NodeManifest


def folder(name):
    class Folder(NodeManifest):
        label = name.capitalize()

        def matches(self, ctx):
            return ctx.path.startswith(name + "/")

    return Folder


MANIFESTS = [folder("things"), folder("parts")]
'''


# The classes the loop left behind are gone before the loader looks.
COLLECTED = IN_A_LOOP + """
import gc

gc.collect()
"""

SLOTTED_IN_A_LOOP = IN_A_LOOP.replace(
    "from graphstage", "from dataclasses import dataclass\n\nfrom graphstage"
).replace("    class Folder", "    @dataclass(slots=True)\n    class Folder")


@pytest.mark.parametrize(
    "source, left",
    [
        (IN_A_LOOP, "2 NodeManifest subclass(es) named Folder"),
        (COLLECTED, "2 NodeManifest subclass(es) named Folder"),
        (SLOTTED_IN_A_LOOP, "2 NodeManifest subclass(es) named Folder"),
        (IN_A_LIST, "2 NodeManifest subclass(es) named folder.<locals>.Folder"),
    ],
    ids=["in a loop", "in a loop, then collected", "slotted, in a loop", "in a list"],
)
def test_a_manifest_class_without_a_name_of_its_own_is_refused(
    tmp_path,
    source,
    left,
):
    """The loader finds manifests by their module-level names. Without an
    error, the files of these classes would be missing from the graph."""
    error = load_error(tmp_path, source)

    assert f"leaves {left} without a module-level name" in error.detail
    assert "bind each class to a top-level name of its own" in error.detail


def test_an_abstract_class_without_a_name_is_left_alone(tmp_path):
    """It is no manifest, so nothing is missing from the graph."""
    uses = """
from graphstage import NodeManifest


def base():
    class Folder(NodeManifest, abstract=True):
        pass


base()
"""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": uses + A_MANIFEST_OF_ITS_OWN})

    assert names(repo, head) == ["things.Boxes"]


SLOTTED = '''\
from dataclasses import dataclass

from graphstage import NodeManifest


@dataclass(slots=True)
class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


# A base that only a named manifest uses: deleted, or local to a factory.
DELETED_BASE = '''\
from graphstage import NodeManifest


class Folder(NodeManifest):
    def matches(self, ctx):
        return ctx.path.startswith(self.prefix)


class Things(Folder):
    label = "Thing"
    prefix = "things/"


del Folder
'''

BASE_IN_A_FACTORY = '''\
from graphstage import NodeManifest


def folder(name):
    class Folder(NodeManifest):
        def matches(self, ctx):
            return ctx.path.startswith(name + "/")

    class Rule(Folder):
        label = name.capitalize().rstrip("s")

    return Rule


Things = folder("things")
'''

# A decorator that binds a subclass of the class its statement built.
DECORATED = '''\
from graphstage import NodeManifest


def in_things(cls):
    class InThings(cls):
        def matches(self, ctx):
            return ctx.path.startswith("things/")

    return InThings


@in_things
class Things(NodeManifest):
    label = "Thing"
'''


@pytest.mark.parametrize(
    "source",
    [SLOTTED, DELETED_BASE, BASE_IN_A_FACTORY, DECORATED],
    ids=["a copy made by a decorator", "a deleted base", "a base in a factory", "a decorated class"],
)
def test_a_class_that_a_named_manifest_stands_for_needs_no_name(
    tmp_path,
    source,
):
    """`@dataclass(slots=True)` binds a copy of the class its statement
    built, and a base class lives on in the manifest that inherits from it.
    Neither is a manifest that was dropped."""
    repo, _, head = graph_repo(
        tmp_path,
        {"manifests/things.py": source},
    )

    assert names(repo, head) == ["things.Things"]
    assert labels_at(repo, head, "things/a.yaml") == {"Thing"}


KIT = '''\
import functools
import types

from graphstage import NodeManifest

__all__ = ["Archive", "Drawers", "Folder", "folder", "kept_folder"]
FIRST = {}


class Folder(NodeManifest):
    """A base for manifests. It is not one itself."""

    def matches(self, ctx):
        return ctx.path.startswith(self.prefix)


class Archive(Folder):
    """A ready-made class of the package, one step further from NodeManifest."""

    label = "Archive"
    prefix = "archive/"

    class Box(Folder):
        label = "Box"
        prefix = "boxes/"


def folder(label, prefix):
    return types.new_class(label, (Folder,), exec_body=lambda ns: ns.update(label=label, prefix=prefix))


def folder_by_type(label, prefix):
    return type(label, (Folder,), {"label": label, "prefix": prefix})


kept_folder = functools.cache(folder)
Scans = kept_folder("Scan", "scans/")


@functools.cache
def rules_of(module):
    """What the package keeps for each module that it makes rules for."""
    return types.SimpleNamespace(module=module)


def folder_of(module, label, prefix):
    names = {"__module__": rules_of(module).module, "label": label, "prefix": prefix}

    return type(label, (Folder,), names)


kept_folder_of = functools.cache(folder_of)


def first_of_its_name(cls):
    return FIRST.setdefault(cls.__name__, cls)


def extended(cls, label):
    return type(label, (cls,), {"label": label})


def first_extended(cls):
    return first_of_its_name(type(cls.__name__, (cls,), {}))


def __getattr__(name):
    """Make a class when a module first asks for it."""
    if name == "Drawers":
        return kept_folder("Drawer", "drawers/")

    raise AttributeError(name) if name.startswith("_") else SystemExit(name)
'''

READY_RULES = '''\
from rules_kit import kept_folder

Things = kept_folder("Thing", "things/")
'''


@pytest.fixture
def rules_kit(tmp_path, monkeypatch):
    """An installed package of manifest classes, under two names, and one that
    builds on it. No compile has imported them yet."""
    (tmp_path / "installed" / "kits").mkdir(parents=True)
    (tmp_path / "installed" / "rules_kit.py").write_text(KIT)
    (tmp_path / "installed" / "graphstage_manifests_kit.py").write_text(KIT)
    (tmp_path / "installed" / "kits" / "ready.py").write_text(READY_RULES)
    monkeypatch.syspath_prepend(str(tmp_path / "installed"))

    yield

    for name in ("rules_kit", "graphstage_manifests_kit", "kits", "kits.ready", "shared_rules"):
        sys.modules.pop(name, None)


FROM_A_KIT = '''\
from rules_kit import {names}

Things = folder("Thing", "things/")
Scans = kept_folder("Scan", "scans/")


class Parts(Folder):
    label = "Part"
    prefix = "parts/"
'''


@pytest.mark.parametrize("imported", ["Archive, Drawers, Folder, folder, kept_folder", "*"])
def test_a_class_made_by_an_installed_factory_is_a_manifest(
    tmp_path,
    rules_kit,
    imported,
):
    """`Things` is made by a function of an installed package, so its
    `__module__` is not the manifest module. It is bound to a module-level
    name there, which makes it a manifest. `Folder`, `Archive` and `Drawers`
    are imported, and the package has `Scans` at its own top level. They are
    the package's classes: no manifests, on the first import and on every
    later one."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/things.py": FROM_A_KIT.format(names=imported),
        },
    )
    bare = pygit2.clone_repository(repo.path, str(tmp_path / "bare.git"), bare=True)

    for each in (repo, repo, bare):
        assert names(each, head) == ["things.Things", "things.Parts"]


NAMED_BY_A_KIT = '''\
from rules_kit import folder_of, kept_folder_of

Things = folder_of(__name__, "Thing", "things/")
Parts = kept_folder_of(__name__, "Part", "parts/")
'''


def test_a_class_with_the_name_of_its_manifest_module_is_a_manifest(
    tmp_path,
    rules_kit,
):
    """The package keeps the module's name from the first compile on. It writes
    the name on `Things`, which it makes in each compile, and on `Parts`, which
    it makes once."""
    repo, _, head = graph_repo(tmp_path / "data", {"manifests/things.py": NAMED_BY_A_KIT})

    for _ in range(2):
        assert names(repo, head) == ["things.Things", "things.Parts"]


WITH_MODULES_OF_ITS_OWN = '''\
import importlib
import sys
import types

from rules_kit import folder, kept_folder

this = importlib.import_module(__name__)
sys.modules["shared_rules"] = this

for label in ("Thing", "Part"):
    setattr(this, label + "s", folder(label, label.lower() + "s/"))

made = types.ModuleType("made")
made.Tools = kept_folder("Tool", "tools/")
Tools = made.Tools
'''


def test_the_classes_in_a_module_that_was_not_imported_are_manifests(
    tmp_path,
    rules_kit,
):
    """The manifest module binds itself, to name classes in a loop, and a
    module that it made. It also gives itself a second name."""
    repo, _, head = graph_repo(tmp_path / "data", {"manifests/things.py": WITH_MODULES_OF_ITS_OWN})

    for _ in range(2):
        assert names(repo, head) == ["things.Things", "things.Parts", "things.Tools"]


PARTLY_THERE = '''\
from graphstage import NodeManifest

__all__ = ["Folder", "Archive", "Remote"]


class Folder(NodeManifest):
    def matches(self, ctx):
        return ctx.path.startswith("things/")


KEPT = {"Archive": type("Kept", (Folder,), {"label": "Archive"})}


def __getattr__(name):
    if name == "Remote":
        raise ImportError("Remote needs another package")

    if name in KEPT:
        return KEPT[name]

    raise AttributeError(name)
'''

WITH_WHAT_IS_THERE = '''\
try:
    from partly_there import {names}
except ImportError:
    pass


class Things(Folder):
    label = "Thing"
'''


@pytest.mark.parametrize("imported", ["*", "Folder, Archive, Remote"])
def test_an_import_binds_the_names_before_one_that_fails(
    tmp_path,
    monkeypatch,
    imported,
):
    """Python reads and binds one name after the other. The loader reads them
    too, and does so once the module has run."""
    (tmp_path / "installed").mkdir()
    (tmp_path / "installed" / "partly_there.py").write_text(PARTLY_THERE)
    monkeypatch.syspath_prepend(str(tmp_path / "installed"))
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": WITH_WHAT_IS_THERE.format(names=imported)},
    )
    bare = pygit2.clone_repository(repo.path, str(tmp_path / "bare.git"), bare=True)
    (things,) = manifests_of(bare, head)
    sys.modules.pop("partly_there")

    assert things.qualname == "things.Things"


UNSETTLED = '''\
class Settings:
    """Reads its file when it is first asked for anything."""

    def __getattribute__(self, name):
        raise RuntimeError("no settings file")


settings = Settings()
'''

WITH_SETTINGS = '''\
from rules_kit import Folder

try:
    from unsettled import settings

    where = settings.FOLDER
except RuntimeError:
    where = "things/"


class Things(Folder):
    label = "Thing"
    prefix = where
'''


def test_a_manifest_can_import_an_object_that_fails_when_asked(
    tmp_path,
    rules_kit,
    monkeypatch,
):
    """`isinstance` asks an object for its class. In a bare repository the
    import succeeds, and the object stays bound in the module."""
    (tmp_path / "installed" / "unsettled.py").write_text(UNSETTLED)
    repo, _, head = graph_repo(tmp_path / "data", {"manifests/things.py": WITH_SETTINGS})
    bare = pygit2.clone_repository(repo.path, str(tmp_path / "bare.git"), bare=True)

    for each in (repo, bare):
        (things,) = manifests_of(each, head)

        assert things.qualname == "things.Things"

    sys.modules.pop("unsettled")


WITH_A_COPY = '''\
import copy

from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")


Parts = type("Parts", (NodeManifest,), {**copy.deepcopy(dict(vars(Things))), "label": "Part"})
'''


def test_a_copy_of_the_name_of_a_manifest_module_is_a_plain_string(tmp_path):
    """A class with a copy of the name is a manifest like any other. A log
    server that has no graphstage can read the name of a manifest's logger."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": WITH_A_COPY})
    things, parts = manifests_of(repo, head)
    name = type(things.manifest).__module__

    assert (label_of(things), label_of(parts)) == ("Thing", "Part")
    assert name == "graphstage_manifests.things"
    assert type(pickle.loads(pickle.dumps(name))) is str
    assert b"graphstage.loader" not in pickle.dumps(name)


WITH_A_READY_CLASS = '''\
{imports}
from rules_kit import Folder


class Tools(Folder):
    label = "Tool"
    prefix = "tools/"
'''


@pytest.mark.parametrize(
    "imports",
    [
        "from kits.ready import Things",
        "from kits import ready; Things = ready.Things",
        "import kits.ready; Things = kits.ready.Things",
        "import kits.ready as ready; Things = ready.Things",
    ],
)
def test_a_class_of_an_imported_module_is_no_manifest(
    tmp_path,
    rules_kit,
    imports,
):
    """A function of another package made `Things`, so only the import leads to
    the module that has it."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/tools.py": WITH_A_READY_CLASS.format(imports=imports)},
    )

    for _ in range(2):
        assert names(repo, head) == ["tools.Tools"]


FROM_A_NAMESAKE = '''\
from graphstage_manifests_kit import folder_by_type

Things = folder_by_type("Thing", "things/")
'''


def test_a_package_can_have_a_name_like_that_of_a_manifest_module(
    tmp_path,
    rules_kit,
):
    """Manifests run in modules of `graphstage_manifests`. The class names the
    module of the function as its own, and that has no `Thing`."""
    repo, _, head = graph_repo(tmp_path / "data", {"manifests/things.py": FROM_A_NAMESAKE})
    (things,) = manifests_of(repo, head)

    assert label_of(things) == "Thing"


THROUGH_IMPORTLIB = '''\
import importlib

kit = importlib.import_module("rules_kit")
Archive = kit.Archive
Boxes = kit.Archive.Box
Scans = kit.Scans
Things = kit.kept_folder("Thing", "things/")


class Parts(kit.Folder):
    label = "Part"
    prefix = "parts/"
'''


def test_the_first_compile_finds_the_manifests_that_later_ones_find(
    tmp_path,
    rules_kit,
):
    """The first compile imports the package and has it make `Things`. Later
    ones find the class there, and in a package that another manifest module
    imports. A plan loads the manifests of two commits, so a class that
    counted the first time only would look like a deleted one."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/things.py": THROUGH_IMPORTLIB,
            "manifests/tools.py": WITH_A_READY_CLASS.format(imports="from kits.ready import Things"),
        },
    )

    for _ in range(2):
        assert names(repo, head) == ["things.Things", "things.Parts", "tools.Tools"]


KEPT_BY_A_KIT = '''\
from graphstage import NodeManifest
from rules_kit import {keep}


@{keep}
class Things(NodeManifest):
    label = "{label}"

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "keep, refused",
    [
        ("first_of_its_name", "named Things without a module-level name"),
        ("first_extended", "Things extends a class that another compile"),
    ],
)
def test_a_class_from_the_module_of_an_earlier_compile_is_no_manifest(
    tmp_path,
    rules_kit,
    keep,
    refused,
):
    """The decorator gives the class of the first commit again, or a subclass
    of it, with the label that the second commit changes."""
    repo, first, second = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": KEPT_BY_A_KIT.format(keep=keep, label="New")},
        parent_files={"manifests/things.py": KEPT_BY_A_KIT.format(keep=keep, label="Old")},
    )
    (things,) = manifests_of(repo, first)

    assert label_of(things) == "Old"

    assert refused in refusal(repo, second)


ON_A_KEPT_BASE = '''\
from graphstage import NodeManifest
from rules_kit import extended, first_of_its_name


class Records(NodeManifest):
    label = "Record"

    def matches(self, ctx):
        return ctx.path.startswith("things/")


Things = extended(first_of_its_name(Records), "Thing")
'''


def test_a_new_class_on_the_base_of_an_earlier_compile_is_refused(
    tmp_path,
    rules_kit,
):
    """The package keeps the first `Records` and makes `Things` from it in
    each compile. Dropped without a word, the label would leave the graph."""
    repo, _, head = graph_repo(tmp_path / "data", {"manifests/things.py": ON_A_KEPT_BASE})

    assert names(repo, head) == ["things.Records", "things.Things"]

    assert "Things extends a class that another compile" in refusal(repo, head)


LEFT_BY_A_LOOP = '''\
from rules_kit import Folder


class {name}(Folder):
    label = "Thing"
    prefix = "things/"


for kind in sorted(Folder.__subclasses__(), key=lambda cls: cls.__name__):
    kind.ignore_fields = ("notes",)
'''


def test_a_class_of_an_earlier_compile_that_a_loop_leaves_behind_is_no_manifest(
    tmp_path,
    rules_kit,
):
    """Python lists the classes of both commits while a plan holds the first,
    and the loop ends on the one of the first commit."""
    repo, first, second = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": LEFT_BY_A_LOOP.format(name="Things")},
        parent_files={"manifests/things.py": LEFT_BY_A_LOOP.format(name="Zones")},
    )
    (held,) = manifests_of(repo, first)

    assert [held.qualname, *names(repo, second)] == ["things.Zones", "things.Things"]


FROM_ANOTHER_MANIFEST = '''\
from rules_kit import FIRST, extended

Parts = FIRST["Things"]
Tools = extended(Parts, "Tool")
'''


def test_a_class_of_another_manifest_module_is_no_manifest_of_this_one(
    tmp_path,
    rules_kit,
):
    """The package hands `Things` from one manifest module to the other, and
    makes a subclass of it there."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/things.py": KEPT_BY_A_KIT.format(keep="first_of_its_name", label="Thing"),
            "manifests/tools.py": FROM_ANOTHER_MANIFEST,
        },
    )

    assert names(repo, head) == ["things.Things", "tools.Tools"]


SHARES_A_FACTORY = '''\
import sys

from graphstage import NodeManifest

{register}


def folder(label, prefix):
    class Folder(NodeManifest):
        def matches(self, ctx):
            return ctx.path.startswith(prefix)

    Folder.label = label + "{suffix}"

    return Folder


def by_a_call(label, prefix):
    return type(label, (folder(label, prefix),), {{}})


Parts = folder("Part", "parts/")
'''
EACH_TIME = 'sys.modules["shared_rules"] = sys.modules[__name__]'
ONCE = 'sys.modules.setdefault("shared_rules", sys.modules[__name__])'

USES_THE_FACTORY = '''\
from graphstage import NodeManifest
from shared_rules import Parts as Spares
from shared_rules import by_a_call, folder


class Things(folder("Thing", "things/")):
    pass


Tools = type("Tools", (by_a_call("Tool", "tools/"),), {{}})
{more}'''

A_MANIFEST_OF_ITS_OWN = '''

class Boxes(NodeManifest):
    label = "Box"

    def matches(self, ctx):
        return ctx.path.startswith("boxes/")
'''


@pytest.fixture
def shared_rules():
    """The second name that a manifest module gives itself leaves
    `sys.modules` with the test."""
    yield

    for name in ("shared_rules", "shared.rules"):
        sys.modules.pop(name, None)


def test_a_subclass_of_what_an_earlier_manifest_module_makes_is_a_manifest(
    tmp_path,
    shared_rules,
):
    """`manifests/shared.py` gives itself a second name, and
    `manifests/things.py` imports its function under that name. `Spares` is
    a manifest of the other module. The second commit changes the function,
    and the classes follow."""
    repo, first, second = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix="2"),
            "manifests/things.py": USES_THE_FACTORY.format(more=""),
        },
        parent_files={
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": USES_THE_FACTORY.format(more=""),
        },
    )

    for ref, suffix in [(first, ""), (second, "2"), (first, "")]:
        assert labelled(repo, ref) == [
            ("shared.Parts", f"Part{suffix}"),
            ("things.Things", f"Thing{suffix}"),
            ("things.Tools", f"Tool{suffix}"),
        ]
        assert labels_at(repo, ref, "things/one.yaml") == {f"Thing{suffix}"}


@pytest.mark.parametrize("more", ["", A_MANIFEST_OF_ITS_OWN], ids=["alone", "beside a manifest"])
@pytest.mark.parametrize("made", ["folder", "by_a_call"])
def test_a_class_that_an_earlier_manifest_module_makes_is_not_bound_as_a_manifest(
    tmp_path,
    shared_rules,
    made,
    more,
):
    """The class belongs to the module that made it, where no name leads to
    it. Dropped without a word, its label would be missing from the graph."""
    lost = f'\nLost = {made}("Lost", "lost/")\n'
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": USES_THE_FACTORY.format(more=more + lost),
        },
    )

    for _ in range(2):
        assert refusal(repo, head) == (
            "manifests/things.py: Lost is a class that manifests/shared.py made, and no "
            "class of the commit extends it with its labels, its layout and its matches "
            "unchanged; to declare it here, subclass it (`class Lost(...): pass`), and "
            "`del Lost` removes a name that is not meant as a declaration"
        )


def test_what_an_earlier_manifest_module_makes_needs_no_name(
    tmp_path,
    shared_rules,
):
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": USES_THE_FACTORY.format(more='\nfolder("Lost", "lost/")\n'),
        },
    )

    assert names(repo, head) == ["shared.Parts", "things.Things", "things.Tools"]


def test_a_name_for_one_of_two_manifests_of_an_earlier_module_is_left_alone(
    tmp_path,
    shared_rules,
):
    """`Spares` is `Parts` of the earlier module, which has `Bolts` too."""
    shares = SHARES_A_FACTORY.format(register=EACH_TIME, suffix="")
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": shares + 'Bolts = folder("Bolt", "bolts/")\n',
            "manifests/things.py": USES_THE_FACTORY.format(more=""),
        },
    )

    assert names(repo, head) == ["shared.Parts", "shared.Bolts", "things.Things", "things.Tools"]


KEEPS_A_BASE_OF_A_BASE = '''\
KEPT = [folder("Bolt", "bolts/")]
Bolts = type("Bolts", (type("Between", (KEPT[0],), {}),), {})
'''
NAMES_THE_KEPT_CLASS = '''\
import shared_rules
from graphstage import NodeManifest

Folder = shared_rules.KEPT[0]
''' + A_MANIFEST_OF_ITS_OWN


def test_a_name_for_a_base_of_a_base_of_an_earlier_manifest_is_left_alone(
    tmp_path,
    shared_rules,
):
    """`Bolts` of the earlier module has the label and the `matches` of the
    class that the later module names, through a class between the two."""
    shares = SHARES_A_FACTORY.format(register=EACH_TIME, suffix="")
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": shares + KEEPS_A_BASE_OF_A_BASE,
            "manifests/things.py": NAMES_THE_KEPT_CLASS,
        },
    )

    assert labelled(repo, head) == [("shared.Parts", "Part"), ("shared.Bolts", "Bolt"), ("things.Boxes", "Box")]


@pytest.mark.parametrize("other", ["boxes", "sizes"], ids=["before both", "between the two"])
def test_the_module_that_made_a_class_is_found_among_several(
    tmp_path,
    shared_rules,
    other,
):
    """A manifest module runs before the one that shares its function, or
    between that one and the module that uses the function."""
    another = "from graphstage import NodeManifest\n" + A_MANIFEST_OF_ITS_OWN
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            f"manifests/{other}.py": another,
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": 'from shared_rules import folder\n\nLost = folder("L", "l/")\n',
        },
    )

    assert "Lost is a class that manifests/shared.py made" in refusal(repo, head)


SUBCLASSES_A_NAMED_BASE = '''\
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    ignore_fields = ("notes",)
'''
SUBCLASSES_IN_A_LOOP = '''\
from shared_rules import folder

for base in (folder("Thing", "things/"), folder("Tool", "tools/")):
    class Made(base):
        ignore_fields = ("notes",)

    globals()[base.label + "s"] = Made

del Made
'''
SUBCLASSES_WITH_RULES_OF_ITS_OWN = '''\
from graphstage import EdgeRule, FieldIdentity
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="part", type="HAS", target="shared")]
'''
SUBCLASSES_BEFORE_ANOTHER_MANIFEST = (
    "from graphstage import NodeManifest\n" + SUBCLASSES_A_NAMED_BASE + A_MANIFEST_OF_ITS_OWN
)


@pytest.mark.parametrize(
    "uses, manifests",
    [
        (SUBCLASSES_A_NAMED_BASE, {"things.Things": "Thing"}),
        (SUBCLASSES_IN_A_LOOP, {"things.Things": "Thing", "things.Tools": "Tool"}),
        (SUBCLASSES_WITH_RULES_OF_ITS_OWN, {"things.Things": "Thing"}),
        (SUBCLASSES_BEFORE_ANOTHER_MANIFEST, {"things.Things": "Thing", "things.Boxes": "Box"}),
    ],
    ids=[
        "a base with a name",
        "a loop variable",
        "an identity and edges of its own",
        "the first of two manifests",
    ],
)
def test_a_name_for_a_class_that_a_manifest_extends_is_left_alone(
    tmp_path,
    shared_rules,
    uses,
    manifests,
):
    """The module has a name for the class that the earlier module made, and
    a subclass of it with the same label and `matches`."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": uses,
        },
    )

    for _ in range(2):
        assert dict(labelled(repo, head)) == {"shared.Parts": "Part", **manifests}


EXTENDS_A_NAMED_BASE = '''\
import sys

from factory import folder

sys.modules["shared_rules"] = sys.modules[__name__]

Base = folder("Thing", "things/")


class Things(Base):
    pass
'''
IMPORTS_EVERY_NAME = '''\
from graphstage import NodeManifest
from shared_rules import *
''' + A_MANIFEST_OF_ITS_OWN
SUBCLASSES_THE_IMPORTED_BASE = '''\
from shared_rules import Base


class Special(Base):
    label = "Special"

    def matches(self, ctx):
        return ctx.path.startswith("things/special/")
'''


@pytest.fixture
def factory():
    """The second name of the module with the function leaves `sys.modules`
    with the test."""
    yield

    sys.modules.pop("factory", None)


@pytest.mark.parametrize(
    "imports, manifest, labels",
    [
        (IMPORTS_EVERY_NAME, ("d_tools.Boxes", "Box"), {"Thing"}),
        (SUBCLASSES_THE_IMPORTED_BASE, ("d_tools.Special", "Special"), {"Thing", "Special"}),
    ],
    ids=["a star import", "a subclass with another label"],
)
def test_a_name_for_a_class_that_a_manifest_of_an_earlier_module_extends_is_left_alone(
    tmp_path,
    shared_rules,
    factory,
    imports,
    manifest,
    labels,
):
    """`Things` of the second module extends `Base`, which the first
    module made, so the name `Base` in the last module drops no label."""
    registers = 'sys.modules["factory"] = sys.modules[__name__]'
    another = "from graphstage import NodeManifest\n" + A_MANIFEST_OF_ITS_OWN
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/a_factory.py": SHARES_A_FACTORY.format(register=registers, suffix=""),
            "manifests/b_shared.py": EXTENDS_A_NAMED_BASE,
            "manifests/c_boxes.py": another,
            "manifests/d_tools.py": imports,
        },
    )

    assert labelled(repo, head) == [
        ("a_factory.Parts", "Part"),
        ("b_shared.Things", "Thing"),
        ("c_boxes.Boxes", "Box"),
        manifest,
    ]
    assert labels_at(repo, head, "things/special/one.yaml") == labels


EXTENDED = '''
Base = folder("Thing", "things/")


class Things(Base):
    pass
'''
NOT_EXTENDED = '''
Lost = folder("Lost", "lost/")
'''


@pytest.mark.parametrize("names", [EXTENDED + NOT_EXTENDED, NOT_EXTENDED + EXTENDED])
def test_each_name_for_a_class_of_an_earlier_module_is_checked(
    tmp_path,
    shared_rules,
    names,
):
    """A manifest of the module extends one of the two classes."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": "from shared_rules import folder\n" + names,
        },
    )

    assert "Lost is a class that manifests/shared.py made" in refusal(repo, head)


NAMES_A_CLASS_AND_SUBCLASSES_IT = '''\
from shared_rules import folder

Things = folder("Thing", "things/")


class Special(Things):
{body}'''
A_LABEL_OF_ITS_OWN = '    label = "Special"\n'
A_MATCHES_OF_ITS_OWN = '''\
    def matches(self, ctx):
        return ctx.path.startswith("things/special/")
'''


@pytest.mark.parametrize(
    "body",
    [
        A_LABEL_OF_ITS_OWN,
        A_MATCHES_OF_ITS_OWN,
        A_LABEL_OF_ITS_OWN + "\n" + A_MATCHES_OF_ITS_OWN,
    ],
    ids=["a label of its own", "a matches of its own", "both"],
)
def test_a_name_for_a_class_that_only_a_subclass_with_other_rules_extends_is_refused(
    tmp_path,
    shared_rules,
    body,
):
    """`Special` alone would be a manifest of the module. The files under
    `things/` would lose the label `Thing`, or be no node where `Special`
    does not match them."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix=""),
            "manifests/things.py": NAMES_A_CLASS_AND_SUBCLASSES_IT.format(body=body),
        },
    )

    assert refusal(repo, head) == (
        "manifests/things.py: Things is a class that manifests/shared.py made, and no class "
        "of the commit extends it with its labels, its layout and its matches unchanged; to "
        "declare it here, subclass it (`class Things(...): pass`), and `del Things` removes a "
        "name that is not meant as a declaration"
    )


MAKES_WHAT_HAS_NO_MATCHES = '''\
import sys

from graphstage import EdgeRule, Folder, GraphRules, NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


def refuges(field):
    class Refuges(NodeManifest):
        labels = ("Place", "Refuge")
        layout = Folder("refuge.yaml")
        edges = [EdgeRule(field, field.upper())]

    return Refuges


def graph(policy):
    class Graph(GraphRules):
        foreign_relationships = policy

    return Graph


Near = refuges("near")
'''
EXTENDS = "\n\nclass Regions(Lost):\n    "


@pytest.mark.parametrize("more", ["", EXTENDS + 'labels = ("Place",)\n'])
def test_a_class_that_only_looks_like_what_a_name_leads_to_does_not_stand_for_it(
    tmp_path,
    shared_rules,
    more,
):
    """`shared.Near` has the labels, the layout and the `matches` of `Lost`,
    and other rules."""
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/graph.py": GRAPH,
            "manifests/shared.py": MAKES_WHAT_HAS_NO_MATCHES,
            "manifests/things.py": (
                f'from shared_rules import refuges\n\nLost = refuges("region")\n{more}'
            ),
        },
    )

    assert "Lost is a class that manifests/shared.py made" in refusal(repo, head)


def test_a_subclass_with_the_same_labels_and_layout_stands_for_its_base(
    tmp_path,
    shared_rules,
):
    uses = f'from shared_rules import refuges\n\nLost = refuges("region")\n{EXTENDS}pass\n'
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/graph.py": GRAPH,
            "manifests/shared.py": MAKES_WHAT_HAS_NO_MATCHES,
            "manifests/things.py": uses,
        },
    )

    assert names(repo, head) == ["shared.Near", "things.Regions"]


def test_graph_rules_that_a_shared_function_makes_are_declared_by_a_subclass(
    tmp_path,
    shared_rules,
):
    makes = 'from shared_rules import graph\n\nLost = graph("detach")\n'
    shared = {"manifests/shared.py": MAKES_WHAT_HAS_NO_MATCHES}
    repo, bare, extended = mini_repo(
        tmp_path,
        shared | {"manifests/whole.py": f"{makes}{EXTENDS}pass\n"},
        parent_files=shared | {"manifests/whole.py": makes},
    )

    assert "Lost is a class that manifests/shared.py made" in refusal(repo, bare)
    assert load_rules(TreeView(repo, extended)).foreign_relationships == "detach"


REPLACES_THE_LABEL = '''\
from shared_rules import folder

Base = folder("Thing", "things/")


class Tools(Base):
    label = "Tool"
'''
WIDENS_MATCHES = '''\
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    def matches(self, ctx):
        return super().matches(ctx) or ctx.path.startswith("stuff/")
'''


@pytest.mark.parametrize(
    "uses, manifest, labels",
    [
        (REPLACES_THE_LABEL, "things.Tools", {"Tool"}),
        (WIDENS_MATCHES, "things.Things", {"Thing"}),
    ],
    ids=["a label that is replaced", "a matches that is widened"],
)
def test_a_base_that_a_subclass_changes_on_purpose_is_refused_until_its_name_is_deleted(
    tmp_path,
    shared_rules,
    uses,
    manifest,
    labels,
):
    """The module reads like one whose author meant `Base` as a manifest too,
    so the loader asks for `del Base`."""
    rest = {"manifests/shared.py": SHARES_A_FACTORY.format(register=EACH_TIME, suffix="")}
    repo, undecided, decided = graph_repo(
        tmp_path / "data",
        rest | {"manifests/things.py": uses + "\n\ndel Base\n"},
        parent_files=rest | {"manifests/things.py": uses},
    )

    assert "Base is a class that manifests/shared.py made" in refusal(repo, undecided)

    assert names(repo, decided) == ["shared.Parts", manifest]
    assert labels_at(repo, decided, "things/one.yaml") == labels


SHARES_A_FACTORY_WITH_A_PREFIX = '''\
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


def under(name, folder):
    class Under(NodeManifest):
        label = name
        prefix = folder

        def matches(self, ctx):
            return ctx.path.startswith(self.prefix)

    return Under


Parts = under("Part", "parts/")
'''
MOVES_THE_PREFIX = '''\
from shared_rules import under

Base = under("Thing", "things/")


class Things(Base):
    prefix = "stuff/"
'''


def test_a_subclass_that_changes_what_the_inherited_matches_reads_stands_for_its_base(
    tmp_path,
    shared_rules,
):
    """The loader compares what the two classes declare and runs neither, so
    it takes `Things` for a manifest of the files that `Base` matches."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY_WITH_A_PREFIX,
            "manifests/things.py": MOVES_THE_PREFIX,
        },
    )

    assert labels_at(repo, head, "stuff/two.yaml") == {"Thing"}
    assert labels_at(repo, head, "things/one.yaml") == set()


SHARES_A_GUARDED_FACTORY = '''\
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


def folder(label, prefix):
    class Folder(NodeManifest):
        def __init__(self):
            if type(self) is Folder:
                raise TypeError("subclass Folder to make a manifest of it")

        def matches(self, ctx):
            return ctx.path.startswith(prefix)

    Folder.label = label

    return Folder


class Parts(folder("Part", "parts/")):
    pass
'''
SUBCLASSES_A_GUARDED_BASE = '''\
from shared_rules import folder

Base = folder("Thing", "things/")


class Things(Base):
    pass
'''


def test_a_name_for_a_base_that_refuses_to_be_made_itself_is_left_alone(
    tmp_path,
    shared_rules,
):
    """`Base` raises when it is made, so its label comes from its body.
    `Things` extends it with that label and its `matches`."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_GUARDED_FACTORY,
            "manifests/things.py": SUBCLASSES_A_GUARDED_BASE,
        },
    )

    assert labels_at(repo, head, "things/one.yaml") == {"Thing"}


SHARES_A_BASE = '''\
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


class Folder(NodeManifest):
    def matches(self, ctx):
        return ctx.path.startswith(self.label.lower() + "s/")


class Parts(Folder):
    label = "Part"


KEPT = [Folder]
del Folder
'''
NAMES_THE_BASE = '''\
import shared_rules

Folder = shared_rules.KEPT[0]


class Things(Folder):
    label = "Thing"


class Tools(Folder):
    label = "Tool"
'''


def test_a_base_of_a_manifest_of_another_module_is_no_manifest_of_this_one(
    tmp_path,
    shared_rules,
):
    """`Folder` is a base of `shared.Parts` and has no name in its own
    module. The name that the later module gives it makes no manifest."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/shared.py": SHARES_A_BASE, "manifests/things.py": NAMES_THE_BASE},
    )

    assert names(repo, head) == ["shared.Parts", "things.Things", "things.Tools"]


MAKES_A_BASE = '''\
import sys

from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]


def in_folder():
    class InFolder(NodeManifest):
        def matches(self, ctx):
            return ctx.path.startswith(self.label.lower() + "s/")

    return InFolder


def labelled(label):
    class Labelled(NodeManifest):
        def __init__(self):
            self.label = label

        def matches(self, ctx):
            return ctx.path.startswith(label.lower() + "s/")

    return Labelled


def raising(label):
    class Raising(NodeManifest):
        def __init__(self):
            raise ValueError(label)

    Raising.label = label

    return Raising


class Parts(in_folder()):
    label = "Part"
'''
NAMES_WHAT_IT_MAKES = '''\
from graphstage import NodeManifest
from shared_rules import in_folder

Folder = in_folder()
{subclasses}'''
SETS_THE_LABELS = '''

class Things(Folder):
    label = "Thing"


class Tools(Folder):
    label = "Tool"
'''


@pytest.mark.parametrize(
    "subclasses, manifests",
    [
        (SETS_THE_LABELS, {"things.Things": "Thing", "things.Tools": "Tool"}),
        (A_MANIFEST_OF_ITS_OWN, {"things.Boxes": "Box"}),
    ],
    ids=["a base of two manifests", "a base of none"],
)
def test_a_name_for_a_class_without_a_label_is_left_alone(
    tmp_path,
    shared_rules,
    subclasses,
    manifests,
):
    """`in_folder` of the earlier module makes `Folder`, which has no label
    and so puts none on a node."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": MAKES_A_BASE,
            "manifests/things.py": NAMES_WHAT_IT_MAKES.format(subclasses=subclasses),
        },
    )

    for _ in range(2):
        assert dict(labelled(repo, head)) == {"shared.Parts": "Part", **manifests}


@pytest.mark.parametrize("made", ["labelled", "raising"])
def test_a_name_for_a_class_whose_label_is_not_in_its_body_is_refused(
    tmp_path,
    shared_rules,
    made,
):
    """`labelled` of the earlier module makes a class that sets the label in
    `__init__`, as a manifest can, and `raising` one with a label whose
    `__init__` fails."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": MAKES_A_BASE,
            "manifests/things.py": f'from shared_rules import {made}\n\nLost = {made}("Lost")\n',
        },
    )

    assert "Lost is a class that manifests/shared.py made" in refusal(repo, head)


def test_a_second_compile_under_a_name_set_by_default_runs_its_own_code(
    tmp_path,
    shared_rules,
):
    """The name that `setdefault` wrote in the first compile is gone when the
    second one starts, so the function there makes the base of `Things` in
    the module that has `Parts`."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": SHARES_A_FACTORY.format(register=ONCE, suffix=""),
            "manifests/things.py": USES_THE_FACTORY.format(more=""),
        },
    )

    for _ in range(2):
        parts, things, tools = manifests_of(repo, head)
        made_in = type(things.manifest).__mro__[1].__module__

        assert (parts.qualname, things.qualname, tools.qualname) == (
            "shared.Parts",
            "things.Things",
            "things.Tools",
        )
        assert made_in is type(parts.manifest).__module__


# --- a second name serves one compile -----------------------------------------

IN_A_PROCESS_OF_ITS_OWN = '''\
import json
import sys

import pygit2

from tests.test_manifest_loading import outcome

print(json.dumps(outcome(pygit2.Repository(sys.argv[1]), sys.argv[2])))
'''
USES = USES_THE_FACTORY.format(more="")
ONE_THING = {"manifests/things.py": USES}
NO_SHARED_RULES = "manifests/things.py: ModuleNotFoundError: No module named 'shared_rules'"


def shares(register: str, suffix: str = "") -> str:
    """manifests/shared.py, with the statement that gives it a second name."""
    return SHARES_A_FACTORY.format(register=register, suffix=suffix)


def outcome(repo, ref) -> dict[str, str] | str:
    """What a commit declares, by the names of its manifests, or its error."""
    try:
        return dict(labelled(repo, ref))
    except RulesError as failed:
        (error,) = failed.errors

        return f"{error.subject}: {error.detail}"


def in_a_process_of_its_own(repo, ref) -> dict[str, str] | str:
    """The outcome in a new process."""
    done = subprocess.run(
        [sys.executable, "-c", IN_A_PROCESS_OF_ITS_OWN, repo.path, str(ref)],
        capture_output=True,
        text=True,
        cwd=IMPORT_ROOT,
    )

    assert done.returncode == 0, done.stderr

    return json.loads(done.stdout)


def after_another(repo, old, new) -> dict[str, str] | str:
    """The outcome in a process that has loaded another commit, as when it
    makes a plan between the two."""
    outcome(repo, old)

    return outcome(repo, new)


@pytest.mark.parametrize(
    "before, after, found",
    [
        (
            {"manifests/shared.py": shares(EACH_TIME)},
            {"manifests/shared.py": shares("", "2")},
            NO_SHARED_RULES,
        ),
        (
            {"manifests/shared.py": shares(EACH_TIME)},
            {"manifests/z_shared.py": shares(EACH_TIME, "2")},
            NO_SHARED_RULES,
        ),
        (
            {"manifests/shared.py": shares(ONCE)},
            {"manifests/shared.py": shares(ONCE, "2")},
            {"shared.Parts": "Part2", "things.Things": "Thing2", "things.Tools": "Tool2"},
        ),
    ],
    ids=[
        "the target sets no name",
        "the target sets the name after the import",
        "the target changes the code under a name set by default",
    ],
)
def test_a_second_commit_loads_as_it_does_in_a_process_of_its_own(
    tmp_path,
    shared_rules,
    before,
    after,
    found,
):
    """A plan loads its starting commit and then its target commit in one
    process. A second name of the first would lead the second to its code."""
    repo, old, new = graph_repo(
        tmp_path / "data",
        after | ONE_THING,
        parent_files=before | ONE_THING,
    )

    assert after_another(repo, old, new) == found
    assert in_a_process_of_its_own(repo, new) == found


@pytest.mark.parametrize(
    "register, imports",
    [
        ('sys.modules.setdefault("shared.rules", sys.modules[__name__])', "from shared.rules import folder"),
        (ONCE, "from shared_rules import *"),
        (ONCE, 'import importlib\n\nfolder = importlib.import_module("shared_rules").folder'),
    ],
    ids=["a name with a dot", "a star import", "importlib"],
)
def test_a_second_name_serves_one_compile_however_it_is_written_and_read(
    tmp_path,
    shared_rules,
    register,
    imports,
):
    """The target commit changes the function under a name that the starting
    commit set by default."""
    uses = imports + '\n\n\nclass Things(folder("Thing", "things/")):\n    pass\n'
    rest = {"manifests/things.py": uses}
    repo, old, new = graph_repo(
        tmp_path / "data",
        rest | {"manifests/shared.py": shares(register, "2")},
        parent_files=rest | {"manifests/shared.py": shares(register)},
    )
    found = {"shared.Parts": "Part2", "things.Things": "Thing2"}

    assert after_another(repo, old, new) == found
    assert in_a_process_of_its_own(repo, new) == found
    assert "shared.rules" not in sys.modules


@pytest.mark.parametrize("register", [EACH_TIME, ONCE], ids=["assigned", "set by default"])
def test_a_second_name_is_gone_after_a_load_that_fails(
    tmp_path,
    shared_rules,
    register,
):
    """The module after the one with the name raises."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": shares(register),
            "manifests/things.py": USES + '\nraise RuntimeError("stop")\n',
        },
    )

    assert "RuntimeError: stop" in refusal(repo, head)

    assert "shared_rules" not in sys.modules


REGISTERS_MORE = '''
import types

import meeting

meeting.module = sys.modules[__name__]
sys.modules["shared_values"] = types.SimpleNamespace(prefix="things/")
sys.modules["shared_module"] = types.ModuleType("shared_module")
'''


def test_a_load_removes_the_second_names_of_its_own_modules_and_no_other(
    tmp_path,
    monkeypatch,
    shared_rules,
):
    """A name stays when it leads to an object or a module that a manifest
    made, or to the manifest module of another load."""
    meeting = types.ModuleType("meeting")

    for name in ("meeting", "shared_values", "shared_module", "of_another_load"):
        monkeypatch.setitem(sys.modules, name, meeting)

    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/shared.py": shares(EACH_TIME) + REGISTERS_MORE, "manifests/things.py": USES},
    )
    manifests_of(repo, head)
    earlier = meeting.module
    sys.modules["of_another_load"] = earlier
    manifests_of(repo, head)

    assert "shared_rules" not in sys.modules
    assert sys.modules["of_another_load"] is earlier
    assert sys.modules["shared_values"].prefix == "things/"
    assert sys.modules["shared_module"].__name__ == "shared_module"


BRITTLE = '''\
FIRST = 1

import no_such_dependency

SECOND = 2
'''


def test_a_load_leaves_lazily_imported_modules_unloaded(tmp_path, monkeypatch):
    """`importlib.util.LazyLoader` runs a module when it is first asked for an
    attribute. The import of `brittle` fails, and the program that uses it
    first has to see that error."""
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / "sound.py").write_text("VALUE = 1\n")
    (installed / "brittle.py").write_text(BRITTLE)
    monkeypatch.syspath_prepend(str(installed))
    modules = []

    for name in ("sound", "brittle"):
        spec = importlib.util.find_spec(name)
        spec.loader = importlib.util.LazyLoader(spec.loader)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        modules.append(module)

    sound, brittle = modules
    lazy = type(sound)
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": THINGS.format(label="Thing", edge_type="NEAR")},
    )
    manifests_of(repo, head)

    assert lazy is not types.ModuleType
    assert type(sound) is type(brittle) is lazy

    with pytest.raises(ModuleNotFoundError, match="no_such_dependency"):
        brittle.SECOND


IMPORTS_IN_MATCHES = '''\
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        from shared_rules import folder

        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "register, name",
    [
        (EACH_TIME, "shared_rules"),
        ('sys.modules["shared.rules"] = sys.modules[__name__]', "shared.rules"),
    ],
    ids=["a plain name", "a name with a dot"],
)
def test_an_import_of_a_second_name_inside_matches_fails_in_every_process(
    tmp_path,
    shared_rules,
    register,
    name,
):
    """`matches` runs when the manifests have loaded and the name is gone,
    whatever commit was loaded before. For a name with a dot, Python looks for
    the package first, and its own error would name `shared`."""
    shared = {"manifests/shared.py": shares(register)}
    repo, old, new = graph_repo(
        tmp_path / "data",
        shared | {"manifests/things.py": IMPORTS_IN_MATCHES.replace("shared_rules", name)},
        parent_files=shared | {"manifests/things.py": USES.replace("shared_rules", name)},
    )
    outcome(repo, old)
    _, things = manifests_of(repo, new)

    with pytest.raises(ImportError) as refused:
        things.manifest.matches(Record("things/one.yaml"))

    assert str(refused.value) == (
        f"{name!r} is a second name of manifests/shared.py, and it lasts until the manifests "
        "of the commit have loaded; import it at the top of the manifest module"
    )


MEETS = '''
import meeting

meeting.both_have_the_name.wait(timeout=10)
'''
NOT_SHARED = (
    "ImportError: 'shared_rules' leads to manifests/shared.py as another compile ran it, with "
    "the rules of that commit; a second name serves one compile, so compile commits whose "
    "manifests share code one at a time",
    "ModuleNotFoundError: No module named 'shared_rules'",
)
BUILT_FOR_ANOTHER_COMPILE = (
    "RuntimeError: a function of manifests/shared.py from another compile built the "
    "class folder.<locals>.Folder in this one, with the rules of that commit; manifest "
    "modules share code under a second name, which an `import` statement reads"
)
READS_ANOTHER_WAY = '''\
import importlib
import sys

folder = {module}.folder


class Things(folder("Thing", "things/")):
    pass
'''
READS_THE_TABLE = READS_ANOTHER_WAY.format(module='sys.modules["shared_rules"]')
READS_WITH_IMPORTLIB = READS_ANOTHER_WAY.format(module='importlib.import_module("shared_rules")')


@pytest.fixture
def switching_often():
    """Python switches threads every few instructions, so two compiles that
    run at once take turns at many points."""
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    yield

    sys.setswitchinterval(interval)


@pytest.mark.parametrize(
    "register, uses",
    [(EACH_TIME, USES), (ONCE, USES), (EACH_TIME, READS_THE_TABLE)],
    ids=["assigned", "set by default", "read from sys.modules"],
)
@pytest.mark.parametrize(
    "in_step, rounds",
    [(MEETS, 25), ("", 150)],
    ids=["both set the name before either reads it", "at any point"],
)
def test_threads_that_share_code_under_one_name_get_their_own_commit_or_an_error(
    tmp_path,
    monkeypatch,
    shared_rules,
    switching_often,
    register,
    uses,
    in_step,
    rounds,
):
    """Two threads load two commits at once, and `sys.modules` has one module
    under the name. The `import` statement refuses the module of the other
    load, and its function builds no manifest class for a module that reached
    it another way."""
    rest = {"manifests/things.py": uses}
    repo, first, second = graph_repo(
        tmp_path / "data",
        rest | {"manifests/shared.py": shares(register + in_step, "2")},
        parent_files=rest | {"manifests/shared.py": shares(register + in_step)},
    )
    own = {first: "Thing", second: "Thing2"}
    meeting = types.ModuleType("meeting")
    monkeypatch.setitem(sys.modules, "meeting", meeting)

    def loaded(ref) -> str:
        try:
            return dict(labelled(pygit2.Repository(repo.path), ref))["things.Things"]
        except RulesError as failed:
            (error,) = failed.errors

            return error.code

    with ThreadPoolExecutor(2) as threads:
        for _ in range(rounds):
            meeting.both_have_the_name = threading.Barrier(2)
            found = dict(zip(own, threads.map(loaded, own)))
            refused = [
                ref
                for ref in own
                if found[ref] == "MANIFEST_LOAD_ERROR"
            ]
            of_its_own_commit = [
                ref
                for ref in own
                if found[ref] == own[ref]
            ]

            assert len(refused) + len(of_its_own_commit) == 2, found
            assert len(refused) == 1 or not in_step, found

    assert "shared_rules" not in sys.modules


@pytest.mark.parametrize(
    "uses, detail",
    [(READS_THE_TABLE, BUILT_FOR_ANOTHER_COMPILE), (READS_WITH_IMPORTLIB, NOT_SHARED[0])],
    ids=["from sys.modules", "with importlib"],
)
def test_a_class_refused_in_one_compile_is_no_problem_of_the_other(
    tmp_path,
    monkeypatch,
    shared_rules,
    uses,
    detail,
):
    """A second compile begins while `shared.py` of the first runs, and calls
    its function. The class that it asks for is none that the first left
    without a name."""
    meeting = types.ModuleType("meeting")
    monkeypatch.setitem(sys.modules, "meeting", meeting)
    waits = "\nimport meeting\n\nmeeting.hook()\n"
    repo, first, second = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": uses},
        parent_files={"manifests/shared.py": shares(EACH_TIME) + waits},
    )
    refused = []
    meeting.hook = lambda: refused.append(refusal(repo, second))

    assert dict(labelled(repo, first)) == {"shared.Parts": "Part"}
    assert refused == [f"manifests/things.py: {detail}"]


SHARES_A_PREFIX = '''\
import sys

import meeting
from graphstage import NodeManifest

sys.modules["shared_rules"] = sys.modules[__name__]
PREFIX = "{prefix}"
meeting.hook()


class Parts(NodeManifest):
    label = "Part"

    def matches(self, ctx):
        return ctx.path.startswith("parts/")
'''
USES_THE_PREFIX = '''\
from graphstage import NodeManifest
from shared_rules import PREFIX


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith(PREFIX)
'''


def test_an_import_of_a_value_from_the_module_of_another_compile_is_refused(
    tmp_path,
    monkeypatch,
    shared_rules,
):
    """In the second compile, the hook puts the shared module of the first
    back under the name before `things.py` imports the prefix. No class is
    built from that module, so only the import can be refused."""
    meeting = types.ModuleType("meeting")
    monkeypatch.setitem(sys.modules, "meeting", meeting)
    files = {"manifests/things.py": USES_THE_PREFIX}
    repo, first, second = graph_repo(
        tmp_path / "data",
        files | {"manifests/shared.py": SHARES_A_PREFIX.format(prefix="stuff/")},
        parent_files=files | {"manifests/shared.py": SHARES_A_PREFIX.format(prefix="things/")},
    )
    meeting.hook = lambda: setattr(meeting, "first", sys.modules["shared_rules"])

    assert labels_at(repo, first, "things/one.yaml") == {"Thing"}

    meeting.hook = lambda: sys.modules.__setitem__("shared_rules", meeting.first)

    assert refusal(repo, second) == f"manifests/things.py: {NOT_SHARED[0]}"


# --- a class of a manifest module of another compile ---------------------------

LOST = '\nLost = folder("Lost", "lost/")\n'
NOT_STOOD_FOR = "Lost is a class that manifests/shared.py made, and no class of the commit extends it"


def test_a_name_for_what_a_shared_function_makes_is_refused_in_every_compile(
    tmp_path,
    shared_rules,
):
    """`setdefault` writes the name in each compile anew, so the class belongs
    to a module of the compile that makes it."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/shared.py": shares(ONCE), "manifests/things.py": USES + LOST},
    )

    for _ in range(3):
        assert NOT_STOOD_FOR in refusal(repo, head)


def test_a_name_for_what_a_shared_function_makes_is_refused_in_every_thread(
    tmp_path,
    monkeypatch,
    shared_rules,
):
    """Two threads compile one commit at once. In the thread that finds the
    module of the other under the name, the import is refused."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/shared.py": shares(EACH_TIME + MEETS), "manifests/things.py": USES + LOST},
    )
    meeting = types.ModuleType("meeting")
    monkeypatch.setitem(sys.modules, "meeting", meeting)

    def refused(path: str) -> str:
        try:
            manifests_of(pygit2.Repository(path), head)
        except RulesError as failed:
            (error,) = failed.errors

            return error.detail

        return "loaded"

    with ThreadPoolExecutor(2) as threads:
        for _ in range(25):
            meeting.both_have_the_name = threading.Barrier(2)
            found = list(threads.map(refused, [repo.path] * 2))
            for_the_name = [
                detail
                for detail in found
                if detail.startswith(NOT_STOOD_FOR)
            ]
            for_the_import = [
                detail
                for detail in found
                if detail in NOT_SHARED
            ]

            assert (len(for_the_name), len(for_the_import)) == (1, 1), found


@pytest.fixture
def kept_function(rules_kit):
    """The function that a manifest module leaves in the builtins is gone
    after the test, and so is the package that it leaves one in."""
    yield

    vars(builtins).pop("shared_folder", None)


IN_A_PACKAGE = (
    '\nimport rules_kit\n\nvars(rules_kit).setdefault("shared_folder", folder)\n',
    "from rules_kit import shared_folder\n",
)
IN_THE_BUILTINS = ('\nimport builtins\n\nvars(builtins).setdefault("shared_folder", folder)\n', "")
UNDER_A_NAME = (
    "\nimport types\n\n"
    'sys.modules.setdefault("shared_rules", types.SimpleNamespace(shared_folder=folder))\n',
    "from shared_rules import shared_folder\n",
)


@pytest.mark.parametrize(
    "keeps, reads",
    [IN_A_PACKAGE, IN_THE_BUILTINS, UNDER_A_NAME],
    ids=["in a package", "in the builtins", "in an object under a name"],
)
def test_a_function_kept_from_another_compile_builds_no_manifest_class(
    tmp_path,
    kept_function,
    keeps,
    reads,
):
    """The first compile leaves its function where the second one finds it.
    The function would give `Things` the label of the first commit."""
    uses = reads + '\n\nclass Things(shared_folder("Thing", "things/")):\n    pass\n'
    repo, first, second = graph_repo(
        tmp_path / "data",
        {"manifests/shared.py": shares("", "2") + keeps, "manifests/things.py": uses},
        parent_files={"manifests/shared.py": shares("") + keeps, "manifests/things.py": uses},
    )

    assert dict(labelled(repo, first))["things.Things"] == "Thing"

    assert refusal(repo, second) == f"manifests/things.py: {BUILT_FOR_ANOTHER_COMPILE}"


def test_a_name_for_what_a_kept_function_makes_is_refused_in_every_compile(
    tmp_path,
    kept_function,
):
    """In the second compile the class belongs to no module of the commit."""
    keeps, reads = IN_A_PACKAGE
    uses = reads + "from graphstage import NodeManifest\n" + A_MANIFEST_OF_ITS_OWN
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": shares("") + keeps,
            "manifests/things.py": uses + '\nLost = shared_folder("Lost", "lost/")\n',
        },
    )

    for detail in (NOT_STOOD_FOR, "a function of manifests/shared.py from another compile"):
        assert detail in refusal(repo, head)


KEEPS_ITS_CLASS = '''\
import rules_kit
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")


rules_kit.FIRST.setdefault("Things", Things)
'''
EXTENDS_THE_KEPT_CLASS = '''\
from rules_kit import FIRST, extended

Tools = extended(FIRST["Things"], "Tool")
'''


def test_a_new_class_on_a_class_that_another_module_built_in_an_earlier_compile_is_refused(
    tmp_path,
    rules_kit,
):
    """The package keeps `Things` of the first compile, and makes `Tools`
    from it in each. In the second compile `Tools` would be a manifest with
    the `matches` of the first."""
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": KEEPS_ITS_CLASS, "manifests/tools.py": EXTENDS_THE_KEPT_CLASS},
    )

    assert names(repo, head) == ["things.Things", "tools.Tools"]

    assert refusal(repo, head) == (
        "manifests/tools.py: Tools extends a class that another compile of manifests/things.py "
        "built, and holds the rules of that commit; a package may keep no class of "
        "a manifest module between compiles, and a loop that leaves the name belongs inside a function"
    )


ON_ITS_OWN_KEPT_CLASS = '''\
from graphstage import NodeManifest
from rules_kit import first_of_its_name


class Records(NodeManifest):
    label = "Record"

    def matches(self, ctx):
        return ctx.path.startswith("things/")


class Things(first_of_its_name(Records)):
    label = "Thing"
'''
ON_THE_KEPT_CLASS = '''\
from rules_kit import FIRST


class Tools(FIRST["Things"]):
    label = "Tool"
'''


@pytest.mark.parametrize(
    "files, manifests, refused",
    [
        (
            {"manifests/things.py": ON_ITS_OWN_KEPT_CLASS},
            ["things.Records", "things.Things"],
            "manifests/things.py: Things extends a class that another compile of this module",
        ),
        (
            {"manifests/things.py": KEEPS_ITS_CLASS, "manifests/tools.py": ON_THE_KEPT_CLASS},
            ["things.Things", "tools.Tools"],
            "manifests/tools.py: Tools extends a class that another compile of manifests/things.py",
        ),
    ],
    ids=["of the same module", "of another module"],
)
def test_a_class_statement_on_a_class_of_an_earlier_compile_is_refused(
    tmp_path,
    rules_kit,
    files,
    manifests,
    refused,
):
    """The package keeps a class of the first compile, and a `class`
    statement of the second one extends it. The new class would be a manifest
    with the `matches` of the first compile."""
    repo, _, head = graph_repo(tmp_path / "data", files)

    assert names(repo, head) == manifests

    assert refused in refusal(repo, head)


KEEPS_A_CALL = '''
import rules_kit


def named(label):
    return type(label, (NodeManifest,), {"label": label})


vars(rules_kit).setdefault("named", named)
'''


def test_a_name_for_what_a_call_of_another_compile_makes_is_refused(
    tmp_path,
    rules_kit,
):
    """`named` of the first compile makes `Lost` in the second one too, with
    no `class` statement."""
    uses = "from graphstage import NodeManifest\nfrom rules_kit import named\n"
    repo, _, head = graph_repo(
        tmp_path / "data",
        {
            "manifests/shared.py": shares("") + KEEPS_A_CALL,
            "manifests/things.py": uses + A_MANIFEST_OF_ITS_OWN + '\nLost = named("Lost")\n',
        },
    )

    assert NOT_STOOD_FOR in refusal(repo, head)

    assert refusal(repo, head) == (
        "manifests/things.py: Lost is a class that another compile of manifests/shared.py "
        "made, and holds the rules of that commit; a package may keep no class of "
        "a manifest module between compiles, and a loop that leaves the name belongs inside a function"
    )


KEEPS_WHAT_A_CALL_MADE = '''\
from graphstage import NodeManifest
from rules_kit import Folder, first_of_its_name

LABEL = "{label}"


def under_things(self, ctx):
    return ctx.path.startswith("things/")


Things = first_of_its_name(type("Things", {made_from}))
'''


@pytest.mark.parametrize(
    "made_from",
    [
        '(NodeManifest,), {"label": LABEL, "matches": under_things}',
        (
            '(NodeManifest,), {"label": LABEL, '
            '"matches": staticmethod(lambda ctx: ctx.path.startswith("things/"))}'
        ),
        '(Folder,), {"label": property(lambda self: LABEL), "prefix": "things/"}',
    ],
    ids=["a method", "a static method", "a property"],
)
def test_a_class_that_a_call_of_the_module_made_in_another_compile_is_refused(
    tmp_path,
    rules_kit,
    made_from,
):
    """The package keeps the class that `type` made in the first compile, and
    hands it back in the second, whose own call labels the class New. The
    class holds a function of the first commit, which gives the label Old."""

    def things(label: str) -> dict[str, str]:
        return {"manifests/things.py": KEEPS_WHAT_A_CALL_MADE.format(label=label, made_from=made_from)}

    repo, first, second = graph_repo(tmp_path / "data", things("New"), parent_files=things("Old"))
    (kept,) = manifests_of(repo, first)

    assert label_of(kept) == "Old"

    assert refusal(repo, second) == (
        "manifests/things.py: Things is a class that another compile of manifests/things.py "
        "made, and holds the rules of that commit; a package may keep no class of "
        "a manifest module between compiles, and a loop that leaves the name belongs inside a function"
    )


MADE_BY_A_CALL = '''\
import dataclasses

from graphstage import NodeManifest


class Sealed(type):
    def __setattr__(cls, name, value):
        raise AttributeError("sealed")


class Boxes(NodeManifest, metaclass=Sealed):
    label = "Box"

    def matches(self, ctx):
        return ctx.path.startswith("boxes/")


class Folder(NodeManifest):
    def __init_subclass__(cls):
        cls.label = cls.__name__.rstrip("s")

    def matches(self, ctx):
        return ctx.path.startswith(type(self).__name__.lower() + "/")


Things = type("Things", (Folder,), {})
Parts = dataclasses.make_dataclass("Parts", [], bases=(Folder,))

# The code that makes this one is in no module, so the class names none.
nowhere = {"NodeManifest": NodeManifest}
exec(
    'Tools = type("Tools", (NodeManifest,), {"label": "Tool", "matches": lambda self, ctx: False})',
    nowhere,
)
Tools = nowhere["Tools"]
del Folder
'''


def test_a_class_is_a_manifest_however_it_is_made(tmp_path):
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": MADE_BY_A_CALL})

    assert labelled(repo, head) == [
        ("things.Boxes", "Box"),
        ("things.Things", "Thing"),
        ("things.Parts", "Part"),
        ("things.Tools", "Tool"),
    ]


MUTE = '''\
class Mute(Exception):
    def __str__(self):
        raise RuntimeError


raise Mute
'''


@pytest.mark.parametrize(
    "source, detail",
    [
        ("import sys\n\nsys.exit(3)\n", "SystemExit: 3"),
        ("exit()\n", "SystemExit: None"),
        ("raise GeneratorExit\n", "GeneratorExit"),
        (MUTE, "Mute"),
    ],
    ids=["sys.exit(3)", "exit()", "GeneratorExit", "an exception with no text"],
)
def test_a_manifest_module_that_ends_the_process_is_a_load_error(
    tmp_path,
    source,
    detail,
):
    """`sys.exit()` in a manifest would otherwise end the program that
    compiles, with status 0 for a bare `exit()`."""
    error = load_error(tmp_path, source)

    assert error.detail == detail


ODD_VALUES = '''\
from graphstage import EdgeRule, NodeManifest

RULE = EdgeRule(field="near", type="NEAR", target="things")


class Things(NodeManifest):
{body}

    def matches(self, ctx):
        return True
'''


@pytest.mark.parametrize(
    "body, detail",
    [
        ("    label = object()", "got <object object>"),
        ('    label = "Thing"\n    edges = (rule for rule in [RULE])', "got <generator object Things.<genexpr>>"),
        ('    label = "Thing"\n    parent_required = [object()] * 40', "got [<object object>, <object object>, <obj"),
    ],
    ids=["an object", "a generator", "a long list"],
)
def test_an_error_detail_holds_no_memory_address(tmp_path, body, detail):
    """A default `repr` carries the object's address, which differs on every
    run, and one commit has to give one plan file."""
    error = load_error(tmp_path, ODD_VALUES.format(body=body))

    assert detail in error.detail
    assert " at 0x" not in error.detail
    assert len(error.detail) < 300


@pytest.mark.parametrize(
    "line, detail",
    [
        ("compile('1 +', '<rule>', 'eval')", "SyntaxError: invalid syntax (<rule>, line 1)"),
        ("raise ModuleNotFoundError('no kit here')", "ModuleNotFoundError: no kit here"),
    ],
)
def test_an_error_that_a_manifest_module_causes_is_named_at_its_line(
    tmp_path,
    line,
    detail,
):
    """Also one that holds another place, or lacks what Python would have put
    in it."""
    error = load_error(tmp_path, f"# A comment.\n\n{line}\n")

    assert (error.detail, error.rule) == (detail, "manifests/things.py:3")


@pytest.mark.parametrize("raised", [ValueError("no"), SyntaxError("no")])
def test_an_exception_from_elsewhere_has_no_line_in_a_manifest(raised):
    assert raised_at(raised) is None


FROM_A_FACTORY = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


def folder(name, to):
    class Folder(NodeManifest):
        label = name.capitalize()
        identity = FieldIdentity("id")
        edges = [EdgeRule(field="near", type="NEAR", target=to, on_missing="defer")]

        def matches(self, ctx):
            return ctx.path.startswith(name + "/")

    return Folder


Things = folder("things", to="things")
Parts = folder("parts", to="things")
Widgets = Things
'''


def test_a_manifest_is_named_by_its_binding_and_loaded_once(tmp_path):
    """Two classes from one factory are told apart by the names they are
    bound to, and a second name for a class adds no second manifest."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": FROM_A_FACTORY})

    assert labelled(repo, head) == [("things.Things", "Things"), ("things.Parts", "Parts")]


# --- a commit without rules, and a second module --------------------------------

PLAIN = THINGS.format(label="Thing", edge_type="NEAR")


@pytest.mark.parametrize(
    "files",
    [
        {"README.md": "A new graph.\n", "docs/plan.txt": "\n"},
        {"manifests/README.md": "The rules go here.\n", "manifests/words.yaml": "near: far\n"},
    ],
    ids=["no folder", "a folder without a module"],
)
def test_a_commit_without_data_files_and_manifests_has_no_rules(
    tmp_path,
    files,
):
    repo, _, head = mini_repo(tmp_path, files)

    assert load_rules(TreeView(repo, head)) is None


@pytest.mark.parametrize(
    "files",
    [
        {"things/shelves/top/a.yaml": "id: a\n"},
        {"manifest/things.py": PLAIN, "things/A.JSON": "{}"},
        {"manifests/README.md": "The rules go here.\n", "a.yml": "id: a\n"},
        {"manifests/things.py": PLAIN},
        {"manifests/__init__.py": ""},
    ],
    ids=["data alone", "a misnamed folder", "no module", "a manifest alone", "an empty module"],
)
def test_a_commit_that_declares_no_graph_rules_is_told_what_to_write(
    tmp_path,
    files,
):
    repo, _, head = mini_repo(tmp_path, files)

    assert refusal(repo, head) == (
        "manifests: no module declares the rules of the graph as a whole; write `from graphstage "
        "import GraphRules` and `class Graph(GraphRules): pass` in one, such as manifests/graph.py"
    )


def test_a_module_that_declares_nothing_is_refused_unless_it_is_an_init_file(
    tmp_path,
):
    repo, _, head = graph_repo(
        tmp_path,
        {"manifests/__init__.py": "", "manifests/reserves/__init__.py": "", "manifests/tools.py": "SIZE = 3\n"},
    )

    assert refusal(repo, head) == (
        "manifests/tools.py: declares neither a NodeManifest nor the GraphRules of the graph; put what it holds "
        "into a module that declares one, such as that of a base class"
    )


@pytest.mark.parametrize(
    "manifests, named",
    [
        ((LINK, b"rules"), "manifests: is a symbolic link in this commit"),
        ((SUBMODULE, b"\1" * 20), "manifests: is a submodule in this commit"),
        (b"rules\n", "manifests: is a file in this commit"),
        ({b"things.py": (LINK, b"../rules/things.py")}, "manifests/things.py: is a symbolic link"),
        ({b"common": (LINK, b"../rules")}, "manifests/common: is a symbolic link"),
        ({b"common": (SUBMODULE, b"\1" * 20)}, "manifests/common: is a submodule"),
        ({b"caf\xe9.py": PLAIN.encode()}, "manifests/caf\\udce9.py: the file's name is not valid"),
    ],
    ids=[
        "a link",
        "a submodule",
        "a file",
        "a linked module",
        "a linked folder in it",
        "a submodule in it",
        "a name that is no text",
    ],
)
def test_rules_are_read_from_regular_files_in_a_folder(
    tmp_path,
    manifests,
    named,
):
    """Without an error the commit would have no rules, and a plan to it would
    delete every node."""
    repo, _, head = raw_repo(tmp_path, {b"manifests": manifests, b"a.yaml": b"id: a\n"})

    assert refusal(repo, head).startswith(named)


def test_a_folder_of_rules_in_another_letter_case_is_named(tmp_path):
    """A disk that ignores letter case shows the folder as `manifests`."""
    repo, _, head = mini_repo(tmp_path, {"Manifests/things.py": PLAIN, "things/a.yaml": "id: a\n"})

    assert refusal(repo, head) == (
        "Manifests: holds Python files, and rules are read from manifests/ in lower case; rename the folder "
        "with `git mv Manifests manifests-` and `git mv manifests- manifests`"
    )


def test_a_folder_with_the_name_of_a_module_is_a_folder(tmp_path):
    repo, _, head = graph_repo(
        tmp_path,
        {"manifests/shared.py/things.py": PLAIN.replace('"things"', '"shared.py/things"')},
    )

    assert names(repo, head) == ["shared.py/things.Things"]


@pytest.mark.parametrize(
    ("line", "advice"),
    [
        ('layout = Part("a.yaml")', "'Part' is not defined; write `from graphstage import Part`"),
        ('target = Lable("Refuge")', "'Lable' is not defined"),
        (
            'rule = EdgeRule("region", "IN_REGION", optional=True)',
            "argument 'optional'; EdgeRule takes field, type, target, on_missing, type_from, key_from, props_from, "
            "position_as, incoming",
        ),
        ('key = FieldIdentity("isbn", "no")', "3 were given; FieldIdentity takes field, within_parent"),
        ("key = FieldIdentity()", "argument: 'field'; FieldIdentity takes field, within_parent"),
    ],
)
def test_a_wrong_name_of_graphstage_comes_with_what_to_write(
    tmp_path,
    line,
    advice,
):
    source = f"from graphstage import EdgeRule, FieldIdentity, NodeManifest\n\n{line}\n"
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": source})

    assert refusal(repo, head).endswith(advice)


@pytest.mark.parametrize("target", ["Things", "Later"])
def test_a_class_that_is_not_there_yet_is_named_by_its_label(
    tmp_path,
    target,
):
    source = f"{PLAIN}    edges = [EdgeRule('near', 'NEAR', target={target})]\n\n\nclass Later(Things):\n    pass\n"
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": f"from graphstage import EdgeRule\n{source}"})

    assert refusal(repo, head).endswith(
        f"name '{target}' is not defined; the definition of that class ends further down: name it by its label in "
        'a `target` or a `parent`, such as Label("Refuge"), and put a base class first'
    )


def test_a_module_with_the_marks_of_an_unfinished_merge_names_them(tmp_path):
    source = PLAIN.replace(
        "    label =",
        "<<<<<<< HEAD\n    parent_required = True\n=======\n    parent_required = False\n>>>>>>> loose\n    label =",
    )
    error = load_error(tmp_path, source)
    line = source.split("\n").index("<<<<<<< HEAD") + 1

    assert error.detail == (
        f"a merge that git could not finish left its marks here; resolve the conflict and commit, line {line}"
    )
    assert error.rule == f"manifests/things.py:{line}"


# --- every problem of every module ----------------------------------------------


def test_every_module_reports_its_problems_in_one_run(tmp_path):
    repo, _, head = graph_repo(
        tmp_path,
        {
            "manifests/a_syntax.py": "class Things(NodeManifest)\n",
            "manifests/b_two.py": DECLARES.format(body='    parent_required = "yes"\n    edges = RULE'),
            "manifests/c_raises.py": "SIZE = 3\n\nSIZE / 0\n",
            "manifests/things.py": PLAIN,
        },
    )

    assert [
        (error.subject, error.detail.partition(", got")[0], error.rule)
        for error in errors_of(repo, head)
    ] == [
        (
            "manifests/a_syntax.py",
            "SyntaxError: expected ':', line 1",
            "manifests/a_syntax.py:1",
        ),
        (
            "manifests/b_two.py",
            "Things.edges is one EdgeRule; write a list, as in [EdgeRule(...)]",
            "b_two.Things",
        ),
        ("manifests/b_two.py", "Things.parent_required must be True, False or a method (self, ctx)", "b_two.Things"),
        (
            "manifests/c_raises.py",
            "ZeroDivisionError: division by zero",
            "manifests/c_raises.py:3",
        ),
    ]


@pytest.mark.parametrize(
    "stops, waiting, counted",
    [
        ("\nraise RuntimeError('stop')\n", {"manifests/things.py": USES}, "2 modules that import from it were"),
        ("\ndef broken(:\n", {"manifests/things.py": USES}, "2 modules that import from it were"),
        ("\ndef broken(:\n", {}, "1 module that imports from it was"),
    ],
    ids=["after it took the name", "before it runs", "one module"],
)
def test_a_module_that_waits_for_a_failed_one_is_counted_at_its_error(
    tmp_path,
    shared_rules,
    stops,
    waiting,
    counted,
):
    """`things.py` and `tools.py` import what `shared.py` would share. Their
    own errors would send the reader to the wrong file."""
    repo, _, head = graph_repo(
        tmp_path,
        {
            **waiting,
            "manifests/shared.py": shares(EACH_TIME) + stops,
            "manifests/tools.py": "import shared_rules\n",
            "manifests/zones.py": "import no_such_package\n",
        },
    )
    shared, zones = errors_of(repo, head)

    assert shared.subject == "manifests/shared.py"
    assert shared.detail.endswith(f" ({counted} not checked)")
    assert zones.detail == "ModuleNotFoundError: No module named 'no_such_package'"


def test_a_failed_module_is_not_reported_as_a_missing_target(tmp_path):
    """`reserves` and the label `Reserve` may be fine once reserves.py runs."""
    uses = '''\
from graphstage import EdgeRule, Label, NodeManifest


class Tracks(NodeManifest):
    label = "Track"
    edges = [
        EdgeRule("reserve", "IN_RESERVE", target="reserves"),
        EdgeRule("near", "NEAR", target=Label("Reserve")),
        EdgeRule("agency", "MANAGED_BY", target="agencies"),
    ]

    def matches(self, ctx):
        return ctx.path.startswith("tracks/")
'''
    repo, _, head = graph_repo(
        tmp_path,
        {"manifests/reserves.py": "import no_such_package\n", "manifests/tracks.py": uses},
    )
    reserves, tracks = errors_of(repo, head)

    assert "no_such_package" in reserves.detail
    assert tracks.detail == (
        'Tracks.edges: EdgeRule("agency", "MANAGED_BY"): target "agencies" names no module under '
        "manifests/ that has a manifest"
    )


@pytest.mark.parametrize(
    "graph, problem",
    [
        (GRAPH + "\n1 / 0\n", "ZeroDivisionError"),
        ("raise ValueError('half written')\n", "ValueError: half written"),
        ("from no_such_package import Rules\n\n\nclass Graph(Rules):\n    pass\n", "ModuleNotFoundError"),
        (b"# caf\xe9\n" + GRAPH.encode(), "not valid UTF-8"),
    ],
    ids=["after its class", "before its class", "at the import of a base", "as no text"],
)
def test_a_module_that_fails_is_not_reported_as_missing_graph_rules(
    tmp_path,
    graph,
    problem,
):
    """It can be the one that declares them."""
    repo, _, head = mini_repo(tmp_path, {"manifests/graph.py": graph, "manifests/things.py": PLAIN})

    assert refusal(repo, head).startswith(f"manifests/graph.py: {problem}")


# --- the class that holds the rules of the graph --------------------------------

KEPT_GRAPH = '''\
from graphstage import GraphRules
from rules_kit import {keep}


@{keep}
class Graph(GraphRules):
    foreign_relationships = "{policy}"
'''


@pytest.mark.parametrize(
    "keep, refused",
    [
        ("first_of_its_name", "leaves 1 GraphRules subclass(es) named Graph without a module-level"),
        ("first_extended", "Graph extends a class that another compile of this module built"),
    ],
)
def test_the_graph_rules_of_an_earlier_compile_are_refused(
    tmp_path,
    rules_kit,
    keep,
    refused,
):
    """The package keeps the class of the first commit and gives it back in
    the second, whose own class has another policy."""
    repo, first, second = mini_repo(
        tmp_path / "data",
        {"manifests/graph.py": KEPT_GRAPH.format(keep=keep, policy="detach")},
        parent_files={"manifests/graph.py": KEPT_GRAPH.format(keep=keep, policy="fail")},
    )

    assert load_rules(TreeView(repo, first)).foreign_relationships == "fail"
    assert refused in errors_of(repo, second)[0].detail


SHARES_THE_GRAPH = '''\
import sys

from graphstage import GraphRules

sys.modules["shared_rules"] = sys.modules[__name__]


class Graph(GraphRules):
    foreign_relationships = "detach"
'''


def test_graph_rules_that_a_second_module_imports_are_one_declaration(
    tmp_path,
    shared_rules,
):
    uses = "from shared_rules import Graph\n" + PLAIN
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/graph.py": SHARES_THE_GRAPH, "manifests/things.py": uses},
    )

    assert load_rules(TreeView(repo, head)).foreign_relationships == "detach"


def test_a_base_of_the_graph_rules_is_no_second_declaration(
    tmp_path,
    shared_rules,
):
    extends = '''\
from shared_rules import Graph


class Reserves(Graph):
    ignore_paths = ("lookups/**",)
'''
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/graph.py": SHARES_THE_GRAPH, "manifests/reserves.py": extends},
    )
    rules = load_rules(TreeView(repo, head))

    assert (rules.foreign_relationships, rules.ignore_paths) == ("detach", ("lookups/**",))


# --- what a manifest may import ------------------------------------------------

IMPORTING = '''\
from graphstage import NodeManifest
{statement}


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        {in_matches}

        return ctx.path.startswith("things/")
'''

TEAMS = '''\
from graphstage import NodeManifest

LABEL = "Team"


class Teams(NodeManifest):
    label = LABEL

    def matches(self, ctx):
        return ctx.path.startswith("teams/")
'''


@pytest.fixture()
def checkout(tmp_path, monkeypatch):
    """The folder of a data repository with Python's import path pointing at
    it, as when `gse` runs there."""
    monkeypatch.syspath_prepend(str(tmp_path / "data"))

    yield tmp_path / "data"

    for name in list(sys.modules):
        if name.split(".")[0] in ("checked_out_rules", "manifests"):
            del sys.modules[name]


def checked_out_manifest(
    checkout,
    statement: str = "",
    in_matches: str = "pass",
):
    """Commit a manifest that holds an import, beside the module that it
    names, and check the commit out."""
    files = {
        "manifests/graph.py": GRAPH,
        "manifests/teams.py": TEAMS,
        "manifests/things.py": IMPORTING.format(statement=statement, in_matches=in_matches),
        "checked_out_rules/__init__.py": "",
        "checked_out_rules/common.py": 'LABEL = "Thing"\n',
    }

    return checked_out(checkout, files)


def checked_out(dest: Path, files: dict[str, str]):
    """A repository whose head commit holds `files`, with the same files in
    its working directory."""
    repo, _, head = mini_repo(dest, files)

    for path, text in files.items():
        (dest / path).parent.mkdir(parents=True, exist_ok=True)
        (dest / path).write_text(text)

    return repo, head


@pytest.mark.parametrize(
    "statement, named",
    [
        ("from checked_out_rules.common import LABEL", "'checked_out_rules.common'"),
        ("import checked_out_rules.common", "'checked_out_rules'"),
        ("from checked_out_rules import common", "'checked_out_rules'"),
        ("from manifests import teams", "'manifests'"),
        ('LABEL = __import__("checked_out_rules.common").common.LABEL', "'checked_out_rules'"),
        ('from importlib import *\n\nLABEL = __import__("checked_out_rules").__name__', "'checked_out_rules'"),
        (
            'import importlib\n\nLABEL = importlib.import_module("checked_out_rules.common").LABEL',
            "'checked_out_rules.common'",
        ),
        (
            'from importlib import import_module\n\ncommon = import_module(".common", "checked_out_rules")',
            "'checked_out_rules.common'",
        ),
    ],
)
def test_an_import_served_from_the_working_directory_is_refused(
    checkout,
    statement,
    named,
):
    """The helper is in the commit too, but Python would read the checked-out
    copy, so the same commit could compile to two graphs."""
    detail = refusal(*checked_out_manifest(checkout, statement))

    assert detail.startswith(
        f"manifests/things.py: ImportError: {named} would be read from the working directory"
    )


@pytest.mark.parametrize(
    "statement",
    ["from .json import dumps", "from . import teams", "from .teams import Teams"],
)
def test_a_relative_import_is_refused_with_the_reason(checkout, statement):
    """Each module under manifests/ is run on its own, so it has no
    neighbours to import. Run as an absolute import, `from .json import
    dumps` would load the standard library's json."""
    detail = refusal(*checked_out_manifest(checkout, statement))

    assert "ImportError: a manifest cannot use a relative import" in detail
    assert "each module under manifests/ is run on its own" in detail


@pytest.mark.parametrize(
    "statement",
    [
        "from manifests.teams import Teams",
        "from manifests import teams",
        "from .teams import Teams",
        "from . import teams",
        "from teams import Teams",
    ],
)
@pytest.mark.parametrize("in_the_folder", [True, False])
def test_an_import_of_another_manifest_says_how_to_name_its_classes(
    checkout,
    monkeypatch,
    statement,
    in_the_folder,
):
    """The class of another module is wanted as a target. What Python finds
    depends on whether it looks in the working directory."""
    repo, head = checked_out_manifest(checkout, statement)

    if not in_the_folder:
        monkeypatch.setattr(sys, "path", sys.path[1:])  # The fixture puts the folder first.

    assert refusal(repo, head).endswith(
        '; to name a class of manifests/teams.py in a target or a parent, write "teams" or a label, such as '
        'Label("Refuge"); to use its code, write sys.modules["shared_rules"] = sys.modules[__name__] in it and '
        "import from shared_rules in a module that runs later"
    )


@pytest.mark.parametrize(
    "in_matches",
    ["import checked_out_rules", "import importlib; importlib.import_module('checked_out_rules')"],
)
def test_an_import_inside_matches_is_held_to_the_same_rule(
    checkout,
    in_matches,
):
    repo, head = checked_out_manifest(checkout, in_matches=in_matches)
    _, things = manifests_of(repo, head)

    with pytest.raises(ImportError) as refused:
        things.manifest.matches(Record("things/a.yaml"))

    assert "would be read from the working directory (checked_out_rules/__init__.py)" in str(
        refused.value
    )


@pytest.mark.parametrize(
    "statement",
    ["import checked_out_rules.common", "import importlib; importlib.import_module('checked_out_rules.common')"],
)
def test_a_module_python_has_already_imported_is_refused_again(
    checkout,
    statement,
):
    repo, head = checked_out_manifest(checkout, statement)

    for _ in range(2):
        assert "would be read from the working directory" in refusal(repo, head)


READS_A_FILE = '''\
import importlib.util

spec = importlib.util.spec_from_file_location("common", {path!r})
common = importlib.util.module_from_spec(spec)
spec.loader.exec_module(common)
'''


def test_a_module_that_was_loaded_by_the_path_of_its_file_is_refused(
    checkout,
):
    """The way around a refused import that comes to mind next."""
    path = str(checkout / "checked_out_rules" / "common.py")
    detail = refusal(*checked_out_manifest(checkout, READS_A_FILE.format(path=path)))

    assert "'common' would be read from the working directory (checked_out_rules/common.py)" in detail


USES_THE_REST_OF_IMPORTLIB = '''\
import importlib
import importlib.util
from importlib import *
from importlib import metadata, resources

tool = importlib.import_module(".tool", package="json")

assert (tool.__name__, importlib.import_module("json").__name__) == ("json.tool", "json")
assert importlib.util.find_spec("json") and importlib.invalidate_caches and metadata.version and resources.files
'''


def test_importlib_gives_a_manifest_what_it_gives_any_module(checkout):
    repo, head = checked_out_manifest(checkout, USES_THE_REST_OF_IMPORTLIB)

    assert names(repo, head) == ["teams.Teams", "things.Things"]


def test_a_manifest_imports_from_outside_the_repository(tmp_path, monkeypatch):
    """A package on the import path that is no part of the checkout is the
    environment's business, like an installed one."""
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "installed_rules.py").write_text('LABEL = "Thing"\n')
    monkeypatch.syspath_prepend(str(tmp_path / "elsewhere"))
    monkeypatch.delitem(sys.modules, "installed_rules", raising=False)
    source = IMPORTING.format(statement="import re, installed_rules", in_matches="pass")
    repo, _, head = graph_repo(
        tmp_path / "data",
        {"manifests/things.py": source},
    )

    assert names(repo, head) == ["things.Things"]

    del sys.modules["installed_rules"]


# --- what a manifest may import and declare -----------------------------------

THINGS_WITH = '''\
from graphstage import FieldIdentity, NodeManifest
{statement}


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


# --- imports that are allowed although they sit under the working directory -------


def test_graphstage_itself_may_live_in_the_working_directory(tmp_path):
    """A repository that keeps the compiler next to its data, as a vendored
    copy or a development checkout: `python -m graphstage` run there imports
    graphstage from the working directory, and so does every manifest."""
    data = tmp_path / "data"
    files = {"manifests/graph.py": GRAPH, "manifests/things.py": THINGS_WITH.format(statement="")}
    _, head = checked_out(data, files)
    shutil.copytree(IMPORT_ROOT / "graphstage", data / "graphstage")

    result = subprocess.run(
        [
            sys.executable, "-c",
            "import graphstage, pygit2\n"
            "from graphstage.gitio import TreeView\n"
            "from graphstage.loader import load_rules\n"
            "print(graphstage.__file__)\n"
            f"rules = load_rules(TreeView(pygit2.Repository('.'), {str(head)!r}))\n"
            "print(*[loaded.qualname for loaded in rules.manifests])\n",
        ],
        capture_output=True,
        text=True,
        cwd=data,
        env={
            key: value
            for key, value in os.environ.items()
            if key != "PYTHONPATH"
        },
    )

    assert result.returncode == 0, result.stderr

    imported_from, manifests = result.stdout.splitlines()

    assert Path(imported_from).resolve() == (data / "graphstage" / "__init__.py").resolve()
    assert manifests == "things.Things"


@pytest.fixture()
def environment_in_the_checkout(tmp_path, monkeypatch):
    """A data repository with a virtual environment inside it: Python's
    site-packages folder is under the working directory, and it holds one
    installed package."""
    data = tmp_path / "data"
    site_packages = data / ".venv" / "lib" / "site-packages"
    site_packages.mkdir(parents=True)
    (site_packages / "installed_rules.py").write_text('SUFFIX = "/"\n')
    get_path = sysconfig.get_path

    def get_path_of_the_environment(name, *args, **kwargs):
        if name in ("purelib", "platlib"):
            return str(site_packages)

        return get_path(name, *args, **kwargs)

    monkeypatch.setattr(sysconfig, "get_path", get_path_of_the_environment)
    monkeypatch.syspath_prepend(str(site_packages))
    monkeypatch.delitem(sys.modules, "installed_rules", raising=False)
    loader._installed_folders.cache_clear()
    loader._under_the_checkout.cache_clear()

    yield data

    sys.modules.pop("installed_rules", None)
    monkeypatch.undo()
    loader._installed_folders.cache_clear()
    loader._under_the_checkout.cache_clear()


def test_a_package_installed_in_an_environment_inside_the_repository_imports(
    environment_in_the_checkout,
):
    data = environment_in_the_checkout
    files = {
        "manifests/graph.py": GRAPH,
        "manifests/things.py": THINGS_WITH.format(statement="import installed_rules"),
    }
    repo, head = checked_out(data, files)

    assert names(repo, head) == ["things.Things"]


# --- declarations ------------------------------------------------------------------


THINGS_CLASS = '''\
from graphstage import FieldIdentity, NodeManifest, PathIdentity


class Things(NodeManifest):
{body}

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "body, named",
    [
        ('    label = "Thing"\n\n    def __init__(self):\n        raise RuntimeError("no settings")',
         "Things could not be instantiated: RuntimeError: no settings"),
        ('    label = "Thing"\n\n    def __init__(self, folder):\n        self.folder = folder',
         "Things could not be instantiated: "),
        ("    pass", 'Things.label is missing; write label = "Refuge"'),
        ("    label = 5", "Things.label must be a name of letters, digits and underscores that starts with a letter, got 5"),
        ('    label = ["Thing"]', "Things.label holds one label, got ['Thing']; `labels` takes several"),
        ('    label = "Thing"\n    identity = PathIdentity', "Things.identity must be FieldIdentity(\"id\"), PathIdentity() or None"),
        ('    label = "Thing"\n    identity = FieldIdentity', "Things.identity must be FieldIdentity(\"id\")"),
    ],
)
def test_a_manifest_that_cannot_be_made_or_has_no_label_is_a_load_error(
    tmp_path,
    body,
    named,
):
    error = load_error(tmp_path, THINGS_CLASS.format(body=body))

    assert named in error.detail


def test_a_manifest_that_is_not_utf8_says_so(tmp_path):
    source = THINGS_WITH.format(statement="").encode() + b"# caf\xe9\n"

    error = load_error(tmp_path, source)

    assert error.detail == "not valid UTF-8"


BEHIND_A_BASE_CLASS = '''\
from graphstage import NodeManifest


class Folder(NodeManifest):
    label = "Folder"

    def matches(self, ctx):
        return False


def folder(name):
    class Named(Folder):
        label = name.capitalize()

        def matches(self, ctx):
            return ctx.path.startswith(name + "/")

    return Named


MANIFESTS = [folder("things"), folder("parts")]
'''


def test_a_nameless_manifest_class_is_found_behind_a_base_class_of_its_own(
    tmp_path,
):
    """The two Named classes are subclasses of a subclass of NodeManifest.
    Left unreported, things/ and parts/ would stay out of the graph."""
    error = load_error(tmp_path, BEHIND_A_BASE_CLASS)

    assert error.detail.startswith(
        "leaves 2 NodeManifest subclass(es) named folder.<locals>.Named without a module-level name"
    )


ANNOTATED = '''\
from graphstage import NodeManifest


def under(folder: str, path: str) -> bool:
    return path.startswith(folder + "/")


class Things(NodeManifest):
    label = "Thing" if under.__annotations__["folder"] is str else "Unevaluated"

    def matches(self, ctx):
        return under("things", ctx.path)
'''


def test_annotations_in_a_manifest_are_objects_as_in_any_module(tmp_path):
    """The loader's own `from __future__ import annotations` stays out of
    the manifest, so code that reads annotations (a dataclass, a validator)
    sees types and not their source text."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": ANNOTATED})

    assert labels_at(repo, head, "things/a.yaml") == {"Thing"}


def test_the_manifests_of_one_compile_do_not_keep_those_of_an_earlier_one(
    tmp_path,
):
    """A process that compiles a long history would otherwise hold the
    classes of every commit, and slow down with each one."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": ANNOTATED})
    earlier = weakref.ref(type(manifests_of(repo, head)[0].manifest))
    later = manifests_of(repo, head)

    gc.collect()

    assert len(later) == 1
    assert earlier() is None


def test_a_new_working_directory_for_each_compile_does_not_grow_the_loader():
    """A service can clone every commit into a folder of its own. The loader
    notes for each folder which modules are outside it."""
    for number in range(2_000):
        loader._under_the_checkout("/packages/rules.py", Path(f"/jobs/{number}"))

    assert loader._under_the_checkout.cache_info().currsize < 2_000

    loader._under_the_checkout.cache_clear()


def test_a_failed_compile_does_not_keep_the_manifests_of_an_earlier_one(
    tmp_path,
):
    """The error that a caller holds leads to all that the module made."""
    repo, good, broken = graph_repo(
        tmp_path,
        {"manifests/things.py": ANNOTATED + "\nraise RuntimeError\n"},
        parent_files={"manifests/things.py": ANNOTATED},
    )
    earlier = weakref.ref(type(manifests_of(repo, good)[0].manifest))

    with pytest.raises(RulesError) as failed:
        manifests_of(repo, broken)

    gc.collect()

    assert "RuntimeError" in str(failed.value)
    assert earlier() is None


IN_STEP = '''\
import sys

from graphstage import NodeManifest
from meeting import everyone

everyone.wait(timeout=10)

if vars(sys.modules[__name__]) is not globals():
    raise RuntimeError("another module is here under this name")


class Kind:
    pass


class Things(NodeManifest):
    label = {label}

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "label, outcome",
    [
        ('__name__.removeprefix("graphstage_manifests.")', "things"),
        ("Kind", "got <class 'graphstage_manifests.things.Kind'>"),
    ],
    ids=["a label from the module's name", "an error that names the module"],
)
def test_threads_that_run_the_same_module_at_once_do_not_disturb_each_other(
    tmp_path,
    monkeypatch,
    label,
    outcome,
):
    """A module is in `sys.modules` while it runs, and `dataclasses` looks
    there for the module of a class."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": IN_STEP.format(label=label)})
    meeting = types.ModuleType("meeting")
    meeting.everyone = threading.Barrier(4)
    monkeypatch.setitem(sys.modules, "meeting", meeting)

    def load(path: str) -> str:
        try:
            (things,) = manifests_of(pygit2.Repository(path), head)
        except RulesError as error:
            return str(error)

        return label_of(things)

    with ThreadPoolExecutor(4) as threads:
        (result,) = set(threads.map(load, [repo.path] * 4))

    assert outcome in result
    assert not any(
        name.startswith("graphstage_manifests")
        for name in sys.modules
    )


WITH_A_THREAD_OF_ITS_OWN = '''\
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from graphstage import NodeManifest


def settings():
    @dataclass
    class Settings:
        label: str = "Thing"

    return Settings()


with ThreadPoolExecutor(1) as threads:
    label_of_things = threads.submit(settings).result().label


class Things(NodeManifest):
    label = label_of_things

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_a_thread_that_a_manifest_starts_finds_the_module(tmp_path):
    """`dataclasses` looks for it under the class's `__module__`."""
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": WITH_A_THREAD_OF_ITS_OWN})
    (things,) = manifests_of(repo, head)

    assert label_of(things) == "Thing"


def test_a_module_that_stayed_behind_is_in_the_way_of_no_later_compile(
    tmp_path,
    monkeypatch,
):
    """A time limit can end a compile before it has removed its module, and a
    copy of `sys.modules` can bring one back."""
    copied = "\nimport sys\n\nimport meeting\n\nmeeting.loaded = dict(sys.modules)\n"
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": WITH_A_THREAD_OF_ITS_OWN + copied})
    meeting = types.ModuleType("meeting")
    monkeypatch.setitem(sys.modules, "meeting", meeting)
    manifests_of(repo, head)
    (left,) = set(meeting.loaded) - set(sys.modules)
    monkeypatch.setitem(sys.modules, left, meeting.loaded[left])
    (things,) = manifests_of(repo, head)

    assert label_of(things) == "Thing"


def test_a_copy_of_the_loaded_modules_keeps_those_of_every_thread():
    name = loader._RunName("graphstage_manifests.things")
    here = loader._ThreadKey(name)

    with ThreadPoolExecutor(1) as threads:
        there = threads.submit(loader._ThreadKey, name).result()

    assert len({here, there}) == 2
    assert len({there, here}) == 2


WITH_A_CLASS_FOR_EACH_RECORD = '''
import weakref

from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

    def matches(self, ctx):
        return ctx.path.startswith("things/")

    def row(self):
        class Row:
            """Its fields."""

        return weakref.ref(Row)
'''


def test_a_class_that_a_method_builds_is_not_kept(tmp_path):
    repo, _, head = graph_repo(tmp_path, {"manifests/things.py": WITH_A_CLASS_FOR_EACH_RECORD})
    (things,) = manifests_of(repo, head)
    row = things.manifest.row()
    gc.collect()

    assert row() is None
