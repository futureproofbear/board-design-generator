"""Stage 5: per-component local refinement -- the RL_PCB MDP, sampled.

Legalisation is a repair pass, not an optimiser.  It removes overlap along
axes chosen from the *global* placement and pays HPWL for doing it -- see
``legalize.provenance["hpwl_growth_pct"]``.  Nothing after it tries to win
any of that back, because the analytic placer cannot simply be re-run on a
legal layout: its gradient step moves every component at once, so overlap
reappears on the first iteration.

This stage is the missing polish: one component at a time, small moves, every
move checked for legality before it is accepted.  The formulation is taken
from Vassallo & Bajada, *Learning Circuit Placement Techniques Through
Reinforcement Learning with Adaptive Rewards*, DATE 2024
(github.com/LukeVassallo/RL_PCB).

**This is not a trained policy, and its results are not comparable to one.**

RL_PCB trains TD3 and SAC actors on the MDP below.  ``bdgen`` has no
deep-learning dependency -- no torch, and acquiring one for a polish pass
would be the wrong trade -- so what is implemented here is:

* their observation space, exactly (23 dimensions, :func:`observation`);
* their action space, exactly (3 dimensions, :func:`apply_action`);
* their reward, exactly, including the ``tan`` shaping and the **adaptive
  reward** target ratchet (:func:`reward`, :func:`ratchet`);
* their multi-agent environment loop (every component is an agent, shuffled
  order per step, so neighbours react to each other within a step);

with the *learned actor replaced by the cross-entropy method* -- sample K
actions from a Gaussian over the 3-dim action space, keep the elite fraction,
refit, repeat, take the best.  A sampling optimiser has no memory across
steps and no notion of delayed reward, which is most of what a trained actor
buys.  Read the numbers this produces as "their MDP, greedily optimised", not
as a reproduction of their results.

**The adaptive reward, and why it matters.**  The reward normalises progress
against a target::

    x = (Wi - W) / (Wi - We)

where ``Wi`` is the wirelength at episode start and ``We`` is the achievable
target.  Held fixed, ``We`` has to come from somewhere -- an expert
placement, a prior run, a guess -- and the reward is only as meaningful as
that number, which is precisely the design-dependent tuning this whole
package tries to avoid.  Vassallo & Bajada's answer is to make it a ratchet:
whenever the agent reaches a better value that is *still legal*, ``We`` is
lowered to it.  The reward is then always measured against the best legal
placement found so far, which is self-supervising -- no expert target is
needed -- and the denominator tightens as the placement improves, so the same
reward scale keeps discriminating between moves long after a fixed target
would have saturated.  Here the ratchet also fires when a *neighbour's* move
improves this agent's wirelength, because that is equally "a better legal
value reached".

**One caveat about the reward that has not gone away.**  With ``p = 0`` the
reward is a strictly monotone function of the agent's own euclidean
wirelength, so the ``tan`` shaping and the adaptive target do not change
which action a *greedy* sampler picks.  They change the gradient a *learned*
actor sees, which is what they are for.  They are implemented faithfully
rather than optimised away, so the reward trace is comparable to theirs and a
learned actor could be dropped in later -- but nobody should claim the
shaping is doing work in this configuration.

**Departures from RL_PCB.**  All of them exist for one reason: a refinement
pass that optimises a different objective than the placer spends its budget
undoing the placer's work.  Every one is switchable, and every one was kept
or rejected on a measurement, not on an argument.  Numbers below are ALPHA15
FCVG784, ``steps=20``, mean of seeds 0/1/2 against one legal input.

1. **Per-net weighting.**  Wirelength is weighted by
   ``PlacementState.net_weight``.  RL_PCB counts nets equally; this package
   does not, for the reason in ``cost.DEFAULT_NET_WEIGHTS``.

2. **The euclidean term carries the declared non-net requirements** --
   aux-to-parent association, matched-distance sets and cluster cohesion, at
   ``cost.Weights``' own weights.  This is less a new term than a
   restoration: RL_PCB's euclidean wirelength is "distance to the connected
   neighbours", and the pads tying a decoupling capacitor to the pin it
   serves are connected neighbours -- just on a power net, which
   ``LayoutContext.ignore_power`` removes from ``signal_nets`` (RL_PCB has the
   same ``ignore_power_nets`` switch).  Matched-distance pairs and cluster
   peers are the same kind of statement.

   **The unmodified objective damages three of the four requirements it does
   not know about.**  Run with the extras off and the clearance term dead
   (``assoc_weight=0, matched_weight=0, cohesion_weight=0, margin_mm=0``),
   against an input at HPWL 13840.6 mm, assoc median 4.000 mm, cohesion
   199.85 and matched spread 324.7:

   =========================  ==========  ==========
   quantity                   published   with extras
   =========================  ==========  ==========
   HPWL change                  -1.08%      -2.00%
   move acceptance               10.6%       26.8%
   assoc median (mm)             4.382       3.316
   cohesion                     194.27      180.49
   matched spread               405.8        27.6
   worst matched skew (mm)       14.40        4.69
   =========================  ==========  ==========

   Assoc median and matched spread both come out *worse than the input* under
   the published objective: it pays for wirelength by pulling decoupling
   capacitors off their pins and letting the DAC's two output channels drift
   apart.  Those are the trades ``Weights.assoc`` and ``Weights.matched``
   exist to forbid.

3. **The overlap term measures clearance margin, not existing overlap**
   (:func:`clearance_pressure`).  On a legal layout the published
   overlap-ray vector is identically zero, so ``ol_term`` was a constant 1 and
   with their ``m = 2`` a fifth of the reward was dead weight -- measured, not
   assumed.  Measuring how close each sector is to *losing* its clearance
   instead makes the term vary without touching the formula.  It is worth
   +0.24 percentage points of HPWL and +3.9 points of move acceptance
   (``margin_mm=0`` gives -1.76% and 22.9%), and it works: mean clearance
   pressure falls from 0.1444 to 0.1230 over a run, and rises to 0.1985 if
   ``m`` is set to 0.

4. **``m`` is 4 rather than their 2**, because in this package ``m`` weights
   a different quantity (see above) and the sweep in :class:`RewardWeights`
   says 4 dominates 2 on every axis measured.

**What did not work, and is off by default.**  Biasing the direction
proposal by the line-of-sight rays -- the eight occlusion fractions the
observation computes and the sampler otherwise ignores -- looked obvious and
does nothing.  It does what it was meant to at the candidate level: 30.5% of
biased proposals come out legal against 26.5% of uniform ones.  It does not
convert into anything.  Acceptance is identical to three significant figures
(26.8% either way) and HPWL is inside seed noise (-2.05% biased, -2.00%
uniform, against a seed-to-seed spread of 0.9 points on the published
weights).  Nor is it being washed out by the cross-entropy refit: with
``rounds=1``, where the proposal is the only thing that draws samples,
uniform is *better* (-3.09% against -2.25%).

The mechanism is that free space and short wirelength are different
directions.  The bias aims samples where there is room, and the reward is
where the connected pads are; a uniform first round is the better explorer
because exploration is round zero's whole job.  A proposal aimed at the
reward instead (``proposal="pull"``, the descent direction of the agent's own
objective) fares no better -- -2.23%, also inside noise.  All three modes are
kept behind :func:`sector_weights` because the measurement is worth being
able to repeat, and the default is ``uniform``: the published behaviour, on
the grounds that an unproven change should not be a default.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from bdgen.layout import cost as K
from bdgen.layout import legalize as LZ
from bdgen.layout.model import Layout, ROTATIONS


#: Sample points per line-of-sight ray.  Twelve resolves an 0402 courtyard at
#: the far end of a BGA's ray; more only costs time.
RAY_SAMPLES = 12

#: Cost of walking off the board, per remaining step.  RL_PCB terminates the
#: episode too; here termination has no meaning, because the layout must stay
#: legal and an off-board candidate is simply rejected -- but the penalty is
#: kept so that candidate *ranking* matches their MDP.
BOUNDARY_PENALTY_PER_STEP = 15.0

#: Reused so a proposal mode that does not need the rays does not pay for them.
_ZERO8 = np.zeros(8)

#: Direction-proposal modes; see :func:`sector_weights`.
PROPOSALS = ("uniform", "los", "pull", "los+pull")


@dataclass
class RewardWeights:
    """Relative weight of the three reward components.

    ``n=8, m=2, p=0`` is the best configuration Vassallo & Bajada report from
    their weight sweep -- :meth:`published` -- and the ``p=0`` is worth
    noticing: HPWL is the number everyone reports, and their own sweep says
    the euclidean star length is the better *training signal* for it.

    The default here raises ``m`` to 4, because ``m`` weights a different
    quantity in this package: their overlap rays are identically zero on a
    legal layout, so this measures clearance margin instead (see
    :func:`clearance_pressure`).  Sweep at ``steps=20``, mean of seeds 0/1/2,
    input at HPWL 13840.6 mm / assoc median 4.000 / cohesion 199.85 / matched
    spread 324.7:

    ==============  ========  =======  ======  =======  =========
    n / m / p       dHPWL     assocM   cohes   mspread  pressure
    ==============  ========  =======  ======  =======  =========
    8 / 2 / 0        -2.07%    3.343   181.3     67.0     0.1387
    8 / 4 / 0        -2.00%    3.316   180.5     27.6     0.1269
    8 / 8 / 0        -1.93%    3.329   181.0     17.6     0.1193
    8 / 0 / 0        -2.00%    3.331   176.3     37.5     0.1985
    8 / 0 / 2        -2.37%    3.321   176.7     77.4     0.2034
    8 / 2 / 2        -2.16%    3.342   180.1     88.5     0.1423
    4 / 2 / 4        -4.13%    3.136   176.1    100.4     0.1442
    4 / 4 / 4        -3.38%    3.225   179.7    127.2     0.1202
    2 / 2 / 6        -2.93%    3.213   179.6    223.4     0.1322
    0 / 2 / 8        -2.68%    4.556   197.8    322.2     0.0375
    ==============  ========  =======  ======  =======  =========

    Three things fall out of that, and only the first is a free lunch.

    ``m = 4`` dominates ``m = 2``: same HPWL inside noise, better clearance
    pressure, better matched spread, better association, and markedly steadier
    across seeds (-2.07/-1.92/-2.02 against -3.07/-1.35/-1.78).  Pressure is
    monotone in ``m`` all the way from 0.20 at ``m = 0`` to 0.12 at ``m = 8``,
    which is the clearance term doing exactly what it was changed to do.

    ``p > 0`` buys HPWL and sells the matched-distance specification.
    ``4/2/4`` is the best HPWL in the table by nearly two points -- and its
    matched spread is 100.4 against 27.6, because the extras that defend the
    declared requirements ride on the *euclidean* term and raising ``p``
    dilutes them.  A matched pair is a specification and not a preference
    (``cost.Weights.matched``), so ``p`` stays 0 by default and the trade is
    left to the caller who wants it.

    ``n = 0`` is the control that proves the point: with the euclidean term
    switched off entirely, association median (4.556) and matched spread
    (322.2) come out worse than the *input* placement's 4.000 and 324.7.
    """
    euclidean: float = 8.0
    overlap: float = 4.0
    hpwl: float = 0.0

    @classmethod
    def published(cls) -> "RewardWeights":
        """Vassallo & Bajada's reported best config, for comparison runs."""
        return cls(euclidean=8.0, overlap=2.0, hpwl=0.0)

    @property
    def total(self) -> float:
        return max(self.euclidean + self.overlap + self.hpwl, 1e-9)


