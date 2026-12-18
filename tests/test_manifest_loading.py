"""What the loader accepts as a manifest.

A manifest module is code from the commit being compiled. Each test commits
one module that declares something the compiler cannot use and checks that
the compile fails with MANIFEST_LOAD_ERROR naming the module.
"""

from __future__ import annotations

import sys

import pytest

from graphstage import CompileFailed, materialize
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
def test_an_identifier_with_a_trailing_newline_is_refused(tmp_path, label, edge_type, named):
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
def test_a_declaration_the_compiler_cannot_use_is_refused(tmp_path, body, named):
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

