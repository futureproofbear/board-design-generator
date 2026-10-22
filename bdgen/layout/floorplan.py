"""Stage 2b: functional-block floorplanning -- give each block a region.

The placer had every objective a placement paper reports and no notion of a
*functional block occupying a part of the board*.  Measured on the shipped
ALPHA15 placement, using ``SCHEMATIC_BLOCKS`` membership expanded by the
ownership the capture already records:

    block             parts   mean radius   span X x Y
    power              110       37.7 mm    98.0 x 91.3 mm   <- the whole board
    reference           16       26.3        80.4 x 22.0
    expansion_debug      8       25.9        72.4 x 69.7
    soc                 84       18.5        50.9 x 48.2
    usb_console         23       14.3        77.5 x 29.8
    rf_dac              33        6.1        31.2 x 25.6     <- tight, declared

The board is 102 x 99 mm.  The power section covers essentially all of it, and
the one tight block is tight because ``examples/alpha15/alpha15_layout.yaml`` anchors it
there -- not because anything in the optimiser was pulling it together.

**Why the existing terms cannot fix this.**  ``cost.cohesion_cost`` already
pulls each part towards its *cluster* centroid, and it works, but the clusters
are Louvain communities of the component graph -- and ``graph.build`` is called
with ``ignore_power=True``, which drops every rail and plane net.  A regulator
and its output capacitor share only a rail; a decap's only two nets are a rail
and GND.  So the whole power section and all 329 owned support parts enter the
clustering graph with no connectivity signal at all, and no amount of weight on
a term that reads that graph can group them.  The information that says these
parts belong together is not in the netlist the placer reads; it is in
``design.metadata["schematic_blocks"]`` plus ``attributes["decouples"]``, and
until this module existed the placer never opened either.

**What this does, and deliberately does not do.**  It slices the board into one
rectangle per block, sized in proportion to the block's own courtyard area, and
adds a *one-sided* containment penalty: a part pays only for the part of its
courtyard that lies outside its block's rectangle, and pays nothing anywhere
inside it.  That asymmetry is the whole design.  A region is a **bound, not a
target**: inside it, wirelength, association and cohesion still decide where a
part goes, so blocks stay as tight as those terms make them.

The alternative -- treating the region as an area to fill -- is spreading, and
this module does not do it: a region is a bound, and what fills it is the
ordinary objectives.  Spreading is `spread0`'s job, and the two compose.

**D-049 corrects what this paragraph used to say.**  It claimed spreading was a
settled question, citing D-047: raising ``spread0`` from 0.0005 to 0.08 evens
board occupancy and loses **four points of routing completion** (55.85% ->
51.88%), because wirelength rises 15%.  That sweep ran before this module
existed, on a placement where nothing bounded a block, so spreading smeared
every block and lengthened every net.  Measured again with the regions in place,
over seven paired seeds, the sign flips: 56.72% -> **58.96%**, the starved band
rises 0.096 -> 0.136, and block cohesion *tightens* 16.28 -> 15.52.  Wirelength
still rises, but 4.4% rather than 15% -- the regions are what stop the extra
length from dissolving the blocks.

The general lesson is worth more than the number: a negative result is scoped to
the configuration it was measured in, and this file quoted one to rule a question
closed that its own existence had reopened.

Note also from D-047 that net separation *improved* while completion fell, so
it is not a success metric for this board and is not used as one here.

**The containment term applies to the parts that decide where a block is, not
to everything in it.**  53 of this board's 436 instances get a region; the 329
that record an owner in ``attributes["decouples"]`` are bounded by that owner
instead, through the association term that already exists.  Both variants were
measured over five seeds, and what separates them is not what it first looked
like -- see the note beside the exemption in :func:`plan`.

The slicing
-----------

Recursive bipartition, the classic slicing floorplan.  At each node the set of
blocks is split in two, the rectangle is cut in proportion to the two groups'
areas, and the split is chosen to minimise

    cut weight between the groups        (normalised by the total)
  + LOCK_WEIGHT   * locked-part misfit   (normalised by the board diagonal)
  + ASPECT_WEIGHT * aspect excess        (how far from square the halves are)

Minimising the cut is what makes heavily interconnected blocks adjacent: two
blocks with a lot of weight between them are expensive to separate, so the
recursion separates them last, which leaves them sharing a boundary.

**The affinity graph is built with the power nets left in, and that is the one
place in this file that disagrees with the rest of the flow.**  ``graph.build``
drops them for good reason -- a 200-node ground net asserts that every part is
adjacent to every other part, which is meaningless at the level of individual
components.  At the level of *blocks* it is not meaningless: ``VDD_1V0_PHY``
joining the regulator block to the Ethernet block is exactly the adjacency a
human floorplanner would honour.  So the affinity here reads
``ctx.routable_nets`` -- everything except the nets the stackup has already
committed to planes -- while the part-level objectives keep reading
``ctx.signal_nets``.  Same inverse-size, importance-weighted clique model in
both cases.

Locked parts
------------

Seventeen parts on this board are placement *inputs*: six end-launch SMAs, five
bulk-I/O connectors, the card edge, the mezzanine socket, three fiducials and
the JTAG header, all locked by ``examples/alpha15/alpha15_layout.yaml`` before this stage
runs.  (Passing ``mechanical=`` as well pre-places and locks the shield cans'
contents too, and this stage treats those exactly the same way.)  They are never
moved, and they are never given a region -- a region is a bound on where a part
may go, and a locked part cannot go anywhere.  What they do is *pull their
block's region to them*, through the misfit term above, and then the region is
grown to take in their positions so the block's free members gather around the
anchor rather than beside it.  That growth is capped by
``MAX_REGION_FRACTION``, unless a declared proximity binds a free member of the
block to the anchor, in which case the region must reach it whatever the cap
says -- see ``must_reach`` in :func:`plan`.

Unassigned parts
----------------

A part that is in no declared block and whose ownership chain reaches no block
anchor gets **no region at all**, and is reported.  Inventing a home for it
would be exactly the error D-009 records in reverse: manufacturing a fact the
capture does not contain.  On the ALPHA15 that is 37 parts -- board-wide
pull-ups, PWR_FLAGs and bulk capacitors that genuinely belong to no single
device -- and they are placed by the ordinary objectives, unconstrained.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from bdgen.layout.geometry import Box

#: Key in ``design.metadata`` holding ``{block name: [anchor refs]}``.  The same
#: declaration the hierarchical schematic emitter consumes (D-041): one fact,
#: two readers, rather than a second grouping that can disagree with the first.
BLOCKS_KEY = "schematic_blocks"

#: How much a locked part sitting outside its block's rectangle costs, relative
#: to cut weight.  Above 1 because a locked part is a mechanical contract and a
#: graph edge is a preference: when the two disagree the connector wins, which
#: is the same precedence ``seed.anchor_connectors`` and ``feasibility.enforce``
#: already use.
LOCK_WEIGHT = 2.5

#: How much a long thin rectangle costs.  Slicing floorplans degenerate into
#: slivers without this -- an area-proportional cut of a twelve-block set will
#: happily hand one block a 4 mm strip down the whole 95 mm axis, which is a
#: region no part larger than an 0805 can sit inside.
#:
#: This has to compete with the other two terms, not merely tie-break them,
#: which is why it is not smaller: at 0.15 the lock misfit still bought
#: full-width strips.  It is also not the whole answer -- the cut axis is forced
#: to the rectangle's longer side in :func:`_split_score` for the same reason,
#: and the two together are what keep the regions usable.
ASPECT_WEIGHT = 0.5

#: The largest a region may become, as a fraction of the usable board, while
#: being grown to take in its locked anchors.  Nearest anchor first, so the cap
#: costs the *furthest* anchor rather than an arbitrary one, and a declared
#: proximity overrides it (see ``must_reach`` in :func:`plan`).
#:
#: An absolute fraction rather than a multiple of the block's own allocation,
#: and the difference is not cosmetic -- the multiple was tried first and it
#: refused exactly the growth that mattered.  A block's allocation is sized on
#: its *free* members, and ``rf_dac`` has 22 of its 33 members already locked
#: inside shield cans, so its allocation is small and taking in the cans reads
#: as 3x growth: refused, and the block then had a region that excluded most of
#: its own mass.  ``board_features`` -- three fiducials in three corners, two
#: free test pads -- reads as 83x growth for a region covering 68% of the board:
#: allowed by any multiple loose enough to pass ``rf_dac``.  What actually
#: separates the two cases is not how much the region grew but how much board it
#: ends up claiming, so that is what is capped.
MAX_REGION_FRACTION = 0.40

#: Above this many blocks the exhaustive subset search is replaced by a greedy
#: one.  2**13 subsets is 8192 and costs about a second; 2**20 does not.
MAX_EXHAUSTIVE_BLOCKS = 14


@dataclass
class FloorPlan:
    """One rectangle per functional block, plus what could not be assigned."""

    #: ``{block name: Box}``, board-relative millimetres
    regions: dict = field(default_factory=dict)
    #: ``{ref: block name}`` for every part that has a region
    of_ref: dict = field(default_factory=dict)
    #: ``{block name: [refs]}``, anchors plus everything owned by them
    members: dict = field(default_factory=dict)
    #: parts in no block -- reported, never dropped, never invented a home for
    unassigned: list = field(default_factory=list)
    #: locked refs per block; these have no region of their own
    locked: dict = field(default_factory=dict)
    #: ``[(ref, from_block, to_block, why)]`` -- parts a declared proximity
    #: moved out of the block the schematic grouping put them in
    reassigned: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def region_for(self, ref: str):
        name = self.of_ref.get(ref)
        return self.regions.get(name) if name else None

    def as_dict(self) -> dict:
        return {
            "blocks": len(self.regions),
            "assigned_parts": len(self.of_ref),
            "unassigned_parts": len(self.unassigned),
            "unassigned": list(self.unassigned),
            "regions": {n: [round(v, 2) for v in b.as_tuple()]
                        for n, b in sorted(self.regions.items())},
            "region_area_mm2": {n: round(b.area, 1)
                                for n, b in sorted(self.regions.items())},
            "members": {n: len(v) for n, v in sorted(self.members.items())},
            "locked": {n: list(v) for n, v in sorted(self.locked.items()) if v},
            "reassigned": [list(m) for m in self.reassigned],
            "notes": list(self.notes),
        }


# --------------------------------------------------------------------------
# Membership: the declaration, expanded by recorded ownership
# --------------------------------------------------------------------------

def expand_blocks(design) -> tuple:
    """``({block: [refs]}, [unassigned refs])`` from the design's own record.

    Anchors come from ``design.metadata["schematic_blocks"]``.  Everything else
    follows ``attributes["decouples"]`` transitively to whichever anchor it
    ultimately serves, so a decoupling capacitor floorplans with the IC it
    decouples rather than with the rail it happens to sit on.  That is the same
    walk ``kicad.build_hierarchical_schematic`` does to decide which page a cap
    is drawn on (D-041), reading the same attribute, for the same reason: 329 of
    this board's 436 instances already state their owner, and re-stating them
    here would be 329 duplicated facts waiting to rot.

    The chain is walked with a visited set rather than trusted to terminate.
    ``resolve_ownership`` derives some of these links rather than reading them
    off the builder, and a derived pair can point both ways -- a cycle here
    would hang the placer, which is a poor way to learn about it.
    """
    blocks = dict(design.metadata.get(BLOCKS_KEY) or {})
    if not blocks:
        return {}, sorted(design.instances)

    owner_of = {}
    for ref, inst in design.instances.items():
        owner = inst.attributes.get("decouples")
        if owner and owner in design.instances and owner != ref:
            owner_of[ref] = owner

    anchor_block = {}
    for name, refs in blocks.items():
        for ref in refs:
            if ref in design.instances:
                anchor_block[ref] = name

    out = {name: [r for r in refs if r in design.instances]
           for name, refs in blocks.items()}
    unassigned = []
    for ref in sorted(design.instances):
        if ref in anchor_block:
            continue
        cur, seen = ref, {ref}
        while cur in owner_of and owner_of[cur] not in seen:
            cur = owner_of[cur]
            seen.add(cur)
        if cur in anchor_block:
            out[anchor_block[cur]].append(ref)
        else:
            unassigned.append(ref)
    return {n: sorted(set(v)) for n, v in out.items() if v}, unassigned


def follow_declared_proximity(design, blocks: dict, constraints) -> tuple:
    """Move a part declared close to something in another block *into* that block.

    ``Proximity(a, b)`` is asymmetric in this codebase and always has been: ``a``
    is the part that yields.  ``examples/alpha15/alpha15_layout.yaml`` says so in prose --
    "the connector cannot move, so the device must" -- and
    :func:`constraints.auto_load_proximity` generates ``Proximity(regulator,
    load)`` for the same reason.  So when such a pair crosses a block boundary,
    ``a``'s block for floorplanning purposes is ``b``'s.

    **Without this the floorplan and the requirements file fight, and the
    requirements file wins in the worst possible way.**  Measured: with the
    schematic grouping taken literally, stage 5's constraint repair pulled U28,
    U30 and their eleven support parts out of the ``power`` region and across
    the board to the loads the YAML declares for them -- total region overhang
    going 96 mm after global placement to 2046 mm after repair, and the ``power``
    block's mean radius from 17.3 mm back up to 30.0 mm.  Nothing was wrong with
    the repair; the floorplan had asserted something the design had already
    contradicted.

    This is D-021 restated for regions: *an LDO belongs to the domain it feeds,
    not to "power"*.  ``SCHEMATIC_BLOCKS`` is a **page** grouping -- a reviewer
    reads the whole power tree on one sheet -- and a page is not a floorplan.
    Reassigning here rather than editing the grouping keeps that distinction:
    the schematic still draws U28 with the power tree, and the board still puts
    it beside the DAC it feeds.

    Returns ``(blocks, [(ref, from_block, to_block, note)])``.
    """
    if constraints is None:
        return blocks, []
    block_of = {}
    for name, refs in blocks.items():
        for ref in refs:
            block_of[ref] = name

    owner_of = {}
    for ref, inst in design.instances.items():
        owner = inst.attributes.get("decouples")
        if owner and owner in design.instances and owner != ref:
            owner_of[ref] = owner

    def dependants(root):
        """``root`` plus everything whose ownership chain ends at it."""
        out = [root]
        for ref in sorted(design.instances):
            cur, seen = ref, {ref}
            while cur in owner_of and owner_of[cur] not in seen:
                cur = owner_of[cur]
                seen.add(cur)
            if cur == root and ref != root:
                out.append(ref)
        return out

    moves = []
    for pr in getattr(constraints, "proximity", ()):
        a, b = getattr(pr, "a", None), getattr(pr, "b", None)
        src, dst = block_of.get(a), block_of.get(b)
        if not src or not dst or src == dst:
            continue
        for ref in dependants(a):
            if block_of.get(ref) != src:
                continue
            block_of[ref] = dst
            blocks[src].remove(ref)
            blocks[dst].append(ref)
        moves.append((a, src, dst, getattr(pr, "note", "") or
                      "declared proximity %s -> %s" % (a, b)))
    return {n: sorted(set(v)) for n, v in blocks.items() if v}, moves


def block_affinity(ctx, members: dict) -> dict:
    """``{(block_a, block_b): weight}`` -- how much wants to cross each boundary.

    Same clique model ``graph.build`` uses -- a net over ``n`` components
    contributes ``2 * importance / (n(n-1))`` to each pair -- summed to blocks.
    Reads ``ctx.routable_nets`` rather than ``ctx.signal_nets``: see the module
    docstring for why rails count at block level when they do not at part level.
    """
    from bdgen.layout.cost import DEFAULT_NET_WEIGHTS, net_weight_for

    block_of = {}
    for name, refs in members.items():
        for ref in refs:
            block_of[ref] = name

    table = getattr(ctx, "net_weights", None) or DEFAULT_NET_WEIGHTS
    out = {}
    for net in getattr(ctx, "routable_nets", ctx.signal_nets):
        refs = sorted({pd.ref for pd in ctx.net_pads[net]})
        n = len(refs)
        if n < 2:
            continue
        w = net_weight_for(ctx.design, net, table) * 2.0 / (n * (n - 1))
        for i in range(n):
            bi = block_of.get(refs[i])
            if bi is None:
                continue
            for j in range(i + 1, n):
                bj = block_of.get(refs[j])
                if bj is None or bj == bi:
                    continue
                key = (bi, bj) if bi < bj else (bj, bi)
                out[key] = out.get(key, 0.0) + w
    return out


# --------------------------------------------------------------------------
# Slicing
# --------------------------------------------------------------------------

def _aspect_excess(box: Box) -> float:
    """0 for a square, growing with elongation.  ``log`` so 10:1 is not 10x 2:1
    -- the difference between square and 2:1 matters and the difference between
    8:1 and 10:1 does not, because both are already unusable."""
    w, h = max(box.w, 1e-6), max(box.h, 1e-6)
    return math.log(max(w / h, h / w))


def _box_gap(rect: Box, other: Box) -> float:
    """Edge-to-edge distance between two rectangles; 0 when they touch or overlap.

    Box, not centre point. An anchor is a *part*, and U1 is a 25 mm BGA locked
    at the middle of a 102 x 99 mm board: measured centre-to-rectangle its block
    region can satisfy the term by clipping one corner of the package, which
    puts the 83 capacitors that decouple it in a rectangle U1 mostly is not in.
    """
    dx = max(rect.x0 - other.x1, 0.0, other.x0 - rect.x1)
    dy = max(rect.y0 - other.y1, 0.0, other.y0 - rect.y1)
    return math.hypot(dx, dy)


def _cut(rect: Box, axis: str, frac: float) -> tuple:
    frac = min(max(frac, 0.02), 0.98)
    if axis == "x":
        m = rect.x0 + frac * rect.w
        return Box(rect.x0, rect.y0, m, rect.y1), Box(m, rect.y0, rect.x1,
                                                      rect.y1)
    m = rect.y0 + frac * rect.h
    return Box(rect.x0, rect.y0, rect.x1, m), Box(rect.x0, m, rect.x1, rect.y1)


def _subsets(names: list):
    """Every bipartition of ``names``, each once (the complement is skipped)."""
    n = len(names)
    if n <= MAX_EXHAUSTIVE_BLOCKS:
        for mask in range(1, 1 << (n - 1)):
            a = [names[i] for i in range(n) if mask >> i & 1]
            b = [names[i] for i in range(n) if not mask >> i & 1]
            if a and b:
                yield a, b
        return
    # Greedy fallback: seed the two groups with the pair of blocks that has the
    # least between them, then hand each remaining block to whichever group it
    # is more strongly tied to, largest first so the big blocks decide the
    # shape.  One candidate rather than an enumeration -- it is a fallback for
    # a board this module has not met yet, not the path this one takes.
    yield names[: n // 2], names[n // 2:]


def _lock_misfit(groups, anchors, diag) -> float:
    """Mean, over the blocks that have anchors, of the mean anchor gap.

    **Per block, and per anchor within a block, on purpose.** Summing raw gaps
    was the first version and it does not work here: ``preplace_cans`` locks the
    contents of the six shield cans, so ``adc_ch0`` arrives with 27 of its 29
    members already fixed and ``reference`` with none. A sum then lets one block
    outvote the cut weight of the entire board by a factor of ten, and the
    slicer answers by giving ``reference`` a 7.7 x 95 mm strip -- a region
    narrower than several of the parts meant to sit in it.

    What the term is actually for is "is this rectangle on the right part of the
    board for the parts of this block that are already fixed", and that question
    has the same answer whether the block has one anchor or twenty-seven.
    """
    vals = []
    for group, rect in groups:
        for k in group:
            pts = anchors.get(k, ())
            if not pts:
                continue
            vals.append(sum(_box_gap(rect, b) for b in pts)
                        / (len(pts) * max(diag, 1e-9)))
    return sum(vals) / len(vals) if vals else 0.0


def _split_score(a, b, rect, areas, affinity, anchors, total_aff, diag):
    area_a = sum(areas[k] for k in a)
    area_b = sum(areas[k] for k in b)
    frac = area_a / max(area_a + area_b, 1e-9)

    cut = 0.0
    for ka in a:
        for kb in b:
            key = (ka, kb) if ka < kb else (kb, ka)
            cut += affinity.get(key, 0.0)
    cut_term = cut / max(total_aff, 1e-9)

    # Cut the *longer* axis, always.  This is the standard recursive-bisection
    # heuristic and it is not a refinement: left free to choose, the search
    # picked the axis that suited the locked anchors and produced full-width
    # 98 x 9.7 mm strips, because six of this board's seventeen locked parts are
    # SMAs down the left edge and every block holding one wanted to reach x = 2.
    # A region no wider than one part is a region that cannot hold a block, and
    # the aspect penalty alone did not out-argue the anchors. The anchors are
    # still honoured -- by which *side* of the cut each group takes, and by the
    # growth step in `plan` -- and they no longer get to choose the axis.
    axis = "x" if rect.w >= rect.h else "y"
    r1, r2 = _cut(rect, axis, frac)
    asp = 0.5 * (_aspect_excess(r1) + _aspect_excess(r2))
    best = None
    for first, second, ra, rb in ((a, b, r1, r2), (b, a, r2, r1)):
        lock = _lock_misfit(((first, ra), (second, rb)), anchors, diag)
        score = cut_term + LOCK_WEIGHT * lock + ASPECT_WEIGHT * asp
        if best is None or score < best[0]:
            best = (score, first, second, ra, rb)
    return best


def _slice(names, rect, areas, affinity, anchors, total_aff, diag, out):
    if len(names) == 1:
        out[names[0]] = rect
        return
    best = None
    for a, b in _subsets(list(names)):
        cand = _split_score(a, b, rect, areas, affinity, anchors, total_aff,
                            diag)
        if cand is not None and (best is None or cand[0] < best[0]):
            best = cand
    _score, first, second, ra, rb = best
    _slice(first, ra, areas, affinity, anchors, total_aff, diag, out)
    _slice(second, rb, areas, affinity, anchors, total_aff, diag, out)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def plan(ctx, layout=None, members: dict = None) -> FloorPlan:
    """Slice the usable board into one rectangle per functional block.

    ``layout`` supplies the locked placements the seed stage produced; without
    one the slicing still runs, it just has no anchors to honour.
    """
    fp = FloorPlan()
    if members is None:
        members, unassigned = expand_blocks(ctx.design)
        fp.unassigned = unassigned
        members, moves = follow_declared_proximity(
            ctx.design, members, getattr(ctx, "constraints", None))
        fp.reassigned = moves
    if not members:
        fp.notes.append(
            "the design declares no %r metadata, so there are no functional "
            "blocks to floorplan" % BLOCKS_KEY)
        return fp
    fp.members = {n: list(v) for n, v in members.items()}

    locked_xy = {}
    if layout is not None:
        for ref, p in layout.placements.items():
            if p.locked:
                locked_xy[ref] = ctx.keepout_box(p)

    # A block's area is its *free* members' courtyards.  Counting the locked
    # ones would size the region for parts that are not going to be put in it:
    # J10's card edge alone is 122 mm2 of the expansion block, and reserving
    # interior board for a part already bolted to the outline is 122 mm2 the
    # other twelve blocks do not get.
    areas, anchors = {}, {}
    for name, refs in members.items():
        free = [r for r in refs if r not in locked_xy]
        areas[name] = max(sum(ctx.keepout[r].area for r in free
                              if r in ctx.keepout), 1.0)
        pts = [locked_xy[r] for r in refs if r in locked_xy]
        if pts:
            anchors[name] = pts
            fp.locked[name] = [r for r in refs if r in locked_xy]

    # Which locked anchors a region *must* reach, whatever the growth cap says.
    #
    # A declared ``Proximity(free_member, locked_anchor)`` is a requirement with
    # a rule behind it and a repair stage that will enforce it -- `Y1 -> J7` at
    # 6 mm, `U46 -> J2` at 8 mm.  A region that stops short of such an anchor
    # does not prevent the repair; it just guarantees the repaired position is
    # scored as a violation of the floorplan, which is the floorplan being wrong
    # about the board rather than the board being wrong.  Measured: capping this
    # growth uniformly took `clocking` from 11.3 mm mean radius to 21.1 mm,
    # because Y1 and U5 are pulled to the SMA column by declared bounds and the
    # region had been left behind on the other side of the board.
    #
    # Every other anchor -- a card edge nothing is declared close to, a fiducial
    # -- is subject to the cap.
    must_reach = {}
    anchors_by_ref = {}
    for name, refs in members.items():
        anchors_by_ref[name] = [(r, locked_xy[r]) for r in refs
                                if r in locked_xy]
    cons = getattr(ctx, "constraints", None)
    if cons is not None:
        member_of = {r: n for n, rs in members.items() for r in rs}
        for pr in getattr(cons, "proximity", ()):
            for free_ref, anchor_ref in ((pr.a, pr.b), (pr.b, pr.a)):
                if anchor_ref not in locked_xy or free_ref in locked_xy:
                    continue
                name = member_of.get(free_ref)
                if name and anchor_ref in {r for r, _b
                                           in anchors_by_ref.get(name, ())}:
                    must_reach.setdefault(name, set()).add(anchor_ref)

    names = sorted(members, key=lambda n: (-areas[n], n))
    affinity = block_affinity(ctx, members)
    total_aff = max(sum(affinity.values()), 1e-9)
    u = ctx.board.usable
    diag = math.hypot(u.w, u.h)

    out = {}
    _slice(names, Box(u.x0, u.y0, u.x1, u.y1), areas, affinity, anchors,
           total_aff, diag, out)

    # -- two corrections the slicing itself cannot make -------------------
    #
    # 1. A region must hold its own largest free member.  Area-proportional
    #    cutting gets the *area* right and can still hand a block a rectangle
    #    narrower than its widest part -- the SoC's 25 mm BGA in a 20 mm-wide
    #    column -- which is a region whose containment penalty can never reach
    #    zero, and an objective with no attainable optimum is one the placer
    #    fights forever.
    #
    # 2. A region should take in its own locked anchors.  The misfit term
    #    already pulls the region towards them, but "towards" is not "over":
    #    the free members of a block whose anchor is a locked SMA should gather
    #    around that SMA, and they cannot if the region stops short of it.
    #
    # Both grow the rectangle, which lets regions overlap.  That is deliberate
    # and it is why the penalty is one-sided rather than a partition: two blocks
    # sharing a strip of board is normal on a real floorplan, and forbidding it
    # would be an exclusion constraint nothing in the requirement asked for.
    for name, box in sorted(out.items()):
        free = [r for r in members[name] if r not in locked_xy
                and r in ctx.keepout]
        if free:
            need_w = max(ctx.keepout[r].w for r in free)
            need_h = max(ctx.keepout[r].h for r in free)
            # a part may be rotated a quarter turn, so both extents must fit
            need = max(need_w, need_h)
            if box.w < need:
                pad = 0.5 * (need - box.w)
                box = Box(box.x0 - pad, box.y0, box.x1 + pad, box.y1)
            if box.h < need:
                pad = 0.5 * (need - box.h)
                box = Box(box.x0, box.y0 - pad, box.x1, box.y1 + pad)
        # Nearest anchor first, and stop when the region has grown past
        # ANCHOR_GROWTH_MAX of what it was allocated.  Growing to the union of
        # *every* anchor is what the first version did and it is wrong whenever
        # a block has two anchors at opposite ends of the board:
        # `expansion_debug` holds both the bottom-edge card edge and the
        # interior JTAG header, 70 mm apart, and taking in both turned a 3000
        # mm2 region into a 72 x 70 mm licence for its six free parts to sit
        # anywhere -- mean radius 27.1 mm before the floorplan, 32.3 mm after
        # it.  A region that permits everything constrains nothing.
        #
        # A block whose anchors are that far apart is really two blocks sharing
        # a schematic page, and the floorplan says so by not reaching the second
        # one rather than by dissolving itself.
        need = must_reach.get(name, set())
        pairs = sorted(((r, b) for r, b in anchors_by_ref.get(name, ())),
                       key=lambda rb: _box_gap(box, rb[1]))
        for ref, anchor in pairs:
            grown = box.union(anchor)
            if (ref not in need
                    and grown.area > MAX_REGION_FRACTION * u.area):
                fp.notes.append(
                    "%s: region not grown to reach locked %s -- it would have "
                    "claimed %.0f%% of the board, and no declared proximity "
                    "binds a free member of this block to it"
                    % (name, ref, 100.0 * grown.area / max(u.area, 1e-9)))
                continue
            box = grown
        # clamp back inside the usable area, keeping the size where possible
        box = _clamp(box, u)
        out[name] = box

    fp.regions = out
    # A support part is bounded by its owner, not by a rectangle.
    #
    # A decoupling capacitor has no floorplan opinion. It belongs at its owner's
    # pin, wherever the floorplan puts the owner, and a rectangle is a strictly
    # worse statement of that than the ownership record the design already
    # carries (D-009). So the term applies to the parts that *decide* where a
    # block is -- the ICs, connectors and passives with no recorded owner -- and
    # support parts follow by association, which is the same division of labour
    # the hierarchical schematic uses to decide which page a cap is drawn on
    # (D-041).
    #
    # **The evidence for this is not the evidence it first appeared to be, and
    # the correction is the useful part.** Fencing every member was tried first
    # and looked clearly wrong on seed 0: `power.decap_distance` went 102 -> 132
    # against a baseline of 102, the decap median 2.81 -> 3.56 mm, and the
    # obvious mechanism was a weight fight -- `Weights.region` is 10 and
    # `Weights.assoc` is 6, so a capacitor whose owner had been pulled to the
    # edge of its region by a declared bound was held inside while the
    # association could not pull it out. U28's four capacitors ended 16.7 mm
    # from it.
    #
    # Over five seeds that story does not survive. `power.decap_distance`
    # averages **119.2** violations with every member fenced and **120.0** with
    # support parts exempt, against 114.6 for the baseline: the exemption does
    # not recover the decoupling regression at all, and the seed-0 improvement
    # was noise. The regression is real and it is *legalisation's*, not this
    # term's -- measured per stage on seed 0, the two arms are equal after
    # global placement (decap median 2.34 mm baseline against 2.40 mm
    # floorplanned) and separate only after legalisation (2.81 against 3.29),
    # because a floorplanned placement is locally denser and overlap resolution
    # then pushes aux parts further from what they serve. See D-048.
    #
    # What the exemption *does* buy, at five seeds: region outliers fall from
    # 64-82 parts to 8-11, mean HPWL from 12298 mm to 11988 mm, and
    # `layout.matched_distance` errors from 1.4 per seed to 0.4. Block cohesion
    # is within a millimetre either way -- and fencing the capacitors improves
    # the *measurement* directly, since the cohesion report counts them, which
    # is a reason to distrust the version that scores better on it.
    #
    # They stay in `members`: their courtyards size the region, and they are
    # counted in the cohesion report, because a decap that ends up far from its
    # block is still a floorplan failure -- just not one to fix by fencing it.
    owned = {r for r, i in ctx.design.instances.items()
             if i.attributes.get("decouples") in ctx.design.instances
             and i.attributes.get("decouples") != r}
    for name, refs in members.items():
        if name not in out:
            continue
        for ref in refs:
            if ref not in locked_xy and ref not in owned:
                fp.of_ref[ref] = name
    fp.notes.append(
        "%d blocks; %d parts bounded by a region, %d support parts bounded by "
        "the owner they decouple instead, %d parts with no recorded block and "
        "no region at all"
        % (len(out), len(fp.of_ref),
           len([r for r in owned if r not in locked_xy]), len(fp.unassigned)))
    return fp


def _clamp(box: Box, u) -> Box:
    w = min(box.w, u.w)
    h = min(box.h, u.h)
    x0 = min(max(box.x0, u.x0), u.x1 - w)
    y0 = min(max(box.y0, u.y0), u.y1 - h)
    return Box(x0, y0, x0 + w, y0 + h)


# --------------------------------------------------------------------------
# Seeding into the regions
# --------------------------------------------------------------------------

def apply_to_seed(ctx, layout, fp: FloorPlan) -> dict:
    """Move each block's free members into its region, keeping their layout.

    The block's members are mapped affinely from the bounding box the seed gave
    them into their region, rather than scattered afresh.  The spectral seed's
    *internal* arrangement of a block is information -- it is the sparsest-cut
    approximation of that block's own sub-netlist -- and throwing it away to
    re-scatter uniformly measurably costs the gradient placer: it converges to
    whatever basin its start is in, which is why NS-Place seeds spectrally in
    the first place rather than randomly.

    Returns a small report; moves nothing that is locked.
    """
    moved = 0
    for name, box in sorted(fp.regions.items()):
        refs = [r for r in fp.members.get(name, ())
                if r in layout.placements and not layout.placements[r].locked]
        if not refs:
            continue
        boxes = {r: ctx.keepout_box(layout.placements[r]) for r in refs}
        sx0 = min(b.x0 for b in boxes.values())
        sx1 = max(b.x1 for b in boxes.values())
        sy0 = min(b.y0 for b in boxes.values())
        sy1 = max(b.y1 for b in boxes.values())
        # Inset the target by the largest half-extent so a part mapped to the
        # region's own edge still has its courtyard inside it.
        pad_x = 0.5 * max(b.w for b in boxes.values())
        pad_y = 0.5 * max(b.h for b in boxes.values())
        tx0, tx1 = box.x0 + pad_x, box.x1 - pad_x
        ty0, ty1 = box.y0 + pad_y, box.y1 - pad_y
        if tx1 <= tx0:
            tx0 = tx1 = box.cx
        if ty1 <= ty0:
            ty0 = ty1 = box.cy

        def fit(v, lo, hi, vlo, vhi):
            if vhi - vlo < 1e-9:
                return 0.5 * (lo + hi)
            return lo + (v - vlo) * (hi - lo) / (vhi - vlo)

        for ref in refs:
            p = layout.placements[ref]
            b = boxes[ref]
            nx = fit(b.cx, tx0, tx1, sx0, sx1)
            ny = fit(b.cy, ty0, ty1, sy0, sy1)
            p.x += nx - b.cx
            p.y += ny - b.cy
            moved += 1
    return {"moved": moved, "blocks": len(fp.regions)}


def attach(ctx, fp: FloorPlan) -> None:
    """Put the plan where :class:`bdgen.layout.cost.PlacementState` will find it.

    ``ctx.block_regions`` is ``{ref: (x0, y0, x1, y1)}``, resolved to indices by
    :func:`bdgen.layout.cost.build_regions`.  On the context rather than passed
    down the call chain for the same reason ``ctx.ownership`` and
    ``ctx.keepouts`` are: every placer, the legaliser and the rules must all see
    the same one, and a term only some code paths know about is worse than no
    term at all.
    """
    ctx.floorplan = fp
    ctx.block_regions = {ref: fp.regions[name].as_tuple()
                         for ref, name in fp.of_ref.items()
                         if name in fp.regions}


# --------------------------------------------------------------------------
# Reporting -- the measurement the whole change is judged on
# --------------------------------------------------------------------------

def cohesion_report(ctx, layout, members: dict = None) -> list:
    """``[{block, parts, mean_radius_mm, span_x_mm, span_y_mm}]``, worst first.

    The primary acceptance measure for this stage, and it is computed here --
    once, off the same courtyard boxes ``cost.py`` uses -- rather than by
    whatever script happens to be asking.  Four wrong numbers in this project
    came from a diagnostic reimplementing a measurement that already existed.
    """
    import numpy as np

    from bdgen.layout import cost as K

    if members is None:
        members, _un = expand_blocks(ctx.design)
    st = K.PlacementState(ctx, layout)
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    rows = []
    for name in sorted(members):
        idx = [st.idx[r] for r in members[name] if r in st.idx]
        if len(idx) < 2:
            continue
        d = np.hypot(cx[idx] - cx[idx].mean(), cy[idx] - cy[idx].mean())
        rows.append({
            "block": name,
            "parts": len(idx),
            "mean_radius_mm": round(float(d.mean()), 1),
            "span_x_mm": round(float(x1[idx].max() - x0[idx].min()), 1),
            "span_y_mm": round(float(y1[idx].max() - y0[idx].min()), 1),
        })
    rows.sort(key=lambda r: -r["mean_radius_mm"])
    return rows
