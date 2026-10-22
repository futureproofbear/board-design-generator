"""Grid A* routing over a multi-layer uniform grid.

Placement is the hard optimisation problem; routing is the one that tells you
whether the placement was any good.  Until this module existed the flow stopped
at a legal placement and reported wirelength estimates, which is exactly the
self-flattery :mod:`bdgen.layout.pipeline` warns about elsewhere: HPWL is a
lower bound that no router achieves, and a placement with zero courtyard
overlap can still be unroutable.

Why a grid maze router, and why A*
----------------------------------

Three families were available.  A **rip-up-and-reroute grid router** (Lee,
*An Algorithm for Path Connections and Its Applications*, IRE Trans. EC-10,
1961) is the oldest and the only one whose failure mode is honest: it either
finds a path on the grid or reports that it cannot.  A **channel/topological
router** needs a channel decomposition that a 359-part mixed-signal board does
not naturally have.  A **negotiated-congestion router** (PathFinder;
McMurchie & Ebeling, FPGA'95) is the better algorithm for a congested board,
but it needs many global iterations over all nets to converge and its
intermediate states are illegal, so a run that is stopped early reports
nothing usable.  Lee's scheme degrades gracefully instead: whatever it has
routed at any moment is legal.

Plain Lee expands a breadth-first wavefront over the whole grid, which on this
board is 605 x 578 cells per layer over four signal layers -- 1.4 million
cells, most of them nowhere near the net being routed.  Hadlock (*A Depth-First
Iterative Algorithm for the Single-Layer Wire Routing Problem*, 1977) and
Soukup (1978) both attack that by biasing the expansion towards the target;
A* with a Manhattan distance-to-target heuristic (Hart, Nilsson & Raphael,
1968) is the general form of the same idea and, because Manhattan distance
never exceeds the true remaining cost when a straight step costs 1 and turns
and vias cost more, it keeps Lee's optimality guarantee while expanding a
small fraction of the cells.  That is the whole reason A* is here: not to find
better paths than Lee, but to find the *same* paths without touching the rest
of the board.

Multi-pin nets are decomposed into a sequence of two-point connections to a
growing tree, nearest-unconnected-terminal first.  This is the standard
approximation to a rectilinear Steiner minimal tree (which is NP-hard) and it
is what gives the router its Steiner-like behaviour for free: each new search
starts from *every* cell of the tree already built, so it joins the tree
wherever that is cheapest rather than at a nominated pin.

What this router does not do
----------------------------

Stated plainly, because a router that hides its limitations is worse than no
router:

* **It routes on a fixed grid at one width.**  Cell pitch is
  ``trace + clearance`` from the escape plan (0.09 + 0.09 mm), so every trace
  comes out 0.09 mm wide.  The impedance plan in
  ``examples/alpha15/alpha15_stackup.impedance_plan()`` calls for 0.13-0.19 mm on the
  striplines.  Widths are therefore **not** to the impedance plan, and the
  routed lengths here are geometry, not a timing budget.
* **No differential-pair routing.**  ``lvds``, ``sgmii`` and ``ddr4_clk`` nets
  are routed as independent single-ended nets.  The ``diff_pair`` field on
  ``Net`` is read for ordering only.  Length matching, intra-pair skew and
  coupled routing are absent.
* **All vias are through vias**, because that is what the design's escape plan
  specifies (0.20 mm drill, 0.45 mm pad).  A via therefore consumes its cell on
  *every* layer, which is the real cost of a through-via stack and the reason
  the region under the BGA congests quickly.
* **Vias are allowed in pads.**  At 0.8 mm ball pitch with 0.4 mm balls
  there is no free cell between neighbouring balls on the top layer at this
  grid pitch, so the only way off the top layer at an interior ball is a via in
  the ball pad.  The stackup notes say the ten-layer stack was chosen
  specifically to *avoid* via-in-pad, so every one of these is counted and
  reported in ``RouteResult.notes``.  They are a real deviation from the escape
  plan, not a detail.
* **The BGA escape channel the stackup counts on does not exist on this grid,
  and that is the single biggest reason nets fail here.**  The escape plan's
  arithmetic is right: two 0.45 mm via pads 0.8 mm apart leave 0.35 mm between
  them, and a 0.09 mm trace with 0.09 mm clearance either side needs 0.27 mm,
  so one trace fits -- with 0.08 mm of positional freedom.  A grid whose cells
  are 0.18 mm apart cannot represent an 0.08 mm band, so on this grid the
  channel between two escape vias is simply absent, and once a ball has a via
  the balls behind it are walled in.  Escaping a fine-pitch BGA properly is not
  a general routing problem and should not be solved by a general router: it
  wants a dedicated fanout generator that places dogbone vias on the package's
  own 0.8 mm lattice, offset half a pitch diagonally, and hands the grid router
  a set of via sites outside the ball field.

  **That generator now exists** -- :mod:`bdgen.layout.fanout`, run from here
  via the ``fanout`` argument -- and it does exactly what the paragraph above
  asks for: it works in millimetres on the package lattice instead of on this
  grid, emits the dogbone and its via itself, and replaces the ball's terminal
  with the via's cell so this router never attempts the top-layer escape that
  the grid cannot represent.  It is **opt-in**, and off by default, because
  every measured number in D-025 through D-035 was taken without it.  What it
  does *not* do is assign the escape channel *out* of the ball field, so this
  bullet's arithmetic still governs the second hop: it is why the fanout fills
  only about a quarter of the gap lattice rather than all of it.  The parts on
  0.5 mm pitch (the LFCSP-72 DAC, the 0.5 mm uTFBGA PHY) are unchanged and
  still effectively unroutable here.
* **A through-hole part's fanout corridor is one cell wide.**  That is enough
  for a five-pin SMA and nowhere near enough for a 2x30 1.27 mm pin socket,
  whose inner row has to cross the outer row's corridor to get anywhere.
* **Clearance is resolved at one-cell granularity.**  Pad and via keepouts are
  expanded to whole cells, and the via keepout uses a single radius derived
  from ``via_pad/2 + clearance + trace/2``.  A via pad beside a *large* pad
  (a 1 mm thermal, say) is therefore checked slightly optimistically.
* **The A* search is windowed.**  Each two-point search runs inside the
  bounding box of its endpoints grown by a margin, escalating over a few tries.
  A net reported failed is a net this router failed with those windows; a
  larger window might have found a detour.  The escalation ends at a window
  that covers essentially the whole board, so this is a runtime knob rather
  than a systematic excuse, but it is not nothing.
* **Rip-up is local and greedy.**  It rips the least critical nets whose copper
  lies in the failing net's bounding box.  It does not do negotiated
  congestion, so it will not resolve a mutual deadlock between two nets of the
  same criticality.
* **Planes are assumed to serve plane nets.**  ``LayoutContext.plane_nets``
  are not routed at all, which is correct -- they are poured -- but it means
  the router never checks that a plane can actually reach every one of its
  pads through the via field it has just created.

What it actually achieves
-------------------------

On the monolithic ALPHA15 PolarFire board (436 parts, 372 nets, 357 routable)
over ``pipeline.run(constraints=alpha15_constraints(), seed=0..4)`` -- five
seeds, same placements for both columns, ``fanout`` being the only difference:

=========================  ==============  =================
                           no fanout       with fanout
=========================  ==============  =================
seed 0                              50.1%              57.7%
seed 1                              46.5%              52.1%
seed 2                              51.3%              57.4%
seed 3                              52.1%              56.9%
seed 4                              52.9%              55.2%
**mean**                        **50.6%**          **55.9%**
best                                52.9%              57.7%
nets touching U1 that fail        127-143            105-115
vias on the board                 474-525            627-735
DRC against PCBWay's own file          71                 71
=========================  ==============  =================

Every seed improves, and DRC is unchanged in both count and category
(``annular_width`` 36, ``copper_edge_clearance`` 18, ``drill_out_of_range``
17 -- the three deliberate waivers of D-035, none of them router copper).

By net class, summed over all five seeds so the comparison is not one lucky
placement (routed / attempted): ``ddr4_data`` 19/90 -> 56/90, ``ddr4_addr``
25/135 -> 49/135, ``sgmii`` 27/90 -> 42/90, ``lvds`` 187/300 -> 216/300,
``default`` 585/1075 -> 592/1075.  **Two classes get worse**: ``ddr4_clk``
25/30 -> 15/30 and non-plane ``power`` 32/40 -> 17/40, because the fanout
commits 257 vias and their keepouts *before* the first search, so the classes
at the top of ``CRITICALITY`` no longer route across an empty board.  That is
a real cost of the stage, not noise, and D-044 records what was measured
trying to recover it.

Without the fanout the failures concentrate on five parts, each for a reason
named in the list above: the DDR4 FBGA-96 (0.8 mm balls), a 2x30 1.27 mm pin
socket (one-cell fanout corridor per pin), a 0.5 mm-pitch LFCSP-72 and a
0.5 mm-pitch uTFBGA-36, and the RJ45 and SMA connectors.  The fanout addresses
the first, and gives the uTFBGA-36 the only escape its 0.5 mm pitch allows
(via-in-pad on about a checkerboard of its balls -- see
:mod:`bdgen.layout.fanout`); the other four are untouched.
"""
from __future__ import annotations

import collections
import heapq
import math
import re
from dataclasses import dataclass, field

import numpy as np

from bdgen.layout import geometry as geo
from bdgen.layout.cost import PlacementState
from bdgen.layout.model import BOTTOM, RouteResult, Segment, Via


# --------------------------------------------------------------------------
# Defaults
# --------------------------------------------------------------------------

#: Escape geometry.  These are ``examples/alpha15/alpha15_stackup.ESCAPE`` verbatim.
#: They are duplicated as defaults rather than imported because ``bdgen`` is
#: the library and ``designs`` is a consumer of it, and a library that imports
#: its caller's numbers cannot be reused.  A caller with a different escape
#: plan passes its own; ``RouteResult.notes`` records which was used, so the
#: two silently drifting apart is at least visible.
#: 0.10, not the 0.09 of the escape plan. PCBWay allow 0.09 mm track on
#: *outer* layers only and require 0.10 mm on inner ones, and this router puts
#: copper on both -- so 199 inner-layer traces were 10 um under the vendor
#: minimum. Nothing reported it, because `write_project` transcribes a single
#: global `min_track_width` and cannot express a per-layer rule; it took
#: running the vendor's own `.kicad_dru` to see it.
#:
#: 0.10 satisfies both layers and still clears the BGA escape: a 0.35 mm
#: channel between 0.45 mm via pads fits 0.10 + 2 x 0.09 = 0.28 mm.
DEFAULT_TRACE_MM = 0.10
DEFAULT_CLEARANCE_MM = 0.09
#: 0.42, down from 0.45, and the reason is the hole-to-copper rule rather than
#: anything about the pad itself. At 0.45 the required via pitch is 0.579 mm,
#: which rounds up to 4 grid cells (0.76 mm) and coarsens the via lattice by a
#: third; at 0.42 it is 0.564 mm and still fits 3 cells (0.57 mm). Measured on
#: the monolithic board, same placement: 53.2% -> 56.3% completion, 71 -> 84
#: BGA nets, and DRC hole-clearance violations 206 -> 47.
#:
#: The cost is annular ring, 0.125 -> 0.110 mm, which stays inside PCBWay's
#: stated via minimums (pad >= 0.35 mm, hole >= 0.2 mm) but is less tolerant of
#: drill wander. The offsetting gain is that the BGA escape channel widens from
#: 0.35 to 0.38 mm at the same 0.8 mm ball pitch.
DEFAULT_VIA_PAD_MM = 0.42
DEFAULT_VIA_DRILL_MM = 0.20

#: Fabricator minimum between a drilled hole and unassociated copper.
#: PCBWay's own ``.kicad_dru``: ``(constraint hole_clearance (min 0.254mm))``.
#: Not a generic figure -- the vendor's, from the file in ``references/``.
DEFAULT_HOLE_CLEARANCE_MM = 0.254

#: Fabricator minimum between two drilled holes on **different nets**, edge to
#: edge.  PCBWay's file, same source:
#:
#:     (rule "hole to hole clearance (different nets)"
#:     (constraint hole_to_hole (min 0.5mm))
#:     (condition "A.Net != B.Net"))
#:
#: This is the third rule that governs how close two vias may be, and it was
#: the one ``via_pitch_cells`` did not have a term for.  The note there already
#: records the same mistake happening once -- pad-to-pad was checked and
#: hole-to-copper was not, for 206 violations -- and this is that mistake one
#: rule further on: with a 0.20 mm drill it wants 0.70 mm centre to centre and
#: the router placed different-net vias 0.57 mm apart, for 199+ ``hole_to_hole``
#: findings and 14 ``holes_co_located``.  All of them at *warning* severity,
#: which is why ``drc(severity="error")`` never showed one.
#:
#: The same-net rule is looser -- ``(constraint hole_to_hole (min 0.254mm))``
#: for two vias of one net, 0.454 mm centre to centre -- and this comment used
#: to claim the grid honoured it "for free, because ``viak`` records which net
#: owns a keepout cell and a via of that net is allowed inside it".  That is
#: the opposite of honouring it: letting a net's own via sit anywhere inside
#: its own keepout waives the rule entirely, so two vias of one net could be
#: placed on *adjacent cells* -- 0.19 mm centre to centre, which is 0.01 mm of
#: overlap between two 0.20 mm drills.
#:
#: It rarely bit while the board had ~500 vias.  Turning the plane-via stage on
#: took it to 1599 and KiCad reported 14 ``hole_to_hole`` and one
#: ``holes_co_located``, every one of them via-to-via on a single net.  See
#: :data:`DEFAULT_SAME_NET_HOLE_MM`, which the grid now enforces.
DEFAULT_HOLE_TO_HOLE_MM = 0.50

#: PCBWay's ``via to via clearance (same nets)``, edge to edge.  Lives here
#: rather than in :mod:`bdgen.layout.planevia`, which had the only copy, so
#: the router and the plane-via stage cannot drift apart on it.
DEFAULT_SAME_NET_HOLE_MM = 0.254

#: Most critical first.  The ordering is the conventional one and the reasons
#: are all timing: a DDR4 clock/strobe pair sets the reference every data bit
#: is measured against, so it gets the board first; LVDS and SGMII are the
#: other impedance-controlled pairs; DDR4 data must match the strobe it travels
#: with; address-command is single-data-rate and has the most slack of the DDR
#: group.  ``power`` is last because a non-plane power net is a short local
#: feed that can take a detour without anyone noticing.
#: "ctrl" sits ahead of "default" for signals a design cannot tolerate
#: failing to route even though they carry no speed requirement of their
#: own -- JTAG is the case that added it. At the default rank, JTAG shared
#: the routing queue with ~150 ordinary nets and reached the boundary
#: connector after the area around it had already congested: two of five
#: JTAG lines failed with "no path ... after 2 window(s)", a search-order
#: failure rather than a geometry one. Reordering the five nets ahead of
#: that congestion is the fix; making vias cheaper or windows wider is not,
#: because neither changes when a net is attempted.
#: Four tiers for one JTAG TAP, above plain "ctrl". Giving TCK alone a tier
#: (`ctrl_clk`) fixed TCK specifically -- it had routed once, been evicted to
#: make room for TMS under "equal criticality counts as a victim", and lost
#: the fight for the same corridor on retry -- but left TMS/TDI/TDO/TRST_N at
#: one shared tier, still free to evict each other. An unrelated fix
#: elsewhere on the board (correcting a mislabelled net class) shifted the
#: routing order enough that TDI then failed the identical way TCK had.
#: Ranking protects against evicting a *specific* net; it does nothing about
#: which net ends up in that position, so one shared tier for four signals
#: is fragile against any change anywhere else on the board.
#:
#: The corridor was proven able to hold all five at once -- it did, the one
#: time this was checked right after the `ctrl_clk` fix -- so the fix is to
#: stop them contesting each other at all, not to find yet another one to
#: promote. Four of the five get their own tier; only `ctrl` (TRST_N) stays
#: shared, because it is the one TAP signal with a hardware fallback: a
#: 10 k pull-up to VDD_2V5 holds it inactive by default even with no drive
#: from the header, so it is the one signal this board can most defensibly
#: lose a corridor fight it cannot always win.
#:
#: Rip-up tuning was measured, not assumed, before this, and made things
#: worse (61.1% -> 58.0% board-wide, JTAG 4/5 -> 2/5): more rounds let an
#: eviction cascade run further rather than resolving it. Ranking fixes what
#: rip-up parameters cannot, because the failure is about who gets evicted,
#: not about how many chances a net gets to fight for the same slot.
CRITICALITY = ("ddr4_clk", "lvds", "sgmii", "ddr4_data", "ddr4_addr",
               "ctrl_clk", "ctrl_tms", "ctrl_tdi", "ctrl_tdo",
               "ctrl", "default", "power")

#: Net ids reserved for copper no route may claim.
NO_NET = -2          # a pad with no net, or contested copper
STITCH_NET = -3      # a return-path stitch via


# --------------------------------------------------------------------------
# Small numpy morphology
# --------------------------------------------------------------------------

def _shift(a: np.ndarray, k: int, axis: int) -> np.ndarray:
    """``a`` shifted by ``k`` along ``axis``, vacated cells False.

    False rather than edge-replicated on purpose: the array is a window on the
    board, and treating what lies outside the window as free would let the
    router place a via whose keepout hangs over copper it never looked at.
    """
    out = np.zeros_like(a)
    if k == 0:
        return a.copy()
    if axis == 0:
        if k > 0:
            out[k:, :] = a[:-k, :]
        else:
            out[:k, :] = a[-k:, :]
    else:
        if k > 0:
            out[:, k:] = a[:, :-k]
        else:
            out[:, :k] = a[:, -k:]
    return out


def _claim_keepout(view: np.ndarray, nid: int) -> None:
    """Add ``nid`` to a via-keepout window, demoting shared cells.

    ``viak`` holds one net id per cell and a cell holding a net's own id is
    passable to that net -- which is how a trace reaches its own via.  Writing
    only into free cells (``view[view == -1] = nid``) records the *first*
    claimant and silently drops every later one, so where two different nets'
    keepouts overlap the cell stayed marked with whichever via was placed
    first, and that net's traces were free to run through the other net's
    keepout.  Two vias may legally sit ``via_pitch_cells`` = 3 cells apart and
    the keepout radius is 2, so the overlap is not a corner case: it is the
    normal situation anywhere the board is dense.

    Measured, with the fanout stage adding 244 escape vias under the BGA: four
    DRC findings that had no other cause -- `DDR_A3` 0.0856 mm from `DDR_A2`'s
    via against a 0.09 mm rule, and `EXP_IOB7_N` 0.2358 mm from `EXP_IOB7_P`'s
    hole against PCBWay's 0.254 mm -- both pairs being adjacent balls whose
    keepouts overlap. A cell claimed by two nets belongs to neither, so it is
    demoted to ``NO_NET``.
    """
    shared = (view != -1) & (view != nid)
    if shared.any():
        view[shared] = NO_NET
    view[view == -1] = nid


def _dilate(a: np.ndarray, r: int) -> np.ndarray:
    """Chebyshev (square) dilation by radius ``r``, separably."""
    if r <= 0:
        return a.copy()
    out = a
    for axis in (0, 1):
        acc = out.copy()
        for k in range(1, r + 1):
            acc |= _shift(out, k, axis)
            acc |= _shift(out, -k, axis)
        out = acc
    return out


# --------------------------------------------------------------------------
# Terminals
# --------------------------------------------------------------------------

@dataclass
class Terminal:
    """One pad of one net, reduced to the grid cells it occupies."""
    ref: str
    pin: str
    cells: tuple = ()          # ((layer, gy, gx), ...)
    x: float = 0.0             # board mm, for reporting
    y: float = 0.0
    layers: tuple = ()

    @property
    def ok(self) -> bool:
        return bool(self.cells)


# --------------------------------------------------------------------------
# The grid
# --------------------------------------------------------------------------

