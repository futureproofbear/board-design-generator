"""Project-specific layout constraints, declared by the design.

Everything else in :mod:`bdgen.layout` is general: it works on any netlist and
derives what it needs. This module is for the part that cannot be derived,
because it is a *decision* about the product rather than a property of the
circuit -- which edge the RF ports come out of, which edge carries the bulk
connectors, how far apart they sit.

Until now those assignments came from a keyword table in :mod:`bdgen.layout.seed`
matching footprint names: ``"sma" -> right``, ``"rj45" -> left``. That is fragile
in two ways worth being explicit about. It guesses from a *library name*, so
renaming a footprint silently relocates a connector; and it is a statement made
by the framework, not by the design, so nothing anywhere records that the
arrangement was intended, and no check can fail when it is violated.

A declared constraint is different in kind: it is an input the design owns, and
it is checkable. ``layout.edge_assignment`` fails when a part is not on the edge
its design asked for, and ``layout.edge_groups_opposite`` fails when two groups
declared opposite have drifted onto adjacent edges. The keyword table survives
only as the fallback for designs that declare nothing.

Typical declaration::

    LayoutConstraints(
        edge_groups=[
            EdgeGroup("rf_ports", RIGHT, refs=("J2", "J3", "J4"),
                      spacing_mm=10.0),
            EdgeGroup("bulk_io", LEFT, refs=("J1", "J8", "J12")),
        ],
        opposite=[("rf_ports", "bulk_io")],
    )
"""
from __future__ import annotations

from dataclasses import dataclass, field

#: Copper-to-board-edge clearance a flush part must respect, in mm.
#:
#: Larger than the project's own ``min_copper_edge_clearance`` of 0.3 mm, and
#: deliberately. The outline is drawn as a 0.1 mm stroke, so its copper-facing
#: side is half a stroke inside the nominal edge, and KiCad measures to that.
#: A setback computed against 0.3 exactly still failed 18 checks with the pads
#: landing 0.30 mm from the nominal edge. 0.75 mm clears it with room, and
#: costs nothing an end-launch cares about -- the connector centre pin
#: overhangs the pad in any case.
FLUSH_EDGE_CLEARANCE_MM = 0.75

LEFT, RIGHT, TOP, BOTTOM = "left", "right", "top", "bottom"
EDGES = (LEFT, RIGHT, TOP, BOTTOM)

_OPPOSITE = {LEFT: RIGHT, RIGHT: LEFT, TOP: BOTTOM, BOTTOM: TOP}

#: Which board dimension a group laid along an edge consumes.
_ALONG_IS_Y = {LEFT: True, RIGHT: True, TOP: False, BOTTOM: False}


def opposite_edge(edge: str) -> str:
    return _OPPOSITE[edge]


@dataclass
class EdgeGroup:
    """A set of parts that must sit along one board edge, in order.

    ``refs`` names the parts explicitly, which is the point -- a reference
    designator is the design's own identifier for a part, so the constraint
    survives a footprint change. ``match`` is a fallback for designs that would
    rather describe a class of part than enumerate it.

    ``spacing_mm`` is the minimum gap between neighbouring courtyards along the
    edge, over and above the courtyards themselves. For RF ports it is a real
    requirement rather than tidiness: an SMA needs finger and spanner access,
    and connector bodies are wider than their footprints.
    """
    name: str
    edge: str
    refs: tuple = ()
    match: tuple = ()
    spacing_mm: float = 1.0
    #: Centre-to-centre spacing along the edge, in mm.  When set it overrides
    #: ``spacing_mm``: engineers specify connector *pitch*, not the gap between
    #: courtyards, because the constraint comes from the mating hardware -- an
    #: SMA needs spanner and cable-boot clearance around its body, which the
    #: footprint's courtyard does not describe.  Specifying the gap instead let
    #: six SMA ports end up on an 11.3 mm pitch here, tighter than the real
    #: board's ~15 mm and below the 12.7 mm that is conventional for SMA.
    pitch_mm: float = 0.0
    #: rotation applied to every member, in degrees. Edge-mounted connectors
    #: usually need to face outward, and which angle achieves that depends on
    #: the footprint's own convention, so it is declared rather than guessed.
    rotation: float = 0.0
    #: "given" keeps ``refs`` order along the edge; "ref" sorts naturally
    order: str = "given"
    #: Place the footprint *origin* on the board outline rather than fitting
    #: the courtyard inside the margin. For an end-launch connector the
    #: outline passes through the footprint origin by construction -- pad 1 is
    #: at (0, 0) and the body clamps the board edge -- so insetting it by the
    #: margin moves the launch off the edge and makes the part unmountable.
    #: Parts in a flush group legitimately overhang the usable area, and
    #: ``layout.outside_board`` knows to expect it.
    flush: bool = False
    #: fraction of the edge to leave clear at each end
    inset: float = 0.02
    note: str = ""

    def __post_init__(self):
        if self.edge not in EDGES:
            raise ValueError("EdgeGroup %r: edge must be one of %s, got %r"
                             % (self.name, ", ".join(EDGES), self.edge))


