"""Draw the system diagrams of the documentation.

    python tools/make_diagrams.py        # or: just diagrams

Writes one SVG per diagram into docs/diagrams/. The icons are the files under
docs/diagrams/icons/: product logos from Simple Icons and pictograms from
Lucide. Each SVG carries a copy of the icons it uses, so it renders wherever
an image does.

A diagram is a function that places icons, text and arrows by coordinate on a
canvas 980 units wide. DIAGRAMS lists them.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "diagrams"
ICON_DIR = OUT_DIR / "icons"

SVG_NS = "http://www.w3.org/2000/svg"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace"

INK = "#1f2328"
MUTED = "#59636e"
LINE = "#6e7781"
BORDER = "#d0d7de"
PAPER = "#ffffff"

KEY_BLUE = "#0550ae"
EDGE_ORANGE = "#bc4c00"
LABEL_PURPLE = "#8250df"
RED = "#cf222e"
GREEN = "#1a7f37"

# The fill of each logo. A pictogram takes the colour of the element that uses it.
BRAND = {
    "docker": "#1D63ED",
    "git": "#F03C2E",
    "github": "#181717",
    "githubactions": "#2088FF",
    "json": INK,
    "jupyter": "#F37626",
    "just": INK,
    "markdown": INK,
    "neo4j": "#4581C3",
    "pytest": "#0A9EDC",
    "python": "#3776AB",
    "readthedocs": INK,
    "sphinx": INK,
    "yaml": "#CB171E",
}

# The fill and the border of a zone.
TONES = {
    "repo": ("#fff8f1", "#f3c9a5"),
    "tool": ("#f3f7ff", "#b9cff5"),
    "graph": ("#f1faf4", "#a9d9b8"),
    "plain": ("#f6f8fa", BORDER),
}

# The pale fill of a box whose border has one of these colours.
FILLS = {
    EDGE_ORANGE: "#fff1e5",
    RED: "#ffebe9",
    GREEN: "#dafbe1",
    MUTED: "#eef1f4",
}

Point = tuple[float, float]


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _element(node: ET.Element) -> str:
    """One element of an icon file, with its children, as SVG text."""
    tag = node.tag.removeprefix(f"{{{SVG_NS}}}")
    attributes = "".join(
        f' {name}="{escape(value, quote=True)}"'
        for name, value in node.attrib.items()
    )
    children = "".join(
        _element(child)
        for child in node
    )

    if children:
        return f"<{tag}{attributes}>{children}</{tag}>"

    return f"<{tag}{attributes}/>"


def _symbol(name: str) -> str:
    """One icon file as a <symbol> that a diagram can place any number of times."""
    logo = ICON_DIR / "logos" / f"{name}.svg"
    pictogram = ICON_DIR / "pictograms" / f"{name}.svg"

    if logo.exists():
        path = logo
        paint = f'fill="{BRAND[name]}"'
    elif pictogram.exists():
        path = pictogram
        paint = (
            'fill="none" stroke="currentColor" stroke-width="1.75" '
            'stroke-linecap="round" stroke-linejoin="round"'
        )
    else:
        raise FileNotFoundError(f"no icon named {name!r} under {ICON_DIR.relative_to(ROOT)}")

    shapes = "".join(
        _element(child)
        for child in ET.parse(path).getroot()
        if not child.tag.endswith("}title")
    )

    return f'<symbol id="i-{name}" viewBox="0 0 24 24" {paint}>{shapes}</symbol>'


@dataclass
class Diagram:
    """One drawing. Each method appends a shape, and later shapes paint over
    earlier ones."""

    name: str
    width: int
    height: int
    summary: str
    parts: list[str] = field(default_factory=list)
    icons: list[str] = field(default_factory=list)
    arrow_colors: list[str] = field(default_factory=list)

    def icon(
        self,
        name: str,
        x: float,
        y: float,
        size: float = 40,
        color: str = MUTED,
    ) -> None:
        """An icon with its top-left corner at (x, y)."""
        if name not in self.icons:
            self.icons.append(name)

        self.parts.append(
            f'<use href="#i-{name}" x="{_number(x)}" y="{_number(y)}" '
            f'width="{_number(size)}" height="{_number(size)}" style="color:{color}"/>'
        )

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: int = 13,
        color: str = INK,
        weight: int = 400,
        anchor: str = "middle",
        mono: bool = False,
        halo: bool = False,
    ) -> None:
        """One line of text on the baseline y. A halo is a paper-coloured
        outline that keeps a label readable where it crosses a line."""
        family = MONO if mono else FONT
        outline = (
            f' stroke="{PAPER}" stroke-width="4" stroke-linejoin="round" paint-order="stroke"'
            if halo
            else ""
        )
        self.parts.append(
            f'<text x="{_number(x)}" y="{_number(y)}" font-family="{family}" '
            f'font-size="{size}" font-weight="{weight}" fill="{color}" '
            f'text-anchor="{anchor}"{outline} xml:space="preserve">{escape(content)}</text>'
        )

    def small(
        self,
        x: float,
        y: float,
        content: str,
        color: str = MUTED,
        weight: int = 400,
        anchor: str = "middle",
        mono: bool = False,
    ) -> None:
        """One line of small print."""
        self.text(x, y, content, size=12, color=color, weight=weight, anchor=anchor, mono=mono)

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str = PAPER,
        stroke: str = BORDER,
        radius: float = 10,
        dashed: bool = False,
    ) -> None:
        dash = ' stroke-dasharray="5 4"' if dashed else ""
        self.parts.append(
            f'<rect x="{_number(x)}" y="{_number(y)}" width="{_number(w)}" '
            f'height="{_number(h)}" rx="{_number(radius)}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="1.25"{dash}/>'
        )

    def zone(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        title: str,
        tone: str = "plain",
        icon: str | None = None,
        mono: bool = False,
    ) -> None:
        """A tinted region with a caption in its top-left corner."""
        fill, stroke = TONES[tone]
        self.box(x, y, w, h, fill=fill, stroke=stroke, radius=14)
        left = x + 16

        if icon is not None:
            self.icon(icon, left, y + 12, size=20, color=INK)
            left += 28

        self.text(left, y + 27, title, weight=600, anchor="start", mono=mono)

    def tile(
        self,
        cx: float,
        top: float,
        icon: str,
        label: str,
        notes: tuple[str, ...] = (),
        size: float = 44,
        mono: bool = False,
        color: str = MUTED,
    ) -> None:
        """An icon centred on cx, its label under it, then lines of small print."""
        self.icon(icon, cx - size / 2, top, size=size, color=color)
        self.text(cx, top + size + 20, label, weight=600, mono=mono)

        for index, note in enumerate(notes):
            self.small(cx, top + size + 38 + 16 * index, note)

    def line(
        self,
        points: list[Point],
        color: str = INK,
        width: float = 1.75,
    ) -> None:
        """A line through the points."""
        self.parts.append(
            f'<path d="{_path(points)}" fill="none" stroke="{color}" '
            f'stroke-width="{_number(width)}" stroke-linejoin="round"/>'
        )

    def arrow(
        self,
        points: list[Point],
        label: str | None = None,
        dashed: bool = False,
        color: str = LINE,
        label_at: Point | None = None,
    ) -> None:
        """A line through the points with an arrowhead on the last one. The
        label sits above the middle of the line unless label_at places it."""
        dash = ' stroke-dasharray="6 5"' if dashed else ""

        if color not in self.arrow_colors:
            self.arrow_colors.append(color)

        self.parts.append(
            f'<path d="{_path(points)}" fill="none" stroke="{color}" stroke-width="1.6" '
            f'stroke-linejoin="round"{dash} marker-end="url(#arrow-{color.lstrip("#")})"/>'
        )

        if label is None:
            return

        if label_at is None:
            (ax, ay), (bx, by) = points[0], points[-1]
            label_at = ((ax + bx) / 2, (ay + by) / 2 - 8)

        self.text(label_at[0], label_at[1], label, size=12, color=MUTED, halo=True)

    def file_card(
        self,
        x: float,
        y: float,
        w: float,
        name: str,
        icon: str,
        lines: list[str | tuple[str, str]],
    ) -> float:
        """A file: its logo and name over its content. A line given as
        (text, colour) is drawn in that colour. Returns the card's height."""
        h = 44 + 17 * len(lines) + 10
        self.box(x, y, w, h)
        self.icon(icon, x + 12, y + 9, size=20, color=INK)
        self.small(x + 40, y + 24, name, color=INK, weight=600, anchor="start", mono=True)
        self.line([(x, y + 38), (x + w, y + 38)], color=BORDER, width=1)

        for index, line in enumerate(lines):
            content, color = line if isinstance(line, tuple) else (line, INK)
            self.text(
                x + 14,
                y + 58 + 17 * index,
                content,
                size=12,
                color=color,
                weight=400 if color == INK else 600,
                anchor="start",
                mono=True,
            )

        return h

    def chip(
        self,
        cx: float,
        cy: float,
        content: str,
        fill: str = "#eef1f4",
        color: str = INK,
    ) -> None:
        """A small rounded label in the code font, centred on (cx, cy)."""
        w = 16 + 7.3 * len(content)
        self.parts.append(
            f'<rect x="{_number(cx - w / 2)}" y="{_number(cy - 11)}" width="{_number(w)}" '
            f'height="22" rx="11" fill="{fill}"/>'
        )
        self.small(cx, cy + 4, content, color=color, mono=True)

    def dot(
        self,
        cx: float,
        cy: float,
        radius: float = 6,
        fill: str = PAPER,
        stroke: str = INK,
    ) -> None:
        """A circle, as git graphs draw a commit."""
        self.parts.append(
            f'<circle cx="{_number(cx)}" cy="{_number(cy)}" r="{_number(radius)}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.75"/>'
        )

    def node(
        self,
        cx: float,
        cy: float,
        key: str,
        label: str,
        radius: float = 36,
    ) -> None:
        """A graph node: a circle holding its key, with its label to the right."""
        self.dot(cx, cy, radius=radius, fill="#ddf4ff", stroke=KEY_BLUE)
        self.small(cx, cy + 4, key, color=KEY_BLUE, weight=600, mono=True)
        self.text(
            cx + radius + 8,
            cy + 4,
            label,
            size=12,
            color=LABEL_PURPLE,
            weight=600,
            anchor="start",
            mono=True,
        )

    def no_node(
        self,
        cx: float,
        cy: float,
        key: str,
        radius: float = 36,
    ) -> None:
        """A data file that became no node: a dashed red circle around its key."""
        self.box(
            cx - radius,
            cy - radius,
            2 * radius,
            2 * radius,
            stroke=RED,
            radius=radius,
            dashed=True,
        )
        self.small(cx, cy + 4, key, weight=600, mono=True)
        self.small(cx + radius + 8, cy + 4, "no node", color=RED, weight=600, anchor="start")

    def code(
        self,
        x: float,
        y: float,
        content: str,
        color: str = INK,
    ) -> None:
        """One line of code in small print, starting at x. A coloured line is
        bold, as in a file card."""
        self.small(
            x,
            y,
            content,
            color=color,
            weight=400 if color == INK else 600,
            anchor="start",
            mono=True,
        )

    def module_row(
        self,
        x: float,
        y: float,
        path: str,
        lines: list[str | tuple[str, str]],
    ) -> None:
        """A Python module without a card: the logo and the path on the
        baseline y, and the lines of code under the path. A line given as
        (text, colour) is drawn in that colour."""
        self.icon("python", x, y - 15, size=20)
        self.small(x + 28, y, path, color=INK, weight=600, anchor="start", mono=True)

        for index, line in enumerate(lines):
            content, color = line if isinstance(line, tuple) else (line, INK)
            self.code(x + 28, y + 20 + 17 * index, content, color)

    def entry(
        self,
        x: float,
        y: float,
        w: float,
        name: str,
        note: str,
        color: str = EDGE_ORANGE,
    ) -> None:
        """An entry of Python's table of modules: a bar 42 high that holds
        the name over a line of small print. A MUTED bar is one of the
        loader's own names, written in INK."""
        self.box(x, y, w, 42, fill=FILLS[color], stroke=color, radius=8)
        self.small(
            x + 12,
            y + 18,
            name,
            color=INK if color == MUTED else color,
            weight=600,
            anchor="start",
            mono=True,
        )
        self.small(x + 12, y + 34, note, anchor="start")

    def note(
        self,
        x: float,
        y: float,
        icon: str,
        content: str,
        color: str = INK,
    ) -> None:
        """A line of text on the baseline y, after an icon in its colour."""
        self.icon(icon, x, y - 14, size=18, color=color)
        self.text(x + 26, y, content, color=color, anchor="start")

    def badges(
        self,
        number: int,
        followed: bool,
        cy: float = 40,
    ) -> None:
        """The number of a design option in the top-right corner, and for the
        option that the loader follows, a green chip to its left. Drawn last,
        so that no zone paints over them."""
        chips = [(f"option {number}", FILLS[MUTED], INK)]

        if followed:
            chips.append(("what the loader does", FILLS[GREEN], GREEN))

        right = self.width - 36

        for content, fill, color in chips:
            w = 16 + 7.3 * len(content)
            self.chip(right - w / 2, cy, content, fill=fill, color=color)
            right -= w + 8

    def svg(self) -> str:
        symbols = "".join(
            _symbol(name)
            for name in self.icons
        )
        markers = "".join(
            f'<marker id="arrow-{color.lstrip("#")}" viewBox="0 0 10 10" refX="8.5" refY="5" '
            f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M0 0.8 L9 5 L0 9.2 z" fill="{color}"/></marker>'
            for color in self.arrow_colors
        )
        frame = (
            f'<rect x="0.5" y="0.5" width="{self.width - 1}" height="{self.height - 1}" '
            f'rx="12" fill="{PAPER}" stroke="{BORDER}"/>'
        )

        return (
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 {self.width} {self.height}" '
            f'width="{self.width}" height="{self.height}" role="img" '
            f'aria-label="{escape(self.summary, quote=True)}">\n'
            f"<title>{escape(self.summary)}</title>\n"
            f"<defs>{markers}{symbols}</defs>\n"
            f"{frame}\n" + "\n".join(self.parts) + "\n</svg>\n"
        )