class RouteGrid:
    """A uniform grid over ``board.usable``, one plane per signal layer.

    Cell pitch is ``trace + clearance``: the tightest centre-to-centre spacing
    two traces of the declared width may have.  That choice makes the grid
    *the* clearance model for trace-to-trace: two traces in adjacent cells sit
    exactly at the design rule, which is why a grid router is cheap.
    Everything with a size of its own (a pad, a via pad) has to be expanded to
    whole cells, and that expansion is where the model loses accuracy.

    Four occupancy arrays, because the obstacle classes differ in both layer
    extent and required clearance:

    ``blocked[layer]``
        Hard, net-agnostic keepout: the courtyard of a through-hole part, on
        every layer, because its barrels and the assembler's clearance both go
        through the board.  The part's *own* pads are carved back out again
        together with an escape corridor -- see :meth:`_fanout_corridors`.
    ``contest[layer]``
        Cells inside the clearance envelope of pads belonging to two different
        nets.  No trace may have such a cell, because a trace there would be
        inside one envelope or the other whichever net it belonged to.  Kept
        apart from ``blocked`` because it is a *clearance* obstacle, not a
        keepout, and a via pad is allowed nearer to it.
    ``occ[layer]``
        Net id of the copper on that layer -- pads expanded by
        ``clearance + trace/2``, and routed trace cells.  A cell holding the
        router's own net is passable, which is how a route reaches its pad.
    ``viak`` / ``vctr``
        Via keepout footprint and via centres.  Both are single arrays rather
        than per-layer, because every via here is a through via.

    **Two via clearance radii, and the distinction is load-bearing.**  ``occ``
    marks a pad expanded by ``clearance + trace/2`` -- the envelope a *trace*
    centreline must stay out of.  A *via pad* is wider than a trace, so it must
    stay further from the pad edge, but the envelope already includes half a
    trace, so the extra distance is only ``(via_pad - trace)/2`` -- one cell
    here, not two.  Against bare routed copper, which is marked with no
    expansion at all, the full ``trace/2 + clearance + via_pad/2`` applies --
    two cells.  Using one radius for both is what a first version did, and it
    forbade a via at every ball of the DDR4 FBGA-96: at 0.8 mm pitch with
    0.52 mm balls the neighbouring ball's *trace* envelope is 0.405 mm away,
    inside a 0.45 mm reach but well outside the 0.225 mm a via pad actually
    needs.  Every DDR net failed for a clearance that does not exist.
    """

    def __init__(self, ctx, layout, stack, *,
                 trace_mm: float = DEFAULT_TRACE_MM,
                 clearance_mm: float = DEFAULT_CLEARANCE_MM,
                 via_pad_mm: float = DEFAULT_VIA_PAD_MM,
                 via_drill_mm: float = DEFAULT_VIA_DRILL_MM,
                 hole_clearance_mm: float = DEFAULT_HOLE_CLEARANCE_MM,
                 hole_to_hole_mm: float = DEFAULT_HOLE_TO_HOLE_MM,
                 same_net_hole_mm: float = DEFAULT_SAME_NET_HOLE_MM,
                 pitch_mm: float = 0.0,
                 corridor_half_cells: int = -1):
        self.ctx = ctx
        self.layout = layout
        self.stack = stack
        self.trace_mm = trace_mm
        self.clearance_mm = clearance_mm
        self.via_pad_mm = via_pad_mm
        #: kept as attributes, not just as locals used to derive cell radii,
        #: because :mod:`bdgen.layout.fanout` has to apply the same three rules
        #: in millimetres rather than in cells.  A second copy of the drill and
        #: the fabricator's hole clearance in another module is exactly the
        #: "one fact in two places" drift D-027 was caused by.
        self.via_drill_mm = via_drill_mm
        self.hole_clearance_mm = hole_clearance_mm
        self.same_net_hole_mm = same_net_hole_mm
        #: half-width, in cells, of the corridor carved out of a through-hole
        #: part's courtyard.  Resolved after the pitch is known; see
        #: :meth:`_fanout_corridors`.
        self._corridor_half = corridor_half_cells
        #: The lattice pitch.  It defaults to ``trace + clearance``, which is
        #: the tightest legal spacing between two traces of ``trace_mm``, so
        #: adjacent cells are exactly a legal pair and every reservation is
        #: one cell.  That identity holds only for traces of ``trace_mm``:
        #: route a class wider than the grid was drawn for and its
        #: reservation rounds up to three cells, spending 0.57 mm to enforce a
        #: 0.24 mm rule (:meth:`half_span`).  ``pitch_mm`` breaks the identity
        #: on purpose -- a finer lattice quantises every class's reservation
        #: closer to what the rule actually asks, at a cost in cells that is
        #: quadratic in the board area.  Measured in D-056.
        self.pitch = pitch_mm if pitch_mm > 0 else (trace_mm + clearance_mm)

        u = layout.board.usable
        self.x0 = u.x0
        self.y0 = u.y0
        self.nx = max(1, int(math.floor(u.w / self.pitch)))
        self.ny = max(1, int(math.floor(u.h / self.pitch)))

        # signal layers, in stackup order, with their index in the full stack
        sig = [(i, l) for i, l in enumerate(stack.layers)
               if l.kind == "signal"]
        self.layer_index = [i for i, _ in sig]
        self.layer_name = [l.name for _, l in sig]
        self.nl = len(sig)

        # Alternate the preferred travel axis per signal layer: 0 horizontal,
        # 1 vertical.  This is the oldest routing convention there is and the
        # reason is purely geometric -- two nets crossing at right angles need
        # one via between them, two nets crossing at a shallow angle need a
        # detour on one of them.  It is expressed as a small extra cost per
        # off-axis step rather than a hard constraint, because a hard
        # constraint makes short local connections (a decoupling cap to its
        # pin) need a via they should not need.
        self.pref_axis = [k % 2 for k in range(self.nl)]

        # Keepout radii in cells, all from the real geometry.  The 1e-9 is not
        # decoration: (0.45 + 0.09) / 0.18 evaluates to 3.0000000000000004 in
        # binary floating point, and a bare ceil turns an exact three-cell rule
        # into a four-cell one -- the difference between allowing and
        # forbidding vias on neighbouring BGA balls.
        def cells(mm):
            return int(math.ceil(mm / self.pitch - 1e-9))

        self.pad_grow = clearance_mm + 0.5 * trace_mm
        #: via pad against bare routed copper or a hard keepout
        #: Cells around a via centre a *trace centreline* may not use.  A
        #: dilation by ``r`` blocks Chebyshev distance <= r and permits r+1,
        #: so the rule is ``(r + 1) * pitch >= requirement`` and
        #: ``r = ceil(req / pitch) - 1`` -- not ``ceil(req / pitch)``, which
        #: is one cell (0.12 mm) too many and was what this computed.  The
        #: requirement is the larger of the copper rule (pad/2 + clearance)
        #: and the fabricator's hole-to-copper rule (drill/2 + hole
        #: clearance), plus half the grid's trace.  Under PCBWay's 0.254 mm
        #: hole rule that is 0.404 mm -> r = 3, the value the old formula
        #: reached by accident from the copper rule alone; under a 0.20 mm
        #: hole rule it is 0.35 mm -> r = 2, and a 0.8 mm ball field becomes
        #: threadable on this lattice (D-083).
        self.via_req_mm = via_keepout_mm(via_pad_mm, via_drill_mm,
                                         clearance_mm, trace_mm,
                                         hole_clearance_mm)
        self.via_radius = via_radius_cells(self.via_req_mm, self.pitch)
        #: via pad against a pad envelope, which already contains trace/2.
        #: Same omission as `via_pitch_cells` had, in the other direction: this
        #: measured only copper-to-copper. A via's *hole* must also clear a
        #: pad's copper by `hole_clearance`, and against a 0.42 mm pad that is
        #: the binding rule -- 0.354 mm from the pad edge versus 0.300 mm for
        #: copper. The envelope already supplies `clearance + trace/2`, so the
        #: extra reach is the difference, which is one more cell.
        self.pad_radius = cells(max(
            0.5 * (via_pad_mm - trace_mm),
            0.5 * via_drill_mm + hole_clearance_mm - self.pad_grow))
        #: via centre to via centre.  Two rules apply and the copper one is
        #: not always the binding one: pad-to-pad wants `via_pad + clearance`
        #: (0.54 mm here), while the fabricator's hole-to-copper rule wants
        #: `via_pad/2 + drill/2 + hole_clearance` (0.579 mm against PCBWay's
        #: 0.254 mm).  Only the first was checked, so different-net vias were
        #: placed 0.54 mm apart and left 0.215 mm of hole-to-copper -- 206 DRC
        #: violations, every one of them 39 um short of a rule the router had
        #: no term for.
        #: The third term is the different-net hole-to-hole rule, added after
        #: `bdgen verify` surfaced 199+ `hole_to_hole` and 14
        #: `holes_co_located` sitting at warning severity where the
        #: error-severity DRC this project quoted could not see them. See
        #: DEFAULT_HOLE_TO_HOLE_MM.
        self.via_pitch_cells = cells(max(
            via_pad_mm + clearance_mm,
            0.5 * via_pad_mm + 0.5 * via_drill_mm + hole_clearance_mm,
            via_drill_mm + hole_to_hole_mm))
        #: via centre to via centre for two vias of the **same** net.  The
        #: only rule that still applies between them is the fabricator's
        #: drill-to-drill spacing -- there is no electrical objection to two
        #: vias of one net being close, and a plane stitch wants them close --
        #: but it does apply, and until this existed nothing enforced it.
        self.same_net_pitch_cells = cells(via_drill_mm + same_net_hole_mm)
        #: how far outside a window the via masks reach
        self.via_margin = max(self.via_radius, self.pad_radius,
                              self.via_pitch_cells - 1,
                              self.same_net_pitch_cells - 1) + 1

        shape = (self.nl, self.ny, self.nx)
        self.blocked = np.zeros(shape, dtype=bool)
        self.contest = np.zeros(shape, dtype=bool)
        self.occ = np.full(shape, -1, dtype=np.int32)
        # Per LAYER now.  It was a single (ny, nx) array "because every via
        # here is a through via", and that assumption is what D-078 found
        # sealing the BGAs: a through via's keepout on every layer.  A blind
        # via reserves only the layers it spans, so a top-side escape leaves
        # L8 and L10 open underneath it.  See ``via_types``.
        self.viak = np.full((self.nl, self.ny, self.nx), -1, dtype=np.int32)
        #: declared via technologies as (lo, hi) signal-layer index spans,
        #: smallest span first.  Through only unless :func:`route` is told
        #: otherwise; the stackup is where a board says it has blind vias.
        self.via_types = [(0, self.nl - 1)]
        self.vctr = np.full((self.ny, self.nx), -1, dtype=np.int32)

        # net ids over *every* net in the design, not just the routable ones:
        # a GND pad is copper that has to be avoided even though the router
        # will never touch that net.
        self.net_id = {n: i for i, n in enumerate(sorted(ctx.design.nets))}
        self.id_net = {i: n for n, i in self.net_id.items()}
        self.pad_net = self._pad_net_map(ctx)

        self.notes: list = []
        self._mark_obstacles()
        #: occupancy as it stands with pads only -- what rip-up restores to
        self.base_occ = self.occ.copy()
        self.claims: dict = {}      # net name -> (cells, via centres)
        self.via_list: list = []    # (gy, gx, net id, lo, hi, keepout r)
        #: (ref, pin) -> (cells, replace).  A pad with an entry here has had
        #: its escape built already by :mod:`bdgen.layout.fanout`, off-grid, and
        #: these are the cells the router may enter it at instead of -- or as
        #: well as -- the pad's own.  Empty unless a fanout stage ran, so a
        #: router with no fanout behaves exactly as it did before this existed.
        self.escape: dict = {}
        #: (ny, nx) bool -- cells inside a fine-pitch ball field, where a wide
        #: net necks down to ``neck_span`` cells either side of its centreline.
        #: Empty until :func:`route` builds it; an all-False mask changes
        #: nothing.  See D-079.
        self.neck = np.zeros((self.ny, self.nx), dtype=bool)
        #: the reservation a necked trace uses; the emitted width is
        #: ``neck_mm``.  Both are the grid's own trace width -- the narrowest
        #: the fabricator allows -- because the point of a neck is to be as
        #: thin as is legal for as short a run as possible.
        self.neck_mm = trace_mm
        self.neck_span = self.half_span(trace_mm)
        #: (ny, nx) net id of the fine-pitch perimeter pad whose outward
        #: escape lane covers this cell, or -1.  Consulted by via_window only:
        #: another net may not put a VIA here while the lane's net is
        #: unrouted.  Built by :func:`route` when ``reserve_lanes`` is on;
        #: released per net at commit and wholesale before the plane-via
        #: stage.  See D-082.
        self.lane = np.full((self.ny, self.nx), -1, dtype=np.int32)
        #: cells whose occupancy a rip-up must not undo.  Fanout copper is not
        #: the router's to give back: it was emitted, not routed.
        self.locked: set = set()

    # -- coordinates ------------------------------------------------------
    def cell_of(self, x: float, y: float) -> tuple:
        """Nearest cell to a board point, clamped into the grid."""
        ix = int(math.floor((x - self.x0) / self.pitch))
        iy = int(math.floor((y - self.y0) / self.pitch))
        return (min(max(iy, 0), self.ny - 1), min(max(ix, 0), self.nx - 1))

    def xy_of(self, gy: int, gx: int) -> tuple:
        return (self.x0 + (gx + 0.5) * self.pitch,
                self.y0 + (gy + 0.5) * self.pitch)

    def _span(self, lo: float, hi: float, origin: float, n: int) -> tuple:
        """Cell index range whose *centres* fall in ``[lo, hi]``."""
        a = int(math.ceil((lo - origin) / self.pitch - 0.5))
        b = int(math.floor((hi - origin) / self.pitch - 0.5))
        return max(a, 0), min(b, n - 1)

    # -- construction -----------------------------------------------------
    def _pad_net_map(self, ctx) -> dict:
        out = {}
        for name, net in ctx.design.nets.items():
            nid = self.net_id[name]
            for c in net.connections:
                out[(c.ref, c.pin)] = nid
        return out

    def _layers_for(self, pad, side: str) -> tuple:
        if pad.through:
            return tuple(range(self.nl))
        # A non-through pad's *own* declared layer says which face it solders
        # to, and a flipped footprint mirrors that face -- the same mirroring
        # `geo.transform` already applies to the pad's position two lines
        # above every call site.  Using only the footprint's overall side and
        # ignoring the pad's own layer was wrong for any part with real
        # copper on *both* faces without a drilled hole: an edge-launch SMA's
        # back-side ground tab, a card-edge finger.  Every one of those pads
        # was folded onto whichever single layer the footprint's placement
        # side implied, so the true back-side copper was never marked in the
        # grid at all -- not merely under-cleared, absent. The router then
        # routed straight through metal it did not know was there, which is
        # what produced every shorting_items, hole_clearance and
        # solder_mask_bridge violation clustered on J2/J3/J4/J7's back ground
        # pad and none anywhere else on the board.
        pl = getattr(pad, "layers", ()) or ()
        # ``local_back`` is the pad's own face in the footprint's *authored*
        # frame, before any placement flip.  A footprint with no B.Cu pad at
        # all -- everything but the SMA connector and the card-edge fingers --
        # is always authored front, so "no opinion" and "declared F.Cu" are
        # the same case.
        local_back = "B.Cu" in pl and "F.Cu" not in pl
        # Flipping the instance mirrors every one of its pads, local or not --
        # exactly the same mirror `geo.transform` applies to the pad's
        # position at every call site above.  XOR is what makes this match
        # the pre-existing single-layer rule exactly when `local_back` is
        # always False: that rule was `side == BOTTOM`, which is `False xor
        # (side == BOTTOM)`.
        back = local_back != (side == BOTTOM)
        return (self.nl - 1,) if back else (0,)

    def _mark_obstacles(self) -> None:
        """Pads, then through-hole courtyards, then fanout corridors.

        The order is forced.  Pads have to be marked before courtyards so that
        contests between pad envelopes are seen; courtyards have to be blocked
        before the corridors are carved, because a corridor is defined as the
        way *out* of a courtyard.
        """
        st = PlacementState(self.ctx, self.layout)
        th = []
        self.pad_cells = {}

        # -- pads ---------------------------------------------------------
        # Every pad of every part, not just the netted ones: an unconnected
        # mechanical pad is still copper.  ``geo.transform`` is called directly
        # so that there is one rotation implementation in the codebase -- see
        # its docstring on why a second one is a trap.
        contested = 0
        npads = 0
        for ref, p in sorted(self.layout.placements.items()):
            g = self.ctx.geom.get(ref)
            if g is None:
                continue
            for pad in g.pads:
                if not pad.electrical and pad.drill <= 0.0:
                    continue
                npads += 1
                px, py = geo.transform(pad.x, pad.y, p.x, p.y, p.rotation,
                                       p.flipped)
                nid = self.pad_net.get((ref, pad.number), NO_NET)
                # A rotated footprint swaps a pad's width and height -- and so
                # does a pad rotated *within* its own footprint, which nothing
                # here checked before. An edge-launch SMA's 1.27 x 3.2 mm
                # signal pad is authored rotated 90 degrees in its own frame;
                # reading only the instance's rotation treated it as
                # 3.2 x 1.27, an obstacle box narrower than the real copper
                # along its long axis. That is what let a track from a
                # different net cross directly over the pad: the blocked
                # region the router checked was not the shape of the copper
                # that was actually there.
                total_rot = (pad.rotation + p.rotation) % 360.0
                w, h = pad.w, pad.h
                if int(round(total_rot / 90.0)) % 2:
                    w, h = h, w
                # A pad may declare its own keepout, and three on this board
                # do: a fiducial carries `(clearance 0.6)` and a
                # `(solder_mask_margin 0.5)` that opens a 2 mm window in the
                # mask around a 1 mm dot.  Growing every pad by the one global
                # `pad_grow` ignored both, so the router put tracks 0.25 mm
                # from a pad that had asked for 0.6 -- and inside a mask
                # opening, which is a `solder_mask_bridge` no copper rule
                # catches.  `Pad.keepout` is 0.0 for every ordinary pad, so
                # this changes nothing anywhere else.
                grow = max(self.pad_grow, pad.keepout + 0.5 * self.trace_mm)
                hw = 0.5 * max(w, pad.drill) + grow
                hh = 0.5 * max(h, pad.drill) + grow
                xa, xb = self._span(px - hw, px + hw, self.x0, self.nx)
                ya, yb = self._span(py - hh, py + hh, self.y0, self.ny)
                if xa > xb or ya > yb:
                    continue
                for L in self._layers_for(pad, p.side):
                    view = self.occ[L, ya:yb + 1, xa:xb + 1]
                    clash = (view != -1) & (view != nid)
                    if clash.any():
                        # Two nets' pads want the same cell.  Neither may have
                        # it: at this grid pitch the cell is inside both
                        # clearance envelopes, so a trace there would violate
                        # one of them whichever net it belonged to.
                        contested += int(clash.sum())
                        self.contest[L, ya:yb + 1, xa:xb + 1] |= clash
                    view[view == -1] = nid
                    if not g.smd_only:
                        self.pad_cells.setdefault(ref, []).append(
                            (L, ya, xa, yb, xb, nid))

        # -- through-hole courtyards --------------------------------------
        # A through-hole part's courtyard blocks every layer: the barrels go
        # through the board and the assembler's clearance goes with them.  An
        # SMD part's courtyard blocks nothing -- routing under a chip resistor
        # on an inner layer is normal and routing between its pads on the top
        # layer is what the pad expansion above already governs.
        x0, y0, x1, y1 = st.courtyard_boxes()
        nth = 0
        for i, ref in enumerate(st.refs):
            g = self.ctx.geom.get(ref)
            if g is None or g.smd_only:
                continue
            nth += 1
            xa, xb = self._span(x0[i], x1[i], self.x0, self.nx)
            ya, yb = self._span(y0[i], y1[i], self.y0, self.ny)
            if xa > xb or ya > yb:
                continue
            self.blocked[:, ya:yb + 1, xa:xb + 1] = True
            th.append((ref, ya, xa, yb, xb))

        carved = self._fanout_corridors(th)

        free = int((~self.blocked & ~self.contest & (self.occ == -1)).sum())
        total = self.nl * self.ny * self.nx
        self.notes.append(
            "grid: %d x %d cells at %.3f mm pitch on %d signal layers "
            "(%s); %.1f%% of cells free after %d pads and %d through-hole "
            "courtyards; %d cells contested by pads of different nets; %d "
            "fanout corridor(s) carved out of through-hole courtyards"
            % (self.nx, self.ny, self.pitch, self.nl,
               ", ".join(n.strip() for n in self.layer_name),
               100.0 * free / max(total, 1), npads, nth, contested, carved))
        self.notes.append(
            "clearance model: trace %.3f mm / clearance %.3f mm / via pad "
            "%.3f mm -> pad growth %.3f mm, via keepout %d cells, minimum "
            "via-to-via %d cells (%.3f mm)"
            % (self.trace_mm, self.clearance_mm, self.via_pad_mm,
               self.pad_grow, self.via_radius, self.via_pitch_cells,
               self.via_pitch_cells * self.pitch))

    def _fanout_corridors(self, th: list) -> int:
        """Re-open a path to each through-hole part's own pads.

        A through-hole courtyard blocked on every layer traps the part's own
        pads inside it, and a pad nothing can reach is a net nothing can route.
        On this board that alone failed both SMA connectors' centre pins.

        The courtyard is a *component* keepout, not a copper one, and in
        practice a trace does enter it -- that is what a fanout is.  So the
        part's own pad envelopes are cleared, and from each one a one-cell
        corridor is opened straight out to just past the courtyard edge, in the
        first of the four axis directions that is clear of other nets' copper.
        The corridor is a real routing resource on the real board, and it has
        to be as wide as the trace that will use it.  It used to be exactly one
        cell, on the grounds that "that is all the model can express" -- which
        was true while a cell *was* a trace, because the pitch was
        ``trace + clearance`` and a trace claimed one cell.  Once the lattice
        was decoupled from the trace width (D-057) that stopped holding: at
        0.1178 mm even a 0.10 mm trace reserves three cells, so **every
        one-cell corridor became impassable** and every through-hole part's
        pins went with it.  The symptom was all five JTAG nets failing at the
        same header, J11 pins 2/4/6/8/10, with "no path" -- on pads that an
        empty-grid reachability check said were reachable, because that check
        walks single cells and a trace does not.

        ``corridor_half_cells`` is therefore the reservation of the widest
        class that may use a corridor, passed in by :func:`route`.  Defaults
        to the grid's own trace width when nothing says otherwise.
        """
        half = self._corridor_half
        if half < 0:
            half = self.half_span(self.trace_mm)
        carved = 0
        for ref, cya, cxa, cyb, cxb in th:
            for L, ya, xa, yb, xb, nid in self.pad_cells.get(ref, ()):
                self.blocked[L, ya:yb + 1, xa:xb + 1] = False
                my = (ya + yb) // 2
                mx = (xa + xb) // 2
                for dy, dx in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                    if dx:
                        line = (range(xa - 1, max(cxa - 2, -1), -1)
                                if dx < 0
                                else range(xb + 1, min(cxb + 2, self.nx)))
                        cs = [(y, k) for k in line
                              for y in range(my - half, my + half + 1)
                              if 0 <= y < self.ny]
                    else:
                        line = (range(ya - 1, max(cya - 2, -1), -1)
                                if dy < 0
                                else range(yb + 1, min(cyb + 2, self.ny)))
                        cs = [(k, x) for k in line
                              for x in range(mx - half, mx + half + 1)
                              if 0 <= x < self.nx]
                    if not cs:
                        continue
                    # The whole width has to be clear, not just the centre:
                    # carving a corridor over another net's copper would hand
                    # the router a path that is not there.
                    if any(self.contest[L, cy, cx]
                           or self.occ[L, cy, cx] not in (-1, nid)
                           for cy, cx in cs):
                        continue
                    for cy, cx in cs:
                        self.blocked[L, cy, cx] = False
                    carved += 1
                    break
        return carved

    # -- via legality -----------------------------------------------------
    def via_window(self, nid: int, box: tuple,
                   in_pad: bool = False, lo: int = 0,
                   hi: int = None) -> np.ndarray:
        """Where a through via for ``nid`` may be centred, over a cell box.

        A through via has to land legally on *every* layer, so the masks are
        OR-ed across layers before being dilated.  Three dilations with three
        radii, for the three things a via pad has to clear: pad envelopes
        (``pad_radius``, because the envelope already carries half a trace),
        bare routed copper and hard keepouts (``via_radius``), and other vias'
        centres (``via_pitch_cells``, pad to pad).

        The outer ``via_margin`` cells of the returned window are cleared
        unconditionally: a dilation cannot see copper outside the window it was
        given, so near the edge the answer would be optimistic, and an
        optimistic via is a design-rule violation nobody goes looking for.
        """
        ya, xa, yb, xb = box
        if hi is None:
            hi = self.nl - 1
        sl = slice(lo, hi + 1)
        # Only the layers the via spans have to be legal.  For a through via
        # that is every layer, which is what this always tested; for a blind
        # via it is the top two, and the inner layers under it stay free.
        occ = self.occ[sl, ya:yb + 1, xa:xb + 1]
        base = self.base_occ[sl, ya:yb + 1, xa:xb + 1]
        blk = self.blocked[sl, ya:yb + 1, xa:xb + 1]
        con = self.contest[sl, ya:yb + 1, xa:xb + 1]
        mine = (occ == -1) | (occ == nid)
        ok = (~blk & ~con & mine).all(axis=0)
        pads = ((base != -1) & (base != nid)) | con
        routed = (occ != -1) & (occ != nid) & (base == -1)
        # `in_pad` is the fanout stage's one exemption: an escape via sits
        # inside the ball it escapes, ringed by other nets' balls at 0.8 mm,
        # so the pad-envelope dilation below would forbid every escape there
        # is -- measured: it took `ddr4_data` from 5/18 to 1/18 with the stage
        # nominally on. The board declares via-in-pad plating (D-024), and at
        # 0.8 mm pitch the geometry clears on its own (hole to neighbouring
        # ball copper 0.50 mm against 0.25; pad to pad 0.39 against 0.09).
        # Every *other* rule still applies below, and they are the ones the
        # stage was missing: another net's via within six cells, its own
        # net's via within four, and routed copper under its pad.
        if not in_pad:
            ok &= ~_dilate(pads.any(axis=0), self.pad_radius)
        # Routed copper is a *reservation*, centreline +- the net's half-span,
        # and the dilation here is `via_radius`, not one cell less.  That was
        # tried (D-083): the reservation holds ``w/2 + clearance/2`` rounded
        # *up* to a half-cell, so the via still needs ``pad/2 + clearance/2``
        # = 0.255 mm = ceil(0.255/pitch - 0.5) = 2 cells beyond it, which is
        # `via_radius` at this pitch under either hole rule.  One cell less
        # put 359 vias 0.053-0.071 mm from 0.14-0.18 mm traces.
        ok &= ~_dilate(routed.any(axis=0) | blk.any(axis=0), self.via_radius)
        near = self.vctr[ya:yb + 1, xa:xb + 1]
        ok &= ~_dilate((near != -1) & (near != nid),
                       self.via_pitch_cells - 1)
        # Reserved escape lanes of still-unrouted fine-pitch perimeter pads:
        # no other net's via may stand in one.  Not dilated -- the lane is
        # already the exact set of cells the pad's trace needs, and a via
        # centred just outside it puts its keepout inside it, which is the
        # next check's job (own vias are exempt by nid either way).
        lane = self.lane[ya:yb + 1, xa:xb + 1]
        ok &= ~_dilate((lane != -1) & (lane != nid), self.via_radius)
        # ...and this net's *own* vias, which used to be exempt entirely.
        # A via of net N was allowed anywhere inside N's keepout, so two of
        # them could share a cell.  Electrically that is fine; the drill is
        # not, and the fabricator does not care whose net it is.
        ok &= ~_dilate(near == nid, self.same_net_pitch_cells - 1)
        m = self.via_margin
        if m:
            ok[:m, :] = False
            ok[-m:, :] = False
            ok[:, :m] = False
            ok[:, -m:] = False
        return ok

    def via_type_for(self, la: int, lb: int) -> tuple:
        """Smallest declared via span covering a change between two layers."""
        lo, hi = (la, lb) if la <= lb else (lb, la)
        for tlo, thi in self.via_types:
            if tlo <= lo and hi <= thi:
                return (tlo, thi)
        return (0, self.nl - 1)

    def via_legal(self, gy: int, gx: int, nid: int,
                  in_pad: bool = False, lo: int = 0, hi: int = None) -> bool:
        """Whether a through via centred at one cell clears everything.

        ``in_pad`` waives only the pad-envelope clearance -- see
        :meth:`via_window`. It is for a via *inside its own pad* and nothing
        else; a via that merely happens to be near a pad gets the full test.
        """
        m = self.via_margin + 1
        ya, xa = gy - m, gx - m
        yb, xb = gy + m, gx + m
        if ya < 0 or xa < 0 or yb >= self.ny or xb >= self.nx:
            return False
        return bool(self.via_window(nid, (ya, xa, yb, xb),
                                    in_pad=in_pad, lo=lo, hi=hi)[m, m])

    # -- terminals --------------------------------------------------------
    def terminal(self, net_name: str, pad) -> Terminal:
        """Grid cells a net's pad can be entered at.

        The *ungrown* pad box, so a route has to actually land on copper.  When
        the pad is smaller than a cell -- a 0.4 mm BGA ball against a 0.18 mm
        pitch is only just larger -- no cell centre may fall inside it, and the
        nearest single cell is used instead.  That cell is inside the grown
        envelope and therefore already carries this net's id, so it is
        reachable; it is up to a hundred micrometres off the true ball centre,
        which is below the resolution of everything else here.
        """
        p = self.layout.placements.get(pad.ref)
        if p is None:
            return Terminal(pad.ref, pad.pin)
        px, py = self.ctx.pad_xy(p, pad)
        w, h = pad.pad_w, pad.pad_h
        total_rot = (getattr(pad, "rotation", 0.0) + p.rotation) % 360.0
        if int(round(total_rot / 90.0)) % 2:
            w, h = h, w
        xa, xb = self._span(px - 0.5 * w, px + 0.5 * w, self.x0, self.nx)
        ya, yb = self._span(py - 0.5 * h, py + 0.5 * h, self.y0, self.ny)
        if xa > xb or ya > yb:
            gy, gx = self.cell_of(px, py)
            xa = xb = gx
            ya = yb = gy
        nid = self.net_id.get(net_name, NO_NET)
        layers = self._layers_for(pad, p.side)
        # A pad's bounding box is not its copper.  A route that ends in the
        # corner of a roundrect land, or on the corner of a circular BGA ball,
        # stops just off the copper -- and the only symptom is one
        # `track_dangling` on a net the router reports as routed. Found on
        # VDD_N3V3_EXP_MID, whose second branch was seeded from a cell 0.02 mm
        # inside a 1206 pad's box and outside its rounded corner.
        on_pad = self._pad_shape_test(pad, px, py, w, h)
        cells = []
        for L in layers:
            for gy in range(ya, yb + 1):
                for gx in range(xa, xb + 1):
                    if self.blocked[L, gy, gx] or self.contest[L, gy, gx]:
                        continue
                    if self.occ[L, gy, gx] not in (-1, nid):
                        continue
                    cx, cy = self.xy_of(gy, gx)
                    if not on_pad(cx, cy):
                        continue
                    cells.append((L, gy, gx))
        if not cells:
            # Every cell centre fell outside the land -- a pad smaller than a
            # cell, which the box path above already had a fallback for.  Use
            # the nearest cell rather than declaring the pad unreachable: it
            # is inside the grown envelope and so carries this net's id.
            gy, gx = self.cell_of(px, py)
            for L in layers:
                if (not self.blocked[L, gy, gx]
                        and not self.contest[L, gy, gx]
                        and self.occ[L, gy, gx] in (-1, nid)):
                    cells.append((L, gy, gx))
        esc = self.escape.get((pad.ref, pad.pin))
        if esc:
            # The escape via is physically joined to this pad by copper the
            # fanout stage already emitted, so its cells are this terminal --
            # not a second terminal the router has to reach.  Offering them
            # *instead of* the pad's own cells is what stops the router
            # spending an attempt on the top-layer escape that does not exist
            # at this grid pitch; offering them as well is the A/B.
            cells = list(esc[0]) + ([] if esc[1] else cells)
        return Terminal(pad.ref, pad.pin, tuple(cells), px, py, layers)

    # -- occupancy updates ------------------------------------------------
    def lock_cell(self, gy: int, gx: int, layers=None) -> None:
        """Pin a cell's occupancy against rip-up.

        Used only by the fanout stage.  Without it a net whose route happens to
        run over its own escape via would, on being ripped up, hand that cell
        back to ``base_occ`` -- releasing copper that physically exists on the
        board to some other net.
        """
        for L in (range(self.nl) if layers is None else layers):
            self.locked.add((L, gy, gx))

    @staticmethod
    def _pad_shape_test(pad, px: float, py: float, w: float, h: float):
        """Predicate: is a point on this pad's copper, not just in its box?

        ``w``/``h`` arrive already swapped for rotation.  Shapes not listed
        keep the box, which is what they were before this existed.
        """
        shape = (getattr(pad, "shape", "rect") or "rect").lower()
        hw, hh = 0.5 * w, 0.5 * h
        if shape in ("circle", "oval", "ellipse"):
            def test(x, y):
                dx = (x - px) / hw if hw > 0 else 0.0
                dy = (y - py) / hh if hh > 0 else 0.0
                return dx * dx + dy * dy <= 1.0
            return test
        if shape == "roundrect":
            # KiCad's default `roundrect_rratio` is 0.25 of the shorter side.
            # The ratio is not carried on PadRef, so the default is assumed --
            # and assumed in the safe direction: a larger radius excludes more
            # corner cells, never fewer.
            r = 0.25 * min(w, h)

            def test(x, y):
                dx = abs(x - px) - (hw - r)
                dy = abs(y - py) - (hh - r)
                if dx <= 0 or dy <= 0:
                    return abs(x - px) <= hw and abs(y - py) <= hh
                return dx * dx + dy * dy <= r * r
            return test

        def test(x, y):
            return abs(x - px) <= hw and abs(y - py) <= hh
        return test

    def half_span_obstacle(self, width_mm: float) -> int:
        """Extra cells a trace of this width keeps from pads and vias.

        Pad envelopes and via keepouts are built with ``clearance + trace/2``
        already inside them (:attr:`pad_grow`, :attr:`via_radius`), so a
        trace at the grid's own width needs nothing more than the envelope --
        the free cell beside it is legal by construction.  Only the width
        *beyond* the grid's trace has to be added.  Eroding by
        :meth:`half_span` here instead, as the router did, charged the
        clearance and half a trace twice against every pad and via: a 0.10
        mm trace kept 0.47 mm from a via centre where 0.35-0.40 is the rule,
        and 0.35 mm from a ball's copper where 0.09 is (D-083).
        """
        extra = 0.5 * (width_mm - self.trace_mm)
        if extra <= 1e-9:
            return 0
        return int(math.ceil(extra / self.pitch - 1e-9))

    def half_span(self, width_mm: float) -> int:
        """Cells either side of the centreline a trace of this width claims.

        Two traces separated by ``(r1 + r2 + 1)`` cells are
        ``(r1 + r2 + 1) * pitch`` apart centre to centre, and the design rule
        asks for ``(w1 + w2)/2 + clearance``. Taking
        ``r = ceil((w/2 + clearance/2)/pitch - 0.5)`` satisfies that for any
        pair, because the two halves sum to exactly the requirement.

        At the shipped 0.19 mm pitch every impedance width rounds to r = 1 --
        three cells against the one a 0.10 mm trace takes -- and the spacing
        that buys is 0.57 mm where 0.24 to 0.43 would do. That waste is the
        grid's coarseness, not the rule's: the pitch is `trace + clearance`
        for a 0.10 mm trace, so it cannot express anything finer.
        """
        # No special case for ``width_mm <= trace_mm``.  There used to be one
        # returning 0, and it was right only while ``pitch == trace +
        # clearance``: then two adjacent cells are exactly a legal pair for a
        # ``trace_mm`` trace.  Override the pitch and that stops being true --
        # at 0.1178 mm two 0.10 mm traces in neighbouring cells leave 0.0178
        # mm where the rule asks 0.09, which is what the `power` class hit.
        # The formula below already yields 0 at the default pitch, so the
        # shortcut bought nothing and cost correctness everywhere else.
        r = width_mm / 2.0 + self.clearance_mm / 2.0
        return max(0, int(math.ceil(r / self.pitch - 0.5 - 1e-9)))

    def release_lanes(self, nid: int = None) -> int:
        """Free escape lanes -- one net's on commit, or every lane."""
        if nid is None:
            n = int((self.lane != -1).sum())
            self.lane[:] = -1
            return n
        m = self.lane == nid
        n = int(m.sum())
        self.lane[m] = -1
        return n

    def commit(self, net_name: str, cells, vias, span: int = 0) -> None:
        """Claim trace cells and via sites for ``net_name``."""
        nid = self.net_id.get(net_name, NO_NET)
        # The net is routed; its escape lane has done its job.  Its own trace
        # now occupies the cells it needs and the rest go back to the pool.
        self.release_lanes(nid)
        claimed = self.claims.setdefault(net_name, ([], []))
        for L, gy, gx in cells:
            self.occ[L, gy, gx] = nid
            claimed[0].append((L, gy, gx))
            # A wide trace owns the cells beside its centreline too, or the
            # next net routes into copper this one occupies.  Inside a ball
            # field the trace is necked, so it owns only the neck's span.
            sp = span
            if span > 0 and self.neck[gy, gx] and self.neck_span < span:
                sp = self.neck_span
            for dy in range(-sp, sp + 1):
                for dx in range(-sp, sp + 1):
                    if dy == 0 and dx == 0:
                        continue
                    y, x = gy + dy, gx + dx
                    if 0 <= y < self.ny and 0 <= x < self.nx:
                        if self.occ[L, y, x] == -1:
                            self.occ[L, y, x] = nid
                            claimed[0].append((L, y, x))
        for v in vias:
            if len(v) == 2:
                gy, gx = v
                self.place_via_copper(gy, gx, nid, claimed)
            else:
                gy, gx, vlo, vhi = v
                self.place_via_copper(gy, gx, nid, claimed, lo=vlo, hi=vhi)

    def place_via_copper(self, gy: int, gx: int, nid: int,
                         claimed=None, lo: int = 0, hi: int = None,
                         extra: int = 0) -> None:
        """Mark one via: its cell and keepout on the layers it spans.

        ``extra`` grows the keepout by that many cells -- for a via that is
        emitted *off* the lattice (a dogbone at the exact diagonal between
        four balls), whose true centre is up to half a cell from this one.
        """
        if hi is None:
            hi = self.nl - 1
        for L in range(lo, hi + 1):
            self.occ[L, gy, gx] = nid
            if claimed is not None:
                claimed[0].append((L, gy, gx))
        r = self.via_radius + extra
        ya, yb = max(gy - r, 0), min(gy + r, self.ny - 1)
        xa, xb = max(gx - r, 0), min(gx + r, self.nx - 1)
        for L in range(lo, hi + 1):
            _claim_keepout(self.viak[L, ya:yb + 1, xa:xb + 1], nid)
        self.vctr[gy, gx] = nid
        self.via_list.append((gy, gx, nid, lo, hi, r))
        if claimed is not None:
            claimed[1].append((gy, gx))

    def rip_up(self, net_name: str) -> int:
        """Release everything ``net_name`` claimed.  Returns cells freed.

        The via keepout cannot simply be cleared cell by cell: keepouts of
        different nets overlap where two vias sit three cells apart, and
        ``viak`` only records the first claimant.  So the affected region is
        cleared and rebuilt from the vias that remain, which is exact and costs
        one small window of work.
        """
        claim = self.claims.pop(net_name, None)
        if claim is None:
            return 0
        cells, vias = claim
        for L, gy, gx in cells:
            if (L, gy, gx) in self.locked:
                continue
            self.occ[L, gy, gx] = self.base_occ[L, gy, gx]
        if vias:
            # the widest keepout any via may hold: an off-lattice via's is
            # one cell larger than the grid's own (`place_via_copper(extra=1)`)
            r = self.via_radius + 1
            gone = set(vias)
            self.via_list = [v for v in self.via_list
                             if (v[0], v[1]) not in gone]
            for gy, gx in vias:
                self.vctr[gy, gx] = -1
            ys = [v[0] for v in vias]
            xs = [v[1] for v in vias]
            ya = max(min(ys) - r, 0)
            yb = min(max(ys) + r, self.ny - 1)
            xa = max(min(xs) - r, 0)
            xb = min(max(xs) + r, self.nx - 1)
            self.viak[:, ya:yb + 1, xa:xb + 1] = -1
            for vy, vx, vid, vlo, vhi, vr in self.via_list:
                if not (ya - r <= vy <= yb + r and xa - r <= vx <= xb + r):
                    continue
                py0, py1 = max(vy - vr, ya), min(vy + vr, yb)
                px0, px1 = max(vx - vr, xa), min(vx + vr, xb)
                if py0 > py1 or px0 > px1:
                    continue
                for L in range(vlo, vhi + 1):
                    _claim_keepout(self.viak[L, py0:py1 + 1, px0:px1 + 1],
                                   vid)
        return len(cells)

    def occupants(self, box: tuple) -> set:
        """Net ids with copper in a cell box ``(ya, xa, yb, xb)``."""
        ya, xa, yb, xb = box
        sub = self.occ[:, ya:yb + 1, xa:xb + 1]
        ids = np.unique(sub)
        return {int(i) for i in ids if i >= 0}


