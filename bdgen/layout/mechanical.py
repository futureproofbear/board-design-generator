"""Mechanical features: keepouts, mounting holes, shield cans, chamfers.

Everything else in :mod:`bdgen.layout` reasons about *parts* -- their pads,
their courtyards, the nets between them.  None of it knows that a board is a
physical object that gets screwed into an enclosure and has metal boxes
soldered over its analogue front end.  Those features do not appear in a
netlist and cannot be derived from one, and they are not preferences either:
a mounting hole is a hole, and a component placed on it does not exist.

Three primitives, and the reason each is a separate kind of thing:

``Keepout``
    A region no courtyard may enter.  The board outline already works this
    way -- :func:`bdgen.layout.cost.outside_area` measures courtyard area
    outside the usable region -- and a keepout is the same statement made
    about an interior region instead of the exterior one.

``MountingHole``
    A drill plus the annular clearance its standoff needs.  Kept as one
    object rather than two because the two numbers belong together: the
    drill is what the fabricator makes and the standoff diameter is what
    the assembler needs clear, and separating them is how a board ends up
    with a correct 3.2 mm hole that no screw can be reached.

``ShieldCan``
    A region a *named* set of parts must sit inside and everything else must
    stay outside.  Both halves are needed and they are not the same
    constraint: an RF front end has to be under the can for the can to do
    anything, and nothing else may be under it because the can is a metal
    box soldered to the board.  A ``Keepout`` alone expresses only the
    second half; a region assignment (see
    :class:`bdgen.layout.constraints.Region`) expresses only the first.

Coordinates are millimetres, **board-relative**, origin at the top-left of
the outline, y down -- the same frame :class:`bdgen.layout.model.Layout`
uses, so a keepout and a placement can be compared without a transform.
The emitter adds ``kicad_pcb.BOARD_ORIGIN_MM`` on the way out; see the note
on that constant, and on :func:`bdgen.layout.pipeline.to_placement`.

How the placer learns about them
--------------------------------

:func:`attach` puts the resolved features on the
:class:`~bdgen.layout.model.LayoutContext`, which is the same route
``ctx.net_weights``, ``ctx.ownership`` and ``ctx.matched`` already take.
The gradient in :mod:`bdgen.layout.analytic` and the containment step in
:mod:`bdgen.layout.legalize` both read ``ctx.keepouts`` through
``getattr``, so a design that declares nothing pays nothing and no existing
caller changes.

Provenance: what is measured and what is specified
--------------------------------------------------

The ALPHA15 numbers in :func:`alpha15_mechanical` are **scaled off a
drawing**, not taken from a specification.  Koheron publishes no mechanical
drawing with dimensions; the numbers here come from pixel measurement of
``references/P+R references/ALPHA15_connectors.png`` against the 102 x 99 mm
outline established in DECISIONS D-010.  Every one of them is stated with
its measurement in :data:`ALPHA15_MEASUREMENT` so a later, better source can
replace it knowingly rather than by accident.  The one number that *is*
specified is the M3 drill diameter, 3.2 mm, which is a standard clearance
hole and not a measurement at all.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from bdgen.layout.geometry import Box
from bdgen.layout.model import BOTTOM, TOP

#: Layer sets a mechanical feature can apply to.
LAYER_TOP, LAYER_BOTTOM, LAYER_BOTH = "top", "bottom", "both"
LAYER_SETS = (LAYER_TOP, LAYER_BOTTOM, LAYER_BOTH)

#: Standoff clear diameter for an M3 screw, in mm.  An M3 hex standoff is
#: 5.5 mm across the flats and 6.35 mm across the corners, and a nut driver
#: needs to get over it; 8 mm is the number board shops and enclosure
#: designers use for M3 and it is what the four corners of this board are
#: sized for.  Not a measurement -- a convention.
M3_STANDOFF_MM = 8.0

#: Clearance drill for an M3 screw.  Specified, not measured: ISO 273
#: "medium" for M3 is 3.2 mm.
M3_DRILL_MM = 3.2


# --------------------------------------------------------------------------
# Primitives
# --------------------------------------------------------------------------

@dataclass
class Keepout:
    """A region a courtyard may not occupy, in board-relative millimetres.

    ``shape`` and ``diameter_mm`` describe what the feature physically *is*,
    which is what the board emitter and any human reading a report need.
    ``box`` is what the placer, the legaliser and the rule all use, and it is
    the only geometry any of them see.

    **A circular keepout is enforced as its circumscribed square.**  That is
    a deliberate over-estimate of about 27% in area, and the reason is the
    lesson recorded in :func:`bdgen.layout.geometry.load_node`: the placer
    legalises against one geometry and KiCad checks another, so any
    disagreement between the cost term, the legaliser and the rule is
    invisible until a board fails for no visible reason.  Rectangle-circle
    intersection has a closed form, but its gradient does not have a simple
    one, and a metric whose gradient is an approximation of a different
    shape is exactly that failure mode.  Erring outwards on a standoff
    clearance costs a few millimetres of board and cannot cause a clash.

    ``exempt`` names parts allowed inside anyway -- the members of a shield
    can, for its exclusion half.  ``only`` restricts the keepout to a named
    set, which with ``invert`` gives containment: "these parts, and only
    these, must be inside this box".
    """
    name: str
    box: Box
    shape: str = "rect"
    #: for ``shape == "circle"``: the diameter the box circumscribes
    diameter_mm: float = 0.0
    layers: str = LAYER_BOTH
    #: parts allowed inside despite the keepout
    exempt: tuple = ()
    #: when non-empty, the keepout applies to these parts only
    only: tuple = ()
    #: True: the named parts must be *inside* the box rather than outside it
    invert: bool = False
    note: str = ""

    def __post_init__(self):
        if self.layers not in LAYER_SETS:
            raise ValueError(
                "Keepout %r: layers must be one of %s, got %r"
                % (self.name, ", ".join(LAYER_SETS), self.layers))
        if self.invert and not self.only:
            raise ValueError(
                "Keepout %r: an inverted keepout with no `only` set would "
                "require every part on the board inside one box" % self.name)

    def applies_to(self, ref: str, side: str = TOP) -> bool:
        """Does this keepout constrain ``ref`` placed on ``side``?"""
        if self.layers != LAYER_BOTH:
            want = LAYER_BOTTOM if side == BOTTOM else LAYER_TOP
            if self.layers != want:
                return False
        if self.only:
            return ref in self.only
        return ref not in self.exempt

    @property
    def area(self) -> float:
        return self.box.area

    def as_dict(self) -> dict:
        d = {"name": self.name, "shape": self.shape,
             "box_mm": [round(v, 3) for v in self.box.as_tuple()],
             "layers": self.layers, "invert": self.invert,
             "area_mm2": round(self.box.area, 2)}
        if self.diameter_mm:
            d["diameter_mm"] = self.diameter_mm
        if self.only:
            d["only"] = list(self.only)
        if self.exempt:
            d["exempt"] = len(self.exempt)
        if self.note:
            d["note"] = self.note
        return d


@dataclass
class MountingHole:
    """A drill and the standoff clearance around it.

    ``x_mm``/``y_mm`` are the hole *centre*, board-relative.  ``plated`` is
    recorded but not acted on here: whether the hole is tied to ground
    changes the copper, not the placement, and the placement is all this
    module decides.
    """
    name: str
    x_mm: float
    y_mm: float
    drill_mm: float = M3_DRILL_MM
    standoff_mm: float = M3_STANDOFF_MM
    plated: bool = False
    note: str = ""

    @property
    def clear_mm(self) -> float:
        """Diameter that has to stay clear of courtyards."""
        return max(self.standoff_mm, self.drill_mm)

    def keepout(self) -> Keepout:
        r = 0.5 * self.clear_mm
        return Keepout(
            name=self.name,
            box=Box(self.x_mm - r, self.y_mm - r,
                    self.x_mm + r, self.y_mm + r),
            shape="circle", diameter_mm=self.clear_mm,
            layers=LAYER_BOTH,
            note=self.note or ("%.1f mm standoff clearance around a %.1f mm "
                               "drill" % (self.clear_mm, self.drill_mm)))

    def spec(self) -> dict:
        """What the board emitter needs, as a plain mapping."""
        return {"name": self.name, "x_mm": round(self.x_mm, 4),
                "y_mm": round(self.y_mm, 4), "drill_mm": self.drill_mm,
                "plated": self.plated}

    def as_dict(self) -> dict:
        d = self.spec()
        d["standoff_mm"] = self.standoff_mm
        if self.note:
            d["note"] = self.note
        return d


@dataclass
class ShieldCan:
    """A rectangular can: named parts inside it, everything else outside.

    ``refs`` is the declaration.  ``members`` is what :meth:`Mechanical.
    resolve` fills in, and it is the declaration plus every support part the
    design records as belonging to a declared member -- because a shield can
    contains a device *and its local decoupling*, and a term that pulls a
    decoupling capacitor to its parent's supply pad while a keepout pushes it
    out of the can the parent is in is two constraints fighting over the same
    0402.

    ``exclusive`` and ``contain`` are separate switches so a can whose
    contents this capture does not model can still be *recorded* without
    carving a hole in the board to protect circuitry that is not there.  The
    ALPHA15's two RF-DAC cans are exactly that case; see
    :func:`alpha15_mechanical`.
    """
    name: str
    box: Box
    refs: tuple = ()
    #: non-members must stay out
    exclusive: bool = True
    #: members must stay in
    contain: bool = True
    layers: str = LAYER_TOP
    note: str = ""
    #: filled by :meth:`Mechanical.resolve`; equals ``refs`` until then
    members: tuple = ()

    @property
    def enforced(self) -> bool:
        return bool(self.exclusive or self.contain)

    def resolved(self) -> tuple:
        return self.members or self.refs

    def keepouts(self) -> list:
        """The one or two :class:`Keepout` objects this can implies."""
        out = []
        mem = self.resolved()
        if self.exclusive:
            out.append(Keepout(
                name=self.name + ":exclusion", box=self.box, shape="rect",
                layers=self.layers, exempt=tuple(mem),
                note="under shield can %r: %s" % (self.name, self.note)))
        if self.contain and mem:
            out.append(Keepout(
                name=self.name + ":containment", box=self.box, shape="rect",
                layers=self.layers, only=tuple(mem), invert=True,
                note="must sit under shield can %r" % self.name))
        return out

    def as_dict(self) -> dict:
        d = {"name": self.name,
             "box_mm": [round(v, 3) for v in self.box.as_tuple()],
             "size_mm": [round(self.box.w, 2), round(self.box.h, 2)],
             "declared_refs": list(self.refs),
             "members": list(self.resolved()),
             "exclusive": self.exclusive, "contain": self.contain,
             "layers": self.layers}
        if self.note:
            d["note"] = self.note
        return d


@dataclass
class Mechanical:
    """Every mechanical feature of one board, as one declarable object.

    ``chamfer_mm`` is the 45-degree corner cut, 0 for a square outline.  It
    lives here rather than on :class:`~bdgen.layout.model.Board` because the
    placer does not model it: the usable region is still the rectangle inset
    by ``margin_mm``, and the corners are kept clear by the standoff
    keepouts, which on this board comfortably cover the chamfers.  A board
    with a chamfer and no corner mounting holes would need the outline
    itself modelled as four triangular keepouts, and that is honestly not
    implemented -- see :func:`chamfer_keepouts` for the one line it would
    take and why it is off by default.
    """
    name: str = ""
    holes: tuple = ()
    cans: tuple = ()
    #: keepouts that are neither a hole nor a can -- a connector's mating
    #: envelope, a heatsink footprint, a label area
    keepouts: tuple = ()
    chamfer_mm: float = 0.0
    provenance: dict = field(default_factory=dict)

    # -- membership -------------------------------------------------------
    def resolve(self, ctx=None) -> "Mechanical":
        """Expand each can's declared refs with the support parts they own.

        Uses ``Instance.attributes["decouples"]``, the design's own record of
        which part serves which -- the same source
        :func:`bdgen.layout.pipeline.ownership_pairs` uses, and for the same
        reason (DECISIONS D-009): a stated owner is better evidence than a
        derived one.  Idempotent, and a no-op without a context.
        """
        design = getattr(ctx, "design", None)
        for can in self.cans:
            mem = list(can.refs)
            if design is not None:
                declared = set(can.refs)
                for ref, inst in sorted(design.instances.items()):
                    owner = inst.attributes.get("decouples")
                    if owner in declared and ref not in declared:
                        mem.append(ref)
                mem = [r for r in mem if r in design.instances]
            can.members = tuple(mem)
        return self

    # -- flattening -------------------------------------------------------
    def hole_keepouts(self) -> list:
        return [h.keepout() for h in self.holes]

    def placement_keepouts(self) -> tuple:
        """Every keepout the cost model, legaliser and rule should see."""
        out = list(self.hole_keepouts()) + list(self.keepouts)
        for can in self.cans:
            out.extend(can.keepouts())
        return tuple(out)

    def hole_specs(self) -> list:
        return [h.spec() for h in self.holes]

    def outline_boxes(self) -> list:
        """``(name, x0, y0, x1, y1)`` for every can, for documentation."""
        return [(c.name,) + c.box.as_tuple() for c in self.cans]

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "chamfer_mm": self.chamfer_mm,
            "holes": [h.as_dict() for h in self.holes],
            "cans": [c.as_dict() for c in self.cans],
            "keepouts": [k.as_dict() for k in self.keepouts],
            "keepout_area_mm2": round(
                sum(k.area for k in self.placement_keepouts()
                    if not k.invert), 1),
            "provenance": dict(self.provenance),
        }


def chamfer_keepouts(mech: Mechanical, board) -> list:
    """The four corner triangles a chamfer removes, as bounding squares.

    Off by default and not called from :func:`attach`, because a bounding
    square around a 3.4 mm triangle is twice the area it should exclude and
    on this board the standoff keepouts already cover the corners.  It is
    here so that a board with a chamfer and no corner holes has an answer
    other than "not modelled".
    """
    c = mech.chamfer_mm
    if c <= 0.0:
        return []
    w, h = board.width_mm, board.height_mm
    corners = [("chamfer_tl", 0.0, 0.0), ("chamfer_tr", w - c, 0.0),
               ("chamfer_bl", 0.0, h - c), ("chamfer_br", w - c, h - c)]
    return [Keepout(name=n, box=Box(x, y, x + c, y + c), shape="rect",
                    layers=LAYER_BOTH,
                    note="bounding square of a %.1f mm 45-degree chamfer; "
                         "twice the area actually removed" % c)
            for n, x, y in corners]


# --------------------------------------------------------------------------
# Handing the features to the placer
# --------------------------------------------------------------------------

def attach(ctx, mech: Mechanical) -> Mechanical:
    """Put resolved mechanical features on a layout context.

    Sets ``ctx.keepouts`` (what the cost model and legaliser read),
    ``ctx.shield_cans`` and ``ctx.mechanical`` (what the rule reads).  The
    same route ``ctx.net_weights``, ``ctx.ownership`` and ``ctx.matched``
    take, and for the same reason: those are inputs a *design* owns, and the
    context is where every stage agrees on them.

    Call this before global placement.  Attaching after legalisation records
    the constraint without ever enforcing it, which is the failure mode
    ``spec.load()`` exists to prevent on the requirements side.
    """
    mech.resolve(ctx)
    ctx.keepouts = mech.placement_keepouts()
    ctx.shield_cans = tuple(mech.cans)
    ctx.mechanical = mech
    return mech


def detach(ctx) -> None:
    """Remove the features again -- used to measure a before/after."""
    for attr in ("keepouts", "shield_cans", "mechanical"):
        if hasattr(ctx, attr):
            delattr(ctx, attr)


# --------------------------------------------------------------------------
# The ALPHA15
# --------------------------------------------------------------------------

#: How every ALPHA15 number below was obtained.  Written out because the
#: distinction between a measurement and a specification is the whole point:
#: a number scaled off a drawing carries the drawing's error, and a reader
#: who cannot tell which is which will treat both as gospel.
ALPHA15_MEASUREMENT = {
    "source": "references/P+R references/ALPHA15_connectors.png, 1309 x 1048 "
              "px, confirmed against ALPHA15_temperature-sensors.png",
    "method": "pixel measurement of the Edge.Cuts stroke and the shield-can "
              "outlines, scaled per axis onto the 102 x 99 mm outline of "
              "DECISIONS D-010",
    "outline_px": "x 216..1111 (895 px), y 32..928 (896 px)",
    "scale_mm_per_px": "x 0.113966, y 0.110491",
    "scale_check": "the six SMA connectors measure 126 px between centres = "
                   "13.9 mm, against the 14-16 mm the assembly drawing was "
                   "read at for alpha15_layout.yaml -- the two independent "
                   "readings agree",
    "aspect_caveat": "the drawn outline is 895 x 896 px, i.e. square, while "
                     "the board is 102 x 99 mm. The 3% disagreement is "
                     "absorbed by scaling each axis separately; it is the "
                     "dominant error in every number here",
    "status": "SCALED OFF A DRAWING, NOT A SPECIFICATION. Koheron publishes "
              "no dimensioned mechanical drawing. Only the 3.2 mm M3 "
              "clearance drill is specified (ISO 273 medium).",
}

#: Chamfer: the straight top edge starts 30 px in from the left edge, and 30
#: px is 3.42 mm in x and 3.31 mm in y -- a 45-degree cut, 3.4 mm.
ALPHA15_CHAMFER_MM = 3.4

#: Mounting-hole inset from each edge, in mm.
#:
#: **This disagrees with the figure the task was set with.**  The four ring
#: outlines measure their centres at (260.5, 76.5), (1067.0, 76.5), (260.5,
#: 883.5) and (1067.0, 883.5) px -- 44.5 px from the top edge and 44.5 / 44.0
#: px from the left and right edges.  Scaled, that is 5.07 / 5.01 mm in x and
#: 4.92 / 4.91 mm in y: 5.0 mm from each edge, not the 6.5 mm the brief
#: quoted.  All four agree to within a pixel, so it is not measurement noise.
#:
#: A consistency check supports 5.0.  An 8 mm standoff centred 5.0 mm in from
#: both edges clears the 3.4 mm chamfer by 0.6 mm; at 6.5 mm it would clear
#: it by 2.7 mm, and the drawn circles would sit visibly further in than they
#: do.  The real design looks like it put the holes as far out as the
#: standoff and the chamfer allow, which is what one would do.
#:
#: Overridable, because a dimensioned drawing beats a scaled one.
ALPHA15_HOLE_INSET_MM = (5.0, 4.9)

#: Shield-can grid, board-relative mm, from the can outlines in the image.
#:
#: Two columns of cans and four rows, six cans in total: the left column runs
#: the full four rows and the right column only the bottom two.
#:
#:   left column   x 269..391 px -> 6.0 .. 19.9 mm   (13.9 mm wide)
#:   right column  x 401..523 px -> 21.1 .. 35.0 mm  (13.9 mm wide)
#:   row 1         y 110..224 px -> 8.6 .. 21.2 mm   (12.6 mm high)
#:   row 2         y 235..349 px -> 22.4 .. 35.0 mm
#:   row 3         y 361..475 px -> 36.4 .. 49.0 mm
#:   row 4         y 486..601 px -> 50.2 .. 62.9 mm
#:
#: The row pitch, 13.85 mm, matches the SMA pitch of 13.9 mm to within the
#: measurement error, which is the arrangement one would expect: one can per
#: channel, in line with the connector it serves.
#:
#: The drawing shows each can as a double outline about 8 px (0.9 mm) apart --
#: a two-piece can, frame plus lid.  The outer line is taken, because the
#: frame is what is soldered down and what the courtyard has to clear.
ALPHA15_CAN_COLUMNS = ((6.0, 19.9), (21.1, 35.0))

#: Row 1 starts at 8.9, not the 8.6 the drawing measures, and the 0.3 mm is a
#: resolved conflict rather than a correction to the measurement.
#:
#: MH1's 8 mm standoff keepout reaches y = 8.90. A can row starting at 8.60
#: overlaps it by 0.900 mm2 -- and a shield can is a metal frame soldered to the
#: board, so it cannot occupy the same 3 x 0.3 mm of board as an M3 standoff.
#: One of the two numbers had to move, and 0.3 mm is three pixels at the
#: drawing's 9.96 px/mm, well inside the uncertainty of an outline the note above
#: describes as a double line 0.9 mm apart. The standoff is a hard 8 mm part
#: number; the can edge is a pixel measurement. So the can edge moves.
#:
#: The cost of not resolving it was not the 0.9 mm2. ``preplace_cans`` skips
#: shelf slots that intrude anything mechanical, so ``can_dac_out0`` packed its
#: contents differently from ``can_dac_out1`` -- and the declared matched
#: requirement on the two DAC channels, U46-J2 against U47-J3, failed by 3.18 mm
#: on every seed with all four parts locked and no repair able to touch it. An
#: 0.9 mm2 geometry conflict two stages upstream, presenting as an unfixable
#: electrical mismatch.
ALPHA15_CAN_ROWS = ((8.9, 21.2), (22.4, 35.0), (36.4, 49.0), (50.2, 62.9))


def alpha15_mechanical(inset_mm=None, drill_mm: float = M3_DRILL_MM,
                       standoff_mm: float = M3_STANDOFF_MM,
                       chamfer_mm: float = ALPHA15_CHAMFER_MM,
                       board_mm=(102.0, 99.0),
                       enforce_dac_cans: bool = False) -> Mechanical:
    """The ALPHA15's mechanical features, scaled off the connector drawing.

    Four corner M3 holes with 8 mm standoff keepouts, four 3.4 mm chamfers,
    and the six RF shield cans over the analogue front ends in the left
    third.  Every dimension is a measurement, not a specification; see
    :data:`ALPHA15_MEASUREMENT` and the constants above for how each was
    obtained and how large the error is.

    **Can membership against this capture.**  The four ADC cans map cleanly
    onto parts that exist here: the drawing shows the left-column can of each
    ADC channel holding a small 8-pin device and the right-column can holding
    a ~5 mm square one, which is the signal order -- range select then
    converter -- and matches ``U40``/``U2`` and ``U41``/``U3``.

    The two RF-DAC cans used to be the exception, and are not any more.  The
    drawing puts a 10 x 10 mm part immediately to the *right* of them, at
    x 31..42 mm, y 17..27 mm, which is where the AD9747's LFCSP-72 belongs --
    so the DAC itself is outside its own cans and what is inside them is the
    per-channel **output network**.  That network was missing from the
    capture: ``RF_DAC_OUT0``/``OUT1`` ran from an SMA straight onto a
    current-output DAC pin and there was nothing else on them at all, so the
    cans were recorded with their measured geometry and left unenforced,
    because enforcing an empty exclusive can removes 176 mm2 of board each to
    protect circuitry that does not exist.

    The output stage is captured now -- an ADA4817 buffer per channel with a
    49.9 ohm load on each of IOUTnP and IOUTnN, its gain pair and its
    back-match resistor -- so both cans have real members and both are
    enforced.  ``enforce_dac_cans`` is retained for callers that want them
    inert, but it is no longer what decides: membership is.

    Note what changed and what did not.  A can is still *exclusive*, so
    turning these two on does carve out the left strip; what makes that
    affordable is :func:`bdgen.layout.seed.preplace_cans`, which places a
    can's members inside it and locks them at the seed stage instead of
    leaving the placer to discover the arrangement against an objective that
    contradicts itself.  The failure mode this replaces is on record in
    :func:`~bdgen.layout.seed.preplace_cans`: enforced-as-constraint cans
    took layout rule errors from 5 to 14 and exiled U4 to 45 mm from the
    connector it drives.
    """
    w, h = board_mm
    ix, iy = inset_mm or ALPHA15_HOLE_INSET_MM
    holes = tuple(
        MountingHole(name=name, x_mm=x, y_mm=y, drill_mm=drill_mm,
                     standoff_mm=standoff_mm,
                     note="corner M3, %.1f mm standoff clear" % standoff_mm)
        for name, x, y in (("MH1", ix, iy), ("MH2", w - ix, iy),
                           ("MH3", ix, h - iy), ("MH4", w - ix, h - iy)))

    (lx0, lx1), (rx0, rx1) = ALPHA15_CAN_COLUMNS
    r1, r2, r3, r4 = ALPHA15_CAN_ROWS

    def can(name, xs, ys, refs, enforced, note):
        return ShieldCan(
            name=name, box=Box(xs[0], ys[0], xs[1], ys[1]), refs=refs,
            exclusive=enforced, contain=enforced, layers=LAYER_TOP,
            note=note)

    cans = (
        # The DAC cans have contents now.  ``enforce_dac_cans`` is kept as a
        # parameter so a caller can still turn them off, but it no longer
        # decides whether they are enforced: what decided that was whether
        # anything in the netlist belonged inside them, and U46/U47 and their
        # output networks do.
        can("can_dac_out0", (lx0, lx1), r1, ("U46",), True,
            "RF DAC OUT0 output network: the ADA4817 buffer, the 49.9 ohm "
            "load on IOUT2P, the 49.9 ohm balancing load on IOUT2N, the gain "
            "and back-match resistors and the local decoupling. The AD9747 "
            "itself sits outside, at x 31..42 mm on the drawing"),
        can("can_dac_out1", (lx0, lx1), r2, ("U47",), True,
            "RF DAC OUT1 output network, mirroring OUT0 off IOUT1"),
        can("can_adc0_range", (lx0, lx1), r3, ("U40", "U42"), True,
            "RF ADC ch0 input attenuator / range select and the ADA4817 "
            "input buffer behind it, nearest IN0"),
        can("can_adc0_conv", (rx0, rx1), r3, ("U2", "U44"), True,
            "RF ADC ch0 converter: the LTC2387-18, the ADA4940 differential "
            "driver that feeds it, and their decoupling"),
        can("can_adc1_range", (lx0, lx1), r4, ("U41", "U43"), True,
            "RF ADC ch1 input attenuator / range select and its buffer, "
            "nearest IN1"),
        can("can_adc1_conv", (rx0, rx1), r4, ("U3", "U45"), True,
            "RF ADC ch1 converter: the LTC2387-18, its differential driver "
            "and their decoupling"),
    )

    return Mechanical(
        name="alpha15", holes=holes, cans=cans, keepouts=(),
        chamfer_mm=chamfer_mm,
        provenance=dict(ALPHA15_MEASUREMENT,
                        hole_inset_mm=list(ALPHA15_HOLE_INSET_MM),
                        hole_inset_note="measured 5.0 / 4.9 mm from each "
                                        "edge; the brief's 6.5 mm is not what "
                                        "the drawing shows",
                        dac_cans_enforced=bool(enforce_dac_cans)))


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------

def report(ctx, layout, mech: Mechanical, limit: int = 8) -> dict:
    """What the mechanical features cost this layout, as real numbers.

    Reports the intruding courtyard area both with and without locked
    placements, for the reason :func:`bdgen.layout.cost.outside_area` gives:
    a locked part is a placement *input*, so counting it measures the
    declaration rather than the placer, and the placer could not act on the
    result either way.  It is still shown, because a locked connector
    sitting on a mounting hole is a mechanical clash the declaration got
    wrong and the loudest possible place for it is a report.

    Does not require :func:`attach` to have been called -- a report on a
    layout the features were never applied to is exactly the "before"
    measurement.
    """
    from bdgen.layout import cost as K

    mech.resolve(ctx)
    kos = mech.placement_keepouts()
    st = K.PlacementState(ctx, layout)

    blocked = tuple(k for k in kos if not k.invert)
    contain = tuple(k for k in kos if k.invert)

    # Reported separately, because they are not comparable quantities.
    # Intrusion area is what it says.  A containment "area", the courtyard
    # falling outside its can, saturates at the courtyard's own area the
    # moment the part is fully clear of the can -- the same property
    # ``outside_area`` has against the board -- so summing the two would let
    # one part 40 mm from its can swamp every real intrusion on the board.
    free_area = K.keepout_area(st, blocked)
    intrusion, intrusions = K.keepout_area(st, blocked, per_part=True,
                                           include_locked=True)
    escape, escapes = K.keepout_area(st, contain, per_part=True,
                                     include_locked=True)

    unfittable = []
    for can in mech.cans:
        if not can.contain:
            continue
        for ref in can.resolved():
            g = ctx.keepout.get(ref)
            if g is None:
                continue
            if g.w > can.box.w + 1e-9 or g.h > can.box.h + 1e-9:
                unfittable.append(
                    "%s courtyard %.2f x %.2f does not fit can %s (%.2f x "
                    "%.2f)" % (ref, g.w, g.h, can.name, can.box.w,
                               can.box.h))

    out = {
        "board_mm": [layout.board.width_mm, layout.board.height_mm],
        "chamfer_mm": mech.chamfer_mm,
        "mounting_holes": len(mech.holes),
        "hole_drill_mm": sorted({h.drill_mm for h in mech.holes}),
        "hole_standoff_mm": sorted({h.standoff_mm for h in mech.holes}),
        "hole_centres_mm": [[round(h.x_mm, 2), round(h.y_mm, 2)]
                            for h in mech.holes],
        "shield_cans": len(mech.cans),
        "shield_cans_enforced": sum(1 for c in mech.cans if c.enforced),
        "can_members": {c.name: list(c.resolved()) for c in mech.cans
                        if c.resolved()},
        "keepouts_enforced": len(blocked),
        "containments_enforced": len(contain),
        "blocked_area_mm2": round(sum(k.area for k in blocked), 1),
        "blocked_fraction_of_board": round(
            sum(k.area for k in blocked)
            / max(layout.board.usable.area, 1e-9), 4),
        "keepout_mm2": round(free_area, 3),
        "keepout_incl_locked_mm2": round(intrusion, 3),
        "can_escape_mm2": round(escape, 3),
        "parts_intruding": len({r for r, _n, _a in intrusions}),
        "parts_intruding_locked": sorted(
            {r for r, _n, _a in intrusions
             if layout.placements[r].locked}),
        "worst_intrusions": [
            {"ref": r, "keepout": n, "mm2": round(a, 3)}
            for r, n, a in sorted(intrusions, key=lambda t: -t[2])[:limit]],
        "can_members_outside": [
            {"ref": r, "can": n.split(":")[0], "outside_mm2": round(a, 3)}
            for r, n, a in sorted(escapes, key=lambda t: -t[2])[:limit]],
        "can_members_outside_count": len({r for r, _n, _a in escapes}),
        "members_too_big_for_their_can": unfittable,
        "provenance": dict(mech.provenance),
    }
    return out


def summary_line(rep: dict) -> str:
    """One line, for a caller that wants a number rather than a dict."""
    return ("keepout %.1f mm2 over %d part(s); %d can member(s) outside; "
            "%d/%d cans enforced; %.1f%% of the usable board blocked"
            % (rep["keepout_incl_locked_mm2"], rep["parts_intruding"],
               rep["can_members_outside_count"],
               rep["shield_cans_enforced"], rep["shield_cans"],
               100.0 * rep["blocked_fraction_of_board"]))


def outline_points(width_mm: float, height_mm: float,
                   chamfer_mm: float = 0.0, origin=(0.0, 0.0)) -> list:
    """Corner points of a rectangular outline with 45-degree chamfers.

    Returned anticlockwise-on-paper from the top-left, ready to be joined
    into a closed polygon.  ``chamfer_mm <= 0`` gives the four square
    corners, so the caller has one code path.  Lives here rather than in the
    emitter because it is geometry, and the emitter should not be the only
    thing that knows the shape of the board.
    """
    ox, oy = origin
    w, h = width_mm, height_mm
    c = max(0.0, min(chamfer_mm, 0.5 * min(w, h)))
    if c <= 0.0:
        return [(ox, oy), (ox + w, oy), (ox + w, oy + h), (ox, oy + h)]
    return [
        (ox + c, oy), (ox + w - c, oy),
        (ox + w, oy + c), (ox + w, oy + h - c),
        (ox + w - c, oy + h), (ox + c, oy + h),
        (ox, oy + h - c), (ox, oy + c),
    ]


def chamfer_clearance_mm(mech: Mechanical, board) -> float:
    """Closest approach of the usable region's corner to a chamfer.

    A sanity check with a purpose: the placer's usable area is the outline
    inset by ``margin_mm``, which is a rectangle, so nothing in the placer
    knows the corners have been cut off.  If this comes back at or below the
    project's ``min_copper_edge_clearance`` of 0.3 mm, the margin is not
    protecting the chamfer and the corners need real keepouts -- see
    :func:`chamfer_keepouts`.
    """
    c = mech.chamfer_mm
    if c <= 0.0:
        return float("inf")
    m = board.margin_mm
    # the chamfer is the line x + y = c; the nearest usable corner is (m, m)
    return (2.0 * m - c) / math.sqrt(2.0)
