"""Stage 3a: analytic global placement -- NS-Place coordinate descent.

Cheng, Ho & Holtz's Algorithm 1, which alternates two minimisations:

    while not converged:
        fix pin positions;  solve for each net pair's separator (u, gamma)
        fix (u, gamma);     step pin positions down the gradient
        update pin positions

That alternation is not an implementation convenience, it is what makes the
net-separation term differentiable at all: ``gamma`` is a function of the pin
coordinates, so holding it fixed for the coordinate step is the only way to get
a usable gradient (see the long note in :func:`bdgen.layout.cost.net_separation`).

Three departures from the paper, each for a reason:

**Trust-region steps instead of a fixed learning rate.**  The paper reports
alpha = 1e-3.  A fixed alpha is a statement about gradient magnitude, and
gradient magnitude here scales with board size, pad count and net count -- it is
not portable between designs, which is precisely the design-dependent tuning
the paper elsewhere says it wants to avoid.  Instead each iteration is scaled so
the largest component displacement equals a step budget, annealed from coarse to
fine.  Same algorithm, one fewer number to tune per board.

**Annealed wirelength smoothing.**  ``c`` starts large -- a soft, convex-ish
objective that finds global structure -- and decays towards the pad pitch, at
which point ``Wa`` tracks HPWL closely.  Starting small converges to whatever
local basin the seed happened to land in.

**Discrete rotation and side sweeps.**  Gradient descent cannot move a discrete
variable.  Rotation and side are improved by periodic exhaustive sweeps: for one
component at a time, try each of the four rotations (and optionally both sides)
and keep the best.  Only that component's pads move, so a sweep over all
components costs about one full evaluation.
"""
from __future__ import annotations

import math
import time

import numpy as np

from bdgen.layout import cost as K
from bdgen.layout.model import Layout, ROTATIONS


class Schedule:
    """Annealing schedule for the global placer."""

    def __init__(self, iterations: int = 120, step_mm0: float = 3.0,
                 step_mm1: float = 0.15, c0: float = 6.0, c1: float = 0.5,
                 ns_pairs: int = 1500, rotate_every: int = 20,
                 momentum: float = 0.85, target_overlap: float = 0.06,
                 spread_growth: float = 1.10, spread_max: float = 4000.0,
                 clearance: float = 0.1, spread_start: float = 0.30,
                 spread0: float = 0.0005):
        self.iterations = iterations
        self.step_mm0 = step_mm0
        self.step_mm1 = step_mm1
        self.c0 = c0
        self.c1 = c1
        self.ns_pairs = ns_pairs
        self.rotate_every = rotate_every
        self.momentum = momentum
        #: overlap ratio at which the spreading weight stops growing
        self.target_overlap = target_overlap
        #: geometric growth applied per iteration while overlap is above target
        self.spread_growth = spread_growth
        self.spread_max = spread_max
        self.clearance = clearance
        #: fraction of the run spent on wirelength alone before spreading
        #: starts.  Ramping from iteration zero is what produced the pathology
        #: this parameter exists to avoid: the seed starts with more overlap
        #: area than there is courtyard, the ramp reads that as an emergency,
        #: and by iteration 20 a weight of 90 has blown the placement apart --
        #: after which the trust region has shrunk too far to pull it back, and
        #: the run ends 130% worse on wirelength than one with no ramp at all.
        self.spread_start = spread_start
        #: Initial spreading weight, multiplying ``Weights.overlap`` and
        #: ``Weights.density``.  The default gives an effective initial overlap
        #: weight of 40 * 0.0005 = 0.02: barely enough to stop total collapse,
        #: nowhere near enough to fight wirelength.
        #:
        #: This is the one number here that was tuned rather than derived, so
        #: here is the measurement.  Sweeping it end-to-end on the ALPHA15
        #: board -- global placement then legalisation, scored on *legalised*
        #: HPWL, which is the only figure that means anything:
        #:
        #:     spread0   global    overlap    legalised   growth   net
        #:               HPWL      ratio      HPWL        in legal separation
        #:     0.0       4851      1.958       9517       +96%     92.3
        #:     0.0005    8132      0.011       9183       +13%     77.9  <-
        #:     0.002     8110      0.023      10530       +30%     79.4
        #:     0.005     8669      0.030      10790       +25%    101.5
        #:     0.08     11546      0.000      11644        +1%    129.0
        #:     1.0      15226      0.000      15234        +0%    122.0
        #:
        #: Two things to read off it.  A global placement that looks excellent
        #: can be worthless -- the 4851 at spread0 = 0 has nearly twice as much
        #: overlap area as courtyard area, so it is not a placement at all, and
        #: it needed 227 components rescued by free-space search.  And driving
        #: overlap to zero *during* global placement costs more wirelength than
        #: legalisation would have: the +0% growth rows are the worst results
        #: on the board, not the best.
        self.spread0 = spread0

    def at(self, t: float) -> tuple:
        """``(step_mm, c)`` at normalised progress ``t`` in [0, 1]."""
        step = self.step_mm0 * (self.step_mm1 / self.step_mm0) ** t
        c = self.c0 * (self.c1 / self.c0) ** t
        return step, c