def _path(points: list[Point]) -> str:
    return " ".join(
        f'{"M" if index == 0 else "L"}{_number(x)} {_number(y)}'
        for index, (x, y) in enumerate(points)
    )


def overview() -> Diagram:
    d = Diagram(
        "overview",
        980,
        340,
        "gse plan compiles the difference between two commits of a data repository into "
        "plan.json, and gse apply runs that plan against Neo4j in one transaction.",
    )

    d.zone(20, 20, 250, 300, "Your data repository", tone="repo", icon="git")
    d.tile(85, 64, "yaml", "Data files", ("one file,", "one node"))
    d.tile(205, 64, "python", "Manifests", ("labels, keys,", "edges"))
    d.box(40, 208, 210, 94, stroke="#f3c9a5")
    d.small(145, 230, "git history")
    d.line([(64, 256), (226, 256)])

    for cx, name in ((64, ""), (118, ""), (172, "from"), (226, "to")):
        d.dot(cx, 256)
        d.small(cx, 284, name, mono=True)

    d.zone(290, 20, 420, 300, "graphstage", tone="tool", icon="terminal")
    d.tile(
        365,
        110,
        "square-terminal",
        "gse plan",
        ("compiles what", "changed"),
        mono=True,
        color=INK,
    )
    d.tile(500, 110, "json", "plan.json", ("operations", "and Cypher"), mono=True)
    d.tile(635, 110, "square-terminal", "gse apply", ("one", "transaction"), mono=True, color=INK)
    d.arrow([(270, 132), (334, 132)], label="git diff", label_at=(302, 122))
    d.arrow([(398, 132), (468, 132)])
    d.arrow([(532, 132), (602, 132)])

    d.zone(730, 20, 230, 300, "Graph database", tone="graph", icon="neo4j")
    d.tile(865, 62, "neo4j", "Neo4j", ("nodes, edges,", "properties"))
    d.tile(865, 200, "bookmark-check", "Ledger", ("the commit the", "graph is at"), color=INK)
    d.arrow([(668, 124), (752, 124), (752, 84), (832, 84)], label="Cypher", label_at=(792, 76))
    d.arrow(
        [(668, 140), (752, 140), (752, 222), (832, 222)],
        label="check, then move",
        label_at=(792, 244),
    )

    return d


