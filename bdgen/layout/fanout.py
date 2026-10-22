"""Dogbone escape fanout for fine-pitch BGAs, in real millimetres.

Why this is a separate stage and not more router
------------------------------------------------

:mod:`bdgen.layout.route` names its own biggest limitation and prescribes this
module as the fix:

    *"Escaping a fine-pitch BGA properly is not a general routing problem and
    should not be solved by a general router: it wants a dedicated fanout
    generator that places dogbone vias on the package's own 0.8 mm lattice,
    offset half a pitch diagonally, and hands the grid router a set of via
    sites outside the ball field."*

The arithmetic behind that sentence is the whole reason this file exists.  A
grid router resolves position at one cell, and the router's cell is
``trace + clearance`` = 0.19 mm.  A 0.8 mm ball pitch is 4.21 cells, so the
ball lattice and the routing lattice are incommensurate: the escape channel
between two balls lands at a different fraction of a cell at every ball in the
array, and the 0.08 mm of positional freedom the escape plan actually has
cannot be expressed at all.  Some balls therefore have a grid path off the top
layer and some do not, for no reason a designer would recognise.  Measured on
the monolithic ALPHA15 board, that is 131 of 172 unrouted nets touching one
part.

This module does not use the grid to *find* the escape.  It computes the escape
from the package's own geometry, in millimetres, checks it against the
fabricator's rules exactly, emits the copper itself, and only then tells the
grid where the handoff point is.  The grid is a handoff medium here, not a
search space.  That division is the point: the first hop off a fine-pitch ball
is a fixed, local, fully determined piece of geometry, and a maze search is the
wrong tool for a problem with one answer.

What it produces
----------------

For each connected ball of each detected fine-pitch ball grid:

1. **A dogbone via** at the gap-lattice site half a pitch diagonally from the
   ball -- the point in the ball field furthest from every ball, which is what
   makes it the only place a via can go at this pitch.  The direction is the
   outward diagonal (away from the package centre), because that is the
   direction the net has to travel anyway and because the outermost ring's
   outward sites lie *outside* the ball field, where nothing contends for them.
2. **The dogbone trace**, ball centre to via centre, on the top layer.  This is
   emitted copper, not a routing request.  It is 0.566 mm long at 0.8 mm pitch
   and it is the piece the grid cannot represent.
3. **A handoff terminal** for the grid router: the via's cell, on every signal
   layer, offered *instead of* the ball's own cells.  The router's job becomes
   "connect these escape points", which its grid can represent, and it can no
   longer waste an attempt trying to leave the ball field on the top layer.

Balls a dogbone cannot reach get **via-in-pad** instead -- a via centred on the
ball itself.  ``examples/alpha15/alpha15_layout.yaml`` declares ``via_in_pad: true``
(D-024) and this is the stage that finally reads it: D-034 found the flag had
zero readers anywhere in ``bdgen``.  Two things send a ball down that path.
Either no gap site around it is legal -- which is the whole of the DDR4
FBGA-96, whose 0.52 mm balls leave no site anywhere in the array -- or
``max_dogbone_ring`` cuts it off, because a dogbone via at ring 9 sits on the
same gap lattice that rings 1-8 have to escape *through*, and 30 of U1's 195
connected balls sit at ring 8 or deeper.  Turning via-in-pad off is measurable
rather than theoretical: on the ALPHA15 monolith it costs 2.2 points of
completion (D-044).

Why the diagonal gap site is the only site, and how close it is
---------------------------------------------------------------

At pitch *p* the gap site is *p*/√2 = 0.566 mm from each of the four balls
around it, and every other point in the field is nearer to some ball.  Against
the ALPHA15 via (0.42 mm pad, 0.20 mm drill) and PCBWay's 0.254 mm
hole-to-copper floor, a via needs to be
``max(via_pad/2 + clearance, drill/2 + hole_clearance)`` = 0.354 mm from
neighbouring copper, and a 0.4 mm ball's copper ends 0.2 mm from its centre.
0.566 - 0.2 = 0.366 mm.  **The margin is 12 micrometres**, and the binding rule
is the hole one, not the copper one -- the same asymmetry D-027 found in the
router.

Two consequences follow, and both were measured rather than assumed:

* **The ball has to be round.**  A 0.4 mm *square* pad reaches 0.283 mm towards
  the gap site along the diagonal, leaving 0.283 mm -- 71 um short.  So this
  module reads each pad's declared shape and treats a circle as a circle.  Using
  bounding boxes, which is what the router's cell model effectively does, would
  reject every site in the array.
* **A 0.52 mm ball at 0.8 mm pitch cannot be dogboned at all.**  0.566 - 0.26 =
  0.306 mm against 0.354 mm needed -- 48 um short.  That is the DDR4 FBGA-96
  (U7) on this board, and it is reported as such rather than silently skipped:
  no via geometry available at PCBWay's floor fixes it, because the drill is
  already at the 0.20 mm minimum.  U7 gets via-in-pad throughout instead, all
  52 of its connected balls.
* **At 0.5 mm pitch not even via-in-pad reaches every ball.**  Two vias of
  different nets must be
  ``max(via_pad + clearance, via_pad/2 + drill/2 + hole_clearance)`` = 0.564 mm
  apart, and a 0.5 mm ball pitch is *less* than that: adjacent balls cannot both
  hold a via, so roughly a checkerboard of them can be escaped at all.  On the
  0.5 mm uTFBGA-36 USB PHY (U15, 0.25 mm balls) that is 10 of 24 connected
  balls, with 14 reported as having no escape.  This is not a defect in the
  fanout; it is the reason a 0.5 mm-pitch part on this via stack needs either
  microvias or a fabricator with a tighter hole-clearance class.

What this module does not do
----------------------------

* **It does not route the escape out of the ball field.**  It gets every
  connected ball onto the inner layers at a known point and hands the rest to
  the grid router.  The channel between two *adjacent* gap-lattice vias is
  0.8 mm centre to centre, so a trace threaded between them runs 0.4 mm from
  each hole against the 0.404 mm a 0.10 mm trace needs -- **4 um short**.  A
  fully populated gap lattice is therefore not routable between at all, which is
  why the sparse fill this module produces -- 195 of U1's 841 gap sites, 23% --
  matters, and why filling it densely would be worse than doing nothing.  The
  grid router finds the second hop through what is left.  Escape *channel*
  assignment -- picking a layer and a lane per ring so the outward runs never
  meet -- is the next stage and is not here.
* **It assumes the ball lattice is axis-aligned on the board.**  A ball grid
  whose placement rotation is not a multiple of 90 degrees is skipped and
  reported, because the whole scheme depends on lattice axes the grid can also
  represent.
* **It reserves grid space for nets that may still fail to route.**  A ball's
  via and keepout are claimed before the router runs, so a net that fails
  anyway has cost the board a via site.  Its copper is *not* emitted -- see
  ``FanoutResult.by_net`` and ``route.route`` -- because a via connected on one
  layer only is a dangling via, but the reservation was still spent.
* **It does not know about differential pairs.**  Two halves of a pair get
  independent, individually-outward dogbones, which is not what a real escape
  for a matched pair looks like.
* **It front-loads via keepouts, and the most critical nets pay for it.**  257
  vias and their keepouts are committed before the first search runs, so the
  classes at the top of ``route.CRITICALITY`` -- which previously routed across
  an empty board -- now navigate a pre-populated via field.  Measured over five
  seeds on the ALPHA15 monolith the trade is strongly positive overall
  (+5.3 points, 903/1785 -> 997/1785 net-seeds) but ``ddr4_clk`` goes 25/30 ->
  15/30 and non-plane ``power`` 32/40 -> 17/40.  ``escape_only=False`` was
  measured and does not recover them, which is what identifies the cause as the
  keepouts rather than the terminal replacement.  See D-044.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from bdgen.layout import geometry as geo
from bdgen.layout.model import Segment, Via


#: A pitch at or below this counts as "fine" -- fine enough that the router's
#: 0.19 mm cell cannot represent the escape channel.  0.85 admits the 0.8 mm
#: BGA lattices on this board and excludes the 1.0 mm and coarser parts, which
#: the grid router handles perfectly well and should keep handling: a fanout via
#: is only worth its keepout where the alternative does not work.
DEFAULT_MAX_PITCH_MM = 0.85

#: Below this ball count a part is not a ball grid worth a dedicated stage.  36
#: is the 0.5 mm uTFBGA-36 PHY, which is deliberately *included* in the
#: detection sweep so that its rejection is reported with a reason rather than
#: never considered.
DEFAULT_MIN_BALLS = 36

#: Extra clearance demanded of every check here, on top of the rule.  The
#: binding margin at 0.8 mm pitch is 12 um (see the module docstring), so a
#: check that passes by less than this is passing on floating-point noise, and
#: the two places it bites are real: a via-in-pad ball is 0.5657 mm from its
#: diagonal gap sites against a 0.5640 mm via-to-via minimum -- 1.7 um -- which
#: this rejects, and should, because the emitted via lands at a grid cell centre
#: up to 0.134 mm from where this module computed it.
DEFAULT_MARGIN_MM = 0.010


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

@dataclass
class FanoutOptions:
    """What a design opts in to.

    ``max_dogbone_ring`` is the one knob that is a real engineering choice
    rather than a detection threshold.  A dogbone via at ring 9 is legal and it
    is also a via sitting in the middle of the only lattice rings 1-8 have to
    escape through, so "dogbone everything" is not obviously right.  0 means no
    limit; the value that measured best on the ALPHA15 monolith is recorded in
    ``examples/alpha15/alpha15_polarfire.alpha15_fanout``.
    """
    max_pitch_mm: float = DEFAULT_MAX_PITCH_MM
    min_balls: int = DEFAULT_MIN_BALLS
    #: 0 = no limit.  Balls deeper than this use via-in-pad instead.
    max_dogbone_ring: int = 0
    #: Balls *shallower* than this ring get no escape at all and are left to
    #: the grid router on the top layer.  1 = escape every ring, which is what
    #: this stage always did.
    #:
    #: Why an outer ring should be left alone: a through via's keepout is
    #: 0.60 mm across on every layer (0.42 pad + 2 x 0.09 clearance) and the
    #: balls are 0.80 mm apart, so two adjacent escape vias leave 0.20 mm of
    #: channel between them on L3, L8 and L10 -- and even a 0.10 mm trace
    #: needs 0.28.  An escaped outer ring is therefore a wall on every inner
    #: layer, and the rings behind it cannot get past on any layer.  Measured
    #: on the DDR4 FBGA-96: 136 escapes placed, 88 of them for nets that then
    #: failed anyway, U7's failure count unchanged at every staging point
    #: (D-078).  The standard escape for a six-column BGA is the top layer for
    #: the outer two columns each side and vias only for the middle two, so
    #: the inner layers under the outer columns stay open.
    min_ring: int = 1
    #: Whether balls with no dogbone site may take a via in their own pad.
    #: Honours the board's own ``via_in_pad`` declaration when the caller
    #: passes it; a board that has not declared it gets no in-pad vias.
    via_in_pad: bool = True
    #: Offer the router the via cell *instead of* the ball's own cells.  False
    #: keeps both, which lets the router still try a top-layer escape -- kept
    #: as an option because it is the honest A/B against this whole stage.
    escape_only: bool = True
    margin_mm: float = DEFAULT_MARGIN_MM
    #: Restrict to these refs.  Empty means detect.
    refs: tuple = ()
    #: Also escape fine-pitch *perimeter* packages -- QFN, LFCSP, WQFN, and
    #: any other SMD part whose pads sit on the hull rather than a lattice.
    #: Off by default because it is a measured trade, not a free win: see
    #: D-086 for the numbers on this board.
    perimeter: bool = False
    #: A perimeter package is one with at least this many pads whose median
    #: nearest-neighbour spacing is at or under this pitch.
    perimeter_max_pitch_mm: float = 0.65
    perimeter_min_pads: int = 8
    #: How far outward from a pad's outer edge a site may be sought.
    perimeter_reach_mm: float = 1.60


# --------------------------------------------------------------------------
# Exact geometry, because the grid's model is not exact enough for this
# --------------------------------------------------------------------------

class _Obs:
    """One piece of existing copper, as its real shape.

    The router models every pad as a box grown to whole cells, which is correct
    for a maze search and useless here: the 12 um that makes this scheme legal
    only exists if a round ball is treated as round.  So this keeps the declared
    shape and the layers the pad is actually on.
    """
    __slots__ = ("nid", "layers", "circle", "x", "y", "a", "b", "drill",
                 "extra")

    def __init__(self, nid, layers, circle, x, y, a, b, drill, extra=0.0):
        self.nid = nid
        self.layers = layers
        self.circle = circle
        self.x = x
        self.y = y
        self.a = a              # radius, or half-width
        self.b = b              # half-height (rect only)
        self.drill = drill
        #: how much more than the design rule this pad demands, from its own
        #: ``(clearance ...)`` / ``(solder_mask_margin ...)``.  0.0 for every
        #: pad on this board except the fiducials, which ask for 0.6 mm and
        #: open a 2 mm mask window -- see geometry.Pad.keepout.
        self.extra = extra

    def dist_point(self, px: float, py: float) -> float:
        """Distance from a point to this copper's edge, 0 if inside."""
        if self.circle:
            return max(0.0, math.hypot(px - self.x, py - self.y) - self.a)
        dx = max(abs(px - self.x) - self.a, 0.0)
        dy = max(abs(py - self.y) - self.b, 0.0)
        return math.hypot(dx, dy)

    def dist_seg(self, x0, y0, x1, y1) -> float:
        if self.circle:
            return max(0.0, _pt_seg(self.x, self.y, x0, y0, x1, y1) - self.a)
        return _seg_rect(x0, y0, x1, y1, self.x, self.y, self.a, self.b)


