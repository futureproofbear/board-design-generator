"""Pad-to-plane connection vias -- the copper that makes a pour a supply.

Why this stage exists
---------------------

:mod:`bdgen.layout.pour` put 55 365 mm2 of copper on the six plane layers the
ALPHA15 declares, and :mod:`bdgen.layout.route` states -- correctly -- that
plane nets "are not routed at all ... they are poured".  Both halves of that
are true and together they leave a hole big enough to drive the whole power
distribution network through: **a pour on ``In1.Cu`` does not connect an SMD
pad on ``F.Cu``.**  Something has to drill through.

Measured on the poured board before this module existed, by KiCad's own
connectivity rather than by any model of ours:

===============  ======  ==========  ==================================
net              pads    joined      what the pour reached geometrically
===============  ======  ==========  ==================================
``GND``             671          19   671
``VDD_1V05``         62           0   62
``VDD_2V5``          71           1   71
``VDD_1V8``          71           0   70
``VDD_3V3``          91           1   47
===============  ======  ==========  ==================================

Twenty-one pads board-wide.  The 3.8 A core rail had *zero*.  None of it
appeared in the router's completion metric, because a plane net is not a
routable net and never enters the count -- the one number that would have
reported it is the one number the design deliberately excludes.  And it is
self-reinforcing: KiCad's default ``island_removal_mode`` deletes a fill
fragment holding no pad **or via** of its net, which is why ``VDD_3V3``'s
split base plane reached only 47 of its 91 pads.  Fewer vias, less copper,
fewer places for the next via to land -- and with the vias in it reaches
**91 of 91** and 4 864 mm2 against 3 098, at KiCad's default and with no
isolated copper kept.  D-045 said the number to fix was the vias and not the
pour; this is the measurement of that.

Where the via goes
------------------

**In the pad, wherever the rules allow it, and on a short stub where they do
not.**  Not as a preference -- the board declares ``via_in_pad: true`` (D-024,
and ``examples/alpha15/alpha15_layout.yaml``) -- and the three policies were measured on
one placement, the D-045 board, with the pours and the 1655 routed segments
held fixed and the policy the only variable:

=================  ======  ======  ====  ======  =======  =======  ======
policy             placed  in pad  stub  necked  blocked  joined   uncon.
=================  ======  ======  ====  ======  =======  =======  ======
none                    0       0     0       0       --       21    1396
in pad only           560     560     0       0      344      574     843
short stub only       712       0   712     191      212      714     708
**in pad, then**  **737** **560** **177** **69** **169**  **752** **671**
**short stub**
=================  ======  ======  ====  ======  =======  =======  ======

DRC stayed at 71 findings in all four columns, in the same three categories.

Neither tier is redundant and the *order* matters as much as having both.
Stub-only reaches more pads than in-pad-only, but it pays for it: 191 of its
712 stubs have to neck to the 0.10 mm minimum trace width to fit, and a
0.10 mm neck on a supply pad is a conductor decision nobody made.  Running
in-pad first over *every* pad and only then offering stubs to what is left
gets both -- 560 in-pad vias kept, 177 stubs, and 69 necks instead of 191.
Interleaving the two tiers per pad rather than globally is measurably worse
(673 vias, 555 in pad): a stub taken early is a via site an in-pad candidate
needed.

The reason in-pad is tried first is not tidiness.  For a decoupling
capacitor the loop that sets the effective inductance runs pad -> via ->
plane -> via -> pad, and every millimetre of stub is loop the capacitor has to
drive; a via in the pad makes that term zero.  So the candidate sites for
every pad are generated cheapest-loop-first: the pad centre, then offsets that
keep the via pad inside the pad copper, then -- only if none of those is legal
-- a via wholly outside the pad with a short trace back to it.

**Decoupling capacitors go first.**  ``Instance.attributes["decouples"]`` names
the IC each support part serves; D-009 recorded that at capture time precisely
so this question has an answer that is stated rather than reconstructed.  Two
pads contending for the same patch of board is common at 0402 pitch, and the
one that gets the tighter site should be the one whose inductance is on a
critical path.  Within a decap, the stub direction is ranked by how near it
takes the via to the *other* plane-net pad of the same part -- which for a
two-pad capacitor is the partner terminal, so both vias end up on the inner
side and the loop stays small.

**Through-hole pads are skipped.**  A plated barrel already crosses every
layer in the stack, so it is connected to its plane by construction; adding a
via beside it would be copper that buys nothing and costs a via site.  On this
board that is 40 of the 966 plane-net pads, 38 of them ``GND``.  They are
*counted*, in ``by_net[net]["through"]``, rather than dropped: "this pad got
nothing" has to keep distinguishing "it needs nothing" from "there was nowhere
to put it", or the acceptance figure is permanently and invisibly wrong.

A note on the count, because it does not match the obvious one.  671 ``GND``
pads split 617 SMD, 38 through-hole and **16 card-edge fingers**, and the
fingers are counted with the SMD pads here, not with the barrels.  A finger is
plated surface copper on one face of the board; it crosses nothing, so it needs
a via exactly as an SMD pad does.  Reading "not SMD" as "already in the plane"
would write off 16 pads of the board's ground as connected when they are not.

**A pad that already has a via of its own net inside its copper is skipped**
for the same reason -- the fanout's via-in-pad, or a router via that happens
to land in a pad, is already the connection this stage would make.

Why it runs after the router, not before
----------------------------------------

:mod:`bdgen.layout.fanout` runs *before* the search because a ball's escape
needs a routing channel afterwards, and it pays for that: 257 vias and their
keepouts are committed before the first search and cost ``ddr4_clk`` ten
net-seeds (D-044).

A plane via needs no channel.  It goes straight down into copper that already
covers the whole layer, and nothing has to route to or from it.  So it can be
placed into whatever space the router left, and the ordering that follows is
the honest one: the router gets the board first, the plane vias take the
remainder, and signal completion is **unchanged to the net** rather than
traded.  Measured over five seeds in D-044's configuration: mean 55.85%,
best 57.7%, **identical seed for seed and net for net** with and without this
stage, because it is literally the same search.

The price is paid instead in coverage, and it is not small.  A trace the
router placed can forbid the via in the pad it passes: PCBWay's
``via to track clearance`` is 0.254 mm hole-to-copper, so a 0.42/0.20 mm via
needs 0.404 mm from a 0.10 mm track's centreline, while the router's own model
keeps a trace only ``clearance + trace/2`` = 0.14 mm off a pad's *edge* --
0.34 mm from a 0.40 mm ball's centre.  Every trace in that 64 um band is legal
where it stands and blocks the via.  **Every one of U1's blocked balls is
that** -- 82 of the 169 pads this stage cannot reach, checked cause by cause,
and not one of them a pad or a via conflict.  Each is reported per pad rather
than absorbed; see ``PlaneViaResult.skipped``.

The rules, and the two that bind
--------------------------------

Every candidate is checked in millimetres against real pad shapes, the routed
tracks, the routed and fanout vias, the board edge and the mounting holes --
the same exact-geometry approach and, where it can be, literally the same code
as :mod:`bdgen.layout.fanout` (its ``_Field``/``_Obs`` index and
``grid._layers_for`` are imported rather than rewritten: which face a pad is
on after a footprint flip is subtle enough that a second implementation is a
defect waiting to happen).

Two rules decide almost every rejection, and neither is the copper-to-copper
one everybody reaches for first:

* **hole to copper**, ``via_pad/2 + clearance`` = 0.300 mm against
  ``drill/2 + hole_clearance`` = 0.354 mm -- D-027's asymmetry again.
* **hole to hole, and it is measured edge to edge.**  PCBWay's rule file asks
  0.5 mm between the holes of two different nets, which for two 0.20 mm drills
  is **0.70 mm centre to centre** -- well outside the 0.564 mm the copper and
  hole-clearance rules alone imply.  This was measured, not assumed: a probe
  board of via pairs at 0.30-0.70 mm reports ``hole_to_hole`` with
  ``actual 0.4000 mm`` for a 0.60 mm pair, which is 0.60 - 0.20 and settles it.
  The same probe found the rule fires at **warning** severity in this
  project's ``.kicad_pro``, so ``kicad-cli pcb drc --severity-error`` -- the
  command every count in ``DECISIONS`` comes from -- never showed it.  Which
  means the board already breaks it and nobody knew: ``--severity-all`` on the
  D-045 board reports **168 ``hole_to_hole`` findings, all via to via**, from
  the router's and the fanout's shared 0.589 mm term, which reads the vendor's
  0.5 mm as centre-to-centre.  That is recorded in ``TODO.md`` rather than
  fixed here, because correcting the router's via lattice moves every
  completion figure in D-044.  This stage enforces the edge-to-edge reading
  and the count is 168 before and 168 after: 737 new vias, not one new
  finding.

The same-net floor is different and also real: ``via to via clearance (same
nets)`` is 0.254 mm edge to edge, so two vias of one net still need 0.454 mm
between centres.  That is what stops this stage from stitching a ground plane
solid under a BGA.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from bdgen.layout import geometry as geo
from bdgen.layout.fanout import (_Field, _build_obstacles, _pt_seg,
                                 _seg_seg)
from bdgen.layout.model import Segment, Via
#: Imported rather than reimplemented: it handles the contested-cell case (a
#: keepout cell wanted by two nets becomes a hard block, not the second net's
#: property), and a second copy of that rule is a defect waiting to happen.
from bdgen.layout.route import _claim_keepout
from bdgen.layout.route import (
    DEFAULT_SAME_NET_HOLE_MM as _route_same_net_hole)


#: Extra margin demanded of every check here, on top of the rule.  Same value
#: and same reason as :data:`bdgen.layout.fanout.DEFAULT_MARGIN_MM`: a check
#: that passes by less than 10 um is passing on floating-point noise, and the
#: margins in a ball field are genuinely that fine.
DEFAULT_MARGIN_MM = 0.010

#: PCBWay's ``hole to hole clearance (different nets)``, **edge to edge**.
DEFAULT_HOLE_TO_HOLE_MM = 0.5

#: PCBWay's ``via to via clearance (same nets)``, edge to edge.  Re-exported
#: from :mod:`bdgen.layout.route` rather than restated: this module and the
#: router both place vias, and one number in two files is the drift D-027 was
#: caused by.
DEFAULT_SAME_NET_HOLE_MM = _route_same_net_hole

#: PCBWay's ``Pad to Track clearance`` -- a plated pad to a track of another
#: net.  0.2 mm, not the 0.09 mm net-class clearance, and it applies to SMD
#: pads too because KiCad counts them as plated.
DEFAULT_PAD_TRACK_MM = 0.2

#: ``PTH to Track clearance``: a *drilled* pad's hole to another net's track.
DEFAULT_PTH_TRACK_MM = 0.33

#: ``min_copper_edge_clearance`` -- the project's, written from the vendor's
#: "Trace to Outline".
DEFAULT_EDGE_MM = 0.3


@dataclass
class PlaneViaOptions:
    """What the stage is allowed to do.

    ``via_in_pad`` should come from the board's own declaration
    (``Board.via_in_pad``) rather than be set here, for the reason D-034 gave:
    a process choice the requirements file states and no code reads is not a
    declaration, it is a comment.
    """
    #: Whether a via may sit inside the pad it connects.  Off means stubs only.
    via_in_pad: bool = True
    #: Longest stub trace, pad edge to via edge.  0 disables stubs entirely,
    #: which is the A/B against the in-pad policy.
    max_stub_mm: float = 0.8
    #: Steps the stub search takes outward, and how many directions it tries.
    stub_step_mm: float = 0.1
    directions: int = 16
    #: Offsets tried inside a pad, after the pad centre.
    in_pad_offsets: int = 8
    margin_mm: float = DEFAULT_MARGIN_MM
    hole_to_hole_mm: float = DEFAULT_HOLE_TO_HOLE_MM
    same_net_hole_mm: float = DEFAULT_SAME_NET_HOLE_MM
    pad_track_mm: float = DEFAULT_PAD_TRACK_MM
    pth_track_mm: float = DEFAULT_PTH_TRACK_MM
    edge_mm: float = DEFAULT_EDGE_MM
    #: Restrict to these refs.  Empty means every placed part.
    refs: tuple = ()


@dataclass
class PlaneViaResult:
    """Every via this stage placed, and every pad it could not reach."""
    vias: list = field(default_factory=list)
    segments: list = field(default_factory=list)
    #: net -> counts, the acceptance measure in the stage's own terms
    by_net: dict = field(default_factory=dict)
    #: (ref, pin) -> why nothing was placed
    skipped: dict = field(default_factory=dict)
    in_pad: int = 0
    stubbed: int = 0
    #: stubs that had to be narrowed to the minimum trace width to fit.  A
    #: neck on a supply pad is a compromise and is counted as one.
    narrow: int = 0
    notes: list = field(default_factory=list)

    @property
    def placed(self) -> int:
        return len(self.vias)

    def summary(self) -> dict:
        return {"vias": len(self.vias), "in_pad": self.in_pad,
                "stubbed": self.stubbed, "narrow_stubs": self.narrow,
                "stub_segments": len(self.segments),
                "blocked": len(self.skipped),
                "by_net": {k: dict(v) for k, v in sorted(self.by_net.items())}}


# --------------------------------------------------------------------------
# What a plane layer carries
# --------------------------------------------------------------------------

def plane_nets(stack) -> dict:
    """``{net: (layer name, ...)}`` from what the stackup declares.

    Read off :attr:`bdgen.stackup.Layer.pour`, never inferred from a name.
    That is D-045's decision and this module inherits it: "VDD_1V05 core
    flood" in a prose ``purpose`` field survives exactly until someone renames
    the rail, and the only symptom would be a plane nobody drills into.
    """
    out = {}
    for layer in stack.layers:
        for net in (getattr(layer, "pour", ()) or ()):
            out.setdefault(net, []).append(layer.name)
    return {k: tuple(v) for k, v in out.items()}


# --------------------------------------------------------------------------
# The copper this stage has to clear
# --------------------------------------------------------------------------

class _Copper(_Field):
    """Pads (from :mod:`bdgen.layout.fanout`), plus tracks and vias.

    ``_Field`` already indexes pads as their real shapes on their real layers
    and is reused whole.  What it does not carry is a *width* on a track or a
    *drill* on a via, because the fanout runs before any of either exists and
    its own vias are all one size.  This stage runs last and meets both, so it
    keeps its own two tables in the same buckets.
    """

    def __init__(self):
        super().__init__()
        self.tracks: dict = {}      # bucket -> [(x0,y0,x1,y1,nid,layer,width)]
        self.holes: dict = {}       # bucket -> [(x,y,nid,pad_mm,drill_mm)]

    def add_track(self, x0, y0, x1, y1, nid, layer, width):
        for k in self._keys(x0, y0, x1, y1):
            self.tracks.setdefault(k, []).append(
                (x0, y0, x1, y1, nid, layer, width))

    def add_hole(self, x, y, nid, pad_mm, drill_mm):
        self.holes.setdefault(self._key(x, y), []).append(
            (x, y, nid, pad_mm, drill_mm))


def _copper(grid, ctx, layout, routes, opts) -> _Copper:
    field_ = _Copper()
    base = _build_obstacles(grid, ctx, layout)
    field_.pads = base.pads
    layer_of = {name: i for i, name in enumerate(grid.layer_name)}
    for seg in getattr(routes, "segments", ()):
        nid = grid.net_id.get(seg.net, -2)
        field_.add_track(seg.x0, seg.y0, seg.x1, seg.y1, nid,
                         layer_of.get(seg.layer, 0), seg.width_mm)
    for via in getattr(routes, "vias", ()):
        # A stitch via carries the ground net name and is real copper on it;
        # an unnamed one belongs to no net and must be cleared as though it
        # were foreign, which -2 achieves.
        field_.add_hole(via.x, via.y, grid.net_id.get(via.net, -2),
                        via.pad_mm, via.drill_mm)
    return field_


# --------------------------------------------------------------------------
# Legality, in millimetres
# --------------------------------------------------------------------------

def _via_legal(cop: _Copper, grid, opts, nid: int, vx: float,
               vy: float) -> bool:
    """Can a through via of ``nid`` stand at (vx, vy)?

    Copper of the via's own net is not an obstacle -- that is the point of the
    via, and the pad it is placed in is the clearest case.  The fabricator's
    same-net *hole* spacing still applies: two drills too close together is a
    manufacturing limit, not an electrical one.
    """
    m = opts.margin_mm
    vpad, vdrill = grid.via_pad_mm, grid.via_drill_mm
    clr, hclr = grid.clearance_mm, grid.hole_clearance_mm

    for o in cop.near(cop.pads, vx, vy):
        d = o.dist_point(vx, vy)
        if o.nid == nid:
            # same net: only the drill-to-drill rule can still bite
            if o.drill > 0.0 and math.hypot(o.x - vx, o.y - vy) < (
                    opts.same_net_hole_mm + 0.5 * vdrill + 0.5 * o.drill + m):
                return False
            continue
        if d < max(0.5 * vpad + clr, 0.5 * vdrill + hclr) + o.extra + m:
            return False
        if o.drill > 0.0 and math.hypot(o.x - vx, o.y - vy) < (
                opts.hole_to_hole_mm + 0.5 * vdrill + 0.5 * o.drill + m):
            return False

    for ox, oy, onid, opad, odrill in cop.near(cop.holes, vx, vy):
        dist = math.hypot(ox - vx, oy - vy)
        if onid == nid:
            if dist < opts.same_net_hole_mm + 0.5 * vdrill + 0.5 * odrill + m:
                return False
            continue
        need = max(0.5 * vpad + 0.5 * opad + clr,
                   0.5 * vdrill + 0.5 * opad + hclr,
                   0.5 * odrill + 0.5 * vpad + hclr,
                   opts.hole_to_hole_mm + 0.5 * vdrill + 0.5 * odrill) + m
        if dist < need:
            return False

    for x0, y0, x1, y1, onid, _L, w in cop.near(cop.tracks, vx, vy):
        if onid == nid:
            continue
        need = max(0.5 * vpad + 0.5 * w + clr,
                   0.5 * vdrill + 0.5 * w + hclr) + m
        if _pt_seg(vx, vy, x0, y0, x1, y1) < need:
            return False
    return True


def _stub_legal(cop: _Copper, grid, opts, nid: int, layer: int, width: float,
                x0, y0, x1, y1) -> bool:
    """Can the trace joining a pad to its via run on ``layer``?"""
    m = opts.margin_mm
    clr, hclr = grid.clearance_mm, grid.hole_clearance_mm
    for o in cop.near(cop.pads, x0, y0, x1, y1):
        if o.nid == nid or layer not in o.layers:
            continue
        # A plated pad wants the vendor's 0.2 mm from a track, and a *drilled*
        # one 0.33 mm from its hole; the net-class 0.09 mm is the floor under
        # both, never the answer on its own.
        need = max(0.5 * width + clr, 0.5 * width + opts.pad_track_mm)
        if o.drill > 0.0:
            need = max(need, 0.5 * width + opts.pth_track_mm - 0.5 * o.drill)
        if o.dist_seg(x0, y0, x1, y1) < need + o.extra + m:
            return False
    for ox, oy, onid, opad, odrill in cop.near(cop.holes, x0, y0, x1, y1):
        if onid == nid:
            continue
        need = max(0.5 * opad + 0.5 * width + clr,
                   0.5 * odrill + 0.5 * width + hclr) + m
        if _pt_seg(ox, oy, x0, y0, x1, y1) < need:
            return False
    for ax, ay, bx, by, onid, L, w in cop.near(cop.tracks, x0, y0, x1, y1):
        if onid == nid or L != layer:
            continue
        if _seg_seg(x0, y0, x1, y1, ax, ay, bx, by) < \
                0.5 * width + 0.5 * w + clr + m:
            return False
    return True


# --------------------------------------------------------------------------
# Board-level keepouts a via must respect and a pad does not describe
# --------------------------------------------------------------------------

def _forbidden(ctx, layout, grid, opts):
    """``(inside(x, y) -> bool, note)`` for the outline and the drilled holes.

    A mounting hole emitted as an ``Edge.Cuts`` circle -- ``hole_style=
    "edge_cuts"``, this board's default -- is board edge as far as DRC is
    concerned, so copper owes it the same ``copper_edge_clearance`` as the
    outline.  Nothing in the netlist mentions it, which is why it is read off
    ``ctx.mechanical``: the context is where every stage already agrees on the
    mechanical contract (see :func:`bdgen.layout.mechanical.attach`).
    """
    board = layout.board
    inset = 0.5 * grid.via_pad_mm + opts.edge_mm + opts.margin_mm
    holes = []
    mech = getattr(ctx, "mechanical", None)
    if mech is not None:
        for spec in mech.hole_specs():
            holes.append((float(spec["x_mm"]), float(spec["y_mm"]),
                          0.5 * float(spec["drill_mm"]) + inset))
        cham = max(0.0, float(getattr(mech, "chamfer_mm", 0.0)))
    else:
        cham = 0.0
    w, h = board.width_mm, board.height_mm

    def ok(x, y):
        if not (inset <= x <= w - inset and inset <= y <= h - inset):
            return False
        for hx, hy, r in holes:
            if math.hypot(x - hx, y - hy) < r:
                return False
        if cham > 0.0:
            # Each 45-degree corner cut is the line ``u + v = cham`` in that
            # corner's own coordinates, and a point clears it by
            # ``(u + v - cham) / sqrt(2)``.  The placer does not model the
            # chamfer at all (see mechanical.Mechanical), so nothing upstream
            # has kept copper out of these four triangles.
            need = cham + inset * math.sqrt(2.0)
            if min(x + y, (w - x) + y, x + (h - y),
                   (w - x) + (h - y)) < need:
                return False
        return True

    return ok, ("outline inset %.3f mm, %d mounting hole(s), chamfer %.1f mm"
                % (inset, len(holes), cham))


# --------------------------------------------------------------------------
# The stage
# --------------------------------------------------------------------------

def claim_on_grid(grid, res: PlaneViaResult) -> int:
    """Reserve this stage's vias on the routing grid.  Returns how many.

    Only needed when the stage runs **before** the router.  :func:`plan`
    deliberately leaves the grid alone, which is correct when nothing routes
    afterwards and wrong the moment something does: an unclaimed plane via is a
    cell the router will hand to a trace, and then two nets share it.

    Why anyone would run it first: this stage loses every contest it enters
    when it runs last.  169 pads have no legal site on the shipped board and
    **82 of them are blocked by a trace**, because PCBWay's via-to-track rule
    needs 0.404 mm from a 0.10 mm track's centreline while the router's own
    model keeps that trace only 0.34 mm off a 0.40 mm ball's centre.  Every
    trace in that 64 um band is legal where it stands and kills the via.
    Running first inverts the trade -- see the measurement in D-051.
    """
    n = 0
    for via in res.vias:
        nid = grid.net_id.get(via.net)
        if nid is None:
            continue
        cell = grid.cell_of(via.x, via.y)
        if cell is None:
            continue
        gy, gx = cell
        xc, yc = grid.xy_of(gy, gx)
        # One cell of extra keepout when -- and only when -- this via is NOT
        # on the grid.
        #
        # Sites here are chosen in exact millimetres -- in a pad, or on a stub
        # -- so the true centre can sit up to half a cell (0.095 mm) from the
        # cell it maps to.  Claiming only `via_radius` then understates the
        # via's extent by that much, and the router placed its own vias
        # 0.50 mm centre-to-centre from plane vias where two 0.42 mm pads need
        # 0.51 mm: 20 via-to-via clearance violations, all reading "actual
        # 0.0800 mm" against a 0.0900 mm rule, which is the half-cell exactly.
        # Since D-083 the in-pad candidate tried first *is* the cell centre,
        # so most plane vias are on the lattice and the extra cell -- a 7-cell
        # keepout instead of 5 on every supply ball under the FPGA -- is not
        # owed.  Running this stage first with the extra cell on every via
        # cost 9.5 points of completion; the extra cell is charged only where
        # the offset is real.
        off_grid = math.hypot(xc - via.x, yc - via.y) > 1e-6
        grid.place_via_copper(gy, gx, nid, extra=1 if off_grid else 0)
        grid.lock_cell(gy, gx)
        n += 1
    return n


def plan(grid, stack, ctx, layout, routes, opts: PlaneViaOptions = None) -> \
        PlaneViaResult:
    """Place one via per pad of every net a plane layer pours.

    ``grid`` supplies the via geometry and ``_layers_for``; it is **not**
    mutated -- see :func:`claim_on_grid`, which is required when this stage
    runs *before* the router rather than after it.
    ``routes`` is read, not written -- call :func:`merge` to put the copper on
    the board.
    """
    opts = opts or PlaneViaOptions()
    res = PlaneViaResult()
    carried = plane_nets(stack)
    if not carried:
        res.notes.append("planevia: the stackup declares no pour net; "
                         "nothing to connect")
        return res

    cop = _copper(grid, ctx, layout, routes, opts)
    inside, edge_note = _forbidden(ctx, layout, grid, opts)
    res.notes.append("planevia: %s" % edge_note)

    design = ctx.design
    pad_net = {}
    for name, net in design.nets.items():
        for c in net.connections:
            pad_net[(c.ref, c.pin)] = name

    owners = {ref: inst.attributes.get("decouples")
              for ref, inst in design.instances.items()}

    # -- what has to be connected ----------------------------------------
    jobs = []
    refs = set(opts.refs) if opts.refs else None
    for ref, p in sorted(layout.placements.items()):
        if refs is not None and ref not in refs:
            continue
        g = ctx.geom.get(ref)
        if g is None:
            continue
        decap = bool(owners.get(ref))
        # every plane-net pad of this part, so a stub can be aimed at the
        # partner terminal of a two-pad decoupling capacitor
        mine = []
        for pad in g.pads:
            name = pad_net.get((ref, pad.number))
            if name in carried and pad.electrical:
                bx, by = geo.transform(pad.x, pad.y, p.x, p.y, p.rotation,
                                       p.flipped)
                mine.append((pad, name, bx, by))
        for pad, name, bx, by in mine:
            row = res.by_net.setdefault(
                name, {"pads": 0, "through": 0, "already": 0, "placed": 0,
                       "blocked": 0})
            row["pads"] += 1
            if pad.through:
                # A plated barrel crosses every layer in the stack, so it is
                # already in the plane; a via beside it would be copper that
                # connects nothing that is not connected.
                row["through"] += 1
                continue
            jobs.append((0 if decap else 1, ref, pad.number, name, pad,
                         bx, by, p, mine))

    jobs.sort(key=lambda j: (j[0], j[1], j[2]))

    # Two passes, and the order is global rather than per pad.  An in-pad via
    # is strictly better than a stub -- no loop, no outer-layer copper -- so
    # every pad is offered one before any pad is allowed to spend board area
    # on the fallback.  Interleaving them costs real coverage: measured on the
    # D-045 board, one interleaved pass places 555 in pad and 118 on stubs,
    # while doing all the in-pad work first places 560 in pad and 177 on
    # stubs -- 737 vias against 673, for the same rules and the same order
    # within each pass.  A greedy stub taken early is a via site an in-pad
    # candidate needed.
    in_pad_only = replace(opts, max_stub_mm=0.0) if (
        opts.via_in_pad and opts.max_stub_mm > 0.0) else None
    passes = ([(in_pad_only, True), (opts, False)] if in_pad_only
              else [(opts, False)])
    pending = jobs
    for stage_opts, keep_going in passes:
        again = []
        for job in pending:
            _rank, ref, num, name, pad, bx, by, p, mine = job
            row = res.by_net[name]
            nid = grid.net_id[name]
            if _already_joined(cop, nid, bx, by, pad, p):
                row["already"] += 1
                continue
            layer = grid._layers_for(pad, p.side)[0]
            why = _connect(cop, grid, stage_opts, res, inside, nid, name,
                           ref, num, pad, p, bx, by, mine, layer)
            if why is None:
                row["placed"] += 1
            elif keep_going:
                again.append(job)
            else:
                row["blocked"] += 1
                res.skipped[(ref, num)] = why
        pending = again

    res.notes.append(
        "planevia: %d via(s) -- %d in pad, %d on a stub (%d of them necked "
        "to the minimum trace width); %d pad(s) had no legal site"
        % (len(res.vias), res.in_pad, res.stubbed, res.narrow,
           len(res.skipped)))
    for net in sorted(res.by_net):
        r = res.by_net[net]
        res.notes.append(
            "  %-10s %3d pads: %3d through-hole (already in the plane), "
            "%3d already had a via, %3d given one, %3d blocked"
            % (net, r["pads"], r["through"], r["already"], r["placed"],
               r["blocked"]))
    return res


def _already_joined(cop: _Copper, nid: int, bx: float, by: float, pad, p) \
        -> bool:
    """Does a via of this pad's own net already stand in the pad's copper?

    The fanout's via-in-pad and the router's own in-pad fallback both produce
    exactly the connection this stage would make, so a second via beside them
    is a wasted site.  "In the copper" is the test rather than "near", because
    a via a hair outside the pad is *not* connected and would leave the pad
    isolated while looking connected in a count.
    """
    w, h = pad.w, pad.h
    if int(round(((pad.rotation + p.rotation) % 360.0) / 90.0)) % 2:
        w, h = h, w
    for ox, oy, onid, _opad, _od in cop.near(cop.holes, bx, by):
        if onid != nid:
            continue
        if pad.shape == "circle" and abs(w - h) < 1e-9:
            if math.hypot(ox - bx, oy - by) <= 0.5 * w:
                return True
        elif abs(ox - bx) <= 0.5 * w and abs(oy - by) <= 0.5 * h:
            return True
    return False


def _connect(cop, grid, opts, res, inside, nid, name, ref, num, pad, p,
             bx, by, mine, layer):
    """Try every site for one pad, cheapest loop first.

    Returns ``None`` on success, or the reason nothing could be placed.
    """
    w, h = pad.w, pad.h
    if int(round(((pad.rotation + p.rotation) % 360.0) / 90.0)) % 2:
        w, h = h, w
    circle = pad.shape == "circle" and abs(w - h) < 1e-9
    vpad = grid.via_pad_mm

    # Direction preference: toward the nearest other plane-net pad of the same
    # part.  For a two-terminal decoupling capacitor that is the partner
    # terminal, so both vias land on the inner side and the loop the capacitor
    # drives is as small as the rules allow.  With no such pad -- an IC's lone
    # ground pin -- it falls back to away from the part origin, which is where
    # free board is.
    aim = None
    best = None
    for other, _n, ox, oy in mine:
        if other.number == num:
            continue
        d = math.hypot(ox - bx, oy - by)
        if best is None or d < best:
            best, aim = d, (ox - bx, oy - by)
    if aim is None:
        aim = (bx - p.x, by - p.y)
    if abs(aim[0]) < 1e-9 and abs(aim[1]) < 1e-9:
        aim = (1.0, 0.0)
    a0 = math.atan2(aim[1], aim[0])

    def dirs(n):
        return sorted((2 * math.pi * k / n for k in range(n)),
                      key=lambda a: abs(math.atan2(math.sin(a - a0),
                                                   math.cos(a - a0))))

    # -- tier 1: the via inside the pad, loop length zero -----------------
    # The pad centre is always a candidate, even where the via pad is *wider*
    # than the land -- a 0.42 mm via on a 0.40 mm ball overhangs by 10 um, and
    # that is precisely the in-pad via the fanout already places and the one
    # D-024 chose ten layers expecting to need.  What decides legality is the
    # clearance to other copper, and that is checked exactly; requiring the
    # via to sit wholly inside the land would rule out every ball on the
    # FCVG784 for a reason no rule states.  Offsets are offered only where
    # there is room to move without leaving the land, so a larger pad can
    # still dodge a crowded neighbour.
    if opts.via_in_pad:
        room = max(0.0, (0.5 * w if circle else min(0.5 * w, 0.5 * h))
                   - 0.5 * vpad)
        # The lattice cell nearest the pad centre first, then the exact
        # centre.  The router kept its traces a whole number of cells from
        # the pad's *cell*; a pad centre sits up to half a cell off it, and
        # under a hole rule the router meets exactly (D-083) that 59 um is
        # the difference between a legal in-pad via and "no legal site" --
        # 338 pads on one build, 168 of them GND balls under the FPGA.
        cands = [grid.xy_of(*grid.cell_of(bx, by)), (bx, by)]
        if room > 1e-6:
            cands += [(bx + room * math.cos(a), by + room * math.sin(a))
                      for a in dirs(opts.in_pad_offsets)]
        for vx, vy in cands:
            if not inside(vx, vy):
                continue
            if _via_legal(cop, grid, opts, nid, vx, vy):
                _commit(cop, grid, res, name, nid, vx, vy)
                res.in_pad += 1
                return None

    # -- tier 2: a via outside the pad, joined by a stub ------------------
    # The via pad is kept wholly clear of the land: a hole part-way into a
    # solder land wicks paste and is the failure mode via-in-pad plating
    # exists to prevent, so half-measures between the two tiers are not
    # offered.
    if opts.max_stub_mm <= 0.0:
        return "no legal in-pad site and stubs are disabled"
    # Widest first, then the minimum trace, and the ladder is worth its second
    # pass: a stub as wide as the land is a neck-free continuation of the pad,
    # and a 0.10 mm one on a 3.8 A rail is not.  But insisting on the wide one
    # costs coverage -- 673 vias against 731 measured on the D-045 board -- so
    # the rule is "as wide as will fit here", decided per site rather than per
    # board.  The narrow stub is a deliberate, reported compromise, not the
    # default.
    widths = [max(grid.trace_mm, min(vpad, min(w, h)))]
    if grid.trace_mm < widths[0] - 1e-9:
        widths.append(grid.trace_mm)
    steps = max(1, int(math.ceil(opts.max_stub_mm / opts.stub_step_mm)))
    for k in range(steps + 1):
        gap = k * opts.stub_step_mm
        for a in dirs(opts.directions):
            ca, sa = math.cos(a), math.sin(a)
            reach = (0.5 * w if circle
                     else _rect_reach(0.5 * w, 0.5 * h, ca, sa))
            d = reach + 0.5 * vpad + gap
            vx, vy = bx + d * ca, by + d * sa
            if not inside(vx, vy):
                continue
            if not _via_legal(cop, grid, opts, nid, vx, vy):
                continue
            for width in widths:
                if not _stub_legal(cop, grid, opts, nid, layer, width,
                                   bx, by, vx, vy):
                    continue
                _commit(cop, grid, res, name, nid, vx, vy)
                res.segments.append(Segment(name, grid.layer_name[layer],
                                            round(bx, 4), round(by, 4),
                                            round(vx, 4), round(vy, 4),
                                            width))
                cop.add_track(bx, by, vx, vy, nid, layer, width)
                res.stubbed += 1
                if width < widths[0] - 1e-9:
                    res.narrow += 1
                return None
    return ("no legal site: in-pad blocked and no stub up to %.2f mm in %d "
            "directions is clear" % (opts.max_stub_mm, opts.directions))


def _rect_reach(hw: float, hh: float, ca: float, sa: float) -> float:
    """How far a rectangle's edge is from its centre along a direction."""
    tx = hw / abs(ca) if abs(ca) > 1e-12 else float("inf")
    ty = hh / abs(sa) if abs(sa) > 1e-12 else float("inf")
    return min(tx, ty)


def _commit(cop: _Copper, grid, res: PlaneViaResult, name: str, nid: int,
            vx: float, vy: float) -> None:
    res.vias.append(Via(name, round(vx, 4), round(vy, 4), grid.via_drill_mm,
                        grid.via_pad_mm, grid.layer_name[0],
                        grid.layer_name[-1], "plane"))
    cop.add_hole(vx, vy, nid, grid.via_pad_mm, grid.via_drill_mm)


def merge(routes, res: PlaneViaResult) -> None:
    """Put this stage's copper on the :class:`RouteResult` the emitter writes.

    Separate from :func:`plan` so a caller can measure the plan without
    committing it -- the A/B between in-pad and stub policies is exactly that
    -- and so the router's own numbers stay the router's: ``net_length`` and
    ``net_vias`` are *not* updated, because a plane net is not a routed net
    and adding these to its completion figure would flatter a metric that
    deliberately excludes it.
    """
    routes.vias.extend(res.vias)
    routes.segments.extend(res.segments)
    routes.notes.extend(res.notes)
