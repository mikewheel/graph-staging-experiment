"""What the loader accepts as a manifest.

A manifest module is code from the commit being compiled. Each test commits
one module that declares something the compiler cannot use and checks that
the compile fails with MANIFEST_LOAD_ERROR naming the module.
"""

from __future__ import annotations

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
