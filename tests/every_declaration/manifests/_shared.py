"""What the kinds in `graph.py` share. It runs first, because modules run in
the order of their paths, and gives itself the name that `graph.py` imports."""

import sys

from graphstage import FieldIdentity, NodeManifest

sys.modules["refuge_rules"] = sys.modules[__name__]


class Record(NodeManifest, abstract=True):
    """A data file in the folder of its kind, with its key in the field `id`."""

    identity = FieldIdentity("id")
    folder = ""

    def matches(self, ctx):
        return ctx.path.startswith(f"{self.folder}/")
