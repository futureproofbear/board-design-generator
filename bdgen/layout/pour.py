"""Copper plane pours -- the polygons that make a plane layer a plane.

Until this module existed the ALPHA15's six declared plane layers were
**bare**.  Every downstream claim was written against a capability nobody had
built: :mod:`bdgen.layout.route` says plane nets "are not routed at all, which
is correct -- they are poured", ``library/board_features`` warns that a
fiducial must stay clear in case "a plane pour reaches it", and
``examples/alpha15/alpha15_stackup.py``'s second design driver -- *every signal layer
needs a plane on both sides, or return current has nowhere to go* -- is the
reason the board has ten layers at all.  Measured on the emitted board: four of
ten layers carried copper, the six plane Gerbers were 23 757 bytes each and
held **zero** ``G36`` region fills, and the 55 365 mm2 of plane copper this
module now emits did not exist.

Three decisions are worth stating, because each had an obvious wrong answer.

**Where the pour net comes from.**  From the stackup, declared, not inferred.
:class:`bdgen.stackup.Layer` now carries a ``pour`` tuple beside its prose
``purpose``; ``Layer("L4_PWR1", "plane", "VDD_1V05 core flood", pour=
("VDD_1V05",))``.  Parsing the net out of the purpose string was the
alternative and it is exactly the defect class this project keeps finding: one
fact in two places with nothing comparing them, and a rail renamed in the
netlist silently pouring nothing.  ``Stackup.check()`` now reports a plane that
declares no pour, so the bare-plane bug cannot come back quietly.

**How a layer carrying several rails is split.**  A purpose naming three rails
("VDD_3V3 / VDD_2V5 / VDD_1V8 split") needs three regions, and the regions are
derived from where those rails' pads actually landed rather than declared as
geometry: the rail with the most pads becomes the base plane over the whole
layer, and every other rail gets the cells of a coarse grid that lie nearer to
one of *its* pads than to any of the base's -- a nearest-pad partition, cut
into rectangles and emitted as islands at higher zone priority.  KiCad's filler
then clips the base plane around the islands with the islands' own clearance,
so no polygon arithmetic here has to be trusted.

The property that matters is connectivity: a pad is at distance zero from its
own net's pad set, so **every pad of every split rail falls inside its own
net's region**.  A contiguous strip split -- the first thing tried -- does not
have that property, and on this board it orphaned more than half of each rail,
because the three rails' pad centroids sit within 5 mm of each other and all
three span the whole board.  A pour that misses its own pads is worse than no
pour, so the layout that connects them wins even though it produces more zones.

**Islands of the same net are separate zones, deliberately.**  A KiCad zone
outline cannot express a hole, and several ``(polygon ...)`` blocks in one zone
do not round-trip: written out and read back, KiCad folded a contained polygon
into a hole and dropped a disjoint one, filling 100 mm2 of a 400 mm2 request.
Same-net zones merge when filled, so one zone per rectangle is both correct and
the only form that survives the file format.

Coordinates in and out of here are **board-relative millimetres**, the frame
the placer and router work in; :mod:`bdgen.backends.kicad_pcb` adds
``BOARD_ORIGIN_MM`` when it writes the zones out, exactly as it does for
footprints and tracks.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from bdgen.layout import geometry as geo


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PourOptions:
    """The numbers a pour is built from.

    The defaults are deliberately KiCad's own conservative ones, so a design
    that has not thought about it gets something fabricable.  A design with a
    stackup and a vendor rule file should use :meth:`from_escape`, which reads
    them off the geometry the board was actually solved for.
    """

    #: zone copper to another net's copper.  Not the *signal* clearance: a
    #: plane's clearance is the antipad the escape geometry was solved with.
    clearance_mm: float = 0.2
    #: gap between a pad and the plane around it, bridged by spokes
    thermal_gap_mm: float = 0.3
    #: width of each thermal spoke
    thermal_bridge_mm: float = 0.35
    #: thinnest copper feature the fill may produce
    min_thickness_mm: float = 0.25
    #: how far the zone outline sits inside the board edge
    edge_inset_mm: float = 0.5
    #: clearance carried by a split island, i.e. the width of the plane split
    split_gap_mm: float = 0.5
    #: grid pitch of the nearest-pad partition on a split layer
    split_cell_mm: float = 1.0
    #: facets used to approximate a circular copper keepout
    keepout_facets: int = 16
    #: KiCad's ``island_removal_mode``: 0 removes fill areas with no pad or
    #: via of the zone's net *on that layer*, 1 keeps them, 2 removes only
    #: those below a minimum area.
    #:
    #: 0 is KiCad's default and stays the default here, and the cost is worth
    #: knowing because it is easy to read as a pour defect.  On the ALPHA15's
    #: split ``L7_PWR2`` the base rail's plane is cut into fragments by the
    #: two islands, and with the router at 52% -- ``power`` 6 of 8 nets, and
    #: no stage that drops a via from a rail's pad into its own plane -- most
    #: fragments contain no ``VDD_3V3`` via, so KiCad deletes them:
    #:
    #: ====================  =====================  =================
    #: island_removal_mode   VDD_3V3 pads reached   VDD_3V3 copper
    #: ====================  =====================  =================
    #: 0 (remove, default)               47 of 91         3 096 mm2
    #: 1 (keep)                          85 of 91         4 859 mm2
    #: ====================  =====================  =================
    #:
    #: The 85 is not the better board.  It is 1 763 mm2 of copper connected
    #: to nothing, which is an antenna, is what KiCad's default exists to
    #: delete, and is what its isolated-copper check reports.  The honest
    #: reading of 47 of 91 is not "the pour is weak" but "this rail has
    #: almost no plane vias", which is a routing gap the pour has made
    #: visible for the first time.
    island_removal: int = 0

    @classmethod
    def from_escape(cls, escape, *, min_clearance_mm: float = 0.0,
                    pad_clearance_mm: float = 0.2,
                    spoke_mm: float = 0.35,
                    edge_clearance_mm: float = 0.3,
                    inner_track_min_mm: float = 0.1,
                    **kw) -> "PourOptions":
        """Derive the pour geometry from the stackup's escape plan.

        ``escape`` is ``examples/alpha15/alpha15_stackup.py:ESCAPE``.  Every number
        below comes either from it or from the vendor's own ``.kicad_dru``,
        which is the point -- a plane clearance invented here would be a
        second, competing statement of a number the design has already made.

        * **clearance** is the antipad the escape was solved with:
          ``(antipad - via_pad) / 2`` = (0.65 - 0.42)/2 = 0.115 mm on the
          ALPHA15, floored at the vendor's minimum clearance.  The escape plan
          declares a 0.65 mm antipad around a 0.42 mm via pad; that difference
          *is* the plane's clearance, and using the signal clearance instead
          would contradict the geometry the BGA escape was checked against.
        * **thermal gap** is PCBWay's "Pad to Track clearance" (0.2 mm) -- the
          vendor's own statement of how close copper may come to a plated pad
          -- never less than the clearance above.
        * **thermal bridge** is 0.35 mm, and this one is measured rather than
          derived -- see the sweep below.  The obvious answer, the ``power``
          net class width of 0.5 mm, is wrong, and the reason is worth
          keeping: on an *inner* plane the only pads that get a relief at all
          are through-hole ones, and the current into these planes arrives
          through via arrays that are connected solid (see
          ``kicad_pcb._solid_heatsink``), so a spoke is not on the rail's
          current path and "wide enough for 3.8 A" is answering a question
          nobody asked.  What the spoke does have to do is fit twice on the
          finest pad pitch the board contains:

          ==================  =====  ==========================
          thermal bridge      DRC    findings against baseline
          ==================  =====  ==========================
          0.50 mm                72  +1 ``starved_thermal``
          0.35 mm                71  none
          0.25 mm                71  none
          ==================  =====  ==========================

          The single finding at 0.50 mm is ``J11`` pad 1 on ``L7_PWR2``:
          a 1.27 mm-pitch header corner pin whose two neighbours' antipads
          leave 0.04 mm of channel, so a 0.5 mm spoke reaches copper in one
          direction where KiCad requires two.  0.35 mm is taken over 0.25 mm
          because both are clean and the wider one is the better conductor.
        * **min thickness** stays at KiCad's 0.25 mm, comfortably above the
          0.1 mm inner-layer minimum the vendor publishes: a plane wants no
          0.1 mm slivers, and the floor is asserted, not assumed.
        * **edge inset** is the board's copper-to-edge clearance plus the
          plane clearance, so the fill never has to be clipped by the edge
          rule it would otherwise violate.
        """
        clearance = max(
            (float(escape["antipad_mm"]) - float(escape["via_pad_mm"])) / 2.0,
            float(min_clearance_mm))
        if clearance < inner_track_min_mm / 10.0:
            raise ValueError("pour clearance came out at %.4f mm; escape "
                             "geometry declares antipad %s and via pad %s"
                             % (clearance, escape.get("antipad_mm"),
                                escape.get("via_pad_mm")))
        opts = dict(
            clearance_mm=round(clearance, 4),
            thermal_gap_mm=round(max(pad_clearance_mm, clearance), 4),
            thermal_bridge_mm=round(max(spoke_mm, inner_track_min_mm), 4),
            min_thickness_mm=max(0.25, round(inner_track_min_mm, 4)),
            edge_inset_mm=round(edge_clearance_mm + clearance, 4),
        )
        opts.update(kw)
        return cls(**opts)


# --------------------------------------------------------------------------
# What a plan is made of
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PourZone:
    """One filled copper region on one layer, board-relative millimetres."""
    layer: str                    # stackup layer name, e.g. "L2_GND1"
    net: str
    points: tuple                 # ((x, y), ...) closed polygon
    #: relative rank against other nets on the same layer: an island outranks
    #: the base plane it is cut out of.  The emitter renumbers these to be
    #: *distinct* per layer -- KiCad requires that of any two touching zones,
    #: even two of the same net -- but never reorders base against island.
    priority: int = 0
    role: str = "plane"           # plane | island
    note: str = ""

    @property
    def area(self) -> float:
        """Shoelace area of the outline, in mm2 -- before any fill clipping."""
        pts = self.points
        s = 0.0
        for i in range(len(pts)):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % len(pts)]
            s += x0 * y1 - x1 * y0
        return abs(s) / 2.0


@dataclass(frozen=True)
class PourKeepout:
    """A region no pour may enter, on every copper layer.

    Emitted from what a footprint itself declares, via the pad-local
    ``(clearance ...)`` and ``(solder_mask_margin ...)`` that
    :mod:`bdgen.layout.geometry` now parses.  The three ALPHA15 fiducials are
    the case this exists for: a 1 mm copper dot in a 2 mm mask window whose
    whole purpose is optical contrast, which pour copper inside the window
    destroys.  Relying on KiCad resolving the pad's own clearance override
    during the fill would work today and is not a guarantee -- the mask margin
    in particular is not a copper rule at all, so nothing but an explicit
    keepout keeps copper out of the window.
    """
    ref: str
    points: tuple
    radius_mm: float
    note: str = ""


@dataclass
class PourPlan:
    zones: list = field(default_factory=list)
    keepouts: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    #: net -> {"pads": n, "inside": n} geometric reach of the pour
    connectivity: dict = field(default_factory=dict)

    def summary(self) -> dict:
        by_layer = {}
        for z in self.zones:
            row = by_layer.setdefault(z.layer, {"zones": 0, "nets": set(),
                                                "outline_mm2": 0.0})
            row["zones"] += 1
            row["nets"].add(z.net)
            row["outline_mm2"] += z.area
        return {
            "zones": len(self.zones),
            "keepouts": len(self.keepouts),
            "layers": {k: {"zones": v["zones"],
                           "nets": sorted(v["nets"]),
                           "outline_mm2": round(v["outline_mm2"], 1)}
                       for k, v in sorted(by_layer.items())},
            "connectivity": self.connectivity,
            "notes": list(self.notes),
        }


# --------------------------------------------------------------------------
# Pad sites
# --------------------------------------------------------------------------

def pad_sites(design, placement, origin_mm=(0.0, 0.0)) -> tuple:
    """``({net: [(x, y)]}, [declared-keepout tuples])`` for a placement.

    Reads pad geometry through :mod:`bdgen.layout.geometry`, the same loader
    the placer and the router use, so the pour is poured over the pads that
    everything else measured.  Only placed instances count: a part in the
    staging area beside the board is not something a plane can reach.

    ``origin_mm`` is subtracted from every placement, because the placement
    dict :func:`bdgen.backends.kicad_pcb.build_pcb` is handed is in **page**
    coordinates -- ``pipeline.to_placement`` has already added
    ``BOARD_ORIGIN_MM`` -- while everything in this module works in the
    board-relative frame the outline is expressed in.  Getting this wrong is
    the most repeated bug class on this project (D-025, D-030, D-032), and it
    bit here too on the first run: with the two frames mixed, the pours were
    planned 25 mm off the board and the reach measurement quietly reported
    449 of 671 GND pads instead of all of them.  **State which frame a
    coordinate is in before comparing it against anything.**
    """
    pad_net = {}
    for net in design.nets.values():
        for c in net.connections:
            pad_net[(c.ref, c.pin)] = net.name

    px0, py0 = origin_mm
    sites = {}
    declared = []
    for ref, pos in sorted(placement.items()):
        inst = design.instances.get(ref)
        if inst is None:
            continue
        x = pos[0] - px0
        y = pos[1] - py0
        rot = pos[2] if len(pos) > 2 else 0.0
        try:
            g = geo.load(inst.footprint or inst.part.footprint)
        except Exception:
            continue
        for pad in g.pads:
            px, py = geo.transform(pad.x, pad.y, x, y, rot, False)
            if pad.keepout > 0.0:
                declared.append((ref, px, py,
                                 0.5 * max(pad.w, pad.h) + pad.keepout,
                                 pad.clearance, pad.mask_margin))
            name = pad_net.get((ref, pad.number))
            if name:
                # radius as well as position: how far an island has to stay
                # back from a base-plane pad depends on how big the pad is.
                sites.setdefault(name, []).append(
                    (px, py, 0.5 * max(pad.w, pad.h)))
    return sites, declared


def _spoke_current_a(width_mm: float, rise_c: float = 20.0,
                     oz: float = 1.0) -> float:
    """IPC-2221 current for one thermal spoke of this width.

    Internal-layer constant: a spoke on a plane layer is buried, and the
    external constant would say a 0.35 mm spoke carries 1.5 A when the honest
    figure is nearer 0.7 A.
    """
    if width_mm <= 0:
        return 0.0
    mil2 = (width_mm / 0.0254) * 1.378 * oz
    return 0.024 * (rise_c ** 0.44) * (mil2 ** 0.725)


def solid_connect_pads(stack, design, placement, opts: PourOptions = None,
                       placement_origin_mm=(0.0, 0.0)) -> dict:
    """``{ref: {pad number: reason}}`` for pads a plane cannot relieve.

    A thermal relief needs a continuous ring of plane copper just outside the
    relief gap for its spokes to bridge to.  A through-hole pad of another net
    sitting closer than ``pad radius + thermal gap + clearance + half a spoke
    + the neighbour's radius`` erases that ring: the neighbour's antipad and
    this pad's relief gap overlap, and there is nothing for the spoke to reach.

    The result is one spoke instead of the two KiCad requires, which it reports
    as ``starved_thermal`` -- and it is not a rule to be relaxed.  A relief
    with one spoke is not a relief; it is a single narrow neck carrying
    whatever the pad carries.  The right answer is the one KiCad's own
    footprints already use for pads like this: connect solid, and let the
    plane meet the pad on its whole perimeter.

    Measured on the ALPHA15: **13 pads**, eleven of them on ``J11`` -- the
    1.27 mm-pitch debug header, already the subject of this board's 36
    justified ``annular_width`` findings for the same reason, its pitch --
    plus one mounting pin on ``J1`` beside a decoupling capacitor and one on
    ``J13``.  Left uncorrected they cost exactly one ``starved_thermal``
    error (only one of the thirteen lands on a plane that actually reaches
    it), and no setting of the relief gap or spoke width removes it: gaps of
    0.115/0.2/0.3/0.4 mm and spokes of 0.25/0.35/0.5 mm all leave it, because
    the obstruction is the neighbouring pad, not the relief geometry.

    Only through-hole pads are considered.  An SMD pad is on one outer layer
    and an inner plane never relieves it at all, so widening this to every
    pad would change boards nothing here has measured.
    """
    opts = opts or PourOptions()
    poured = set()
    for layer in stack.layers:
        poured |= set(getattr(layer, "pour", ()) or ())
    if not poured:
        return {}

    px0, py0 = placement_origin_mm
    pad_net = {}
    for net in design.nets.values():
        for c in net.connections:
            pad_net[(c.ref, c.pin)] = net.name

    pads = []
    for ref, pos in sorted(placement.items()):
        inst = design.instances.get(ref)
        if inst is None:
            continue
        try:
            g = geo.load(inst.footprint or inst.part.footprint)
        except Exception:
            continue
        rot = pos[2] if len(pos) > 2 else 0.0
        for pad in g.pads:
            x, y = geo.transform(pad.x, pad.y, pos[0] - px0, pos[1] - py0,
                                 rot, False)
            pads.append((ref, pad.number, x, y, 0.5 * max(pad.w, pad.h),
                         pad.through, pad_net.get((ref, pad.number)),
                         pad.heatsink))

    out = {}
    for ref, num, x, y, r, through, net, heatsink in pads:
        # A heatsink pad is already forced solid by the emitter for its own
        # reasons; saying so twice would be harmless and misleading.
        if not through or heatsink or net not in poured:
            continue

        # Current, before geometry.  A relief's spokes are the only copper
        # between the pad and the plane, and KiCad asks for `min_spokes` of
        # `thermal_bridge_mm` each.  If the rail's budget needs more copper
        # than that, the relief is a bottleneck whatever the neighbours look
        # like -- and on a power inlet it is the whole supply passing through
        # two 0.35 mm necks.
        #
        # Found on J1 pad 1, the 12 V barrel jack: 3000 mA into a
        # `VIN_12V` island narrow enough for one spoke, which KiCad reported
        # as `starved_thermal` and which the neighbour test above cannot see,
        # because nothing is beside it -- the island is simply thin there.
        rail = design.rails.get(net)
        if rail is not None and rail.budget_ma:
            spokes = max(1, int(getattr(opts, "min_spokes", 2)))
            carried = _spoke_current_a(opts.thermal_bridge_mm) * spokes
            if rail.budget_ma / 1000.0 > carried:
                out.setdefault(ref, {})[num] = (
                    "%s budgets %d mA and %d spoke(s) of %.2f mm carry about "
                    "%.1f A" % (net, rail.budget_ma, spokes,
                                opts.thermal_bridge_mm, carried))
                continue

        need = (r + opts.thermal_gap_mm + opts.clearance_mm
                + 0.5 * opts.thermal_bridge_mm)
        for ref2, num2, x2, y2, r2, _t2, net2, _h2 in pads:
            if net2 is None or net2 == net:
                continue
            d = math.hypot(x - x2, y - y2)
            if d < need + r2:
                out.setdefault(ref, {})[num] = (
                    "%s pad %s at %.2f mm carries %s and leaves no relief "
                    "ring" % (ref2, num2, d, net2))
                break
    return out


def _keepouts(declared, opts: PourOptions) -> list:
    """Circular copper keepouts as circumscribing polygons.

    Circumscribing, not inscribed: an inscribed n-gon is *smaller* than the
    circle it approximates, which would let the pour inside the radius the
    footprint asked for.  A keepout that is approximately right in the wrong
    direction is not a keepout.
    """
    out = []
    n = max(8, int(opts.keepout_facets))
    scale = 1.0 / math.cos(math.pi / n)
    for ref, px, py, radius, clr, mask in declared:
        r = radius * scale
        pts = tuple((round(px + r * math.cos(2 * math.pi * k / n), 4),
                     round(py + r * math.sin(2 * math.pi * k / n), 4))
                    for k in range(n))
        out.append(PourKeepout(
            ref=ref, points=pts, radius_mm=round(radius, 4),
            note=("pad declares clearance %.2f mm and mask margin %.2f mm"
                  % (clr, mask))))
    return out


# --------------------------------------------------------------------------
# Splitting a layer between several rails
# --------------------------------------------------------------------------

def _rect(x0, y0, x1, y1) -> tuple:
    return ((round(x0, 4), round(y0, 4)), (round(x1, 4), round(y0, 4)),
            (round(x1, 4), round(y1, 4)), (round(x0, 4), round(y1, 4)))


def _nearest_owner(sites, names, cx, cy) -> str:
    best, owner = None, names[0]
    for name in names:
        for x, y, _r in sites[name]:
            d = (cx - x) ** 2 + (cy - y) ** 2
            if best is None or d < best:
                best, owner = d, name
    return owner


def _island_cells(sites, names, region, cell, opts: PourOptions) -> tuple:
    """Nearest-pad partition of ``region``, minus the base net's cells.

    ``names[0]`` is the base plane; the rest get every cell whose nearest pad
    belongs to them.  A cell holding one of their pads is claimed even when a
    coarse grid would have put its centre nearer a base pad -- otherwise the
    cell size, an implementation detail, decides whether a rail's pad is
    connected.

    **Islands stand back from the base plane's own pads**, and this is the
    step that makes the scheme work rather than merely look right.  An island
    outranks the base plane, so KiCad clips the base fill ``split_gap`` away
    from it; on a layer whose three rails are interleaved to within a
    millimetre, that ate the base plane's copper out from under its own pads
    and the first filled board reached only **42 of 91** ``VDD_3V3`` pads
    while both islands reached 65 and 70 of 71.  The number the base plane
    needs is not a taste question: its copper has to survive as far in as
    ``pad radius + thermal gap`` for the relief to have anything to bridge
    from, and it is clipped ``split_gap`` back from the island plus
    ``min_thickness`` of copper to carry the spoke.  Cells inside that radius
    of a base pad go back to the base.

    A cell holding an island net's own pad is re-claimed afterwards even if
    the setback took it, because an island that does not reach its own rail is
    the failure this is all guarding against; ``conflicts`` counts those, and
    each one is a genuine "two rails' pads are closer together than a plane
    split can be" -- a placement fact, not something geometry here can fix.
    """
    x0, y0, x1, y1 = region
    base = names[0]
    nj = max(1, int(math.ceil((x1 - x0) / cell)))
    ni = max(1, int(math.ceil((y1 - y0) / cell)))
    owner = {}
    for i in range(ni):
        cy = y0 + (i + 0.5) * cell
        for j in range(nj):
            cx = x0 + (j + 0.5) * cell
            who = _nearest_owner(sites, names, cx, cy)
            if who != base:
                owner[(i, j)] = who

    half = 0.5 * math.hypot(cell, cell)
    setback = 0
    setback_cells = set()
    for px, py, r in sites[base]:
        keep = (r + opts.thermal_gap_mm + opts.split_gap_mm
                + opts.min_thickness_mm + half)
        lo_i = max(0, int((py - keep - y0) / cell))
        hi_i = min(ni - 1, int((py + keep - y0) / cell))
        lo_j = max(0, int((px - keep - x0) / cell))
        hi_j = min(nj - 1, int((px + keep - x0) / cell))
        for i in range(lo_i, hi_i + 1):
            cy = y0 + (i + 0.5) * cell
            for j in range(lo_j, hi_j + 1):
                cx = x0 + (j + 0.5) * cell
                if (i, j) in owner and math.hypot(cx - px, cy - py) <= keep:
                    del owner[(i, j)]
                    setback_cells.add((i, j))
                    setback += 1

    conflicts = []
    rescued = 0
    for name in names[1:]:
        for px, py, _r in sites[name]:
            if not (x0 <= px <= x1 and y0 <= py <= y1):
                continue
            i = min(ni - 1, max(0, int((py - y0) / cell)))
            j = min(nj - 1, max(0, int((px - x0) / cell)))
            if owner.get((i, j)) == name:
                continue
            if (i, j) in owner:
                conflicts.append((name, owner[(i, j)], round(px, 2),
                                  round(py, 2)))
                continue
            owner[(i, j)] = name
            rescued += 1

    # -- close single-cell notches in the islands -------------------------
    # The partition is a raster, so an island's boundary is a staircase and
    # the base plane pokes into it one cell at a time. KiCad clips the base
    # back `split_gap` from every island, and a one-cell tongue clipped from
    # both sides is what its `copper_sliver` check reports -- 8 of them on
    # this board, all on the three split power planes and nowhere else.
    #
    # A cell is given to an island when it is surrounded by that island on
    # three sides, or pinched between it on two opposite sides: base copper
    # one cell wide conducts nothing at this pitch, so there is nothing to
    # lose by closing it and a sliver to gain.
    #
    # Cells the base-pad setback removed are never taken back. That setback is
    # what keeps the base plane's own pads reachable -- undoing it here would
    # trade a cosmetic warning for 40-odd unreachable pads, which is the D-064
    # mistake in another costume.
    closed = 0
    for _pass in range(2):
        add = {}
        for i in range(ni):
            for j in range(nj):
                if (i, j) in owner or (i, j) in setback_cells:
                    continue
                n = {}
                for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    who = owner.get((i + di, j + dj))
                    if who:
                        n.setdefault(who, []).append((di, dj))
                if not n:
                    continue
                who, dirs = max(n.items(), key=lambda kv: len(kv[1]))
                if len(dirs) >= 3:
                    add[(i, j)] = who
                elif len(dirs) == 2:
                    (a1, b1), (a2, b2) = dirs
                    if a1 == -a2 and b1 == -b2:
                        add[(i, j)] = who
        if not add:
            break
        owner.update(add)
        closed += len(add)

    cells = {}
    for (i, j), who in owner.items():
        cells.setdefault(who, set()).add((i, j))
    return cells, (ni, nj), rescued, setback, conflicts, closed


def _rectangles(cells, region, cell) -> list:
    """Cover a cell set with rectangles: horizontal runs merged downwards.

    Not a minimal decomposition and it does not need to be -- every rectangle
    becomes a same-net zone and same-net zones merge when filled, so the only
    cost of an extra rectangle is a few lines of file.
    """
    x0, y0, _x1, _y1 = region
    rows = {}
    for i, j in cells:
        rows.setdefault(i, []).append(j)
    runs = {}
    for i, js in rows.items():
        js.sort()
        out, start, prev = [], js[0], js[0]
        for j in js[1:]:
            if j == prev + 1:
                prev = j
            else:
                out.append((start, prev))
                start = prev = j
        out.append((start, prev))
        runs[i] = out
    used, rects = set(), []
    for i in sorted(runs):
        for run in runs[i]:
            if (i,) + run in used:
                continue
            k = i
            while (k + 1) in runs and run in runs[k + 1] \
                    and (k + 1,) + run not in used:
                k += 1
            for m in range(i, k + 1):
                used.add((m,) + run)
            a, b = run
            rects.append((x0 + a * cell, y0 + i * cell,
                          x0 + (b + 1) * cell, y0 + (k + 1) * cell))
    return rects


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------

def plan(stack, design, placement, outline_mm, opts: PourOptions = None,
         chamfer_mm: float = 0.0, placement_origin_mm=(0.0, 0.0)) -> PourPlan:
    """Zones for every layer of ``stack`` that declares a pour net.

    A layer declaring nothing is left bare, which is how a design that has not
    been taught about pours keeps its exact previous output.

    ``placement_origin_mm`` is the frame ``placement`` is in; see
    :func:`pad_sites`.  Output is board-relative throughout.
    """
    opts = opts or PourOptions()
    out = PourPlan()
    sites, declared = pad_sites(design, placement or {}, placement_origin_mm)
    out.keepouts = _keepouts(declared, opts)

    w, h = outline_mm
    inset = opts.edge_inset_mm
    region = (inset, inset, w - inset, h - inset)
    # A chamfer is a 45-degree corner cut; the zone outline follows it rather
    # than relying on the edge rule to trim a square corner off the fill.
    corner = max(0.0, chamfer_mm - inset)
    base_points = _rect(*region)
    if corner > 0.0:
        x0, y0, x1, y1 = region
        base_points = ((x0 + corner, y0), (x1 - corner, y0), (x1, y0 + corner),
                       (x1, y1 - corner), (x1 - corner, y1), (x0 + corner, y1),
                       (x0, y1 - corner), (x0, y0 + corner))
        base_points = tuple((round(a, 4), round(b, 4)) for a, b in base_points)

    for layer in stack.layers:
        nets = [n for n in (getattr(layer, "pour", ()) or ())]
        if not nets:
            continue
        known = [n for n in nets if n in design.nets
                 and design.nets[n].connections]
        for n in nets:
            if n not in known:
                out.notes.append(
                    "%s declares a pour on %r, which is not a connected net "
                    "in this design; nothing poured for it"
                    % (layer.name, n))
        placed = [n for n in known if sites.get(n)]
        for n in known:
            if n not in placed:
                out.notes.append(
                    "%s declares a pour on %s and no pad of that net is on "
                    "the board; nothing poured for it" % (layer.name, n))
        if not placed:
            continue

        placed.sort(key=lambda n: (-len(sites[n]), n))
        base = placed[0]
        out.zones.append(PourZone(
            layer=layer.name, net=base, points=base_points, priority=0,
            role="plane",
            note=("%s: %s" % (layer.purpose, base) if layer.purpose
                  else base)))
        if len(placed) == 1:
            continue

        cells, (ni, nj), rescued, setback, conflicts, closed = _island_cells(
            sites, placed, region, opts.split_cell_mm, opts)
        for k, name in enumerate(placed[1:], start=1):
            got = cells.get(name)
            if not got:
                out.notes.append(
                    "%s: %s won no region of the split; its pads are all "
                    "nearer a %s pad" % (layer.name, name, base))
                continue
            for rect in _rectangles(got, region, opts.split_cell_mm):
                x0 = max(region[0], rect[0])
                y0 = max(region[1], rect[1])
                x1 = min(region[2], rect[2])
                y1 = min(region[3], rect[3])
                if x1 - x0 <= 0 or y1 - y0 <= 0:
                    continue
                out.zones.append(PourZone(
                    layer=layer.name, net=name, points=_rect(x0, y0, x1, y1),
                    priority=k + 1, role="island",
                    note="%s split island of %s" % (layer.name, name)))
        out.notes.append(
            "%s: %s poured as the base plane, %s as nearest-pad islands on a "
            "%.1f mm grid (%d x %d cells; %d cell(s) returned to the base as "
            "setback around its own pads, %d island pad cell(s) reclaimed, "
            "%d one-cell notch(es) closed)"
            % (layer.name, base, "/".join(placed[1:]), opts.split_cell_mm,
               ni, nj, setback, rescued, closed))
        for name, holder, px, py in conflicts:
            out.notes.append(
                "%s: a %s pad at (%.2f, %.2f) shares its split cell with %s "
                "and keeps no island copper of its own; the two rails' pads "
                "are closer than a plane split can be"
                % (layer.name, name, px, py, holder))

    out.connectivity = _reach(out, sites)
    return out


def _point_in(points, x, y) -> bool:
    inside = False
    n = len(points)
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            xc = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < xc:
                inside = not inside
    return inside


def _reach(plan_: PourPlan, sites: dict) -> dict:
    """How many pads of each poured net lie inside their own pour outline.

    Outline reach, not electrical connectivity -- an inner plane reaches an
    SMD pad through a via, and whether that via exists is the router's
    business.  What this answers is the one question a *pour* can be wrong
    about: is the plane copper actually under its own net's pads, so that a
    via drops into it rather than into laminate.

    A higher-priority zone of another net on the same layer is subtracted,
    and a keepout on top of that: reporting a base plane's pad as reached
    because it sits inside the plane's outline, when the fill there belongs to
    an island cut out of it, would be flattery.  KiCad's own post-fill
    measurement is the authority -- see ``kicad_zonefill.py`` -- and this is
    the cheap check that runs without it.
    """
    per = {}
    for z in plan_.zones:
        per.setdefault(z.layer, {}).setdefault(z.net, [])
        per[z.layer][z.net].append(z)
    out = {}
    for layer, by_net in sorted(per.items()):
        for net, zones in sorted(by_net.items()):
            mine = max(z.priority for z in zones)
            others = [z for other, zs in by_net.items() if other != net
                      for z in zs if z.priority > mine]
            pads = sites.get(net, ())
            hit = 0
            for x, y, _r in pads:
                if not any(_point_in(z.points, x, y) for z in zones):
                    continue
                if any(_point_in(z.points, x, y) for z in others):
                    continue
                if any(_point_in(k.points, x, y) for k in plan_.keepouts):
                    continue
                hit += 1
            out["%s/%s" % (layer, net)] = {
                "pads": len(pads), "inside": hit,
                "zones": len(zones),
                "outline_mm2": round(sum(z.area for z in zones), 1)}
    return out
