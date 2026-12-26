"""Sphinx configuration for the graphstage docs site.

The source directory is the repository root, so the markdown files of the
repository are the pages of the site and their relative links resolve as site
links. `include_patterns` names the files that become pages.

Build it from the repository root:

    sphinx-build -b html -c docs . docs/_build/html      # or: just docs
"""

from __future__ import annotations

import inspect
import os
import re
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
    "plans/**",
    "docs/**",
]
exclude_patterns = ["docs/_build", "docs/diagrams/icons"]

myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

autodoc_member_order = "bysource"
autodoc_default_options = {"members": True}
default_role = "literal"  # `name` in a docstring is code, as in a markdown page


def leave_out_constants(app, what, name, member, skip, options):
    """The API reference lists the classes and the functions of a module. A
    text that stands behind a constant in the code is a comment on what comes
    next, and autodoc would take it for the description of the constant."""
    if what == "module" and not (inspect.isclass(member) or inspect.isroutine(member)):
        return True

    return None


def write_tables_as_rst(app, what, name, member, options, lines):
    """The docstrings hold markdown tables, and autodoc reads
    reStructuredText."""
    written = []

    for number, line in enumerate(lines):
        if not re.match(r" *\|.*\|$", line):
            written.append(line)

            continue

        if re.match(r"[ |:-]+$", line):
            continue

        indent = " " * (len(line) - len(line.lstrip()))
        is_header = number + 1 < len(lines) and re.match(r" *\|[|:-]+$", lines[number + 1])

        if is_header:
            written += [f"{indent}.. list-table::", f"{indent}   :header-rows: 1", ""]

        cells = line.strip().strip("|").split(" | ")

        for index, cell in enumerate(cells):
            written.append(f"{indent}   {'  ' if index else '* '}- {cell.strip()}")

    lines[:] = written


def setup(app):
    app.connect("autodoc-skip-member", leave_out_constants)
    app.connect("autodoc-process-docstring", write_tables_as_rst)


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