# --------------------------------------------------------------------------
# Per-agent precomputation
# --------------------------------------------------------------------------

class Agent:
    """One component, and everything about its neighbourhood that is static.

    An agent turn evaluates a few dozen candidate poses and only *this*
    component moves during them.  So the pads that do not belong to it are
    resolved once per turn and reduced to per-net bounding intervals, and the
    candidate loop recomputes only its own pads.  Without that split, scoring
    U1 -- three hundred-odd nets -- costs a thousand pad transforms per
    candidate, and the pass takes minutes rather than seconds.
    """

    __slots__ = ("i", "ref", "nets", "own", "own_seg", "oth_seg",
                 "oth_flat", "nw", "pair_own", "pair_oth", "pair_w",
                 "group", "ray_len", "wi", "hi", "we", "he", "reward",
                 "as_ent", "as_lx", "as_ly", "as_seg", "as_k", "as_kind",
                 "mt_ent", "mt_lx", "mt_ly", "mt_seg", "mt_k", "mt_kind",
                 "mt_set", "mt_peers", "cl_id", "cl_peers", "cl_size")

    def __init__(self, st: K.PlacementState, i: int):
        self.i = i
        self.ref = st.refs[i]
        nw_all = getattr(st, "net_weight", None)
        if nw_all is None:
            nw_all = np.ones(len(st.nets))

        nets, own, own_seg, oth_flat, oth_seg, nw = [], [], [0], [], [0], []
        pair_own, pair_oth, pair_w = [], [], []
        for k in st.comp_nets[i]:
            a, b = int(st.net_start[k]), int(st.net_start[k + 1])
            if b - a < 2:
                continue
            mine = [t for t in range(a, b) if st.pad_owner[t] == i]
            theirs = [t for t in range(a, b) if st.pad_owner[t] != i]
            if not mine:
                continue
            nets.append(k)
            nw.append(float(nw_all[k]))
            base = len(own)
            oth_base = len(oth_flat)
            own.extend(mine)
            own_seg.append(len(own))
            oth_flat.extend(theirs)
            oth_seg.append(len(oth_flat))
            # Star wirelength: every own pad to every other pad on the net.
            # A net whose pads are all ours contributes no pairs, which is
            # correct -- translating the component cannot change it.
            for u in range(len(mine)):
                for v in range(len(theirs)):
                    pair_own.append(base + u)
                    pair_oth.append(oth_base + v)
                    pair_w.append(float(nw_all[k]))

        self.nets = np.asarray(nets, dtype=np.int64)
        self.own = np.asarray(own, dtype=np.int64)
        self.own_seg = np.asarray(own_seg, dtype=np.int64)
        self.oth_flat = np.asarray(oth_flat, dtype=np.int64)
        self.oth_seg = np.asarray(oth_seg, dtype=np.int64)
        self.nw = np.asarray(nw, dtype=float)
        self.pair_own = np.asarray(pair_own, dtype=np.int64)
        self.pair_oth = np.asarray(pair_oth, dtype=np.int64)
        self.pair_w = np.asarray(pair_w, dtype=float)

        #: components this one shares a signal net with -- the "connected
        #: component group" the observation's ``euc_dist`` is measured to
        self.group = (np.unique(st.pad_owner[self.oth_flat])
                      if len(self.oth_flat) else np.zeros(0, dtype=np.int64))

        self.ray_len = 1.5 * max(float(st.cw[i]), float(st.ch[i]))
        self._build_pair_terms(st, i)
        self._build_cluster(st, i)

        # episode-start values and adaptive targets, filled by refine()
        self.wi = 0.0
        self.hi = 0.0
        self.we = 0.0
        self.he = 0.0
        self.reward = 0.0

    def _build_pair_terms(self, st: K.PlacementState, i: int):
        """Flatten the aux-to-parent and matched-distance pairs ``i`` is in.

        Both tables have the same shape -- ``(comp_a, comp_b, one local pad on
        a, many candidate pads on b)`` -- and in both a component can be on
        either end: an 0402 decoupling capacitor or the BGA it decouples, a
        DAC or the SMA connector it drives.  Both ends move, so both are
        collected, and the two tables share one flattener.

        Each pair becomes one *group* of rows, one row per candidate pad on
        the many-pad side, and the pair's realised distance is the minimum
        over its group: the same "nearest ball wins" rule as
        ``cost.association_cost`` and ``cost._matched_one``, which exists so
        that a capacitor cannot satisfy the term by approaching a ball on the
        far side of the die.
        """
        # associations, normalised into the four-tuple shape
        aux = getattr(st, "assoc_aux", np.zeros(0, dtype=np.int64))
        par = getattr(st, "assoc_parent", np.zeros(0, dtype=np.int64))
        self.as_ent = [(int(aux[k]), int(par[k]), st.assoc_aux_local[k],
                        st.assoc_parent_pads[k]) for k in range(len(aux))]
        (self.as_lx, self.as_ly, self.as_seg, self.as_k,
         self.as_kind) = _flatten_side(self.as_ent, i)

        # matched-distance sets, already in that shape.  The set index is
        # kept per group, because the target a member is pulled towards is a
        # property of its set, not of the pair.
        self.mt_ent = []
        self.mt_set = []
        self.mt_peers = []
        sets = getattr(st, "matched_sets", ())
        for s, entries in enumerate(sets):
            for e in entries:
                self.mt_ent.append(e)
                self.mt_set.append(s)
        (self.mt_lx, self.mt_ly, self.mt_seg, self.mt_k,
         self.mt_kind) = _flatten_side(self.mt_ent, i)
        # for each group this agent owns, the other entries of the same set --
        # they do not move during the turn, so their distances give the target
        for g in self.mt_k:
            s = self.mt_set[g]
            self.mt_peers.append([e for t, e in enumerate(self.mt_ent)
                                  if self.mt_set[t] == s and t != g])

    def _build_cluster(self, st: K.PlacementState, i: int):
        """The other members of this component's functional cluster.

        ``cost.cohesion_cost`` measures each member's distance to its
        cluster's centroid.  Here the centroid is taken over the *other*
        members: within one agent turn they are the only part that is fixed,
        and a centroid that included this component would pull it towards a
        point it is itself defining -- self-attraction that weakens exactly as
        the cluster gets small, which is backwards.
        """
        cl = getattr(st, "cluster", None)
        self.cl_id = -1
        self.cl_peers = np.zeros(0, dtype=np.int64)
        self.cl_size = 0
        if cl is None or cl[i] < 0:
            return
        m = np.nonzero(cl == cl[i])[0]
        if len(m) < 2:
            return
        self.cl_id = int(cl[i])
        self.cl_peers = m[m != i]
        self.cl_size = len(m)

    @property
    def connected(self) -> bool:
        return (len(self.pair_own) > 0 or len(self.as_lx) > 0
                or len(self.mt_lx) > 0 or self.cl_size > 0)


