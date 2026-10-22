"""Footprint geometry, read from the installed KiCad footprint libraries.

Placement is only meaningful over real dimensions.  A placer fed nominal
courtyards -- "an 0402 is about 1 x 0.5 mm" -- produces a layout that looks
plausible and legalises against the wrong keepouts, which is worse than no
layout at all.  So every dimension used downstream comes out of the same
``.kicad_mod`` file the fabricator will see:

  * **pad centres**, because wirelength and net separation are properties of
    pads, not of component centroids;
  * **the courtyard**, because that -- not the body outline -- is the polygon
    the assembler guarantees is clear;
  * **the pad layer set**, because a through-hole pad blocks every layer and an
    SMD pad blocks one.

``bdgen.library.footprints.index()`` already maps ``Lib:Name`` to a path over
15k installed footprints plus the vendor libraries supplied under
``references/``, so nothing new has to be located.  Anything that cannot be
read is reported, never guessed at.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

from bdgen import sexpr
from bdgen.library import footprints as _fp


# --------------------------------------------------------------------------
# Primitives
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Pad:
    """One pad, in footprint-local millimetres.

    ``x``/``y`` are the pad centre relative to the footprint origin, before any
    placement rotation or side flip is applied.  Local ``y`` is down, matching
    the KiCad file format, so the numbers here can be written back out
    unchanged.
    """
    number: str
    x: float
    y: float
    w: float
    h: float
    shape: str = "rect"
    kind: str = "smd"            # smd | thru_hole | np_thru_hole | connect
    layers: tuple = ("F.Cu",)
    drill: float = 0.0
    rotation: float = 0.0
    #: KiCad's own ``(property pad_prop_heatsink)`` -- a thermal-relief via
    #: under an exposed pad, not a component-lead hole. Its annular ring is
    #: meaningless to measure: the via sits entirely inside the much larger
    #: land pad it shares a number with, which provides the real copper
    #: isolation.
    heatsink: bool = False
    #: the pad's own ``(clearance ...)`` override, 0.0 when it declares none.
    #: A pad may demand more room than the net class does, and until this was
    #: read nothing in the layout stack could see it: the three fiducials on
    #: the ALPHA15 board each declare ``(clearance 0.6)`` and were treated as
    #: ordinary 1 mm pads, so the router and the fanout both put copper inside
    #: a keepout the footprint had declared and DRC reported it. That is the
    #: missing primitive D-039 named -- a copper keepout -- and for a fiducial
    #: the footprint already carries it.
    clearance: float = 0.0
    #: the pad's ``(solder_mask_margin ...)``. A fiducial's 1 mm dot sits in a
    #: 2 mm mask opening; a track that strays inside that opening bridges two
    #: nets in bare copper, which KiCad reports as ``solder_mask_bridge`` and
    #: which no amount of *copper* clearance prevents on its own.
    mask_margin: float = 0.0

    @property
    def keepout(self) -> float:
        """How far from this pad's edge other copper has to stay.

        The larger of what the pad declares for copper and what its mask
        opening implies.  Zero means "no opinion" and the caller's own design
        rule applies, which is the normal case for every pad on the board bar
        the fiducials.
        """
        return max(self.clearance, self.mask_margin)

    @property
    def through(self) -> bool:
        return self.kind in ("thru_hole", "np_thru_hole")

    @property
    def electrical(self) -> bool:
        """np_thru_hole is a mounting hole -- it carries no net."""
        return self.kind != "np_thru_hole"

    def radius(self) -> float:
        return 0.5 * math.hypot(self.w, self.h)


@dataclass(frozen=True)
class Box:
    """Axis-aligned rectangle in millimetres."""
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)

    def grow(self, m: float) -> "Box":
        return Box(self.x0 - m, self.y0 - m, self.x1 + m, self.y1 + m)

    def overlap(self, other: "Box") -> float:
        """Area of intersection.  Zero when disjoint or merely touching."""
        dx = min(self.x1, other.x1) - max(self.x0, other.x0)
        dy = min(self.y1, other.y1) - max(self.y0, other.y0)
        if dx <= 0.0 or dy <= 0.0:
            return 0.0
        return dx * dy

    def intersects(self, other: "Box") -> bool:
        return self.overlap(other) > 0.0

    def contains(self, other: "Box") -> bool:
        return (self.x0 <= other.x0 and self.y0 <= other.y0
                and self.x1 >= other.x1 and self.y1 >= other.y1)

    def union(self, other: "Box") -> "Box":
        return Box(min(self.x0, other.x0), min(self.y0, other.y0),
                   max(self.x1, other.x1), max(self.y1, other.y1))

    def as_tuple(self) -> tuple:
        return (self.x0, self.y0, self.x1, self.y1)


EMPTY_BOX = Box(0.0, 0.0, 0.0, 0.0)


@dataclass
class FootprintGeom:
    """Everything a placer needs to know about one footprint."""
    name: str
    pads: tuple = ()
    courtyard: Box = EMPTY_BOX
    body: Box = EMPTY_BOX
    #: True when every electrical pad is SMD, so the part can go on either side
    smd_only: bool = True
    #: source of the dimensions: "kicad_mod" or "estimated"
    provenance: str = "kicad_mod"
    note: str = ""
    #: how tall the part stands above the board. Never read from the
    #: ``.kicad_mod`` itself -- see :mod:`bdgen.layout.height` for why the
    #: file cannot say this -- so ``height_source`` is "table" (a
    #: package-family nominal) or "unknown" (no pattern matched; treat 0.0 as
    #: a gap, not a fact). A per-instance ``declared`` override lives on
    #: :class:`LayoutContext`, not here, because this object is cached and
    #: shared across every instance of the same footprint.
    height_mm: float = 0.0
    height_source: str = "unknown"
    height_note: str = ""

    @property
    def pad_count(self) -> int:
        return sum(1 for p in self.pads if p.electrical)

    @property
    def keepout(self) -> Box:
        """The courtyard where one exists, else the body plus a margin.

        A footprint with no ``F.CrtYd`` geometry is rare in the stock libraries
        but does happen in vendor-supplied ones.  Falling back to the body
        bounding box grown by 0.25 mm follows the IPC-7351 nominal courtyard
        excess for a small chip part; ``provenance`` still records where the
        numbers came from, so the substitution is never silent.
        """
        if self.courtyard.area > 0.0:
            return self.courtyard
        return self.body.grow(0.25)

    def pad(self, number: str):
        for p in self.pads:
            if p.number == number:
                return p
        return None


# --------------------------------------------------------------------------
# Reading .kicad_mod
# --------------------------------------------------------------------------

_CACHE: dict = {}
_MISSING: dict = {}

_GRAPHIC_TAGS = ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc",
                 "gr_line", "gr_rect", "gr_poly", "gr_circle")


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _layers_of(node) -> tuple:
    ly = sexpr.child(node, "layers")
    if not ly:
        return ()
    return tuple(str(x) for x in ly[1:])


def _pad_from_node(node) -> Pad:
    number = str(node[1])
    kind = str(node[2])
    shape = str(node[3]) if len(node) > 3 else "rect"
    at = sexpr.child(node, "at") or []
    size = sexpr.child(node, "size") or []
    drill = sexpr.child(node, "drill")
    dv = 0.0
    if drill:
        # (drill 0.4) or (drill oval 0.4 0.6)
        for tok in drill[1:]:
            n = _num(tok, None)
            if n is not None:
                dv = max(dv, n)
                break
    prop = sexpr.child(node, "property")
    clr = sexpr.child(node, "clearance")
    msk = sexpr.child(node, "solder_mask_margin")
    return Pad(
        number=number,
        x=_num(at[1] if len(at) > 1 else 0.0),
        y=_num(at[2] if len(at) > 2 else 0.0),
        w=_num(size[1] if len(size) > 1 else 0.0),
        h=_num(size[2] if len(size) > 2 else 0.0),
        shape=shape,
        kind=kind,
        layers=_layers_of(node),
        drill=dv,
        rotation=_num(at[3] if len(at) > 3 else 0.0),
        heatsink=bool(prop) and len(prop) > 1
                 and str(prop[1]) == "pad_prop_heatsink",
        clearance=_num(clr[1] if clr and len(clr) > 1 else 0.0),
        mask_margin=_num(msk[1] if msk and len(msk) > 1 else 0.0),
    )


def _extent_on(node, layer_substr: str) -> Box:
    """Bounding box of every graphic primitive drawn on a matching layer."""
    xs, ys = [], []
    for item in node:
        if not isinstance(item, list):
            continue
        tag = sexpr.head(item)
        if tag not in _GRAPHIC_TAGS:
            continue
        lay = sexpr.child(item, "layer")
        if not lay or len(lay) < 2 or layer_substr not in str(lay[1]):
            continue
        for key in ("start", "end", "center", "mid"):
            c = sexpr.child(item, key)
            if c and len(c) > 2:
                xs.append(_num(c[1]))
                ys.append(_num(c[2]))
        pts = sexpr.child(item, "pts")
        if pts:
            for p in pts[1:]:
                if isinstance(p, list) and len(p) > 2:
                    xs.append(_num(p[1]))
                    ys.append(_num(p[2]))
        # a circle's radius has to be accounted for, or a round courtyard
        # collapses onto its own centre
        if tag in ("fp_circle", "gr_circle"):
            ctr = sexpr.child(item, "center")
            end = sexpr.child(item, "end")
            if ctr and end and len(ctr) > 2 and len(end) > 2:
                r = math.hypot(_num(end[1]) - _num(ctr[1]),
                               _num(end[2]) - _num(ctr[2]))
                xs += [_num(ctr[1]) - r, _num(ctr[1]) + r]
                ys += [_num(ctr[2]) - r, _num(ctr[2]) + r]
    if not xs:
        return EMPTY_BOX
    return Box(min(xs), min(ys), max(xs), max(ys))


def _pad_extent(pads) -> Box:
    if not pads:
        return EMPTY_BOX
    return Box(min(p.x - 0.5 * p.w for p in pads),
               min(p.y - 0.5 * p.h for p in pads),
               max(p.x + 0.5 * p.w for p in pads),
               max(p.y + 0.5 * p.h for p in pads))


def load(footprint: str) -> FootprintGeom:
    """Read one footprint by ``Lib:Name``.  Cached; never raises.

    A footprint that cannot be found or parsed comes back with
    ``provenance="estimated"`` and a ``note`` saying why, and with a 1 x 1 mm
    placeholder courtyard.  Downstream, ``layout.footprint_provenance``
    reports every one of them, so a layout can never be declared finished on
    estimated geometry -- the same discipline ``fpga.provisional_pins``
    applies to invented ball numbers.
    """
    if footprint in _CACHE:
        return _CACHE[footprint]

    geom = None
    path = None
    try:
        path = _fp.index().get(footprint)
    except Exception as exc:                       # library dir not present
        _MISSING[footprint] = str(exc)

    if path and os.path.exists(path):
        try:
            node = sexpr.parse_one(open(path, encoding="utf-8").read())
            pads = tuple(_pad_from_node(c) for c in node
                         if isinstance(c, list) and sexpr.head(c) == "pad")
            crtyd = _extent_on(node, "CrtYd")
            body = _extent_on(node, "Fab")
            if body.area <= 0.0:
                body = _extent_on(node, "SilkS")
            pad_ext = _pad_extent([p for p in pads if p.electrical])
            body = pad_ext if body.area <= 0.0 else body.union(pad_ext)
            geom = FootprintGeom(
                name=footprint,
                pads=pads,
                courtyard=crtyd,
                body=body,
                smd_only=all(not p.through for p in pads if p.electrical),
                provenance="kicad_mod",
            )
        except Exception as exc:
            _MISSING[footprint] = "%s: %s" % (type(exc).__name__, exc)

    if geom is None:
        geom = FootprintGeom(
            name=footprint,
            pads=(),
            courtyard=Box(-0.5, -0.5, 0.5, 0.5),
            body=Box(-0.5, -0.5, 0.5, 0.5),
            provenance="estimated",
            note=_MISSING.get(footprint, "footprint not found"),
        )

    from bdgen.layout import height as _height
    h, h_note = _height.table_height(footprint)
    geom.height_mm = h if h is not None else 0.0
    geom.height_source = "table" if h is not None else "unknown"
    geom.height_note = h_note

    _CACHE[footprint] = geom
    return geom


_NODE_CACHE: dict = {}


def load_node(footprint: str):
    """The parsed ``.kicad_mod`` s-expression for ``Lib:Name``, or None.

    The board emitter needs the whole node so it can re-emit the footprint;
    the placer only needs extents.  Both come from here so there is exactly one
    parse and exactly one courtyard definition in the codebase.  Two
    implementations is not a tidiness problem: the placer legalises against its
    courtyards and KiCad's DRC checks the emitter's, so a disagreement between
    them is invisible until a board fails for no visible reason.
    """
    if footprint in _NODE_CACHE:
        return _NODE_CACHE[footprint]
    node = None
    try:
        path = _fp.index().get(footprint)
        if path and os.path.exists(path):
            node = sexpr.parse_one(open(path, encoding="utf-8").read())
    except Exception as exc:
        _MISSING[footprint] = "%s: %s" % (type(exc).__name__, exc)
    _NODE_CACHE[footprint] = node
    return node


def clear_cache() -> None:
    _CACHE.clear()
    _NODE_CACHE.clear()
    _MISSING.clear()


# --------------------------------------------------------------------------
# Placement transform
# --------------------------------------------------------------------------

def transform(px: float, py: float, x: float, y: float,
              rotation: float, flipped: bool) -> tuple:
    """Footprint-local (px, py) to board coordinates.

    Board coordinates are millimetres with y increasing downwards, the same
    convention as the KiCad PCB file, so a placement can be written out
    without a second transform to get wrong.  A flipped footprint is mirrored
    in local y and its rotation negated -- which is what KiCad itself does --
    so a bottom-side part reads as a mirror image, not as a rotation.

    **The rotation sense is KiCad's, and it is not the textbook one.**  A KiCad
    footprint angle turns the part counter-clockwise *as seen on screen*, and
    screen y points down, so in these coordinates it is

        x' = x cos(t) + y sin(t)
        y' = -x sin(t) + y cos(t)

    -- the transpose of the usual matrix.  Using the textbook form instead
    places every part whose courtyard is offset from its footprint origin at
    twice that offset from where it should be: the two bottom-edge headers on
    this board, whose courtyards sit 18.4 mm from their origins, landed 36.8 mm
    from their intended positions and directly on top of each other.  The
    placer could not see it, because it checked the positions it had itself
    computed with the same wrong matrix; KiCad reported it as 199 shorted pads.
    """
    if flipped:
        py = -py
        rotation = -rotation
    a = math.radians(-rotation)
    ca, sa = math.cos(a), math.sin(a)
    return (x + px * ca - py * sa, y + px * sa + py * ca)


def rotated_box(box: Box, x: float, y: float, rotation: float,
                flipped: bool) -> Box:
    """Board-space bounding box of a footprint-local box after placement."""
    if box.w == 0.0 and box.h == 0.0:
        return Box(x, y, x, y)
    corners = [(box.x0, box.y0), (box.x1, box.y0),
               (box.x1, box.y1), (box.x0, box.y1)]
    pts = [transform(cx, cy, x, y, rotation, flipped) for cx, cy in corners]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return Box(min(xs), min(ys), max(xs), max(ys))
