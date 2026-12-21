"""What the loader accepts as a manifest.

A manifest module is code from the commit being compiled. Each test commits
one module that declares something the compiler cannot use and checks that
the compile fails with MANIFEST_LOAD_ERROR naming the module.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pygit2
import pytest

from graphstage import (
    CompileFailed,
    CompileWarning,
    DeleteNode,
    PendingEdge,
    build_init_plan,
    build_plan,
    compile_warnings,
    load_manifests,
    loader,
    materialize,
    pending_edges,
)
from tests.support.compiler_harness import mini_repo

pytestmark = pytest.mark.compiler

THINGS = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


class Things(NodeManifest):
    label = {label!r}
    identity = FieldIdentity("id")
    edges = [EdgeRule(field="part_of", type={edge_type!r}, target="things")]

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def load_error(tmp_path, source: str, **files: str):
    """The one MANIFEST_LOAD_ERROR that compiling `source` as
    manifests/things.py gives."""
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": source, "things/a.yaml": "id: a\n", **files},
    )

    with pytest.raises(CompileFailed) as failure:
        materialize(repo, head)

    (error,) = failure.value.errors

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/things.py")

    return error


@pytest.mark.parametrize(
    "label, edge_type, named",
    [
        ("Thing\n", "PART_OF", "Things.label"),
        ("Thing", "PART_OF\n", "type 'PART_OF\\n'"),
    ],
)
def test_an_identifier_with_a_trailing_newline_is_refused(
    tmp_path,
    label,
    edge_type,
    named,
):
    """Neo4j would store `Thing` while the compiler tracked `Thing\\n`."""
    error = load_error(tmp_path, THINGS.format(label=label, edge_type=edge_type))

    assert named in error.detail


DECLARES = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest, PathIdentity

RULE = EdgeRule(field="part_of", type="PART_OF", target="things")


class Things(NodeManifest):
    label = "Thing"
{body}

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


@pytest.mark.parametrize(
    "body, named",
    [
        ("    edges = RULE", "Things.edges must be a list or tuple of EdgeRule instances"),
        ("    edges = None", "Things.edges must be"),
        ("    edges = (rule for rule in [RULE])", "Things.edges must be"),
        ("    edges = {RULE}", "Things.edges must be"),
        ('    edges = [("part_of", "PART_OF", "things")]', "Things.edges must be"),
        ("    @property\n    def edges(self):\n        return iter([RULE])", "Things.edges must be"),
        ("    @property\n    def edges(self):\n        return 1 / 0", "Things.edges raised ZeroDivisionError"),
        ('    def __init__(self):\n        self.on_delete = "blocked"', "Things.on_delete must be"),
        ('    def __init__(self):\n        self.label = "_StagingMeta"', "Things.label must be"),
        ('    def __init__(self):\n        self.identity = "id"', "Things.identity must be"),
        ('    edges = [EdgeRule(field=["part_of"], type="PART_OF", target="things")]', "field must be a non-empty string"),
        ('    edges = [EdgeRule(field="part_of", type="PART_OF", target=["a", "b"])]', "target must be a non-empty string"),
        ('    edges = [EdgeRule(field="part_of", type=None, target="things")]', "type must be a non-empty string"),
        ('    identity = FieldIdentity(["org", "id"])', "the field name must be a non-empty string"),
        ('    identity = FieldIdentity("")', "the field name must be a non-empty string"),
    ],
)
def test_a_declaration_the_compiler_cannot_use_is_refused(
    tmp_path,
    body,
    named,
):
    """Each of these loaded and then crashed the compile, dropped the rules,
    or changed the delete policy without a word."""
    error = load_error(tmp_path, DECLARES.format(body=body))

    assert named in error.detail


def test_declarations_made_in_init_or_as_a_tuple_are_used(tmp_path):
    body = (
        "    edges = (RULE,)\n\n"
        "    def __init__(self):\n"
        '        self.identity = FieldIdentity("id")\n'
        '        self.on_delete = "cascade"'
    )
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": DECLARES.format(body=body),
            "things/a.yaml": "id: a\npart_of: b\n",
            "things/b.yaml": "id: b\n",
        },
    )

    assert materialize(repo, head).edges == frozenset({("a", "PART_OF", "b")})


def test_a_manifest_in_a_subfolder_is_a_target_under_its_path(tmp_path):
    things = THINGS.format(label="Thing", edge_type="PART_OF")
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/stock/things.py": things.replace('target="things"', 'target="stock/things"'),
            "things/a.yaml": "id: a\npart_of: b\n",
            "things/b.yaml": "id: b\n",
        },
    )

    assert [
        manifest.dataset
        for manifest in load_manifests(repo, head)
    ] == ["stock/things"]
    assert materialize(repo, head).edges == frozenset({("a", "PART_OF", "b")})


ANSWERS_ONCE = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


def once(value):
    answers = [value]

    return property(lambda self: answers.pop())


class Things(NodeManifest):
    label = once("Thing")
    identity = once(FieldIdentity("id"))
    edges = once([EdgeRule(field="part_of", type="PART_OF", target="things")])
    on_delete = once("cascade")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_a_declaration_is_read_once(tmp_path):
    """A second read of a property can raise, or answer with something that
    was never checked."""
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": ANSWERS_ONCE,
            "things/a.yaml": "id: a\npart_of: b\n",
            "things/b.yaml": "id: b\n",
        },
    )

    assert materialize(repo, head).edges == frozenset({("a", "PART_OF", "b")})


SLUG = '''\
from graphstage import FieldIdentity, NodeManifest


class Slug(FieldIdentity):
    def __init__(self):
        pass

    def key(self, ctx):
        return ctx.data()["id"].lower()


class Things(NodeManifest):
    label = "Thing"
    identity = Slug()

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def test_an_identity_that_cannot_describe_itself_goes_by_its_class(tmp_path):
    """`FieldIdentity.describe()` names the field, which `Slug` never sets."""
    one = {"manifests/things.py": SLUG, "things/a.yaml": "id: A\n"}
    repo, base, head = mini_repo(
        tmp_path,
        {**one, "things/b.yaml": "id: a\n"},
        parent_files=one,
    )

    assert set(materialize(repo, base).nodes) == {"a"}

    with pytest.raises(CompileFailed) as failure:
        materialize(repo, head)

    (error,) = failure.value.errors

    assert error.code == "DUPLICATE_KEY"
    assert "things/a.yaml (via Slug)" in error.detail


PREDICATE = '''\
from graphstage import NodeManifest


class Things(NodeManifest):
    label = "Thing"

{matches}
'''


@pytest.mark.parametrize(
    "matches, returned",
    [
        ('    def matches(self, ctx):\n        ctx.path.startswith("things/")', "returned None"),
        ('    def matches(self, ctx):\n        return ctx.data().get("id")', "returned 'a'"),
        ("    async def matches(self, ctx):\n        return True", "returned <coroutine"),
    ],
)
def test_a_predicate_must_return_true_or_false(tmp_path, matches, returned):
    """A predicate with no `return` used to match nothing, and an `async def`
    one matched every file."""
    error = load_error(tmp_path, PREDICATE.format(matches=matches))

    assert f"things.Things.matches() {returned}" in error.detail
    assert "must return True or False (while reading things/a.yaml)" in error.detail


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
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": DATACLASS.format(future=future),
            "things/a.yaml": "name: A\n",
        },
    )

    assert materialize(repo, head).nodes["things/a.yaml"].labels == {"Thing"}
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
    """The loader finds manifests by their module-level names. These classes
    used to be skipped, and their files left the graph without a word."""
    error = load_error(tmp_path, source)

    assert f"leaves {left} without a module-level name" in error.detail
    assert "bind each manifest class to a top-level name of its own" in error.detail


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
    repo, _, head = mini_repo(
        tmp_path,
        {"manifests/things.py": source, "things/a.yaml": "name: A\n"},
    )

    assert [
        lm.qualname
        for lm in load_manifests(repo, head)
    ] == ["things.Things"]
    assert materialize(repo, head).nodes["things/a.yaml"].labels == {"Thing"}


KIT = '''\
import types

from graphstage import NodeManifest


class Folder(NodeManifest):
    """A base for manifests. It is not one itself."""

    def matches(self, ctx):
        return ctx.path.startswith(self.prefix)


class Archive(Folder):
    """A ready-made class of the package, one step further from NodeManifest."""

    label = "Archive"
    prefix = "archive/"


def folder(label, prefix):
    return types.new_class(label, (Folder,), exec_body=lambda ns: ns.update(label=label, prefix=prefix))
'''

FROM_A_KIT = '''\
from rules_kit import Archive, Folder, folder

Things = folder("Thing", "things/")


class Parts(Folder):
    label = "Part"
    prefix = "parts/"
'''


def test_a_class_made_by_an_installed_factory_is_a_manifest(
    tmp_path,
    monkeypatch,
):
    """`Things` is made by a function of an installed package, so its
    `__module__` is not the manifest module. It is bound to a module-level
    name there, which makes it a manifest. `Folder` and `Archive` are
    imported, and are the package's classes: no manifests, on the first import
    and on every later one."""
    (tmp_path / "installed").mkdir()
    (tmp_path / "installed" / "rules_kit.py").write_text(KIT)
    monkeypatch.syspath_prepend(str(tmp_path / "installed"))
    monkeypatch.delitem(sys.modules, "rules_kit", raising=False)
    repo, _, head = mini_repo(
        tmp_path / "data",
        {
            "manifests/things.py": FROM_A_KIT,
            "things/a.yaml": "n: 1\n",
            "parts/b.yaml": "n: 2\n",
            "archive/c.yaml": "n: 3\n",
        },
    )

    for _ in range(2):
        assert [
            lm.qualname
            for lm in load_manifests(repo, head)
        ] == ["things.Things", "things.Parts"]

    assert {
        key: sorted(node.labels)
        for key, node in materialize(repo, head).nodes.items()
    } == {"things/a.yaml": ["Thing"], "parts/b.yaml": ["Part"]}

    del sys.modules["rules_kit"]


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
    """`sys.exit()` in a manifest used to end `gse plan` with that status and
    no output: status 0 for a bare `exit()`."""
    error = load_error(tmp_path, source)

    assert error.detail == detail


def test_a_predicate_that_ends_the_process_is_a_load_error(tmp_path):
    matches = '    def matches(self, ctx):\n        raise SystemExit("giving up")'
    error = load_error(tmp_path, PREDICATE.format(matches=matches))

    assert "things.Things.matches() raised SystemExit: giving up (while reading things/a.yaml)" in error.detail


ODD_VALUES = '''\
from graphstage import EdgeRule, NodeManifest

RULE = EdgeRule(field="part_of", type="PART_OF", target="things")


class Things(NodeManifest):
{body}
'''


@pytest.mark.parametrize(
    "body, detail",
    [
        ("    label = object()", "got <object object> ("),
        ('    label = "Thing"\n    edges = (rule for rule in [RULE])', "got <generator object Things.<genexpr>>"),
        (
            '    label = "Thing"\n\n    async def matches(self, ctx):\n        return True',
            "returned <coroutine object Things.matches>, and",
        ),
        ('    label = "Thing"\n    edges = [object()] * 40', "got [<object object>, <object object>, <obj"),
    ],
    ids=["an object", "a generator", "a coroutine", "a long list"],
)
def test_an_error_detail_holds_no_memory_address(tmp_path, body, detail):
    """A default `repr` carries the object's address, so the same commit gave
    a different error on every run, and a different plan file."""
    error = load_error(tmp_path, ODD_VALUES.format(body=body))

    assert detail in error.detail
    assert " at 0x" not in error.detail
    assert len(error.detail) < 300


FROM_A_FACTORY = '''\
from graphstage import EdgeRule, FieldIdentity, NodeManifest


def folder(name, to):
    class Folder(NodeManifest):
        label = name.capitalize()
        identity = FieldIdentity("id")
        edges = [EdgeRule(field="part_of", type="PART_OF", target=to, on_missing="defer")]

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
    repo, _, head = mini_repo(
        tmp_path,
        {
            "manifests/things.py": FROM_A_FACTORY,
            "things/a.yaml": "id: a\npart_of: missing\n",
            "parts/b.yaml": "id: b\npart_of: a\n",
        },
    )

    manifests = load_manifests(repo, head)
    plan = build_init_plan(repo, head)

    assert [lm.qualname for lm in manifests] == ["things.Things", "things.Parts"]
    assert pending_edges(plan.changeset) == [PendingEdge("a", "PART_OF", "missing")]


# --- a commit with no rules ----------------------------------------------------

PLAIN = THINGS.format(label="Thing", edge_type="PART_OF")
NO_RULES = CompileWarning(
    "NO_MANIFESTS",
    "manifests",
    "this commit declares no NodeManifest, so none of its files becomes a node",
)


def test_a_cold_start_with_a_misnamed_rules_folder_says_it_has_no_rules(
    tmp_path,
):
    repo, _, head = mini_repo(tmp_path, {"manifest/things.py": PLAIN, "things/a.yaml": "id: a\n"})

    assert build_init_plan(repo, head).changeset == [NO_RULES]


def test_a_data_change_in_a_repository_with_no_rules_says_so(tmp_path):
    repo, old, head = mini_repo(
        tmp_path,
        {"things/a.yaml": "id: a\n", "things/b.yaml": "id: b\n"},
        parent_files={"things/a.yaml": "id: a\n"},
    )

    assert build_plan(repo, old, head).changeset == [NO_RULES]


def test_removing_the_last_manifest_warns_beside_the_deletes(tmp_path):
    repo, old, head = mini_repo(
        tmp_path,
        {"things/a.yaml": "id: a\n"},
        parent_files={"manifests/things.py": PLAIN, "things/a.yaml": "id: a\n"},
    )

    assert build_plan(repo, old, head).changeset == [DeleteNode("a"), NO_RULES]


def test_a_commit_with_rules_carries_no_such_warning(tmp_path):
    repo, old, head = mini_repo(
        tmp_path,
        {"manifests/things.py": PLAIN, "things/a.yaml": "id: a\n"},
        parent_files={"manifests/things.py": PLAIN},
    )

    assert compile_warnings(build_init_plan(repo, head).changeset) == []
    assert compile_warnings(build_plan(repo, old, head).changeset) == []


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


def import_error(checkout, statement: str = "", in_matches: str = "pass"):
    """Commit a manifest that holds the import, check the commit out and
    return the error compiling it gives."""
    files = {
        "manifests/teams.py": TEAMS,
        "manifests/things.py": IMPORTING.format(statement=statement, in_matches=in_matches),
        "things/a.yaml": "id: a\n",
        "checked_out_rules/__init__.py": "",
        "checked_out_rules/common.py": 'LABEL = "Thing"\n',
    }
    repo, _, head = mini_repo(checkout, files)

    for path, text in files.items():
        (checkout / path).parent.mkdir(parents=True, exist_ok=True)
        (checkout / path).write_text(text)

    with pytest.raises(CompileFailed) as failure:
        materialize(repo, head)

    (error,) = failure.value.errors

    assert (error.code, error.subject) == ("MANIFEST_LOAD_ERROR", "manifests/things.py")

    return error


@pytest.mark.parametrize(
    "statement, named",
    [
        ("from checked_out_rules.common import LABEL", "'checked_out_rules.common'"),
        ("import checked_out_rules.common", "'checked_out_rules'"),
        ("from checked_out_rules import common", "'checked_out_rules'"),
        ("from manifests import teams", "'manifests'"),
    ],
)
def test_an_import_served_from_the_working_directory_is_refused(
    checkout,
    statement,
    named,
):
    """The helper is in the commit too, but Python would read the checked-out
    copy, so the same commit could compile to two graphs."""
    error = import_error(checkout, statement)

    assert f"ImportError: {named} would be read from the working directory" in error.detail


@pytest.mark.parametrize(
    "statement",
    ["from .json import dumps", "from . import teams", "from .teams import Teams"],
)
def test_a_relative_import_is_refused_with_the_reason(checkout, statement):
    """Each module under manifests/ is run on its own, so it has no
    neighbours to import. Run as an absolute import, `from .json import
    dumps` would load the standard library's json."""
    error = import_error(checkout, statement)

    assert "ImportError: a manifest cannot use a relative import" in error.detail
    assert "shared code belongs in an installed package" in error.detail