def _flatten_side(entries, i: int):
    """Rows of ``entries`` in which component ``i`` takes part.

    Returns ``(local_x, local_y, group_offsets, entry_indices, kinds)``, where
    ``kind`` is 0 when ``i`` is the single-pad end and 1 when it is the
    many-pad end.  The local coordinates are always *this* component's, so the
    candidate loop transforms them and nothing else.
    """
    lx, ly, seg, ks, kind = [], [], [0], [], []
    for k, (a, b, alocal, bpads) in enumerate(entries):
        if a == i:
            m = len(bpads)
            lx.extend([float(alocal[0])] * m)
            ly.extend([float(alocal[1])] * m)
            kind.append(0)
        elif b == i:
            lx.extend(np.asarray(bpads)[:, 0].tolist())
            ly.extend(np.asarray(bpads)[:, 1].tolist())
            kind.append(1)
        else:
            continue
        seg.append(len(lx))
        ks.append(k)
    return (np.asarray(lx, dtype=float), np.asarray(ly, dtype=float),
            np.asarray(seg, dtype=np.int64), ks, kind)


# --------------------------------------------------------------------------
# Geometry, incrementally
# --------------------------------------------------------------------------

def _rot_terms_one(st: K.PlacementState, i: int, rot: int, side: int):
    """``(cos, sin, mirror)`` for one component at one rotation.

    Duplicates :meth:`PlacementState._rot_terms` for a single index rather
    than calling it, because the array version touches all n components and
    this sits on the candidate loop's hot path.  The sign convention must stay
    identical to it -- see the note in ``geometry.transform``.
    """
    mirror = -1.0 if side else 1.0
    a = math.radians(-ROTATIONS[rot % 4]) * mirror
    return math.cos(a), math.sin(a), mirror


def _box_of(st: K.PlacementState, i: int, x: float, y: float, rot: int):
    """Courtyard ``(x0, y0, x1, y1)`` for component ``i`` placed as given."""
    ca, sa, mirror = _rot_terms_one(st, i, rot, int(st.side[i]))
    ox = st.cox[i]
    oy = st.coy[i] * mirror
    cx = x + ox * ca - oy * sa
    cy = y + ox * sa + oy * ca
    if rot % 2:
        w, h = float(st.ch[i]), float(st.cw[i])
    else:
        w, h = float(st.cw[i]), float(st.ch[i])
    return cx - 0.5 * w, cy - 0.5 * h, cx + 0.5 * w, cy + 0.5 * h


class _Boxes:
    """Cached courtyard boxes with single-component update.

    Recomputing all n boxes per candidate is the other thing that makes a
    naive version unusable: at ``steps x agents x candidates`` it is hundreds
    of thousands of full geometry passes over the whole board.
    """

    def __init__(self, st: K.PlacementState):
        self.st = st
        x0, y0, x1, y1 = st.courtyard_boxes()
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        # Same-side masks, precomputed.  Side is not an action here, so these
        # never change; the diagonal is cleared so a component never collides
        # with itself.
        self.same = [(st.side == st.side[i]) for i in range(st.n)]
        for i in range(st.n):
            self.same[i][i] = False

    def set(self, i: int, b) -> None:
        self.x0[i], self.y0[i], self.x1[i], self.y1[i] = b

    def as_tuple(self):
        return self.x0, self.y0, self.x1, self.y1

    def overlaps_any(self, i: int, b, clearance: float) -> bool:
        """``legalize._overlaps_any``, for a hypothetical box for ``i``."""
        x0, y0, x1, y1 = b
        dx = np.minimum(self.x1, x1) - np.maximum(self.x0, x0) + clearance
        dy = np.minimum(self.y1, y1) - np.maximum(self.y0, y0) + clearance
        return bool(np.any(self.same[i] & (dx > 0.0) & (dy > 0.0)))

    def near(self, i: int, radius: float) -> np.ndarray:
        """Same-side components within ``radius`` edge-to-edge of ``i``.

        The ray casting only needs components a ray can reach, and on this
        board that is a handful out of several hundred.  Filtering first turns
        the observation from the dominant cost into a rounding error.
        """
        gx = np.maximum(self.x0 - self.x1[i], self.x0[i] - self.x1)
        gy = np.maximum(self.y0 - self.y1[i], self.y0[i] - self.y1)
        m = self.same[i] & (np.maximum(gx, gy) <= radius)
        return np.nonzero(m)[0]


def _inside(board, b) -> bool:
    u = board.usable
    return (b[0] >= u.x0 - 1e-9 and b[1] >= u.y0 - 1e-9
            and b[2] <= u.x1 + 1e-9 and b[3] <= u.y1 + 1e-9)


# --------------------------------------------------------------------------
# Observation -- RL_PCB's 23 dimensions
# --------------------------------------------------------------------------

def line_of_sight_rays(st: K.PlacementState, ag: "Agent", boxes: _Boxes,
                       nb: np.ndarray) -> np.ndarray:
    """Fraction of each of 8 rays occluded by other courtyards.

    Rays leave the component centre at 45-degree intervals and run out to
    ``1.5 * max(component size)``.  RL_PCB's purpose for these is to tell the
    agent which way is *free*, which is information the overlap rays cannot
    give once the placement is already non-overlapping -- exactly the regime
    this stage runs in.
    """
    out = np.zeros(8)
    if len(nb) == 0 or ag.ray_len <= 0.0:
        return out
    bx0, by0, bx1, by1 = boxes.as_tuple()
    i = ag.i
    cx = 0.5 * (bx0[i] + bx1[i])
    cy = 0.5 * (by0[i] + by1[i])
    t = (np.arange(1, RAY_SAMPLES + 1) - 0.5) / RAY_SAMPLES * ag.ray_len
    th = np.arange(8) * (math.pi / 4.0)
    px = cx + np.cos(th)[:, None] * t[None, :]
    py = cy + np.sin(th)[:, None] * t[None, :]
    hit = ((px[:, :, None] >= bx0[nb]) & (px[:, :, None] <= bx1[nb])
           & (py[:, :, None] >= by0[nb]) & (py[:, :, None] <= by1[nb]))
    return hit.any(axis=2).mean(axis=1)


