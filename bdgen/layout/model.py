"""The layout data model: board, placements, routes, and the pad graph.

This is the layout counterpart to :mod:`bdgen.model`.  ``Design`` says what is
connected to what; ``Layout`` says where it all is.  The two are kept apart on
purpose -- a design is valid without a layout, and one design can carry several
candidate layouts, which is exactly what a Pareto-front placer produces.

Coordinates are millimetres, origin at the top-left of the board outline, ``y``
increasing downwards.  That is the KiCad PCB convention, so a ``Layout`` writes
out without a second transform, and a KiCad file reads in without one either.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from bdgen.layout import geometry as geo
from bdgen.layout.geometry import Box


#: Rotations a pick-and-place machine and a fabricator both take for granted.
#: Ngo's chromosome encodes exactly these four as a 2-bit field, and there is
#: no reason to allow more: an arbitrary angle buys a percent of wirelength and
#: costs the assembler a rotational-offset calibration per part.
ROTATIONS = (0.0, 90.0, 180.0, 270.0)

TOP = "top"
BOTTOM = "bottom"


@dataclass
class Placement:
    """Where one instance sits.

    ``x``/``y`` locate the *footprint origin*, not the courtyard centre, because
    that is what the KiCad file stores and what the pad offsets are relative to.
    """
    ref: str
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    side: str = TOP
    #: a locked placement is an input, not an output -- board-edge connectors,
    #: mounting holes, anything with a mechanical contract
    locked: bool = False
    cluster: int = -1
    note: str = ""

    @property
    def flipped(self) -> bool:
        return self.side == BOTTOM

    def copy(self) -> "Placement":
        return Placement(self.ref, self.x, self.y, self.rotation, self.side,
                         self.locked, self.cluster, self.note)

    def as_dict(self) -> dict:
        return {"ref": self.ref, "x": round(self.x, 4), "y": round(self.y, 4),
                "rotation": self.rotation, "side": self.side,
                "locked": self.locked, "cluster": self.cluster}


@dataclass
class Board:
    """The outline and the space available inside it.

    ``margin_mm`` is the keep-clear from the board edge: routing and courtyards
    both have to stay inside it, because a panel rail and a router bit do not
    care which.
    """
    width_mm: float
    height_mm: float
    margin_mm: float = 2.0
    layers: int = 4
    #: Whether the fabricator will do filled-and-capped via-in-pad. It belongs
    #: on the board rather than in the stackup because it is a *process*
    #: choice, and it changes what the layer count has to be: with via-in-pad
    #: a ball drops straight to any layer instead of needing a dogbone and a
    #: routing channel, so the "one escaped row per signal layer" model that
    #: sized this stackup stops applying. See bdgen.layercount and D-024.
    via_in_pad: bool = False
    origin_note: str = ""
    #: Clear height inside the enclosure above the board, if one is declared.
    #: ``None`` means "not declared" -- checked by ``layout.enclosure_height``,
    #: which is silent when this is ``None`` rather than assuming any value.
    enclosure_height_mm: float = None

    @property
    def area(self) -> float:
        return self.width_mm * self.height_mm

    @property
    def usable(self) -> Box:
        m = self.margin_mm
        return Box(m, m, self.width_mm - m, self.height_mm - m)

    def inside(self, box: Box) -> bool:
        return self.usable.contains(box)

    def as_dict(self) -> dict:
        return {"width_mm": self.width_mm, "height_mm": self.height_mm,
                "margin_mm": self.margin_mm, "layers": self.layers,
                "origin": self.origin_note}


@dataclass
class Segment:
    """One routed trace segment on one layer."""
    net: str
    layer: str
    x0: float
    y0: float
    x1: float
    y1: float
    width_mm: float = 0.15

    @property
    def length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass
class Via:
    net: str
    x: float
    y: float
    drill_mm: float = 0.2
    pad_mm: float = 0.45
    from_layer: str = "F.Cu"
    to_layer: str = "B.Cu"
    #: "signal" for a layer transition, "stitch" for a plane-to-plane tie that
    #: gives return current somewhere to go at that transition, "fanout" for a
    #: fine-pitch escape via placed by :mod:`bdgen.layout.fanout` before any
    #: routing, "plane" for a pad-to-plane connection via placed by
    #: :mod:`bdgen.layout.planevia` after it.  The four are counted separately
    #: because they answer different questions: how much the router paid for
    #: layer changes, how much of the return path it repaired, how much of the
    #: board was spoken for before it started, and whether the power
    #: distribution the pours draw is actually joined to anything.
    kind: str = "signal"


@dataclass
class RouteResult:
    """What the router managed, and what it did not."""
    segments: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    routed_nets: list = field(default_factory=list)
    failed_nets: list = field(default_factory=list)
    net_length: dict = field(default_factory=dict)
    net_vias: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    #: the final routing grid, for diagnostics that must see exactly what
    #: the router saw (uncapped reach tests, plane-via post-mortems); not
    #: serialised, not compared
    grid: object = field(default=None, repr=False, compare=False)

    @property
    def completion(self) -> float:
        total = len(self.routed_nets) + len(self.failed_nets)
        return len(self.routed_nets) / total if total else 1.0

    def summary(self) -> dict:
        return {
            "routed_nets": len(self.routed_nets),
            "failed_nets": len(self.failed_nets),
            "completion": round(self.completion, 4),
            "segments": len(self.segments),
            "vias": len(self.vias),
            "signal_vias": sum(1 for v in self.vias if v.kind == "signal"),
            "stitch_vias": sum(1 for v in self.vias if v.kind == "stitch"),
            "fanout_vias": sum(1 for v in self.vias if v.kind == "fanout"),
            #: pad-to-plane connection vias -- see bdgen.layout.planevia.
            #: Counted apart from the other three because they answer a
            #: question `completion` cannot: a plane net is never routed, so
            #: nothing else on this object reports whether the power
            #: distribution exists.
            "plane_vias": sum(1 for v in self.vias if v.kind == "plane"),
            "routed_length_mm": round(sum(s.length for s in self.segments), 2),
        }


@dataclass
class Layout:
    """A design plus positions plus (optionally) routes."""
    design_name: str
    board: Board
    placements: dict = field(default_factory=dict)   # ref -> Placement
    clusters: dict = field(default_factory=dict)     # cluster id -> [refs]
    routes: RouteResult = None
    metrics: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    stage: str = "empty"

    # -- construction -----------------------------------------------------
    def place(self, ref: str, x: float, y: float, rotation: float = 0.0,
              side: str = TOP, locked: bool = False) -> Placement:
        p = Placement(ref, x, y, rotation, side, locked)
        self.placements[ref] = p
        return p

    def copy(self) -> "Layout":
        out = Layout(self.design_name, self.board,
                     {k: v.copy() for k, v in self.placements.items()},
                     {k: list(v) for k, v in self.clusters.items()},
                     self.routes, dict(self.metrics), dict(self.provenance),
                     self.stage)
        return out

    # -- serialisation ----------------------------------------------------
    def to_dict(self) -> dict:
        d = {
            "design": self.design_name,
            "stage": self.stage,
            "board": self.board.as_dict(),
            "metrics": self.metrics,
            "provenance": self.provenance,
            "clusters": {str(k): v for k, v in sorted(self.clusters.items())},
            "placements": [p.as_dict() for p in sorted(
                self.placements.values(), key=lambda q: q.ref)],
        }
        if self.routes is not None:
            d["routing"] = self.routes.summary()
            d["failed_nets"] = list(self.routes.failed_nets)
        return d

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)


# --------------------------------------------------------------------------
# The pad graph -- the object every cost function actually reads
# --------------------------------------------------------------------------

@dataclass
class PadRef:
    """One pad of one instance, with its footprint-local offset resolved."""
    ref: str
    pin: str
    local_x: float
    local_y: float
    through: bool
    pad_w: float = 0.0
    pad_h: float = 0.0
    #: the physical copy's own declared copper layers, e.g. ("B.Cu","B.Mask").
    #: Empty when unknown (a pin the footprint does not have at all), which
    #: the router treats as "no opinion" and falls back to the footprint's
    #: placement side -- see route.RouteGrid._layers_for.
    layers: tuple = ()
    #: the pad's own local rotation within the footprint, in degrees --
    #: independent of the footprint instance's placement rotation.  A pad
    #: authored rotated 90 degrees in its own frame (an edge-launch SMA's
    #: elongated signal pad, drawn long-ways relative to the footprint origin)
    #: needs its width and height swapped for exactly the same reason a
    #: 90-degree *instance* rotation does; see route.RouteGrid._layers_for and
    #: _mark_obstacles for where this was missing entirely.
    rotation: float = 0.0
    #: the pad's copper shape as the footprint declares it -- "rect",
    #: "roundrect", "circle", "oval", "custom".  Carried because a pad's
    #: *bounding box* is not its copper: a route terminating in the corner of
    #: a roundrect or on the corner of a circle lands off the land, and the
    #: only symptom is a `track_dangling` on an otherwise routed net.  See
    #: route.RouteGrid.terminal.
    shape: str = "rect"


class LayoutContext:
    """Precomputed geometry and connectivity for one design.

    Built once, then read by the clusterer, every placer, the legaliser, the
    router and the rules.  The point is that all of them agree on the numbers:
    if the placer optimises against a different pad position than the router
    uses, the placer is optimising a fiction.

    Nets carrying no useful placement signal are separated out rather than
    dropped.  A 200-node ground net exerts an attraction between every pair of
    parts on the board, which is both meaningless (the return path is a plane,
    not a trace) and numerically dominant.  RL_PCB's ``ignore_power_nets`` and
    Petrusenko's inverse-net-size edge weighting are two answers to the same
    problem; this keeps both available.
    """

    #: nets above this many nodes are treated as plane-served, not routed
    PLANE_NET_NODES = 12

    def __init__(self, design, board: Board = None,
                 ignore_power: bool = True):
        self.design = design
        self.ignore_power = ignore_power
        self.refs = sorted(design.instances)
        self.index = {r: i for i, r in enumerate(self.refs)}

        self.geom: dict = {}
        self.keepout: dict = {}
        self.pads: dict = {}
        #: ``ref -> (height_mm, source)``. ``source`` is "declared" (the
        #: instance's own ``attributes["height_mm"]``), "table" (the cached
        #: footprint's package-family lookup) or "unknown". Resolved per
        #: instance, not on the cached :class:`FootprintGeom`, because that
        #: object is shared across every instance of the same footprint and a
        #: declared override must not leak from one instance to its siblings.
        self.height: dict = {}
        for ref in self.refs:
            inst = design.instances[ref]
            fp = inst.footprint or inst.part.footprint
            g = geo.load(fp)
            self.geom[ref] = g
            self.keepout[ref] = g.keepout
            self.pads[ref] = {p.number: p for p in g.pads}
            declared = inst.attributes.get("height_mm")
            if declared is not None:
                self.height[ref] = (float(declared), "declared")
            else:
                self.height[ref] = (g.height_mm, g.height_source)

        self.board = board or default_board(self)

        # -- connectivity -------------------------------------------------
        self.net_pads: dict = {}       # net -> [PadRef]
        self.plane_nets: set = set()
        self.power_nets: set = set()
        for name, net in design.nets.items():
            if net.is_power or net.net_class == "power":
                self.power_nets.add(name)
            refs = {c.ref for c in net.connections}
            if len(net.connections) >= self.PLANE_NET_NODES and (
                    name in self.power_nets or _looks_like_ground(name)):
                self.plane_nets.add(name)
            if len(refs) < 2:
                continue
            pads = []
            for c in net.connections:
                pd = self.pads.get(c.ref, {}).get(c.pin)
                if pd is None:
                    # a pin the netlist knows and the footprint does not: a
                    # symbol/footprint pin-count mismatch.  Recorded, not
                    # silently skipped -- layout.pad_missing reports it.
                    pads.append(PadRef(c.ref, c.pin, 0.0, 0.0, False))
                else:
                    pads.append(PadRef(c.ref, c.pin, pd.x, pd.y, pd.through,
                                       pd.w, pd.h, pd.layers, pd.rotation,
                                       getattr(pd, "shape", "rect")))
            self.net_pads[name] = pads

        #: nets a placer should actually optimise for
        self.signal_nets = [n for n in sorted(self.net_pads)
                            if n not in self.plane_nets
                            and not (ignore_power and n in self.power_nets)]
        self.routable_nets = [n for n in sorted(self.net_pads)
                              if n not in self.plane_nets]

        self.movable = [r for r in self.refs]
        self.area = {r: max(self.keepout[r].area, 1e-6) for r in self.refs}

    # -- geometry queries -------------------------------------------------
    def keepout_box(self, p: Placement) -> Box:
        return geo.rotated_box(self.keepout[p.ref], p.x, p.y, p.rotation,
                               p.flipped)

    def pad_xy(self, p: Placement, pad: PadRef) -> tuple:
        return geo.transform(pad.local_x, pad.local_y, p.x, p.y, p.rotation,
                             p.flipped)

    def missing_pads(self) -> list:
        out = []
        for name, pads in self.net_pads.items():
            for pd in pads:
                if pd.pin not in self.pads.get(pd.ref, {}):
                    out.append((name, pd.ref, pd.pin))
        return out

    def estimated_footprints(self) -> list:
        seen = {}
        for ref, g in self.geom.items():
            if g.provenance != "kicad_mod":
                seen.setdefault(g.name, []).append(ref)
        return sorted(seen.items())

    def total_courtyard_area(self) -> float:
        return sum(self.keepout[r].area for r in self.refs)

    def utilisation(self, board: Board = None) -> float:
        b = board or self.board
        return self.total_courtyard_area() / max(b.usable.area, 1e-9)


def _looks_like_ground(name: str) -> bool:
    n = name.upper()
    return n in ("GND", "GNDA", "AGND", "DGND", "GNDD", "PGND", "VSS",
                 "GND_A", "GND_D", "EARTH") or n.startswith("GND")


def default_board(ctx: LayoutContext, utilisation: float = 0.35,
                  aspect: float = 1.0) -> Board:
    """A board just large enough for the parts at a target utilisation.

    Only used when a design declares no outline.  0.35 is deliberately loose:
    Cheng's benchmark set runs 0.10 to 0.79 and the low-utilisation designs are
    the ones that route, and a placer given no room produces a legalisation
    failure rather than a bad layout, which is harder to read.  The number is
    recorded in ``Board.origin_note`` so it is never mistaken for a
    requirement.
    """
    need = ctx.total_courtyard_area() / max(utilisation, 0.01)
    h = math.sqrt(need / max(aspect, 0.01))
    w = need / max(h, 0.01)
    w = 5.0 * math.ceil(w / 5.0)
    h = 5.0 * math.ceil(h / 5.0)
    return Board(w, h, origin_note=(
        "derived: courtyard area %.0f mm2 at %.0f%% utilisation, not a "
        "mechanical requirement" % (ctx.total_courtyard_area(),
                                    100 * utilisation)))
