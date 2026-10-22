"""Stage 2: seeding -- anchors, then a spectral layout for everything else.

First-order placers are notoriously sensitive to their starting point, which is
the reason Cheng, Ho & Holtz open NS-Place with a spectral seed rather than a
random one.  Two things go in before any optimisation:

**Anchors.**  Board-edge connectors are not placement outputs, they are inputs:
an RJ45, a barrel jack and an SMA have mechanical contracts with the enclosure,
and a placer that moves them is solving the wrong problem.  They are pinned to
the edge they belong on and locked.  The central IC goes to the board's centre
of mass, because everything else is measured against it.

**Spectral layout for the rest.**  Collapse the netlist hypergraph to a
component graph via the clique model (already done in
:mod:`bdgen.layout.graph`), form the normalised Laplacian, and use the
eigenvectors of its smallest non-trivial eigenvalues as coordinates.  Solving

    min  x'Lx + y'Ly
    s.t. v'x = 0, v'y = 0,  x'Vx = c1, y'Vy = c2, x'Vy = c3

approximates the sparsest cut, so components that are strongly connected land
near each other.  The linear constraints centre the layout and the quadratic
ones spread it over both axes, which together rule out the trivial solution of
putting everything at one point.

The eigenvector coordinates are meaningful only up to sign and rotation, so
this generates the candidate flips and quarter-turns and keeps whichever scores
best on the real cost function -- Cheng's approach, and cheap: eight variants
of one eigensolve.
"""
from __future__ import annotations

import math

import numpy as np

from bdgen.layout import cost as K
from bdgen.layout.model import Layout, Placement, TOP, BOTTOM


# --------------------------------------------------------------------------
# Anchors
# --------------------------------------------------------------------------

#: Which board edge a connector kind belongs on.  Anything unrecognised is
#: placed on the nearest edge to where the spectral layout wanted it, which is
#: better than asserting a side the mechanical design has not agreed to.
_EDGE_HINTS = (
    ("rj45", "left"), ("_rj", "left"), ("ethernet", "left"),
    ("usb", "left"), ("barreljack", "left"), ("barrel", "left"),
    ("sma", "right"), ("coaxial", "right"), ("bnc", "right"),
    ("microsd", "bottom"), ("sd_", "bottom"), ("card", "bottom"),
    ("pinsocket", "top"), ("pinheader", "top"), ("idc", "top"),
    ("jtag", "top"),
)


def _edge_for(ctx, ref: str) -> str:
    inst = ctx.design.instances[ref]
    text = " ".join([inst.footprint or inst.part.footprint or "",
                     inst.part.description or "", inst.part.mpn or ""]).lower()
    for key, edge in _EDGE_HINTS:
        if key in text:
            return edge
    return ""


def _origin_for(ctx, ref: str, cx: float, cy: float, rotation: float,
                flipped: bool = False) -> tuple:
    """Footprint origin that puts the courtyard centre at ``(cx, cy)``.

    The courtyard is not generally centred on the footprint origin -- a
    horizontal barrel jack's is 6.2 mm off it -- and that offset **rotates with
    the part**.  Subtracting the unrotated offset works only at 0 degrees; at a
    quarter turn it displaces the part by the offset's full length in the wrong
    axis.  On this board that put 105 mm2 of connector courtyard outside the
    outline and produced a courtyard overlap that KiCad found and the placer's
    own metrics did not, because the placer had computed the position it then
    checked.
    """
    from bdgen.layout import geometry as geo
    k = ctx.keepout[ref]
    dx, dy = geo.transform(k.cx, k.cy, 0.0, 0.0, rotation, flipped)
    return cx - dx, cy - dy


