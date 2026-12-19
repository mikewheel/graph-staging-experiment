"""Sphinx configuration for the graphstage docs site.

The source directory is the repository root, so the markdown files of the
repository are the pages of the site and their relative links resolve as site
links. `include_patterns` names the files that become pages.

Build it from the repository root:

    sphinx-build -b html -c docs . docs/_build/html      # or: just docs
"""

from __future__ import annotations

import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

import graphstage  # noqa: E402  — for the version, and so autodoc finds it

project = "graphstage"
author = "Michael Wheeler"
release = graphstage.__version__
copyright = "2026, Michael Wheeler"  # noqa: A001 — sphinx's name for it

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.viewcode",
    "sphinx.ext.githubpages",  # writes .nojekyll into the output
]

"""
The landing page lives under docs/. Every other page is one of the repo's own
markdown files, listed by name so that no other file joins the site.
"""
root_doc = "docs/index"
include_patterns = [
    "README.md",
    "AGENTS.md",
    "SPEC.md",
    "graphstage/README.md",
    "tests/README.md",
    "tools/README.md",
    "scripts/README.md",
    "notebooks/README.md",
    "docs/**",
]
exclude_patterns = ["docs/_build", "docs/diagrams/icons"]

myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

"""
The markdown links to a few folders and gitignored paths, such as fixtures/
and the launch configs. Those links work on GitHub and lead nowhere here.
"""
suppress_warnings = ["myst.xref_missing"]

autodoc_member_order = "bysource"
autodoc_default_options = {
    "members": True,
    "undoc-members": True,
    "show-inheritance": True,
}

"""
The master doc renders at docs/index.html. Sphinx copies docs/_extra/index.html,
a relative redirect, into the output root so that the bare site URL resolves.
The path is relative to the folder that holds conf.py.
"""
html_extra_path = ["_extra"]

html_theme = "furo"
html_title = f"graphstage {release}"
html_theme_options = {
    "source_repository": "https://github.com/mikewheel/graph-staging-experiment",
    "source_branch": "main",
    "source_directory": "",
}