def files_to_graph() -> Diagram:
    d = Diagram(
        "files-to-graph",
        980,
        546,
        "Two YAML files and the two manifests that match them compile to a Person node "
        "and a Team node joined by a MEMBER_OF edge.",
    )

    d.zone(20, 20, 690, 506, "In the repository", tone="repo", icon="git")
    d.file_card(
        40,
        60,
        270,
        "people/alice.yaml",
        "yaml",
        [
            ("id: alice", KEY_BLUE),
            "name: Alice Nguyen",
            "email: alice@acme.example",
            ("team: analytics", EDGE_ORANGE),
        ],
    )
    d.file_card(
        40,
        200,
        270,
        "teams/analytics.yaml",
        "yaml",
        [
            ("id: analytics", KEY_BLUE),
            "name: Analytics",
        ],
    )
    d.file_card(
        330,
        60,
        360,
        "manifests/people.py",
        "python",
        [
            "class People(NodeManifest):",
            ('    label = "Person"', LABEL_PURPLE),
            ('    identity = FieldIdentity("id")', KEY_BLUE),
            ("    edges = [", EDGE_ORANGE),
            ("        EdgeRule(", EDGE_ORANGE),
            ('            field="team",', EDGE_ORANGE),
            ('            type="MEMBER_OF",', EDGE_ORANGE),
            ('            target="teams",', EDGE_ORANGE),
            ("        ),", EDGE_ORANGE),
            ("    ]", EDGE_ORANGE),
            "",
            "    def matches(self, ctx):",
            '        return ctx.path.startswith("people/")',
        ],
    )
    d.file_card(
        330,
        350,
        360,
        "manifests/teams.py",
        "python",
        [
            "class Teams(NodeManifest):",
            ('    label = "Team"', LABEL_PURPLE),
            ('    identity = FieldIdentity("id")', KEY_BLUE),
            "",
            "    def matches(self, ctx):",
            '        return ctx.path.startswith("teams/")',
        ],
    )

    legend = (
        (LABEL_PURPLE, "label", "from each manifest that"),
        (LABEL_PURPLE, "", "matches the file"),
        (KEY_BLUE, "key", "from the field the"),
        (KEY_BLUE, "", "manifest names"),
        (EDGE_ORANGE, "edge", "from a field that holds"),
        (EDGE_ORANGE, "", "another node's key"),
    )

    for index, (color, term, meaning) in enumerate(legend):
        y = 356 + 20 * index + 8 * (index // 2)

        if term:
            d.dot(52, y - 4, radius=5, fill=color, stroke=color)
            d.small(66, y, term, color=color, weight=600, anchor="start")

        d.small(112, y, meaning, anchor="start")

    d.zone(770, 20, 190, 506, "In the graph", tone="graph", icon="neo4j")
    d.node(838, 170, "alice", ":Person")
    d.node(838, 376, "analytics", ":Team", radius=40)
    d.arrow([(838, 206), (838, 334)], color=EDGE_ORANGE)
    d.small(848, 274, "MEMBER_OF", color=EDGE_ORANGE, weight=600, anchor="start", mono=True)
    d.arrow([(710, 273), (768, 273)], label="compile", label_at=(739, 263))

    return d


def pipeline() -> Diagram:
    d = Diagram(
        "pipeline",
        980,
        494,
        "gse plan passes through __main__, gitio, loader, compile, order, emit and plan to "
        "write plan.json; gse apply reads it with plan and runs it through db against Neo4j.",
    )

    d.zone(20, 20, 940, 176, "gse plan <from> <to>", tone="tool", icon="terminal", mono=True)
    plan_row = [
        (88, "square-terminal", "__main__.py", ("parses the", "command"), INK),
        (222, "git", "gitio.py", ("commits, trees,", "the diff"), MUTED),
        (356, "python", "loader.py", ("runs manifests", "from the commit"), MUTED),
        (490, "cog", "compile.py", ("files to nodes,", "edges and ops"), INK),
        (624, "list-ordered", "order.py", ("five fixed", "phases"), INK),
        (758, "braces", "emit.py", ("ops to", "openCypher"), INK),
        (892, "json", "plan.py", ("writes", "plan.json"), MUTED),
    ]

    for cx, icon, label, notes, color in plan_row:
        d.tile(cx, 62, icon, label, notes, mono=True, color=color)

    for (cx, *_), (next_cx, *_) in zip(plan_row, plan_row[1:]):
        d.arrow([(cx + 34, 84), (next_cx - 34, 84)])

    d.zone(20, 216, 620, 176, "gse apply plan.json", tone="graph", icon="terminal", mono=True)
    apply_row = [
        (88, "square-terminal", "__main__.py", ("parses the", "command"), INK),
        (222, "json", "plan.py", ("reads", "plan.json"), MUTED),
        (356, "database-zap", "db.py", ("ledger check,", "statements, commit"), INK),
        (540, "neo4j", "Neo4j", ("one", "transaction"), MUTED),
    ]

    for cx, icon, label, notes, color in apply_row:
        d.tile(cx, 258, icon, label, notes, mono=label != "Neo4j", color=color)

    d.arrow([(122, 280), (188, 280)])
    d.arrow([(256, 280), (322, 280)])
    d.arrow([(392, 280), (506, 280)], label="Cypher", label_at=(449, 270))

    d.zone(660, 216, 300, 176, "Used throughout", tone="plain")
    shared = (
        ("model.py", "a graph state: nodes, edges"),
        ("ops.py", "the ops and their JSON"),
        ("manifest.py", "what manifests import"),
        ("errors.py", "the exceptions"),
    )

    for index, (module, purpose) in enumerate(shared):
        y = 268 + 26 * index
        d.small(680, y, module, color=INK, weight=600, anchor="start", mono=True)
        d.small(776, y, purpose, anchor="start")

    d.icon("file-json", 40, 412, size=24, color=INK)
    d.small(
        76,
        429,
        "plan.json holds the ops, their Cypher and both commit ids. gse apply reads the ops "
        "and emits their Cypher again.",
        anchor="start",
    )
    d.icon("rocket", 40, 446, size=24, color=INK)
    d.small(
        76,
        463,
        "gse apply --init <ref> compiles the whole tree at one commit and writes it to an "
        "empty database, with no plan file.",
        anchor="start",
    )

    return d


def oracle() -> Diagram:
    d = Diagram(
        "oracle",
        980,
        330,
        "The graph rebuilt from the whole tree at a commit equals the previous graph "
        "advanced by the compiled changeset.",
    )

    d.zone(20, 20, 750, 138, "The rebuild", tone="plain")
    d.tile(110, 52, "folder-tree", "tree at commit B", ("every file",), color=INK)
    d.tile(395, 52, "cog", "materialize", ("all rules, all files",), mono=True, color=INK)
    d.tile(680, 52, "waypoints", "graph at B", ("nodes and edges",), color=KEY_BLUE)
    d.arrow([(170, 74), (345, 74)])
    d.arrow([(445, 74), (646, 74)])

    d.zone(20, 172, 750, 138, "The compiled change", tone="tool")
    d.tile(80, 204, "waypoints", "graph at A", (), color=KEY_BLUE)
    d.tile(190, 204, "file-diff", "git diff A B", (), mono=True, color=INK)
    d.tile(335, 204, "cog", "compile_delta", (), mono=True, color=INK)
    d.tile(465, 204, "list-checks", "changeset", ("ordered ops",), color=INK)
    d.tile(590, 204, "play", "apply_changeset", (), mono=True, color=INK)
    d.tile(712, 204, "waypoints", "graph at B", (), color=KEY_BLUE)
    d.text(135, 232, "+", size=18, color=MUTED)
    d.arrow([(238, 226), (290, 226)])
    d.arrow([(380, 226), (434, 226)])
    d.arrow([(496, 226), (532, 226)])
    d.arrow([(648, 226), (682, 226)])

    d.icon("scale", 838, 112, size=64, color=INK)
    d.arrow([(714, 74), (870, 74), (870, 104)])
    d.arrow([(742, 226), (870, 226), (870, 184)])
    d.text(870, 262, "equal", weight=600)
    d.small(870, 280, "at every commit")

    return d


def apply_transaction() -> Diagram:
    d = Diagram(
        "apply",
        980,
        330,
        "gse apply checks and moves the ledger, runs the plan's statements in five phases "
        "and commits, all in one transaction.",
    )

    d.tile(80, 108, "json", "plan.json", ("from_ref, to_ref,", "ops"), mono=True)
    d.arrow([(118, 130), (170, 130)])

    d.box(172, 24, 588, 214, fill="#f3f7ff", stroke="#b9cff5", radius=14, dashed=True)
    d.text(190, 50, "One transaction", weight=600, anchor="start")

    d.tile(
        262,
        82,
        "bookmark-check",
        "1  Ledger",
        ("equal to from_ref?", "then set to to_ref"),
        color=INK,
    )
    d.tile(466, 82, "list-ordered", "2  Statements", (), color=INK)
    phases = (
        "create nodes",
        "set properties, change labels",
        "create edges",
        "delete edges",
        "delete nodes",
    )

    for index, phase in enumerate(phases):
        d.text(388, 166 + 15 * index, f"{index + 1}", size=11, color=MUTED, mono=True)
        d.small(400, 166 + 15 * index, phase, anchor="start")

    d.tile(676, 82, "circle-check-big", "3  Commit", ("graph and ledger", "move together"), color=GREEN)
    d.arrow([(346, 104), (414, 104)])
    d.arrow([(518, 104), (640, 104)])

    d.tile(880, 108, "neo4j", "Neo4j", ())
    d.arrow([(762, 130), (846, 130)])

    d.arrow([(262, 238), (262, 274)], color=RED, dashed=True)
    d.small(262, 294, "the ledger is at another commit", color=RED, weight=600)
    d.small(262, 311, "StalePlanError, nothing written")
    d.arrow([(466, 238), (466, 274)], color=RED, dashed=True)
    d.small(466, 294, "the database refuses a statement", color=RED, weight=600)
    d.small(466, 311, "ApplyError, everything rolled back")

    return d


def dev_environment() -> Diagram:
    d = Diagram(
        "dev-environment",
        980,
        330,
        "just recipes on your machine run docker compose, which starts the dev container "
        "and, on request, an empty Neo4j container.",
    )

    d.zone(20, 20, 300, 290, "Your machine", tone="plain", icon="laptop")
    d.tile(90, 64, "just", "just", ("recipes in", "the justfile"), mono=True)
    d.tile(230, 64, "docker", "Docker", ("docker compose",))
    d.tile(90, 196, "bug", "VS Code debugger", ("attaches on", "port 5678"), color=INK)
    d.tile(230, 196, "file-text", ".env", ("database address", "and password"), mono=True, color=INK)
    d.arrow([(124, 86), (196, 86)])

    d.zone(360, 20, 330, 290, "dev container", tone="tool", icon="container")
    d.tile(430, 64, "python", "Python 3.14", ("graphstage,", "pygit2"))
    d.tile(525, 64, "pytest", "pytest", ("the test", "suite"))
    d.tile(620, 64, "sphinx", "Sphinx", ("the docs", "site"))
    d.tile(430, 196, "jupyter", "Jupyter", ("port 8888",))
    d.tile(573, 196, "folder-open", "/workspace", ("this checkout,", "bind-mounted"), mono=True, color=INK)

    d.zone(730, 20, 230, 290, "neo4j container", tone="graph", icon="container")
    d.tile(845, 64, "neo4j", "Neo4j 5", ("empty, disposable",))
    d.small(845, 196, "started by")
    d.chip(845, 218, "just neo4j")
    d.small(845, 254, "browser on 7474")
    d.small(845, 272, "Bolt on 7687")

    d.arrow([(264, 86), (396, 86)], label="runs", label_at=(340, 76))
    d.arrow([(690, 86), (810, 86)], label="Bolt", label_at=(710, 76))

    return d


def test_suite() -> Diagram:
    d = Diagram(
        "tests",
        980,
        330,
        "The fixture builder generates a demo repository whose commits feed three groups "
        "of tests: what git reports, the compiler, and a live Neo4j.",
    )

    d.tile(90, 110, "python", "fixture_repo.py", ("21 commits declared", "as file trees"), mono=True)
    d.arrow([(140, 132), (212, 132)])
    d.tile(262, 110, "git", "demo repository", ("the same commit ids", "on every machine"))
    d.arrow([(318, 132), (388, 132)])

    d.zone(390, 20, 570, 92, "pytest -m diff", tone="plain", icon="pytest", mono=True)
    d.icon("file-diff", 420, 58, size=32, color=INK)
    d.small(
        466,
        72,
        "What git reports for each commit: raw adds, edits and deletes.",
        anchor="start",
    )
    d.small(466, 90, "test_diff_layer.py", color=INK, anchor="start", mono=True)

    d.zone(390, 120, 570, 92, "pytest -m compiler", tone="tool", icon="pytest", mono=True)
    d.icon("scale", 420, 158, size=32, color=INK)
    d.small(
        466,
        172,
        "The rebuild check at every commit, the refusals, the pinned plans, the CLI.",
        anchor="start",
    )
    d.small(466, 190, "test_compiler_contract.py and the other compiler tests", color=INK, anchor="start", mono=True)

    d.zone(390, 220, 570, 92, "pytest -m neo4j", tone="graph", icon="pytest", mono=True)
    d.icon("neo4j", 420, 258, size=32)
    d.small(
        466,
        272,
        "Plans applied to a live database. These tests wipe it.",
        anchor="start",
    )
    d.small(466, 290, "test_apply_neo4j.py and the other database tests", color=INK, anchor="start", mono=True)

    return d


def fixture_history() -> Diagram:
    d = Diagram(
        "fixture-history",
        980,
        330,
        "The demo repository: sixteen commits on main in six groups, three branches "
        "off commit B2 and one off commit D2.",
    )

    step = 57
    first = 62
    line_y = 142
    groups = (
        ("adds and deferred edges", ("A0", "A1", "A2", "A3", "A4"), "repo"),
        ("identity", ("B1", "B2"), "tool"),
        ("path references", ("C1", "C2", "C3", "C4"), "repo"),
        ("labels", ("D1", "D2"), "tool"),
        ("delete", ("E1",), "repo"),
        ("rule changes", ("F1", "F2"), "tool"),
    )
    at: dict[str, float] = {}
    index = 0

    for caption, labels, tone in groups:
        left = first + step * index - 24
        width = step * (len(labels) - 1) + 48
        fill, stroke = TONES[tone]
        d.box(left, 60, width, 106, fill=fill, stroke=stroke, radius=12)
        d.small(left + width / 2, 82, caption, color=INK, weight=600)

        for label in labels:
            at[label] = first + step * index
            index += 1

    d.icon("git", 20, 20, size=20)
    d.text(48, 35, "main", weight=600, anchor="start", mono=True)
    d.line([(at["A0"], line_y), (at["F2"], line_y)])

    branches = (
        ("B2", 216, 1, "b3-conflict", ("two manifests, two keys",)),
        ("B2", 252, 1, "b3-agree", ("the same manifests agree",)),
        ("B2", 288, 1, "b4-duplicate-key", ("two files, one key",)),
        ("D2", 216, 2, "e2-block", ("the rules block deletes,", "then a team is deleted")),
    )

    for parent, y, commits, name, story in branches:
        x = at[parent]
        d.line([(x, line_y), (x, y), (x + step * commits, y)], color=LINE)

        for offset in range(1, commits + 1):
            d.dot(x + step * offset, y, stroke=LINE)

        text_x = x + step * commits + 16
        d.small(text_x, y + 4, name, color=INK, weight=600, anchor="start", mono=True)

        if len(story) == 1:
            d.small(text_x + 7.3 * len(name) + 10, y + 4, story[0], anchor="start")
            continue

        for row, sentence in enumerate(story):
            d.small(x + step - 6, y + 30 + 17 * row, sentence, anchor="start")

    for label, cx in at.items():
        d.dot(cx, line_y)
        d.small(cx, line_y - 18, label, color=INK, mono=True)

    return d


def compile_modes() -> Diagram:
    d = Diagram(
        "compile-modes",
        980,
        420,
        "A diff that leaves manifests/ alone is compiled incrementally; a diff that touches "
        "manifests/, or a cold start, rebuilds the graph at the new commit and compares it "
        "by key with the previous one.",
    )

    d.tile(78, 164, "file-diff", "git diff A B", ("what changed", "between two", "commits"), mono=True, color=INK)
    d.line([(132, 186), (158, 186)], color=LINE, width=1.6)
    d.line([(158, 100), (158, 300)], color=LINE, width=1.6)
    d.arrow([(158, 100), (188, 100)])
    d.arrow([(158, 300), (188, 300)])

    d.zone(190, 20, 620, 180, "Incremental: the diff leaves manifests/ alone", tone="tool")
    incremental = [
        (270, "file-pen-line", "changed files", ("old and new", "content")),
        (420, "key-round", "match by key", ("create, update or", "delete each node")),
        (570, "waypoints", "every file's edges", ("resolved against", "the new nodes")),
        (720, "shield-check", "delete policy", ("block or", "cascade")),
    ]

    for cx, icon, label, notes in incremental:
        d.tile(cx, 64, icon, label, notes, color=INK)

    for (cx, *_), (next_cx, *_) in zip(incremental, incremental[1:]):
        d.arrow([(cx + 48, 86), (next_cx - 48, 86)])

    d.zone(190, 220, 620, 180, "Full refresh: the diff touches manifests/, or there is no commit A", tone="repo")
    refresh = [
        (270, "folder-tree", "whole tree at B", ("every file, under", "the rules at B")),
        (420, "waypoints", "graph at B", ("nodes and", "edges")),
        (570, "git-compare", "compare by key", ("with the graph", "at A")),
        (720, "shield-check", "checks", ("re-keyed nodes,", "blocked deletes")),
    ]

    for cx, icon, label, notes in refresh:
        d.tile(cx, 264, icon, label, notes, color=KEY_BLUE if icon == "waypoints" else INK)

    for (cx, *_), (next_cx, *_) in zip(refresh, refresh[1:]):
        d.arrow([(cx + 48, 286), (next_cx - 48, 286)])

    d.tile(892, 150, "list-checks", "changeset", ("ops, pending", "edges, warnings,", "errors"), color=INK)
    d.arrow([(810, 100), (892, 100), (892, 142)])
    d.arrow([(810, 300), (892, 300), (892, 280)])

    return d


def docs_site() -> Diagram:
    d = Diagram(
        "docs-site",
        980,
        214,
        "Sphinx builds the site from the repository's markdown files and the package's "
        "docstrings; GitHub Actions publishes it to GitHub Pages, and Read the Docs can "
        "build it as well.",
    )

    d.zone(20, 20, 290, 174, "Sources", tone="repo", icon="git")
    d.tile(95, 62, "markdown", "Markdown", ("READMEs, SPEC.md,", "docs/*.md"))
    d.tile(230, 62, "python", "Docstrings", ("graphstage/*.py",))

    d.tile(420, 62, "sphinx", "Sphinx", ("sphinx-build -c docs .",))
    d.arrow([(310, 84), (384, 84)])

    d.zone(530, 20, 430, 174, "Published", tone="graph", icon="globe")
    d.tile(610, 62, "githubactions", "GitHub Actions", ("on every push", "to main"))
    d.tile(752, 62, "github", "GitHub Pages", ())
    d.tile(884, 62, "readthedocs", "Read the Docs", (".readthedocs.yaml",))
    d.arrow([(456, 84), (574, 84)])
    d.arrow([(646, 84), (716, 84)])

    return d


"""
The diagrams of docs/shared-manifest-code.md. A manifest module shares code by
entering itself in sys.modules under a second name, shared_rules, which the
modules after it import. The first seven diagrams follow the steps of the
page, and the rest draw the designs for its two questions, one diagram per
option.
"""

ASSIGNMENT = ('sys.modules["shared_rules"] = …', EDGE_ORANGE)
IMPORT_NAME = ("from shared_rules import folder", EDGE_ORANGE)


def shared_code_second_name() -> Diagram:
    d = Diagram(
        "shared-code-second-name",
        980,
        444,
        "While a commit loads, manifests/shared.py runs first and enters itself in sys.modules "
        "a second time as shared_rules, and manifests/things.py runs next and imports folder "
        "under that name; the loader's own name for each module lasts while that module runs.",
    )

    d.zone(20, 20, 940, 200, "The load of one commit", tone="repo", icon="git")
    d.file_card(
        40,
        60,
        420,
        "manifests/shared.py",
        "python",
        [
            "import sys",
            ('sys.modules["shared_rules"] = sys.modules[__name__]', EDGE_ORANGE),
            "def folder(name, prefix):",
            "    class Folder(NodeManifest): ...",
            'class Parts(folder("Part", "parts/")): pass',
        ],
    )
    d.small(448, 84, "runs first", anchor="end")
    d.file_card(
        520,
        60,
        400,
        "manifests/things.py",
        "python",
        [
            IMPORT_NAME,
            'class Things(folder("Thing", "things/")): pass',
        ],
    )
    d.small(908, 84, "runs next", anchor="end")
    d.arrow([(460, 104), (518, 104)])

    d.zone(20, 240, 940, 184, "sys.modules while the load runs", tone="tool", icon="table")
    d.entry(
        300,
        284,
        620,
        "shared_rules",
        "the second name of shared.py, at least until the load ends",
    )
    d.entry(
        40,
        336,
        440,
        "graphstage_manifests.shared",
        "the loader's name for shared.py, while it runs",
        color=MUTED,
    )
    d.entry(
        500,
        336,
        420,
        "graphstage_manifests.things",
        "the loader's name for things.py, while it runs",
        color=MUTED,
    )
    d.arrow([(316, 199), (316, 282)], label="writes", label_at=(346, 234), color=EDGE_ORANGE)
    d.arrow([(600, 284), (600, 150)], label="reads", label_at=(626, 234), color=EDGE_ORANGE)

    d.line([(40, 394), (920, 394)], color=LINE, width=1)
    moments = [
        (40, "shared.py starts", "start"),
        (300, "shared.py has set its second name", "middle"),
        (500, "things.py starts", "middle"),
        (920, "the load ends", "end"),
    ]

    for x, moment, anchor in moments:
        d.line([(x, 389), (x, 399)], color=LINE, width=1)
        d.small(x, 414, moment, anchor=anchor)

    return d


def shared_code_one_process() -> Diagram:
    d = Diagram(
        "shared-code-one-process",
        980,
        284,
        "gse plan A B compiles commit A, then commit B, and A again when manifests/ changed, "
        "all in one Python process with one sys.modules; gse apply --init B compiles B alone "
        "in a new process.",
    )
    fill, stroke = TONES["tool"]

    d.zone(20, 20, 620, 244, "gse plan A B", tone="plain", icon="cpu", mono=True)
    d.small(170, 47, "one Python process", anchor="start")
    d.box(344, 56, 132, 134, dashed=True)
    steps = [
        (100, "cog", "compile A", ("load commit A,", "then match files")),
        (250, "cog", "compile B", ("load commit B,", "then match files")),
        (410, "cog", "compile A again", ("only when a file", "under manifests/", "changed")),
        (565, "json", "plan.json", ("the changes", "from A to B")),
    ]

    for cx, icon, label, notes in steps:
        d.tile(cx, 64, icon, label, notes, color=INK)

    for (cx, *_), (next_cx, *_) in zip(steps, steps[1:]):
        d.arrow([(cx + 30, 86), (next_cx - 30, 86)])

    d.box(40, 204, 580, 44, fill=fill, stroke=stroke)
    d.icon("table", 56, 214, size=24, color=INK)
    d.text(
        92,
        231,
        "sys.modules: one table, which every compile of the process reads and writes",
        anchor="start",
    )

    for cx, top in ((100, 170), (250, 170), (410, 190)):
        d.line([(cx, top), (cx, 204)], color=LINE, width=1.25)

    d.zone(660, 20, 300, 244, "gse apply --init B", tone="plain", icon="cpu", mono=True)
    d.small(856, 47, "a new process", anchor="start")
    d.tile(740, 64, "cog", "compile B", ("load commit B,", "then match files"), color=INK)
    d.tile(880, 64, "neo4j", "Neo4j", ("an empty", "database"))
    d.arrow([(770, 86), (850, 86)])
    d.box(680, 204, 260, 44, fill=fill, stroke=stroke)
    d.icon("table", 696, 214, size=24, color=INK)
    d.text(732, 231, "sys.modules: a new table", anchor="start")
    d.line([(740, 170), (740, 204)], color=LINE, width=1.25)

    return d


def _name_lifetime(
    removed: bool,
    summary: str,
) -> Diagram:
    """gse plan A B over the pair of commits of step 6 of the page, in which
    B changes the label that folder gives. The load of A is on the left, the
    load of B in the middle, and sys.modules runs across both. Release 0.2.1
    kept the second name of A for the load of B; release 0.2.2 removes it
    when the load of A ends. The line under the frame happens outside the
    process of the plan, or concerns another process."""
    d = Diagram(
        "shared-code-name-removed" if removed else "shared-code-name-kept",
        980,
        436,
        summary,
    )

    d.zone(20, 20, 940, 362, "gse plan A B", tone="plain", icon="cpu", mono=True)
    d.small(170, 47, "one Python process, one sys.modules", anchor="start")
    loads = [
        (40, "A", "label = name"),
        (380, "B", 'label = name + "2"'),
    ]

    for x0, commit, label in loads:
        d.zone(x0, 64, 320, 298, f"Load of commit {commit}", tone="repo", icon="git")
        d.module_row(
            x0 + 16,
            117,
            "manifests/shared.py",
            [
                ('setdefault("shared_rules", …)', EDGE_ORANGE),
                (label, LABEL_PURPLE),
            ],
        )
        d.module_row(x0 + 16, 288, "manifests/things.py", [IMPORT_NAME])
        d.small(x0 + 44, 328, "Things gets the label", anchor="start")

    fill, stroke = TONES["tool"]
    d.box(40, 196, 660, 60, fill=fill, stroke=stroke)
    d.icon("table", 52, 216, size=20, color=INK)
    d.text(80, 231, "sys.modules", weight=600, anchor="start")
    d.arrow([(240, 163), (240, 203)], label="writes", label_at=(268, 186), color=EDGE_ORANGE)
    d.arrow([(280, 249), (280, 296)], label="reads", label_at=(306, 276), color=EDGE_ORANGE)
    d.code(216, 328, "Thing", LABEL_PURPLE)

    if removed:
        d.entry(200, 205, 160, "shared_rules", "→ shared.py of A")
        d.icon("trash-2", 330, 216, size=20, color=GREEN)
        d.small(392, 222, "removed when", color=GREEN, anchor="start")
        d.small(392, 238, "the load of A ended", color=GREEN, anchor="start")
        d.entry(520, 205, 160, "shared_rules", "→ shared.py of B")
        d.icon("trash-2", 650, 216, size=20, color=GREEN)
        d.arrow([(560, 163), (560, 203)], label="writes", label_at=(588, 186), color=EDGE_ORANGE)
        d.arrow([(600, 249), (600, 296)], label="reads", label_at=(626, 276), color=EDGE_ORANGE)
        d.code(556, 328, "Thing2", LABEL_PURPLE)
    else:
        d.entry(200, 205, 492, "shared_rules", "→ shared.py of A")
        d.icon("triangle-alert", 392, 210, size=18, color=RED)
        d.small(418, 222, "still in the table when B loads:", color=RED, anchor="start")
        d.small(418, 238, "the load of A left it there", color=RED, anchor="start")
        d.arrow(
            [(470, 163), (470, 203)],
            label="finds it, writes nothing",
            label_at=(552, 186),
            dashed=True,
            color=EDGE_ORANGE,
        )
        d.arrow([(600, 249), (600, 296)], label="A's folder", label_at=(644, 276), color=RED)
        d.code(556, 328, "Thing", RED)
        d.small(424, 345, "where B's code gives Thing2", color=RED, anchor="start")

    d.zone(720, 64, 220, 298, "The plan", tone="graph", icon="json")
    graphs = [
        (118, "graph of A", ":Thing", LABEL_PURPLE),
        (166, "graph of B", ":Thing2" if removed else ":Thing", LABEL_PURPLE if removed else RED),
    ]

    for y, caption, label, color in graphs:
        d.small(736, y, caption, anchor="start")
        d.code(736, y + 18, "things/one.yaml")
        d.code(852, y + 18, label, color)

    d.small(736, 214, "plan", anchor="start")

    if removed:
        d.code(736, 232, "- :Thing", GREEN)
        d.code(736, 249, "+ :Thing2", GREEN)
        d.icon("circle-check-big", 736, 272, size=18, color=GREEN)
        d.small(762, 285, "what a process of", color=GREEN, anchor="start")
        d.small(762, 301, "its own gives", color=GREEN, anchor="start")
        d.note(
            40,
            418,
            "ban",
            "An import that leads to a manifest module of another compile is refused",
            color=RED,
        )
    else:
        d.code(736, 232, "(no state changes)", RED)
        d.small(736, 249, "exit status 0", color=RED, anchor="start")
        d.icon("triangle-alert", 736, 272, size=18, color=RED)
        d.small(762, 285, "a process of its own", color=RED, anchor="start")
        d.small(762, 301, "gives B :Thing2", color=RED, anchor="start")
        d.note(
            40,
            418,
            "bookmark-check",
            "gse apply moves the ledger to B and leaves :Thing, and the check script exits "
            "with status 1",
        )

    """
    Which release the drawing shows, in the top-right corner of the frame,
    where the design options carry their number.
    """
    release = "release 0.2.2" if removed else "release 0.2.1"
    fill, color = (FILLS[GREEN], GREEN) if removed else (FILLS[MUTED], INK)
    d.chip(944 - (16 + 7.3 * len(release)) / 2, 40, release, fill=fill, color=color)

    return d


def shared_code_name_kept() -> Diagram:
    return _name_lifetime(
        False,
        "In release 0.2.1 the name shared_rules that the load of commit A set was still in "
        "sys.modules when commit B loaded, so B's things.py ran A's folder, things/one.yaml "
        "kept the label Thing where B gives Thing2, and the plan showed no change.",
    )


def shared_code_name_removed() -> Diagram:
    return _name_lifetime(
        True,
        "In release 0.2.2 the loader removes shared_rules from sys.modules when each load "
        "ends, so commit B's things.py imports folder from B and the plan replaces Thing with "
        "Thing2; an import that leads to a manifest module of another compile is refused.",
    )


def shared_code_class_owner() -> Diagram:
    d = Diagram(
        "shared-code-class-owner",
        980,
        360,
        "A class belongs to the module whose class statement built it: class "
        "Things(folder(...)): pass in things.py builds a manifest of things.py, and Things = "
        "folder(...) names a class that the class statement inside folder, in shared.py, built.",
    )

    d.zone(20, 20, 470, 320, "Two ways to write manifests/things.py", tone="repo", icon="git")
    d.file_card(
        36,
        60,
        438,
        "manifests/things.py",
        "python",
        [
            "from shared_rules import folder",
            ('class Things(folder("Thing", "things/")):', GREEN),
            "    pass",
        ],
    )
    d.small(462, 84, "a class statement", anchor="end")
    d.file_card(
        36,
        196,
        438,
        "manifests/things.py",
        "python",
        [
            "from shared_rules import folder",
            ('Things = folder("Thing", "things/")', RED),
        ],
    )
    d.small(462, 220, "a plain name", anchor="end")
    d.icon("ban", 36, 300, size=18, color=RED)
    d.small(
        62,
        313,
        "No manifest of things.py: MANIFEST_LOAD_ERROR",
        color=RED,
        weight=600,
        anchor="start",
    )

    d.box(540, 60, 400, 106, fill=FILLS[GREEN], stroke=GREEN)
    d.icon("circle-check-big", 558, 78, size=24, color=GREEN)
    d.text(594, 95, "The manifest things.Things", weight=600, anchor="start")
    d.small(594, 117, "built by the class statement of things.py,", anchor="start")
    d.small(594, 133, "on top of the class that folder returns", anchor="start")
    d.arrow([(474, 131), (538, 113)], color=GREEN)

    d.file_card(
        540,
        196,
        400,
        "manifests/shared.py",
        "python",
        [
            "def folder(name, prefix):",
            ("    class Folder(NodeManifest):", EDGE_ORANGE),
            "        label = name",
            "    return Folder",
        ],
    )
    d.small(928, 220, "the statement that built it", anchor="end")
    d.arrow([(474, 267), (538, 267)], color=RED)

    return d


def shared_code_subclass_only() -> Diagram:
    d = Diagram(
        "shared-code-subclass-only",
        980,
        340,
        "manifests/things.py names Things = folder(Thing, things/) and subclasses it as "
        "Special with its own label and matches: the author expects things/one.yaml as a "
        "Thing and things/special/two.yaml as a Thing and a Special, and release 0.2.1 "
        "loaded Special alone, so one.yaml became no node and two.yaml lost Thing.",
    )

    d.zone(20, 20, 420, 300, "The commit", tone="repo", icon="git")
    d.file_card(
        36,
        60,
        388,
        "manifests/things.py",
        "python",
        [
            "from shared_rules import folder",
            ('Things = folder("Thing", "things/")', EDGE_ORANGE),
            "class Special(Things):",
            ('    label = "Special"', LABEL_PURPLE),
            "    def matches(self, ctx):",
            "        return ctx.path.startswith(",
            '            "things/special/")',
        ],
    )
    d.icon("yaml", 36, 272, size=18)
    d.code(60, 286, "things/one.yaml")
    d.icon("yaml", 196, 272, size=18)
    d.code(220, 286, "things/special/two.yaml")

    d.zone(460, 20, 230, 300, "The author expects", tone="graph", icon="neo4j")
    d.node(520, 120, "one.yaml", ":Thing")
    d.node(520, 236, "two.yaml", ":Special:Thing")

    d.zone(710, 20, 250, 300, "Release 0.2.1 loaded", tone="graph", icon="neo4j")
    d.no_node(770, 120, "one.yaml")
    d.node(770, 236, "two.yaml", ":Special")
    d.small(814, 256, "lost :Thing", color=RED, anchor="start")
    d.icon("triangle-alert", 726, 288, size=18, color=RED)
    d.small(752, 301, "exit status 0, no error", color=RED, anchor="start")

    return d


def shared_code_stands_for() -> Diagram:
    d = Diagram(
        "shared-code-stands-for",
        980,
        456,
        "The loader leaves a name for a class with a label that another module made alone "
        "only when a manifest is the class or extends it, gives the same label and inherits "
        "matches; otherwise the module is a MANIFEST_LOAD_ERROR.",
    )

    d.zone(
        20,
        20,
        940,
        170,
        "After a module runs, for a name that leads to a class with a label that an earlier "
        "module made",
        tone="tool",
        icon="cog",
    )
    d.chip(150, 104, "Things = folder(...)", color=EDGE_ORANGE)
    d.small(150, 134, "a top-level name for a class")
    d.small(150, 150, "that manifests/shared.py made")
    d.arrow([(240, 104), (300, 104)])
    d.box(300, 60, 340, 110)
    d.text(318, 84, "Does a manifest stand for the class?", weight=600, anchor="start")
    tests = [
        "it is the class, or extends it",
        "it gives the same label",
        "it inherits matches from the class",
    ]

    for index, test in enumerate(tests):
        y = 108 + 20 * index
        d.dot(326, y - 4, radius=3, fill=INK, stroke=INK)
        d.text(338, y, test, anchor="start")

    d.arrow([(640, 90), (700, 82)], label="yes", label_at=(668, 76), color=GREEN)
    d.icon("circle-check-big", 708, 66, size=22, color=GREEN)
    d.text(740, 83, "the name is left alone", color=GREEN, weight=600, anchor="start")
    d.arrow([(640, 140), (700, 148)], label="no", label_at=(668, 160), color=RED)
    d.icon("ban", 708, 136, size=22, color=RED)
    d.text(740, 153, "MANIFEST_LOAD_ERROR", color=RED, weight=600, anchor="start")

    d.zone(
        20,
        210,
        940,
        226,
        "Two modules that import folder from shared_rules",
        tone="repo",
        icon="python",
    )
    modules = [
        (
            36,
            [
                ('Base = folder("Thing", "things/")', EDGE_ORANGE),
                "class Things(Base):",
                '    on_delete = "cascade"',
            ],
            "circle-check-big",
            GREEN,
            ("Things stands for Base,", "so the name Base is left alone"),
        ),
        (
            498,
            [
                ('Things = folder("Thing", "things/")', EDGE_ORANGE),
                "class Special(Things):",
                ('    label = "Special"', LABEL_PURPLE),
                "    def matches(self, ctx): ...",
            ],
            "ban",
            RED,
            ("No manifest stands for Things:", "MANIFEST_LOAD_ERROR"),
        ),
    ]

    for x, lines, icon, color, verdict in modules:
        d.file_card(x, 250, 446, "manifests/things.py", "python", lines)
        d.icon(icon, x, 384, size=18, color=color)

        for index, line in enumerate(verdict):
            d.small(x + 26, 397 + 17 * index, line, color=color, weight=600, anchor="start")

    return d


def _option_notes(
    d: Diagram,
    number: int,
    x: float,
    y: float,
    notes: list[tuple[str, str, str]],
    cy: float,
) -> None:
    """The lines under the drawing of a design option, 26 apart from the
    baseline y, each an (icon, text, colour), and the option's badges. The
    loader follows option 2 of each question."""
    for index, (icon, content, color) in enumerate(notes):
        d.note(x, y + 26 * index, icon, content, color)

    d.badges(number, followed=number == 2, cy=cy)


def _names_frame(
    d: Diagram,
    shared: list[str | tuple[str, str]],
    things: list[str | tuple[str, str]],
    middle: str = "sys.modules",
) -> None:
    """The frame of a design for the first question: gse plan A B as one
    process, with the load of commit A on the left, the load of commit B on
    the right and the table of modules between them. shared and things are
    the lines of code of manifests/shared.py and manifests/things.py, the same
    in both commits."""
    d.zone(20, 20, 940, 230, "gse plan A B", tone="plain", icon="cpu", mono=True)
    d.small(170, 47, "one Python process", anchor="start")

    for x0, commit in ((40, "A"), (640, "B")):
        d.zone(x0, 64, 300, 166, f"Load of commit {commit}", tone="repo", icon="git")
        d.module_row(x0 + 16, 115, "manifests/shared.py", shared)
        d.module_row(x0 + 16, 177, "manifests/things.py", things)

    d.zone(360, 64, 260, 166, middle, tone="tool", icon="table")


def _second_name_arrows(d: Diagram) -> None:
    """The load of A writes the upper entry and reads it back, and the load
    of B does the same with the lower one."""
    d.arrow([(318, 130), (374, 118)], color=EDGE_ORANGE)
    d.arrow([(374, 132), (318, 190)], color=EDGE_ORANGE)
    d.arrow([(662, 130), (606, 168)], color=EDGE_ORANGE)
    d.arrow([(606, 182), (662, 190)], color=EDGE_ORANGE)


def shared_code_names_option_1() -> Diagram:
    d = Diagram(
        "shared-code-names-option-1",
        980,
        356,
        "Option 1 of the first question: the code stays as in release 0.2.1, the name "
        "shared_rules from the load of A stays in sys.modules for the load of B, and two "
        "rules in SPEC rule out the commits for which that gives a wrong plan.",
    )

    _names_frame(d, [ASSIGNMENT], [IMPORT_NAME])
    d.entry(376, 100, 228, "shared_rules", "→ shared.py of A, kept after its load")
    d.entry(376, 156, 228, "shared_rules", "→ shared.py of B, replacing A's entry")
    _second_name_arrows(d)
    _option_notes(
        d,
        1,
        40,
        286,
        [
            (
                "file-text",
                "SPEC §2.4: set the name with an assignment, and sort the sharing module first",
                INK,
            ),
            (
                "circle-check-big",
                "Every commit compiles as it did",
                GREEN,
            ),
            (
                "triangle-alert",
                "A commit that breaks a rule gets a plan with 0 errors, and after the apply the "
                "database differs from its commit",
                RED,
            ),
        ],
        cy=40,
    )

    return d


def shared_code_names_option_2() -> Diagram:
    d = Diagram(
        "shared-code-names-option-2",
        980,
        356,
        "Option 2 of the first question, which the loader follows: each load removes its "
        "second names from sys.modules when it ends, and an import that leads to a manifest "
        "module of another compile is refused.",
    )

    _names_frame(d, [ASSIGNMENT], [IMPORT_NAME])
    d.entry(376, 100, 228, "shared_rules", "→ shared.py of A, while A loads")
    d.entry(376, 156, 228, "shared_rules", "→ shared.py of B, while B loads")
    d.icon("trash-2", 574, 111, size=20, color=GREEN)
    d.icon("trash-2", 574, 167, size=20, color=GREEN)
    _second_name_arrows(d)
    _option_notes(
        d,
        2,
        40,
        286,
        [
            (
                "trash-2",
                "Each load removes the names that lead to its modules when it ends, and refuses "
                "an import of another compile's module",
                INK,
            ),
            (
                "circle-check-big",
                "A plan gives for the target commit what a process of its own gives",
                GREEN,
            ),
            (
                "triangle-alert",
                "Threads that compile at once and share code can get an error for a valid "
                "commit, and an import inside a method fails",
                EDGE_ORANGE,
            ),
        ],
        cy=40,
    )

    return d


def shared_code_names_option_3() -> Diagram:
    d = Diagram(
        "shared-code-names-option-3",
        980,
        356,
        "Option 3 of the first question: the loader refuses a module that enters itself in "
        "sys.modules under a second name, and shared code moves to an installed package "
        "outside the commit.",
    )

    _names_frame(
        d,
        [('sys.modules["shared_rules"] = …', RED)],
        [("from shared_pkg import folder", EDGE_ORANGE)],
    )
    d.entry(376, 100, 228, "shared_rules", "refused: MANIFEST_LOAD_ERROR", color=RED)
    d.entry(376, 156, 228, "shared_pkg", "an installed package", color=MUTED)
    d.icon("package", 574, 167, size=20, color=INK)

    for start, end, cx in (((318, 130), (374, 121), 345), ((662, 130), (606, 121), 635)):
        d.arrow([start, end], color=RED)
        d.dot(cx, 124, radius=7, fill=PAPER, stroke=PAPER)
        d.icon("ban", cx - 8, 116, size=16, color=RED)

    d.arrow([(374, 185), (304, 190)], color=EDGE_ORANGE)
    d.arrow([(606, 185), (662, 190)], color=EDGE_ORANGE)
    _option_notes(
        d,
        3,
        40,
        286,
        [
            (
                "package",
                "A module that enters itself under a second name is a MANIFEST_LOAD_ERROR, and "
                "shared code moves to an installed package",
                INK,
            ),
            (
                "circle-check-big",
                "A plan and a process of its own agree, and the second question has no case left",
                GREEN,
            ),
            (
                "triangle-alert",
                "The package is outside the commit and its history, and commits that set a "
                "second name stop compiling",
                EDGE_ORANGE,
            ),
        ],
        cy=40,
    )

    return d


def shared_code_names_option_4() -> Diagram:
    d = Diagram(
        "shared-code-names-option-4",
        980,
        356,
        "Option 4 of the first question: the loader moves each load's second names out of "
        "sys.modules into a table of that load, and answers that load's imports from it.",
    )

    _names_frame(d, [ASSIGNMENT], [IMPORT_NAME], middle="A table for each load")
    d.entry(376, 100, 228, "shared_rules", "in the table of load A")
    d.entry(376, 156, 228, "shared_rules", "in the table of load B")
    d.small(490, 220, "sys.modules keeps no second name")
    _second_name_arrows(d)
    _option_notes(
        d,
        4,
        40,
        286,
        [
            (
                "table",
                "After each module runs, the loader moves its second names into a table of the "
                "load",
                INK,
            ),
            (
                "circle-check-big",
                "Each load answers its imports from its own table, also in threads and inside "
                "methods",
                GREEN,
            ),
            (
                "triangle-alert",
                "A few days in the loader, and importlib.import_module stops finding the module "
                "once it has run",
                EDGE_ORANGE,
            ),
        ],
        cy=40,
    )

    return d


def shared_code_names_option_5() -> Diagram:
    d = Diagram(
        "shared-code-names-option-5",
        980,
        356,
        "Option 5 of the first question: from . import shared in things.py runs "
        "manifests/shared.py of the same commit, and manifest modules stop writing to "
        "sys.modules.",
    )

    _names_frame(
        d,
        ["def folder(name, prefix): …"],
        [("from . import shared", EDGE_ORANGE)],
    )
    d.small(490, 132, "manifest modules")
    d.small(490, 148, "write nothing here")

    for x0 in (40, 640):
        d.arrow(
            [(x0 + 196, 193), (x0 + 262, 193), (x0 + 262, 131), (x0 + 246, 131)],
            color=EDGE_ORANGE,
        )
        d.small(
            x0 + 44,
            216,
            "runs shared.py of this commit",
            color=EDGE_ORANGE,
            anchor="start",
        )

    _option_notes(
        d,
        5,
        40,
        286,
        [
            (
                "python",
                "from . import shared runs manifests/shared.py of the same commit, ahead of its "
                "turn if need be",
                INK,
            ),
            (
                "circle-check-big",
                "Path order, earlier compiles and threads stop mattering",
                GREEN,
            ),
            (
                "triangle-alert",
                "A few days to a week of work, a public surface to keep, and commits that set a "
                "second name stop compiling",
                EDGE_ORANGE,
            ),
        ],
        cy=40,
    )

    return d


def shared_code_names_option_6() -> Diagram:
    d = Diagram(
        "shared-code-names-option-6",
        980,
        356,
        "Option 6 of the first question: gse plan compiles commit A and commit B in two child "
        "processes, each with a sys.modules of its own, and compares the two graphs.",
    )

    d.zone(20, 20, 940, 230, "gse plan A B", tone="plain", icon="square-terminal", mono=True)
    d.small(170, 47, "compares the graphs of two child processes", anchor="start")

    for x0, commit in ((40, "A"), (560, "B")):
        d.zone(x0, 64, 380, 166, f"Child process: commit {commit}", tone="repo", icon="cpu")
        d.icon("table", x0 + 216, 84, size=18, color=INK)
        d.entry(x0 + 240, 72, 124, "shared_rules", f"→ shared.py of {commit}")
        d.module_row(x0 + 16, 135, "manifests/shared.py", [ASSIGNMENT])
        d.module_row(x0 + 16, 190, "manifests/things.py", [IMPORT_NAME])
        d.arrow([(x0 + 282, 148), (x0 + 300, 116)], color=EDGE_ORANGE)
        d.arrow([(x0 + 340, 116), (x0 + 340, 205), (x0 + 278, 205)], color=EDGE_ORANGE)

    d.tile(490, 92, "git-compare", "compare", ("the graphs",), color=INK)
    d.arrow([(420, 114), (466, 114)])
    d.arrow([(560, 114), (514, 114)])
    _option_notes(
        d,
        6,
        40,
        286,
        [
            (
                "cpu",
                "Each commit compiles in a new interpreter, with a sys.modules of its own",
                INK,
            ),
            (
                "circle-check-big",
                "Code that a commit leaves in a package or the builtins stays in its child",
                GREEN,
            ),
            (
                "triangle-alert",
                "The comparison of rules across the two commits has to be rebuilt around the "
                "children, and each adds about 0.1 s",
                EDGE_ORANGE,
            ),
        ],
        cy=40,
    )

    return d


# The two modules in the diagram of every design for the second question.
TWO_MANIFESTS = [
    ('Things = folder("Thing", "things/")', EDGE_ORANGE),
    "class Special(Things):",
    ('    label = "Special"', LABEL_PURPLE),
    "    def matches(self, ctx):",
    "        return ctx.path.startswith(",
    '            "things/special/")',
]
ONE_MANIFEST = [
    ('Base = folder("Thing", "things/")', EDGE_ORANGE),
    "class Things(Base):",
    '    on_delete = "cascade"',
]


def _class_rows(
    d: Diagram,
    first: tuple[str, ...],
    second: tuple[str, ...],
) -> None:
    """The two modules of a design for the second question, one to a row,
    each with arrows through the loader to the zone of its result. first and
    second are the loader's notes on what it does with each module."""
    rows = [
        (56, "The author means two manifests", TWO_MANIFESTS, first),
        (222, "The author means one manifest", ONE_MANIFEST, second),
    ]

    for y, title, lines, verdict in rows:
        d.zone(20, y, 320, 150, title, tone="repo", icon="python")

        for index, line in enumerate(lines):
            content, color = line if isinstance(line, tuple) else (line, INK)
            d.code(36, y + 50 + 17 * index, content, color)

        d.tile(460, y + 16, "cog", "the loader", verdict, color=INK)
        d.arrow([(342, y + 38), (432, y + 38)])
        d.arrow([(488, y + 38), (578, y + 38)])


def _graph_result(
    d: Diagram,
    y: float,
) -> None:
    """The zone of the result for a module that loads, at the top y of its row."""
    d.zone(580, y, 380, 150, "The graph", tone="graph", icon="neo4j")


def _refused_result(
    d: Diagram,
    y: float,
    name: str,
) -> None:
    """The zone of the result for a module that the loader refuses."""
    d.zone(580, y, 380, 150, "The plan", tone="plain", icon="json")
    d.icon("ban", 600, y + 52, size=32, color=RED)
    d.text(646, y + 66, "MANIFEST_LOAD_ERROR", color=RED, weight=600, anchor="start", mono=True)
    d.small(646, y + 88, f"{name} is a class that", anchor="start")
    d.small(646, y + 104, "manifests/shared.py made", anchor="start")


def _special_alone(d: Diagram) -> None:
    """The graph of the first module as release 0.2.1 loaded it."""
    d.no_node(640, 146, "one.yaml")
    d.node(790, 146, "two.yaml", ":Special")
    d.small(834, 166, "lost :Thing", color=RED, anchor="start")


def shared_code_class_option_1() -> Diagram:
    d = Diagram(
        "shared-code-class-option-1",
        980,
        444,
        "Option 1 of the second question: the loader leaves Things = folder(...) alone "
        "because Special extends it, and loads Special alone, so things/one.yaml is no node "
        "and two.yaml has only the label Special, with exit status 0; a module whose Things "
        "extends a named Base loads one.yaml as a Thing.",
    )

    _class_rows(
        d,
        ("Special extends Things,", "so the name is left alone,", "and Special loads alone"),
        ("Things extends Base,", "so the name is left alone"),
    )
    _graph_result(d, 56)
    _special_alone(d)
    _graph_result(d, 222)
    d.node(640, 312, "one.yaml", ":Thing")
    _option_notes(
        d,
        1,
        20,
        398,
        [
            (
                "circle-check-big",
                "Every commit that compiles keeps compiling to the same graph",
                GREEN,
            ),
            (
                "triangle-alert",
                "The first module loads with exit status 0, and the check script shows nothing "
                "for the lost label",
                RED,
            ),
        ],
        cy=36,
    )

    return d


def shared_code_class_option_2() -> Diagram:
    d = Diagram(
        "shared-code-class-option-2",
        980,
        444,
        "Option 2 of the second question, which the loader follows: Special extends Things "
        "with another label and its own matches, so no manifest stands for Things and the "
        "module is a MANIFEST_LOAD_ERROR, while a module whose Things keeps the label and "
        "matches of a named Base still loads.",
    )

    _class_rows(
        d,
        ("Special replaces label and", "matches, so no manifest", "stands for Things"),
        ("Things keeps the label and", "matches of Base, so it", "stands for Base"),
    )
    _refused_result(d, 56, "Things")
    _graph_result(d, 222)
    d.node(640, 312, "one.yaml", ":Thing")
    _option_notes(
        d,
        2,
        20,
        398,
        [
            (
                "circle-check-big",
                "The first module is an error before anything reaches the database, and the "
                "second module loads",
                GREEN,
            ),
            (
                "triangle-alert",
                "A subclass that replaces the label or matches of a named base is refused too: "
                "del Base corrects it",
                EDGE_ORANGE,
            ),
        ],
        cy=36,
    )

    return d


def shared_code_class_option_3() -> Diagram:
    d = Diagram(
        "shared-code-class-option-3",
        980,
        444,
        "Option 3 of the second question: any top-level name for a class that another "
        "manifest module built is a MANIFEST_LOAD_ERROR, also a named base that a subclass "
        "keeps whole.",
    )

    _class_rows(
        d,
        ("Things names a class that", "another manifest module made"),
        ("Base names a class that", "another manifest module made"),
    )
    _refused_result(d, 56, "Things")
    _refused_result(d, 222, "Base")
    _option_notes(
        d,
        3,
        20,
        398,
        [
            (
                "circle-check-big",
                "Every form of the mistake is an error, the one that option 2 still loads "
                "included",
                GREEN,
            ),
            (
                "triangle-alert",
                "The second module is refused too: its author writes the call inside the class "
                "statement, or adds del Base",
                EDGE_ORANGE,
            ),
        ],
        cy=36,
    )

    return d


def shared_code_class_option_4() -> Diagram:
    d = Diagram(
        "shared-code-class-option-4",
        980,
        444,
        "Option 4 of the second question: the module that names Things and subclasses it as "
        "Special loads as in release 0.2.1, and the plan carries a warning about the name, "
        "with exit status 0; a module whose Things stands for a named Base loads with no "
        "warning.",
    )

    _class_rows(
        d,
        ("the name is left alone,", "and the plan carries", "a warning"),
        ("Things stands for Base,", "so no warning"),
    )
    _graph_result(d, 56)
    _special_alone(d)
    d.icon("triangle-alert", 820, 68, size=18, color=EDGE_ORANGE)
    d.small(846, 81, "plan: 1 warning", color=EDGE_ORANGE, weight=600, anchor="start")
    _graph_result(d, 222)
    d.node(640, 312, "one.yaml", ":Thing")
    _option_notes(
        d,
        4,
        20,
        398,
        [
            (
                "circle-check-big",
                "No correct module stops loading, and the warning shows in what gse plan prints "
                "and in plan.json",
                GREEN,
            ),
            (
                "triangle-alert",
                "Exit status 0: gse apply applies the plan, and the check script passes",
                RED,
            ),
        ],
        cy=36,
    )

    return d


def shared_code_class_option_5() -> Diagram:
    d = Diagram(
        "shared-code-class-option-5",
        980,
        444,
        "Option 5 of the second question: Things = folder(...) becomes a manifest of "
        "things.py, so things/one.yaml is a Thing and two.yaml a Thing and a Special, and a "
        "named Base beside its subclass becomes a second manifest.",
    )

    _class_rows(
        d,
        ("Things becomes a manifest", "of things.py"),
        ("Base becomes a manifest", "of things.py"),
    )
    _graph_result(d, 56)
    d.node(640, 146, "one.yaml", ":Thing")
    d.node(790, 146, "two.yaml", ":Special:Thing")
    _graph_result(d, 222)
    d.node(640, 312, "one.yaml", ":Thing")
    d.icon("triangle-alert", 746, 280, size=18, color=EDGE_ORANGE)
    d.small(772, 293, "two manifests: Things,", color=EDGE_ORANGE, anchor="start")
    d.small(772, 309, "and Base, whose on_delete", color=EDGE_ORANGE, anchor="start")
    d.small(772, 325, "is the default, block", color=EDGE_ORANGE, anchor="start")
    _option_notes(
        d,
        5,
        20,
        398,
        [
            (
                "circle-check-big",
                "The first module gives the graph that its author expects",
                GREEN,
            ),
            (
                "triangle-alert",
                "The second module changes meaning without an error: deletes that its cascade "
                "allowed are refused",
                EDGE_ORANGE,
            ),
        ],
        cy=36,
    )

    return d


def _folder_frame(
    d: Diagram,
    x: float,
    y: float,
    w: float,
    h: float,
    path: str,
    nested: bool = False,
) -> None:
    """A folder as a frame with the pictogram and the path in its top-left
    corner. A nested folder has the colour of the relationship that its
    nesting gives."""
    d.box(
        x,
        y,
        w,
        h,
        fill=FILLS[EDGE_ORANGE] if nested else PAPER,
        stroke=EDGE_ORANGE if nested else LINE,
    )
    d.icon("folder-open", x + 10, y + 8, size=20, color=EDGE_ORANGE if nested else INK)
    d.small(x + 38, y + 23, path, color=INK, weight=600, anchor="start", mono=True)


def _yaml_file(
    d: Diagram,
    x: float,
    y: float,
    right: float,
    name: str,
    role: str,
    lines: list[str | tuple[str, str]],
) -> None:
    """A YAML file without a card: the logo and the name on the baseline y,
    the role that the layout gives the file as a green chip that ends at
    right, and the fields under the name. A line given as (text, colour) is
    drawn in that colour."""
    w = 16 + 7.3 * len(role)
    d.icon("yaml", x, y - 14, size=18)
    d.small(x + 26, y, name, color=INK, weight=600, anchor="start", mono=True)
    d.chip(right - w / 2, y - 4, role, fill=FILLS[GREEN], color=GREEN)

    for index, line in enumerate(lines):
        content, color = line if isinstance(line, tuple) else (line, INK)
        d.code(x + 26, y + 20 + 17 * index, content, color)


def _two_line_node(
    d: Diagram,
    cx: float,
    cy: float,
    key: tuple[str, str],
    label: str,
    radius: float = 46,
) -> None:
    """A graph node as Diagram.node draws it, with a long key on two lines."""
    d.dot(cx, cy, radius=radius, fill="#ddf4ff", stroke=KEY_BLUE)

    for index, part in enumerate(key):
        d.small(cx, cy - 4 + 16 * index, part, color=KEY_BLUE, weight=600, mono=True)

    d.code(cx + radius + 8, cy + 4, label, LABEL_PURPLE)


def _note_bracket(
    d: Diagram,
    x: float,
    y: float,
    rows: int,
) -> None:
    """A line that ties a note on the baseline y to the rows above it, which
    start at x and lie 17 apart."""
    top = y - 20 - 17 * (rows - 1)
    d.line([(x - 2, top), (x - 7, top), (x - 7, y - 4), (x + 8, y - 4)], color=LINE, width=1)

    for row in range(1, rows):
        d.line([(x - 7, top + 17 * row), (x - 2, top + 17 * row)], color=LINE, width=1)


def folder_nodes() -> Diagram:
    d = Diagram(
        "folder-nodes",
        980,
        628,
        "Under the manifests in manifests/refuges.py, the folder refuges/quillbrook-preserve/ "
        "with its marker refuge.yaml and its part contact.yaml compiles to one Refuge node, "
        "refuge-quillbrook, with the fields of both files, where flatten turns the mapping "
        "address into the properties address_street and address_village and the unquoted "
        "date of opened is the text 1987-05-02. The folder tracks/otter-loop/ inside it, with "
        "its marker track.yaml, compiles to the Track node track-otter-loop, and the nesting "
        "alone gives the CONTAINS relationship from the refuge to the track, which one "
        "parent_edges line on Tracks names HAS_TRACK.",
    )

    d.zone(20, 20, 638, 558, "In the repository", tone="repo", icon="git")
    _folder_frame(d, 34, 60, 258, 394, "refuges/quillbrook-preserve/")
    _yaml_file(
        d,
        46,
        114,
        282,
        "refuge.yaml",
        "marker",
        [
            ("id: refuge-quillbrook", KEY_BLUE),
            "name: Quillbrook Preserve",
            "opened: 1987-05-02",
        ],
    )
    _note_bracket(d, 72, 184, 1)
    d.small(84, 184, "an unquoted date", anchor="start")
    _yaml_file(
        d,
        46,
        214,
        282,
        "contact.yaml",
        "part",
        [
            "phone: 555-0100",
            "address:",
            "  street: 4 Pennywhistle Lane",
            "  village: Larkmoor",
        ],
    )
    _note_bracket(d, 72, 301, 3)
    d.small(84, 301, "a mapping", anchor="start")
    _folder_frame(d, 46, 320, 234, 120, "tracks/otter-loop/", nested=True)
    _yaml_file(
        d,
        58,
        373,
        270,
        "track.yaml",
        "marker",
        [
            ("id: track-otter-loop", KEY_BLUE),
            "name: Otter Loop",
            "length_km: 2.4",
        ],
    )

    d.file_card(
        304,
        60,
        340,
        "manifests/refuges.py",
        "python",
        [
            "class Graph(GraphRules):",
            '    """Turns on folder nodes, nested',
            "    documents and the stricter reader",
            '    for this repository."""',
            "",
            "",
            "class Refuges(NodeManifest):",
            ('    label = "Refuge"', LABEL_PURPLE),
            ('    identity = FieldIdentity("id")', KEY_BLUE),
            ("    layout = Folder(", GREEN),
            ('        "refuge.yaml",', GREEN),
            ('        Part("contact.yaml", optional=True),', GREEN),
            ("    )", GREEN),
            '    flatten = ("address",)',
            "",
            "",
            "class Tracks(NodeManifest):",
            ('    label = "Track"', LABEL_PURPLE),
            ('    identity = FieldIdentity("id")', KEY_BLUE),
            ('    layout = Folder("track.yaml")', GREEN),
        ],
    )

    legend = (
        (LABEL_PURPLE, "label", "from each manifest that", "matches the folder"),
        (KEY_BLUE, "key", "from the field the", "manifest names"),
        (
            GREEN,
            "layout",
            "a folder that directly holds the marker is one node,",
            "with the fields of the marker and of each part",
        ),
        (
            EDGE_ORANGE,
            "relationship",
            "from the nesting alone: the track's folder",
            "lies inside the refuge's",
        ),
    )

    for index, (color, term, first, second) in enumerate(legend):
        x, text_x = ((40, 94), (264, 358))[index // 2]
        y = 490 + 42 * (index % 2)
        d.dot(x, y - 4, radius=5, fill=color, stroke=color)
        d.small(x + 14, y, term, color=color, weight=600, anchor="start")
        d.small(text_x, y, first, anchor="start")
        d.small(text_x, y + 18, second, anchor="start")

    d.icon("cog", 675, 249, size=24, color=INK)
    d.arrow([(658, 299), (714, 299)], label="compile", label_at=(687, 289))

    d.zone(716, 20, 244, 558, "In the graph", tone="graph", icon="neo4j")
    d.line([(808, 122), (808, 178)], color=GREEN, width=1.5)
    _two_line_node(d, 776, 122, ("refuge-", "quillbrook"), ":Refuge")
    d.box(788, 178, 160, 151, stroke=GREEN, radius=8)
    d.small(800, 196, "the fields of both files", color=GREEN, weight=600, anchor="start")
    d.code(800, 215, "id, name")
    d.code(800, 232, "opened")
    _note_bracket(d, 800, 248, 1)
    d.small(812, 248, "the text", anchor="start")
    d.code(862, 248, "1987-05-02")
    d.code(800, 267, "phone")
    d.code(800, 284, "address_street")
    d.code(800, 301, "address_village")
    _note_bracket(d, 800, 317, 2)
    d.code(812, 317, "flatten")
    d.small(869, 317, "gives both", anchor="start")

    d.arrow([(776, 168), (776, 405)], color=EDGE_ORANGE)
    d.code(786, 372, "CONTAINS", EDGE_ORANGE)
    d.line([(808, 452), (808, 508)], color=GREEN, width=1.5)
    _two_line_node(d, 776, 452, ("track-", "otter-loop"), ":Track")
    d.box(788, 508, 160, 44, stroke=GREEN, radius=8)
    d.small(800, 526, "the fields of the marker", color=GREEN, weight=600, anchor="start")
    d.code(800, 543, "id, length_km, name")

    d.icon("file-pen-line", 40, 590, size=20, color=INK)
    d.small(68, 605, "One line on Tracks names the relationship HAS_TRACK:", anchor="start")
    d.code(390, 605, 'parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent")]')

    return d


"""
The colours of the releases in complete_use_pipeline. A line of small print
is given with the colour of the release that brings what it says, and with
MUTED for what 0.2.2 does already. The underline of an icon repeats the
colours of its lines.
"""

FIRST_RELEASE = KEY_BLUE
SECOND_RELEASE = EDGE_ORANGE
SECOND_OR_NEXT = LABEL_PURPLE

ReleaseLines = tuple[tuple[str, str], ...]


def _release_colors(lines: ReleaseLines) -> list[str]:
    """The release colours among the lines, each once, in their order."""
    colors: list[str] = []

    for _, color in lines:
        if color != MUTED and color not in colors:
            colors.append(color)

    return colors


def _underline(
    d: Diagram,
    left: float,
    y: float,
    colors: list[str],
    width: float = 44,
) -> None:
    """A thick line from left over the width, in one piece for each colour."""
    gap = 3
    each = (width - gap * (len(colors) - 1)) / max(len(colors), 1)

    for index, color in enumerate(colors):
        start = left + (each + gap) * index
        d.line([(start, y), (start + each, y)], color=color, width=4)


def _part(
    d: Diagram,
    cx: float,
    top: float,
    icon: str,
    labels: tuple[str, ...],
    lines: ReleaseLines,
    mono: bool = True,
) -> None:
    """A part of the compiler or of the database: the icon centred on cx,
    underlined in the colours of its releases, its name, and the lines of
    small print."""
    d.icon(icon, cx - 22, top, size=44, color=INK)
    _underline(d, cx - 22, top + 51, _release_colors(lines))

    for index, label in enumerate(labels):
        d.text(cx, top + 73 + 16 * index, label, weight=600, mono=mono)

    for index, (content, color) in enumerate(lines):
        d.small(cx, top + 75 + 16 * (len(labels) + index), content, color=color)


def _beside(
    d: Diagram,
    x: float,
    top: float,
    icon: str,
    label: str,
    lines: ReleaseLines,
    mono: bool = True,
) -> None:
    """A command or a program: the icon at x, underlined in the colours of
    its releases, and to its right the name on the height of the icon's
    middle, over the lines of small print."""
    d.icon(icon, x, top, size=44, color=INK)
    _underline(d, x, top + 51, _release_colors(lines))
    d.text(x + 58, top + 27, label, weight=600, anchor="start", mono=mono)

    for index, (content, color) in enumerate(lines):
        d.small(x + 58, top + 49 + 16 * index, content, color=color, anchor="start")


def complete_use_pipeline() -> Diagram:
    d = Diagram(
        "complete-use-pipeline",
        980,
        620,
        "Under GraphRules, gse plan takes a commit from the git repository through gitio.py, "
        "the reader read_document, the finding of sources, the manifests of loader.py and "
        "manifest.py and the engine with its store to plan.py, which writes plan.json in plan "
        "format 2; gse apply loads the plan into Neo4j in one transaction, gse load plans and "
        "applies in batches and several transactions, gse check compares the loaded graph "
        "with the ledger's commit, and another program also writes the database. Colours give "
        "the release of each part: the first brings the reader, the sources, GraphRules with "
        "layout and project, facts per source, plan format 2, the rules id and compile "
        "version on the ledger, and gse apply and gse check for a graph that graphstage alone "
        "writes; the second brings the walk of two trees, the move to the next commit, gse "
        "load, the load mark, the other writer and the check beside it; the store and gse "
        "prune come with the second or the next.",
    )

    d.zone(20, 20, 940, 208, "gse plan <from> <to>", tone="plain", icon="terminal", mono=True)
    d.small(236, 47, "from a commit to a plan, under GraphRules", anchor="start")
    legend = (
        (510, FIRST_RELEASE, "First release"),
        (630, SECOND_RELEASE, "Second release"),
        (768, SECOND_OR_NEXT, "With the second, or next"),
    )

    for x, color, term in legend:
        _underline(d, x, 43, [color], width=20)
        d.small(x + 26, 47, term, color=color, weight=600, anchor="start")

    compile_row = [
        (
            86,
            "git",
            ("Git repository",),
            (
                ("a commit with", MUTED),
                ("data files and", MUTED),
                ("manifests/", MUTED),
            ),
            False,
        ),
        (
            201,
            "git-compare",
            ("gitio.py",),
            (
                ("a commit's tree", MUTED),
                ("a walk of two", SECOND_RELEASE),
                ("trees by ids", SECOND_RELEASE),
            ),
            True,
        ),
        (
            316,
            "yaml",
            ("The reader",),
            (
                ("read_document:", FIRST_RELEASE),
                ("nested documents,", FIRST_RELEASE),
                ("dates as text", FIRST_RELEASE),
            ),
            False,
        ),
        (
            431,
            "folder-tree",
            ("Finding sources",),
            (
                ("a data file,", FIRST_RELEASE),
                ("or a folder as", FIRST_RELEASE),
                ("one node", FIRST_RELEASE),
            ),
            False,
        ),
        (
            546,
            "python",
            ("loader.py", "manifest.py"),
            (
                ("GraphRules,", FIRST_RELEASE),
                ("layout, project", FIRST_RELEASE),
            ),
            True,
        ),
        (
            661,
            "cog",
            ("The engine",),
            (
                ("facts per source", FIRST_RELEASE),
                ("the move to the", SECOND_RELEASE),
                ("next commit", SECOND_RELEASE),
            ),
            False,
        ),
        (
            776,
            "database-zap",
            ("The store",),
            (
                ("in the folder", SECOND_OR_NEXT),
                ("cache= names", SECOND_OR_NEXT),
                ("gse prune", SECOND_OR_NEXT),
            ),
            False,
        ),
        (
            891,
            "json",
            ("plan.py",),
            (
                ("plan.json in", FIRST_RELEASE),
                ("plan format 2", FIRST_RELEASE),
            ),
            True,
        ),
    ]

    for cx, icon, labels, lines, mono in compile_row:
        _part(d, cx, 84, icon, labels, lines, mono=mono)

    for (cx, *_), (next_cx, *_) in zip(compile_row[:5], compile_row[1:6]):
        d.arrow([(cx + 32, 106), (next_cx - 32, 106)])

    d.arrow([(661, 80), (661, 70), (891, 70), (891, 80)])
    d.arrow([(693, 106), (744, 106)], dashed=True, color=SECOND_OR_NEXT)
    d.arrow([(808, 106), (859, 106)], dashed=True, color=SECOND_OR_NEXT)

    d.zone(20, 248, 940, 236, "Loading and checking", tone="plain", icon="terminal")
    d.small(216, 275, "from a plan to the database", anchor="start")
    _beside(
        d,
        40,
        294,
        "file-json",
        "gse apply plan.json",
        (
            ("for a graph that", FIRST_RELEASE),
            ("graphstage alone writes", FIRST_RELEASE),
        ),
    )
    d.arrow([(258, 316), (408, 316)])
    d.small(333, 308, "one transaction", color=FIRST_RELEASE)
    _beside(
        d,
        40,
        390,
        "package",
        "gse load",
        (
            ("one call that plans and applies,", SECOND_RELEASE),
            ("and finishes an interrupted load", SECOND_RELEASE),
        ),
    )

    for y in (396, 408, 420):
        d.arrow([(172, y), (408, y)])

    d.small(290, 388, "batches, several transactions", color=SECOND_RELEASE)

    d.box(410, 284, 250, 176)
    _part(
        d,
        484,
        298,
        "bookmark-check",
        ("Ledger",),
        (
            ("the applied commit", MUTED),
            ("rules id and", FIRST_RELEASE),
            ("compile version", FIRST_RELEASE),
            ("a load mark", SECOND_RELEASE),
        ),
        mono=False,
    )
    _part(
        d,
        604,
        298,
        "neo4j",
        ("Neo4j",),
        (
            ("nodes and", MUTED),
            ("relationships", MUTED),
        ),
        mono=False,
    )

    _beside(
        d,
        730,
        294,
        "scale",
        "gse check",
        (
            ("the loaded graph against", FIRST_RELEASE),
            ("the ledger's commit", FIRST_RELEASE),
            ("beside other writers", SECOND_RELEASE),
        ),
    )
    d.arrow([(662, 316), (722, 316)], label="reads")
    _beside(
        d,
        730,
        390,
        "cpu",
        "Other writer",
        (
            ("another program that", SECOND_RELEASE),
            ("also writes the database", SECOND_RELEASE),
        ),
        mono=False,
    )
    d.arrow([(722, 412), (662, 412)], label="writes")

    d.icon("shield-check", 40, 504, size=24, color=INK)
    d.small(
        76,
        521,
        "A repository without a GraphRules class compiles to the same graph and the same plan "
        "as in 0.2.2, apart from the fixes for every repository.",
        anchor="start",
    )
    d.icon("key-round", 40, 538, size=24, color=INK)
    d.small(
        76,
        555,
        "The first release compiles and plans a commit that declares a lookup or other writers, "
        "and loads none: the shared database comes with the second.",
        anchor="start",
    )
    d.icon("database-zap", 40, 572, size=24, color=INK)
    d.small(
        76,
        589,
        "The store is one sqlite file per cache folder, and with it a new process starts "
        "without a compile from nothing.",
        anchor="start",
    )

    return d


# The pale fill of what graphstage writes, which Diagram.node gives a node.
SKY = "#ddf4ff"


def _bar_node(
    d: Diagram,
    cx: float,
    top: float,
    key: str,
) -> None:
    """A graph node whose key is too long for a circle: a rounded bar 32 high
    that holds the key, centred on cx."""
    w = 24 + 7.3 * len(key)
    d.box(cx - w / 2, top, w, 32, fill=SKY, stroke=KEY_BLUE, radius=16)
    d.small(cx, top + 20, key, color=KEY_BLUE, weight=600, mono=True)


def shared_database() -> Diagram:
    d = Diagram(
        "shared-database",
        980,
        560,
        "gse load, on a commit of the data repository, and another program write to one Neo4j "
        "database, where every writer finds a node by the lookup label Entity and the lookup "
        "property id: graphstage writes the node refuge-quillbrook with the labels Entity, "
        "_Staged and Refuge, the relationship MANAGED_BY with _staged: true and the ledger with "
        "its commit and load mark, and the other writer writes the declared properties "
        "grid_cell and region_ids on that node and the relationship NEAR with derived: true. A "
        "load deletes another writer's node under a key that gets a source, and a relationship "
        "that carries neither mark on a node that a load deletes stops the load.",
    )

    d.zone(20, 20, 210, 404, "graphstage", tone="tool", icon="terminal")
    d.tile(88, 110, "git", "Data repository", ("a commit",))
    d.tile(
        180,
        110,
        "square-terminal",
        "gse load",
        ("plans and", "applies"),
        mono=True,
        color=KEY_BLUE,
    )
    d.arrow([(114, 132), (154, 132)])

    d.zone(764, 20, 196, 404, "The other writer", tone="repo")
    d.tile(862, 110, "cog", "Another program", ("writes what it computes",), color=EDGE_ORANGE)

    d.zone(250, 20, 494, 404, "One Neo4j database", tone="graph", icon="neo4j")
    d.icon("key-round", 468, 33, size=18, color=INK)
    d.code(494, 47, 'lookup = Lookup("Entity", "id")')

    d.box(266, 62, 462, 148, fill=SKY, stroke=KEY_BLUE, radius=14)
    d.dot(287, 80, radius=6, fill=SKY, stroke=KEY_BLUE)
    d.text(301, 85, "A node of graphstage's", weight=600, anchor="start")
    rows = [
        (108, ":Entity"),
        (125, ":_Staged"),
        (142, ":Refuge"),
        (165, 'id: "refuge-quillbrook"'),
        (182, '_key: "refuge-quillbrook"'),
        (199, 'name: "Quillbrook Preserve"'),
    ]

    for y, line in rows:
        d.code(280, y, line, KEY_BLUE)

    for x, y, part in ((352, 108, "lookup label"), (458, 165, "lookup property")):
        d.icon("key-round", x, y - 13, size=16, color=INK)
        d.small(x + 20, y, part, anchor="start")

    d.small(352, 125, "on every node that graphstage makes", anchor="start")
    d.small(352, 142, "label of its manifest", anchor="start")

    d.box(586, 92, 130, 106, fill=FILLS[EDGE_ORANGE], stroke=EDGE_ORANGE, radius=8)
    d.code(600, 116, "grid_cell: …", EDGE_ORANGE)
    d.code(600, 133, "region_ids: …", EDGE_ORANGE)
    d.small(600, 164, "declared in", anchor="start")
    d.code(600, 181, "OtherWriters")

    d.arrow([(206, 132), (264, 132)], color=KEY_BLUE)
    d.arrow([(240, 132), (240, 362), (264, 362)], color=KEY_BLUE)
    d.arrow([(240, 228), (338, 228)], color=KEY_BLUE)
    d.arrow([(836, 132), (718, 132)], color=EDGE_ORANGE)
    d.arrow([(754, 132), (754, 228), (653, 228)], color=EDGE_ORANGE)

    for x, y, color in ((240, 132, KEY_BLUE), (240, 228, KEY_BLUE), (754, 132, EDGE_ORANGE)):
        d.dot(x, y, radius=2, fill=color, stroke=color)

    d.arrow([(340, 210), (340, 264)], color=KEY_BLUE)
    d.code(350, 232, "MANAGED_BY", KEY_BLUE)
    d.chip(405, 250, "_staged: true", fill=SKY, color=KEY_BLUE)
    _bar_node(d, 340, 266, "agency-fernhollow")

    d.arrow([(651, 210), (651, 264)], color=EDGE_ORANGE)
    d.small(641, 232, "NEAR", color=EDGE_ORANGE, weight=600, anchor="end", mono=True)
    d.chip(586, 250, "derived: true", fill=FILLS[EDGE_ORANGE], color=EDGE_ORANGE)
    _bar_node(d, 651, 266, "track-otter-loop")

    d.box(266, 316, 462, 92, fill=SKY, stroke=KEY_BLUE)
    d.icon("bookmark-check", 280, 326, size=22, color=KEY_BLUE)
    d.text(310, 342, "Ledger", weight=600, anchor="start")
    d.code(364, 342, ":_StagingMeta", KEY_BLUE)
    d.code(478, 342, "applied_ref", KEY_BLUE)
    d.small(566, 342, "the commit it records", anchor="start")
    d.small(310, 364, "A load in several transactions adds the load mark:", anchor="start")
    d.small(310, 381, "loading_from, loading_ref, loading_rules,", anchor="start", mono=True)
    d.small(
        310,
        398,
        "loading_compile_version, loading_id, loading_step",
        anchor="start",
        mono=True,
    )

    d.dot(42, 256, radius=5, fill=KEY_BLUE, stroke=KEY_BLUE)
    d.small(54, 260, "graphstage writes", color=KEY_BLUE, weight=600, anchor="start")
    d.dot(44, 284, radius=6, fill=SKY, stroke=KEY_BLUE)
    d.small(62, 288, "its nodes, marked", anchor="start")
    d.code(62, 305, "_Staged", KEY_BLUE)
    d.arrow([(36, 329), (53, 329)], color=KEY_BLUE)
    d.small(62, 333, "its relationships, marked", anchor="start")
    d.code(62, 350, "_staged: true", KEY_BLUE)
    d.icon("bookmark-check", 36, 366, size=16, color=KEY_BLUE)
    d.small(62, 379, "the ledger", anchor="start")

    d.dot(786, 256, radius=5, fill=EDGE_ORANGE, stroke=EDGE_ORANGE)
    d.small(798, 260, "The other writer writes", color=EDGE_ORANGE, weight=600, anchor="start")
    d.box(780, 278, 16, 12, fill=FILLS[EDGE_ORANGE], stroke=EDGE_ORANGE, radius=3)
    d.small(806, 288, "its declared properties", anchor="start")
    d.arrow([(780, 312), (797, 312)], color=EDGE_ORANGE)
    d.small(806, 316, "its relationships, marked", anchor="start")
    d.code(806, 333, "derived: true", EDGE_ORANGE)

    notes = [
        (
            "key-round",
            "Every writer finds a node by the lookup label and property: every node carries "
            "Entity and holds its key in id, as text.",
        ),
        (
            "trash-2",
            "A load deletes another writer's node under a key that gets a source, and that writer "
            "writes again what it still knows.",
        ),
        (
            "ban",
            "A relationship that carries neither mark, on a node that a load deletes, stops the "
            "load with ForeignRelationships, which lists it as data.",
        ),
    ]

    for index, (icon, content) in enumerate(notes):
        y = 444 + 34 * index
        d.icon(icon, 40, y, size=24, color=INK)
        d.small(76, y + 17, content, anchor="start")

    return d


DIAGRAMS = [
    overview,
    files_to_graph,
    pipeline,
    oracle,
    apply_transaction,
    dev_environment,
    test_suite,
    fixture_history,
    compile_modes,
    docs_site,
    shared_code_second_name,
    shared_code_one_process,
    shared_code_name_kept,
    shared_code_name_removed,
    shared_code_class_owner,
    shared_code_subclass_only,
    shared_code_stands_for,
    shared_code_names_option_1,
    shared_code_names_option_2,
    shared_code_names_option_3,
    shared_code_names_option_4,
    shared_code_names_option_5,
    shared_code_names_option_6,
    shared_code_class_option_1,
    shared_code_class_option_2,
    shared_code_class_option_3,
    shared_code_class_option_4,
    shared_code_class_option_5,
    folder_nodes,
    complete_use_pipeline,
    shared_database,
]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for build in DIAGRAMS:
        diagram = build()
        path = OUT_DIR / f"{diagram.name}.svg"
        path.write_text(diagram.svg(), encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