def preplace_cans(ctx, layout: Layout, mech, clearance: float = 0.15) -> dict:
    """Place each shield can's contents inside it, and lock them.

    A shield can is not a constraint to be discovered, it is a **known
    position** -- the can is a physical part soldered to the board, and its
    contents are inside it or the design is wrong. So its members are placed
    like the board-edge connectors are: laid out where they belong, locked, and
    the rest of the board arranged around them.

    Enforcing cans as *constraints* was tried and does not work. A can is
    exclusive, so the four ADC cans occupied the left strip that the DAC, clock
    and ADC anchors all needed, and the placer -- correctly optimising an
    objective that now contradicted itself -- exiled the AD9747 to 45 mm from
    the connector it drives. Layout rule errors went from 5 to 14 and overlap
    from 0 to 0.397 mm2.

    Pre-placing inverts that. It also happens to satisfy the converter-to-SMA
    anchors for free, which is not a coincidence: the can rows are centred
    within 0.15 mm of their SMAs on the real board -- ``can_dac_out0`` at
    y = 14.9 against J2 at 14.75, and so on down the edge -- because each can
    holds one channel and sits in line with the connector it feeds.

    Members are shelf-packed largest first, courtyard-aware. Anything that will
    not fit is reported rather than dropped: a can that cannot hold its contents
    is a real finding about either the measurement or the netlist.

    Returns ``{"placed": n, "cans": [...], "overflow": [...]}``.
    """
    if mech is None:
        return {"placed": 0, "cans": [], "overflow": []}

    placed = 0
    detail = []
    overflow = []

    # A can's box is a measurement of where the can sits, and nothing
    # guarantees it clears the mounting-hole standoffs.  On this board it does
    # not: `can_dac_out0` starts at x 6.0, y 8.6 and MH1's 8 mm standoff
    # keepout reaches x 9.0, y 8.9, so the first slot the shelf-packer hands
    # out overlaps it -- and because these placements are *locked*, the
    # legaliser cannot repair it afterwards.  It surfaced as
    # `layout.keepout: U46 courtyard intrudes keepout 'MH1' (locked
    # placement)`, which is the worst kind of finding: a violation that the
    # rest of the flow is powerless to act on.
    #
    # So the packer skips slots that intrude anything mechanical.  Only holes
    # and standalone keepouts are consulted, never the cans' own: a can's
    # exclusion keepout exempts its members and its containment keepout
    # requires them, so feeding those back in here would either be a no-op or
    # forbid every position inside the can.
    hard = tuple(mech.hole_keepouts()) + tuple(getattr(mech, "keepouts", ()))

    def intrudes(ref, x0, y0, x1, y1):
        for k in hard:
            if not k.applies_to(ref, TOP):
                continue
            b = k.box
            if (min(b.x1, x1) - max(b.x0, x0) > 0.0
                    and min(b.y1, y1) - max(b.y0, y0) > 0.0):
                return True
        return False

    for can in getattr(mech, "cans", ()):
        if not can.enforced:
            continue
        members = [r for r in (can.members or can.refs) if r in ctx.refs]
        if not members:
            continue
        box = can.box
        members.sort(key=lambda r: -ctx.keepout[r].area)

        # shelf pack inside the can
        x = box.x0 + clearance
        y = box.y0 + clearance
        row_h = 0.0
        fitted = []
        for ref in members:
            k = ctx.keepout[ref]
            w, h = k.w, k.h
            if x + w > box.x1 - clearance and x > box.x0 + clearance:
                x = box.x0 + clearance
                y += row_h + clearance
                row_h = 0.0
            # walk along the shelf, and then onto the next shelf, until the
            # slot is clear of the board's mechanical features
            while (x + w <= box.x1 - clearance
                    and y + h <= box.y1 - clearance
                    and intrudes(ref, x, y, x + w, y + h)):
                x += clearance + 0.5
                if x + w > box.x1 - clearance:
                    x = box.x0 + clearance
                    y += (row_h if row_h else h) + clearance
                    row_h = 0.0
            if (x + w > box.x1 - clearance
                    or y + h > box.y1 - clearance):
                overflow.append((can.name, ref))
                continue
            cx = x + 0.5 * w
            cy = y + 0.5 * h
            ox, oy = _origin_for(ctx, ref, cx, cy, 0.0)
            layout.placements[ref] = Placement(
                ref=ref, x=ox, y=oy, rotation=0.0, side=TOP, locked=True,
                note="pre-placed inside shield can %r" % can.name)
            fitted.append(ref)
            placed += 1
            x += w + clearance
            row_h = max(row_h, h)

        detail.append({"can": can.name, "fitted": len(fitted),
                       "members": len(members),
                       "fill_pct": round(100.0 * sum(
                           ctx.keepout[r].area for r in fitted)
                           / max(box.area, 1e-9), 1)})
    return {"placed": placed, "cans": detail, "overflow": overflow}


