"""Rules with every declaration of graphstage and every option of one."""

from datetime import date

from graphstage import (
    EdgeRule,
    FieldIdentity,
    File,
    Folder,
    GraphRules,
    Ignored,
    Label,
    NodeManifest,
    ParentEdge,
    Part,
    PathIdentity,
    any_of,
)
from refuge_rules import Record


class Graph(GraphRules):
    ignore_paths = ("lookups/**",)
    nesting = ParentEdge("LIES_IN", start="child")
    node_labels = ("Seasonal", "Mapped")
    foreign_relationships = "detach"
    relationship_types = (
        "BORDERS",
        "CONTACT",
        "CROSSES",
        "FOLLOWS",
        "HAS_TRACK",
        "IN_REGION",
        "LIES_IN",
        "MANAGED_BY",
        "NEAR",
        "STANDS_AT",
        "SUPPLIES",
        "WARDEN",
        "WORKS_FOR",
    )


class Regions(NodeManifest):
    labels = ("Region", "Shore")
    identity = PathIdentity()
    layout = File()

    def matches(self, ctx):
        return ctx.path.startswith("regions/")


class Agencies(Record):
    label = "Agency"
    folder = "agencies"


class People(Record):
    label = "Person"
    folder = "people"
    edges = [EdgeRule("works_for", "WORKS_FOR", target="graph")]

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("born", date.fromisoformat(ctx.data()["born"]))


class Guided(NodeManifest):
    """One more label for some records of another kind."""

    label = "Guided"

    def matches(self, ctx):
        return "guides_since" in ctx.data()


class Refuges(NodeManifest):
    label = "Refuge"
    identity = FieldIdentity("id")
    layout = Folder(
        "refuge.yaml",
        Part("contact.yaml", optional=True),
        Part("sources.yaml", optional=True, into="sources"),
        Ignored("history.yaml"),
    )
    edges = [
        EdgeRule("region", "IN_REGION", target=Regions),
        EdgeRule("near", "NEAR", target=Label("Refuge"), on_missing="defer", position_as="position"),
        EdgeRule("supplier", "SUPPLIES", target=any_of(Agencies, Label("Person")), incoming=True),
        EdgeRule("managers", "MANAGED_BY", key_from="agency", props_from=("role", "since")),
        EdgeRule("links", type_from="type", key_from="to", props_from={"share": "part"}),
        EdgeRule("contact.office.person", "CONTACT"),
    ]
    flatten = {"address": "", "contact": "contact_"}
    ignore_fields = ("notes", "address.floor", "sources[].checked")

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("sources", [
            source["url"]
            for source in ctx.data().get("sources", ())
        ] or ["none"])

        if ctx.exists(f"maps/{ctx.data()['id']}.txt"):
            node.label("Mapped", at="id")


def place_of(ctx, parent):
    return {"track": parent.key, "is_guidepost": "Seasonal" in parent.labels}


class Tracks(NodeManifest):
    label = "Track"
    identity = FieldIdentity("number", within_parent=True)
    layout = any_of(File(), Folder("track.yaml"))
    parent_edges = [ParentEdge("HAS_TRACK", parent=Refuges, start="parent", props={"state": "open"})]
    parent_required = True
    flatten = ("surface",)

    def matches(self, ctx):
        return "/tracks/" in ctx.path and "/signs/" not in ctx.path

    def project(self, ctx, node):
        super().project(ctx, node)
        record = ctx.data()
        node.set("length_miles", round(record["length_km"] / 1.609, 1), at="length_km")
        node.set("bytes", len(ctx.raw()))

        if record["length_km"] <= 0:
            node.problem("a track has a length above zero", at="length_km", code="NO_LENGTH")

        if record.get("seasonal") is True:
            node.label("Seasonal")

        for number, fork in enumerate(record.get("forks", ())):
            node.refer(
                "CROSSES",
                f"{ctx.parent.key}/{fork['number']}",
                target=Label("Track"),
                props={"at_km": fork["at_km"]},
                on_missing="defer",
                at=f"forks[{number}]",
            )

        if "after" in record:
            node.refer("FOLLOWS", record["after"], incoming=False)


class Signs(Record):
    label = "Sign"
    parent_edges = [ParentEdge("STANDS_AT", parent=Label("Track"), start="child", props=place_of)]

    def matches(self, ctx):
        return "/signs/" in ctx.path

    def project(self, ctx, node):
        super().project(ctx, node)
        node.set("beside", len(ctx.children(ctx.path.rpartition("/")[0])) - 1)
        node.set("is_at", ctx.parent.path)