# --------------------------------------------------------------------------
# A* over one window
# --------------------------------------------------------------------------

@dataclass
class RouteCost:
    """Step costs, in units of one straight grid step.

    ``via`` at 12 is the parameter that matters.  It is a *routing* cost, not a
    physical one: 12 cells is 2.2 mm, so the router will happily detour two
    millimetres to stay on a layer.  Lower it and the board fills with vias,
    each of which blocks its cell on every layer here (through vias) and each
    of which is a discontinuity in the return path.  Cheng et al. report via
    count as a first-class objective for exactly this reason.

    ``turn`` at 1 doubles the cost of a corner.  Its job is not aesthetics: a
    path with fewer corners leaves longer straight channels free for the nets
    routed after it, and on a grid router the nets routed after it are the ones
    that fail.

    ``off_axis`` is the layer-direction preference, applied per step against
    the layer's grain.  Deliberately small -- see ``RouteGrid.pref_axis``.

    ``weight`` multiplies the Manhattan part of the heuristic, making this
    **weighted A*** (Pohl, *Heuristic search viewed as path finding in a
    graph*, Artificial Intelligence 1(3), 1970).  It is here because plain A*
    with an unweighted Manhattan heuristic is nearly useless once turns and
    off-axis steps are priced: a real step costs 1 to 2.6, the heuristic
    credits 1, so ``f = g + h`` climbs at only a fraction of a unit per step
    and the frontier spreads almost as widely as Dijkstra's.  Measured on this
    board, an unweighted search burned its whole 250k-expansion budget without
    reaching pins with an obvious channel to them, and every QFN pin on the two
    ADCs failed for that reason alone.

    The price is exact and known: a weighted-A* path costs at most ``weight``
    times the optimal path.  1.8 is roughly the mean real step cost, which is
    the point where the heuristic stops under-predicting.  Set it to 1.0 for
    guaranteed-optimal paths and a much longer run.
    """
    turn: float = 1.0
    #: 6.0, measured, not chosen. The sweep on the monolithic board, one
    #: placement, seed 0:
    #:
    #: ====  ==========  ====  ==========
    #: via   completion  vias  U1 routed
    #: ====  ==========  ====  ==========
    #: 12.0       53.2%   486     68/193
    #:  6.0       56.3%   649     84/193
    #:  3.0       54.6%   746     77/193
    #:  1.0       52.9%   812     70/193
    #: ====  ==========  ====  ==========
    #:
    #: Non-monotonic, and the shape is the point: a via buys a layer change and
    #: costs keepout area, so past an optimum it blocks more than it frees.
    #:
    #: What the sweep also shows is what this number cannot fix. At via=1.0,
    #: where a layer change is nearly free, the BGA still routes only 70 of 193
    #: -- so the 65% failure rate under U1 is not the router declining to drop
    #: a via. A via at a ball centre is *legal* (tested: 120 of 120 signal
    #: balls) and the router places none, because greedy per-net placement
    #: consumes the ball field in whatever order the nets arrive. The fix is to
    #: reserve escape sites on the package lattice before general routing, not
    #: to make them cheaper. Single seed, single placement -- treat as a
    #: default, not a constant of nature.
    via: float = 6.0
    off_axis: float = 0.6
    weight: float = 1.8
    #: per-step surcharge for routing a net away from the layer its impedance
    #: class was solved on.  0.0 keeps the old behaviour exactly.  This is a
    #: preference, not a constraint, and deliberately: the plan puts 84 of the
    #: 129 controlled-impedance nets on L3 alone, so a hard restriction would
    #: fail most of them, and a net that does not route has no impedance at
    #: all.  What it buys is that *when* there is a choice, the copper lands
    #: on the dielectric its width was solved against.
    #:
    #: Swept on the ALPHA15 monolith, impedance widths throughout, measuring
    #: the share of *routed length* that sits on its class's own layer::
    #:
    #:     off_layer   completion   on correct layer   vias
    #:                              (impedance nets)
    #:       0.0         47.99%           41%           582
    #:       0.3         49.60%           52%           600
    #:       1.0         47.99%           85%           735   <- DEFAULT_OFF_LAYER
    #:       3.0         44.50%           91%           519
    #:
    #: 1.0 doubles compliance for **no** completion cost -- the same 179 nets
    #: route, they just route on the right dielectric.  It is not free: vias
    #: rise 26%, and each is a return-path discontinuity.  That is the trade
    #: being made, and it is the right way round, because a trace at the
    #: correct width on the wrong layer is not at the correct impedance -- it
    #: only looks like it is.
    off_layer: float = 0.0
    #: per-step surcharge for the second half of a differential pair when it
    #: is *not* running at the pair's centre-to-centre spacing from the first
    #: half, on the same layer.  Like ``off_layer`` this is a preference: a
    #: pair whose partner has already taken the only channel still has to get
    #: somewhere, and an uncoupled connection beats no connection.
    off_pair: float = 0.0


