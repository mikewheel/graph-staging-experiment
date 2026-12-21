"""The docs site holds every markdown file its pages link to.

The pages are the repository's own markdown files, so a link works on GitHub
whether or not `docs/conf.py` lists its target, and on the site only if it
does.
"""

from __future__ import annotations

import re
import runpy
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_every_markdown_link_between_pages_leads_to_a_page(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # conf.py adds to it
    conf = runpy.run_path(str(REPO_ROOT / "docs" / "conf.py"))
    left_out = [
        REPO_ROOT / folder
        for folder in conf["exclude_patterns"]
    ]
    pages = {
        path
        for pattern in conf["include_patterns"]
        for path in REPO_ROOT.glob(pattern.replace("/**", "/**/*.md"))
        if not any(map(path.is_relative_to, left_out))
    }
    dead = []

    for page in sorted(pages):
        for link in re.findall(r"\]\(([^)\s#:]+\.md)[^)]*\)", page.read_text(encoding="utf-8")):
            if (page.parent / link).resolve() not in pages:
                dead.append(f"{page.relative_to(REPO_ROOT)} -> {link}")

    assert REPO_ROOT / "README.md" in pages
    assert REPO_ROOT / "docs" / "diagrams" / "icons" / "README.md" not in pages
    assert dead == []
