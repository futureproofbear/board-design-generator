"""Stage 3b: multi-objective evolutionary global placement.

An alternative to :mod:`bdgen.layout.analytic`, from Thomas Ngo,
*Application of Multi-Objective Genetic Optimization in PCB Component
Placement*, MIT MEng 2024 (``references/P+R references/
ngo-ngot-meng-bcs-2024-thesis.pdf``, chapters 3-6).

**Why have this at all when there is already a gradient placer.**  The
gradient placer optimises one scalarised cost, so it answers the question
"what is the best placement, given these weights".  Ngo's chapter 3.4.1 is
a direct attack on that framing: bundling objectives into
``alpha*x + beta*y + gamma*z`` makes the answer a function of alpha, beta
and gamma, assumes the objectives add linearly, and "will not produce a
Pareto front of optimal solutions".  It also cannot move a discrete
variable at all -- rotation and side are handled in ``analytic`` by
periodic greedy sweeps, which is a patch over the fact that gradients do
not exist there.  A genetic algorithm has neither problem.

**What it returns, and why that is the honest output.**  A list of
``Layout`` objects forming a Pareto front, not one answer.  Ngo's chapter
6 finding is that the trade-off here is real and strong: optimising HPWL
and routability together "usually" required *increasing* HPWL to make the
placement routable, and on his Cluster 2 the routability-optimal and
HPWL-optimal placements differ by more than an order of magnitude in HPWL
(4,940,010 against 398,010) with routability going 0 against 2.  On his
Cluster 4 -- 46 components, the largest he tested -- the front had three
genuinely non-dominated members, at (HPWL, routability) of (7132715, 2),
(7723031, 1) and (8173373, 0).  Collapsing that to one number is a
decision, and it is the caller's to make, not the placer's.  The list is
*sorted* by a stated scalarisation purely so that ``front[0]`` is a
usable default; the scalarisation is presentation, the front is the
output.

**Two algorithms, and why PESA2 is the default.**  Both NSGA-II
(non-dominated sorting plus crowding distance) and PESA2 (hyperbox-based
region selection plus an archive) are implemented, because Ngo's chapter
5 is an empirical comparison and reproducing only the winner would make
the comparison unrepeatable.  His evidence, from Kruskal-Wallis with
Dunn's post-hoc tests over 6 clusters taken from real boards and 20
seeded runs each: PESA2 beat NSGA-II and eps-NSGA-II on Cluster 4 with
p-values of 3.97e-04 and 1.07e-11, beat both on Cluster 3 (2.6e-05 and
4.65e-09), and beat eps-NSGA-II on Clusters 2, 5 and 6; on his synthetic
designs it beat NSGA-II at p = 0.011845 (lattice), 3.38e-08 (non-uniform)
and 2.225537e-11 (one large part among small ones).  SPEA2 was dropped,
not beaten -- "SPEA2 was significantly slower than the other
algorithms".  eps-NSGA-II is not implemented here: it is NSGA-II with a
relaxed dominance test, and it lost to PESA2 wherever the two differed.

**Objectives** (his chapter 4.3, plus one).  HPWL, a routability proxy,
and area overlap, all read from :mod:`bdgen.layout.cost` rather than
reimplemented -- if this placer optimised a different wirelength than the
gradient placer reports, comparing the two would be meaningless.  The
fourth objective, :func:`bdgen.layout.cost.association_cost`, is not
Ngo's: it is the aux-to-parent pad distance, and it is here because on
this board a decoupling capacitor 12 mm from the ball it serves is a
failure that no wirelength or overlap number can see.

That fourth objective has a prerequisite worth stating plainly, because
it is silent when unmet: it is identically zero unless ``ctx.ownership``
has been populated (``pipeline.ownership_pairs(design)``), since
:class:`bdgen.layout.cost.PlacementState` builds its association table
from that attribute and from nothing else.  ``pipeline.run`` sets it
during the *global* stage, so a caller who stops at ``"seed"`` and comes
straight here is solving a three-objective problem and will not be told.
Measured on this board: 278 association pairs and 3222 mm of total pull
with the attribute set, 0 pairs and 0.0 mm without.  ``place()`` records
``ga_assoc_pairs`` in the provenance so the difference is visible after
the fact.

**The limitation Ngo reports about his own routability model, which
applies here too.**  His router "does not route components that are on
different sides of the PCB board.  It automatically assumes that these
components are routable", and his chapter 7 limitation (2) records what
the optimiser did with that: "the optimizer had a tendency to place
components from the same netlist on opposite sides, as the routing model
would consider the placements as routable" -- and he suspects it also
caused the unpacked sub-clusters of limitation (3).
:func:`bdgen.layout.cost.overlap_area` is side-aware, so parts on
opposite sides genuinely do not collide, but
:func:`bdgen.layout.cost.net_crossings` is not: it crosses segments in
plan view with no notion of layer, so moving one end of a net to the far
side removes crossings for free while removing overlap for free at the
same time.  Two objectives would improve at once for no physical reason.
So the side gene exists in the chromosome, as Ngo specifies, and is
**frozen at its seed value unless ``try_sides=True``**.  Passing that
flag opts into a known-exploitable objective, and says so in the
provenance.  Adding a via-count objective is the real fix; that needs the
router, which does not exist yet (see ``TODO.md``).

**Honest note on scale.**  Ngo ran 100,000 to 500,000 evaluations on
clusters of 7 to 46 components -- at most about 184 decision variables.
This board is 359 components, about 1400 decision variables, and one
evaluation costs tens of milliseconds because the routability proxy is
quadratic in segment count.  A few thousand evaluations is therefore a
very short run by his standards, and he names convergence as the
bottleneck himself (chapter 3.3.2 limitation 1, and his own remedy in
limitation 4: "We can solve the inconsistency of each run by seeding the
algorithm beforehand").  Which is why the population here is *not*
random: it is the incoming layout plus perturbations of it, so the seed
placement is member zero of generation zero.

Do not over-read that.  Both algorithms are elitist, so a *dominated*
seed is the only kind that gets discarded on merit -- but PESA2's archive
is capped, and its over-capacity truncation removes a random member of
the most crowded hyperbox, which can drop a non-dominated one.  So the
seed's absence from the returned front is not by itself proof that
anything beat it.  Checked on this board rather than assumed: with the
archive cap lifted, a 40-by-40 run left a 94-member non-dominated set
that contained 46 individuals dominating the seed outright -- e.g.
(hpwl 10706 mm, 1069 crossings, 1104 mm^2 overlap) against the seed's
(11885, 1077, 23674).  The seed left because it was beaten, that time.

**Measured on this board, and it loses to the gradient placer.**  ALPHA15
on MPFS095T-FCVG784, 359 components, the spectral seed as input, all four
objectives live, ``crossing_limit = 80``, PESA2 with PCX at 40
generations of 40 (1640 evaluations):

    placer                    hpwl   cross    ovl   assoc   scalar  time
    spectral seed            11885    1077  20312    2881   842739     -
    gradient, 60 iterations   9008     794   1209     587    61692   9.0s
    PESA2, front[0]          12577    1246    731    4800    71864 132.1s
    PESA2, best per column   10997    1003    554    4045        -      -

The last row is a per-column minimum over the 40-member front, not one
placement -- no single member holds all four.  Three things to read off
it.  The front beats the seed on HPWL, crossings and overlap, and makes
*association worse* (4045 mm against 2881): the initial perturbation
scatters decoupling capacitors away from the balls they serve and 1640
evaluations are nowhere near enough to pull them back.  Against the
gradient placer it wins on overlap alone -- 554 mm^2 against 1209 -- and
loses on HPWL by 22% at best, on crossings by 26%, and on association by
a factor of seven, for 15x the runtime and a 16% worse scalarised score.
And 554 mm^2 of overlap is still not a legal placement: this is global
placement, and :mod:`bdgen.layout.legalize` still has to run.

The one number that explains all of it is the evaluation budget: 1640
here against Ngo's 100,000 to 500,000, on a problem eight times larger
than his largest cluster.  So use :func:`bdgen.layout.analytic.place` to
place this board.  Use this module to *see* the trade-off surface, to
optimise objectives no gradient exists for, and as the honest baseline
for whether more budget would change the answer -- not because it is
currently the better placer, because it is not.
"""
from __future__ import annotations

