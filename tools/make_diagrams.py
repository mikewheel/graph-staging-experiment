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
