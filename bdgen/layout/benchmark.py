"""Read a human-laid-out ``.kicad_pcb`` back in, to get a human baseline.

Every placement paper in this area is validated the same way: against a
layout a person did.  Cheng, Ho & Holtz compare their net-separation placer
with manual layouts on 14 boards; Ngo compares his genetic placer against a
commercial one.  This project had neither -- one design, scored against
nothing, by the same cost functions the placer was minimising.  A placer that
scores well only on the objective it descends has demonstrated that gradient
descent works, not that the objective is worth descending.

So this module runs the comparison the other way round.  It reads an
*existing* board that a human routed and shipped, rebuilds it as a
:class:`bdgen.layout.model.Layout`, and scores it with
:mod:`bdgen.layout.cost` -- the identical code path, the identical pad
positions, the identical courtyards.  Any number our placer produces can then
be quoted as a ratio against a person's, which is the only form in which such
a number means anything.

Three things make this honest rather than decorative:

* **The same geometry source.**  Courtyards come from the installed
  ``.kicad_mod`` via :func:`bdgen.layout.geometry.load`, which is where the
  placer gets its own.  When a board names a footprint the local library does
  not have, the courtyard is recovered from the ``F.CrtYd`` graphics embedded
  in the board file itself -- and which source was used is counted per board,
  so a utilisation figure is never quoted over guessed dimensions.

* **The same coordinates.**  ``Layout`` is board-relative, origin at the
  outline's top-left corner; a ``.kicad_pcb`` is in page coordinates.  See
  :func:`outline_of`.  A uniform translation leaves wirelength and overlap
  untouched, so getting it wrong is invisible in exactly the metrics being
  compared -- it shows up only as the whole board sitting outside its own
  outline.

* **Routed length, not just HPWL.**  HPWL is a lower bound on a *placement*;
  what a human actually delivers is copper.  :func:`routing_stats` reports the
  real routed length, via count and per-net-class breakdown, which is the one
  thing our unrouted output cannot fake.

**On the cost model's coupling to ``Design``.**  These boards have no bdgen
``Design``, and they do not need one: :class:`bdgen.layout.cost.PlacementState`
reads exactly five attributes off its context -- ``refs``, ``keepout``,
``signal_nets``, ``net_pads`` and ``board`` -- and touches ``ctx.design`` only
through the two opt-in features (``net_weights``, ``ownership``) that an
external board does not declare.  :class:`BoardContext` below therefore stands
in for :class:`~bdgen.layout.model.LayoutContext` without a ``Design``, and
``cost.py`` is used unmodified.  That is a good property of ``cost.py`` and it
is worth keeping: it is what makes a foreign board scoreable at all.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field

from bdgen import sexpr
from bdgen.layout import cost
from bdgen.layout import geometry as geo
from bdgen.layout.geometry import Box
from bdgen.layout.model import (BOTTOM, TOP, Board, Layout, PadRef,
                                Placement)

#: Board-edge keep-clear used when scoring a read-in board.  This is the
#: project ``Board`` default, kept deliberately so a human layout and ours are
#: measured against the same usable region.  It is *not* a claim about the
#: human board: a person routinely places a connector body 0.5 mm from the
#: edge on purpose, so a non-zero ``outside_mm2`` for a shipped board is a
#: difference in convention, not a fault.  Pass ``margin_mm=0.0`` to score
#: against the raw outline instead.
DEFAULT_MARGIN_MM = 2.0

#: Graphic tags that can carry board-outline geometry, at board level and
#: inside a footprint.  ``gr_curve``/``fp_curve`` are Beziers; only their
#: control points are read, which bounds the true curve.
_EDGE_TAGS = ("gr_line", "gr_arc", "gr_rect", "gr_poly", "gr_circle",
              "gr_curve", "fp_line", "fp_arc", "fp_rect", "fp_poly",
              "fp_circle", "fp_curve")

_FOOTPRINT_TAGS = ("footprint", "module")

_EDGE_LAYER = "Edge.Cuts"


# --------------------------------------------------------------------------
# What a .kicad_pcb contains
# --------------------------------------------------------------------------

@dataclass
class BoardPad:
    """One pad as the *board file* stores it.

    ``local_x``/``local_y`` are relative to the footprint origin and are
    **not** pre-rotated: KiCad writes a footprint's child geometry
    unrotated and bakes the placement angle only into each pad's own ``at``
    angle field.  Verified on ``hadesmicro``, where a 2x05 header placed at
    90 degrees still writes its pads at ``x = +/-1.95`` rather than swapping
    the axes.  That is what lets :func:`bdgen.layout.geometry.transform`
    reproduce the board position from these numbers.
    """
    number: str
    kind: str
    local_x: float
    local_y: float
    w: float
    h: float
    net_code: int = 0
    net: str = ""
    layers: tuple = ()

    @property
    def through(self) -> bool:
        return self.kind in ("thru_hole", "np_thru_hole")

    @property
    def electrical(self) -> bool:
        return self.kind != "np_thru_hole"


@dataclass
class FootprintRow:
    """One placed footprint: the reference, the library id, and the pose."""
    ref: str
    lib_id: str
    x: float
    y: float
    rotation: float
    layer: str = "F.Cu"
    value: str = ""
    pads: list = field(default_factory=list)
    #: the parsed node, kept so the courtyard embedded in the board file can
    #: be recovered when the local footprint library lacks the footprint
    node: list = None

    @property
    def side(self) -> str:
        return BOTTOM if str(self.layer).startswith("B") else TOP

    @property
    def on_grid(self) -> bool:
        """True when the angle is one of the four the placer can express."""
        return abs((self.rotation % 90.0 + 90.0) % 90.0) < 1e-6


@dataclass
class TrackSeg:
    """One routed copper segment or arc, in page coordinates."""
    net: str
    layer: str
    x0: float
    y0: float
    x1: float
    y1: float
    width: float = 0.0
    #: arc midpoint, when this came from a curved track
    mid: tuple = None

    @property
    def length(self) -> float:
        if self.mid is not None:
            return _arc_length((self.x0, self.y0), self.mid,
                               (self.x1, self.y1))
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass
class BoardVia:
    net: str
    x: float
    y: float
    size: float = 0.0
    drill: float = 0.0
    layers: tuple = ()
    kind: str = "through"


@dataclass
class PcbFile:
    """Everything read out of one ``.kicad_pcb``."""
    path: str
    version: int = 0
    generator: str = ""
    #: True for the pre-KiCad-6 format: ``module`` rather than ``footprint``,
    #: bare tokens rather than quoted strings, ``gr_arc`` centre-plus-angle
    legacy: bool = False
    copper_layers: tuple = ()
    nets: dict = field(default_factory=dict)      # code -> name
    footprints: list = field(default_factory=list)
    segments: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    net_classes: dict = field(default_factory=dict)  # class -> {net names}
    #: Edge.Cuts bounding box in *page* coordinates, or None
    edge_box: Box = None
    edge_source: str = ""
    root: list = None

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]

    @property
    def layer_count(self) -> int:
        return max(1, len(self.copper_layers))


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _str(v, default="") -> str:
    return default if v is None else str(v)


def read_pcb(path: str) -> PcbFile:
    """Parse one ``.kicad_pcb`` into a :class:`PcbFile`.

    Both dialects are handled from one code path, because the differences are
    small and local: KiCad 6+ writes ``footprint`` with quoted strings, KiCad 5
    writes ``module`` with bare tokens, and
    :func:`bdgen.sexpr.parse` already erases that distinction by returning
    ``Sym`` for a bare token and ``str`` for a quoted one -- both of which
    ``str()`` identically.  A rotation may be absent (``(at x y)``), which
    means zero, and it may be negative (``-90`` on ``cfchef``), which is the
    same orientation as 270.
    """
    text = open(path, encoding="utf-8", errors="replace").read()
    root = sexpr.parse_one(text)

    pcb = PcbFile(path=path, root=root)
    pcb.version = int(_num(sexpr.value(root, "version"), 0))
    pcb.generator = _str(sexpr.value(root, "generator")
                         or sexpr.value(root, "host"))
    # the format flipped module -> footprint at version 20211014; keying off
    # the node names rather than the version number means a hand-edited or
    # third-party file is classified by what it actually contains
    pcb.legacy = any(sexpr.head(c) == "module"
                     for c in root if isinstance(c, list))

    layers = sexpr.child(root, "layers") or []
    pcb.copper_layers = tuple(
        _str(row[1]) for row in layers[1:]
        if isinstance(row, list) and len(row) > 1
        and _str(row[1]).endswith(".Cu"))

    for node in sexpr.children(root, "net"):
        if len(node) > 1:
            code = int(_num(node[1], -1))
            pcb.nets[code] = _str(node[2] if len(node) > 2 else "")

    for node in root:
        if not isinstance(node, list):
            continue
        tag = sexpr.head(node)
        if tag in _FOOTPRINT_TAGS:
            row = _footprint_row(node, pcb.nets)
            if row is not None:
                pcb.footprints.append(row)
        elif tag == "segment":
            pcb.segments.append(_segment_row(node, pcb.nets))
        elif tag == "arc":
            pcb.segments.append(_segment_row(node, pcb.nets, arc=True))
        elif tag == "via":
            pcb.vias.append(_via_row(node, pcb.nets))

    pcb.net_classes = _net_classes(root)
    pcb.edge_box, pcb.edge_source = _edge_box(root)
    return pcb


def _footprint_row(node, nets: dict):
    """One ``footprint``/``module`` node to a :class:`FootprintRow`."""
    lib_id = _str(node[1] if len(node) > 1 else "")
    at = sexpr.child(node, "at")
    if at is None or len(at) < 3:
        # A footprint with no position is not placeable and must not be
        # silently defaulted to the origin, where it would sit on top of
        # everything else and poison overlap and HPWL alike.
        return FootprintRow(ref=_reference(node) or "", lib_id=lib_id,
                            x=float("nan"), y=float("nan"), rotation=0.0,
                            layer=_str(sexpr.value(node, "layer"), "F.Cu"),
                            node=node)
    rot = _num(at[3]) if len(at) > 3 else 0.0
    row = FootprintRow(
        ref=_reference(node) or _synthetic_ref(node),
        lib_id=lib_id,
        x=_num(at[1]),
        y=_num(at[2]),
        rotation=rot % 360.0,
        layer=_str(sexpr.value(node, "layer"), "F.Cu"),
        value=_property(node, "Value") or _fp_text(node, "value") or "",
        node=node,
    )
    for pad in sexpr.children(node, "pad"):
        row.pads.append(_pad_row(pad, nets))
    return row


def _reference(node) -> str:
    """The reference designator, from whichever of the three forms is used.

    KiCad 5 stores it as ``(fp_text reference R1 ...)``, KiCad 6/7 as
    ``(property "Reference" "R1" ...)``, and KiCad 8/9 the same but with the
    text fields moved around.  All three are checked rather than branching on
    the file version, so a file written by an intermediate release still
    reads.
    """
    return _property(node, "Reference") or _fp_text(node, "reference") or ""


#: Marks a reference this module invented because the board file had none.
SYNTHETIC_REF_PREFIX = "?"


def _synthetic_ref(node) -> str:
    """A stable identity for a footprint whose reference text is empty.

    Not a nicety.  ``hadesmicro`` writes ``(fp_text reference "" ...)`` for 85
    of its 91 modules -- the designators were deleted from the board, which
    KiCad allows and which a shipped board evidently survives.  Dropping them
    would leave a 6-component baseline out of a 91-component board, i.e. no
    baseline at all, so identity is taken from the footprint's timestamp or
    UUID instead.  That is sufficient here because these refs are only ever
    used to key placements *within this one file* -- they never have to line up
    with a bdgen ``Design``.

    The name is prefixed with :data:`SYNTHETIC_REF_PREFIX` so it can never be
    mistaken for a real designator in a report, and every one is counted in
    ``report["synthetic_ref"]``.
    """
    for tag in ("tstamp", "uuid", "path"):
        v = sexpr.value(node, tag)
        if v:
            return SYNTHETIC_REF_PREFIX + _str(v).lstrip("/")[-8:]
    return ""


def _property(node, key: str) -> str:
    for p in sexpr.children(node, "property"):
        if len(p) > 2 and _str(p[1]) == key:
            return _str(p[2])
    return ""


def _fp_text(node, kind: str) -> str:
    for t in sexpr.children(node, "fp_text"):
        if len(t) > 2 and _str(t[1]) == kind:
            return _str(t[2])
    return ""


def _pad_row(pad, nets: dict) -> BoardPad:
    """One pad node to a :class:`BoardPad`.

    Delegates the shape/size/drill decoding to
    :func:`bdgen.layout.geometry._pad_from_node` on purpose.  A second pad
    parser in the codebase is a second definition of where a pad is, and a
    disagreement between the two would show up as a placement that scores
    well and shorts in KiCad -- the same failure mode the note in
    :func:`bdgen.layout.geometry.transform` records.
    """
    p = geo._pad_from_node(pad)
    net = sexpr.child(pad, "net")
    code = int(_num(net[1], 0)) if net and len(net) > 1 else 0
    name = _str(net[2]) if net and len(net) > 2 else nets.get(code, "")
    return BoardPad(number=p.number, kind=p.kind, local_x=p.x, local_y=p.y,
                    w=p.w, h=p.h, net_code=code, net=name,
                    layers=p.layers)


def _segment_row(node, nets: dict, arc: bool = False) -> TrackSeg:
    start = sexpr.child(node, "start") or []
    end = sexpr.child(node, "end") or []
    mid = sexpr.child(node, "mid") if arc else None
    code = int(_num(sexpr.value(node, "net"), 0))
    return TrackSeg(
        net=nets.get(code, ""),
        layer=_str(sexpr.value(node, "layer")),
        x0=_num(start[1] if len(start) > 1 else 0.0),
        y0=_num(start[2] if len(start) > 2 else 0.0),
        x1=_num(end[1] if len(end) > 1 else 0.0),
        y1=_num(end[2] if len(end) > 2 else 0.0),
        width=_num(sexpr.value(node, "width")),
        mid=((_num(mid[1]), _num(mid[2]))
             if mid is not None and len(mid) > 2 else None),
    )


def _via_row(node, nets: dict) -> BoardVia:
    at = sexpr.child(node, "at") or []
    ly = sexpr.child(node, "layers") or []
    # (via blind ...) / (via micro ...) put the kind before the keywords
    kind = "through"
    if len(node) > 1 and not isinstance(node[1], list):
        kind = _str(node[1], "through")
    code = int(_num(sexpr.value(node, "net"), 0))
    return BoardVia(
        net=nets.get(code, ""),
        x=_num(at[1] if len(at) > 1 else 0.0),
        y=_num(at[2] if len(at) > 2 else 0.0),
        size=_num(sexpr.value(node, "size")),
        drill=_num(sexpr.value(node, "drill")),
        layers=tuple(_str(x) for x in ly[1:]),
        kind=kind,
    )


def _net_classes(root) -> dict:
    """``{class name: {net names}}``, from wherever the file keeps them.

    KiCad 5 writes ``(net_class NAME "desc" ... (add_net X))`` at board level.
    KiCad 7+ moved net classes into the *project* file and leaves the board
    with none at all -- which is why this returns an empty dict for
    ``cfchef`` and is not a parse failure.  ``routing_stats`` says so rather
    than inventing a single bucket.
    """
    out = {}
    for node in sexpr.walk(root):
        if sexpr.head(node) not in ("net_class", "netclass"):
            continue
        name = _str(node[1] if len(node) > 1 else "unnamed")
        members = out.setdefault(name, set())
        for add in sexpr.children(node, "add_net"):
            if len(add) > 1:
                members.add(_str(add[1]))
    return out


# --------------------------------------------------------------------------
# Board outline
# --------------------------------------------------------------------------

def _arc_endpoints(node, legacy_angle) -> list:
    """Points that bound one arc.

    Modern ``gr_arc`` gives ``start``/``mid``/``end`` as three real points on
    the arc, and the midpoint is the extreme, so all three bound it.  The
    legacy form gives ``start`` as the *centre* and ``end`` as one endpoint
    plus a swept ``angle``; there the centre is not on the arc and must not go
    into the bounding box -- on a board whose outline is drawn as arcs the
    centre can lie outside the outline entirely.  The far endpoint is
    recovered by rotating ``end`` about ``start`` instead.
    """
    start = sexpr.child(node, "start") or []
    end = sexpr.child(node, "end") or []
    if len(start) < 3 or len(end) < 3:
        return []
    cx, cy = _num(start[1]), _num(start[2])
    ex, ey = _num(end[1]), _num(end[2])
    if legacy_angle is None:
        return [(cx, cy), (ex, ey)]
    a = math.radians(_num(legacy_angle))
    ca, sa = math.cos(a), math.sin(a)
    dx, dy = ex - cx, ey - cy
    return [(ex, ey), (cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)]


def _graphic_points(node) -> list:
    """Every point that bounds one graphic primitive."""
    tag = sexpr.head(node)
    if tag in ("gr_arc", "fp_arc"):
        ang = sexpr.value(node, "angle")
        pts = _arc_endpoints(node, ang)
        mid = sexpr.child(node, "mid")
        if ang is None and mid is not None and len(mid) > 2:
            pts.append((_num(mid[1]), _num(mid[2])))
        return pts

    pts = []
    for key in ("start", "end", "center", "mid"):
        c = sexpr.child(node, key)
        if c is not None and len(c) > 2:
            pts.append((_num(c[1]), _num(c[2])))
    poly = sexpr.child(node, "pts")
    if poly is not None:
        for p in poly[1:]:
            if isinstance(p, list) and len(p) > 2:
                pts.append((_num(p[1]), _num(p[2])))
    if tag in ("gr_circle", "fp_circle"):
        # a circular outline collapses onto its own centre unless the radius
        # is added back -- a round board would read as a zero-size board
        ctr = sexpr.child(node, "center")
        end = sexpr.child(node, "end")
        if ctr is not None and end is not None and len(ctr) > 2 \
                and len(end) > 2:
            r = math.hypot(_num(end[1]) - _num(ctr[1]),
                           _num(end[2]) - _num(ctr[2]))
            pts += [(_num(ctr[1]) - r, _num(ctr[2]) - r),
                    (_num(ctr[1]) + r, _num(ctr[2]) + r)]
    return pts


def _edge_box(root):
    """``(Box, source)`` for the Edge.Cuts extent in page coordinates.

    Board-level graphics first.  Failing that, footprint-level ones: a board
    outline drawn inside a mechanical footprint is a common enough idiom that
    silently returning "no outline" for it would be misleading, so those
    points are transformed into board coordinates and used, with the source
    recorded.
    """
    pts = []
    for node in root:
        if not isinstance(node, list):
            continue
        if sexpr.head(node) not in _EDGE_TAGS:
            continue
        if _str(sexpr.value(node, "layer")) != _EDGE_LAYER:
            continue
        pts += _graphic_points(node)
    if pts:
        return _box_of(pts), "board Edge.Cuts graphics"

    for fp in root:
        if not isinstance(fp, list) or sexpr.head(fp) not in _FOOTPRINT_TAGS:
            continue
        at = sexpr.child(fp, "at")
        if at is None or len(at) < 3:
            continue
        fx, fy = _num(at[1]), _num(at[2])
        rot = _num(at[3]) if len(at) > 3 else 0.0
        flip = _str(sexpr.value(fp, "layer"), "F.Cu").startswith("B")
        for node in fp:
            if not isinstance(node, list):
                continue
            if sexpr.head(node) not in _EDGE_TAGS:
                continue
            if _str(sexpr.value(node, "layer")) != _EDGE_LAYER:
                continue
            for px, py in _graphic_points(node):
                pts.append(geo.transform(px, py, fx, fy, rot, flip))
    if pts:
        return _box_of(pts), "footprint Edge.Cuts graphics"
    return None, "none found"


def _box_of(pts) -> Box:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return Box(min(xs), min(ys), max(xs), max(ys))


def outline_of(node, margin_mm: float = DEFAULT_MARGIN_MM) -> Board:
    """The ``Board`` implied by a parsed ``.kicad_pcb``'s Edge.Cuts.

    **Coordinate convention, and why it has to be stated.**  A ``.kicad_pcb``
    holds *page* coordinates: the outline of ``cfchef`` runs from
    ``x = 107.25`` to ``x = 164.25`` on an A4 sheet, and this project's boards
    are emitted with the outline's corner at
    :data:`bdgen.backends.kicad_pcb.BOARD_ORIGIN_MM` = ``(25, 25)``.  A
    :class:`~bdgen.layout.model.Layout`, by contrast, is *board-relative*:
    ``(0, 0)`` is the top-left corner of the outline.  So this returns only
    the size, and :func:`to_layout` subtracts the outline's top-left corner
    from every footprint position.

    Skipping that subtraction does not raise, does not look wrong, and does
    not change a single metric being compared -- HPWL, courtyard overlap and
    net separation are all translation-invariant.  It changes exactly one
    thing: ``outside_area``, which would report the entire human board as
    hanging off the edge of its own outline, and would therefore report the
    human baseline as grossly illegal.  The offset is recorded in
    ``Board.origin_note`` so the number can always be traced back.

    ``margin_mm`` defaults to the project's own board margin so both layouts
    are scored against the same usable region -- see
    :data:`DEFAULT_MARGIN_MM` for why a human board can legitimately fail it.
    """
    if isinstance(node, PcbFile):
        box, source, layers = node.edge_box, node.edge_source, \
            node.layer_count
    else:
        box, source = _edge_box(node)
        layers = sum(1 for row in (sexpr.child(node, "layers") or [])[1:]
                     if isinstance(row, list) and len(row) > 1
                     and _str(row[1]).endswith(".Cu"))
        layers = max(1, layers)

    if box is None:
        raise ValueError("no Edge.Cuts geometry: cannot derive an outline")
    return Board(
        width_mm=round(box.w, 4),
        height_mm=round(box.h, 4),
        margin_mm=margin_mm,
        layers=layers,
        origin_note=("read from %s; page origin of board (0,0) is "
                     "(%.3f, %.3f) mm" % (source, box.x0, box.y0)),
    )


# --------------------------------------------------------------------------
# Power/plane classification without a Design
# --------------------------------------------------------------------------

#: Rail names spelled as a voltage: ``3V3``, ``+5V``, ``1V8``, ``12V``.
_RAIL_RE = re.compile(r"^\d+V\d*$|^V\d+V?\d*$")

_POWER_PREFIXES = ("GND", "VSS", "VCC", "VDD", "VBAT", "VBUS", "VIN",
                   "VEE", "AVDD", "AVSS", "DVDD", "AGND", "DGND", "PGND",
                   "VDDA", "VCCIO")

_POWER_EXACT = {"EARTH", "PWR", "POWER", "N/C"}


def looks_like_power(name: str) -> bool:
    """Whether a net name reads as a supply or a return.

    A bdgen ``Design`` declares this outright (``Net.is_power``); a foreign
    board does not, so it has to be inferred from the name.  That inference
    is stated here rather than buried, because it decides which nets the
    wirelength term sees: a 60-node ground net left in the objective exerts an
    attraction between every pair of parts on the board and dominates
    everything else, which is the problem
    :class:`~bdgen.layout.model.LayoutContext` solves with
    ``ignore_power``/``PLANE_NET_NODES``.  Getting a name wrong here shifts
    the *human* baseline's HPWL, so it must be applied identically when
    scoring our own layout of the same board -- which it is, because both go
    through :class:`BoardContext`.
    """
    n = (name or "").upper().lstrip("+-").replace("_", "")
    if not n:
        return False
    if n in _POWER_EXACT:
        return True
    if any(n.startswith(p) for p in _POWER_PREFIXES):
        return True
    return bool(_RAIL_RE.match(n))


def looks_like_ground(name: str) -> bool:
    n = (name or "").upper().replace("_", "")
    return n.startswith("GND") or n in ("VSS", "VSSA", "AGND", "DGND",
                                        "PGND", "EARTH")


# --------------------------------------------------------------------------
# A LayoutContext that does not need a Design
# --------------------------------------------------------------------------

class BoardContext:
    """Stand-in for :class:`~bdgen.layout.model.LayoutContext`, built from a
    ``.kicad_pcb`` rather than from a ``Design``.

    Presents the same surface the cost model reads -- ``refs``, ``keepout``,
    ``net_pads``, ``signal_nets``, ``board`` -- so
    :class:`bdgen.layout.cost.PlacementState` and every function in
    ``cost.py`` work on it unchanged.  Deliberately *not* a subclass:
    ``LayoutContext.__init__`` is entirely about walking a ``Design``, and
    inheriting it would mean overriding the whole constructor for no shared
    code.

    Two differences from the real thing, both recorded in ``self.report``:

    * connectivity comes from the pads' own ``(net ...)`` bindings in the
      board file, not from a netlist, so a net a human left unrouted and
      unassigned is invisible here exactly as it is to KiCad;
    * power and plane nets are classified by name -- see
      :func:`looks_like_power`.
    """

    PLANE_NET_NODES = 12

    def __init__(self, pcb: PcbFile, board: Board = None,
                 ignore_power: bool = True):
        self.pcb = pcb
        self.design = None
        self.ignore_power = ignore_power
        self.report = {
            "missing_footprint": [],
            "no_reference": [],
            "synthetic_ref": [],
            "no_placement": [],
            "duplicate_ref": [],
            "pads_no_net": [],
            "pad_position_mismatch": [],
            "pad_axes_swapped": [],
            "single_ref_nets": [],
            "off_grid_rotation": [],
            "bottom_side": [],
            "courtyard_source": {"library": 0, "board_file": 0,
                                 "pad_extent": 0, "placeholder": 0},
        }

        rows = self._usable_rows(pcb)
        self.rows = {r.ref: r for r in rows}
        self.refs = sorted(self.rows)
        self.index = {r: i for i, r in enumerate(self.refs)}

        self.geom = {}
        self.keepout = {}
        self.pads = {}
        self.courtyard_source = {}
        for ref in self.refs:
            row = self.rows[ref]
            g = geo.load(row.lib_id)
            self.geom[ref] = g
            if g.provenance != "kicad_mod":
                self.report["missing_footprint"].append((ref, row.lib_id))
            self.keepout[ref], src = self._keepout_for(row, g)
            self.courtyard_source[ref] = src
            self.report["courtyard_source"][src] += 1
            self.pads[ref] = {p.number: p for p in g.pads}
            self._check_pad_positions(row, g)

        self.board = board or outline_of(pcb)

        self._build_nets()

        self.movable = list(self.refs)
        self.area = {r: max(self.keepout[r].area, 1e-6) for r in self.refs}

    # -- construction helpers ---------------------------------------------
    def _usable_rows(self, pcb: PcbFile) -> list:
        """Footprints that can be placed, with every rejection recorded."""
        seen = {}
        out = []
        for row in pcb.footprints:
            if not row.ref:
                self.report["no_reference"].append(row.lib_id)
                continue
            if math.isnan(row.x) or math.isnan(row.y):
                self.report["no_placement"].append(row.ref)
                continue
            if row.ref.startswith(SYNTHETIC_REF_PREFIX):
                self.report["synthetic_ref"].append((row.ref, row.lib_id))
            if row.ref in seen:
                # Two footprints sharing a reference is a real error in a
                # board, and taking either one silently would make the pad
                # graph disagree with the file.  The first wins and the
                # collision is reported.
                self.report["duplicate_ref"].append(row.ref)
                continue
            if not row.on_grid:
                self.report["off_grid_rotation"].append(
                    (row.ref, row.rotation))
            if row.side == BOTTOM:
                self.report["bottom_side"].append(row.ref)
            seen[row.ref] = row
            out.append(row)
        return out

    def _keepout_for(self, row: FootprintRow, g) -> tuple:
        """The courtyard to legalise against, and where it came from.

        The installed ``.kicad_mod`` is preferred because that is the number
        our own placer uses, and a baseline measured against different
        courtyards than the placer sees is not a baseline.  When the local
        library does not have the footprint, ``geo.load`` returns a 1 x 1 mm
        placeholder, which would understate a QFN's area by 50x and make the
        human board look absurdly sparse -- so the ``F.CrtYd`` graphics
        embedded in the board file are used instead.  Failing that, the pad
        extent grown by 0.25 mm, which is the IPC-7351 nominal courtyard
        excess for a small chip part and the same fallback
        ``FootprintGeom.keepout`` makes.
        """
        if g.provenance == "kicad_mod" and g.keepout.area > 0.0:
            return g.keepout, "library"
        node = row.node
        if node is not None:
            for layer in ("CrtYd", "Fab", "SilkS"):
                box = geo._extent_on(node, layer)
                if box.area > 0.0:
                    return box, "board_file"
            pads = [p for p in row.pads if p.electrical]
            if pads:
                box = Box(min(p.local_x - 0.5 * p.w for p in pads),
                          min(p.local_y - 0.5 * p.h for p in pads),
                          max(p.local_x + 0.5 * p.w for p in pads),
                          max(p.local_y + 0.5 * p.h for p in pads))
                if box.area > 0.0:
                    return box.grow(0.25), "pad_extent"
        return g.keepout, "placeholder"

    def _check_pad_positions(self, row: FootprintRow, g) -> None:
        """Cross-check the board's inline pad offsets against the library.

        This is the test that the "pad offsets are stored unrotated" reading
        of the file format is correct.  If the board file's local pad
        coordinates match the library footprint's for a part placed at 90 or
        180 degrees, then neither the file nor this reader has the placement
        angle baked into them, and :func:`geometry.transform` will reproduce
        the true board position.  A mismatch is reported rather than
        tolerated, because it would silently shift every pad of that part and
        so its net's HPWL.
        """
        if g.provenance != "kicad_mod" or not g.pads:
            return
        # A pad *number* is not unique: a barrel jack's two mounting pads are
        # both "MP", and a USB-C receptacle repeats its shield pads.  So match
        # a board pad against any library pad sharing its number rather than
        # against a number->pad dict, which would flag every duplicate as a
        # disagreement and bury a genuine one.
        lib = {}
        for p in g.pads:
            lib.setdefault(p.number, []).append((p.x, p.y))
        bad = 0
        worst = 0.0
        swapped = 0
        for pad in row.pads:
            candidates = lib.get(pad.number)
            if not candidates:
                continue
            dev = min(max(abs(lx - pad.local_x), abs(ly - pad.local_y))
                      for lx, ly in candidates)
            if dev > 0.01:
                bad += 1
                worst = max(worst, dev)
                # The specific failure this whole check exists to catch: the
                # board pad sits where the library pad would be after a
                # quarter turn.  That is what a reader would see if the file
                # stored pre-rotated pad offsets and it transformed them a
                # second time, and it is indistinguishable from a library
                # revision by magnitude alone.
                if any(abs(ly - pad.local_x) <= 0.01
                       and abs(lx - pad.local_y) <= 0.01
                       for lx, ly in candidates):
                    swapped += 1
        if bad:
            self.report["pad_position_mismatch"].append(
                (row.ref, row.lib_id, bad, round(row.rotation, 1),
                 round(worst, 4)))
        if swapped:
            self.report["pad_axes_swapped"].append(
                (row.ref, row.lib_id, swapped, round(row.rotation, 1)))

    def _build_nets(self) -> None:
        """Pad graph from the board's own pad-to-net bindings.

        Mirrors :class:`LayoutContext` deliberately, term for term: one
        ``PadRef`` per ``(ref, pad number)`` so a split thermal pad does not
        inflate a net, nets touching fewer than two components dropped
        because they cannot contribute wirelength, and large supply nets
        separated into ``plane_nets`` rather than deleted.
        """
        grouped = {}
        for ref in self.refs:
            seen = set()
            for pad in self.rows[ref].pads:
                if not pad.electrical:
                    continue
                if not pad.net:
                    self.report["pads_no_net"].append((ref, pad.number))
                    continue
                if pad.number in seen:
                    continue
                seen.add(pad.number)
                grouped.setdefault(pad.net, []).append(
                    PadRef(ref, pad.number, pad.local_x, pad.local_y,
                           pad.through, pad.w, pad.h))

        self.net_pads = {}
        self.plane_nets = set()
        self.power_nets = set()
        for name, pads in grouped.items():
            if looks_like_power(name):
                self.power_nets.add(name)
            if len(pads) >= self.PLANE_NET_NODES and (
                    name in self.power_nets or looks_like_ground(name)):
                self.plane_nets.add(name)
            if len({p.ref for p in pads}) < 2:
                self.report["single_ref_nets"].append(name)
                continue
            self.net_pads[name] = pads

        self.signal_nets = [n for n in sorted(self.net_pads)
                            if n not in self.plane_nets
                            and not (self.ignore_power
                                     and n in self.power_nets)]
        self.routable_nets = [n for n in sorted(self.net_pads)
                              if n not in self.plane_nets]

    # -- the LayoutContext query surface ---------------------------------
    def keepout_box(self, p: Placement) -> Box:
        return geo.rotated_box(self.keepout[p.ref], p.x, p.y, p.rotation,
                               p.flipped)

    def pad_xy(self, p: Placement, pad: PadRef) -> tuple:
        return geo.transform(pad.local_x, pad.local_y, p.x, p.y, p.rotation,
                             p.flipped)

    def total_courtyard_area(self) -> float:
        return sum(self.keepout[r].area for r in self.refs)

    def utilisation(self, board: Board = None) -> float:
        b = board or self.board
        return self.total_courtyard_area() / max(b.usable.area, 1e-9)

    def estimated_footprints(self) -> list:
        seen = {}
        for ref, g in self.geom.items():
            if g.provenance != "kicad_mod":
                seen.setdefault(g.name, []).append(ref)
        return sorted(seen.items())


# --------------------------------------------------------------------------
# The public entry points
# --------------------------------------------------------------------------

@dataclass
class Benchmark:
    """One human board, ready to score."""
    pcb: PcbFile
    layout: Layout
    ctx: BoardContext
    report: dict = field(default_factory=dict)


def load_board(path: str, margin_mm: float = DEFAULT_MARGIN_MM,
               ignore_power: bool = True) -> Benchmark:
    """Read a board and build everything needed to score it.

    This is the lightweight path referred to in the module docstring: no
    bdgen ``Design`` anywhere.  ``benchmark.ctx`` is what a placer would
    normally get from :class:`~bdgen.layout.model.LayoutContext`, and
    ``benchmark.layout`` is the human placement in board-relative
    coordinates.
    """
    pcb = read_pcb(path)
    board = outline_of(pcb, margin_mm=margin_mm)
    ctx = BoardContext(pcb, board=board, ignore_power=ignore_power)
    layout = _layout_from(pcb, ctx, board)
    report = dict(ctx.report)
    report["footprints_in_file"] = len(pcb.footprints)
    report["footprints_used"] = len(ctx.refs)
    report["nets_in_file"] = sum(1 for c, n in pcb.nets.items() if n)
    report["nets_with_pads"] = len(ctx.net_pads)
    report["signal_nets"] = len(ctx.signal_nets)
    report["plane_nets"] = sorted(ctx.plane_nets)
    report["power_nets"] = sorted(ctx.power_nets)
    return Benchmark(pcb=pcb, layout=layout, ctx=ctx, report=report)


def _layout_from(pcb: PcbFile, ctx: BoardContext, board: Board) -> Layout:
    """Human placements, translated from page to board-relative coordinates."""
    ox, oy = pcb.edge_box.x0, pcb.edge_box.y0
    layout = Layout(design_name=pcb.name, board=board, stage="human")
    for ref in ctx.refs:
        row = ctx.rows[ref]
        layout.placements[ref] = Placement(
            ref=ref, x=row.x - ox, y=row.y - oy, rotation=row.rotation,
            side=row.side,
            # every position in a shipped board is an input, not something to
            # re-derive: marking them locked stops any placer handed this
            # layout as a seed from quietly moving the baseline
            locked=True,
            note=row.lib_id)
    layout.provenance = {
        "source": os.path.abspath(pcb.path),
        "format": "legacy" if pcb.legacy else "modern",
        "version": pcb.version,
        "generator": pcb.generator,
        "page_origin_mm": [round(ox, 4), round(oy, 4)],
        "courtyards": dict(ctx.report["courtyard_source"]),
    }
    return layout


def to_layout(path: str, margin_mm: float = DEFAULT_MARGIN_MM) -> tuple:
    """``(Layout, report)`` for a human-laid-out board.

    ``report`` is the list of everything that could not be interpreted, and
    it is the reason this returns two values rather than one: a baseline
    quoted without it is a number over an unknown fraction of the board.
    Its keys are

    ``missing_footprint``
        ``(ref, lib_id)`` whose ``.kicad_mod`` is not in the local library, so
        the courtyard had to come from the board file itself.
    ``no_placement``
        footprints carrying no ``(at ...)``; excluded rather than defaulted to
        the origin.
    ``synthetic_ref``
        footprints whose reference text was empty, keyed instead by their
        timestamp/UUID -- see :func:`_synthetic_ref`.  85 of ``hadesmicro``'s
        91 footprints land here.
    ``no_reference``
        footprints with neither a reference designator nor a timestamp, which
        have no identity at all to key a placement on.
    ``duplicate_ref``
        two footprints claiming the same designator; the first is kept.
    ``pads_no_net``
        ``(ref, pad)`` with no net binding -- usually a genuinely unconnected
        pin, sometimes a net the person never assigned.
    ``pad_position_mismatch``
        ``(ref, lib_id, count, rotation, worst_mm)`` where the board file's
        inline pad offsets disagree with the installed library footprint's.
        Small values here are library *revision* drift, not an error:
        ``hadesmicro`` was drawn against KiCad 5 footprints whose 0402 pads sat
        at +/-0.485 mm where the current ones sit at +/-0.51 mm.
    ``pad_axes_swapped``
        the subset of the above where the board pad sits exactly where the
        library pad would be after a quarter turn.  This is the signature of
        misreading the file format, and it must stay empty -- see
        :meth:`BoardContext._check_pad_positions`.
    ``off_grid_rotation``
        angles that are not multiples of 90 degrees.  These are a real
        fidelity loss, because ``PlacementState`` stores a rotation *index*
        and snaps them, so such a part's pads are scored at the snapped angle.
    ``single_ref_nets``
        nets touching one component only; they cannot contribute wirelength.
    """
    bench = load_board(path, margin_mm=margin_mm)
    return bench.layout, bench.report


# --------------------------------------------------------------------------
# Routing baseline
# --------------------------------------------------------------------------

def _arc_length(p0, pm, p1) -> float:
    """Length of the circular arc through three points.

    Falls back to the two chords when the points are collinear, which is what
    a degenerate arc actually is.
    """
    (x0, y0), (xm, ym), (x1, y1) = p0, pm, p1
    d = 2.0 * (x0 * (ym - y1) + xm * (y1 - y0) + x1 * (y0 - ym))
    chords = math.hypot(xm - x0, ym - y0) + math.hypot(x1 - xm, y1 - ym)
    if abs(d) < 1e-12:
        return chords
    ux = ((x0 ** 2 + y0 ** 2) * (ym - y1) + (xm ** 2 + ym ** 2) * (y1 - y0)
          + (x1 ** 2 + y1 ** 2) * (y0 - ym)) / d
    uy = ((x0 ** 2 + y0 ** 2) * (x1 - xm) + (xm ** 2 + ym ** 2) * (x0 - x1)
          + (x1 ** 2 + y1 ** 2) * (xm - x0)) / d
    r = math.hypot(x0 - ux, y0 - uy)
    if r <= 0.0:
        return chords
    a0 = math.atan2(y0 - uy, x0 - ux)
    am = math.atan2(ym - uy, xm - ux)
    a1 = math.atan2(y1 - uy, x1 - ux)

    def _norm(a):
        return (a + 2.0 * math.pi) % (2.0 * math.pi)

    # sweep must be the one that passes through the midpoint, so measure both
    # halves rather than assuming a direction
    return r * (_norm(am - a0) if _norm(am - a0) <= _norm(a1 - a0)
                else 2.0 * math.pi - _norm(am - a0)) \
        + r * abs(_norm(a1 - am) if _norm(am - a0) <= _norm(a1 - a0)
                  else 2.0 * math.pi - _norm(a1 - am))


def routing_stats(path) -> dict:
    """Routed copper, per layer and per net class, plus the via count.

    The baseline HPWL cannot give.  HPWL is a lower bound on a *placement*;
    what a person actually delivered is a length of copper on named layers
    and a number of drilled holes, and both are what a placement is finally
    judged by -- Cheng reports routed wirelength and via count precisely
    because a placement that improves HPWL and costs 40% more vias has not
    improved anything.

    Length uses the true arc length for curved tracks rather than the chord,
    which matters on a board routed with arcs: the chord of a 90-degree arc is
    10% short.

    ``net_classes`` is empty when the file does not carry them.  KiCad 7 moved
    net classes out of the board and into the project file, so a modern board
    read on its own genuinely has none, and reporting one made-up bucket would
    hide that.
    """
    pcb = path if isinstance(path, PcbFile) else read_pcb(path)

    by_layer = {}
    by_net = {}
    arcs = 0
    for seg in pcb.segments:
        if seg.mid is not None:
            arcs += 1
        ln = seg.length
        by_layer[seg.layer] = by_layer.get(seg.layer, 0.0) + ln
        by_net[seg.net] = by_net.get(seg.net, 0.0) + ln

    vias_by_net = {}
    vias_by_span = {}
    for via in pcb.vias:
        vias_by_net[via.net] = vias_by_net.get(via.net, 0) + 1
        span = "-".join(via.layers) or via.kind
        vias_by_span[span] = vias_by_span.get(span, 0) + 1

    out = {
        "segments": len(pcb.segments),
        "arc_segments": arcs,
        "routed_length_mm": round(sum(by_layer.values()), 3),
        "length_by_layer_mm": {k: round(v, 3)
                               for k, v in sorted(by_layer.items())},
        "vias": len(pcb.vias),
        "vias_by_layer_span": dict(sorted(vias_by_span.items())),
        "routed_nets": sum(1 for n, v in by_net.items() if n and v > 0),
        "copper_layers": list(pcb.copper_layers),
        "has_net_classes": bool(pcb.net_classes),
        "net_classes": {},
    }

    for cls, members in sorted(pcb.net_classes.items()):
        out["net_classes"][cls] = {
            "nets": len(members),
            "length_mm": round(sum(by_net.get(n, 0.0) for n in members), 3),
            "vias": sum(vias_by_net.get(n, 0) for n in members),
        }
    if pcb.net_classes:
        assigned = set().union(*pcb.net_classes.values())
        stray = [n for n in by_net if n and n not in assigned]
        if stray:
            out["net_classes"]["<unassigned>"] = {
                "nets": len(stray),
                "length_mm": round(sum(by_net[n] for n in stray), 3),
                "vias": sum(vias_by_net.get(n, 0) for n in stray),
            }

    # the ten longest nets, which is where a placement is won or lost
    out["longest_nets_mm"] = [
        (n, round(v, 2)) for n, v in
        sorted(((n, v) for n, v in by_net.items() if n),
               key=lambda kv: -kv[1])[:10]]
    return out


# --------------------------------------------------------------------------
# Scoring and comparison
# --------------------------------------------------------------------------

def score(layout: Layout, ctx, include_crossings: bool = True,
          weights: cost.Weights = None) -> dict:
    """The project's own cost terms, over a read-in layout.

    Nothing here is specific to a human board: it is
    :func:`bdgen.layout.cost.evaluate` on a :class:`PlacementState`, which is
    the whole point.  Both sides of a comparison must go through this
    function, or the comparison measures the difference between two scorers
    rather than between two placements.

    ``include_crossings`` defaults on, unlike ``cost.evaluate``: the crossing
    count is a routability proxy rather than an optimisation target, and a
    baseline is exactly where it is worth the quadratic cost.
    """
    st = cost.PlacementState(ctx, layout)
    m = cost.evaluate(st, board=layout.board, weights=weights,
                      include_crossings=include_crossings)
    m["components"] = st.n
    m["nets_scored"] = int(sum(1 for k in range(len(st.nets))
                               if st.net_size[k] > 1))
    m["courtyard_mm2"] = round(ctx.total_courtyard_area(), 3)
    m["board_mm2"] = round(layout.board.area, 3)
    m["utilisation"] = round(ctx.total_courtyard_area()
                             / max(layout.board.usable.area, 1e-9), 4)
    m["overlap_ratio"] = round(cost.overlap_ratio(st), 6)
    return m


#: Metrics where smaller is better, so a ratio below 1 means our placement
#: beat the human's on that term.  Anything not listed is reported without a
#: verdict, because "is 0.7 good?" has no answer for e.g. utilisation.
LOWER_IS_BETTER = ("hpwl_mm", "weighted_hpwl_mm", "wa_mm", "net_separation",
                   "density", "overlap_mm2", "outside_mm2", "cost",
                   "net_crossings", "overlap_ratio")


def compare(human_layout: Layout, ours: Layout, ctx,
            include_crossings: bool = True) -> dict:
    """Side-by-side metrics for a human placement and one of ours.

    Both are scored through :func:`score` against the *same* context, so the
    same courtyards, the same pad offsets and the same signal-net set apply to
    each.  ``ratio`` is ours / human, and ``better`` is only set for the
    metrics in :data:`LOWER_IS_BETTER`.

    A caveat worth carrying into any write-up: a human placement is a
    *routed* board, so its positions were chosen partly by what the person
    discovered while routing it.  Beating it on HPWL is therefore necessary
    and nowhere near sufficient -- which is why :func:`routing_stats` exists
    and why ``net_crossings`` is reported alongside.
    """
    a = score(human_layout, ctx, include_crossings=include_crossings)
    b = score(ours, ctx, include_crossings=include_crossings)

    missing = sorted(set(human_layout.placements) ^ set(ours.placements))
    out = {"_refs_only_in_one": missing} if missing else {}
    for key in sorted(set(a) | set(b)):
        hv, ov = a.get(key), b.get(key)
        if not isinstance(hv, (int, float)) or not isinstance(ov, (int,
                                                                  float)):
            continue
        row = {"human": hv, "ours": ov,
               "ratio": (ov / hv) if abs(hv) > 1e-12 else None}
        if key in LOWER_IS_BETTER and row["ratio"] is not None:
            row["better"] = "ours" if ov < hv else "human"
        out[key] = row
    return out


def summarise(path: str, margin_mm: float = DEFAULT_MARGIN_MM) -> dict:
    """Everything about one human board, in one dict, for reporting."""
    bench = load_board(path, margin_mm=margin_mm)
    return {
        "board": bench.pcb.name,
        "format": "legacy" if bench.pcb.legacy else "modern",
        "version": bench.pcb.version,
        "generator": bench.pcb.generator,
        "outline": bench.layout.board.as_dict(),
        "read": bench.report,
        "placement": score(bench.layout, bench.ctx),
        "routing": routing_stats(bench.pcb),
    }


def _print_summary(path: str) -> None:
    import json
    s = summarise(path)
    r = s["read"]
    p = s["placement"]
    t = s["routing"]
    print("=" * 70)
    print("%s  (%s format, version %s, %s)"
          % (s["board"], s["format"], s["version"], s["generator"]))
    print("  outline            %.2f x %.2f mm, %d copper layers"
          % (s["outline"]["width_mm"], s["outline"]["height_mm"],
             s["outline"]["layers"]))
    print("  origin             %s" % s["outline"]["origin"])
    print("  footprints         %d in file, %d placed, %d library missing"
          % (r["footprints_in_file"], r["footprints_used"],
             len(r["missing_footprint"])))
    print("  refs               %d real, %d synthesised, %d unidentifiable"
          % (r["footprints_used"] - len(r["synthetic_ref"]),
             len(r["synthetic_ref"]), len(r["no_reference"])))
    print("  courtyards from    %s" % json.dumps(r["courtyard_source"]))
    print("  nets               %d in file, %d with >=2 parts, %d signal"
          % (r["nets_in_file"], r["nets_with_pads"], r["signal_nets"]))
    print("  plane nets         %s" % (r["plane_nets"] or "none"))
    print("  pads with no net   %d" % len(r["pads_no_net"]))
    _mm = r["pad_position_mismatch"]
    print("  pad mismatches     %d (worst %.4f mm), axes swapped %d"
          % (len(_mm), max([m[4] for m in _mm] or [0.0]),
             len(r["pad_axes_swapped"])))
    print("  off-grid rotations %d" % len(r["off_grid_rotation"]))
    print("  courtyard area     %.1f mm2, utilisation %.1f%%"
          % (p["courtyard_mm2"], 100.0 * p["utilisation"]))
    print("  HPWL               %.2f mm over %d nets"
          % (p["hpwl_mm"], p["nets_scored"]))
    print("  overlap            %.2f mm2 (ratio %.5f)"
          % (p["overlap_mm2"], p["overlap_ratio"]))
    print("  outside margin     %.2f mm2" % p["outside_mm2"])
    print("  net separation     %.3f" % p["net_separation"])
    print("  net crossings      %d" % p.get("net_crossings", -1))
    print("  routed copper      %.2f mm over %d segments"
          % (t["routed_length_mm"], t["segments"]))
    print("  per layer          %s" % json.dumps(t["length_by_layer_mm"]))
    print("  vias               %d  %s"
          % (t["vias"], json.dumps(t["vias_by_layer_span"])))
    print("  net classes        %s" % (json.dumps(t["net_classes"])
                                       if t["has_net_classes"]
                                       else "none in board file"))
    print("  routed / HPWL      %.3f"
          % (t["routed_length_mm"] / max(p["hpwl_mm"], 1e-9)))


if __name__ == "__main__":                                   # pragma: no cover
    import sys
    for _p in sys.argv[1:]:
        _print_summary(_p)