_INF = float("inf")


def _astar(grid: RouteGrid, nid: int, starts, goal_cells, window,
           cost: RouteCost, max_expansions: int, cong=None,
           span: int = 0, pref_layer: int = -1, own_vias=(),
           couple=None, couple_cost: float = 0.0, neck_span: int = -1,
           obs_span: int = -1):
    """Least-cost path from any of ``starts`` to any of ``goal_cells``.

    ``cong`` is the hook for negotiated congestion
    (:mod:`bdgen.layout.negotiate`) and is ``None`` for every existing caller,
    which keeps this function exactly what it was.  When it *is* given -- a
    float array shaped like ``grid.occ`` -- two things change together, and
    they only make sense together:

    * another net's copper stops being an obstacle, so ``occ`` drops out of the
      traversability test; and
    * every cell costs ``cong`` extra to enter, which is where the price of
      sharing it lives.

    That is the whole of PathFinder's mechanism at this level.  The outer loop
    that sets ``cong``, decides when the result is legal, and guarantees a
    legal answer is emitted rather than an overlapping one, is in that module.
    ``blocked``, ``contest`` and the via keepout stay hard either way: those
    are geometry, not contention, and a negotiation that could trade them away
    would be negotiating with the design rules.

    State is ``(layer, cell, incoming direction)``.  The direction has to be
    part of the state and not a property of the path: without it the router
    cannot charge for a corner without charging the wrong node's successors,
    and a turn penalty applied to the wrong node produces paths that zigzag
    where they should not.  Five directions, not four -- a start node has no
    incoming direction and must not be charged a turn for its first step.

    The heuristic is Manhattan distance in cells to the goal's bounding box,
    scaled by ``cost.weight``, plus one via if the current layer carries no
    goal cell.  At ``weight`` 1 it never overestimates -- a straight step costs
    1 and every other move costs more -- and the path is optimal; above 1 the
    path is within ``weight`` of optimal and the search is far narrower.  See
    :class:`RouteCost`.
    """
    ya, xa, yb, xb = window
    ww = xb - xa + 1
    wh = yb - ya + 1
    wn = ww * wh
    nl = grid.nl

    # Traversability for this net, as flat Python lists.  numpy scalar
    # indexing costs about 15x a list index, and this is the innermost loop.
    free = []
    raw = []
    cg = []
    # `obs_span` < 0 is the pre-D-083 router: one erosion by `span` against
    # everything, which double-charges clearance against pads and vias.
    if obs_span < 0:
        obs_span = span
    for L in range(nl):
        f, _ = _layer_free(grid, nid, L, window, span, obs_span, neck_span,
                           cong is not None)
        if span > 0 or obs_span > 0:
            # Terminals are exempted below -- see _neck.
            raw.append(_layer_free(grid, nid, L, window, 0, 0, -1,
                                   cong is not None)[0].ravel().tolist())
        free.append(f.ravel().tolist())
        cg.append(None if cong is None
                  else cong[L, ya:yb + 1, xa:xb + 1].ravel().tolist())
    # One via mask per declared via type; a transition L -> L2 uses the
    # smallest type that covers it.  Through-only boards build exactly one,
    # which is what this always did.
    via_ok_by_type = {}
    for tlo, thi in grid.via_types:
        via_ok_by_type[(tlo, thi)] = grid.via_window(nid, window, lo=tlo,
                                                     hi=thi)
    via_ok = via_ok_by_type[grid.via_types[-1]]
    if own_vias:
        # Vias this net has already placed *in this same route*.  The grid
        # only learns about a via at commit(), which happens once the whole
        # spanning tree is built, so two branches of one net could put vias
        # 0.24 mm apart -- or on the same cell -- and every per-net check
        # would pass.  KiCad reported exactly that as `hole_to_hole` and
        # `holes_co_located`, all same-net, and they were the last such
        # findings left once the grid itself learned the same-net rule.
        own = np.zeros((wh, ww), dtype=bool)
        hit = False
        for gy, gx in own_vias:
            if ya <= gy <= yb and xa <= gx <= xb:
                own[gy - ya, gx - xa] = True
                hit = True
        if hit:
            block = _dilate(own, grid.same_net_pitch_cells - 1)
            for k in via_ok_by_type:
                via_ok_by_type[k] = via_ok_by_type[k] & ~block
            via_ok = via_ok & ~block
    via_okf_by = {k: v.ravel().tolist() for k, v in via_ok_by_type.items()}
    # the loop below asks "may ANY via stand here" first, then the exact type
    via_okf = np.logical_or.reduce(list(via_ok_by_type.values())).ravel().tolist()
    type_of = [[grid.via_type_for(L, L2) for L2 in range(nl)]
               for L in range(nl)]

    # A wide trace necks down at its pads.  Without this a 0.33 mm DDR trace
    # could not reach a 0.25 mm pad in a fine-pitch field at all: the erosion
    # above removes exactly the cells a terminal sits on.  Real layouts taper
    # into the pad for the same reason, so the model is the practice.  Only
    # cells that were free before the erosion are restored -- a terminal
    # buried under another net's copper stays unreachable.
    if raw:
        for L, gy, gx in list(starts) + list(goal_cells):
            if ya <= gy <= yb and xa <= gx <= xb:
                p = (gy - ya) * ww + (gx - xa)
                if raw[L][p]:
                    free[L][p] = True

    # goal set and heuristic box
    goal = set()
    gys, gxs = [], []
    glayer = [False] * nl
    for L, gy, gx in goal_cells:
        if not (ya <= gy <= yb and xa <= gx <= xb):
            continue
        p = (gy - ya) * ww + (gx - xa)
        if not free[L][p]:
            continue
        goal.add(L * wn + p)
        glayer[L] = True
        gys.append(gy - ya)
        gxs.append(gx - xa)
    if not goal:
        return None, 0
    ty0, ty1 = min(gys), max(gys)
    tx0, tx1 = min(gxs), max(gxs)

    turn = cost.turn
    via = cost.via
    off = cost.off_axis
    hw = cost.weight
    pref = grid.pref_axis
    # Per-layer surcharge, resolved once.  All-zero when the net has no
    # preferred layer or the cost is off, so the inner loop pays one list
    # index either way and the search is bit-identical to before.
    lpen = [0.0] * nl
    if pref_layer >= 0 and cost.off_layer:
        lpen = [0.0 if L == pref_layer else cost.off_layer for L in range(nl)]

    # Differential coupling.  ``couple`` is a per-layer boolean array over the
    # whole grid marking the annulus at the pair's spacing around the partner's
    # copper; a step landing outside it costs ``couple_cost`` extra.  Sliced to
    # the window and flattened here, with the same list-not-numpy treatment as
    # ``free`` and for the same reason: this is the innermost loop.
    cpl = None
    if couple is not None and couple_cost:
        cpl = [couple[L, ya:yb + 1, xa:xb + 1].ravel().tolist()
               for L in range(nl)]

    gscore = {}
    came = {}
    heap = []
    seeded = 0
    for L, gy, gx in starts:
        if not (ya <= gy <= yb and xa <= gx <= xb):
            continue
        p = (gy - ya) * ww + (gx - xa)
        if not free[L][p]:
            continue
        node = (L * wn + p) * 5 + 4
        if node in gscore:
            continue
        wy, wx = gy - ya, gx - xa
        dx = tx0 - wx
        if dx < 0:
            dx = wx - tx1
            if dx < 0:
                dx = 0
        dy = ty0 - wy
        if dy < 0:
            dy = wy - ty1
            if dy < 0:
                dy = 0
        h = hw * (dx + dy) + (0.0 if glayer[L] else via)
        gscore[node] = 0.0
        heapq.heappush(heap, (h, 0.0, node))
        seeded += 1
    if not seeded:
        return None, 0

    push = heapq.heappush
    pop = heapq.heappop
    expansions = 0
    found = None

    while heap:
        _f, gcur, node = pop(heap)
        if gcur > gscore.get(node, _INF):
            continue
        d = node % 5
        rest = node // 5
        p = rest % wn
        L = rest // wn
        if L * wn + p in goal:
            found = node
            break
        expansions += 1
        if expansions > max_expansions:
            break
        wx = p % ww
        wy = p // ww
        base = L * wn
        axis = pref[L]
        penL = lpen[L]
        cplL = None if cpl is None else cpl[L]
        freeL = free[L]
        cgL = cg[L]

        for nd in range(4):
            if nd == 0:
                if wx == 0:
                    continue
                q = p - 1
            elif nd == 1:
                if wx == ww - 1:
                    continue
                q = p + 1
            elif nd == 2:
                if wy == 0:
                    continue
                q = p - ww
            else:
                if wy == wh - 1:
                    continue
                q = p + ww
            if not freeL[q]:
                continue
            step = 1.0 + penL
            if cplL is not None and not cplL[q]:
                step += couple_cost
            if d != 4 and d != nd:
                step += turn
            if (0 if nd < 2 else 1) != axis:
                step += off
            if cgL is not None:
                step += cgL[q]
            ng = gcur + step
            nnode = (base + q) * 5 + nd
            if ng < gscore.get(nnode, _INF):
                gscore[nnode] = ng
                came[nnode] = node
                qx = q % ww
                qy = q // ww
                dx = tx0 - qx
                if dx < 0:
                    dx = qx - tx1
                    if dx < 0:
                        dx = 0
                dy = ty0 - qy
                if dy < 0:
                    dy = qy - ty1
                    if dy < 0:
                        dy = 0
                h = hw * (dx + dy) + (0.0 if glayer[L] else via)
                push(heap, (ng + h, ng, nnode))

        if via_okf[p]:
            ng = gcur + via
            tl = type_of[L]
            dx = tx0 - wx
            if dx < 0:
                dx = wx - tx1
                if dx < 0:
                    dx = 0
            dy = ty0 - wy
            if dy < 0:
                dy = wy - ty1
                if dy < 0:
                    dy = 0
            for L2 in range(nl):
                if L2 == L or not free[L2][p]:
                    continue
                if not via_okf_by[tl[L2]][p]:
                    continue
                ng2 = ng if cg[L2] is None else ng + cg[L2][p]
                nnode = (L2 * wn + p) * 5 + d
                if ng2 < gscore.get(nnode, _INF):
                    gscore[nnode] = ng2
                    came[nnode] = node
                    h = hw * (dx + dy) + (0.0 if glayer[L2] else via)
                    push(heap, (ng2 + h, ng2, nnode))

    if found is None:
        return None, expansions

    path = []
    node = found
    while node is not None:
        rest = node // 5
        p = rest % wn
        L = rest // wn
        path.append((L, ya + p // ww, xa + p % ww))
        node = came.get(node)
    path.reverse()
    return path, expansions


# --------------------------------------------------------------------------
# One net
# --------------------------------------------------------------------------

@dataclass
class NetRoute:
    """One net's finished route, before it is turned into board geometry."""
    net: str
    cells: list = field(default_factory=list)       # [(L, gy, gx)]
    vias: list = field(default_factory=list)        # [(gy, gx, L_from, L_to)]
    paths: list = field(default_factory=list)       # [[(L, gy, gx), ...]]
    expansions: int = 0
    note: str = ""


def route_net(grid: RouteGrid, net_name: str, pads, *,
              cost: RouteCost = None, window_mm: float = 10.0,
              window_scale=(1.0, 4.0),
              max_expansions: int = 250000, cong=None,
              span: int = 0, pref_layer: int = -1,
              couple=None, couple_cost: float = 0.0, neck_span: int = -1,
              obs_span: int = -1):
    """Route one net.  Returns ``(NetRoute, None)`` or ``(None, reason)``.

    Multi-pin nets are built up as a spanning tree over two-point searches,
    nearest-unconnected-terminal first, with every cell of the tree seeded as a
    start of the next search.  That is what makes the result Steiner-like: a
    branch joins the tree wherever joining is cheapest, which is normally
    partway along an existing trace rather than at a pin.

    Nothing is committed to the grid here.  A net is either fully connected or
    it is discarded whole -- a partly routed net that has been left in the grid
    is worse than a failed one, because it blocks other nets while claiming a
    connection it has not made.
    """
    cost = cost or RouteCost()
    nid = grid.net_id.get(net_name, NO_NET)

    terms = []
    seen = set()
    bad = []
    for pad in pads:
        t = grid.terminal(net_name, pad)
        if not t.ok:
            bad.append("%s.%s" % (t.ref, t.pin))
            continue
        key = t.cells
        if key in seen:
            continue
        seen.add(key)
        terms.append(t)
    if bad:
        return None, ("no reachable grid cell at %s" % ", ".join(bad[:4]))
    if len(terms) < 2:
        return None, "fewer than two distinct pad sites"

    out = NetRoute(net_name)
    #: via sites this net has already taken, so later branches of the same
    #: spanning tree keep the fabricator's same-net drill spacing from them.
    via_cells = set()
    #: cell -> (lowest, highest) signal layer the net transitions between
    #: there.  One drill per site, spanning every layer the paths use at it.
    #:
    #: Not one Via per transition, and not one Via per site either: the first
    #: is a duplicate hole (`holes_co_located`), and the second -- which this
    #: code did, keeping the first transition and discarding the rest -- drops
    #: a real layer change when two branches of one net cross at the same
    #: cell, leaving the two segments it joined with nothing between them.
    #: KiCad calls that `track_dangling`. Emitted vias are *not* through vias
    #: (F.Cu-In2.Cu, In2.Cu-In7.Cu and so on all appear on this board), so a
    #: via covering one transition does not cover another.
    via_span = {}
    tree = set(terms[0].cells)
    tree_pts = [(gy, gx) for _L, gy, gx in terms[0].cells]
    pending = list(terms[1:])
    out.cells.extend(terms[0].cells)

    while pending:
        # nearest unconnected terminal, Manhattan over cells
        best_i = 0
        best_d = None
        for i, t in enumerate(pending):
            if any(c in tree for c in t.cells):
                best_i, best_d = i, -1
                break
            d = min(abs(gy - ty) + abs(gx - tx)
                    for _L, gy, gx in t.cells for ty, tx in tree_pts)
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        t = pending.pop(best_i)
        if best_d == -1:
            tree.update(t.cells)
            continue

        path = None
        for scale in window_scale:
            win = _window(grid, tree, t.cells, window_mm * scale)
            path, exp = _astar(grid, nid, tree, t.cells, win, cost,
                               max_expansions, cong=cong, span=span,
                               pref_layer=pref_layer, own_vias=via_cells,
                               couple=couple, couple_cost=couple_cost,
                               neck_span=neck_span, obs_span=obs_span)
            out.expansions += exp
            if path is not None:
                break
        if path is None:
            return None, ("no path to %s.%s after %d window(s)"
                          % (t.ref, t.pin, len(window_scale)))
        out.paths.append(path)
        for k, (L, gy, gx) in enumerate(path):
            if (L, gy, gx) not in tree:
                tree.add((L, gy, gx))
                out.cells.append((L, gy, gx))
                tree_pts.append((gy, gx))
            if k and path[k - 1][1] == gy and path[k - 1][2] == gx \
                    and path[k - 1][0] != L:
                via_cells.add((gy, gx))
                la, lb = path[k - 1][0], L
                lo, hi = (la, lb) if la <= lb else (lb, la)
                have = via_span.get((gy, gx))
                if have is None:
                    via_span[(gy, gx)] = (lo, hi)
                else:
                    via_span[(gy, gx)] = (min(have[0], lo), max(have[1], hi))
        tree.update(t.cells)

    out.vias = [(gy, gx, lo, hi)
                for (gy, gx), (lo, hi) in sorted(via_span.items())]
    return out, None


def preroute_legal(grid: RouteGrid, net_name: str, nr) -> bool:
    """Whether a path produced elsewhere can still be committed as-is.

    A ``preroute`` path is a *suggestion*, and this is what makes it safe to
    accept one.  :meth:`RouteGrid.commit` claims cells; it does not check them,
    because everything that ever called it had just come from
    :func:`route_net`, which searched only over legal cells.  A path from
    :mod:`bdgen.layout.negotiate` has not: that module tracks cell occupancy
    and nothing else, so its idea of "legal" is missing via keepouts, contest
    cells and the pad clearances this grid enforces.

    Committing unverified paths produced a board with **201 shorting items and
    501 clearance violations** against a baseline of 71 -- and it reported
    76.19% completion while doing it, because completion counts nets committed
    rather than nets legally committed.  Verify, then commit.
    """
    # `grid.net_id`, not `grid.claims`. The first version of this function
    # used `claims`, which is rip-up bookkeeping keyed name -> (cells, vias):
    # it returns a tuple or None, never an id, so the occupancy test below
    # compared an int against a tuple and this function returned False for
    # every path it was ever given. A guard that rejects everything looks
    # exactly like a guard that works.
    nid = grid.net_id.get(net_name)
    if nid is None:
        return False
    for L, gy, gx in nr.cells:
        if not (0 <= gy < grid.ny and 0 <= gx < grid.nx):
            return False
        if grid.blocked[L, gy, gx] or grid.contest[L, gy, gx]:
            return False
        o = grid.occ[L, gy, gx]
        if o != -1 and o != nid:
            return False
        v = grid.viak[L, gy, gx]
        if v != -1 and v != nid:
            return False
    for gy, gx, la, lb in nr.vias:
        vlo, vhi = grid.via_type_for(la, lb)
        if not grid.via_legal(gy, gx, nid, lo=vlo, hi=vhi):
            return False
    return True


def _window(grid: RouteGrid, tree, goal_cells, margin_mm: float) -> tuple:
    """Cell box enclosing the tree and the goal, grown by ``margin_mm``."""
    ys = [gy for _L, gy, _gx in tree] + [gy for _L, gy, _gx in goal_cells]
    xs = [gx for _L, _gy, gx in tree] + [gx for _L, _gy, gx in goal_cells]
    m = int(math.ceil(margin_mm / grid.pitch))
    return (max(min(ys) - m, 0), max(min(xs) - m, 0),
            min(max(ys) + m, grid.ny - 1), min(max(xs) + m, grid.nx - 1))


# --------------------------------------------------------------------------
# Return-path awareness
# --------------------------------------------------------------------------

def nearest_reference(stack, index: int) -> str:
    """The plane a signal layer actually references, or ``""``.

    ``Stackup.reference_for`` gives both neighbours; a trace's return current
    flows in the *nearer* one.  When the two are equidistant -- which is the
    normal case for an inner signal layer in a symmetric stack -- the ground
    plane is chosen over the power plane, because return current on a power
    plane has to cross the decoupling network to get home and on a ground plane
    it does not.  That tie-break is a judgement, not a derivation, and it
    changes which layer transitions this module says need a stitch.
    """
    above, below = stack.reference_for(index)
    da = next((index - i for i in range(index - 1, -1, -1)
               if stack.layers[i].kind == "plane"), None)
    db = next((i - index for i in range(index + 1, len(stack.layers))
               if stack.layers[i].kind == "plane"), None)
    if above and not below:
        return above
    if below and not above:
        return below
    if not above and not below:
        return ""
    if da < db:
        return above
    if db < da:
        return below
    ga = "GND" in above.upper()
    gb = "GND" in below.upper()
    if ga and not gb:
        return above
    if gb and not ga:
        return below
    return above


def _stitch_site(grid: RouteGrid, gy: int, gx: int, nid: int):
    """A legal via site as close to ``(gy, gx)`` as the rules allow.

    Searched outward in Chebyshev rings from the minimum legal via-to-via
    spacing.  Adjacency is the whole point of a stitch via: the return current
    has to get from one reference plane to the other *at the transition*, and a
    stitch five millimetres away adds that loop back in.
    """
    r0 = grid.via_pitch_cells
    for r in range(r0, r0 + 6):
        best = None
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if max(abs(dy), abs(dx)) != r:
                    continue
                cy, cx = gy + dy, gx + dx
                if not (0 <= cy < grid.ny and 0 <= cx < grid.nx):
                    continue
                if grid.via_legal(cy, cx, nid):
                    d = dy * dy + dx * dx
                    if best is None or d < best[0]:
                        best = (d, cy, cx)
        if best is not None:
            return best[1], best[2]
    return None


# --------------------------------------------------------------------------
# The whole board
# --------------------------------------------------------------------------

def _pair_mask(grid: RouteGrid, mate: str, width_mm: float,
               gap_mm: float):
    """Cells at the pair's spacing from ``mate``'s copper, per layer.

    The band is one cell wide on the lattice: the target centre-to-centre is
    ``width + gap``, which rounds to ``n`` cells, and the mask is the cells at
    Chebyshev distance exactly ``n`` from the partner's trace -- its dilation
    by ``n`` minus its dilation by ``n - 1``.

    ``n`` is rounded rather than floored **and then checked**: a pair one cell
    closer than the rule allows is a clearance violation, not a tighter
    coupling, so the spacing is raised to the first legal one when rounding
    lands under it.  What that costs is a differential impedance a little
    above target -- a 0.1807 mm lvds pair wants 0.13 mm of gap and the
    lattice's nearest legal spacing gives more -- which is reported by
    ``pair_coupling`` rather than hidden.
    """
    claimed = grid.claims.get(mate)
    if not claimed or not claimed[0]:
        return None
    want = width_mm + gap_mm
    n = max(1, int(round(want / grid.pitch)))
    # Legality floor: two traces n cells apart must still clear.
    need = width_mm + grid.clearance_mm
    while n * grid.pitch < need - 1e-9:
        n += 1
    mask = np.zeros((grid.nl, grid.ny, grid.nx), dtype=bool)
    for L, gy, gx in claimed[0]:
        mask[L, gy, gx] = True
    out = np.zeros_like(mask)
    for L in range(grid.nl):
        if not mask[L].any():
            continue
        out[L] = _dilate(mask[L], n) & ~_dilate(mask[L], n - 1)
    return out


def widths_from_plan(plan) -> dict:
    """``{net_class: width_mm}`` from a design's ``impedance_plan()``.

    The plan is written for people -- one row per *geometry*, with the classes
    that share it joined by slashes ("default / rf_analog / clock") -- so the
    key has to be split back out.  A differential row's ``width_mm`` is the
    width of one conductor of the pair, which is what a single-ended router
    emits for each half; the pair's *gap* is not represented here at all, so
    routing the two halves independently gets each width right and the
    coupling wrong.  That is a real gap, not a rounding.
    """
    out = {}
    for row in plan:
        w = row.get("width_mm")
        if not w:
            continue
        for cls in str(row.get("net_class", "")).split("/"):
            cls = cls.strip()
            if cls:
                out[cls] = float(w)
    return out


#: IPC-2221 external-layer constant, and the internal one.  External traces
#: shed heat to air; internal ones do not, which is why the constant halves.
_IPC_K_EXTERNAL = 0.048
_IPC_K_INTERNAL = 0.024


def ipc_width_mm(amps: float, *, rise_c: float = 20.0, oz: float = 1.0,
                 external: bool = True) -> float:
    """Conductor width for a current, from IPC-2221's charts.

    ``I = k * dT**0.44 * A**0.725`` with ``A`` in square mils, inverted for
    ``A`` and divided by the copper thickness.

    This exists because the router had no term for current at all: every
    non-plane rail on the ALPHA15 was emitted at the grid's 0.10 mm, which
    carries **0.61 A** at a 20 C rise in 1 oz copper.  ``VIN_12V`` budgets
    **3000 mA** and has 25 pads and no plane pouring it, so the board was
    carrying the whole supply on a trace rated for a fifth of it -- a
    functional defect that no rule looked for and no DRC can see, because
    trace width is legal at 0.10 mm and current is not in the file.
    """
    if amps <= 0:
        return 0.0
    k = _IPC_K_EXTERNAL if external else _IPC_K_INTERNAL
    area_mil2 = (amps / (k * rise_c ** 0.44)) ** (1.0 / 0.725)
    return area_mil2 / (1.378 * oz) * 0.0254


def widths_for_rails(design, poured=(), *, rise_c: float = 20.0,
                     oz: float = 1.0, minimum_mm: float = 0.0) -> dict:
    """``{net: width_mm}`` for every rail a plane does **not** pour.

    A poured rail's current is carried by the plane and its via count, not by
    a trace, so it is skipped here -- widening a trace on a net that is mostly
    plane buys nothing and costs the router a lot.  Rails whose IPC width is
    below ``minimum_mm`` are omitted rather than narrowed, so this only ever
    widens.
    """
    out = {}
    for name, rail in design.rails.items():
        if name in poured or not rail.budget_ma:
            continue
        w = ipc_width_mm(rail.budget_ma / 1000.0, rise_c=rise_c, oz=oz)
        if w > minimum_mm:
            out[name] = round(w, 4)
    return out


def via_keepout_mm(via_pad_mm: float, via_drill_mm: float,
                   clearance_mm: float, trace_mm: float,
                   hole_clearance_mm: float) -> float:
    """Via centre to the centreline of a ``trace_mm`` trace, the binding rule.

    The larger of the copper rule (``pad/2 + clearance``) and the fabricator's
    hole-edge-to-copper rule (``drill/2 + hole_clearance``), plus half the
    trace.  0.404 mm for the ALPHA15 via under PCBWay's 0.254 mm hole rule;
    0.350 mm under JLCPCB's 0.20 mm (D-083).
    """
    return (max(0.5 * via_pad_mm,
                0.5 * via_drill_mm + hole_clearance_mm - clearance_mm)
            + clearance_mm + 0.5 * trace_mm)


def via_radius_cells(req_mm: float, pitch: float) -> int:
    """Dilation radius that keeps a centreline ``req_mm`` from a via centre.

    A dilation by ``r`` blocks Chebyshev distance <= r and permits r + 1, so
    the rule is ``(r + 1) * pitch >= req`` and ``r = ceil(req / pitch) - 1``.
    ``ceil(req / pitch)`` -- what the grid computed until D-083 -- is one cell
    too many, and on a 0.8 mm ball field that cell is the channel.
    """
    return max(1, int(math.ceil(req_mm / pitch - 1e-9)) - 1)


def half_span_cells(width_mm: float, pitch: float,
                    clearance_mm: float = DEFAULT_CLEARANCE_MM) -> int:
    """Cells either side of a centreline a trace of ``width_mm`` claims.

    Module-level because :func:`route` needs it *before* the grid exists --
    the fanout corridors have to be carved wide enough for the widest class
    that will use them, and that is decided at grid construction.
    """
    r = width_mm / 2.0 + clearance_mm / 2.0
    return max(0, int(math.ceil(r / pitch - 0.5 - 1e-9)))


def pitch_for_widths(class_widths, clearance_mm: float = DEFAULT_CLEARANCE_MM,
                     trace_mm: float = DEFAULT_TRACE_MM) -> float:
    """Lattice pitch for a board routed at ``class_widths``.

    The default pitch, ``trace + clearance``, is exactly the legal spacing of
    two ``trace_mm`` traces, so on that lattice such a pair is adjacent cells
    and costs one cell each.  Route anything wider and the identity breaks:
    :meth:`RouteGrid.half_span` rounds the reservation up to three cells and
    the router spends 0.57 mm enforcing a 0.24 mm rule.  Halving the pitch
    against the *narrowest* class restores most of it -- a legal pair of that
    class is then two cells apart, and every wider class quantises to within
    half a cell of what its own rule asks.

    Measured on the ALPHA15 monolith, impedance widths throughout (D-056)::

        pitch    completion   impedance-class nets   vias
        0.1900       37.53%              43/129       413   (default lattice)
        0.2100       27.88%                   -       271
        0.1350       46.65%              51/129       535
        0.1270       48.26%              56/129       546
        0.1178       48.79%              55/129       567   <- this rule
        0.0950       48.26%                   -       494
        0.2356       48.26%              25/129       390

    The 0.21 dip is not noise about a trend: at a grid router's resolution the
    dominant effect is whether pads land on cell centres, and a pitch can be
    finer than another and still align worse.  So this returns a rule with a
    reason rather than the sweep's argmin -- they agree here, and if a future
    stackup moves them apart the reason is the one to keep.
    """
    ws = [w for w in (class_widths or {}).values() if w and w > trace_mm]
    if not ws:
        return trace_mm + clearance_mm
    return (min(ws) + clearance_mm) / 2.0


#: Off-layer surcharge used when a caller asks to route to the impedance
#: plan.  See :class:`RouteCost.off_layer` for the sweep behind the value.
DEFAULT_OFF_LAYER = 1.0

#: Coupling surcharge used when a caller asks to route to the impedance
#: plan.  Swept in D-062 alongside the layer preference.
DEFAULT_OFF_PAIR = 1.0

#: Last criticality class attempted on a grid with no escape vias on it.
#: The fanout stage runs once the queue moves past this class.
#:
#: "lvds" -- before the DDR classes, so their balls get escapes, with
#: ``DEFAULT_FANOUT_MIN_RING`` leaving the outer rings to the top layer.
#: Measured at seed 3: 57.37%, impedance 73/129, 18 DRC all waived (D-078).
#: Earlier, "ddr4_addr" (D-074):
#: staging alone was worth +2.1 points and shipped 8 unwaived violations,
#: because the stage checked escapes against design geometry only. With
#: ``grid.via_legal(in_pad=True)`` on every escape via -- the router's own
#: via rules with only the pad-envelope term waived, since an escape via sits
#: inside the ball it escapes -- the board reads **56.32% at 18 DRC errors, all
#: waived**, against 55.53% with the stage off. Legal, and better.
DEFAULT_FANOUT_AFTER = "lvds"

#: Outer BGA rings below this are left to the top-layer router; see
#: :class:`bdgen.layout.fanout.FanoutOptions.min_ring` and D-078.
DEFAULT_FANOUT_MIN_RING = 3

#: Whether a wide net runs at the grid's own trace width inside a fine-pitch
#: ball field (``route(neck_in_fields=...)``).  D-079 measured it *negative*
#: under PCBWay's hole rule -- the necked DDR nets left the FPGA and met a
#: second, absolute wall at the DDR4 chip.  Under a 0.20 mm hole rule that
#: wall is gone, and the same switch measures 61.32% -> 63.95% with
#: ``ddr4_data`` 3/18 -> 12/18 (D-083).  The agent passes this; ``route()``'s
#: own default stays False so the recorded A/Bs are reproducible.
DEFAULT_NECK_IN_FIELDS = True

#: Plane vias before the search, for every supply pad.  Measured (D-083):
#: placed *after* routing, 63.95% completion and 363 supply pads with no
#: legal via site -- 164 of them FPGA balls whose only site a signal trace
#: had taken; placed before, 56.58% and 27, the 27 being pads no via can
#: reach on an empty board.  "balls" (ball fields first, SMD pads after)
#: measured 59.74% and 150.  A supply pad without a via is a part that is
#: not powered, so the power network is reserved first and the signals take
#: what is left, which is the order a designer works in.
#: Escape vias for fine-pitch *perimeter* packages (QFN, LFCSP, WQFN), not
#: only for ball lattices.  D-086 measured 68 of 83 sealed terminals as sealed
#: by copper other nets committed first, on pads with no via site that never
#: leave the top layer -- and those pads are on 0.5 mm perimeter parts, which
#: the ball-field detector cannot see.  Measured: 59.21% -> 61.32%, with
#: `ddr4_clk` still 6/6 (D-087).
#: Net classes a failed net may be re-tried narrow in.  Their width is a
#: nominal impedance on slow single-ended I/O, not a specification: `lvds`,
#: `sgmii`, the DDR classes and the clocks are absent on purpose.  See
#: :data:`DEFAULT_RELAX_WIDTH`.
DEFAULT_RELAX_CLASSES = ("default", "power", "ctrl")

#: Give a failed net one attempt at the grid's own trace width, in the final
#: pass, after its proper width has already failed on the finished board.
#: Measured: see D-089.
DEFAULT_RELAX_WIDTH = True

DEFAULT_FANOUT_PERIMETER = True

DEFAULT_PLANE_VIAS_FIRST = True

#: One extra pass over the failed nets on the finished grid, without
#: rip-up: +2 nets on one build, +0 on another, for ~30 s.
DEFAULT_FINAL_PASSES = 1


#: How the impedance plan spells a layer, mapped to the stackup's own name.
#: The plan is prose for people ("L3 (stripline)"); the router indexes signal
#: layers in stackup order.  Matching on the leading "L<n>" token is the whole
#: of it, and a token that names no signal layer is reported rather than
#: guessed -- silently routing a class on the wrong dielectric is exactly the
#: failure this function exists to stop.
_LAYER_TOKEN = re.compile(r"^\s*(L\d+)\b")


def gaps_from_plan(plan) -> dict:
    """``{net_class: gap_mm}`` for the classes the plan gives a gap for.

    Only differential rows carry one, which is exactly the set of classes
    where pair coupling means anything.
    """
    out = {}
    for row in plan:
        g = row.get("gap_mm")
        if not g:
            continue
        for cls in str(row.get("net_class", "")).split("/"):
            cls = cls.strip()
            if cls:
                out[cls] = float(g)
    return out


def layers_from_plan(plan, stack) -> dict:
    """``{net_class: signal-layer index}`` from a design's ``impedance_plan()``.

    Returns indices into the router's signal-layer list, not into the full
    stackup, because that is what :class:`RouteGrid` counts in.
    """
    sig = [l.name for l in stack.layers if l.kind == "signal"]
    by_token = {}
    for i, name in enumerate(sig):
        tok = name.split("_")[0]
        by_token[tok] = i
    out = {}
    for row in plan:
        m = _LAYER_TOKEN.match(str(row.get("layer", "")))
        if not m or m.group(1) not in by_token:
            continue
        idx = by_token[m.group(1)]
        for cls in str(row.get("net_class", "")).split("/"):
            cls = cls.strip()
            if cls:
                out[cls] = idx
    return out


def layer_compliance(segments, design, class_layers, layer_name) -> dict:
    """``{net_class: (length on its own layer, total length)}``.

    The measurement D-059 exists because of: routing to the impedance plan's
    *widths* while ignoring its *layers* produces copper that looks
    impedance-controlled to every downstream reader and is not.  A completion
    figure alone cannot show that, so this is reported beside it rather than
    offered as something a caller may remember to ask for.
    """
    out = {}
    for seg in segments:
        net = design.nets.get(seg.net)
        cls = (net.net_class if net else "") or "default"
        want = class_layers.get(cls)
        if want is None or not (0 <= want < len(layer_name)):
            continue
        on, tot = out.get(cls, (0.0, 0.0))
        good = seg.length if seg.layer == layer_name[want] else 0.0
        out[cls] = (on + good, tot + seg.length)
    return out


def pair_coupling(res, grid: RouteGrid, pairs: dict, net_width: dict,
                  gap_of: dict) -> tuple:
    """``(coupled cells, total cells)`` over every routed pair.

    A cell of one half counts as coupled when the other half has copper on the
    same layer within one cell of the pair spacing.  Computed on the lattice
    rather than from the emitted geometry, because that is where the router's
    decision was made and it is the router's behaviour being measured.

    The figure this replaced was an assumption: pairs were routed as two
    independent single-ended nets at the right width, and nobody had asked how
    much of that copper was actually beside its partner. It was **11.8%**.
    """
    cells = {}
    for name, cl in grid.claims.items():
        if name in pairs and cl and cl[0]:
            cells[name] = set(cl[0])
    good = total = 0
    for name, mate in pairs.items():
        mine, theirs = cells.get(name), cells.get(mate)
        if not mine or not theirs:
            continue
        want = net_width.get(name, grid.trace_mm) + (gap_of.get(name) or 0.0)
        n = max(1, int(round(want / grid.pitch)))
        for L, gy, gx in mine:
            total += 1
            hit = False
            for dy in range(-n - 1, n + 2):
                for dx in range(-n - 1, n + 2):
                    r = max(abs(dy), abs(dx))
                    if n - 1 <= r <= n + 1 and (L, gy + dy, gx + dx) in theirs:
                        hit = True
                        break
                if hit:
                    break
            good += hit
    return good, total


def reserve_escape_lanes(grid: RouteGrid, ctx, layout, *,
                         max_pitch_mm: float = 0.55, min_pads: int = 8,
                         lane_mm: float = 1.0, min_aspect: float = 2.0) -> dict:
    """Reserve each fine-pitch perimeter pad's outward lane on ``grid.lane``.

    A perimeter package is any SMD part with at least ``min_pads`` pads whose
    nearest-neighbour pad spacing is at or under ``max_pitch_mm`` and which
    the fanout stage does not treat as a ball lattice.  For each routable pad
    the lane runs from the pad's outer edge, away from the part centre along
    the pad's long axis, for ``lane_mm``, at the pad's own-net width (the pad
    envelope, which is what a trace leaving it may use).

    Returns ``{ref: pads reserved}``.
    """
    from bdgen.layout import geometry as geo
    out = {}
    for ref, p in sorted(layout.placements.items()):
        g = ctx.geom.get(ref)
        if g is None or not getattr(g, "smd_only", False):
            continue
        pads = [q for q in g.pads if q.electrical and not q.through
                and getattr(q, "number", None) is not None]
        if len(pads) < min_pads:
            continue
        # nearest-neighbour spacing, in the footprint frame
        pts = [(q.x, q.y) for q in pads]
        nn = []
        for i, (x, y) in enumerate(pts):
            d = min(math.hypot(x - x2, y - y2)
                    for j, (x2, y2) in enumerate(pts) if j != i)
            nn.append(d)
        nn.sort()
        if nn[len(nn) // 2] > max_pitch_mm:
            continue
        # Perimeter pads are elongated toward the part centre; a pad that is
        # not is a connector's or regulator's and has no lane to protect.
        # The first version caught 334 pads on twenty parts, a card-edge
        # connector among them, and cost 2.4 points (D-082).
        elong = [q for q in pads if max(q.w, q.h) >= min_aspect * min(q.w, q.h)]
        if len(elong) < 0.8 * len(pads):
            continue
        pads = elong
        # a ball lattice is the fanout stage's; perimeter parts have their
        # pads on the hull, so a pad's centre is far from the part centre
        # relative to the pad's own size
        cx = sum(x for x, _ in pts) / len(pts)
        cy = sum(y for _, y in pts) / len(pts)
        n_res = 0
        for q in pads:
            nid = grid.pad_net.get((ref, q.number), NO_NET)
            if nid < 0 or grid.id_net.get(nid) not in ctx.routable_nets:
                continue
            # outward direction: along the pad's long axis, away from centre
            long_x = q.w >= q.h
            dx, dy = (1.0, 0.0) if long_x else (0.0, 1.0)
            if (q.x - cx) * dx + (q.y - cy) * dy < 0:
                dx, dy = -dx, -dy
            half_len = 0.5 * (q.w if long_x else q.h)
            half_w = 0.5 * (q.h if long_x else q.w) + grid.pad_grow
            # Board frame, rotation included: walk the lane's axis and its
            # cross-axis as footprint-frame vectors and transform every point,
            # so a part rotated 90 degrees gets a lane of the right shape and
            # not a doubled one.
            cross_x, cross_y = -dy, dx
            steps = max(1, int(math.ceil(lane_mm / grid.pitch)))
            across = int(math.ceil(half_w / grid.pitch))
            for k in range(steps + 1):
                t = half_len + k * grid.pitch
                for a in range(-across, across + 1):
                    u = a * grid.pitch
                    lx = q.x + dx * t + cross_x * u
                    ly = q.y + dy * t + cross_y * u
                    bx, by = geo.transform(lx, ly, p.x, p.y, p.rotation,
                                           p.flipped)
                    Y, X = grid.cell_of(bx, by)
                    if 0 <= Y < grid.ny and 0 <= X < grid.nx:
                        if grid.lane[Y, X] == -1:
                            grid.lane[Y, X] = nid
            n_res += 1
        if n_res:
            out[ref] = n_res
    return out


def _merge_fanout(a, b):
    """One FanoutResult from two stages (upfront refs, then the staged rest)."""
    if a is None:
        return b
    if b is None:
        return a
    for name, (segs, vias) in b.by_net.items():
        s0, v0 = a.by_net.setdefault(name, ([], []))
        s0.extend(segs)
        v0.extend(vias)
    a.escapes.update(b.escapes)
    a.skipped.update(b.skipped)
    a.dogbones += b.dogbones
    a.in_pad += b.in_pad
    a.outer_left += b.outer_left
    a.fields = tuple(a.fields) + tuple(b.fields)
    return a


def _layer_free(grid, nid: int, L: int, window, span: int, obs_span: int,
                neck_span: int, negotiating: bool):
    """One layer's traversable mask for one net, and its un-eroded form.

    Extracted from :func:`_astar` so the rip-up's pocket walk sees exactly the
    board the search sees.  A second implementation of "may this net stand
    here" is the defect this project keeps finding in other costumes: two
    measurements of one rule that drift apart.
    """
    ya, xa, yb, xb = window
    vk = grid.viak[L, ya:yb + 1, xa:xb + 1]
    occ = grid.occ[L, ya:yb + 1, xa:xb + 1]
    blk = grid.blocked[L, ya:yb + 1, xa:xb + 1]
    con = grid.contest[L, ya:yb + 1, xa:xb + 1]
    base = grid.base_occ[L, ya:yb + 1, xa:xb + 1]
    vkb = (vk != -1) & (vk != nid)
    f = (~blk) & (~con) & (~vkb)
    if not negotiating:
        f = f & ((occ == -1) | (occ == nid))
    raw = f
    if span > 0 or obs_span > 0:
        fixed = blk | con | vkb | ((base != -1) & (base != nid))
        if not negotiating:
            trc = (occ != -1) & (occ != nid) & ~fixed
        else:
            trc = np.zeros_like(fixed)

        def eroded(sp_t, sp_o):
            return ~(_dilate(trc, sp_t) | _dilate(fixed, sp_o))

        wide = eroded(span, obs_span)
        if neck_span >= 0 and (neck_span < span or obs_span > 0):
            # Inside a ball field the net runs at the neck width, so the
            # erosion there is by the neck's span, not the net's.  A 40 ohm
            # DDR trace needs 0.515 mm between 0.40 mm balls 0.40 mm apart
            # and cannot leave the FPGA at all (D-079); at the grid's 0.10 mm
            # it needs 0.353 mm and can.
            #
            # The gate used to be `neck_span < span` alone, and that made the
            # branch dead for most of the board: at this pitch `half_span` is
            # 1 for 0.10, 0.1456 and 0.1807 mm alike, so a `default` or
            # `lvds` net never necked though it is half again the grid's
            # width.  What those nets pay is `obs_span`, one extra cell from
            # every pad envelope and via keepout (D-083), and inside a ball
            # field they should not.  76 of 170 failures were that cell
            # (D-086).
            nk = grid.neck[ya:yb + 1, xa:xb + 1]
            f = wide | (eroded(neck_span, 0) & nk)
        else:
            f = wide
    return f, raw


def pocket_walls(grid, ctx, name: str, nid: int, span: int, obs_span: int,
                 neck_span: int, cap: int = 40000) -> dict:
    """``{net: cells of this net's copper lining the failed net's pocket}``.

    **Correct, useful for diagnosis, and off in the router** -- see D-090.
    On the finished board 25 of 60 failures are pocketed and 16 have a wall
    that may legally be evicted, so the mechanism has real material; evicting
    it measured **67.37% against 68.16%**.  Kept because the wall census is
    the clearest picture of what actually stops a net, and because the reason
    it does not pay is about *what else* the eviction costs, not about the
    census being wrong.

    Floods outward from the net's own terminals over the cells it may legally
    occupy and records, at every blocked neighbour, which net owns the block.
    Returns empty when the flood does not close within ``cap`` -- a terminal
    that can reach that much of the board is not pocketed, and ripping up its
    neighbours would be guessing.
    """
    from collections import deque
    ya, xa, yb, xb = 0, 0, grid.ny - 1, grid.nx - 1
    masks = []
    for L in range(grid.nl):
        masks.append(_layer_free(grid, nid, L, (ya, xa, yb, xb), span,
                                 obs_span, neck_span, False)[0])
    # The router's own terminal cells, not the pad's centre on every layer.
    # Seeding all four layers at the pad's xy was the first version and it
    # never once closed: a top-side pad's cell is open board on L3, L8 and
    # L10, so the flood escaped through a layer the pad does not touch and
    # hit the cap every time.  `grid.terminal` is what the search starts
    # from, so it is what the pocket must start from.
    starts = []
    for pd in ctx.net_pads.get(name, ()):
        try:
            t = grid.terminal(name, pd)
        except Exception:
            continue
        starts.extend(t.cells)
    if not starts:
        return {}
    seen = set(starts)
    q = deque(starts)
    walls = {}
    n = 0
    while q:
        L, y, x = q.popleft()
        n += 1
        if n > cap:
            return {}
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny_, nx_ = y + dy, x + dx
            if not (0 <= ny_ < grid.ny and 0 <= nx_ < grid.nx):
                continue
            if (L, ny_, nx_) in seen:
                continue
            if masks[L][ny_, nx_]:
                seen.add((L, ny_, nx_))
                q.append((L, ny_, nx_))
                continue
            # blocked: whose copper is it?
            other = int(grid.occ[L, ny_, nx_])
            if other == -1 or other == nid:
                other = int(grid.viak[L, ny_, nx_])
            if other == -1 or other == nid:
                continue
            if int(grid.base_occ[L, ny_, nx_]) == other:
                continue          # a pad, not something that can be moved
            who = grid.id_net.get(other)
            if who:
                walls[who] = walls.get(who, 0) + 1
        # a via may also carry the search to another layer; the pocket is
        # per-layer here on purpose -- a net that cannot change layer inside
        # its pocket is walled just as surely as one that cannot move.
    return walls


def _rank_map(ctx) -> dict:
    """Net -> criticality rank, 0 most critical."""
    rank = {c: i for i, c in enumerate(CRITICALITY)}
    out = {}
    for name in ctx.routable_nets:
        net = ctx.design.nets[name]
        cls = net.net_class or "default"
        # A class this module has never heard of is placed with "default"
        # rather than at either extreme.  Guessing it is critical starves the
        # nets that are known to be; guessing it is not risks routing a real
        # constraint last.  "default" is the honest middle, and an unknown
        # class showing up at all is worth noticing -- it is reported.
        out[name] = rank.get(cls, rank["default"])
    return out


def route(ctx, layout, stack, *, grid: RouteGrid = None,
          trace_mm: float = DEFAULT_TRACE_MM,
          clearance_mm: float = DEFAULT_CLEARANCE_MM,
          via_pad_mm: float = DEFAULT_VIA_PAD_MM,
          via_drill_mm: float = DEFAULT_VIA_DRILL_MM,
          hole_clearance_mm: float = DEFAULT_HOLE_CLEARANCE_MM,
          hole_to_hole_mm: float = DEFAULT_HOLE_TO_HOLE_MM,
          pitch_mm: float = 0.0,
          fanout=None, plane_vias=None, plane_vias_first: bool = False,
          cost: RouteCost = None, window_mm: float = 10.0,
          window_scale=(1.0, 4.0), max_expansions: int = 250000,
          rip_up_attempts: int = 1, victims_per_attempt: int = 2,
          max_ripups: int = 150, verbose: bool = False,
          preroute: dict = None,
          class_widths: dict = None,
          class_layers: dict = None,
          class_gaps: dict = None,
          net_widths: dict = None,
          order_by: str = "short",
          pairs_first: bool = False,
          fanout_after: str = "",
          neck_in_fields: bool = False,
          via_types=None,
          reserve_lanes: bool = False,
          obstacle_span: bool = True,
          final_passes: int = 1,
          final_expansions: int = 1500000,
          hub_first: bool = False,
          relax_width: bool = True,
          pocket_ripup: bool = False,
          final_ripup: bool = False,
          final_ripups: int = 80,
          relax_classes: tuple = DEFAULT_RELAX_CLASSES,
          fanout_upfront_refs: tuple = ()) -> RouteResult:
    """Route every routable net of ``ctx`` into ``layout.routes``.

    Nets are attempted most critical first.  When one fails, the least critical
    nets whose copper lies in its bounding box are ripped up and it is retried;
    the victims go straight back on the queue behind it, so a rip-up trades a
    critical net's success for a less critical net's *risk*, not for its
    certain failure.  That asymmetry is the point of ordering by criticality
    at all, and it is capped (``rip_up_attempts``, ``max_ripups``) because
    unbounded rip-up on a congested board does not terminate.

    ``layout.routes`` is populated and returned.  A net appears in
    ``routed_nets`` only if every one of its pads is connected.

    The default ``window_scale``, ``rip_up_attempts``, ``victims_per_attempt``
    and ``max_ripups`` are measured on the ALPHA15 board rather than guessed:

    =====================================  ==========  =======
    setting                                completion  seconds
    =====================================  ==========  =======
    no rip-up                                   48.6%      143
    1 attempt, 2 victims, 150 rip-ups           50.8%      143
    2 attempts, 3 victims, 300 rip-ups          49.5%      227
    =====================================  ==========  =======

    More rip-up is worse, not just slower: the greedy scheme has no congestion
    history, so a second round evicts nets it has already re-routed once.  That
    is the difference between this and a negotiated-congestion router, and it
    is why the cap is one attempt.  A third search window (20x ``window_mm``,
    which covers the whole board) was also measured and changed the routed
    count by exactly zero while adding 80 seconds, so it is gone: a net that
    cannot be routed inside a 40 mm halo is not blocked by the window.

    ``plane_vias`` runs :mod:`bdgen.layout.planevia` **after** every net has
    been attempted -- the opposite end of the flow from ``fanout``, and
    deliberately so.  A fanout via has to be there before the search because
    the net it escapes still needs a channel afterwards; a pad-to-plane via
    needs no channel at all, so it can take whatever space is left and cost
    the router nothing.  Off by default, like the fanout, because it changes
    the via count on every board that turns it on.
    """
    cost = cost or RouteCost()
    if pitch_mm <= 0 and class_widths:
        # The lattice has to know the widths before it is built, so this is
        # resolved ahead of the grid rather than alongside the other
        # per-class work below.  Pass ``pitch_mm`` to override.
        pitch_mm = pitch_for_widths(class_widths, clearance_mm, trace_mm)
    # The corridors are carved when the grid is built, so the widest
    # reservation that will use one has to be known first.
    _corr = -1
    if class_widths or net_widths:
        _p = pitch_mm if pitch_mm > 0 else (trace_mm + clearance_mm)
        _corr = max(half_span_cells(w, _p, clearance_mm)
                    for w in (list((class_widths or {}).values())
                              + list((net_widths or {}).values())
                              + [trace_mm]))
    if grid is None:
        grid = RouteGrid(ctx, layout, stack, trace_mm=trace_mm,
                         clearance_mm=clearance_mm, via_pad_mm=via_pad_mm,
                         via_drill_mm=via_drill_mm,
                         hole_clearance_mm=hole_clearance_mm,
                         hole_to_hole_mm=hole_to_hole_mm,
                         pitch_mm=pitch_mm,
                         corridor_half_cells=_corr)
    res = RouteResult()
    res.notes.extend(grid.notes)

    rank = _rank_map(ctx)

    # -- via technology ----------------------------------------------------
    # ``via_types`` is a list of (lo, hi) *signal-layer index* spans the board
    # may drill, smallest first.  None means through vias only, which keeps
    # every array and every mask exactly what it was.  A board that declares
    # blind vias gets escape and inner-layer vias that reserve only the layers
    # they span -- which is the one thing that opens a 0.8 mm BGA (D-081).
    if via_types:
        vt = sorted({(int(a), int(b)) for a, b in via_types},
                    key=lambda t: (t[1] - t[0], t[0]))
        if (0, grid.nl - 1) not in vt:
            vt.append((0, grid.nl - 1))
        grid.via_types = vt
        res.notes.append("via technology: %s"
                         % ", ".join("%s-%s" % (grid.layer_name[a].strip(),
                                                grid.layer_name[b].strip())
                                     for a, b in vt))

    # -- escape lanes for fine-pitch perimeter pads ------------------------
    if reserve_lanes:
        _lanes = reserve_escape_lanes(grid, ctx, layout)
        res.notes.append(
            "escape lanes reserved for %d pad(s) on %s: %d cells, against "
            "other nets' vias only, released as each net routes"
            % (sum(_lanes.values()), ", ".join(sorted(_lanes)) or "nothing",
               int((grid.lane != -1).sum())))

    # -- neck-down zones ---------------------------------------------------
    # Every fine-pitch ball field, grown by one ball pitch, is a zone where a
    # wide net runs at the grid's own trace width.  Built from the same
    # detector the fanout stage uses so the two agree on what a ball field
    # is.  Only nets wider than the neck are affected; an all-False mask
    # leaves the router bit-identical to before (measured: 57.37% both ways).
    #
    # Off by default, because on the ALPHA15 it is correct and it does not
    # help: 57.37% -> 56.84%, U7 failures 27 -> 31 (D-079).  The 40 ohm DDR
    # width genuinely cannot leave the FPGA's 0.40 mm ball gap without it --
    # the uncapped BFS reaches 16 cells at its own span and 1.97 million at the
    # neck's -- but once out it meets the DDR4 chip's ring-3 via wall (D-078),
    # which no width beats, and it has spent channel under the FPGA to get
    # there.  Two walls in series; removing the first moves the failure to the
    # second.  Kept as a capability for a board whose second wall is not
    # absolute.
    if neck_in_fields:
        from bdgen.layout import fanout as _fo
        _fields, _fnotes = _fo.detect_ball_fields(ctx, layout, grid,
                                                   _fo.FanoutOptions())
        for _f in _fields:
            m = _f.pitch
            x0 = _f.x0 - 0.5 * _f.pitch - m
            y0 = _f.y0 - 0.5 * _f.pitch - m
            x1 = _f.x0 + (_f.ni - 0.5) * _f.pitch + m
            y1 = _f.y0 + (_f.nj - 0.5) * _f.pitch + m
            ya_, xa_ = grid.cell_of(min(x0, x1), min(y0, y1))
            yb_, xb_ = grid.cell_of(max(x0, x1), max(y0, y1))
            ya_, xa_ = max(0, ya_), max(0, xa_)
            yb_, xb_ = min(grid.ny - 1, yb_), min(grid.nx - 1, xb_)
            grid.neck[ya_:yb_ + 1, xa_:xb_ + 1] = True
        if _fields:
            res.notes.append(
                "neck-down zones over %s: %d cells; nets wider than %.4f mm "
                "run at that width there (span %d instead of their own)"
                % (", ".join(f.ref for f in _fields), int(grid.neck.sum()),
                   grid.neck_mm, grid.neck_span))

    # -- per-class trace width ------------------------------------------
    # ``trace_mm`` is the grid's width -- what the lattice was sized for and
    # what every net falls back to.  ``class_widths`` overrides it per net
    # class with the impedance plan's geometry, and each override costs that
    # net a wider reservation (RouteGrid.half_span).  Both numbers are
    # reported, so a completion figure can never be read without knowing
    # which widths produced it.
    cw = dict(class_widths or {})
    cl = dict(class_layers or {})
    cg_gap = dict(class_gaps or {})
    # Built whenever the plan declares gaps, *not* only when the surcharge is
    # on: the coupling figure has to be measurable with the treatment off, or
    # the A/B has no baseline. Ordering and cost are gated on `off_pair`
    # below; this is only the inventory and the metric.
    pairs = diff_pairs(ctx.design, ctx.routable_nets) if cg_gap else {}
    gap_of = {}
    net_width = {}
    span_of = {}
    ospan_of = {}
    layer_of = {}
    for name in ctx.routable_nets:
        _n = ctx.design.nets.get(name)
        _cls = (_n.net_class if _n else "") or "default"
        # A per-net width wins over its class: the class says what impedance
        # the net wants, the net says what current it has to carry, and only
        # one of those can be satisfied by one number.  Current wins, because
        # a rail too narrow for its load is a thermal failure and a rail wider
        # than its impedance plan is a rail whose impedance nobody specified.
        w = max(cw.get(_cls, trace_mm), (net_widths or {}).get(name, 0.0))
        net_width[name] = w
        span_of[name] = grid.half_span(w)
        ospan_of[name] = grid.half_span_obstacle(w) if obstacle_span else -1
        layer_of[name] = cl.get(_cls, -1)
        gap_of[name] = cg_gap.get(_cls)
    if cl and cost.off_layer:
        _byl = collections.Counter(layer_of.values())
        for L, n in sorted(_byl.items()):
            res.notes.append(
                "layer preference %s: %d nets (surcharge %.2f/step)"
                % ("none" if L < 0 else grid.layer_name[L], n, cost.off_layer))
    if cw:
        _by_w = {}
        for name, w in net_width.items():
            _by_w.setdefault((w, span_of[name]), []).append(name)
        for (w, sp), names in sorted(_by_w.items()):
            res.notes.append("width %.4f mm (%d cells wide): %d nets"
                             % (w, 2 * sp + 1, len(names)))

    # -- fine-pitch escape, before any searching ------------------------
    # This runs first because it is not a search: a ball's first hop off the
    # package is fixed geometry, and every cell the router claims before it is
    # decided is a cell the escape may need.  See bdgen.layout.fanout for why
    # the grid cannot find these itself.
    # ``plane_vias_first`` moves the pad-to-plane stage ahead of the search,
    # which is the opposite of the default and a real trade rather than a fix.
    # Default order costs the router nothing and costs the power distribution
    # 169 pads, 82 of them to traces sitting in a 64 um band where they are
    # legal and the via is not. This order reserves the site first. Measured
    # both ways in D-051.
    pv_pre = None
    if plane_vias_first and plane_vias is not None and plane_vias is not False:
        from bdgen.layout import planevia as planevia_mod
        import dataclasses as _dc
        pv_opts0 = (planevia_mod.PlaneViaOptions() if plane_vias is True
                    else plane_vias)
        if plane_vias_first == "balls":
            # Only the ball fields: a supply ball's via can stand in exactly
            # one place, its own pad, and every signal trace routed under it
            # takes that place for good -- 164 U1 balls and 32 U7 balls on
            # one build had no legal site left (D-083).  An SMD pad can still
            # find a stub site afterwards, so those wait for the post-route
            # pass and cost the router nothing.
            from bdgen.layout import fanout as _fo
            _fields, _n = _fo.detect_ball_fields(ctx, layout, grid,
                                                 _fo.FanoutOptions())
            pv_opts0 = _dc.replace(pv_opts0,
                                   refs=tuple(f.ref for f in _fields))
        pv_pre = planevia_mod.plan(grid, stack, ctx, layout, RouteResult(),
                                   pv_opts0)
        claimed = planevia_mod.claim_on_grid(grid, pv_pre)
        # (`merge` below carries the stage's notes; extending here too printed
        # every plane-via line twice)
        res.notes.append(
            "plane vias planned BEFORE routing: %d placed, %d claimed on the "
            "grid, %d pad(s) with no legal site"
            % (len(pv_pre.vias), claimed, len(pv_pre.skipped)))
        planevia_mod.merge(res, pv_pre)
        layout.provenance.setdefault("plane_vias", pv_pre.summary())

    fan = None
    fan_pre = None
    _fan_opts = None
    if fanout is not None and fanout is not False:
        from bdgen.layout import fanout as fanout_mod
        import dataclasses as _dc
        _fan_opts = (fanout_mod.FanoutOptions() if fanout is True else fanout)
        if fanout_upfront_refs:
            # Some ball fields get their escapes before any net routes: a
            # small BGA whose signal balls' via sites are otherwise taken by
            # the first nets routed under it (all 16 U7 failures on the
            # 61.32% grid were that, D-083).  The remaining fields stay on
            # the staged schedule below.
            _pre = _dc.replace(_fan_opts, refs=tuple(fanout_upfront_refs))
            fan_pre = fanout_mod.plan(grid, ctx, layout, opts=_pre, rank=rank)
            res.notes.extend(fan_pre.notes)
            res.notes.append("fanout upfront for %s: %d escape(s) before "
                             "any net routed" % (", ".join(fanout_upfront_refs),
                                                 len(fan_pre.escapes)))
            _fields, _fn = fanout_mod.detect_ball_fields(ctx, layout, grid,
                                                         _fan_opts)
            _rest = tuple(f.ref for f in _fields
                          if f.ref not in fanout_upfront_refs)
            if _rest:
                _fan_opts = _dc.replace(_fan_opts, refs=_rest)
            else:
                fan, fan_pre = fan_pre, None
        if fan is None and not fanout_after:
            fan = fanout_mod.plan(grid, ctx, layout, opts=_fan_opts,
                                  rank=rank)
            res.notes.extend(fan.notes)

    # Nets the context excluded as planes that the stackup does not pour must
    # be routed, or they get no copper at all. See unpoured_plane_nets.
    #
    # They need a real entry in `rank`, not a default supplied at each use:
    # `_order_nets` was given one and `_victims` reads `rank[name]` directly,
    # so the first rail to need a rip-up raised KeyError. Their own class is
    # the honest rank -- these are supply rails and `CRITICALITY` puts "power"
    # last for a reason (a short local feed tolerates a detour). What was
    # broken was that they were never attempted, not the order they are
    # attempted in.
    unpoured = unpoured_plane_nets(ctx, stack)
    _cls = {c: i for i, c in enumerate(CRITICALITY)}
    for _n in unpoured:
        _net = ctx.design.nets.get(_n)
        rank.setdefault(_n, _cls.get(
            (_net.net_class if _net else "") or "power", _cls["power"]))
    if unpoured:
        res.notes.append(
            "%d net(s) excluded from routing as planes but poured by no "
            "layer, so routed as ordinary nets: %s"
            % (len(unpoured), ", ".join("%s (%d pads)" % kv
                                        for kv in sorted(
                                            unpoured.items(),
                                            key=lambda kv: -kv[1]))))
    # The width tables were built over `ctx.routable_nets`, which by
    # definition excludes plane nets -- so an unpoured plane net had no entry
    # and `_segments` fell back to the grid's trace width. On this board that
    # was VIN_12V: 3000 mA budgeted, 25 pads, no plane pouring it, emitted at
    # 0.10 mm, which carries 0.61 A. The rail the whole supply arrives on was
    # the one net the width logic could not see.
    for _n in unpoured:
        _net = ctx.design.nets.get(_n)
        _c = (_net.net_class if _net else "") or "power"
        _w = max(cw.get(_c, trace_mm), (net_widths or {}).get(_n, 0.0))
        net_width[_n] = _w
        span_of[_n] = grid.half_span(_w)
        ospan_of[_n] = grid.half_span_obstacle(_w) if obstacle_span else -1
        layer_of.setdefault(_n, cl.get(_c, -1))
        gap_of.setdefault(_n, cg_gap.get(_c))

    # Ordering the hub's chip-to-chip links ahead of everything measured
    # -2 nets and then -3, on two configurations: reordering moves no copper
    # out of the corridors, and the corridors are what is short (D-086).  The
    # tier is kept because it is the right question to ask of a different
    # board, and off because on this one it is not the answer.
    tier = None
    if hub_first:
        _hub = hub_ref(ctx)
        _major = major_parts(ctx)
        tier = _hub_tier(ctx, _hub, _major)
        _n = collections.Counter(tier.values())
        res.notes.append(
            "hub-first order on %s (%d functional part(s)): %d net(s) %s to a "
            "chip, %d %s to support, %d chip to chip, %d local"
            % (_hub, len(_major), _n.get(0, 0), _hub, _n.get(1, 0), _hub,
               _n.get(2, 0), _n.get(3, 0)))
    order = _order_nets(ctx, grid, rank, extra=tuple(unpoured),
                        pairs=(pairs if cost.off_pair else None),
                        order_by=order_by, pairs_first=pairs_first,
                        tier=tier)
    if pairs and cost.off_pair:
        res.notes.append(
            "%d differential pairs routed partner-first, coupling surcharge "
            "%.2f/step off the pair spacing"
            % (len(pairs) // 2, cost.off_pair))

    # reference plane per grid layer, and the ground net the stitches belong to
    refs = [nearest_reference(stack, i) for i in grid.layer_index]
    res.notes.append(
        "reference planes: " + ", ".join(
            "%s -> %s" % (n.strip(), r or "none")
            for n, r in zip(grid.layer_name, refs)))
    gnd = _ground_net(ctx)
    if gnd is None:
        res.notes.append(
            "no ground plane net found; return-path stitch vias are recorded "
            "with an empty net name")

    # ``preroute`` supplies finished paths for some nets -- see
    # :mod:`bdgen.layout.negotiate`, which produces them by negotiated
    # congestion.  They are committed first and as a block, because a
    # negotiated set is legal *as a set*: interleaving them with greedy nets
    # would let a greedy net take a cell one of them is counting on, and the
    # guarantee would be gone.  Everything after the commit -- geometry,
    # stitch vias, via-in-pad counting, the fanout merge -- is the ordinary
    # path, so a negotiated board is emitted by exactly the code that emits
    # every other board here.
    #
    # Nets the negotiation could not place are simply absent and get routed
    # greedily below, rip-up included.  That makes this a hybrid rather than a
    # replacement, and it can only add nets to a legal set.
    pre = dict(preroute or {})
    pre_rejected = []
    npre = 0
    if pre:
        order = ([n for n in order if n in pre]
                 + [n for n in order if n not in pre])
        npre = len(pre)
        res.notes.append("preroute: %d net(s) supplied by negotiation" % npre)
    queue = list(order)
    tries = {n: 0 for n in order}
    # Stitch vias carry the *ground* net name, because that is the net they
    # tie -- so ``_forget`` cannot find them by name when their signal net is
    # ripped up.  Their positions are tracked here instead.  Without this they
    # accumulated: a board with 343 signal vias reported 290 stitch vias, some
    # of them for layer changes that no longer existed.
    stitches = {}
    #: cells that already carry a stitch via, so a second transition through
    #: the same point reuses it instead of drilling again
    stitch_cells = set()
    ripped_total = 0
    routed = set()
    failed_reason = {}
    via_in_pad = 0
    stitch_missing = 0

    # Deferred fanout.  The stage commits its escape vias and their keepouts
    # to the grid, so running it before the search costs the classes at the
    # top of CRITICALITY the empty board they would otherwise route across --
    # `ddr4_clk` goes 6/6 to 1/6, measured on two seeds (D-063, D-070). But
    # the same stage is what the fine-pitch packages need: 91 of 193 failures
    # name five of them, and `ddr4_data` goes 3/18 to 11/18 with it on.
    #
    # Those are not in conflict if the stage runs *between* them. `fanout_after`
    # names the last class to be attempted on a clean grid; the escapes are
    # planned once the queue moves past it, so the critical classes keep their
    # empty board and everything after gets its escapes.
    _fan_rank = -1
    if fanout_after and _fan_opts is not None:
        _crit = {c: i for i, c in enumerate(CRITICALITY)}
        _fan_rank = _crit.get(fanout_after, -1)

    final_left = final_passes
    budget = max_expansions
    #: nets re-tried below their class width; reported, never silent
    relaxed = set()
    n_pocket = 0
    in_final = False
    #: rip-up budget, extended when the final pass opens.  Without this the
    #: final pass has none: the main loop spends about 162 of `max_ripups`
    #: 150 (81 events, two victims each), so `ripped_total < max_ripups` was
    #: already false and every wall-targeted eviction was skipped in silence
    #: -- which is why the first two attempts at this measured byte-identical
    #: to the control (D-090).
    ripup_cap = max_ripups
    while True:
        if not queue:
            # Final pass: every net that failed gets one more attempt on the
            # *finished* grid, without rip-up.  A net fails in order against
            # the grid as it was at its turn; later nets then rip up, re-route
            # and release cells, and by the end 12 of 17 nets that a
            # replay found a legal path for had simply been asked too early
            # (D-083, subagent reach classification).  Measured: see the
            # `final_passes` row in D-083.
            again = ([n for n in order if n in res.failed_nets]
                     if final_left > 0 else [])
            if not again:
                break
            final_left -= 1
            in_final = True
            if final_ripup:
                ripup_cap = max(ripup_cap, ripped_total) + final_ripups
            for n in again:
                # Rip-up is allowed again here, and only here.  A net fails
                # mid-route against a board that is still half empty, so at
                # that moment it has no pocket to read -- measured: the
                # pocket walk closed for 0 of ~120 failures at failure time
                # and for 16 of 40 on the finished grid.  The wall exists at
                # the end, so that is where a wall-targeted eviction belongs.
                tries[n] = 0 if final_ripup else rip_up_attempts
            # ... and, for the classes whose width is nominal, at the grid's
            # own width.  The net has already failed at its proper width on
            # this exact board, so the choice is a necked trace or no trace.
            if relax_width:
                _rx = 0
                for n in again:
                    _net = ctx.design.nets.get(n)
                    _c = (_net.net_class if _net else "") or "default"
                    if _c not in relax_classes:
                        continue
                    if net_width.get(n, trace_mm) <= trace_mm + 1e-9:
                        continue
                    net_width[n] = trace_mm
                    span_of[n] = grid.half_span(trace_mm)
                    ospan_of[n] = (grid.half_span_obstacle(trace_mm)
                                   if obstacle_span else -1)
                    relaxed.add(n)
                    _rx += 1
                if _rx:
                    res.notes.append(
                        "final pass: %d net(s) of class %s re-tried at the "
                        "grid's %.4f mm instead of their class width -- a "
                        "necked trace or none" % (_rx, "/".join(relax_classes),
                                                  trace_mm))
            queue = again
            # The final pass is the one place a big search budget is worth
            # its time.  Raising `max_expansions` for the *whole* route is a
            # measured non-event (D-069, and 1M re-measured at +1 net) --
            # every net simply takes a more expensive path and the board
            # fills the same.  On the finished grid the question is
            # different: these nets have a legal path or they do not, and 15
            # of them needed 412k to 1.5M expansions to find one where 250k
            # found none (D-086).
            budget = max(budget, final_expansions)
            res.notes.append("final pass: retrying %d failed net(s) on the "
                             "finished grid, no rip-up" % len(again))
        name = queue.pop(0)
        if name in routed:
            continue
        if (_fan_rank >= 0 and fan is None
                and rank.get(name, 0) > _fan_rank):
            fan = fanout_mod.plan(grid, ctx, layout, opts=_fan_opts,
                                  rank=rank)
            res.notes.extend(fan.notes)
            res.notes.append(
                "fanout deferred until after class %r: %d net(s) had already "
                "routed on a clean grid" % (fanout_after, len(routed)))
        nr = pre.pop(name, None)
        why = None
        if nr is not None and not preroute_legal(grid, name, nr):
            # Its cells were free when the negotiation chose them and are not
            # now -- usually because an earlier preroute net's via keepout
            # landed on them.  Drop the suggestion and route it properly.
            pre_rejected.append(name)
            nr = None
        if nr is None:
            couple, couple_cost = None, 0.0
            mate = pairs.get(name)
            if (cost.off_pair and mate is not None and mate in routed
                    and gap_of.get(name)):
                # Only the *second* half of a pair gets a coupling mask, and
                # only once the first is actually committed.  The annulus is
                # built from the partner's claimed cells at the pair's
                # centre-to-centre spacing, quantised to the lattice -- so the
                # gap the board gets is the lattice's, not the plan's, and the
                # difference is reported rather than assumed away.
                couple = _pair_mask(grid, mate,
                                    net_width.get(name, trace_mm),
                                    gap_of[name])
                if couple is not None:
                    couple_cost = cost.off_pair
            nr, why = route_net(grid, name, ctx.net_pads[name], cost=cost,
                                window_mm=window_mm,
                                window_scale=window_scale,
                                max_expansions=budget,
                                span=span_of.get(name, 0),
                                pref_layer=layer_of.get(name, -1),
                                couple=couple, couple_cost=couple_cost,
                                # A differential pair does not neck.  The
                                # neck lets a wide net through a ball field
                                # at the grid's width, and for a pair that
                                # buys the two halves room to separate: the
                                # coupling mask is built at the pair's own
                                # spacing, and a necked half no longer fits
                                # it.  Measured: with pairs necking too,
                                # completion 56.58% and coupling 43% of
                                # routed pair length; without, see D-086.
                                # A pair that is not coupled is not at its
                                # differential impedance, which is the whole
                                # reason it has a class.
                                neck_span=(grid.neck_span
                                           if (neck_in_fields
                                               and name not in pairs)
                                           else -1),
                                obs_span=ospan_of.get(name, -1))
        if nr is None:
            walls = None
            if pocket_ripup and in_final:
                walls = pocket_walls(grid, ctx, name,
                                     grid.net_id.get(name, NO_NET),
                                     span_of.get(name, 0),
                                     ospan_of.get(name, -1),
                                     grid.neck_span if neck_in_fields else -1)
                if walls:
                    n_pocket += 1
            victims = _victims(grid, ctx, name, rank, routed,
                               victims_per_attempt, walls=walls)
            if (tries[name] < rip_up_attempts and victims
                    and ripped_total < ripup_cap):
                tries[name] += 1
                for v in victims:
                    grid.rip_up(v)
                    routed.discard(v)
                    _forget(res, v, stitches)
                    ripped_total += 1
                res.notes.append(
                    "ripped up %s to retry %s (attempt %d)"
                    % (", ".join(victims), name, tries[name]))
                # The victims go back immediately behind the net they made
                # room for, not at the end of the queue.  Sending them to the
                # end was measurably worse than not ripping up at all -- 43.7%
                # completion against 48.6% -- because by the time their turn
                # came round the rest of the board had taken the space they
                # had just been evicted from, so a rip-up traded one failure
                # for two.
                queue.insert(0, name)
                for v in reversed(victims):
                    if v not in queue:
                        queue.insert(1, v)
                continue
            failed_reason[name] = why or "unrouted"
            if name not in res.failed_nets:
                res.failed_nets.append(name)
            continue

        # commit: grid first, then geometry
        grid.commit(name, nr.cells,
                    [(gy, gx) + grid.via_type_for(la, lb)
                     for gy, gx, la, lb in nr.vias],
                    span=span_of.get(name, 0))
        routed.add(name)
        if name in res.failed_nets:
            res.failed_nets.remove(name)
        res.routed_nets.append(name)

        segs = _segments(grid, name, nr, net_width.get(name, trace_mm))
        res.segments.extend(segs)
        res.net_length[name] = round(sum(s.length for s in segs), 3)
        nvia = 0
        for gy, gx, la, lb in nr.vias:
            x, y = grid.xy_of(gy, gx)
            # Emitted as a THROUGH via, whatever two layers the path changed
            # between.  The grid model is a through-via model -- `via_window`
            # requires the cell legal on every layer and `place_via_copper`
            # claims every layer -- so the copper this reserves is a through
            # via's.  Writing the span as (la, lb) made KiCad read F.Cu-In2.Cu
            # as a *blind* via and In2.Cu-In7.Cu as a *buried* one: 791 of the
            # shipping board's 1716 vias, on a board whose fab rule file is
            # PCBWay's standard tier, which makes neither. The stackup declares
            # no blind or buried technology; until it does, every via is what
            # the grid said it was (D-080).
            vlo, vhi = grid.via_type_for(la, lb)
            res.vias.append(Via(name, round(x, 4), round(y, 4), via_drill_mm,
                                via_pad_mm, grid.layer_name[vlo],
                                grid.layer_name[vhi], "signal"))
            nvia += 1
            if grid.base_occ[la, gy, gx] != -1:
                via_in_pad += 1
            if refs[la] and refs[lb] and refs[la] != refs[lb]:
                site = _stitch_site(grid, gy, gx, STITCH_NET)
                if site is None:
                    stitch_missing += 1
                    res.notes.append(
                        "%s changes %s -> %s at (%.2f, %.2f) mm, references "
                        "%s -> %s differ, and no legal stitch via site was "
                        "free: the return current has no path at this "
                        "transition"
                        % (name, grid.layer_name[la].strip(),
                           grid.layer_name[lb].strip(), x, y,
                           refs[la], refs[lb]))
                elif site in stitch_cells:
                    # A stitch via is already standing here, so the return
                    # path this transition needs exists and a second barrel
                    # in the same hole is a duplicate drill.
                    #
                    # It is reachable because every stitch via carries the same
                    # pseudo-net, `STITCH_NET`, and the grid lets a via of a
                    # net sit inside that net's own keepout -- correctly, for
                    # a real net. Measured on the shipped board: 13 sites with
                    # two stitch vias and one with four, reported by KiCad as
                    # `holes_co_located` (GND 34) at warning severity.
                    stitches.setdefault(name, set()).add(
                        tuple(round(v, 4) for v in grid.xy_of(*site)))
                else:
                    sy, sx = site
                    stitch_cells.add(site)
                    grid.place_via_copper(sy, sx, STITCH_NET,
                                          grid.claims[name])
                    vx, vy = grid.xy_of(sy, sx)
                    res.vias.append(Via(
                        gnd or "", round(vx, 4), round(vy, 4), via_drill_mm,
                        via_pad_mm, grid.layer_name[0], grid.layer_name[-1],
                        "stitch"))
                    stitches.setdefault(name, set()).add(
                        (round(vx, 4), round(vy, 4)))
        res.net_vias[name] = nvia
        if verbose:
            print("routed %-24s %7.2f mm %2d vias" % (
                name, res.net_length[name], nvia))

    if pre_rejected:
        res.notes.append(
            "preroute: %d of %d suggested path(s) no longer legal at commit "
            "time and were re-routed normally" % (len(pre_rejected), npre))
    res.failed_nets = [n for n in order if n not in routed]

    # -- fanout copper, for the nets that actually connected ------------
    # Merged here rather than emitted up front for two reasons.  A rip-up
    # deletes a net's geometry by name (``_forget``) and would take the
    # dogbone with it, and a via whose only copper is a top-layer stub -- what
    # an escape on a net that then failed to route amounts to -- is a dangling
    # via, a defect on the board rather than a partial result.  The grid
    # reservation was still spent on those nets, which is recorded.
    if fan_pre is not None:
        fan = _merge_fanout(fan, fan_pre)
    if fan is not None:
        kept_s = kept_v = 0
        for name, (segs, vias) in sorted(fan.by_net.items()):
            if name not in routed:
                continue
            res.segments.extend(segs)
            res.vias.extend(vias)
            res.net_length[name] = round(
                res.net_length.get(name, 0.0) + sum(s.length for s in segs), 3)
            res.net_vias[name] = res.net_vias.get(name, 0) + len(vias)
            kept_s += len(segs)
            kept_v += len(vias)
        dropped = sum(len(v) for n, (_s, v) in fan.by_net.items()
                      if n not in routed)
        res.notes.append(
            "fanout: %d dogbone segment(s) and %d escape via(s) emitted for "
            "routed nets; %d escape via(s) reserved for nets that failed "
            "anyway and were therefore not emitted (a via with copper on one "
            "layer only is a dangling via, not a partial escape)"
            % (kept_s, kept_v, dropped))
        layout.provenance.setdefault("fanout", fan.summary())

    # -- pad-to-plane vias, last, on the space the router did not take ----
    # A plane net is not routed and never enters `completion`, so without this
    # every SMD pad of GND and every supply rail sat over its own pour with no
    # copper joining the two -- 21 pads board-wide were electrically in their
    # plane and nothing reported it.  See bdgen.layout.planevia.
    # Whatever lanes are still held belong to nets that failed; they have
    # nothing left to protect and would only block the plane vias.
    grid.release_lanes()

    if (plane_vias is not None and plane_vias is not False
            and (pv_pre is None or plane_vias_first == "balls")):
        from bdgen.layout import planevia as planevia_mod
        pv_opts = (planevia_mod.PlaneViaOptions() if plane_vias is True
                   else plane_vias)
        pv = planevia_mod.plan(grid, stack, ctx, layout, res, pv_opts)
        planevia_mod.merge(res, pv)
        layout.provenance.setdefault("plane_vias", pv.summary())

    if n_pocket:
        res.notes.append(
            "pocket rip-up: %d failure(s) had a sealed terminal, and their "
            "victims were chosen from the nets lining the pocket rather than "
            "from the bounding box" % n_pocket)
    _rn = sorted(n for n in relaxed if n in routed)
    if _rn:
        res.notes.append(
            "%d net(s) routed BELOW their class width and are not at their "
            "nominal impedance: %s" % (len(_rn), ", ".join(_rn[:24])))
    for n in res.failed_nets:
        res.notes.append("FAILED %s (%s): %s" % (
            n, ctx.design.nets[n].net_class,
            failed_reason.get(n, "ripped up and not re-routed")))

    if via_in_pad:
        res.notes.append(
            "%d of %d signal vias sit inside a pad.  At 0.8 mm ball pitch and "
            "this grid pitch there is no free cell between neighbouring balls "
            "on the top layer, so an interior ball can only leave the top "
            "layer through its own pad.  These need via-in-pad plating, which "
            "examples/alpha15/alpha15_layout.yaml declares (D-024).  %s"
            % (via_in_pad, sum(1 for v in res.vias if v.kind == "signal"),
               "They are the router's own fallback and are additional to the "
               "escape vias bdgen.layout.fanout placed deliberately."
               if fan is not None else
               "A dogbone escape generated before the grid router runs is the "
               "designed alternative -- see bdgen.layout.fanout, which this "
               "run did not use."))
    if stitch_missing:
        res.notes.append(
            "%d layer change(s) crossed a reference-plane boundary with no "
            "stitch via placed" % stitch_missing)
    if cl:
        comp = layer_compliance(res.segments, ctx.design, cl, grid.layer_name)
        on = sum(v[0] for v in comp.values())
        tot = sum(v[1] for v in comp.values())
        res.notes.append(
            "impedance layer compliance %.0f%% of classed length (%s)"
            % (100.0 * on / tot if tot else 0.0,
               ", ".join("%s %.0f%%" % (c, 100.0 * v[0] / v[1])
                         for c, v in sorted(comp.items()) if v[1])))
        layout.provenance.setdefault("route", {})
    if pairs:
        # Intra-pair skew, from the router's own net_length. Reported beside
        # coupling because the two are independent: a pair can run beside its
        # partner for its whole length and still arrive several millimetres
        # apart, and this board does -- median 3.53 mm against a budget nearer
        # 0.75 mm for LVDS. Nothing here *matches* lengths; making the number
        # visible is the honest half of not having that feature (D-067).
        _sk = []
        for _a, _b in pairs.items():
            if _a < _b:
                la = res.net_length.get(_a)
                lb = res.net_length.get(_b)
                if la and lb:
                    _sk.append(abs(la - lb))
        if _sk:
            _sk.sort()
            res.notes.append(
                "intra-pair skew over %d routed pairs: median %.2f mm, "
                "worst %.2f mm, %d within 0.5 mm -- NOT length matched"
                % (len(_sk), _sk[len(_sk) // 2], _sk[-1],
                   sum(1 for v in _sk if v <= 0.5)))
        pg, pt = pair_coupling(res, grid, pairs, net_width, gap_of)
        res.notes.append(
            "differential coupling %.0f%% of routed pair length (%d of %d "
            "cells beside their partner at the pair spacing)"
            % (100.0 * pg / pt if pt else 0.0, pg, pt))
    res.notes.append(
        "completion %.1f%% -- %d of %d routable nets, %.1f mm of trace, "
        "%d signal vias, %d stitch vias, %d plane vias"
        % (100.0 * res.completion, len(res.routed_nets),
           len(res.routed_nets) + len(res.failed_nets),
           sum(s.length for s in res.segments),
           sum(1 for v in res.vias if v.kind == "signal"),
           sum(1 for v in res.vias if v.kind == "stitch"),
           sum(1 for v in res.vias if v.kind == "plane")))

    layout.routes = res
    layout.stage = "routed"
    layout.provenance["route"] = {
        "grid": [grid.nx, grid.ny, grid.nl],
        "pitch_mm": round(grid.pitch, 4),
        "trace_mm": trace_mm,
        "class_widths": dict(cw),
        "class_layers": {k: grid.layer_name[v] for k, v in cl.items()
                         if 0 <= v < grid.nl},
        "off_layer_cost": cost.off_layer,
        "off_pair_cost": cost.off_pair,
        "net_widths": dict(net_widths or {}),
        "order_by": order_by,
        "pairs_first": pairs_first,
        "fanout_after": fanout_after,
        "neck_in_fields": neck_in_fields,
        "reserve_lanes": reserve_lanes,
        "obstacle_span": obstacle_span,
        "final_passes": final_passes,
        "final_expansions": final_expansions,
        "hub_first": hub_first,
        "relax_width": relax_width,
        "pocket_ripup": pocket_ripup,
        "final_ripup": final_ripup,
        "final_ripups": final_ripups,
        "fanout_upfront_refs": list(fanout_upfront_refs),
        "via_radius_cells": grid.via_radius,
        "via_types": [(grid.layer_name[a], grid.layer_name[b])
                      for a, b in grid.via_types],
        "neck_cells": int(grid.neck.sum()),
        "diff_pairs": len(pairs) // 2,
        "layer_compliance": {
            c: round(100.0 * v[0] / v[1], 1)
            for c, v in layer_compliance(res.segments, ctx.design, cl,
                                         grid.layer_name).items() if v[1]},
        "clearance_mm": clearance_mm,
        "via_cost": cost.via,
        "turn_cost": cost.turn,
        "off_axis_cost": cost.off_axis,
        "ripped_up": ripped_total,
        "via_in_pad": via_in_pad,
        "stitch_missing": stitch_missing,
    }
    res.grid = grid
    return res


# -- helpers ---------------------------------------------------------------

def _ground_net(ctx):
    for name in sorted(ctx.plane_nets):
        if "GND" in name.upper() or name.upper() in ("VSS", "EARTH"):
            return name
    return None


def unpoured_plane_nets(ctx, stack) -> dict:
    """``{net: pad count}`` for nets the context excludes that nothing pours.

    **This is the hole that let eight power rails off the board.**
    ``LayoutContext`` classifies a net as a plane net on its *name and size*
    alone -- ``len(pads) >= PLANE_NET_NODES and (looks_like_power or
    looks_like_ground)`` -- and it is stackup-agnostic by design, so it cannot
    know whether any layer actually pours what it just excluded from routing.

    On the ALPHA15 it excluded 13 nets and the stackup pours 5.  The other
    eight got neither a pour nor a route and carry **no copper at all**:

        VDD_1V2_DDR   57 pads     the DDR4 core supply
        VDD_5V0_ADC   40
        VDD_3V3_CLK   27
        VDD_5V0       22
        VDD_N3V3_EXP  20
        VDD_1V0_PHY   19          the Ethernet PHY core
        VDD_2V5_ADC   16
        VDD_3V3_DAC   15

    216 pads.  Nothing reported it: ``RouteResult.completion`` excludes plane
    nets deliberately ("a plane net is not a routable net"), KiCad's
    ``unconnected_items`` saturates at 499 so it read the same on this board as
    on an empty one, and no check compared "skipped as poured" against
    "actually poured".
    """
    from bdgen.layout.planevia import plane_nets as poured_nets
    poured = set(poured_nets(stack))
    out = {}
    for name in sorted(getattr(ctx, "plane_nets", ())):
        if name in poured:
            continue
        pads = ctx.net_pads.get(name)
        if pads and len({p.ref for p in pads}) >= 2:
            out[name] = len(pads)
    return out


def diff_pairs(design, nets) -> dict:
    """``{net: partner}`` for every complete ``_P``/``_N`` pair among ``nets``.

    Name-based, because that is how this design declares them and the netlist
    carries nothing else.  Both halves must be present and routable: half a
    pair has no partner to couple to, and treating it as one would order the
    queue around a relationship that does not exist.
    """
    have = set(nets)
    out = {}
    for n in have:
        if n.endswith("_P"):
            partner = n[:-2] + "_N"
            if partner in have:
                out[n] = partner
                out[partner] = n
    return out


#: How nets are ordered *within* a criticality class.
#:
#: "short" -- shortest estimated span first, which is what this router has
#: always done. "long" -- longest first, the opposite, and the usual
#: autorouter intuition: a long net crossing the board has few alternatives
#: and should take its channel while the board is empty, whereas a short local
#: net can find a way round later. "pins" -- most pads first, on the same
#: reasoning applied to fanout rather than distance.
#:
#: Which is right is a measurement, not a principle: see D-073.
ORDER_MODES = ("short", "long", "pins")


#: Reference-designator prefixes that are never a "functional chip": a
#: connection to one of these is local support, whatever its net class.
_SUPPORT_PREFIX = ("C", "R", "L", "FB", "D", "TP", "Y", "SW", "JP")


def major_parts(ctx, min_pads: int = 8) -> set:
    """Refs that are functional chips rather than support parts.

    Pad count, not the reference prefix, is the test that matters -- a
    connector with 40 contacts is a functional endpoint and an eight-pin
    regulator is too -- but a two-terminal passive with a big pad is not, so
    the prefix rules those out first.
    """
    out = set()
    for ref, g in ctx.geom.items():
        head = "".join(ch for ch in ref if ch.isalpha())
        if head in _SUPPORT_PREFIX:
            continue
        if sum(1 for q in g.pads if q.electrical) >= min_pads:
            out.add(ref)
    return out


def hub_ref(ctx) -> str:
    """The part with the most electrical pads -- the board's hub."""
    best, n_best = "", -1
    for ref, g in ctx.geom.items():
        n = sum(1 for q in g.pads if q.electrical)
        if n > n_best:
            best, n_best = ref, n
    return best


def _hub_tier(ctx, hub: str, major: set) -> dict:
    """``{net: tier}``, 0 = hub to another chip ... 3 = purely local.

    Tier 1 (hub to a support part) sits ahead of tier 2 (chip to chip without
    the hub) deliberately: a hub pad's escape site is the scarcest thing on
    this board, and it is taken by whatever routes over it first, so every
    hub net wants to be early whatever is on its far end.
    """
    tier = {}
    for name in ctx.routable_nets:
        refs = {pd.ref for pd in ctx.net_pads.get(name, ())}
        if hub in refs:
            others = refs - {hub}
            tier[name] = 0 if (others & major) else 1
        elif len(refs & major) >= 2:
            tier[name] = 2
        else:
            tier[name] = 3
    return tier


def _order_nets(ctx, grid: RouteGrid, rank: dict, extra=(),
                pairs: dict = None, order_by: str = "short",
                pairs_first: bool = False, tier: dict = None) -> list:
    """Criticality first, then shortest estimated span first.

    The span is the half-perimeter of the net's pads at their *placed*
    positions, so it is the same quantity the placer optimised -- which keeps
    the router's ordering decision readable against the placement metrics
    rather than against a separate estimate.

    ``pairs`` pulls the second half of a differential pair to immediately
    behind the first, wherever the first lands.  Without it the two halves are
    ordered independently by span -- which for a pair is nearly the same
    number, so they end up near each other but with other nets in between, and
    by the time the second is attempted the channel beside the first is taken.
    Measured on this board with no pair handling at all: **11.8%** of routed
    pair length ran beside its partner at the class gap.
    """
    nets = list(ctx.routable_nets) + [n for n in extra
                                      if n not in ctx.routable_nets]
    spans = {}
    for name in nets:
        xs, ys = [], []
        for pd in ctx.net_pads[name]:
            p = grid.layout.placements.get(pd.ref)
            if p is None:
                continue
            px, py = ctx.pad_xy(p, pd)
            xs.append(px)
            ys.append(py)
        spans[name] = ((max(xs) - min(xs)) + (max(ys) - min(ys))
                       if xs else 0.0)
    # A differential pair is the most constrained thing on the board: two
    # traces that have to stay a fixed distance apart for their whole length,
    # so the second half needs a channel beside the first rather than any
    # channel at all. `pairs_first` lifts every pair ahead of every
    # single-ended net regardless of class -- most of them already sort early
    # because `lvds` and `sgmii` are near the top of CRITICALITY, but the
    # `default`-class pairs sort near the bottom, behind 230 ordinary nets.
    bump = {}
    if pairs_first and pairs:
        for n in pairs:
            bump[n] = -1
    for n in nets:
        rank[n] = rank.get(n, 0)
    # The hub tier outranks class criticality, and that is the point: a
    # `default`-class FPGA-to-DAC line is worth more of this board than a
    # `ddr4_addr` line the DDR chip shares with its own terminator, because
    # the scarce resource is the corridor between the chips.  Criticality
    # still orders within a tier.
    if tier:
        key_rank = (lambda n: (tier.get(n, 3), bump.get(n, 0), rank[n]))
    else:
        key_rank = (lambda n: (bump.get(n, 0), rank[n])) if bump else (
            lambda n: rank[n])

    if order_by == "long":
        ordered = sorted(nets, key=lambda n: (key_rank(n), -spans[n], n))
    elif order_by == "pins":
        ordered = sorted(nets, key=lambda n: (key_rank(n),
                                              -len(ctx.net_pads.get(n, ())),
                                              spans[n], n))
    else:
        ordered = sorted(nets, key=lambda n: (key_rank(n), spans[n], n))
    if not pairs:
        return ordered
    out = []
    placed = set()
    for n in ordered:
        if n in placed:
            continue
        out.append(n)
        placed.add(n)
        mate = pairs.get(n)
        if mate is not None and mate not in placed and mate in spans:
            out.append(mate)
            placed.add(mate)
    return out


def _victims(grid: RouteGrid, ctx, name: str, rank: dict, routed: set,
             limit: int, walls: dict = None) -> list:
    """Least critical routed nets with copper in ``name``'s bounding box.

    Equal criticality counts as a victim, and it has to.  Restricting victims
    to *strictly* less critical nets is the obvious reading of "rip up the
    lowest-criticality nets blocking it", and on this board it produced exactly
    zero rip-ups over 325 nets -- necessarily so, because nets are attempted
    most critical first, so at the moment a net fails nothing less critical
    than it has been routed yet.  The only nets in its way are its own class
    and above.  So the rule is: never evict something *more* critical, prefer
    the least critical available, and rely on ``rip_up_attempts`` and
    ``max_ripups`` to stop two peers taking turns to evict each other.
    """
    ys, xs = [], []
    for pd in ctx.net_pads[name]:
        p = grid.layout.placements.get(pd.ref)
        if p is None:
            continue
        px, py = ctx.pad_xy(p, pd)
        gy, gx = grid.cell_of(px, py)
        ys.append(gy)
        xs.append(gx)
    if not ys:
        return []
    m = int(math.ceil(2.0 / grid.pitch))
    box = (max(min(ys) - m, 0), max(min(xs) - m, 0),
           min(max(ys) + m, grid.ny - 1), min(max(xs) + m, grid.nx - 1))
    mine = rank[name]
    out = []
    for nid in grid.occupants(box):
        other = grid.id_net.get(nid)
        if other is None or other not in routed:
            continue
        if rank.get(other, -1) < mine:
            continue
        if other == name:
            continue
        out.append(other)
    if walls:
        # Most wall first, and only among nets that actually line the pocket.
        # Criticality still gates *whether* a net may be evicted; it no longer
        # decides *which*, because the least critical net in a bounding box is
        # usually not the one holding the door shut (D-090).
        lining = [n for n in out if n in walls]
        if lining:
            lining.sort(key=lambda n: (-walls[n], -rank[n], n))
            return lining[:limit]
    out.sort(key=lambda n: (-rank[n], n))
    return out[:limit]


def _forget(res: RouteResult, net: str, stitches: dict = None) -> None:
    """Remove a ripped-up net's geometry from the result.

    Called on every rip-up so that ``RouteResult`` never carries segments for a
    net that is no longer routed.  A stale segment is not cosmetic: it is a
    claim of a connection that does not exist.
    """
    drop = (stitches or {}).pop(net, set())
    res.segments = [s for s in res.segments if s.net != net]
    res.vias = [v for v in res.vias
                if v.net != net
                and not (v.kind == "stitch" and (v.x, v.y) in drop)]
    res.net_length.pop(net, None)
    res.net_vias.pop(net, None)
    if net in res.routed_nets:
        res.routed_nets.remove(net)


def _segments(grid: RouteGrid, name: str, nr: NetRoute,
              width_mm: float) -> list:
    """Collapse cell paths into collinear segments on each layer.

    A run is also broken where it crosses into or out of a ball field, so
    the necked stretch is emitted at ``grid.neck_mm`` and the rest at the
    net's width.  The break cell is shared by both sub-runs, so the two
    segments meet end to end and KiCad sees one trace changing width, which
    is legal and ordinary.
    """
    out = []
    necking = (grid.neck_mm < width_mm - 1e-9) and bool(grid.neck.any())
    for path in nr.paths:
        run = []
        for L, gy, gx in path:
            if run and run[-1][0] != L:
                out.extend(_emit_runs(grid, name, run, width_mm, necking))
                run = []
            run.append((L, gy, gx))
        if run:
            out.extend(_emit_runs(grid, name, run, width_mm, necking))
    return out


def _emit_runs(grid: RouteGrid, name: str, run: list, width_mm: float,
               necking: bool) -> list:
    """Split one same-layer run at neck boundaries and emit each piece."""
    if not necking:
        return _emit(grid, name, run, width_mm)
    out = []
    piece = [run[0]]
    in_neck = bool(grid.neck[run[0][1], run[0][2]])
    for cell in run[1:]:
        now = bool(grid.neck[cell[1], cell[2]])
        if now != in_neck:
            if now:
                # Entering the field.  The boundary cell belongs to the
                # *narrow* piece, and the wide one stops at the cell before
                # it.  Sharing the cell with the wide piece -- which is what
                # this did -- emitted full-width copper over the first cell
                # the router had cleared under the neck's rule, and the
                # clearance the router never spent there was real: a 0.3347
                # mm `ddr4_addr` trace 0.0474 mm from a GND plane via
                # against a 0.09 mm rule (D-085).  The narrow piece starts at
                # the wide piece's last cell, so the two share a point and
                # the trace is continuous; narrow copper on a cell a wide
                # trace was allowed is legal by construction.
                out.extend(_emit(grid, name, piece, width_mm))
                piece = [piece[-1], cell]
            else:
                # Leaving it: the boundary cell stays with the narrow piece,
                # which is safe in the same direction.
                piece.append(cell)
                out.extend(_emit(grid, name, piece, grid.neck_mm))
                piece = [cell]
            in_neck = now
        else:
            piece.append(cell)
    out.extend(_emit(grid, name, piece, grid.neck_mm if in_neck else width_mm))
    return out


def _emit(grid: RouteGrid, name: str, run: list, width_mm: float) -> list:
    out = []
    if len(run) < 2:
        return out
    L = run[0][0]
    layer = grid.layer_name[L]
    start = 0
    for i in range(1, len(run)):
        if i + 1 < len(run):
            dy0 = run[i][1] - run[i - 1][1]
            dx0 = run[i][2] - run[i - 1][2]
            dy1 = run[i + 1][1] - run[i][1]
            dx1 = run[i + 1][2] - run[i][2]
            if (dy0, dx0) == (dy1, dx1):
                continue
        x0, y0 = grid.xy_of(run[start][1], run[start][2])
        x1, y1 = grid.xy_of(run[i][1], run[i][2])
        out.append(Segment(name, layer, round(x0, 4), round(y0, 4),
                           round(x1, 4), round(y1, 4), width_mm))
        start = i
    return out