def test_an_import_inside_matches_is_held_to_the_same_rule(checkout):
    error = import_error(checkout, in_matches="import checked_out_rules.common")

    assert "Things.matches() raised ImportError" in error.detail
    assert "would be read from the working directory (checked_out_rules/__init__.py)" in error.detail


def test_a_module_python_has_already_imported_is_refused_again(checkout):
    import_error(checkout, "import checked_out_rules.common")
    repo = pygit2.Repository(str(checkout))

    with pytest.raises(CompileFailed):
        materialize(repo, repo.head.target)


def test_a_manifest_imports_from_outside_the_repository(tmp_path, monkeypatch):
    """A package on the import path that is no part of the checkout is the
    environment's business, like an installed one."""
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "installed_rules.py").write_text('LABEL = "Thing"\n')
    monkeypatch.syspath_prepend(str(tmp_path / "elsewhere"))
    monkeypatch.delitem(sys.modules, "installed_rules", raising=False)
    source = IMPORTING.format(statement="import re, installed_rules", in_matches="pass")
    repo, _, head = mini_repo(
        tmp_path / "data",
        {"manifests/things.py": source, "things/a.yaml": "id: a\n"},
    )

    assert list(materialize(repo, head).nodes) == ["things/a.yaml"]

    del sys.modules["installed_rules"]