def anchor_connectors(ctx, layout: Layout, refs=None,
                      constraints=None) -> dict:
    """Pin board-edge connectors to their edges and lock them.

    ``constraints`` is a :class:`bdgen.layout.constraints.LayoutConstraints`
    declared by the design.  When given it is authoritative: each group's
    members are packed along its edge in declared order, by real courtyard
    extents.  Anything the declaration does not mention, and every connector in
    a design that declares nothing, falls back to the footprint-name keyword
    table below.

    The distinction matters more than it looks.  The keyword table is a guess
    made by the framework from a *library name*; on this board it put the six
    SMA ports on the right and the bulk connectors on the left, which is a
    mirror image of the real product -- self-consistent, electrically legal, and
    wrong in the one way that costs analogue performance.  Nothing could have
    caught it, because nothing had been told the answer.

    Returns ``{ref: edge}`` for what was anchored.
    """
    from bdgen.layout import constraints as cmod
    from bdgen.layout import graph as gmod

    if refs is None:
        refs = [r for r in ctx.refs
                if gmod._is_connector(ctx.design.instances[r])]
    refs = list(refs)
    placed = {}

    # -- declared constraints win -----------------------------------------
    problems = []
    if constraints is not None:
        planned, problems = cmod.plan(ctx, constraints)
        for ref, (cx, cy, rot, edge, group) in sorted(planned.items()):
            if ref not in ctx.design.instances:
                continue
            ox, oy = _origin_for(ctx, ref, cx, cy, rot)
            layout.placements[ref] = Placement(
                ref=ref, x=ox, y=oy, rotation=rot, side=TOP,
                locked=True,
                note="declared: %s group on the %s edge" % (group, edge))
            placed[ref] = edge
        layout.provenance["constraint_problems"] = problems

    # -- keyword fallback for whatever is left ----------------------------
    by_edge: dict = {}
    for ref in sorted(r for r in refs if r not in placed):
        edge = _edge_for(ctx, ref)
        if edge:
            by_edge.setdefault(edge, []).append(ref)

    # Pack each edge with the same routine the declared path uses. This used to
    # spread courtyard *centres* evenly along the edge -- ``frac = (i+0.5)/n``
    # -- which ignores how wide the parts are, and is precisely the mistake
    # ``plan_edge``'s own docstring warns about.
    #
    # It survived only because every connector it had ever placed was small. The
    # ALPHA15 expansion card edge is 72.44 mm wide, the widest part on the
    # board, and even spreading put its centre at x = 26.5: the courtyard then
    # ran from x = -9.72, hanging 9.7 mm off the left edge, and overlapped the
    # locked RJ45 by 41.5 mm2. Both parts being locked, no downstream stage
    # could repair it, so the whole placement was illegal and stayed illegal.
    #
    # Two wrong answers from one root cause -- off the board, and on top of
    # another part -- is the signature of duplicated logic that drifted from the
    # version that was maintained. So this now calls the maintained version
    # rather than reimplementing it.
    for edge, members in sorted(by_edge.items()):
        grp = cmod.EdgeGroup(name="inferred_%s" % edge, edge=edge,
                             refs=tuple(members), order="given")
        got, probs = cmod.plan_edge(ctx, grp, members)
        problems.extend(probs)

        # An edge a declared group already owns is not free space. `plan_edge`
        # only ever sees the members it is given, so planning the *inferred*
        # connectors for an edge says nothing about what the *declared* groups
        # put there -- and the declared ones are already locked.
        #
        # The ALPHA15 carrier found this the hard way. Its mezzanine socket is a
        # 94 mm card-edge part with no declared group, so the keyword fallback
        # sent it to the bottom edge, which the declared `expansion` group
        # already occupies. 220.94 mm2 of overlap between two locked parts, which
        # no later stage could repair.
        #
        # So a proposed position is checked against everything already locked,
        # and a colliding part is simply left free rather than locked somewhere
        # wrong. Leaving it to the optimiser is the right failure mode: a part
        # the fallback guessed at has no product requirement behind its position,
        # unlike a declared one, so there is nothing to preserve by forcing it.
        occupied = [ctx.keepout_box(p) for r, p in layout.placements.items()
                    if p.locked and r not in members]
        for ref, (cx, cy, rot, _edge, _name) in sorted(got.items()):
            ox, oy = _origin_for(ctx, ref, cx, cy, rot)
            cand = Placement(ref=ref, x=ox, y=oy, rotation=rot, side=TOP)
            box = ctx.keepout_box(cand)
            clash = [b for b in occupied
                     if min(box.x1, b.x1) - max(box.x0, b.x0) > 0.0
                     and min(box.y1, b.y1) - max(box.y0, b.y0) > 0.0]
            if clash:
                problems.append(
                    "inferred %s edge for %s collides with a declared "
                    "placement; left free for the optimiser" % (edge, ref))
                layout.provenance.setdefault("edge_inference_refused", []
                                             ).append(ref)
                continue
            layout.placements[ref] = Placement(
                ref=ref, x=ox, y=oy, rotation=rot, side=TOP,
                locked=True, note="inferred from footprint name: %s edge"
                                  % edge)
            placed[ref] = edge
            occupied.append(box)
    layout.provenance["constraint_problems"] = problems
    return placed