import time

import numpy as np

from bdgen.layout import cost as K
from bdgen.layout.model import Layout


#: Objective names, in the order they appear in ``Individual.obj``.  All
#: four are minimised.
OBJECTIVES = ("hpwl_mm", "net_crossings", "overlap_mm2", "assoc_mm")

#: Millimetres of wirelength one net crossing is *reported* to be worth,
#: for the presentation-only ranking of the returned front.  There is no
#: defensible value for this -- that is the whole reason the output is a
#: front -- and 1.0 is chosen only so the two terms come out the same
#: order of magnitude on this board (about 11,400 mm of HPWL against
#: about 1,000 crossings at the seed).  Change it to re-rank the same
#: front; it never influences the search.
CROSSING_MM = 1.0

#: Real-coded crossovers, all four of Ngo's chapter 3.3.1.
REAL_OPERATORS = ("pcx", "sbx", "de", "spx")


# --------------------------------------------------------------------------
# Operator hyperparameters
# --------------------------------------------------------------------------

class Operators:
    """Ngo's tuned operator settings (his chapter 5.3.4, Table B.3).

    Every default here is what he measured, not what looked reasonable.
    For the four real-coded crossovers his grid searches found no
    statistically significant reason to depart from the library defaults:
    SBX ``distributionIndex`` 15 (only Cluster 4 showed significance, and
    only 25-over-5 at p = 0.014), DE ``stepSize`` 0.5 and
    ``crossoverRate`` 0.1, PCX ``parents`` 10 / ``eta`` 0.1 / ``zeta``
    0.1, SPX ``parents`` 10, HUX ``rate`` 1.0, bit-flip ``rate`` 0.01
    (0.005 and 0.01 were indistinguishable, both better than 0.1 and
    0.15).  SPX ``epsilon`` 3 *is* a measured choice: significant on all
    six clusters, beating 7 and 9.

    Polynomial mutation is the one operator whose defaults he rejected.
    The conventional ``rate = 1/N`` "did not yield sensible results"; 0.05
    was significantly better than 0.1, 0.15 and 0.2 on Clusters 3 and 4,
    and better than 0.01 on Cluster 1.  ``distributionIndex`` 20 was
    likewise dropped for >= 30, since 30/45/60/75 had indistinguishable
    medians while 15 was significantly worse.  Worth naming what
    ``rate = 0.05`` means at this problem size: about 36 of the 718 real
    coordinates move per offspring, where ``1/N`` would move one.  That is
    the difference between a search and a random walk inside one basin,
    and it is the reason his rejection of the default matters more here
    than it did on his 46-component clusters.
    """

    def __init__(self, sbx_distribution_index: float = 15.0,
                 sbx_rate: float = 1.0,
                 de_step_size: float = 0.5,
                 de_crossover_rate: float = 0.1,
                 pcx_parents: int = 10, pcx_eta: float = 0.1,
                 pcx_zeta: float = 0.1,
                 spx_parents: int = 10, spx_epsilon: float = 3.0,
                 hux_rate: float = 1.0, bitflip_rate: float = 0.01,
                 pm_distribution_index: float = 30.0,
                 pm_rate: float = 0.05):
        self.sbx_distribution_index = sbx_distribution_index
        self.sbx_rate = sbx_rate
        self.de_step_size = de_step_size
        self.de_crossover_rate = de_crossover_rate
        self.pcx_parents = pcx_parents
        self.pcx_eta = pcx_eta
        self.pcx_zeta = pcx_zeta
        self.spx_parents = spx_parents
        self.spx_epsilon = spx_epsilon
        self.hux_rate = hux_rate
        self.bitflip_rate = bitflip_rate
        self.pm_distribution_index = pm_distribution_index
        self.pm_rate = pm_rate

    def parents_needed(self, real_operator: str) -> int:
        return {"sbx": 2, "de": 3, "pcx": self.pcx_parents,
                "spx": self.spx_parents}[real_operator]