def overlap_rays(st: K.PlacementState, ag: "Agent", boxes: _Boxes,
                 nb: np.ndarray) -> np.ndarray:
    """Fraction of this courtyard overlapped by others, per 45-degree sector.

    Each overlapping neighbour's intersection area is charged to the sector
    its centre lies in and normalised by an eighth of this component's own
    courtyard area, so a sector reads 1.0 when that eighth is fully buried.
    On a legal layout every entry is zero; see the module docstring on why
    that is computed rather than assumed.
    """
    out = np.zeros(8)
    if len(nb) == 0:
        return out
    bx0, by0, bx1, by1 = boxes.as_tuple()
    i = ag.i
    dx = np.minimum(bx1[nb], bx1[i]) - np.maximum(bx0[nb], bx0[i])
    dy = np.minimum(by1[nb], by1[i]) - np.maximum(by0[nb], by0[i])
    inter = np.where((dx > 0.0) & (dy > 0.0), dx * dy, 0.0)
    if not np.any(inter > 0.0):
        return out
    cx = 0.5 * (bx0[i] + bx1[i])
    cy = 0.5 * (by0[i] + by1[i])
    ang = np.arctan2(0.5 * (by0[nb] + by1[nb]) - cy,
                     0.5 * (bx0[nb] + bx1[nb]) - cx)
    sec = np.round(ang / (math.pi / 4.0)).astype(np.int64) % 8
    share = max((bx1[i] - bx0[i]) * (by1[i] - by0[i]) / 8.0, 1e-9)
    np.add.at(out, sec, inter / share)
    return np.minimum(out, 1.0)


def clearance_pressure(b, nx0, ny0, nx1, ny1, band: float) -> np.ndarray:
    """Per-sector closeness to violating the clearance band.

    **A departure from RL_PCB, and the reason for it.**  Their reward's third
    term is ``clip(1 - sum(overlap_rays)/8, 0, inf)``, measured over *existing*
    overlap.  On an already-legal layout that vector is identically zero and
    the term is a constant 1, so with their reported ``m = 2`` a fifth of the
    reward was dead weight -- measured, not assumed: see the module docstring.

    Replacing the measurement makes the term informative without touching the
    formula.  Each sector reports how close this component is to *losing* its
    clearance rather than how much it has already lost: ``0`` when the nearest
    neighbour in that sector is at least ``band`` millimetres clear, rising
    linearly to ``1`` when it is touching.  The published expression is then
    applied unchanged, so ``ol_term`` still means "how much of the courtyard's
    surroundings is comfortable" -- it simply now varies, and an agent can
    improve it.  A sector's value is the *maximum* over its neighbours, not
    the sum: crowding is set by the closest thing in that direction, and
    summing would let three distant parts read as one adjacent one.

    ``b`` is the candidate courtyard box and ``n*`` the cached boxes of the
    neighbours to consider.  Evaluated per candidate, which is what makes this
    a signal rather than a decoration.
    """
    out = np.zeros(8)
    if len(nx0) == 0 or band <= 0.0:
        return out
    x0, y0, x1, y1 = b
    # separating-axis gap: negative means the boxes interpenetrate, which the
    # clip turns into a saturated 1 rather than a nonsense negative pressure
    gap = np.maximum(np.maximum(nx0 - x1, x0 - nx1),
                     np.maximum(ny0 - y1, y0 - ny1))
    p = np.clip(1.0 - gap / band, 0.0, 1.0)
    m = p > 0.0
    if not np.any(m):
        return out
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    ang = np.arctan2(0.5 * (ny0[m] + ny1[m]) - cy,
                     0.5 * (nx0[m] + nx1[m]) - cx)
    sec = np.round(ang / (math.pi / 4.0)).astype(np.int64) % 8
    np.maximum.at(out, sec, p[m])
    return out


def mean_pressure(st: K.PlacementState, agents, boxes: _Boxes,
                  band: float, step_mm: float) -> float:
    """Mean ``sum(clearance_pressure)/8`` over the agents.

    Reported before and after so that the departure documented in
    :func:`clearance_pressure` can be checked rather than believed: with the
    published overlap-ray measurement this number is exactly 0.0 at both ends
    on any legal layout, which is what made the term dead.
    """
    if not agents:
        return 0.0
    tot = 0.0
    for ag in agents:
        i = ag.i
        nb = boxes.near(i, ag.ray_len + step_mm + band)
        b = (boxes.x0[i], boxes.y0[i], boxes.x1[i], boxes.y1[i])
        press = clearance_pressure(b, boxes.x0[nb], boxes.y0[nb],
                                   boxes.x1[nb], boxes.y1[nb], band)
        tot += float(np.sum(press)) / 8.0
    return tot / len(agents)


def observation(st: K.PlacementState, ag: "Agent", boxes: _Boxes,
                board) -> np.ndarray:
    """RL_PCB's 23-dimensional observation for one agent.

    ``[8 line-of-sight | 8 overlap | 2 dom | 2 euc_dist | 2 position |
    1 orientation]``.

    The cross-entropy sampler does not consume this -- only the overlap rays
    feed the reward -- but it is the state the MDP is defined over, it is what
    a learned actor would be handed, and computing it makes the claim "this is
    their MDP" checkable rather than asserted.  It is evaluated once per agent
    turn, not once per candidate, which is where it would cost real time.
    """
    i = ag.i
    nb = boxes.near(i, ag.ray_len)
    los = line_of_sight_rays(st, ag, boxes, nb)
    ovr = overlap_rays(st, ag, boxes, nb)

    diag = max(math.hypot(board.width_mm, board.height_mm), 1e-9)

    # dom: mean pad-referenced offset to the connected pads.  Pad-referenced
    # rather than centroid-referenced because that is what the wirelength is
    # measured over -- the same argument as cost.build_associations makes.
    # zero when the only thing connecting this component is an association --
    # there is no signal-net pad pair to take an offset over, and np.mean of
    # an empty slice is a NaN that would propagate into the observation
    dom = np.zeros(2)
    if len(ag.pair_own):
        ox, oy = _own_pad_xy(st, ag, float(st.x[i]), float(st.y[i]),
                             int(st.rot[i]))
        tx, ty = _pad_xy_of(st, ag.oth_flat)
        dom[0] = float(np.mean(tx[ag.pair_oth] - ox[ag.pair_own])) / diag
        dom[1] = float(np.mean(ty[ag.pair_oth] - oy[ag.pair_own])) / diag

    # euc_dist: (distance, angle) to the midpoint of the connected group
    euc = np.zeros(2)
    if len(ag.group):
        dxg = float(np.mean(st.x[ag.group])) - float(st.x[i])
        dyg = float(np.mean(st.y[ag.group])) - float(st.y[i])
        euc[0] = math.hypot(dxg, dyg) / diag
        euc[1] = (math.atan2(dyg, dxg) % (2.0 * math.pi)) / (2.0 * math.pi)

    pos = np.array([float(st.x[i]) / max(board.width_mm, 1e-9),
                    float(st.y[i]) / max(board.height_mm, 1e-9)])
    orient = np.array([(ROTATIONS[int(st.rot[i]) % 4] % 360.0) / 360.0])
    return np.concatenate((los, ovr, dom, euc, pos, orient))


# --------------------------------------------------------------------------
# Pad positions
# --------------------------------------------------------------------------

def _pad_xy_of(st: K.PlacementState, sel: np.ndarray):
    """Board coordinates of an arbitrary subset of the flat pad table."""
    if len(sel) == 0:
        return np.zeros(0), np.zeros(0)
    ca, sa, mirror = st._rot_terms()
    o = st.pad_owner[sel]
    lx = st.pad_lx[sel]
    ly = st.pad_ly[sel] * mirror[o]
    return (st.x[o] + lx * ca[o] - ly * sa[o],
            st.y[o] + lx * sa[o] + ly * ca[o])