def _pt_seg(px, py, x0, y0, x1, y1) -> float:
    dx, dy = x1 - x0, y1 - y0
    d2 = dx * dx + dy * dy
    if d2 <= 0.0:
        return math.hypot(px - x0, py - y0)
    t = ((px - x0) * dx + (py - y0) * dy) / d2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def _seg_seg(ax, ay, bx, by, cx, cy, dx_, dy_) -> float:
    """Distance between two segments, 0 if they cross."""
    d1x, d1y = bx - ax, by - ay
    d2x, d2y = dx_ - cx, dy_ - cy
    den = d1x * d2y - d1y * d2x
    if abs(den) > 1e-12:
        s = ((cx - ax) * d2y - (cy - ay) * d2x) / den
        t = ((cx - ax) * d1y - (cy - ay) * d1x) / den
        if 0.0 <= s <= 1.0 and 0.0 <= t <= 1.0:
            return 0.0
    return min(_pt_seg(ax, ay, cx, cy, dx_, dy_),
               _pt_seg(bx, by, cx, cy, dx_, dy_),
               _pt_seg(cx, cy, ax, ay, bx, by),
               _pt_seg(dx_, dy_, ax, ay, bx, by))


def _seg_rect(x0, y0, x1, y1, cx, cy, hw, hh) -> float:
    if (abs(x0 - cx) <= hw and abs(y0 - cy) <= hh) or \
       (abs(x1 - cx) <= hw and abs(y1 - cy) <= hh):
        return 0.0
    ex0, ey0, ex1, ey1 = cx - hw, cy - hh, cx + hw, cy + hh
    return min(_seg_seg(x0, y0, x1, y1, ex0, ey0, ex1, ey0),
               _seg_seg(x0, y0, x1, y1, ex1, ey0, ex1, ey1),
               _seg_seg(x0, y0, x1, y1, ex1, ey1, ex0, ey1),
               _seg_seg(x0, y0, x1, y1, ex0, ey1, ex0, ey0))