def _boundary_gradient(st: K.PlacementState, board, strength: float = 1.0):
    """Push any component whose courtyard leaves the usable area back inside.

    The paper defers boundary constraints to the MILP legaliser.  Keeping a
    soft version active during global placement is worth it here because the
    net-separation term is explicitly a *repulsion*: with nothing opposing it
    at the edges, it happily pushes nets off the board and reports a low cost
    for a layout that cannot exist.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    u = board.usable
    gx = np.zeros(st.n)
    gy = np.zeros(st.n)
    gx += np.where(x0 < u.x0, x0 - u.x0, 0.0)
    gx += np.where(x1 > u.x1, x1 - u.x1, 0.0)
    gy += np.where(y0 < u.y0, y0 - u.y0, 0.0)
    gy += np.where(y1 > u.y1, y1 - u.y1, 0.0)
    return strength * gx, strength * gy


def _component_gradient(st: K.PlacementState, board, grid, weights,
                        c: float, ns_pairs: int, seed: int,
                        spread: float = 1.0, clearance: float = 0.1):
    """Total cost gradient per component, from pad gradients plus the rest.

    Pad gradients are reduced to their owning component by *averaging*, which
    is Cheng's ``P_i = (1/|P(i)|) sum_p grad_p F``.  Averaging rather than
    summing matters on this board: U1 has 784 pads and an 0402 has two, and
    summing would let one BGA's gradient dominate every other component
    combined.
    """
    _wa, gpx, gpy = K.wa_wirelength(st, c=c, grad=True)
    pairs = K.candidate_net_pairs(st, max_pairs=ns_pairs, seed=seed)
    _ns, npx, npy = K.net_separation(st, pairs=pairs, grad=True)

    tx = weights.wa * gpx + weights.ns * npx
    ty = weights.wa * gpy + weights.ns * npy

    gx = np.zeros(st.n)
    gy = np.zeros(st.n)
    cnt = np.zeros(st.n)
    np.add.at(gx, st.pad_owner, tx)
    np.add.at(gy, st.pad_owner, ty)
    np.add.at(cnt, st.pad_owner, 1.0)
    cnt = np.where(cnt == 0.0, 1.0, cnt)
    gx /= cnt
    gy /= cnt

    # Aux-to-parent pull.  Not scaled by `spread`: it must not be annealed
    # away, because it is a correctness requirement rather than a preference.
    _ac, agx, agy = K.association_cost(st, grad=True)
    gx += weights.assoc * agx
    gy += weights.assoc * agy

    # Functional-block cohesion: keep each component near its own cluster.
    _ch, chgx, chgy = K.cohesion_cost(st, grad=True)
    gx += weights.cohesion * chgx
    gy += weights.cohesion * chgy

    # Functional-block floorplan: keep each component inside its block's
    # region.  Not scaled by `spread`, for the same reason the association and
    # matched terms are not -- a floorplan is a decomposition of the board, not
    # a preference to be annealed away, and a block let out of its region early
    # has to be dragged back later against a trust region that has shrunk.
    # Silent when no floorplan is attached.
    _rg, rgx, rgy = K.region_cost(st, grad=True)
    gx += weights.region * rgx
    gy += weights.region * rgy

    # Matched separations. Not annealed, for the same reason the association
    # term is not: it is a specification, not a preference.
    _mc, mgx, mgy = K.matched_cost(st, grad=True)
    gx += weights.matched * mgx
    gy += weights.matched * mgy

    # "Between": a part that must lie on the segment joining two others.
    _bc, bgx, bgy = K.between_cost(st, grad=True)
    gx += weights.between * bgx
    gy += weights.between * bgy

    _d, dgx, dgy = K.density(st, grid, grad=True)
    gx += weights.density * spread * dgx
    gy += weights.density * spread * dgy

    # Direct pairwise overlap repulsion, also carrying the ramping weight.
    # Bin density spreads components over the board; it does not specifically
    # separate the pair that is actually on top of another, and on a board with
    # a 625 mm2 BGA next to 0402s the bin resolution that would is far too fine
    # to be affordable.  The two terms are complementary, not alternatives.
    ogx, ogy = K.overlap_gradient(st, clearance)
    gx += weights.overlap * spread * ogx
    gy += weights.overlap * spread * ogy

    bgx, bgy = _boundary_gradient(st, board, strength=weights.outside)
    gx += bgx
    gy += bgy

    # Mechanical keepouts -- mounting holes, standoff clearances, shield-can
    # exclusions -- when the context declares any.  Weighted with `outside`
    # because a keepout is the same statement as the board edge: a region a
    # courtyard may not occupy.  Not scaled by `spread`, for the same reason
    # the association and matched terms are not: a mounting hole is a
    # mechanical contract, and annealing it away early would let the placer
    # settle a part on a hole and then have to be dragged off it.
    kgx, kgy = K.keepout_gradient(st, getattr(st.ctx, "keepouts", ()))
    gx += weights.outside * kgx
    gy += weights.outside * kgy
    return gx, gy


def _sweep_discrete(st: K.PlacementState, board, weights,
                    try_sides: bool) -> int:
    """Exhaustive per-component sweep over rotation, and optionally side.

    Greedy and single-component-at-a-time, scored by
    :func:`bdgen.layout.cost.local_cost` -- which is exact for a
    single-component change and costs a few array operations instead of a full
    board evaluation.  Scoring each trial globally instead made one sweep over
    359 components take longer than the entire rest of the placement.

    Largest parts first: a BGA's orientation constrains everything around it,
    so deciding it before its neighbours is worth more than the reverse.
    """
    changed = 0
    order = np.argsort(-(st.cw * st.ch))
    for i in order:
        i = int(i)
        if st.locked[i]:
            continue
        r0, s0 = int(st.rot[i]), int(st.side[i])
        base = K.local_cost(st, i, board, weights.overlap, weights.outside)
        best = (base, r0, s0)
        sides = (0, 1) if try_sides and st.ctx.geom[
            st.refs[i]].smd_only else (s0,)
        for s in sides:
            for r in range(4):
                if r == r0 and s == s0:
                    continue
                st.rot[i], st.side[i] = r, s
                v = K.local_cost(st, i, board, weights.overlap,
                                 weights.outside)
                if v < best[0] - 1e-9:
                    best = (v, r, s)
        st.rot[i], st.side[i] = best[1], best[2]
        if (best[1], best[2]) != (r0, s0):
            changed += 1
    return changed


def place(ctx, layout: Layout, weights: K.Weights = None,
          schedule: Schedule = None, seed: int = 0,
          try_sides: bool = False, verbose: bool = False) -> Layout:
    """Run global placement.  Returns the same ``layout``, updated.

    The result is *not* legal: components overlap.  Global placement decides
    relative position; :mod:`bdgen.layout.legalize` turns that into a
    non-overlapping layout while preserving it.
    """
    board = ctx.board
    weights = weights or K.Weights()
    sch = schedule or Schedule()
    grid = K.DensityGrid.for_board(board)

    st = K.PlacementState(ctx, layout)
    free = ~st.locked
    vx = np.zeros(st.n)
    vy = np.zeros(st.n)

    t_start = time.time()
    history = []
    best = None
    spread = sch.spread0
    ratios = []

    for it in range(sch.iterations):
        t = it / max(sch.iterations - 1, 1)
        step_mm, c = sch.at(t)

        # Ramp the spreading weight while the placement is still illegal.  This
        # is the standard analytical-placement device and the paper names it:
        # "Overlap constraints are typically satisfied over the placement
        # process by gradually increasing the weight lambda, at the cost of
        # increased wirelength."  Without it the placer minimises wirelength by
        # collapsing everything into a pile that happens to score well, and
        # legalisation then has to undo it -- on this board that showed up as a
        # 57% HPWL increase during legalisation, which is the wirelength the
        # global placer had never really earned.
        #
        # The ramp is *monotonic*: it holds once the overlap target is met and
        # never decays.  Letting it fall again wastes the remaining iterations
        # re-collapsing a placement that was already nearly legal, and the
        # trust region has by then shrunk too far to undo the damage twice.
        ratio = K.overlap_ratio(st, sch.clearance)
        ratios.append(ratio)
        if t >= sch.spread_start and ratio > sch.target_overlap:
            spread = min(spread * sch.spread_growth, sch.spread_max)

        gx, gy = _component_gradient(st, board, grid, weights, c,
                                     sch.ns_pairs, seed + it, spread,
                                     sch.clearance)
        vx = sch.momentum * vx + (1.0 - sch.momentum) * gx
        vy = sch.momentum * vy + (1.0 - sch.momentum) * gy

        # Per-component trust region, not a single global scale.
        #
        # A global scale divides every displacement by the largest gradient in
        # the design, and `_component_gradient` averages pad gradients over pin
        # count -- so a 73-pad DAC's gradient is a 36th of a 2-pad capacitor's
        # for the same pull per pad, and the DAC then moves a 36th as far. The
        # large parts, whose position constrains everything else, ended up the
        # least mobile: the AD9747 stayed 78 mm from the connectors it drives
        # even after its output nets were weighted to 80% of its total pull.
        #
        # Each component now gets its own step budget, softly scaled by how
        # large its gradient is relative to the median. Direction still comes
        # from the gradient; magnitude no longer encodes pin count.
        d = np.hypot(vx, vy)
        ref = float(np.median(d[free])) if free.any() else 0.0
        if ref <= 1e-12:
            ref = float(d[free].max()) if free.any() else 1.0
        ref = max(ref, 1e-12)
        mag = step_mm * np.tanh(d / ref)
        with np.errstate(divide="ignore", invalid="ignore"):
            ux = np.where(d > 1e-12, vx / d, 0.0)
            uy = np.where(d > 1e-12, vy / d, 0.0)
        st.x -= np.where(free, mag * ux, 0.0)
        st.y -= np.where(free, mag * uy, 0.0)

        if sch.rotate_every and (it + 1) % sch.rotate_every == 0:
            _sweep_discrete(st, board, weights, try_sides)

        if verbose and (it % 20 == 0 or it == sch.iterations - 1):
            print("  it %3d step %.2f c %.2f spread %7.1f  hpwl %8.1f  "
                  "ns %6.2f  ovl %7.1f (%.1f%%)" % (
                      it, step_mm, c, spread, K.hpwl(st),
                      K.net_separation(
                          st, pairs=K.candidate_net_pairs(
                              st, max_pairs=sch.ns_pairs, seed=seed)),
                      K.overlap_area(st, sch.clearance), 100.0 * ratio))

        # Keep the best iterate, scored on wirelength *plus* a legality
        # penalty.  Momentum with a shrinking trust region is not monotone, and
        # scoring on wirelength alone picks the most collapsed iterate -- the
        # one legalisation will damage most.
        score = (K.hpwl(st)
                 + weights.overlap * K.overlap_area(st, sch.clearance)
                 + weights.outside * K.outside_area(st, board))
        if best is None or score < best[0]:
            best = (score, st.copy())

    st = best[1]
    st.store(layout)
    layout.stage = "global"
    layout.metrics = K.evaluate(st, board, grid, weights,
                                c=sch.c1, include_crossings=False)
    layout.provenance["global_placer"] = "ns-place coordinate descent"
    layout.provenance["global_seconds"] = round(time.time() - t_start, 2)
    layout.provenance["global_iterations"] = sch.iterations
    layout.provenance["final_spread_weight"] = round(spread, 2)
    layout.provenance["overlap_ratio"] = round(
        K.overlap_ratio(st, sch.clearance), 4)
    return layout