@dataclass
class DomainSeparation:
    """Minimum distance between two functional domains, in millimetres.

    The MIT 6.155 zoning rule -- analogue furthest from switching power --
    expressed as a number so it can be checked. ``bdgen.layout.graph`` already
    infers domains and uses them to partition the clustering graph; this is the
    same statement made metrically, for the stage where coordinates exist.
    """
    a: str
    b: str
    min_mm: float
    note: str = ""


@dataclass
class Proximity:
    """Two parts that must end up within ``max_mm`` of each other.

    For relationships the netlist implies but does not quantify.  A VCXO and
    the clock generator it feeds are electrically just a net; physically the
    trace between them is a jitter budget, and the constraint that makes the
    board work is a distance.  Measured courtyard edge to courtyard edge, so it
    means what it looks like on the board.
    """
    a: str
    b: str
    max_mm: float
    note: str = ""


#: A rail feeding more members than this is a distribution net -- VDD_3V3
#: reaching dozens of parts across the whole board -- not a point-to-point
#: supply, and a proximity bound on it would pull one regulator toward
#: contradictory positions. Below it, pulling the regulator to every member is
#: consistent rather than contradictory, because they are the same rail's
#: point-to-point loads. Shared with :func:`bdgen.layout.cost.supply_nets`,
#: which the same reasoning already governs on the net-weight side.
AUTO_LOAD_MAX_ACTIVE = 4

#: Distance bound for an auto-derived LDO/linear-regulator-to-load proximity.
#: Matches the range already used for the input-stage regulators declared by
#: hand on this board (12-15 mm); not derived from a noise or IR-drop budget,
#: just the same order of magnitude that has been checked to work.
AUTO_LOAD_PROXIMITY_MM = 15.0

#: How many functional blocks a many-load rail's loads may span and still be
#: treated as point-of-use.  Four, because ``VDD_N3V3_EXP`` spans four
#: (``expansion_debug``, ``adc_ch0``, ``adc_ch1``, ``rf_dac``) and sat 70.8 mm
#: from them, and ``VDD_5V0_ADC`` spans three and sat 72.6 mm.  Above this a
#: single anchor stops being representative of where the rail is needed.
MAX_ANCHOR_BLOCKS = 4