class _Field:
    """Bucketed exact-geometry index over the copper this stage must clear.

    Buckets are 2 mm and every query looks at the 3x3 neighbourhood, which
    covers a 2 mm reach -- three times the largest clearance any rule here asks
    for, so a missed obstacle would be a bug rather than a tuning question.
    """
    CELL = 2.0

    def __init__(self):
        self.pads: dict = {}
        self.vias: dict = {}        # bucket -> [(x, y, nid)]
        self.dogs: dict = {}        # bucket -> [(x0, y0, x1, y1, nid, layer)]

    @staticmethod
    def _keys(x0, y0, x1, y1):
        c = _Field.CELL
        for iy in range(int(math.floor(min(y0, y1) / c)),
                        int(math.floor(max(y0, y1) / c)) + 1):
            for ix in range(int(math.floor(min(x0, x1) / c)),
                            int(math.floor(max(x0, x1) / c)) + 1):
                yield (iy, ix)

    def add_pad(self, obs: _Obs):
        r = (obs.a if obs.circle else math.hypot(obs.a, obs.b)) + obs.extra
        for k in self._keys(obs.x - r, obs.y - r, obs.x + r, obs.y + r):
            self.pads.setdefault(k, []).append(obs)

    def add_via(self, x, y, nid):
        self.vias.setdefault(self._key(x, y), []).append((x, y, nid))

    def add_dog(self, x0, y0, x1, y1, nid, layer):
        for k in self._keys(x0, y0, x1, y1):
            self.dogs.setdefault(k, []).append((x0, y0, x1, y1, nid, layer))

    @staticmethod
    def _key(x, y):
        return (int(math.floor(y / _Field.CELL)),
                int(math.floor(x / _Field.CELL)))

    def near(self, table, x0, y0, x1=None, y1=None):
        x1 = x0 if x1 is None else x1
        y1 = y0 if y1 is None else y1
        seen = set()
        out = []
        for iy, ix in self._keys(x0, y0, x1, y1):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    k = (iy + dy, ix + dx)
                    if k in seen:
                        continue
                    seen.add(k)
                    out.extend(table.get(k, ()))
        return out


# --------------------------------------------------------------------------
# Ball-grid detection
# --------------------------------------------------------------------------

@dataclass
class BallField:
    """One detected ball grid, in board millimetres and board-frame indices."""
    ref: str
    pitch: float
    ball_radius: float
    #: (i, j) -> (pin, x_mm, y_mm)
    balls: dict = field(default_factory=dict)
    ni: int = 0
    nj: int = 0
    x0: float = 0.0            # board x of index i = 0
    y0: float = 0.0
    dogbone_ok: bool = False
    reason: str = ""

    def ring(self, i: int, j: int) -> int:
        return min(i, j, self.ni - 1 - i, self.nj - 1 - j) + 1

    def site_xy(self, si: float, sj: float) -> tuple:
        return (self.x0 + si * self.pitch, self.y0 + sj * self.pitch)


def _lattice_steps(vals: list, tol: float = 0.03):
    """Base pitch of a sorted coordinate list whose gaps are all multiples.

    A ball grid with depopulated columns -- the DDR4 FBGA-96 has a 3.2 mm split
    down the middle -- is still one lattice.  Requiring a constant gap would
    reject it; requiring every gap to be an integer multiple of the smallest
    accepts it and still rejects a connector whose pads are not on a lattice at
    all.
    """
    if len(vals) < 3:
        return None
    gaps = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)]
    base = min(gaps)
    if base <= 0.0:
        return None
    for g in gaps:
        k = round(g / base)
        if k < 1 or abs(g - k * base) > tol:
            return None
    return base