def _own_pad_xy(st: K.PlacementState, ag: "Agent", x: float, y: float,
                rot: int):
    """Board coordinates of this agent's own pads at a candidate pose."""
    ca, sa, mirror = _rot_terms_one(st, ag.i, rot, int(st.side[ag.i]))
    lx = st.pad_lx[ag.own]
    ly = st.pad_ly[ag.own] * mirror
    return x + lx * ca - ly * sa, y + lx * sa + ly * ca


@dataclass
class _TermWeights:
    """Weight of each non-net pull inside the agent's euclidean term."""
    assoc: float = 0.0
    matched: float = 0.0
    cohesion: float = 0.0


def _other_end_xy(st: K.PlacementState, entries, ks, kinds, seg):
    """Board coordinates of the *other* end of each flattened pair row.

    The other end does not move during a turn, so it is resolved once and the
    candidate loop only ever transforms this component's own side.
    """
    n = int(seg[-1]) if len(seg) else 0
    if n == 0:
        return np.zeros(0), np.zeros(0)
    ax = np.empty(n)
    ay = np.empty(n)
    for g, k in enumerate(ks):
        a, b = int(seg[g]), int(seg[g + 1])
        ea, eb, alocal, bpads = entries[k]
        if kinds[g] == 0:
            # we are the single-pad end; the other end is each of j's pads
            j = eb
            pads = np.asarray(bpads)
            ca, sa, mir = _rot_terms_one(st, j, int(st.rot[j]),
                                         int(st.side[j]))
            plx = pads[:, 0]
            ply = pads[:, 1] * mir
            ax[a:b] = st.x[j] + plx * ca - ply * sa
            ay[a:b] = st.y[j] + plx * sa + ply * ca
        else:
            # we are the many-pad end; the other end is i's single pad
            j = ea
            ca, sa, mir = _rot_terms_one(st, j, int(st.rot[j]),
                                         int(st.side[j]))
            alx = float(alocal[0])
            aly = float(alocal[1]) * mir
            ax[a:b] = st.x[j] + alx * ca - aly * sa
            ay[a:b] = st.y[j] + alx * sa + aly * ca
    return ax, ay


class _Turn:
    """Everything fixed for one agent turn: the other pads, resolved once."""

    __slots__ = ("ag", "ox", "oy", "xmin", "xmax", "ymin", "ymax",
                 "ax", "ay", "mx", "my", "mtarget", "ccx", "ccy", "w",
                 "pull")

    def __init__(self, st: K.PlacementState, ag: "Agent", w=None):
        self.ag = ag
        self.w = w or _TermWeights()
        self.ax, self.ay = _other_end_xy(st, ag.as_ent, ag.as_k, ag.as_kind,
                                         ag.as_seg)
        self.mx, self.my = _other_end_xy(st, ag.mt_ent, ag.mt_k, ag.mt_kind,
                                         ag.mt_seg)
        self._matched_targets(st, ag)
        self.ccx = self.ccy = 0.0
        if ag.cl_size:
            x0, y0, x1, y1 = st.courtyard_boxes()
            self.ccx = float(np.mean(0.5 * (x0[ag.cl_peers]
                                            + x1[ag.cl_peers])))
            self.ccy = float(np.mean(0.5 * (y0[ag.cl_peers]
                                            + y1[ag.cl_peers])))
        self.ox, self.oy = _pad_xy_of(st, ag.oth_flat)
        self._resolve_pull(st, ag)
        s = ag.oth_seg[:-1]
        n = len(ag.nets)
        # +/-inf so a net with no other pads degenerates to its own extent
        # instead of poisoning the reduction
        self.xmin = np.full(n, np.inf)
        self.xmax = np.full(n, -np.inf)
        self.ymin = np.full(n, np.inf)
        self.ymax = np.full(n, -np.inf)
        if len(self.ox):
            has = np.diff(ag.oth_seg) > 0
            self.xmin[has] = np.minimum.reduceat(self.ox, s)[has]
            self.xmax[has] = np.maximum.reduceat(self.ox, s)[has]
            self.ymin[has] = np.minimum.reduceat(self.oy, s)[has]
            self.ymax[has] = np.maximum.reduceat(self.oy, s)[has]

    def _resolve_pull(self, st: K.PlacementState, ag: "Agent"):
        """The board direction this component is being drawn in.

        The weighted mean of everything the euclidean term measures a distance
        to -- connected pads at their net weights, the parent supply pads, the
        matched-distance counterparts -- minus where the component is now.
        Resolved once per turn, from quantities the turn has already
        computed, so it costs nothing on the candidate path.

        This is the descent direction of the agent's own objective, to within
        the difference between a weighted mean and a sum of unit vectors.  It
        is used only to steer the *proposal*; the reward decides.
        """
        i = ag.i
        wx = wy = wt = 0.0
        if len(ag.pair_own):
            w = ag.pair_w
            wx += float(np.sum(self.ox[ag.pair_oth] * w))
            wy += float(np.sum(self.oy[ag.pair_oth] * w))
            wt += float(np.sum(w))
        for arr_x, arr_y in ((self.ax, self.ay), (self.mx, self.my)):
            if len(arr_x):
                wx += float(np.sum(arr_x))
                wy += float(np.sum(arr_y))
                wt += float(len(arr_x))
        if ag.cl_size:
            wx += self.ccx
            wy += self.ccy
            wt += 1.0
        if wt <= 0.0:
            self.pull = None
            return
        dx = wx / wt - float(st.x[i])
        dy = wy / wt - float(st.y[i])
        self.pull = None if math.hypot(dx, dy) < 1e-9 else (dx, dy)

    def _matched_targets(self, st: K.PlacementState, ag: "Agent"):
        """The distance each matched group is being pulled towards.

        The mean of the *other* members of the same set, evaluated at the
        current placement and held fixed for the turn.  Holding it fixed is
        the alternating-minimisation idiom this package already uses for
        ``net_separation``: the set-level requirement is not separable, so each
        member is offered the best local move against the others as they stand
        and the set converges over steps rather than within one.
        """
        self.mtarget = np.zeros(len(ag.mt_k))
        for g in range(len(ag.mt_k)):
            peers = ag.mt_peers[g]
            if not peers:
                continue
            self.mtarget[g] = float(np.mean(
                [K._matched_one(st, e)[0] for e in peers]))

    def _group_dist(self, st, i: int, lx, ly, seg, ax, ay, x, y, rot):
        """Per-group nearest-pad distance at a candidate pose."""
        ca, sa, mir = _rot_terms_one(st, i, rot, int(st.side[i]))
        ly = ly * mir
        d = np.hypot(x + lx * ca - ly * sa - ax,
                     y + lx * sa + ly * ca - ay)
        return np.minimum.reduceat(d, seg[:-1])

    def extras(self, st: K.PlacementState, x: float, y: float, rot: int,
               cx: float, cy: float) -> float:
        """The non-net pulls on this component, in the euclidean term's units.

        Association, matched-distance and cluster cohesion.  All three are
        distances to something that is fixed within the turn, which is what
        makes them cost the same handful of vector operations as the nets do.
        """
        ag = self.ag
        w = self.w
        total = 0.0
        if w.assoc and len(ag.as_lx):
            total += w.assoc * float(np.sum(self._group_dist(
                st, ag.i, ag.as_lx, ag.as_ly, ag.as_seg, self.ax, self.ay,
                x, y, rot)))
        if w.matched and len(ag.mt_lx):
            d = self._group_dist(st, ag.i, ag.mt_lx, ag.mt_ly, ag.mt_seg,
                                 self.mx, self.my, x, y, rot)
            # squared, about the set's target -- ``cost.matched_cost``'s form,
            # because the requirement is equality and a linear penalty on the
            # spread is flat with respect to which member moves
            total += w.matched * float(np.sum((d - self.mtarget) ** 2))
        if w.cohesion and ag.cl_size:
            # normalised by cluster size, so a 73-member block does not
            # out-pull a 3-member one by weight of numbers -- same as
            # cost.cohesion_cost
            total += w.cohesion * math.hypot(cx - self.ccx, cy - self.ccy) \
                / ag.cl_size
        return total

    def score(self, st: K.PlacementState, x: float, y: float, rot: int,
              cx: float = None, cy: float = None):
        """``(euclidean, hpwl)`` for this agent's nets at a candidate pose.

        Both are restricted to the nets this component touches, which is not
        an approximation for a single-component move: no other net's span can
        change.  Same argument as :func:`bdgen.layout.cost.local_cost`.

        The extra pulls are folded into the euclidean value rather than
        returned separately, because that is where they belong -- each is a
        distance to a connected or co-located neighbour, and the reward's
        ``x`` term is what should be acting on them.  See the module
        docstring.
        """
        ag = self.ag
        if cx is None:
            b = _box_of(st, ag.i, x, y, rot)
            cx, cy = 0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])
        extra = self.extras(st, x, y, rot, cx, cy)
        if not len(ag.own):
            return extra, 0.0
        px, py = _own_pad_xy(st, ag, x, y, rot)
        s = ag.own_seg[:-1]
        hx = (np.maximum(np.maximum.reduceat(px, s), self.xmax)
              - np.minimum(np.minimum.reduceat(px, s), self.xmin))
        hy = (np.maximum(np.maximum.reduceat(py, s), self.ymax)
              - np.minimum(np.minimum.reduceat(py, s), self.ymin))
        h = float(np.sum((hx + hy) * ag.nw))
        if len(ag.pair_own) == 0:
            return extra, h
        e = np.hypot(px[ag.pair_own] - self.ox[ag.pair_oth],
                     py[ag.pair_own] - self.oy[ag.pair_oth])
        return float(np.sum(e * ag.pair_w)) + extra, h