# --- what a manifest may import and declare -----------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]

THINGS_WITH = '''\
from graphstage import FieldIdentity, NodeManifest
{statement}


class Things(NodeManifest):
    label = "Thing"
    identity = FieldIdentity("id")

    def matches(self, ctx):
        return ctx.path.startswith("things/")
'''


def checked_out(dest: Path, files: dict[str, str]):
    """A repository whose head commit holds `files`, with the same files in
    its working directory."""
    repo, _, head = mini_repo(dest, files)

    for path, text in files.items():
        (dest / path).parent.mkdir(parents=True, exist_ok=True)
        (dest / path).write_text(text)

    return repo, head


# --- imports that are allowed although they sit under the working directory -------


def test_graphstage_itself_may_live_in_the_working_directory(tmp_path):
    """A repository that keeps the compiler next to its data, as a vendored
    copy or a development checkout: `python -m graphstage` run there imports
    graphstage from the working directory, and so does every manifest."""
    data = tmp_path / "data"
    files = {"manifests/things.py": THINGS_WITH.format(statement=""), "things/a.yaml": "id: a\n"}
    _, head = checked_out(data, files)
    shutil.copytree(REPO_ROOT / "graphstage", data / "graphstage")

    result = subprocess.run(
        [
            sys.executable, "-c",
            "import graphstage, pygit2\n"
            "repo = pygit2.Repository('.')\n"
            "print(graphstage.__file__)\n"
            f"print(sorted(graphstage.materialize(repo, {str(head)!r}).nodes))\n",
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

    imported_from, nodes = result.stdout.splitlines()

    assert Path(imported_from).resolve() == (data / "graphstage" / "__init__.py").resolve()
    assert nodes == "['a']"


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
        "manifests/things.py": THINGS_WITH.format(statement="import installed_rules"),
        "things/a.yaml": "id: a\n",
    }
    repo, head = checked_out(data, files)

    assert list(materialize(repo, head).nodes) == ["a"]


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
        ("    pass", "Things.label must be a Cypher-safe identifier starting with a letter, got None"),
        ("    label = 5", "Things.label must be a Cypher-safe identifier starting with a letter, got 5"),
        ('    label = ["Thing"]', "Things.label must be a Cypher-safe identifier"),
        ('    label = "Thing"\n    identity = PathIdentity', "Things.identity must be an instance, e.g. PathIdentity()"),
        ('    label = "Thing"\n    identity = FieldIdentity', "Things.identity must be an instance"),
    ],
)
def test_a_manifest_that_cannot_be_made_or_has_no_label_is_a_load_error(
    tmp_path,
    body,
    named,
):
    """Without these checks the compile ended in the manifest's own
    exception, or in a TypeError from the label test."""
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
    repo, _, head = mini_repo(tmp_path, {"manifests/things.py": ANNOTATED, "things/a.yaml": "id: a\n"})

    assert materialize(repo, head).nodes["things/a.yaml"].labels == {"Thing"}