@dataclass
class PerimeterPart:
    """One fine-pitch perimeter package and its outward escape geometry."""
    ref: str
    pitch: float
    #: (pin, pad_x, pad_y, out_dx, out_dy, half_len) in board millimetres,
    #: where the outward vector points away from the package centre along the
    #: pad's long axis and ``half_len`` is the pad's reach along it.
    pads: list = field(default_factory=list)


def detect_perimeter_packages(ctx, layout, grid, opts: FanoutOptions) -> tuple:
    """Fine-pitch SMD parts whose pads are on the hull, not on a lattice.

    Deliberately *excludes* anything :func:`detect_ball_fields` claims, so the
    two stages never contend for the same pad.  Detection is the same shape as
    the lattice one -- pad count and nearest-neighbour spacing -- with the
    lattice test replaced by its opposite: a ball grid has pads in its
    interior, a perimeter package does not.
    """
    from bdgen.layout import geometry as geo
    notes = []
    out = []
    lattice = {f.ref for f in detect_ball_fields(ctx, layout, grid, opts)[0]}
    refs = opts.refs or sorted(layout.placements)
    for ref in refs:
        if ref in lattice:
            continue
        g = ctx.geom.get(ref)
        p = layout.placements.get(ref)
        if g is None or p is None or not getattr(g, "smd_only", False):
            continue
        pads = [q for q in g.pads if q.electrical and not q.through
                and getattr(q, "number", None) is not None]
        if len(pads) < opts.perimeter_min_pads:
            continue
        # A thermal / exposed pad is not a perimeter terminal: it is one big
        # pad in the middle, and leaving it in makes the hull test below
        # reject the whole part.  Every QFN and LFCSP on this board has one,
        # which is why the first version of this detector found U8 and U15
        # and missed U4 and U35.  Identified by area against the median,
        # not by name or pin number.
        _areas = sorted(q.w * q.h for q in pads)
        _med = _areas[len(_areas) // 2]
        pads = [q for q in pads if q.w * q.h <= 4.0 * _med]
        if len(pads) < opts.perimeter_min_pads:
            continue
        pts = [(q.x, q.y) for q in pads]
        nn = sorted(min(math.hypot(x - x2, y - y2)
                        for j, (x2, y2) in enumerate(pts) if j != i)
                    for i, (x, y) in enumerate(pts))
        pitch = nn[len(nn) // 2]
        if pitch > opts.perimeter_max_pitch_mm:
            continue
        # Hull test: a perimeter package's pads all sit near the bounding
        # box's edge.  A part with pads well inside it is a lattice this
        # detector has no business touching, whether or not the lattice
        # detector recognised it.
        xs = [x for x, _y in pts]
        ys = [y for _x, y in pts]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)
        if w <= 0 or h <= 0:
            continue
        inset = min(w, h) * 0.30
        interior = sum(1 for x, y in pts
                       if min(x - min(xs), max(xs) - x) > inset
                       and min(y - min(ys), max(ys) - y) > inset)
        if interior > 0.10 * len(pts):
            continue
        cx = 0.5 * (min(xs) + max(xs))
        cy = 0.5 * (min(ys) + max(ys))
        part = PerimeterPart(ref=ref, pitch=pitch)
        for q in pads:
            # Outward along the pad's long axis, away from the package centre.
            # A perimeter pad is a rectangle pointing out of the package, so
            # its long axis *is* the escape direction; using the vector to the
            # centre instead sends a corner pad diagonally into its neighbour.
            long_x = q.w >= q.h
            dx, dy = (1.0, 0.0) if long_x else (0.0, 1.0)
            if (q.x - cx) * dx + (q.y - cy) * dy < 0:
                dx, dy = -dx, -dy
            half = 0.5 * (q.w if long_x else q.h)
            bx, by = geo.transform(q.x, q.y, p.x, p.y, p.rotation, p.flipped)
            ox, oy = geo.transform(q.x + dx, q.y + dy, p.x, p.y, p.rotation,
                                   p.flipped)
            vx, vy = ox - bx, oy - by
            n = math.hypot(vx, vy) or 1.0
            part.pads.append((q.number, bx, by, vx / n, vy / n, half))
        if part.pads:
            out.append(part)
    if out:
        notes.append(
            "fanout: %d fine-pitch perimeter package(s): %s"
            % (len(out), ", ".join("%s (%.2f mm, %d pads)"
                                   % (p_.ref, p_.pitch, len(p_.pads))
                                   for p_ in out)))
    return out, notes


def detect_ball_fields(ctx, layout, grid, opts: FanoutOptions) -> tuple:
    """Every part whose pads form a fine-pitch ball lattice, plus notes."""
    notes = []
    out = []
    refs = opts.refs or sorted(layout.placements)
    for ref in refs:
        g = ctx.geom.get(ref)
        p = layout.placements.get(ref)
        if g is None or p is None:
            continue
        pads = [q for q in g.pads if q.electrical and not q.through]
        if len(pads) < opts.min_balls:
            continue
        lx = sorted({round(q.x, 4) for q in pads})
        ly = sorted({round(q.y, 4) for q in pads})
        px = _lattice_steps(lx)
        py = _lattice_steps(ly)
        if px is None or py is None or abs(px - py) > 0.03:
            continue
        pitch = 0.5 * (px + py)
        if pitch > opts.max_pitch_mm:
            continue
        if len(lx) * len(ly) < opts.min_balls:
            continue

        # Every ball must be round and the same size: the 12 um that makes a
        # diagonal gap via legal at all exists only for a circular ball, and a
        # mixed-size array is not a lattice this stage should be guessing at.
        shapes = {q.shape for q in pads}
        sizes = {(round(q.w, 4), round(q.h, 4)) for q in pads}
        if len(sizes) != 1 or shapes != {"circle"}:
            notes.append("%s: %d pads on a %.2f mm lattice but shapes=%s "
                         "sizes=%s -- not a uniform round ball array, skipped"
                         % (ref, len(pads), pitch, sorted(shapes),
                            sorted(sizes)))
            continue
        ball_r = 0.5 * max(sizes.pop())

        if abs(((p.rotation % 90.0) + 90.0) % 90.0) > 0.5:
            notes.append("%s: ball lattice at %.1f degrees is not axis-aligned "
                         "on the board; the escape lattice and the router grid "
                         "would not share axes, skipped" % (ref, p.rotation))
            continue

        # Board-frame indices.  Derived from the transformed positions rather
        # than from the footprint indices so that rotation and side flip are
        # handled by the one implementation in geo.transform -- see its
        # docstring on why a second one is a trap.
        bxy = {}
        for q in pads:
            bx, by = geo.transform(q.x, q.y, p.x, p.y, p.rotation, p.flipped)
            bxy[q.number] = (bx, by)
        minx = min(v[0] for v in bxy.values())
        miny = min(v[1] for v in bxy.values())
        balls = {}
        bad = 0
        for num, (bx, by) in bxy.items():
            fi = (bx - minx) / pitch
            fj = (by - miny) / pitch
            i, j = int(round(fi)), int(round(fj))
            if abs(fi - i) > 0.08 or abs(fj - j) > 0.08:
                bad += 1
                continue
            balls[(i, j)] = (num, bx, by)
        if bad or not balls:
            notes.append("%s: %d of %d pads do not land on a %.2f mm "
                         "board-frame lattice, skipped"
                         % (ref, bad, len(pads), pitch))
            continue

        ni = max(i for i, _ in balls) + 1
        nj = max(j for _, j in balls) + 1
        need = max(0.5 * grid.via_pad_mm + grid.clearance_mm,
                   0.5 * grid.via_drill_mm + grid.hole_clearance_mm)
        have = pitch / math.sqrt(2.0) - ball_r
        f = BallField(ref, pitch, ball_r, balls, ni, nj, minx, miny)
        if have >= need + opts.margin_mm:
            f.dogbone_ok = True
            f.reason = ("gap site is %.4f mm from ball copper, %.4f mm needed "
                        "(margin %.0f um)"
                        % (have, need, 1000.0 * (have - need)))
        else:
            f.reason = ("no dogbone site: the half-pitch diagonal gap is "
                        "%.4f mm from a %.2f mm ball's copper and a %.2f/%.2f "
                        "mm via needs %.4f mm (short by %.0f um).  The drill "
                        "is already at the fabricator minimum, so no via "
                        "geometry fixes this -- via-in-pad or a tighter "
                        "hole-clearance class is the only way off these balls"
                        % (have, 2 * ball_r, grid.via_pad_mm,
                           grid.via_drill_mm, need,
                           1000.0 * (need - have)))
        out.append(f)
        notes.append("%s: %d balls on a %.2f mm lattice, %dx%d, %s"
                     % (ref, len(balls), pitch, ni, nj, f.reason))
    return tuple(out), notes


# --------------------------------------------------------------------------
# Result
# --------------------------------------------------------------------------

@dataclass
class FanoutResult:
    """Everything the stage produced, per net so the router can filter it."""
    #: net -> ([Segment], [Via])
    by_net: dict = field(default_factory=dict)
    #: (ref, pin) -> ((layer, gy, gx), ...) handoff cells
    escapes: dict = field(default_factory=dict)
    #: (ref, pin) -> reason it got nothing
    skipped: dict = field(default_factory=dict)
    dogbones: int = 0
    in_pad: int = 0
    #: balls below ``min_ring`` left to the top layer on purpose
    outer_left: int = 0
    fields: tuple = ()
    notes: list = field(default_factory=list)

    @property
    def vias(self) -> int:
        return sum(len(v) for _s, v in self.by_net.values())

    def summary(self) -> dict:
        return {"dogbones": self.dogbones, "in_pad": self.in_pad,
                "skipped": len(self.skipped), "escapes": len(self.escapes),
                "fields": [f.ref for f in self.fields]}


# --------------------------------------------------------------------------
# The stage
# --------------------------------------------------------------------------

def plan(grid, ctx, layout, opts: FanoutOptions = None,
         rank: dict = None) -> FanoutResult:
    """Place escape vias and dogbones on every fine-pitch ball grid.

    ``grid`` is mutated: vias are committed to it, their keepouts marked, the
    cells locked against rip-up, and each escaped ball's handoff cells
    registered on ``grid.escape``.  Nothing else in the flow has to know this
    ran -- a router built against a grid with no fanout behaves exactly as
    before, which is what makes this opt-in rather than a change to the router.
    """
    opts = opts or FanoutOptions()
    res = FanoutResult()
    fields, notes = detect_ball_fields(ctx, layout, grid, opts)
    res.fields = fields
    res.notes.extend(notes)
    perim = []
    if opts.perimeter:
        perim, pnotes = detect_perimeter_packages(ctx, layout, grid, opts)
        res.notes.extend(pnotes)
    if not fields and not perim:
        res.notes.append("fanout: no fine-pitch ball grid detected at or "
                         "below %.2f mm pitch" % opts.max_pitch_mm)
        return res

    obs = _build_obstacles(grid, ctx, layout)
    routable = set(ctx.routable_nets)
    pad_net = grid.pad_net
    rank = rank or {}

    for f in fields:
        _plan_field(grid, f, obs, routable, pad_net, opts, res, rank)
    before = res.dogbones
    for pp in perim:
        _plan_perimeter(grid, pp, obs, routable, pad_net, opts, res, rank)
    if perim:
        res.notes.append(
            "fanout: %d perimeter escape via(s) on %s"
            % (res.dogbones - before, ", ".join(p_.ref for p_ in perim)))

    res.notes.append(
        "fanout: %d dogbone via(s) and %d via-in-pad on %s; %d connected ball(s)"
        " left to the grid router%s"
        % (res.dogbones, res.in_pad,
           ", ".join(f.ref for f in fields) or "nothing",
           len(res.skipped),
           (" (%d of them outer rings below min_ring %d, by choice)"
            % (res.outer_left, opts.min_ring)) if res.outer_left else ""))
    return res


def _build_obstacles(grid, ctx, layout) -> _Field:
    """Every pad on the board, as its declared shape, on its real layers.

    Deliberately not read off the router's grid: ``RouteGrid`` keeps only cell
    boxes, and a cell box is exactly the approximation this stage exists to
    avoid.  ``grid._layers_for`` *is* reused, because which face a pad is on
    after a footprint flip is subtle enough that a second implementation of it
    would be a defect waiting to happen -- see its docstring.
    """
    out = _Field()
    for ref, p in sorted(layout.placements.items()):
        g = ctx.geom.get(ref)
        if g is None:
            continue
        for pad in g.pads:
            if not pad.electrical and pad.drill <= 0.0:
                continue
            px, py = geo.transform(pad.x, pad.y, p.x, p.y, p.rotation,
                                   p.flipped)
            nid = grid.pad_net.get((ref, pad.number), -2)
            layers = frozenset(grid._layers_for(pad, p.side))
            w, h = pad.w, pad.h
            if int(round(((pad.rotation + p.rotation) % 360.0) / 90.0)) % 2:
                w, h = h, w
            circle = pad.shape == "circle" and abs(w - h) < 1e-9
            extra = max(0.0, pad.keepout - grid.clearance_mm)
            if circle:
                o = _Obs(nid, layers, True, px, py,
                         0.5 * max(w, pad.drill), 0.0, pad.drill, extra)
            else:
                o = _Obs(nid, layers, False, px, py,
                         0.5 * max(w, pad.drill), 0.5 * max(h, pad.drill),
                         pad.drill, extra)
            out.add_pad(o)
    return out


def _plan_perimeter(grid, part, obs: _Field, routable: set, pad_net: dict,
                    opts: FanoutOptions, res: FanoutResult,
                    rank: dict) -> None:
    """One escape via per routable pad, stepping outward from the pad edge."""
    cand = []
    for pin, bx, by, dx, dy, half in part.pads:
        net = grid.id_net.get(pad_net.get((part.ref, pin), -2))
        if net is None or net not in routable:
            continue
        cand.append((rank.get(net, 99), pin, bx, by, dx, dy, half, net))
    cand.sort()
    step = grid.pitch
    # The first site that could possibly be legal: clear of the pad's own
    # copper by the via's radius and the clearance.
    start = 0.5 * grid.via_pad_mm + grid.clearance_mm
    steps = max(1, int(round(opts.perimeter_reach_mm / step)))
    for _r, pin, bx, by, dx, dy, half, net in cand:
        nid = grid.net_id[net]
        for k in range(steps + 1):
            t = half + start + k * step
            if _try_via(grid, part.ref, pin, obs, res, net, nid,
                        bx + dx * t, by + dy * t, (bx, by), opts):
                res.dogbones += 1
                break
        else:
            res.skipped[(part.ref, pin)] = (
                "no legal escape site within %.2f mm outward"
                % opts.perimeter_reach_mm)


def _plan_field(grid, f: BallField, obs: _Field, routable: set,
                pad_net: dict, opts: FanoutOptions, res: FanoutResult,
                rank: dict) -> None:
    # Connected balls only, outer ring first.  Outer first is not arbitrary:
    # the outermost ring's outward gap sites lie *outside* the ball field
    # entirely, where nothing else wants them, and every ring's outward site
    # sits between its own column and the next one out -- so ring r and ring
    # r-1 do not contend for the same site, and taking them in order means a
    # ball only ever loses a site to a peer in its own ring.  Criticality
    # breaks ties within a ring so that, when two peers do contend, the same
    # ordering the router uses decides it.
    cand = []
    for (i, j), (pin, bx, by) in f.balls.items():
        net = grid.id_net.get(pad_net.get((f.ref, pin), -2))
        if net is None or net not in routable:
            continue
        cand.append((f.ring(i, j), rank.get(net, 99), pin, i, j, bx, by, net))
    cand.sort()

    ci = 0.5 * (f.ni - 1)
    cj = 0.5 * (f.nj - 1)
    limit = opts.max_dogbone_ring or 10 ** 9

    deferred = []
    skipped_outer = 0
    for ring, _r, pin, i, j, bx, by, net in cand:
        if ring < opts.min_ring:
            # Left to the top layer on purpose -- not deferred to via-in-pad,
            # which would put the wall back.  The router keeps the ball's own
            # cells as its terminal because nothing is registered on
            # grid.escape for it.
            skipped_outer += 1
            res.outer_left += 1
            continue
        if not f.dogbone_ok or ring > limit:
            deferred.append((ring, pin, i, j, bx, by, net))
            continue
        nid = grid.net_id[net]
        # Outward diagonals first: score each of the four half-pitch diagonal
        # offsets by how far it points away from the package centre.
        rx, ry = i - ci, j - cj
        order = sorted(((-(dx * rx + dy * ry), dx, dy)
                        for dx in (-0.5, 0.5) for dy in (-0.5, 0.5)))
        placed = False
        for _s, dx, dy in order:
            vx, vy = f.site_xy(i + dx, j + dy)
            if _try_via(grid, f.ref, pin, obs, res, net, nid, vx, vy,
                        (bx, by), opts):
                res.dogbones += 1
                placed = True
                break
        if not placed:
            deferred.append((ring, pin, i, j, bx, by, net))

    # via-in-pad for whatever a dogbone could not reach.  This is the
    # mechanism examples/alpha15/alpha15_layout.yaml's via_in_pad: true declares, and
    # D-024 chose the ten-layer stack expecting to need it.
    for ring, pin, i, j, bx, by, net in deferred:
        nid = grid.net_id[net]
        if opts.via_in_pad and _try_via(grid, f.ref, pin, obs, res, net, nid,
                                        bx, by, None, opts):
            res.in_pad += 1
            continue
        res.skipped[(f.ref, pin)] = (
            "ring %d: no legal dogbone site and %s"
            % (ring, "via-in-pad also blocked" if opts.via_in_pad
               else "via-in-pad not enabled"))


def _try_via(grid, ref: str, pin: str, obs: _Field, res: FanoutResult,
             net: str, nid: int, vx: float, vy: float, dog,
             opts: FanoutOptions) -> bool:
    """Place a via for ``(vx, vy)`` on the nearest lattice cell that is legal.

    The via is emitted at a *cell centre*, never at the exact millimetre
    point this stage computed, because the router keeps later traces a whole
    number of cells from the via's cell and not from the via: a ball centre
    sits up to 59 um off the lattice (0.8 mm is 6.79 cells), and with the
    keepout sized to the rule exactly (D-083) that offset was three real
    `clearance` errors, 6-12 um short, against DDR tracks threading the
    field.  So the candidates are cells, nearest first, and each is judged
    by the exact geometry where it will actually stand.  An in-pad via may
    only take the nearest cell (at most 83 um off a 0.40 mm ball's centre,
    still a via in the pad); a dogbone via, which sits in open copper at the
    diagonal between four balls, may take any cell within its own pad radius
    of the diagonal -- the diagonal clears its neighbours by 66 um and a
    single snapped cell often does not, but one of its neighbours does.
    """
    limit = (0.5 * grid.via_pad_mm if dog is not None
             else 0.71 * grid.pitch + 1e-9)
    for gy, gx in _cells_for(grid, vx, vy, limit):
        if _try_via_at(grid, ref, pin, obs, res, net, nid, gy, gx, dog, opts):
            return True
    if dog is not None:
        # No cell centre clears the neighbours: at 0.8 mm pitch under a
        # 0.254 mm hole rule the exact diagonal clears them by 2 um, and no
        # lattice point does.  Then the via goes at the exact point, off the
        # lattice, and its cell's keepout is grown by one cell so the router
        # keeps the true distance -- the plane-via stage's rule for the same
        # situation (`via_radius + 1`).  One channel cell is the price.
        cell = _via_cell(grid, nid, vx, vy)
        if cell is not None:
            return _try_via_at(grid, ref, pin, obs, res, net, nid, cell[0],
                               cell[1], dog, opts, exact=(vx, vy))
    return False


def _cells_for(grid, vx: float, vy: float, limit: float) -> list:
    """Cells within ``limit`` of a point, nearest first."""
    gy0, gx0 = grid.cell_of(vx, vy)
    out = []
    for dy in (0, -1, 1):
        for dx in (0, -1, 1):
            gy, gx = gy0 + dy, gx0 + dx
            if 0 <= gy < grid.ny and 0 <= gx < grid.nx:
                xc, yc = grid.xy_of(gy, gx)
                d = math.hypot(xc - vx, yc - vy)
                if d <= limit:
                    out.append((d, gy, gx))
    return [(gy, gx) for _d, gy, gx in sorted(out)]


def _try_via_at(grid, ref: str, pin: str, obs: _Field, res: FanoutResult,
                net: str, nid: int, gy: int, gx: int, dog,
                opts: FanoutOptions, exact=None) -> bool:
    """Legality-check one via (plus its dogbone) exactly, then commit it.

    Every rule is checked in millimetres against real shapes before anything is
    written, and the grid is only touched once the answer is yes.  A
    half-committed via -- copper emitted, keepout not marked -- is the one
    failure mode that would put a design-rule violation on the board with
    nothing to report it.
    """
    m = opts.margin_mm
    vpad, vdrill = grid.via_pad_mm, grid.via_drill_mm
    clr, hclr, trace = grid.clearance_mm, grid.hole_clearance_mm, grid.trace_mm

    # The cell was chosen by the caller; it must be free on every layer, and
    # every exact check below judges the position that will be emitted.
    if not _cell_free(grid, nid, gy, gx):
        return False
    vx, vy = exact if exact is not None else grid.xy_of(gy, gx)

    #: via copper / via hole against other nets' copper.  Both, because
    #: D-027's finding was that the hole rule binds first and nothing had a
    #: term for it: 0.354 mm here against 0.300 mm for copper.
    need_via = max(0.5 * vpad + clr, 0.5 * vdrill + hclr) + m
    #: a trace centreline against other nets' copper, same two rules
    need_dog = max(0.5 * trace + clr, 0.5 * trace + hclr - 0.5 * vdrill) + m
    #: via centre to via centre, different nets -- route.RouteGrid's own
    #: via_pitch_cells derivation, in millimetres instead of cells
    need_vv = max(vpad + clr, 0.5 * vpad + 0.5 * vdrill + hclr, 0.5) + m
    #: a trace centreline to another net's via centre
    need_dv = max(0.5 * vpad + clr, 0.5 * vdrill + hclr) + 0.5 * trace + m

    # -- the via, against every pad on any layer (a through via is on all) --
    for o in obs.near(obs.pads, vx, vy):
        if o.nid == nid:
            continue
        d = o.dist_point(vx, vy)
        if d < need_via + o.extra:
            return False
        if o.drill > 0.0 and math.hypot(o.x - vx, o.y - vy) < \
                max(0.5, 0.5 * vdrill + 0.5 * o.drill + hclr) + m:
            return False
    # -- the via, against vias this stage has already placed ---------------
    for ox, oy, onid in obs.near(obs.vias, vx, vy):
        if onid == nid:
            continue
        if math.hypot(ox - vx, oy - vy) < need_vv:
            return False
    # -- the via, against dogbones this stage has already emitted ---------
    for x0, y0, x1, y1, onid, _L in obs.near(obs.dogs, vx, vy):
        if onid == nid:
            continue
        if _pt_seg(vx, vy, x0, y0, x1, y1) < need_dv:
            return False

    # -- the dogbone trace, top layer only --------------------------------
    if dog is not None:
        bx, by = dog
        for o in obs.near(obs.pads, bx, by, vx, vy):
            if o.nid == nid or 0 not in o.layers:
                continue
            if o.dist_seg(bx, by, vx, vy) < need_dog + o.extra:
                return False
        for ox, oy, onid in obs.near(obs.vias, bx, by, vx, vy):
            if onid == nid:
                continue
            if _pt_seg(ox, oy, bx, by, vx, vy) < need_dv:
                return False
        for x0, y0, x1, y1, onid, L in obs.near(obs.dogs, bx, by, vx, vy):
            if onid == nid or L != 0:
                continue
            if _seg_seg(bx, by, vx, vy, x0, y0, x1, y1) < trace + clr + m:
                return False

    # -- and the grid has to be able to hold it: `cell`, chosen above ------

    # `obs` is built from the design's own geometry -- pads, and whatever this
    # stage has placed so far. It does not contain the router's traces,
    # because this stage was written to run before any existed. Once it can be
    # staged mid-route (`route(fanout_after=...)`, D-074) that stops being
    # true, and a dogbone drawn across a routed net is a short: 6
    # `shorting_items`, 2 `clearance` and 1 `hole_clearance` appeared the
    # first time the stage ran after `sgmii`.
    #
    # So the grid is asked as well, about both halves of the escape:
    # Two questions to the live grid, because `obs` only knows the design's
    # geometry and this stage's own output -- not the router's copper, which
    # exists once the stage is scheduled mid-route (`fanout_after`, D-074).
    #
    # The via: `grid.via_legal(..., in_pad=True)`. That is the router's own
    # via test -- another net's via within six cells, this net's within four,
    # routed copper under the pad -- with exactly one term waived: the pad
    # envelope, because an escape via sits inside the ball it escapes. The
    # full test was tried first and forbade nearly every escape (`ddr4_data`
    # 5/18 -> 1/18); no test at all shipped 24 `hole_to_hole`, 4
    # `shorting_items`, 3 `hole_clearance`. Neither is the rule. This is.
    #
    # The dogbone: cell by cell over the envelope `_mark_trace` claims --
    # which used to *skip* cells it could not have and draw the trace anyway.
    # An escape via is top-anchored: it spans from the ball's layer to the
    # first inner signal layer and no further, if the board declares such a
    # via.  That is the whole point of D-081 -- a blind escape leaves L8 and
    # L10 open under the BGA -- and on a through-only board this resolves to
    # the through span, changing nothing.
    elo, ehi = grid.via_type_for(0, min(1, grid.nl - 1))
    if not grid.via_legal(gy, gx, nid, in_pad=True, lo=elo, hi=ehi):
        return False
    if dog is not None and not _trace_clear(grid, nid, dog[0], dog[1], vx, vy):
        return False

    # committed from here on
    grid.place_via_copper(gy, gx, nid, lo=elo, hi=ehi,
                          extra=1 if exact is not None else 0)
    grid.lock_cell(gy, gx)
    obs.add_via(vx, vy, nid)
    segs, vias = res.by_net.setdefault(net, ([], []))
    vias.append(Via(net, round(vx, 4), round(vy, 4), vdrill, vpad,
                    grid.layer_name[elo], grid.layer_name[ehi], "fanout"))
    if dog is not None:
        bx, by = dog
        segs.append(Segment(net, grid.layer_name[0], round(bx, 4),
                            round(by, 4), round(vx, 4), round(vy, 4), trace))
        obs.add_dog(bx, by, vx, vy, nid, 0)
        _mark_trace(grid, nid, bx, by, vx, vy)

    # The handoff is the via's cell on the layers the via actually reaches.
    # For a through via that is every signal layer, which is what this always
    # was; for a blind escape it is the two it spans.  Offering the cell on L8
    # and L10 for an L1-L3 via let the router land there, declare the ball
    # reached, and emit a track ending on a via that does not exist on that
    # layer: 14 `track_dangling` on In7.Cu and 14 `via_dangling` on the first
    # legal blind-via board (D-081).
    handoff = tuple((L, gy, gx) for L in range(elo, ehi + 1))
    # The router is told about this pad's escape here and nowhere else.  The
    # cells are offered on every layer the via *spans*: a search that starts
    # at this cell on one of them is starting on copper that already exists,
    # which is the whole point of doing the escape before the search rather
    # than during it.  A layer the via does not reach is not copper, and
    # offering it was a dangling track waiting to be emitted.
    grid.escape[(ref, pin)] = (handoff, opts.escape_only)
    res.escapes[(ref, pin)] = handoff
    return True


def _cell_free(grid, nid: int, gy: int, gx: int) -> bool:
    """Whether a cell can take this net's via: no other net on any layer."""
    if not all(grid.viak[L, gy, gx] in (-1, nid) for L in range(grid.nl)):
        return False
    for L in range(grid.nl):
        if grid.blocked[L, gy, gx] or grid.contest[L, gy, gx]:
            return False
        if grid.occ[L, gy, gx] not in (-1, nid):
            return False
    return True


def _via_cell(grid, nid: int, vx: float, vy: float):
    """The grid cell that will stand for an off-grid via, or None.

    The via itself is placed at the exact millimetre position this stage
    computed -- it has to be, since the whole point is that no cell centre is
    in the right place -- but the grid needs *a* cell to represent it, and the
    router will start its search from that cell's centre.  The nearest cell
    centre is at most half a cell diagonal away, 0.134 mm at this pitch, which
    is inside the 0.21 mm via pad: the router's first segment therefore starts
    on copper the via already has, so the connection is real and no stub is
    needed to make it.  Any larger snap and the two would not touch.
    """
    gy, gx = grid.cell_of(vx, vy)
    if not _cell_free(grid, nid, gy, gx):
        return None
    xc, yc = grid.xy_of(gy, gx)
    if math.hypot(xc - vx, yc - vy) > 0.5 * grid.via_pad_mm:
        return None
    return (gy, gx)


def _trace_clear(grid, nid: int, x0, y0, x1, y1) -> bool:
    """Is every cell a dogbone would claim free, or already this net's?

    Same geometry as :func:`_mark_trace` -- it has to be, or the check and the
    claim disagree and the disagreement is a short.
    """
    r = 0.5 * grid.trace_mm + grid.clearance_mm + 0.5 * grid.trace_mm
    ya, xa = grid.cell_of(min(x0, x1) - r, min(y0, y1) - r)
    yb, xb = grid.cell_of(max(x0, x1) + r, max(y0, y1) + r)
    for gy in range(max(0, ya), min(grid.ny - 1, yb) + 1):
        for gx in range(max(0, xa), min(grid.nx - 1, xb) + 1):
            cx, cy = grid.xy_of(gy, gx)
            if _pt_seg(cx, cy, x0, y0, x1, y1) > r + 1e-9:
                continue
            if grid.blocked[0, gy, gx] or grid.contest[0, gy, gx]:
                return False
            if grid.occ[0, gy, gx] not in (-1, nid):
                return False
    return True


def _mark_trace(grid, nid: int, x0, y0, x1, y1) -> None:
    """Claim the top-layer cells the dogbone's clearance envelope covers.

    Marking radius is ``trace/2 + clearance + trace/2`` -- one full cell pitch
    -- so that any cell this leaves free has its centre further than that from
    the dogbone's centreline, which is exactly the trace-to-trace rule the grid
    encodes everywhere else.  Cells are locked as well as claimed: a rip-up
    restores a cell to ``base_occ``, and this copper is not the router's to
    give back.
    """
    r = 0.5 * grid.trace_mm + grid.clearance_mm + 0.5 * grid.trace_mm
    ya, xa = grid.cell_of(min(x0, x1) - r, min(y0, y1) - r)
    yb, xb = grid.cell_of(max(x0, x1) + r, max(y0, y1) + r)
    for gy in range(ya, yb + 1):
        for gx in range(xa, xb + 1):
            cx, cy = grid.xy_of(gy, gx)
            if _pt_seg(cx, cy, x0, y0, x1, y1) > r + 1e-9:
                continue
            if grid.occ[0, gy, gx] in (-1, nid):
                grid.occ[0, gy, gx] = nid
                grid.lock_cell(gy, gx, layers=(0,))