def auto_load_proximity(design, max_mm: float = AUTO_LOAD_PROXIMITY_MM,
                        max_active: int = AUTO_LOAD_MAX_ACTIVE) -> list:
    """A :class:`Proximity` for every linear regulator and the load(s) it serves.

    This is the one entry in this module that is derived rather than declared,
    and it earns the exception. "The LDO should be near the loads" was tried
    as a *derived net weight* first (``cost.supply_nets``) and withdrawn: the
    edge lives in the same weighted graph Louvain/Leiden cluster on, so raising
    it also raises the cohesion of the 28-part power cluster it sits inside,
    and a single edge cannot outvote the cluster its own members belong to.
    U33 (``VDD_1V0_PHY``) stayed 62-72 mm from its load across three weight
    settings; U28 (``VDD_3V3_DAC``) got *worse* when the weight was raised
    from 18 to 45.

    Declaring it instead sidesteps the mechanism that defeated the weight:
    :func:`enforce` runs after clustering and legalisation, searching each
    part's *position*, not its cluster membership, gated on the same
    zero-new-error rule that took the input-stage regulators from 47.3 mm to
    2.4 mm. That path does not care what the clustering step decided.

    The *content* -- which regulator, which loads, at what distance -- is
    exactly what this module's docstring says does not belong here: nothing
    a person decided about this product, all of it read straight from
    ``design.rails`` and ``design.loads``. So the constraint is declared, and
    the declaring is automatic. That is also what makes it apply to every
    design with a power tree, not just one hand-annotated board.
    """
    out = []
    # ref -> functional block, from the decomposition the design already
    # declares. Imported here rather than at module scope: `constraints` is
    # read by the spec loader long before any layout module is needed.
    try:
        from bdgen.layout.floorplan import expand_blocks
        members, _unassigned = expand_blocks(design)
        blocks = {r: name for name, refs in members.items() for r in refs}
    except Exception:
        blocks = {}
    for rail in sorted(design.rails.values(), key=lambda r: r.name):
        if rail.kind not in ("ldo", "linear"):
            continue
        src = rail.source_ref
        if not src or src not in design.instances:
            continue
        loads = sorted({ld.ref for ld in design.loads
                        if ld.rail == rail.name and ld.ref != src
                        and ld.ref in design.instances})
        if not loads:
            continue
        if len(loads) > max_active:
            anchor = _cohesive_anchor(design, loads, blocks)
            if anchor is None:
                continue
            out.append(Proximity(
                src, anchor, max_mm,
                note="auto: %s regulates %s for %d load(s), all inside one "
                     "functional block; anchored to %s, the largest of them"
                     % (src, rail.name, len(loads), anchor)))
            continue
        for ld_ref in loads:
            out.append(Proximity(
                src, ld_ref, max_mm,
                note="auto: %s regulates %s for %s" % (src, rail.name, ld_ref)))
    return out


def _cohesive_anchor(design, loads, blocks):
    """The load to anchor a many-load rail to, or ``None`` if it has no home.

    ``max_active`` used to end the story: a rail feeding more members than that
    was called a distribution net and skipped, on the grounds that a proximity
    bound would pull one regulator toward contradictory positions.  That is
    right for ``VDD_3V3`` -- dozens of parts over the whole board -- and it was
    **wrong for the case that matters**.

    ``VDD_5V0_ADC`` feeds ten parts and was skipped by this rule.  Its LT3045
    then placed 72.6 mm from its loads (max 87.2) with the rail's pads spanning
    54% of the board, because its input chain 12V -> U31 -> U26 is anchored at
    the power inlet and nothing pulled the output stage away.  An LT3045 is
    bought for ultrahigh PSRR *at the point of use*; 72 mm of copper after it
    puts back what it removed, and the sprawl is also why the rail cannot have
    a plane region without splitting one.

    The original objection -- "a proximity bound would pull one regulator toward
    contradictory positions" -- is about emitting a bound to *every* load, which
    is what the few-load path does.  **One** bound, to one anchor, cannot
    contradict itself, so the many-load case needs a different shape rather than
    no shape.  The anchor is the largest load by pin count: a centroid would be
    better and is not available, because :class:`Proximity` bounds a distance
    between two parts and a centroid is not a part.

    The guard that remains is block *spread*.  Loads concentrated in a few
    functional blocks have a consistent place to be pulled toward;
    ``VDD_5V0_ADC``'s ten sit in ``adc_ch0`` (4), ``adc_ch1`` (4) and
    ``reference`` (2), which together are the analogue front end.  A rail whose
    loads are scattered across more blocks than that is a distribution net and
    is still left alone -- there, the objection holds.

    Requiring *one* block was tried first and rejected exactly the case this
    exists for: three adjacent analogue blocks read as "scattered".
    """
    if not blocks:
        return None
    homes = {blocks.get(r) for r in loads}
    homes.discard(None)
    if not homes or len(homes) > MAX_ANCHOR_BLOCKS:
        return None
    return max(loads, key=lambda r: (len(design.instances[r].part.pins), r))