def anchor_central(ctx, layout: Layout, ref: str = "") -> str:
    """Put the largest device at the centre of the usable area and lock it.

    "Establish the centre of mass": the biggest package has the most pins, the
    most escape routing and the least freedom, so every other decision is
    cheaper to make around it than the reverse.
    """
    if not ref:
        movable = [r for r in ctx.refs
                   if r not in layout.placements
                   or not layout.placements[r].locked]
        if not movable:
            return ""
        ref = max(movable, key=lambda r: ctx.keepout[r].area)
    u = ctx.board.usable

    # The centre is a preference, not a requirement, and it loses to anything
    # already locked. This used to place and lock unconditionally, which was
    # correct-by-luck: the only design it ran on had a 784-ball BGA as its
    # largest part, and a 25 mm square at the centre of a 102 x 99 mm board
    # happens to clear the shield cans on the left strip.
    #
    # Take the SoC off onto a mezzanine and the largest part becomes a 38.5 mm
    # mezzanine connector, which does not clear them: it landed on top of two
    # parts that preplace_cans had already locked inside a can, for 1.02 mm2 of
    # overlap that no later stage could repair because all three were locked.
    #
    # So the search is explicit. Stage 02 of the precedence says a can is a
    # known position and stage 03 only fills what is left; that ordering is
    # meaningless unless this function actually honours it.
    taken = [ctx.keepout_box(p) for p in layout.placements.values() if p.locked]

    def clear(cx, cy):
        box = ctx.keepout_box(Placement(
            ref=ref, x=_origin_for(ctx, ref, cx, cy, 0.0)[0],
            y=_origin_for(ctx, ref, cx, cy, 0.0)[1],
            rotation=0.0, side=TOP))
        if not u.contains(box):
            return None
        for t in taken:
            if (min(box.x1, t.x1) - max(box.x0, t.x0) > 0.0
                    and min(box.y1, t.y1) - max(box.y0, t.y0) > 0.0):
                return None
        return box

    # Rings outward from the centre on a 1 mm lattice. Ordered by true distance
    # so the result is the *nearest* free centre rather than the first one a
    # scan order happens to reach, and deterministic for a given board.
    best = (u.cx, u.cy)
    if clear(u.cx, u.cy) is None:
        cands = []
        step = 1.0
        reach = int(max(u.w, u.h) / step) + 1
        for i in range(-reach, reach + 1):
            for j in range(-reach, reach + 1):
                if i == 0 and j == 0:
                    continue
                cands.append((i * i + j * j, i * step, j * step))
        cands.sort()
        for _d, dx, dy in cands:
            if clear(u.cx + dx, u.cy + dy) is not None:
                best = (u.cx + dx, u.cy + dy)
                break
        else:
            # Nothing fits. Locking it anyway would hand the legaliser an
            # unsolvable problem and call it a floorplan, so leave it free and
            # let the placer negotiate for the space like everything else.
            layout.provenance["central_device_unplaced"] = ref
            return ""

    ox, oy = _origin_for(ctx, ref, best[0], best[1], 0.0)
    off = ((best[0] - u.cx) ** 2 + (best[1] - u.cy) ** 2) ** 0.5
    layout.placements[ref] = Placement(
        ref=ref, x=ox, y=oy, rotation=0.0, side=TOP,
        locked=True,
        note=("central device, anchors the floorplan"
              if off < 1e-9 else
              "central device, %.1f mm off centre to clear locked parts" % off))
    return ref


