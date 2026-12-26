"""tools/make_diagrams.py: the committed diagrams are the ones it draws."""

from __future__ import annotations

import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SVG = "{http://www.w3.org/2000/svg}"


def load_tool():
    """The tool as a module, loaded by its path because `tools/` holds scripts."""
    spec = importlib.util.spec_from_file_location(
        "make_diagrams",
        REPO_ROOT / "tools" / "make_diagrams.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    return module


make_diagrams = load_tool()
DRAWN = [
    build()
    for build in make_diagrams.DIAGRAMS
]


@pytest.mark.parametrize("diagram", DRAWN, ids=lambda diagram: diagram.name)
def test_the_committed_file_is_what_the_tool_draws(diagram):
    committed = make_diagrams.OUT_DIR / f"{diagram.name}.svg"

    assert committed.read_text(encoding="utf-8") == diagram.svg(), (
        f"{committed.relative_to(REPO_ROOT)} is out of date: run `just diagrams`"
    )


@pytest.mark.parametrize("diagram", DRAWN, ids=lambda diagram: diagram.name)
def test_a_diagram_is_well_formed_and_holds_every_icon_it_places(diagram):
    root = ET.fromstring(diagram.svg())
    defined = {
        symbol.get("id")
        for symbol in root.iter(f"{SVG}symbol")
    }
    placed = {
        use.get("href").removeprefix("#")
        for use in root.iter(f"{SVG}use")
    }

    assert root.tag == f"{SVG}svg"
    assert root.findtext(f"{SVG}title") == diagram.summary
    assert placed and placed == defined


def test_every_diagram_file_and_icon_file_is_in_use():
    drawn = {
        f"{diagram.name}.svg"
        for diagram in DRAWN
    }
    committed = {
        path.name
        for path in make_diagrams.OUT_DIR.glob("*.svg")
    }
    used = {
        name
        for diagram in DRAWN
        for name in diagram.icons
    }
    stored = {
        path.stem
        for folder in ("logos", "pictograms")
        for path in (make_diagrams.ICON_DIR / folder).glob("*.svg")
    }

    assert committed == drawn
    assert stored == used


@pytest.mark.parametrize("diagram", DRAWN, ids=lambda diagram: diagram.name)
def test_a_page_shows_the_diagram(diagram):
    pages = [
        *REPO_ROOT.glob("*.md"),
        *REPO_ROOT.glob("*/*.md"),
    ]
    shown = f"diagrams/{diagram.name}.svg)"

    assert any(
        shown in page.read_text(encoding="utf-8")
        for page in pages
    )


def test_an_unknown_icon_is_reported_by_name():
    diagram = make_diagrams.Diagram("example", 100, 100, "An example.")
    diagram.icon("no-such-icon", 0, 0)

    with pytest.raises(FileNotFoundError, match="no icon named 'no-such-icon'"):
        diagram.svg()