@dataclass
class Between:
    """One part that must sit on the line between two others.

    Two :class:`Proximity` bounds cannot express this, and the difference is not
    academic. Asked to keep the T1 temperature sensor "between the clock
    generator and the RF ADC", two independent distance bounds let the placer
    satisfy one and abandon the other: it put the sensor 0.19 mm from the ADC
    and 29 mm from the clock generator. Both bounds were reasonable; neither
    said anything about the midpoint, because a distance bound has no notion of
    one.

    Measured as distance from the courtyard centre of ``ref`` to the *segment*
    joining the courtyard centres of ``a`` and ``b`` -- so a part anywhere along
    that line satisfies it, which is what "between" means, rather than only the
    exact midpoint.

    ``bias`` shifts the target along the segment: 0.5 is the midpoint, 0.0 sits
    at ``a``, 1.0 at ``b``. Used when "between" really means "between, but
    nearer the hot one".
    """
    ref: str
    a: str
    b: str
    max_mm: float = 5.0
    bias: float = 0.5
    note: str = ""


@dataclass
class MatchedDistance:
    """Several part pairs whose separations must be equal, within a tolerance.

    Distinct from :class:`Proximity`, which bounds a distance. This bounds the
    *spread* of distances across a set, and the two are independent
    requirements: two DAC channels can both be acceptably short and still be
    badly mismatched, which is the case that matters for a dual converter.

    The AD9747 is one package driving two outputs. Its channels were placed
    17.45 mm and 12.41 mm from their connectors -- both short enough on their
    own, a 5 mm skew between channels of the same device. On a 16-bit 250 MSPS
    converter that is a channel-to-channel gain and phase error introduced
    entirely by layout.

    Measured pad-to-pad on the net the two parts share, because that is the
    length that will actually be routed. Declared and checked;
    ``layout.matched_distance`` reports the spread.
    """
    pairs: tuple
    tolerance_mm: float = 1.0
    note: str = ""


@dataclass
class Region:
    """A rectangle, in board fractions, that a named set of parts must sit in.

    For parts whose position is fixed by mechanics but is *not* on an edge --
    a mezzanine connector pair in the middle of the board being the case that
    forced this to exist.  Fractions rather than millimetres so a declaration
    survives a change of outline.
    """
    name: str
    refs: tuple
    x0: float
    y0: float
    x1: float
    y1: float
    rotation: float = 0.0
    note: str = ""

    def box(self, board):
        u = board.usable
        return (u.x0 + self.x0 * u.w, u.y0 + self.y0 * u.h,
                u.x0 + self.x1 * u.w, u.y0 + self.y1 * u.h)


@dataclass
class LayoutConstraints:
    """Everything a design says about where things go."""
    edge_groups: list = field(default_factory=list)
    #: pairs of group names that must end up on opposite edges
    opposite: list = field(default_factory=list)
    domain_separation: list = field(default_factory=list)
    proximity: list = field(default_factory=list)
    matched: list = field(default_factory=list)
    between: list = field(default_factory=list)
    regions: list = field(default_factory=list)
    #: ``{net name or net class: weight}``, merged over
    #: ``cost.DEFAULT_NET_WEIGHTS``.  How much a millimetre costs on that net.
    net_weights: dict = field(default_factory=dict)
    notes: str = ""

    # -- lookup -----------------------------------------------------------
    def group(self, name: str) -> EdgeGroup:
        for g in self.edge_groups:
            if g.name == name:
                return g
        raise KeyError("no edge group %r" % name)

    def members(self, ctx, g: EdgeGroup) -> list:
        """Resolve a group's membership against a design."""
        found = [r for r in g.refs if r in ctx.design.instances]
        if g.match:
            for ref in ctx.refs:
                if ref in found:
                    continue
                inst = ctx.design.instances[ref]
                text = " ".join([inst.footprint or inst.part.footprint or "",
                                 inst.part.description or "",
                                 inst.part.mpn or ""]).lower()
                if any(m.lower() in text for m in g.match):
                    found.append(ref)
        if g.order == "ref":
            from bdgen.model import natural_key
            found.sort(key=natural_key)
        return found

    def assignments(self, ctx) -> dict:
        """``{ref: (edge, group_name)}`` for every constrained part."""
        out = {}
        for g in self.edge_groups:
            for ref in self.members(ctx, g):
                out[ref] = (g.edge, g.name)
        return out

    def missing(self, ctx) -> list:
        """Refs named in a group that the design does not contain.

        Reported rather than ignored: a constraint naming a part that is not
        there is either a typo or a part that was removed, and both are worth
        knowing about.
        """
        out = []
        for g in self.edge_groups:
            for ref in g.refs:
                if ref not in ctx.design.instances:
                    out.append((g.name, ref))
        return out

    def duplicates(self, ctx) -> list:
        """Refs claimed by more than one edge group."""
        seen = {}
        dupes = []
        for g in self.edge_groups:
            for ref in self.members(ctx, g):
                if ref in seen and seen[ref] != g.name:
                    dupes.append((ref, seen[ref], g.name))
                else:
                    seen[ref] = g.name
        return dupes