# --------------------------------------------------------------------------
# The chromosome
# --------------------------------------------------------------------------

class Individual:
    """One chromosome: Ngo's ``[x1, y1, r1, s1, ... xn, yn, rn, sn]``.

    Stored transposed -- four arrays over components rather than one
    interleaved array -- because every cost function in
    :mod:`bdgen.layout.cost` reads
    :class:`bdgen.layout.cost.PlacementState`, which is itself four
    arrays.  Interleaving would cost a gather per evaluation for no gain:
    the operators here are variable-wise or whole-vector, and neither
    cares about gene order.

    Locked components occupy positions in these arrays but are not
    decision variables -- see ``_Problem.free``.  Their genes are copied
    from the seed and masked out of every operator, so a board-edge
    connector's mechanical contract survives the whole run.
    """

    __slots__ = ("x", "y", "rot", "side", "obj", "viol", "rank", "crowd")

    def __init__(self, x, y, rot, side):
        self.x = x
        self.y = y
        self.rot = rot
        self.side = side
        self.obj = None          # (4,) minimised objectives
        self.viol = 0.0          # constraint violation, mm^2 off-board
        self.rank = 0
        self.crowd = 0.0

    def clone(self) -> "Individual":
        return Individual(self.x.copy(), self.y.copy(),
                          self.rot.copy(), self.side.copy())


# --------------------------------------------------------------------------
# Problem: bounds, encoding, evaluation
# --------------------------------------------------------------------------

class _Problem:
    """Everything the operators and the objectives need, built once.

    Holds a single scratch :class:`bdgen.layout.cost.PlacementState` that
    each individual is written into before evaluation.  Copying a state
    per individual is what the obvious implementation does, and at 40
    individuals per generation it is pure waste: the pad table, the net
    index and the association table are identical for every chromosome,
    and they are the expensive parts to build.
    """

    def __init__(self, ctx, layout: Layout, crossing_limit: int,
                 clearance: float, try_sides: bool):
        self.ctx = ctx
        self.board = ctx.board
        self.crossing_limit = crossing_limit
        self.clearance = clearance
        self.st = K.PlacementState(ctx, layout)
        st = self.st
        self.n = st.n
        self.d = 2 * st.n                      # real decision variables
        self.free = ~st.locked
        self.evaluations = 0

        # Ngo 4.2: "the domain will be bounded by the specification of the
        # board boundary".  Bound the *courtyard*, not the footprint
        # origin, or a 23 mm BGA legally sits with half of itself off the
        # board.  Rotations are multiples of 90 degrees, so the courtyard
        # stays axis-aligned and its half-extent along either axis is
        # exactly cw/2 or ch/2 -- the max of the two is tight for all four
        # rotations rather than merely conservative.  The courtyard's own
        # offset from the origin rotates into either axis, hence the max
        # of its two components.
        margin = 0.5 * np.maximum(st.cw, st.ch) + np.maximum(
            np.abs(st.cox), np.abs(st.coy))
        u = self.board.usable
        # Widening each bound to include the seed position is deliberate:
        # a part the bound cannot accommodate must not be teleported on
        # generation zero, and a seed coordinate that is already there has
        # to stay reachable.  Anything genuinely off-board is caught by
        # the outside-area constraint, where it costs the individual its
        # feasibility instead of being silently moved.
        self.lo = np.concatenate((np.minimum(u.x0 + margin, st.x),
                                  np.minimum(u.y0 + margin, st.y)))
        self.hi = np.concatenate((np.maximum(u.x1 - margin, st.x),
                                  np.maximum(u.y1 - margin, st.y)))
        self.free2 = np.concatenate((self.free, self.free))

        # Binary genes, 3 bits per component: rotation MSB, rotation LSB,
        # side.  Ngo's encoding exactly -- 00->0, 01->90, 10->180,
        # 11->270 -- so the 2-bit field is plain binary, not Gray coded.
        smd = np.array([bool(ctx.geom[r].smd_only) for r in st.refs])
        self.smd = smd
        mask = np.zeros(3 * st.n, dtype=bool)
        mask[0::3] = self.free
        mask[1::3] = self.free
        # The side bit is a decision variable only when the caller opts
        # in, and then only for a part that can physically be reflowed on
        # the underside -- the same gate ``analytic._sweep_discrete``
        # uses.  See the module docstring for why the default is off.
        mask[2::3] = (self.free & smd) if try_sides else False
        self.bit_mask = mask
        self.try_sides = try_sides

    # -- encoding ---------------------------------------------------------
    def real(self, ind: Individual):
        return np.concatenate((ind.x, ind.y))

    def set_real(self, ind: Individual, v) -> None:
        v = np.clip(v, self.lo, self.hi)
        ind.x = np.where(self.free, v[:self.n], ind.x)
        ind.y = np.where(self.free, v[self.n:], ind.y)

    def bits(self, ind: Individual):
        b = np.zeros(3 * self.n, dtype=np.int8)
        b[0::3] = (ind.rot >> 1) & 1
        b[1::3] = ind.rot & 1
        b[2::3] = ind.side
        return b

    def set_bits(self, ind: Individual, b) -> None:
        rot = (b[0::3].astype(np.int64) << 1) | b[1::3].astype(np.int64)
        ind.rot = np.where(self.free, rot, ind.rot)
        if self.try_sides:
            keep = self.free & self.smd
            ind.side = np.where(keep, b[2::3].astype(np.int64), ind.side)

    # -- objectives -------------------------------------------------------
    def evaluate(self, ind: Individual) -> Individual:
        """Fill ``ind.obj`` and ``ind.viol``.

        Four objectives, all minimised, all from :mod:`bdgen.layout.cost`:
        HPWL over pad positions; net crossings as the routability proxy;
        courtyard overlap area; aux-to-parent pad distance.

        Off-board courtyard area is a *constraint*, not a fifth
        objective.  As an objective it would let the optimiser buy a
        better front position by hanging parts over the board edge, which
        is not a trade-off but an infeasible layout.  Deb's constrained
        domination handles it instead -- see :func:`_dominates`.
        """
        st = self.st
        st.x[:] = ind.x
        st.y[:] = ind.y
        st.rot[:] = ind.rot
        st.side[:] = ind.side
        ind.obj = np.array([
            K.hpwl(st),
            float(K.net_crossings(st, limit=self.crossing_limit)),
            float(K.overlap_area(st, self.clearance)),
            float(K.association_cost(st)),
        ])
        ind.viol = float(K.outside_area(st, self.board))
        self.evaluations += 1
        return ind