# --------------------------------------------------------------------------
# Action and reward
# --------------------------------------------------------------------------

def apply_action(st: K.PlacementState, i: int, action, step_size: float):
    """RL_PCB's action decoding.  Returns the candidate ``(x, y, rot)``.

    ``action = (step_fraction in [0,1], direction in [0,2pi],
    orientation in [0,1])``, applied as they apply it::

        step  = step_size * action[0]
        x    += step * cos(-action[1])
        y    += step * sin(-action[1])
        angle = (int(action[2] * 4) % 4) * 90

    The negated direction is theirs, not a transcription slip: it is the same
    screen-coordinate sense that makes ``ROTATIONS`` negate in
    ``geometry.transform``.  Note that orientation is *absolute*, not a delta
    -- the agent names the rotation it wants -- so one action can undo a
    quarter turn the analytic placer's discrete sweep chose.
    """
    step = step_size * float(action[0])
    x = float(st.x[i]) + step * math.cos(-float(action[1]))
    y = float(st.y[i]) + step * math.sin(-float(action[1]))
    rot = int(float(action[2]) * 4.0) % 4
    return x, y, rot


def reward(ag: "Agent", w: float, h: float, press: np.ndarray,
           rw: RewardWeights) -> float:
    """RL_PCB's reward for one agent at one state.

    ``x`` and ``y`` are progress fractions against the episode-start values
    and the adaptive targets; ``ol_term`` is what is left of the courtyard's
    surroundings once the eight sector values are subtracted.  The three are
    combined by weight and passed through ``tan(. * pi / 2.1)``.

    ``press`` is the eight-sector vector.  RL_PCB fill it with existing
    overlap, which on a legal layout is identically zero; here it is filled by
    :func:`clearance_pressure` instead, for the reason documented there.  The
    expression below is theirs, unchanged.

    The ``tan`` is the point and must not be "simplified" away to the linear
    combination.  ``2.1`` rather than ``2`` keeps the argument short of the
    pole, so the reward stays bounded (+/-14.0 at the extremes) while still
    rising near-vertically as the placement approaches the best legal one
    found so far.  A linear reward assigns the same numerical gain to a small
    improvement on a bad placement as to a small improvement on an
    almost-optimal one; the expansion is what makes the last few percent
    worth chasing.
    """
    dw = ag.wi - ag.we
    dh = ag.hi - ag.he
    x = float(np.clip((ag.wi - w) / (dw if abs(dw) > 1e-9 else 1e-9),
                      -1.0, 1.0))
    y = float(np.clip((ag.hi - h) / (dh if abs(dh) > 1e-9 else 1e-9),
                      -1.0, 1.0))
    s = float(np.sum(press))
    ol_term = max(1.0 - s / 8.0, 0.0) if s > 1e-6 else 1.0
    weighted = (rw.euclidean * x + rw.overlap * ol_term
                + rw.hpwl * y) / rw.total
    return math.tan(weighted * math.pi / 2.1)


def ratchet(ag: "Agent", w: float, h: float) -> bool:
    """Lower the adaptive targets to a better legal value.

    This is the entire adaptive-reward mechanism, and it is two comparisons.
    The caller is responsible for only offering values from placements it has
    already established are legal -- "better" on an illegal placement is what
    the fixed-target formulation was protecting against.
    """
    moved = False
    if w < ag.we:
        ag.we = w
        moved = True
    if h < ag.he:
        ag.he = h
        moved = True
    return moved


# --------------------------------------------------------------------------
# The policy substitute: cross-entropy method over the action space
# --------------------------------------------------------------------------

#: The eight sector centre angles the rays and the proposal share.
SECTORS = np.arange(8) * (math.pi / 4.0)


def sector_weights(los, pull, mode: str, floor: float) -> np.ndarray:
    """Per-sector proposal weight for one agent.

    Three biases are available, and which of them helps is a measurement, not
    a matter of taste -- the numbers are in the module docstring.

    ``los``
        Free space.  Weight is ``1 - occlusion`` plus a floor.  The
        observation has always computed the eight line-of-sight occlusion
        fractions and the sampler originally ignored them, which looked like
        an obvious waste on a board where a third of all candidates are
        geometrically infeasible.
    ``pull``
        Where the reward is.  Weight is the cosine alignment with the
        direction of the net, association and matched-distance pads this
        component is being drawn towards, which :class:`_Turn` already
        resolves.
    ``los+pull``
        The product of the two.

    ``pull`` is ``(dx, dy)`` in board coordinates, or ``None`` when the agent
    has nothing pulling on it.
    """
    w = np.ones(8)
    if mode in ("los", "los+pull"):
        w = w * ((1.0 - np.clip(los, 0.0, 1.0)) + floor)
    if mode in ("pull", "los+pull") and pull is not None:
        pa = math.atan2(pull[1], pull[0])
        w = w * (0.5 * (1.0 + np.cos(SECTORS - pa)) + floor)
    return w


def sector_proposal(los, rng, n: int, floor: float, pull=None,
                    mode: str = "los"):
    """Sample ``n`` action directions from :func:`sector_weights`.

    The action space and its decoding are untouched, and so is the MDP -- this
    changes only the *proposal distribution* the cross-entropy method's first
    round draws from.

    The returned value is the *action's* direction, not the board angle.  The
    published decoding steps along ``(cos(-a), sin(-a))``, so a board-frame
    heading ``th`` has to be requested as ``-th``.  Getting that sign wrong
    aims every proposal into exactly the wrong half of the board; it was
    checked by measuring the fraction of proposed candidates that come out
    legal -- 30.5% for ``-th`` against 26.5% for a uniform proposal and 27.1%
    for ``+th``.
    """
    w = sector_weights(los, pull, mode, floor)
    s = float(w.sum())
    if not np.isfinite(s) or s <= 0.0:
        return rng.uniform(0.0, 2.0 * math.pi, n)
    sec = rng.choice(8, size=n, p=w / s)
    th = SECTORS[sec] + rng.uniform(-math.pi / 8.0, math.pi / 8.0, n)
    return (-th) % (2.0 * math.pi)


def _circular_fit(angles, floor: float):
    """Mean and spread of a set of angles, treated as angles.

    Refitting a plain Gaussian to a direction elite is wrong at the wrap: two
    equally good headings of 0.05 and 6.2 radians average to pi, which aims
    the next round in precisely the opposite direction.  The resultant-vector
    mean has no such seam, and the circular standard deviation
    ``sqrt(-2 ln R)`` collapses towards zero only when the elite genuinely
    agree.
    """
    c = float(np.mean(np.cos(angles)))
    s = float(np.mean(np.sin(angles)))
    r = math.hypot(c, s)
    mu = math.atan2(s, c) % (2.0 * math.pi)
    sd = math.sqrt(max(-2.0 * math.log(max(r, 1e-9)), 0.0))
    return mu, max(sd, floor)