# --------------------------------------------------------------------------
# Turning a declaration into coordinates
# --------------------------------------------------------------------------

def _along_extent(ctx, ref: str, edge: str, rotation: float) -> float:
    """How much of the edge a part consumes, after its declared rotation."""
    k = ctx.keepout[ref]
    quarter = int(round((rotation % 360.0) / 90.0)) % 2 == 1
    w, h = (k.h, k.w) if quarter else (k.w, k.h)
    return h if _ALONG_IS_Y[edge] else w


def _across_half(ctx, ref: str, edge: str, rotation: float) -> float:
    k = ctx.keepout[ref]
    quarter = int(round((rotation % 360.0) / 90.0)) % 2 == 1
    w, h = (k.h, k.w) if quarter else (k.w, k.h)
    return 0.5 * (w if _ALONG_IS_Y[edge] else h)


def _flush_setback(ctx, ref: str, g) -> float:
    """How far this part's origin must sit inside the outline.

    An end-launch connector wants its signal pad *at* the board edge -- that is
    what the launch is -- but copper at the edge violates the
    ``min_copper_edge_clearance`` the same design sets to 0.3 mm.

    A fixed setback is not enough, and assuming one was wrong: the Samtec
    end-launch has its signal pad at local x = 0 but its two ground pads at
    x = -0.25 with a width of 1.35, so copper reaches 0.925 mm *behind* the
    origin. Setting back by the clearance alone still left 18
    ``copper_edge_clearance`` violations. So the setback is measured from the
    footprint: however far its copper extends behind the origin, plus the
    clearance.

    Returns 0 when the footprint has no copper behind its origin, which is the
    case a fixed constant would have handled correctly by accident.

    **A card edge is the exception, and inverts the rule.** An end-launch SMA
    wants its pad *near* the edge and must not touch it; a card edge's fingers
    *are* the connector and must run onto the outline, which is then plated and
    chamfered. Applying the clearance to one left the ALPHA15 expansion fingers
    stopping 0.75 mm short of the board edge -- close enough to look right in a
    render and a connector that cannot mate once fabricated. So a part whose
    ``card_edge`` attribute is set gets the measured setback with no clearance
    added, putting its finger ends exactly on the outline.
    """
    from bdgen.layout import geometry as _geo
    geom = _geo.load(ctx.geom[ref].name if ref in ctx.geom else "")
    pads = [p for p in geom.pads if p.electrical]
    if not pads:
        return FLUSH_EDGE_CLEARANCE_MM

    inst = getattr(getattr(ctx, "design", None), "instances", {}).get(ref)
    card_edge = bool(inst is not None
                     and inst.part.attributes.get("card_edge"))

    # inward direction in footprint-local coordinates, after the declared
    # rotation: how far copper reaches in the direction *away* from the board
    behind = 0.0
    for p in pads:
        dx, dy = _geo.transform(p.x, p.y, 0.0, 0.0, g.rotation, False)
        hw, hh = 0.5 * p.w, 0.5 * p.h
        if int(round((g.rotation % 360.0) / 90.0)) % 2 == 1:
            hw, hh = hh, hw
        if g.edge == LEFT:
            behind = max(behind, -(dx - hw))
        elif g.edge == RIGHT:
            behind = max(behind, dx + hw)
        elif g.edge == TOP:
            behind = max(behind, -(dy - hh))
        else:
            behind = max(behind, dy + hh)
    if card_edge:
        return max(behind, 0.0)
    return max(behind, 0.0) + FLUSH_EDGE_CLEARANCE_MM