# --------------------------------------------------------------------------
# Spectral layout
# --------------------------------------------------------------------------

def spectral_coords(g, refs=None) -> tuple:
    """Coordinates from the two smallest non-trivial Laplacian eigenvectors.

    Uses the normalised Laplacian ``L = I - R^-1/2 A R^-1/2``.  Working with
    the symmetric normalised form rather than the raw ``D - A`` matters on this
    graph: component degrees span four orders of magnitude, from a two-pin
    resistor to a 784-ball BGA, and the unnormalised Laplacian's low
    eigenvectors just pick out the high-degree nodes.

    Returns ``(x, y)`` arrays, mean-centred and scaled to unit RMS.  Isolated
    nodes get zero, which puts them at the centroid -- the honest answer for a
    node with no connectivity to reason from.
    """
    order = list(refs if refs is not None else g.refs)
    n = len(order)
    if n == 0:
        return np.zeros(0), np.zeros(0)
    idx = {r: i for i, r in enumerate(order)}

    A = np.zeros((n, n))
    for a in order:
        ia = idx[a]
        for b, w in g.neighbours(a).items():
            ib = idx.get(b)
            if ib is None or w <= 0.0:
                continue
            A[ia, ib] = w
    A = 0.5 * (A + A.T)

    deg = A.sum(axis=1)
    with np.errstate(divide="ignore"):
        dinv = np.where(deg > 0, 1.0 / np.sqrt(deg), 0.0)
    L = np.eye(n) - (A * dinv[:, None]) * dinv[None, :]
    L = 0.5 * (L + L.T)

    vals, vecs = np.linalg.eigh(L)
    # skip the trivial eigenvector(s): the constant one, plus one per isolated
    # node, all of which sit at eigenvalue ~0 and carry no layout information
    trivial = max(1, int(np.sum(vals < 1e-9)))
    pick = [i for i in range(trivial, n)][:2]
    while len(pick) < 2:
        pick.append(0)

    out = []
    for i in pick:
        v = vecs[:, i] * dinv          # undo the normalisation
        v = v - v.mean()
        s = float(np.sqrt(np.mean(v ** 2)))
        out.append(v / s if s > 1e-12 else v)
    return out[0], out[1]


def _spread_to_board(x, y, ctx, refs) -> tuple:
    """Affinely map spectral coordinates into the usable board area.

    Scaled so the *courtyards* fit, not the centres: mapping centres to the
    full extent puts half of every edge component outside the board and hands
    the legaliser a problem it did not need to solve.
    """
    u = ctx.board.usable
    pad = 0.5 * max(math.sqrt(ctx.keepout[r].area) for r in refs) if refs \
        else 0.0
    x0, x1 = u.x0 + pad, u.x1 - pad
    y0, y1 = u.y0 + pad, u.y1 - pad
    if x1 <= x0 or y1 <= y0:
        x0, x1, y0, y1 = u.x0, u.x1, u.y0, u.y1

    def fit(v, lo, hi):
        vmin, vmax = float(v.min()), float(v.max())
        if vmax - vmin < 1e-9:
            return np.full_like(v, 0.5 * (lo + hi))
        return lo + (v - vmin) * (hi - lo) / (vmax - vmin)

    return fit(x, x0, x1), fit(y, y0, y1)


#: The eight orientations of a 2-d spectral embedding: the eigenvectors fix the
#: layout only up to sign and axis swap, and which of the eight is best against
#: the real cost function is not knowable in advance.
_VARIANTS = ((1, 1, False), (-1, 1, False), (1, -1, False), (-1, -1, False),
             (1, 1, True), (-1, 1, True), (1, -1, True), (-1, -1, True))