# --------------------------------------------------------------------------
# Domination
# --------------------------------------------------------------------------

def _dominates(a: Individual, b: Individual) -> bool:
    """Deb's constrained domination over the four objectives.

    A feasible individual dominates every infeasible one; between two
    infeasible individuals the smaller violation wins regardless of
    objectives; between two feasible ones this is ordinary Pareto
    domination (Ngo 3.4.2 -- no worse on all objectives, strictly better
    on at least one).

    The constraint branch is not a detail.  Without it, an individual
    with a wonderful HPWL and 300 mm^2 of courtyard hanging off the board
    edge sits on the front forever and its genes spread through the
    population, because nothing feasible can dominate it on wirelength.
    """
    if a.viol > 0.0 or b.viol > 0.0:
        if a.viol < b.viol:
            return True
        return False
    return bool(np.all(a.obj <= b.obj) and np.any(a.obj < b.obj))


def _pareto_front(pop) -> list:
    return [p for p in pop
            if not any(_dominates(q, p) for q in pop if q is not p)]


# --------------------------------------------------------------------------
# Real-coded operators (Ngo 3.3.1)
# --------------------------------------------------------------------------

def _sbx(a, b, lo, hi, eta: float, rate: float, rng):
    """Simulated Binary Crossover, Deb & Agrawal.  Two parents, two kids.

    The bounded form: the spread factor is drawn so offspring cannot
    leave ``[lo, hi]``, rather than being generated freely and clipped.
    Clipping piles probability mass onto the bounds, and here the bounds
    are the board edge -- which is exactly where a placement should not
    be crowded.
    """
    c1, c2 = a.copy(), b.copy()
    if rng.random() > rate:
        return c1, c2
    m = (rng.random(a.shape) <= 0.5) & (np.abs(a - b) > 1e-12)
    if not m.any():
        return c1, c2
    x1 = np.minimum(a[m], b[m])
    x2 = np.maximum(a[m], b[m])
    span = x2 - x1
    u = rng.random(x1.shape)
    p = 1.0 / (eta + 1.0)

    def child(beta, sign):
        alpha = 2.0 - beta ** -(eta + 1.0)
        bq = np.where(u <= 1.0 / alpha, (u * alpha) ** p,
                      (1.0 / (2.0 - u * alpha)) ** p)
        return 0.5 * ((x1 + x2) + sign * bq * span)

    c1[m] = np.clip(child(1.0 + 2.0 * (x1 - lo[m]) / span, -1.0),
                    lo[m], hi[m])
    c2[m] = np.clip(child(1.0 + 2.0 * (hi[m] - x2) / span, 1.0),
                    lo[m], hi[m])
    return c1, c2


def _de(base, a, b, step: float, rate: float, rng):
    """Differential Evolution Crossover.

    Ngo 3.3.1: "randomly selecting three distinct individuals... A
    difference vector is calculated between the first two individuals.
    Then, the difference vector is added to the third individual."  With
    ``crossoverRate = 0.1`` only a tenth of the coordinates move, so this
    is a sparse directed move -- it shifts a handful of components along
    the line between two other placements rather than remixing the board.
    At least one variable always moves; otherwise the operator is a no-op
    on a tenth of its calls and still costs a full evaluation.
    """
    child = base.copy()
    m = rng.random(base.shape) < rate
    if not m.any():
        m[int(rng.integers(base.size))] = True
    child[m] = base[m] + step * (a[m] - b[m])
    return child


def _pcx(pv, eta: float, zeta: float, rng):
    """Parent-Centric Crossover, Deb et al.  ``pv`` is ``(k, d)``.

    One parent is chosen as the centre and the offspring is drawn around
    *it*: elongated along the vector from the population mean to that
    parent with standard deviation ``zeta``, and spread by ``eta`` times
    the other parents' mean perpendicular distance along a Gram-Schmidt
    orthonormal basis of the remaining directions.

    Parent-centric suits a seeded population precisely because it is
    parent-centric: offspring stay near an existing placement instead of
    landing at the centroid of ten of them.  The centroid of ten PCB
    placements is not a placement -- every component ends up at the mean
    of ten unrelated positions, which is a uniform pile in the middle of
    the board.
    """
    k = pv.shape[0]
    g = pv.mean(axis=0)
    p = int(rng.integers(k))
    dp = pv[p] - g
    ndp = float(np.linalg.norm(dp))
    if ndp < 1e-12:
        return pv[p].copy()

    basis = []
    dbar = []
    for i in range(k):
        if i == p:
            continue
        v = pv[i] - pv[p]
        if float(np.linalg.norm(v)) < 1e-12:
            continue
        perp = v - (float(v @ dp) / (ndp * ndp)) * dp
        npd = float(np.linalg.norm(perp))
        if npd < 1e-12:
            continue
        dbar.append(npd)
        for e in basis:                        # Gram-Schmidt
            perp = perp - float(perp @ e) * e
        nn = float(np.linalg.norm(perp))
        if nn > 1e-12:
            basis.append(perp / nn)

    child = pv[p] + rng.normal(0.0, zeta) * dp
    if basis:
        m = float(np.mean(dbar))
        for e in basis:
            child = child + rng.normal(0.0, eta) * m * e
    return child