def plan_edge(ctx, g: EdgeGroup, members: list) -> tuple:
    """Positions for one edge group.  Returns ``(placements, problems)``.

    Members are packed along the edge in order, each consuming its own courtyard
    extent plus ``spacing_mm``, and the whole run is centred on the edge. Packing
    by real extents rather than spreading centres evenly is what stops a 306 mm²
    RJ45 and a 69 mm² SMA being given the same slot -- which is how an
    "anchored" connector ends up overlapping its neighbour before the legaliser
    has even run.

    A group that does not fit is reported, not squeezed. An edge is a hard
    dimension; quietly overlapping two connectors to make a declaration come out
    true would hide a genuine mechanical infeasibility.
    """
    u = ctx.board.usable
    problems = []
    if not members:
        return {}, problems

    board = ctx.board

    # A flush group measures along the *outline*, not the usable area. Its
    # members are card-edge fingers or end-launch bodies that sit on the edge by
    # definition, so subtracting the margin from the length available to them
    # asks the wrong question -- and answers it wrongly: the mezzanine module's
    # 64.4 mm finger strip was reported as not fitting a 67.6 mm board because
    # 63.0 mm of it was deemed usable.
    #
    # The margin exists to keep copper away from the cut edge. A part whose
    # whole purpose is to reach the cut edge is exempt from it, which is already
    # true in `_flush_setback` and in `layout.outside_board`. This is the third
    # place that had to learn it.
    along_len = u.h if _ALONG_IS_Y[g.edge] else u.w
    # A flush group waives the *inset*, not the margin.
    #
    # The first version of this waived the margin too, measuring along the full
    # outline. That is wrong, and the way it was wrong is worth keeping: it let
    # the flush RF SMA column spread over the whole 99 mm edge instead of the
    # 95 mm usable, and J7 ended up 0.448 mm2 inside MH3's standoff keepout. The
    # margin along an edge is contested by the corner standoffs, not by the edge.
    #
    # The inset is different. It is a cosmetic allowance against crowding the
    # corners, and a card edge that spans most of the board deliberately ignores
    # it: the module's 64.4 mm finger strip does fit the 65.6 mm usable width and
    # did not fit the 63.0 mm that a 2% inset left of it.
    inset = 0.0 if g.flush else g.inset * along_len
    usable_len = along_len - 2.0 * inset

    extents = [_along_extent(ctx, r, g.edge, g.rotation) for r in members]
    if g.pitch_mm:
        # gap between neighbours i and i+1 that realises the declared pitch
        gaps = [max(g.pitch_mm - 0.5 * (extents[i] + extents[i + 1]), 0.0)
                for i in range(len(extents) - 1)]
    else:
        gaps = [g.spacing_mm] * max(len(extents) - 1, 0)
    need = sum(extents) + sum(gaps)
    if need > usable_len + 1e-9:
        problems.append(
            "edge group %r needs %.1f mm along the %s edge (%d part(s) plus "
            "%.1f mm spacing) but only %.1f mm is usable"
            % (g.name, need, g.edge, len(members),
               g.pitch_mm or g.spacing_mm, usable_len))

    # centre the run, then walk it
    slack = max(usable_len - need, 0.0)
    cursor = inset + 0.5 * slack

    out = {}
    for k, (ref, extent) in enumerate(zip(members, extents)):
        gap = gaps[k] if k < len(gaps) else 0.0
        centre_along = cursor + 0.5 * extent
        if g.flush:
            # Put the footprint origin on the outline. The courtyard centre is
            # then the origin plus the courtyard own rotated offset, which is
            # what the caller converts back through _origin_for().
            from bdgen.layout import geometry as _geo
            kb = ctx.keepout[ref]
            dx, dy = _geo.transform(kb.cx, kb.cy, 0.0, 0.0, g.rotation, False)
            b = _flush_setback(ctx, ref, g)
            if g.edge == LEFT:
                cx, cy = b + dx, u.y0 + centre_along
            elif g.edge == RIGHT:
                cx, cy = board.width_mm - b + dx, u.y0 + centre_along
            elif g.edge == TOP:
                cx, cy = u.x0 + centre_along, b + dy
            else:
                cx, cy = u.x0 + centre_along, board.height_mm - b + dy
        else:
            across = _across_half(ctx, ref, g.edge, g.rotation)
            if g.edge == LEFT:
                cx, cy = u.x0 + across, u.y0 + centre_along
            elif g.edge == RIGHT:
                cx, cy = u.x1 - across, u.y0 + centre_along
            elif g.edge == TOP:
                cx, cy = u.x0 + centre_along, u.y0 + across
            else:
                cx, cy = u.x0 + centre_along, u.y1 - across
        out[ref] = (cx, cy, g.rotation, g.edge, g.name)
        cursor += extent + gap
    return out, problems