def _cem_turn(st, ag, turn, boxes, board, rng, rw, cfg, step_index,
              stats) -> bool:
    """One agent's turn.  Returns True if a move was accepted.

    Cross-entropy method: a distribution over the 3-dim action space, refit to
    the elite fraction of its own samples for a few rounds.  It is used here
    because it needs no gradient, no training and no dependency, and because
    the action space is only 3-dimensional -- small enough that a few dozen
    samples cover it.  It is emphatically not an actor: it optimises this
    step's reward and carries nothing forward.

    Two things make the proposal better than a plain Gaussian, neither of them
    a change to the MDP: the first round's directions are drawn from the
    line-of-sight rays (:func:`sector_proposal`), and the direction dimension
    is refit circularly (:func:`_circular_fit`) rather than arithmetically.

    Note that CEM makes the step-size annealing an analytic placer needs
    unnecessary.  ``action[0]`` is a *fraction* of the step size, so once
    large moves stop paying, the elite set is made of small ones and the
    distribution contracts on its own.
    """
    i = ag.i
    band = cfg["margin_mm"]
    los = (line_of_sight_rays(st, ag, boxes, boxes.near(i, ag.ray_len))
           if cfg["proposal"] in ("los", "los+pull") else _ZERO8)

    # Neighbours for the clearance signal, with the radius padded by one full
    # step so a candidate cannot step past the set collected for it.  Legality
    # is still checked against every component, so a miss here would cost
    # signal quality, never correctness.
    nb = boxes.near(i, ag.ray_len + cfg["step_mm"] + band)
    nx0, ny0 = boxes.x0[nb], boxes.y0[nb]
    nx1, ny1 = boxes.x1[nb], boxes.y1[nb]

    x_now, y_now, rot_now = float(st.x[i]), float(st.y[i]), int(st.rot[i])
    cur = _box_of(st, i, x_now, y_now, rot_now)
    p_cur = clearance_pressure(cur, nx0, ny0, nx1, ny1, band)
    w0, h0 = turn.score(st, x_now, y_now, rot_now,
                        0.5 * (cur[0] + cur[2]), 0.5 * (cur[1] + cur[3]))
    # The current placement is legal by this stage's precondition, so its
    # value is a legitimate ratchet candidate -- and it may well be better
    # than when this agent last had a turn, because its neighbours moved.
    if ratchet(ag, w0, h0):
        stats["ratcheted"] += 1
    base = reward(ag, w0, h0, p_cur, rw)
    ag.reward = base

    # Dimension 1 -- direction -- is handled separately from the other two
    # throughout, because it is an angle and they are not.
    mu = np.array([0.5, 0.0, float(rot_now) / 4.0 + 0.125])
    sd = np.array([0.4, 1e-9, 0.35])
    mu1, sd1 = 0.0, 0.0

    best = None
    remaining = max(cfg["steps"] - step_index, 0)
    off_penalty = -BOUNDARY_PENALTY_PER_STEP * remaining
    ns = cfg["samples"]

    for r in range(cfg["rounds"]):
        acts = rng.normal(mu, np.maximum(sd, 1e-9), size=(ns, 3))
        if r == 0 and cfg["proposal"] != "uniform":
            acts[:, 1] = sector_proposal(los, rng, ns, cfg["los_floor"],
                                         turn.pull, cfg["proposal"])
        elif r == 0:
            # the published proposal: uniform over the circle, blind both to
            # which directions are blocked and to where the reward is.  Kept
            # switchable so the alternatives can be measured against it.
            acts[:, 1] = rng.uniform(0.0, 2.0 * math.pi, ns)
        else:
            acts[:, 1] = rng.normal(mu1, sd1, ns)
        acts[:, 0] = np.clip(acts[:, 0], 0.0, 1.0)
        acts[:, 1] = acts[:, 1] % (2.0 * math.pi)
        acts[:, 2] = np.clip(acts[:, 2], 0.0, 1.0 - 1e-9)

        vals = np.empty(ns)
        for t in range(ns):
            x, y, rot = apply_action(st, i, acts[t], cfg["step_mm"])
            g = cfg["grid"]
            if g:
                # Snap before checking, not after.  Snapping an accepted pose
                # afterwards can move it back into the neighbour the check
                # just ruled out, which is how a "legal by construction" pass
                # ends up reporting overlap.
                x = round(x / g) * g
                y = round(y / g) * g
            b = _box_of(st, i, x, y, rot)
            if not _inside(board, b):
                vals[t] = off_penalty
                stats["offboard"] += 1
                continue
            if boxes.overlaps_any(i, b, cfg["clearance"]):
                vals[t] = -np.inf
                stats["illegal"] += 1
                continue
            press = clearance_pressure(b, nx0, ny0, nx1, ny1, band)
            w, h = turn.score(st, x, y, rot, 0.5 * (b[0] + b[2]),
                              0.5 * (b[1] + b[3]))
            v = reward(ag, w, h, press, rw)
            vals[t] = v
            if best is None or v > best[0]:
                best = (v, x, y, rot, b, w, h)

        finite = np.isfinite(vals)
        nf = int(finite.sum())
        if nf < 2:
            break
        ne = min(max(2, int(round(cfg["elite"] * ns))), nf)
        order = np.argsort(-np.where(finite, vals, -np.inf))
        elite = acts[order[:ne]]
        mu = elite.mean(axis=0)
        # a floor on the sd, or the distribution collapses onto its first
        # elite set and the remaining rounds re-evaluate a single point
        sd = np.maximum(elite.std(axis=0), np.array([0.02, 0.05, 0.02]))
        mu1, sd1 = _circular_fit(elite[:, 1], 0.05)

    if best is None or best[0] <= base + 1e-12:
        return False
    _v, x, y, rot, b, w, h = best
    st.x[i], st.y[i], st.rot[i] = x, y, rot
    boxes.set(i, b)
    if ratchet(ag, w, h):
        stats["ratcheted"] += 1
    ag.reward = best[0]
    return True


# --------------------------------------------------------------------------
# The environment loop
# --------------------------------------------------------------------------