def seed(ctx, g, layout: Layout = None, anchor: bool = True,
         weights: K.Weights = None, seed_value: int = 0,
         constraints=None, mechanical=None) -> Layout:
    """Produce a seed layout.  Anchors first, then spectral, then pick a variant.

    The returned layout is *not* legal -- components overlap freely.  That is
    the point of a seed: global structure now, legality later, because
    enforcing non-overlap during global placement is what makes the problem
    combinatorial.
    """
    board = ctx.board
    layout = layout or Layout(ctx.design.name, board)

    anchored = {}
    central = ""
    cans = {"placed": 0, "cans": [], "overflow": []}
    if anchor:
        anchored = anchor_connectors(ctx, layout, constraints=constraints)
        # Shield cans before the central device: a can is a fixed position and
        # the central IC is only a convention, so the can wins any argument
        # between them.
        cans = preplace_cans(ctx, layout, mechanical)
        central = anchor_central(ctx, layout)

    free = [r for r in ctx.refs if r not in layout.placements]
    if free:
        sx, sy = spectral_coords(g, ctx.refs)
        keep = np.array([ctx.refs.index(r) for r in free])
        fx, fy = _spread_to_board(sx[keep], sy[keep], ctx, free)

        st = K.PlacementState(ctx, layout)
        free_i = np.array([st.idx[r] for r in free])
        best = None
        for sgx, sgy, swap in _VARIANTS:
            ax, ay = (fy, fx) if swap else (fx, fy)
            cand = st.copy()
            cand.x[free_i] = _mirror(ax, sgx, board.usable.x0,
                                     board.usable.x1)
            cand.y[free_i] = _mirror(ay, sgy, board.usable.y0,
                                     board.usable.y1)
            _clamp_inside(cand, board, free_i)
            # Variant selection scores on wirelength and containment only.
            # The eight variants differ by a global reflection, and what
            # distinguishes them is how far the free components end up from the
            # locked connectors -- a wirelength question.  Net separation is
            # the expensive term and it barely discriminates here, so paying
            # for it eight times over turned a 0.9 s seed into a 7.6 s one for
            # no change in the variant chosen.
            score = (K.hpwl(cand) + 40.0 * K.overlap_area(cand)
                     + 80.0 * K.outside_area(cand, board))
            if best is None or score < best[0]:
                best = (score, cand, (sgx, sgy, swap))
        _score, chosen, variant = best
        chosen.store(layout)
        layout.metrics = K.evaluate(chosen, board, weights=weights)
        layout.provenance["seed_variant"] = "sign=(%d,%d) swap=%s" % variant

    for ref, edge in anchored.items():
        layout.placements[ref].locked = True
    layout.stage = "seed"
    layout.provenance["anchored_connectors"] = anchored
    layout.provenance["central_device"] = central
    layout.provenance["shield_cans"] = cans
    return layout


def _mirror(v, sign, lo, hi):
    return v if sign > 0 else (lo + hi - v)


def _clamp_inside(st, board, which) -> None:
    """Slide the named components until their courtyards are inside the board.

    ``_spread_to_board`` fits component *origins* into the usable area inset by
    a single global pad, which leaves the largest parts -- and any part whose
    courtyard is offset from its footprint origin -- overhanging the outline.
    Correcting it per component here costs nothing and means the seed is
    already legal with respect to the board edge, so the legaliser only has to
    resolve overlaps between parts.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    u = board.usable
    dx = np.zeros(st.n)
    dy = np.zeros(st.n)
    dx = np.where(x0 < u.x0, u.x0 - x0, dx)
    dx = np.where(x1 > u.x1, u.x1 - x1, dx)
    dy = np.where(y0 < u.y0, u.y0 - y0, dy)
    dy = np.where(y1 > u.y1, u.y1 - y1, dy)
    mask = np.zeros(st.n, dtype=bool)
    mask[which] = True
    st.x += np.where(mask, dx, 0.0)
    st.y += np.where(mask, dy, 0.0)