def plan(ctx, cons: LayoutConstraints) -> tuple:
    """Positions for every declared edge group.  ``(plan, problems)``.

    ``plan`` maps ``ref -> (courtyard_cx, courtyard_cy, rotation, edge, group)``.
    Coordinates are *courtyard centres*; the caller converts to footprint
    origins, because that offset is a footprint property and belongs with the
    geometry rather than here.
    """
    problems = [
        "edge group %r names %s, which is not in the design" % (grp, ref)
        for grp, ref in cons.missing(ctx)]
    problems += [
        "%s is claimed by both %r and %r" % d for d in cons.duplicates(ctx)]

    for a, b in cons.opposite:
        try:
            ga, gb = cons.group(a), cons.group(b)
        except KeyError as exc:
            problems.append("opposite pair references %s" % exc)
            continue
        if gb.edge != opposite_edge(ga.edge):
            problems.append(
                "groups %r (%s) and %r (%s) are declared opposite but %s is "
                "not opposite %s" % (a, ga.edge, b, gb.edge, ga.edge, gb.edge))

    out = {}
    for g in cons.edge_groups:
        got, probs = plan_edge(ctx, g, cons.members(ctx, g))
        out.update(got)
        problems += probs

    for reg in cons.regions:
        got, probs = plan_region(ctx, reg)
        out.update(got)
        problems += probs
    return out, problems


def plan_region(ctx, reg) -> tuple:
    """Positions for a :class:`Region`'s members, packed down its long axis.

    A region is a rectangle in the board interior, so unlike an edge group there
    is no outward direction to face: members are laid along whichever axis of the
    region is longer, centred across the other.
    """
    problems = []
    members = [r for r in reg.refs if r in ctx.design.instances]
    for r in reg.refs:
        if r not in ctx.design.instances:
            problems.append("region %r names %s, which is not in the design"
                            % (reg.name, r))
    if not members:
        return {}, problems

    x0, y0, x1, y1 = reg.box(ctx.board)
    vertical = (y1 - y0) >= (x1 - x0)
    span = (y1 - y0) if vertical else (x1 - x0)

    extents = []
    for r in members:
        k = ctx.keepout[r]
        quarter = int(round((reg.rotation % 360.0) / 90.0)) % 2 == 1
        w, h = (k.h, k.w) if quarter else (k.w, k.h)
        extents.append(h if vertical else w)
    need = sum(extents) + 2.0 * (len(members) - 1)
    if need > span + 1e-9:
        problems.append(
            "region %r needs %.1f mm along its long axis but the region is "
            "only %.1f mm" % (reg.name, need, span))

    cursor = 0.5 * max(span - need, 0.0)
    out = {}
    for r, extent in zip(members, extents):
        along = cursor + 0.5 * extent
        if vertical:
            cx, cy = 0.5 * (x0 + x1), y0 + along
        else:
            cx, cy = x0 + along, 0.5 * (y0 + y1)
        out[r] = (cx, cy, reg.rotation, "interior", reg.name)
        cursor += extent + 2.0
    return out, problems