def _spx(pv, epsilon: float, rng):
    """Simplex Crossover, Tsutsui et al.  ``pv`` is ``(k, d)``.

    The k parents span a simplex; it is expanded about its centroid by
    ``epsilon`` and one offspring is drawn uniformly from the expansion,
    by the recursive construction in the original paper.  ``epsilon = 3``
    is Ngo's one measured crossover hyperparameter -- significant on all
    six clusters, beating 7 and 9 -- though he also found SPX the weakest
    of the four operators and the highest-variance one, which is why it
    is not the default here.
    """
    k = pv.shape[0]
    g = pv.mean(axis=0)
    y = g + epsilon * (pv - g)
    c = np.zeros(pv.shape[1])
    for i in range(1, k):
        r = rng.random() ** (1.0 / i)
        c = r * (y[i - 1] - y[i] + c)
    return y[k - 1] + c


def _polynomial_mutation(v, lo, hi, free, eta: float, rate: float, rng):
    """Polynomial Mutation, Deb & Goyal.

    A bounded, bell-shaped perturbation centred on the current value --
    Ngo's "1-D Gaussian, where the mean is the current value", except the
    tails are polynomial and truncated at the bounds, so an offspring is
    always inside the board window.
    """
    out = v.copy()
    m = (rng.random(v.shape) < rate) & free
    if not m.any():
        return out
    x = out[m]
    lo_m = lo[m]
    hi_m = hi[m]
    span = np.where(hi_m - lo_m > 1e-12, hi_m - lo_m, 1.0)
    d1 = (x - lo_m) / span
    d2 = (hi_m - x) / span
    u = rng.random(x.shape)
    low = u <= 0.5
    xy = np.where(low, 1.0 - d1, 1.0 - d2)
    val = np.where(low,
                   2.0 * u + (1.0 - 2.0 * u) * xy ** (eta + 1.0),
                   2.0 * (1.0 - u) + 2.0 * (u - 0.5) * xy ** (eta + 1.0))
    p = 1.0 / (eta + 1.0)
    delta = np.where(low, val ** p - 1.0, 1.0 - val ** p)
    out[m] = np.clip(x + delta * span, lo_m, hi_m)
    return out


# --------------------------------------------------------------------------
# Binary operators (Ngo 3.3.1)
# --------------------------------------------------------------------------

