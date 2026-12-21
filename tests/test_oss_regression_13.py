"""A manifest that changes its answer must still get a normal CLI error."""

from tests.support.compiler_harness import mini_repo
from tests.test_plan_cli import assert_plain_failure, run_gse

PEOPLE = """
from graphstage import NodeManifest


class People(NodeManifest):
    label = "Person"

    def matches(self, ctx):
        if ctx.path != "people/a.yaml":
            return ctx.path.startswith("people/")

        # The CLI reloads the manifest, but the base class survives both loads.
        seen = getattr(NodeManifest, "_seen_a", False)
        NodeManifest._seen_a = True
        return seen
"""


def test_plan_reports_inconsistent_matches(tmp_path):
    data = tmp_path / "data"
    parent = {"manifests/people.py": PEOPLE, "people/a.yaml": "name: a\n"}
    _, old, new = mini_repo(data, parent | {"people/b.yaml": "name: b\n"}, parent_files=parent)

    result = run_gse(
        "plan", str(old), str(new), "--repo", str(data), "--out", str(tmp_path / "plan.json")
    )

    assert_plain_failure(result, "people/a.yaml", "SPEC.md §2.4")
    assert len(result.stderr.splitlines()) == 1