def refine(ctx, layout: Layout, steps: int = 20, weights: K.Weights = None,
           seed: int = 0, reward_weights: RewardWeights = None,
           step_mm: float = 1.5, samples: int = 12, rounds: int = 3,
           elite: float = 0.3,
           clearance: float = LZ.DEFAULT_CLEARANCE_MM,
           grid: float = LZ.GRID_MM, target: float = 0.85,
           assoc_weight: float = None, matched_weight: float = None,
           cohesion_weight: float = None, margin_mm: float = 0.5,
           los_floor: float = 0.15, proposal: str = "uniform",
           verbose: bool = False) -> Layout:
    """Refine a legal placement in place.  Returns the same ``layout``.

    ``steps`` is RL_PCB's episode length: on each step every unlocked
    component takes one action, in a shuffled order, so that neighbours see
    each other's moves *within* a step and not only between them.  That is
    their ``environment.py`` scheduling and it is not incidental -- a fixed
    order makes the first component in it a leader and the last a follower on
    every single step.  Locked placements are inputs and never move.

    ``target`` seeds the adaptive normalisers at ``target * initial``.  It is
    a stand-in for the expert target RL_PCB would otherwise need, and the only
    number here that is a guess -- and it is a guess the ratchet corrects: the
    first improvement replaces it, and from then on the reward is measured
    against the best legal wirelength actually achieved.

    ``assoc_weight``, ``matched_weight`` and ``cohesion_weight`` default to
    the corresponding fields of :class:`cost.Weights`, so each of the three
    non-net requirements is defended here at exactly the weight the global
    placer defends it at.  Setting all three to ``0.0`` gives the unmodified
    RL_PCB objective; see the module docstring for what that costs.

    ``margin_mm`` is the clearance band the overlap term measures against --
    how much air around a courtyard counts as comfortable.  ``0.0`` restores
    the published overlap-ray measurement, which on a legal layout is
    identically zero.  ``proposal`` selects how the first cross-entropy round
    draws its directions -- ``uniform`` is the published behaviour and the
    other three are described in :func:`sector_weights` -- and ``los_floor``
    is the weight floor under the bias, so no sector becomes unreachable.
    They exist so the change can be *measured* against the published
    behaviour, which is the only reason to believe any of it.

    Every move is legality-checked before acceptance, so
    ``overlap_after_mm2`` in the provenance is a measurement, not a hope.  The
    rejected-candidate counts are reported alongside it because a pass that
    accepts one move in a thousand is a pass that is not working, and that has
    to be visible rather than buried in an improved headline number.
    """
    if proposal not in PROPOSALS:
        raise ValueError("proposal must be one of %s" % ", ".join(PROPOSALS))
    t0 = time.time()
    board = ctx.board
    rw = reward_weights or RewardWeights()
    dw = weights or K.Weights()
    tw = _TermWeights(
        assoc=dw.assoc if assoc_weight is None else float(assoc_weight),
        matched=(getattr(dw, "matched", 0.0) if matched_weight is None
                 else float(matched_weight)),
        cohesion=(getattr(dw, "cohesion", 0.0) if cohesion_weight is None
                  else float(cohesion_weight)))
    st = K.PlacementState(ctx, layout)
    before = K.evaluate(st, board, weights=weights)
    ov_before = K.overlap_area(st, clearance)

    boxes = _Boxes(st)
    agents = []
    for i in range(st.n):
        if st.locked[i]:
            continue
        ag = Agent(st, i)
        if not ag.connected:
            # Nothing to optimise for: no signal net reaches anything else,
            # so every legal position scores the same and moving it is churn
            # that only takes space away from components that do care.
            continue
        turn = _Turn(st, ag, tw)
        ag.wi, ag.hi = turn.score(st, float(st.x[i]), float(st.y[i]),
                                  int(st.rot[i]))
        ag.we = ag.wi * target
        ag.he = ag.hi * target
        agents.append(ag)

    cfg = {"steps": steps, "samples": samples, "rounds": rounds,
           "elite": elite, "step_mm": step_mm, "grid": grid,
           "clearance": clearance, "margin_mm": margin_mm,
           "los_floor": los_floor, "proposal": proposal}
    press_before = mean_pressure(st, agents, boxes, margin_mm, step_mm)
    stats = {"illegal": 0, "offboard": 0, "ratcheted": 0}
    rng = np.random.default_rng(seed)
    accepted = 0
    turns = 0
    obs_dim = 0
    step = -1
    trace = []

    for step in range(steps):
        order = rng.permutation(len(agents))
        moved = 0
        for a in order:
            ag = agents[int(a)]
            # Rebuilt per turn: neighbours have moved since this agent's last
            # one, and scoring against stale pad positions is how a
            # multi-agent loop silently degenerates into a single-agent one.
            t = _Turn(st, ag, tw)
            if obs_dim == 0:
                obs_dim = len(observation(st, ag, boxes, board))
            turns += 1
            if _cem_turn(st, ag, t, boxes, board, rng, rw, cfg, step, stats):
                accepted += 1
                moved += 1
        trace.append((moved, round(K.hpwl(st), 1)))
        if verbose:
            print("  refine step %2d: %4d/%4d moved, hpwl %.1f"
                  % (step + 1, moved, len(agents), trace[-1][1]))
        if moved == 0:
            # Every agent declined.  Nothing further can change, because the
            # only thing that alters an agent's situation is a neighbour
            # moving -- so stop rather than burn the remaining budget.
            break

    press_after = mean_pressure(st, agents, boxes, margin_mm, step_mm)
    st.store(layout)
    after = K.evaluate(st, board, weights=weights)
    ov_after = K.overlap_area(st, clearance)
    layout.metrics = after
    layout.stage = "refined"

    rewards = [ag.reward for ag in agents]
    layout.provenance["refine"] = {
        "source": ("Vassallo & Bajada, DATE 2024 (RL_PCB): observation, "
                   "action, adaptive reward and multi-agent schedule"),
        "policy": ("cross-entropy method -- NOT a trained TD3/SAC actor; "
                   "results are not comparable to theirs"),
        "steps_requested": steps,
        "steps_run": step + 1,
        "agents": len(agents),
        "locked": int(np.sum(st.locked)),
        "unconnected_skipped": int(np.sum(~st.locked)) - len(agents),
        "observation_dims": obs_dim,
        "reward_weights": {"euclidean": rw.euclidean,
                           "overlap": rw.overlap, "hpwl": rw.hpwl},
        "step_mm": step_mm,
        "term_weights": {"assoc": tw.assoc, "matched": tw.matched,
                         "cohesion": tw.cohesion},
        "margin_mm": margin_mm,
        "proposal": proposal,
        "los_floor": los_floor,
        "cem": {"samples": samples, "rounds": rounds, "elite": elite},
        "agent_turns": turns,
        "moves_accepted": accepted,
        "moves_rejected": turns - accepted,
        "acceptance": round(accepted / max(turns, 1), 4),
        "candidates_illegal": stats["illegal"],
        "candidates_offboard": stats["offboard"],
        "targets_ratcheted": stats["ratcheted"],
        "mean_final_reward": (round(float(np.mean(rewards)), 3)
                              if rewards else 0.0),
        "moved_per_step": [m for m, _hp in trace],
        "hpwl_per_step_mm": [hp for _m, hp in trace],
        "hpwl_before_mm": round(before["hpwl_mm"], 2),
        "hpwl_after_mm": round(after["hpwl_mm"], 2),
        "hpwl_change_pct": round(
            100.0 * (after["hpwl_mm"] / max(before["hpwl_mm"], 1e-9) - 1.0),
            2),
        "weighted_hpwl_before_mm": round(
            before.get("weighted_hpwl_mm", float("nan")), 2),
        "weighted_hpwl_after_mm": round(
            after.get("weighted_hpwl_mm", float("nan")), 2),
        "overlap_before_mm2": round(before["overlap_mm2"], 4),
        "overlap_after_mm2": round(after["overlap_mm2"], 4),
        # Overlap *including* the clearance band, which is the condition this
        # stage actually enforces and a stricter number than
        # ``overlap_mm2``.  Reported before as well as after because the
        # legaliser's grid snap can leave the band short by a snap step on
        # pairs it had separated -- inheriting a shortfall is not the same as
        # creating one, and only both numbers show which happened.
        "clearance_overlap_before_mm2": round(ov_before, 4),
        "clearance_overlap_after_mm2": round(ov_after, 4),
        "outside_before_mm2": round(before["outside_mm2"], 4),
        "outside_after_mm2": round(after["outside_mm2"], 4),
        "assoc_mm_before": round(before["assoc_mm"], 2),
        "assoc_mm_after": round(after["assoc_mm"], 2),
        "assoc_median_before_mm": round(
            before.get("assoc_median_mm", float("nan")), 3),
        "assoc_median_after_mm": round(
            after.get("assoc_median_mm", float("nan")), 3),
        "net_separation_before": round(before["net_separation"], 3),
        "net_separation_after": round(after["net_separation"], 3),
        "cohesion_before_mm": round(before.get("cohesion_mm",
                                               float("nan")), 2),
        "cohesion_after_mm": round(after.get("cohesion_mm",
                                             float("nan")), 2),
        "matched_spread_before": round(before.get("matched_spread",
                                                  float("nan")), 3),
        "matched_spread_after": round(after.get("matched_spread",
                                                float("nan")), 3),
        "matched_worst_before_mm": round(
            before.get("matched_worst_spread_mm", float("nan")), 3),
        "matched_worst_after_mm": round(
            after.get("matched_worst_spread_mm", float("nan")), 3),
        "mean_clearance_pressure_before": round(press_before, 4),
        "mean_clearance_pressure_after": round(press_after, 4),
        "seconds": round(time.time() - t0, 2),
    }
    return layout