def _hux(b1, b2, mask, rate: float, rng):
    """Half-Uniform Crossover, Eshelman.

    "Exactly half of the non-matching bits are switched."  Matching bits
    are left alone by construction, which is the property that makes HUX
    right for the rotation field: two parents that already agree on a
    component's orientation keep it, and disagreement is where the search
    happens.
    """
    c1, c2 = b1.copy(), b2.copy()
    if rng.random() > rate:
        return c1, c2
    diff = np.nonzero((b1 != b2) & mask)[0]
    if diff.size == 0:
        return c1, c2
    take = rng.permutation(diff)[: diff.size // 2]
    c1[take] = b2[take]
    c2[take] = b1[take]
    return c1, c2


def _bitflip(b, mask, rate: float, rng):
    out = b.copy()
    f = (rng.random(b.shape) < rate) & mask
    out[f] ^= 1
    return out


# --------------------------------------------------------------------------
# Breeding: one call, two offspring
# --------------------------------------------------------------------------

def _breed(prob: _Problem, parents, ops: Operators, real_operator: str,
           rng) -> list:
    """Two offspring from ``parents``: real genes and binary genes both.

    A mixed-encoding chromosome needs one operator per encoding, applied
    to the same parents and recombined into the same child -- the
    compound variation MOEAFramework builds, which is what Ngo ran.  The
    real genes get the selected real-coded crossover; the binary genes
    always get HUX on the first two parents, since that is the only
    binary crossover he used.  Mutation follows (polynomial on real,
    bit-flip on binary), and the real genes are clipped back into the
    board window last.
    """
    pv = np.array([prob.real(p) for p in parents])
    if real_operator == "sbx":
        r1, r2 = _sbx(pv[0], pv[1], prob.lo, prob.hi,
                      ops.sbx_distribution_index, ops.sbx_rate, rng)
    elif real_operator == "de":
        r1 = _de(pv[2], pv[0], pv[1], ops.de_step_size,
                 ops.de_crossover_rate, rng)
        r2 = _de(pv[0], pv[2], pv[1], ops.de_step_size,
                 ops.de_crossover_rate, rng)
    elif real_operator == "pcx":
        # Table B.3 sets pcx.offspring = 2, so two independent draws.
        r1 = _pcx(pv, ops.pcx_eta, ops.pcx_zeta, rng)
        r2 = _pcx(pv, ops.pcx_eta, ops.pcx_zeta, rng)
    elif real_operator == "spx":
        r1 = _spx(pv, ops.spx_epsilon, rng)
        r2 = _spx(pv, ops.spx_epsilon, rng)
    else:
        raise ValueError("real_operator must be one of %s"
                         % ", ".join(REAL_OPERATORS))

    b1, b2 = _hux(prob.bits(parents[0]), prob.bits(parents[1]),
                  prob.bit_mask, ops.hux_rate, rng)

    out = []
    for rv, bv in ((r1, b1), (r2, b2)):
        rv = _polynomial_mutation(rv, prob.lo, prob.hi, prob.free2,
                                  ops.pm_distribution_index, ops.pm_rate,
                                  rng)
        bv = _bitflip(bv, prob.bit_mask, ops.bitflip_rate, rng)
        child = parents[0].clone()
        prob.set_real(child, rv)
        prob.set_bits(child, bv)
        out.append(child)
    return out


# --------------------------------------------------------------------------
# Initial population: perturb the seed, do not randomise
# --------------------------------------------------------------------------

def _initial_population(prob: _Problem, size: int, sigma_mm: float,
                        rng) -> list:
    """Member zero is the incoming layout; the rest perturb it.

    Ngo 3.3.1(II) notes initialisation "is usually random because this
    allows the algorithm to facilitate an expansive coverage of the
    search domain", and that is right when nothing better is available.
    Here something better *is* available -- the spectral seed or the
    gradient placement -- and his own limitation 4 recommends seeding.  At
    718 real coordinates and 1077 bits a random population is not
    exploration, it is 1795 dimensions of noise that a few thousand
    evaluations cannot undo.

    The displacement scale is ramped across the population rather than
    held fixed, from a quarter of ``sigma_mm`` to four times it, so the
    population spans local refinement (sub-pad-pitch jitter) through to
    genuine relocation.  A single sigma has to choose between the two.
    """
    st = prob.st
    base = Individual(st.x.copy(), st.y.copy(), st.rot.copy(),
                      st.side.copy())
    pop = [prob.evaluate(base)]
    if size <= 1:
        return pop
    for j in range(1, size):
        t = (j - 1) / max(size - 2, 1)
        s = sigma_mm * (0.25 + 3.75 * t)
        ind = base.clone()
        v = prob.real(ind) + rng.normal(0.0, s, prob.d) * prob.free2
        prob.set_real(ind, v)
        b = prob.bits(ind)
        # Rotation is jittered from the start: a spectral seed carries no
        # orientation information at all, so having every part at its
        # seed rotation in generation zero is a bias with nothing behind
        # it.  The rate is ramped with the same t as the displacement so
        # the near-seed members stay near the seed in every gene.
        flip = (rng.random(b.shape) < 0.15 * (0.25 + t)) & prob.bit_mask
        b[flip] ^= 1
        prob.set_bits(ind, b)
        pop.append(prob.evaluate(ind))
    return pop


# --------------------------------------------------------------------------
# NSGA-II (Deb et al. 2002; Ngo 3.4.2)
# --------------------------------------------------------------------------

def _fast_nondominated_sort(pop) -> list:
    """Rank the population into successive fronts.

    Straight O(N^2) domination counting, as in the paper.  N here is
    twice the population -- 80 by default -- so 6400 four-element
    comparisons are irrelevant beside a single objective evaluation.
    """
    n = len(pop)
    dominated = [[] for _ in range(n)]
    count = [0] * n
    fronts = [[]]
    for i in range(n):
        for j in range(i + 1, n):
            if _dominates(pop[i], pop[j]):
                dominated[i].append(j)
                count[j] += 1
            elif _dominates(pop[j], pop[i]):
                dominated[j].append(i)
                count[i] += 1
    for i in range(n):
        if count[i] == 0:
            pop[i].rank = 0
            fronts[0].append(i)
    k = 0
    while fronts[k]:
        nxt = []
        for i in fronts[k]:
            for j in dominated[i]:
                count[j] -= 1
                if count[j] == 0:
                    pop[j].rank = k + 1
                    nxt.append(j)
        fronts.append(nxt)
        k += 1
    return [[pop[i] for i in f] for f in fronts if f]


def _crowding_distance(front) -> None:
    """Deb's crowding distance: perimeter of the objective-space cuboid.

    Boundary members get infinity so the extremes of the front are never
    discarded.  Without that the front collapses towards its middle,
    which for this problem means quietly throwing away the
    routability-optimal and the HPWL-optimal placements -- the two a
    caller is most likely to want to compare.
    """
    for p in front:
        p.crowd = 0.0
    if len(front) <= 2:
        for p in front:
            p.crowd = float("inf")
        return
    obj = np.array([p.obj for p in front])
    for m in range(obj.shape[1]):
        order = np.argsort(obj[:, m])
        span = obj[order[-1], m] - obj[order[0], m]
        front[order[0]].crowd = float("inf")
        front[order[-1]].crowd = float("inf")
        if span <= 1e-12:
            continue
        for t in range(1, len(order) - 1):
            p = front[order[t]]
            if p.crowd != float("inf"):
                p.crowd += (obj[order[t + 1], m]
                            - obj[order[t - 1], m]) / span


def _tournament(pop, rng) -> Individual:
    """Binary tournament on (rank, crowding) -- NSGA-II's crowded
    comparison operator."""
    a = pop[int(rng.integers(len(pop)))]
    b = pop[int(rng.integers(len(pop)))]
    if a.rank != b.rank:
        return a if a.rank < b.rank else b
    return a if a.crowd > b.crowd else b


def _run_nsga2(prob: _Problem, pop, generations: int, population: int,
               ops: Operators, real_operator: str, rng, verbose: bool):
    need = ops.parents_needed(real_operator)
    for f in _fast_nondominated_sort(pop):
        _crowding_distance(f)
    for gen in range(generations):
        kids = []
        while len(kids) < population:
            parents = [_tournament(pop, rng) for _ in range(need)]
            kids.extend(prob.evaluate(c) for c in
                        _breed(prob, parents, ops, real_operator, rng))
        kids = kids[:population]

        # Elitist replacement over P union Q, which is what makes the
        # seed unloseable: it can only be dropped by individuals that
        # dominate it.
        fronts = _fast_nondominated_sort(pop + kids)
        nxt = []
        for f in fronts:
            _crowding_distance(f)
            if len(nxt) + len(f) <= population:
                nxt.extend(f)
            else:
                f.sort(key=lambda p: -p.crowd)
                nxt.extend(f[:population - len(nxt)])
                break
        pop = nxt
        if verbose:
            _report("nsga2", gen, generations, pop)
    return pop, _pareto_front(pop)


# --------------------------------------------------------------------------
# PESA2 (Corne et al. 2001; Ngo 3.4.2)
# --------------------------------------------------------------------------

def _hyperboxes(pop, bisections: int) -> dict:
    """Map hyperbox -> member indices.

    The grid is re-derived from the current objective ranges every time
    it is needed, which is the adaptive-grid form.  A grid fixed to
    absolute objective values would make box density meaningless once the
    archive has converged into a small region of objective space -- every
    member would land in one box and region selection would degenerate to
    a uniform draw.
    """
    obj = np.array([p.obj for p in pop])
    lo = obj.min(axis=0)
    hi = obj.max(axis=0)
    span = np.where(hi - lo > 1e-12, hi - lo, 1.0)
    idx = np.clip(np.floor((obj - lo) / span * bisections).astype(int),
                  0, bisections - 1)
    out = {}
    for i, row in enumerate(idx):
        out.setdefault(tuple(row), []).append(i)
    return out


def _archive_add(archive, cand: Individual, capacity: int,
                 bisections: int, rng) -> bool:
    """Maintain the archive of non-dominated solutions.

    A candidate enters only if nothing in the archive dominates it, and
    everything it dominates leaves.  Over capacity, a member is removed
    at random *from the most crowded hyperbox* -- density in objective
    space, never objective value, so the archive is thinned where it is
    redundant rather than at whichever end of the front happens to look
    worse under some scalarisation.
    """
    for m in archive:
        if _dominates(m, cand):
            return False
        if m.viol == cand.viol and np.array_equal(m.obj, cand.obj):
            return False
    archive[:] = [m for m in archive if not _dominates(cand, m)]
    archive.append(cand)
    # Truncation can evict the newcomer itself, if the newcomer landed in
    # the most crowded box.  That is intentional and is what makes the
    # capacity a real bound on diversity rather than on age: an arrival
    # that adds nothing to the spread of the front has no claim on a slot
    # just because it arrived last.  It also means a non-dominated member
    # -- the seed included -- can leave the archive, so a member's
    # absence from the returned front is not evidence it was dominated.
    while len(archive) > capacity:
        boxes = _hyperboxes(archive, bisections)
        worst = max(boxes.values(), key=len)
        archive.pop(int(worst[int(rng.integers(len(worst)))]))
    return True


def _region_select(archive, boxes: dict, rng) -> Individual:
    """PESA2's region-based selection.

    Ngo 3.4.2: "Instead of assigning a fitness value to an individual,
    the unit of selection is a hyperbox in the objective space.  PESA2
    chooses non-dense hyperboxes over dense ones because this promotes
    diversity in the population.  An individual is randomly selected from
    the chosen hyperbox for genetic operations."

    Implemented as a binary tournament between two occupied boxes on
    occupancy count, then a uniform draw inside the winner.  The
    consequence worth naming: selection pressure is per *region*, so a
    lone individual in an otherwise empty part of the front is picked as
    often as any member of a crowd of twenty.  That is the mechanism
    rather than a side effect -- it is why PESA2 keeps a spread front
    alive where fitness-per-individual schemes let the crowd take over,
    and the plausible reason it beat NSGA-II on Ngo's larger clusters.
    """
    keys = list(boxes)
    if len(keys) == 1:
        pick = keys[0]
    else:
        i, j = rng.choice(len(keys), size=2, replace=False)
        ka, kb = keys[int(i)], keys[int(j)]
        if len(boxes[ka]) < len(boxes[kb]):
            pick = ka
        elif len(boxes[kb]) < len(boxes[ka]):
            pick = kb
        else:
            pick = ka if rng.random() < 0.5 else kb
    members = boxes[pick]
    return archive[members[int(rng.integers(len(members)))]]


def _run_pesa2(prob: _Problem, pop, generations: int, population: int,
               ops: Operators, real_operator: str, archive_size: int,
               bisections: int, rng, verbose: bool):
    """PESA2's generational loop.

    PESA-II carries two populations: an internal one that is refilled by
    selection from the external archive each generation, varied,
    evaluated, and then folded back into the archive and discarded.
    ``population`` is the internal size and ``archive_size`` the external
    one, so the evaluation budget per generation is identical to
    NSGA-II's -- which is the only way the two are worth comparing.
    """
    archive = []
    for p in pop:
        _archive_add(archive, p, archive_size, bisections, rng)
    need = ops.parents_needed(real_operator)
    for gen in range(generations):
        # The hyperbox grid is computed once per generation, not once per
        # selection: it depends only on the archive, which does not change
        # while a generation is being bred.
        boxes = _hyperboxes(archive, bisections)
        kids = []
        while len(kids) < population:
            parents = [_region_select(archive, boxes, rng)
                       for _ in range(need)]
            kids.extend(prob.evaluate(c) for c in
                        _breed(prob, parents, ops, real_operator, rng))
        for c in kids[:population]:
            _archive_add(archive, c, archive_size, bisections, rng)
        if verbose:
            _report("pesa2", gen, generations, archive)
    return archive, _pareto_front(archive)


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------

def _report(tag, gen, generations, pop) -> None:
    obj = np.array([p.obj for p in pop])
    best = obj.min(axis=0)
    print("  %s gen %3d/%d  pop %3d  best hpwl %8.1f  cross %5.0f  "
          "ovl %8.1f  assoc %7.1f"
          % (tag, gen + 1, generations, len(pop), best[0], best[1],
             best[2], best[3]))


def _scalarise(m: dict, weights: K.Weights) -> float:
    """The stated scalarisation used to order the returned front.

    Deliberately the same expression the gradient placer uses to choose
    its best iterate -- HPWL plus weighted overlap plus weighted
    off-board area, plus the association term -- with the routability
    proxy added at :data:`CROSSING_MM` per crossing.  Same weights
    object, same terms, so ``front[0]`` and ``analytic.place()``'s result
    are ranked by the same rule and can be compared directly.

    This is a presentation order and nothing more.  Ngo's chapter 3.4.1
    is the argument against believing it: the ranking is a function of
    the weights, and the weights are a guess.
    """
    return (m["hpwl_mm"]
            + weights.overlap * m["overlap_mm2"]
            + weights.outside * m["outside_mm2"]
            + weights.assoc * m["assoc_mm"]
            + CROSSING_MM * m["net_crossings"])


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def place(ctx, layout: Layout, algorithm: str = "pesa2",
          generations: int = 40, population: int = 40, seed: int = 0,
          weights: K.Weights = None, operators: Operators = None,
          real_operator: str = "pcx", crossing_limit: int = 80,
          clearance: float = 0.1, try_sides: bool = False,
          archive_size: int = None, bisections: int = 8,
          sigma_mm: float = 2.0, verbose: bool = False) -> list:
    """Multi-objective global placement.  Returns a Pareto front.

    ``layout`` is read, not written: the incoming placement becomes
    member zero of generation zero and is otherwise left alone, so a
    caller can compare against it afterwards.  Each returned
    :class:`bdgen.layout.model.Layout` is an independent copy carrying
    its own objective values in ``.metrics``.

    The list is sorted best-first by :func:`_scalarise`, which is the
    gradient placer's own best-iterate score plus :data:`CROSSING_MM` per
    net crossing.  ``front[0]`` is therefore a drop-in replacement for
    ``analytic.place()``'s result -- but taking only ``front[0]`` throws
    away the reason this placer exists.  Ngo's chapter 6 measured the
    HPWL-versus-routability trade-off as real and strong, and the members
    behind ``front[0]`` are where it is visible.

    ``crossing_limit`` is how many nets, largest first,
    :func:`bdgen.layout.cost.net_crossings` considers.  It is the single
    biggest lever on runtime and the one place this implementation is
    knowingly approximate: the proxy is quadratic in segment count, so on
    this board it costs 8 ms at limit 20, 66 ms at limit 80 and 437 ms at
    the cost module's own default of 400 -- against 0.04 ms for HPWL and
    15 ms for overlap.  Ngo hit the same wall from the other side: adding
    his routability objective took a 100,000-evaluation run from 18.2 s
    to 82.9 s, and "the performance of the genetic algorithm was driven
    by the computation involved in calculating the routability score".
    The default of 80 keeps a full run affordable; raise it if the front
    matters more than the clock, and note that the absolute crossing
    count is only comparable between runs at the same limit.

    ``algorithm`` is ``"pesa2"`` (the default, on Ngo's evidence) or
    ``"nsga2"``.  ``real_operator`` is one of ``pcx`` (his final choice),
    ``sbx``, ``de`` or ``spx``; he found SPX significantly worst overall
    and SBX best on his largest cluster, which is worth knowing here
    because this board is nearly eight times larger than that cluster.

    ``try_sides`` promotes the side gene to a decision variable and is
    off by default.  See the module docstring: the routability proxy
    cannot see layers, so flipping a component to the far side removes
    both overlap and crossings for free, and Ngo observed exactly that
    degenerate behaviour in his own runs.
    """
    if algorithm not in ("pesa2", "nsga2"):
        raise ValueError("algorithm must be 'pesa2' or 'nsga2'")
    if real_operator not in REAL_OPERATORS:
        raise ValueError("real_operator must be one of %s"
                         % ", ".join(REAL_OPERATORS))
    w = weights or K.Weights()
    ops = operators or Operators()
    need = ops.parents_needed(real_operator)
    if population < max(4, need):
        raise ValueError("population must be at least %d for the %s "
                         "operator" % (need, real_operator))
    rng = np.random.default_rng(seed)
    board = ctx.board
    prob = _Problem(ctx, layout, crossing_limit, clearance, try_sides)

    t0 = time.time()
    pop = _initial_population(prob, population, sigma_mm, rng)
    if algorithm == "nsga2":
        _final, front = _run_nsga2(prob, pop, generations, population, ops,
                                  real_operator, rng, verbose)
    else:
        _final, front = _run_pesa2(prob, pop, generations, population, ops,
                                  real_operator,
                                  archive_size or population, bisections,
                                  rng, verbose)
    seconds = time.time() - t0

    # -- materialise ------------------------------------------------------
    grid = K.DensityGrid.for_board(board)
    st = prob.st
    out = []
    for ind in front:
        st.x[:] = ind.x
        st.y[:] = ind.y
        st.rot[:] = ind.rot
        st.side[:] = ind.side
        cand = layout.copy()
        st.store(cand)
        # Every term the rest of the package reports, so a front member
        # is directly comparable with a gradient-placer result -- plus
        # the objectives under their own names.  ``net_crossings`` is
        # recorded at ``crossing_limit`` rather than the cost module's
        # default, and ``crossing_limit`` is stored beside it: a number
        # whose sampling depth is invisible is a number that gets
        # misread.
        #
        # This is not free: the density and net-separation terms inside
        # ``K.evaluate`` cost about 0.68 s per front member on this
        # board, so a 40-member front spends ~27 s here on top of the
        # search.  Kept anyway -- a front whose members cannot be
        # compared with an ``analytic.place()`` result on the same terms
        # is a front nobody can act on.
        m = K.evaluate(st, board, grid, w, c=0.5, include_crossings=False)
        m["net_crossings"] = float(ind.obj[1])
        m["crossing_limit"] = crossing_limit
        # ``K.evaluate`` reports overlap at zero clearance; the objective
        # was minimised at ``clearance``.  Both are recorded rather than
        # one silently overwriting the other -- on this board the seed
        # reads 20312 mm^2 at clearance 0 and 23674 mm^2 at 0.1 mm, and a
        # reader comparing the wrong pair of numbers would conclude the
        # placer had made overlap worse.
        m["overlap_clearance_mm2"] = float(ind.obj[2])
        m["ga_clearance_mm"] = clearance
        m["scalar"] = _scalarise(m, w)
        m["feasible"] = ind.viol <= 0.0
        cand.metrics = m
        cand.stage = "global"
        cand.provenance["global_placer"] = (
            "%s multi-objective GA (Ngo 2024), %s crossover"
            % (algorithm, real_operator))
        cand.provenance["global_seconds"] = round(seconds, 2)
        cand.provenance["ga_generations"] = generations
        cand.provenance["ga_population"] = population
        cand.provenance["ga_evaluations"] = prob.evaluations
        cand.provenance["ga_objectives"] = list(OBJECTIVES)
        cand.provenance["ga_assoc_pairs"] = int(len(st.assoc_aux))
        cand.provenance["ga_crossing_limit"] = crossing_limit
        cand.provenance["ga_front_size"] = len(front)
        cand.provenance["ga_side_gene"] = (
            "free -- WARNING: net_crossings is layer-blind, so a "
            "cross-side net is an unpaid win (Ngo ch.7 limitation 2)"
            if try_sides else "frozen at seed value")
        cand.provenance["overlap_ratio"] = round(
            K.overlap_ratio(st, clearance), 4)
        out.append(cand)

    out.sort(key=lambda c: c.metrics["scalar"])
    return out
